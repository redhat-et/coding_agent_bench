"""Prepare restored Harbor metadata consistently before resuming a job."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shlex
from urllib.parse import urlsplit

from coding_agent_bench.providers import MODEL_API_KEY_ENV
from coding_agent_bench.subagents import (
    ALLOWED_PROVIDER_API_KEY_ENVS,
    PROVIDER_POLICY_SHA256_ENV,
    provider_policy_from_config,
    provider_policy_sha256,
    required_provider_envs_for_config,
    validate_primary_credential_binding,
)


def is_resume_command(command: list[str]) -> bool:
    """Recognize the queue's shell-command representation of a resume."""
    return isinstance(command, list) and len(command) == 3 and command[0] in ("sh", "bash") and command[1] == "-c"


def resume_options(command: str | list[str]) -> dict[str, list[str]]:
    """Read artifact paths and filters from legacy commands without executing them."""
    if isinstance(command, str):
        command = json.loads(command)
    if not is_resume_command(command):
        return {}
    lexer = shlex.shlex(command[2], posix=True, punctuation_chars=";&|<>")
    lexer.whitespace_split = True
    lexer.commenters = ""
    tokens = list(lexer)
    for index in range(len(tokens) - 2):
        if tokens[index:index + 3] != ["harbor", "jobs", "resume"]:
            continue
        options: dict[str, list[str]] = {"paths": [], "filters": []}
        args = iter(tokens[index + 3:])
        for token in args:
            if token and all(char in ";&|<>" for char in token):
                break
            if token in ("-p", "--job-path"):
                options["paths"].append(next(args, ""))
            elif token in ("-f", "--filter-error-type"):
                options["filters"].append(next(args, ""))
            elif token.startswith("--job-path="):
                options["paths"].append(token.split("=", 1)[1])
            elif token.startswith("--filter-error-type="):
                options["filters"].append(token.split("=", 1)[1])
        return options
    return {}


def results_job_name(row: dict) -> str:
    """Keep the artifact identity separate from display names such as --resume."""
    if row.get("results_job_name"):
        return row["results_job_name"]
    try:
        options = resume_options(row.get("command") or [])
        for path in options.get("paths", []):
            if path.startswith("/app/jobs/"):
                return path.removeprefix("/app/jobs/").rstrip("/")
    except (ValueError, TypeError, IndexError):
        pass
    # A real benchmark can itself be named foo--resume; never strip it blindly.
    return row["job_name"]


def _metadata_files(job_dir: Path) -> list[Path]:
    """Select Harbor metadata, excluding agent logs and task-generated JSON files."""
    if not (job_dir / "config.json").is_file():
        raise FileNotFoundError(f"No restored Harbor config at {job_dir / 'config.json'}")
    directories = [job_dir] + [
        path for path in job_dir.iterdir()
        if path.is_dir() and (path / "config.json").is_file()
    ]
    return [
        directory / name for directory in directories
        for name in ("config.json", "lock.json", "result.json")
        if (directory / name).is_file()
    ]


def _config_documents(document: dict):
    """Walk config/lock/result schema containers, not arbitrary artifact content."""
    yield document
    if isinstance(document.get("config"), dict):
        yield from _config_documents(document["config"])
    for field in ("trials", "trial_results"):
        for nested in document.get(field) or []:
            if isinstance(nested, dict):
                yield from _config_documents(nested)


def _write_metadata(path: Path, document: dict) -> None:
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(document, indent=4))
    temporary.replace(path)


def update_parent(job_dir: Path, parent: str) -> None:
    """Update ownership in the job, saved trials, embedded configs, and locks."""
    for path in _metadata_files(job_dir):
        document = json.loads(path.read_text())
        before = json.dumps(document)
        if path.name == "config.json":
            document.setdefault("environment", {})
        for config in _config_documents(document):
            environment = config.get("environment")
            if isinstance(environment, dict):
                env = environment.setdefault("kwargs", {}).setdefault("persistent_env", {})
                env["HARBOR_PARENT"] = parent
        if json.dumps(document) != before:
            _write_metadata(path, document)


def _agents(config: dict):
    if isinstance(config.get("agent"), dict):
        yield config["agent"]
    yield from config.get("agents") or []


def _opencode_mapping(value) -> dict | None:
    """Return an OpenCode config object, decoding Harbor's JSON string form."""
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            decoded = json.loads(value)
        except json.JSONDecodeError:
            return None
        return decoded if isinstance(decoded, dict) else None
    return None


def _opencode_primary_provider_id(opencode: dict) -> str:
    """Read the active primary provider id from a restored OpenCode config."""
    model = opencode.get("model")
    if isinstance(model, str) and "/" in model:
        return model.split("/", 1)[0]
    providers = opencode.get("provider")
    if isinstance(providers, dict) and "openai" in providers and "vllm" not in providers:
        return "openai"
    return "vllm"


def _rewrite_opencode_endpoint(opencode: dict, api_base: str) -> bool:
    """Retarget only the active primary provider's baseURL in place."""
    provider_id = _opencode_primary_provider_id(opencode)
    provider = (opencode.get("provider") or {}).get(provider_id)
    if not isinstance(provider, dict):
        return False
    options = provider.setdefault("options", {})
    if not isinstance(options, dict):
        return False
    options["baseURL"] = api_base
    return True


def _update_agent_endpoint(agent: dict, server_url: str) -> None:
    env = agent.get("env") or {}
    base = server_url.rstrip("/")
    api_base = base.removesuffix("/v1") + "/v1"
    for key in ("ANTHROPIC_BASE_URL", "OPENAI_BASE_URL", "HOSTED_VLLM_API_BASE"):
        if key in env:
            env[key] = base if key == "ANTHROPIC_BASE_URL" else api_base
    env_config = env.get("OPENCODE_CONFIG_CONTENT")
    if env_config:
        opencode = _opencode_mapping(env_config)
        if opencode is not None and _rewrite_opencode_endpoint(opencode, api_base):
            env["OPENCODE_CONFIG_CONTENT"] = json.dumps(opencode)
    kwargs = agent.get("kwargs") or {}
    opencode_config = kwargs.get("opencode_config")
    if opencode_config is not None:
        opencode = _opencode_mapping(opencode_config)
        if opencode is not None and _rewrite_opencode_endpoint(opencode, api_base):
            kwargs["opencode_config"] = (
                json.dumps(opencode) if isinstance(opencode_config, str) else opencode
            )


def _agent_mapping(agent: dict, key: str) -> dict:
    value = agent.get(key)
    return value if isinstance(value, dict) else {}


def verify_policy_hashes(job_dir: Path) -> None:
    """Require restored instruction files to match recorded policy digests.

    CAB persists escalation policies inside the job directory so they survive S3
    restore. This check fails closed for missing files, paths outside the job
    directory, missing hash metadata, and digest mismatches.
    """
    job_root = job_dir.resolve()
    config = json.loads((job_dir / "config.json").read_text())
    if not isinstance(config, dict):
        raise ValueError("Harbor config.json must be an object")
    paths: set[str] = set()
    expected: set[str] = set()
    for document in _config_documents(config):
        raw_paths = document.get("extra_instruction_paths") or []
        if isinstance(raw_paths, str):
            raw_paths = [raw_paths]
        if not isinstance(raw_paths, list):
            raise ValueError("extra_instruction_paths must be a list")
        for raw in raw_paths:
            if isinstance(raw, str) and raw:
                paths.add(raw)
        for agent in _agents(document):
            if not isinstance(agent, dict):
                raise ValueError("Harbor agent entries must be objects")
            metadata = _agent_mapping(agent, "kwargs").get("subagent_metadata")
            if isinstance(metadata, str):
                try:
                    metadata = json.loads(metadata)
                except json.JSONDecodeError:
                    metadata = None
            if not isinstance(metadata, dict):
                continue
            policy = metadata.get("escalation_policy")
            if isinstance(policy, dict):
                sha = policy.get("sha256")
                if isinstance(sha, str) and sha:
                    expected.add(sha)
    if not paths and not expected:
        return
    if not paths:
        raise ValueError(
            "Configuration records a subagent policy hash but no instruction path"
        )
    if not expected:
        raise ValueError(
            "Restored instruction paths have no recorded subagent policy hash"
        )
    found: set[str] = set()
    for raw in sorted(paths):
        path = Path(raw).expanduser()
        if not path.is_absolute():
            path = job_dir / path
        resolved = path.resolve()
        try:
            resolved.relative_to(job_root)
        except ValueError as exc:
            raise ValueError(
                f"Subagent policy path is outside the job directory: {raw}"
            ) from exc
        if not resolved.is_file():
            raise FileNotFoundError(f"Subagent policy file not found: {raw}")
        found.add(hashlib.sha256(resolved.read_bytes()).hexdigest())
    unauthorized = found - expected
    missing = expected - found
    if unauthorized and len(paths) > len(expected):
        raise ValueError(
            "Restored instruction file is not authorized by recorded policy "
            "metadata"
        )
    if missing or unauthorized:
        raise ValueError(
            "Restored subagent policy does not match its recorded hash"
        )


def _iter_opencode_configs(config: dict):
    """Yield each restored OpenCode config carrier as a decoded mapping."""
    for document in _config_documents(config):
        for agent in _agents(document):
            if not isinstance(agent, dict):
                raise ValueError("Harbor agent entries must be objects")
            raw_configs = (
                _agent_mapping(agent, "kwargs").get("opencode_config"),
                _agent_mapping(agent, "env").get("OPENCODE_CONFIG_CONTENT"),
            )
            for raw in raw_configs:
                if raw is None:
                    continue
                opencode = _opencode_mapping(raw)
                if opencode is None:
                    raise ValueError(
                        "Restored OpenCode configuration is not valid JSON"
                    )
                yield opencode


def verify_credential_envs(job_dir: Path) -> None:
    """Require every credential named by the restored config to be available.

    Values are never read or printed. The request-scoped primary credential
    ``CAB_MODEL_API_KEY`` is recognized separately from operator subagent provider
    credentials. This catches legacy jobs whose provider credentials were not
    persisted/injected, before Harbor starts the agent.
    """
    config = json.loads((job_dir / "config.json").read_text())
    if not isinstance(config, dict):
        raise ValueError("Harbor config.json must be an object")
    required: set[str] = set()
    for opencode in _iter_opencode_configs(config):
        required.update(required_provider_envs_for_config(opencode))
    for variable in sorted(required):
        if variable != MODEL_API_KEY_ENV and variable not in ALLOWED_PROVIDER_API_KEY_ENVS:
            raise ValueError(
                f"Provider credential {variable} is not authorized"
            )
        if not os.environ.get(variable):
            raise ValueError(
                f"Required provider credential {variable} is not available "
                "in the resume environment"
            )


def verify_provider_policy(job_dir: Path) -> None:
    """Bind the restored provider graph to the originally authorized digest.

    The queue validates the current operator policy before the pod starts; the
    pod only receives the per-job authorization digest, never the global
    allowlists. A restored config whose subagent provider graph differs from the
    digest authorized at submission fails closed.
    """
    config = json.loads((job_dir / "config.json").read_text())
    if not isinstance(config, dict):
        raise ValueError("Harbor config.json must be an object")
    expected = os.environ.get(PROVIDER_POLICY_SHA256_ENV)
    observed: set[str] = set()
    for opencode in _iter_opencode_configs(config):
        provider_id = _opencode_primary_provider_id(opencode)
        validate_primary_credential_binding(
            opencode, primary_provider_id=provider_id
        )
        policy = provider_policy_from_config(
            opencode, primary_provider_id=provider_id
        )
        if policy:
            observed.add(provider_policy_sha256(policy))
    if expected:
        # Every restored carrier that declares a subagent provider graph must match the
        # single digest authorized at submission.
        if observed != {expected}:
            raise ValueError(
                "Restored provider configuration does not match the digest "
                "authorized for this job"
            )
    elif observed:
        raise ValueError(
            "Restored provider configuration has no recorded authorization "
            "digest; resubmit the job"
        )


def _update_claude_auth(agent: dict) -> None:
    """Use the resume pod's fresh key instead of saved/redacted Claude auth."""
    if agent.get("name") == "openclaw" and os.environ.get(MODEL_API_KEY_ENV):
        agent.setdefault("env", {})["OPENAI_API_KEY"] = "${" + MODEL_API_KEY_ENV + "}"
        return
    if agent.get("name") != "claude-code" or not os.environ.get(MODEL_API_KEY_ENV):
        return
    env = agent.setdefault("env", {})
    key_ref = "${" + MODEL_API_KEY_ENV + "}"
    if "ANTHROPIC_AUTH_TOKEN" in env:
        env["ANTHROPIC_API_KEY"] = ""
        env["ANTHROPIC_AUTH_TOKEN"] = key_ref
    else:
        env["ANTHROPIC_API_KEY"] = key_ref


def _restore_agent_mounts(config: dict, server_url: str) -> None:
    """Let each registered agent recreate its own external bind-mounted files."""
    from coding_agent_bench.agents import AGENT_REGISTRY

    for agent in _agents(config):
        agent_config = AGENT_REGISTRY.get(agent.get("name"))
        if agent_config is not None:
            agent_config.restore_mounts(config, server_url)


def update_endpoint(job_dir: Path, server_url: str) -> None:
    """Retarget model settings without rewriting unrelated URLs or result data."""
    parsed = urlsplit(server_url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("Model server URL must be an HTTP(S) URL")
    for path in _metadata_files(job_dir):
        document = json.loads(path.read_text())
        before = json.dumps(document)
        for config in _config_documents(document):
            for agent in _agents(config):
                _update_claude_auth(agent)
                _update_agent_endpoint(agent, server_url)
        if json.dumps(document) != before:
            _write_metadata(path, document)
    _restore_agent_mounts(json.loads((job_dir / "config.json").read_text()), server_url)


def is_job_complete(job_dir: Path) -> bool:
    """Require a finished, error-free result before discarding recovery snapshots.

    A cooperative pause also exits with status zero. Check both the current
    pod's pause request and trial counts; preemption.json can describe an older
    attempt restored from object storage and must not block a later successful resume.
    Missing or malformed metadata is not proof of completion.
    """
    from coding_agent_bench.preemption import PAUSE_REQUEST_PATH

    try:
        request = Path(os.environ.get("CAB_PAUSE_REQUEST_PATH", PAUSE_REQUEST_PATH))
        if request.exists():
            return False
        result = json.loads((job_dir / "result.json").read_text())
    except (OSError, ValueError):
        return False
    if not isinstance(result, dict) or not result.get("finished_at"):
        return False
    total = result.get("n_total_trials")
    stats = result.get("stats")
    if type(total) is not int or total < 0 or not isinstance(stats, dict):
        return False
    expected = {
        "n_completed_trials": total,
        "n_pending_trials": 0,
        "n_running_trials": 0,
        "n_cancelled_trials": 0,
        "n_errored_trials": 0,
    }
    return all(type(stats.get(key)) is int and stats[key] == value for key, value in expected.items())


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "operation", choices=("parent", "endpoint", "complete", "verify")
    )
    parser.add_argument("job_dir", type=Path)
    parser.add_argument("server_url", nargs="?")
    args = parser.parse_args()
    if args.operation == "parent":
        update_parent(args.job_dir, os.environ["HARBOR_PARENT"])
    elif args.operation == "complete":
        raise SystemExit(0 if is_job_complete(args.job_dir) else 1)
    elif args.operation == "verify":
        try:
            verify_policy_hashes(args.job_dir)
            verify_credential_envs(args.job_dir)
            verify_provider_policy(args.job_dir)
        except (OSError, TypeError, ValueError) as exc:
            raise SystemExit(f"Resume verification failed: {exc}") from exc
    elif args.server_url is None:
        parser.error("endpoint requires server_url")
    else:
        update_endpoint(args.job_dir, args.server_url)


if __name__ == "__main__":
    main()
