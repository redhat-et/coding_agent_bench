from typing import Any, Literal
from pathlib import Path
import hashlib
import json
from enum import Enum
import os
import tempfile

from coding_agent_bench.agents import get_agent_config
from coding_agent_bench.providers import MODEL_API_KEY_ENV, primary_provider_id
from coding_agent_bench.subagents import (
    SUBAGENT_POLICY_FILENAME,
    SUBAGENT_POLICY_INLINE_PREFIX,
    load_subagent_providers,
    materialize_inline_policy,
    read_policy_payload,
)


class SupportedAgent(str, Enum):

    oracle = "oracle"
    claude_code = "claude-code"
    codex = "codex"
    openclaw = "openclaw"
    opencode = "opencode"
    pi = "pi"


class HarborCommandBuilder:
    DEFAULT_MAX_RETRIES = 1
    DEFAULT_RETRY_INCLUDE = [
        "AgentTimeoutError",
        "NonZeroAgentExitCodeError",
        "ApiRateLimitError",
        "ApiUsageLimitError",
    ]

    def __init__(self):
        """Initialize a builder rooted at the current process working directory."""
        self.jobs_dir = Path(os.getcwd()) / "jobs"

    def _safe_job_path(self, job_name: str) -> Path:
        """Return a job directory that cannot escape the jobs root."""
        if (
            not isinstance(job_name, str)
            or not job_name.strip()
            or job_name in {".", ".."}
            or "\\" in job_name
            or "\x00" in job_name
            or Path(job_name).is_absolute()
        ):
            raise ValueError("Job name must be a relative path inside the jobs directory")
        jobs_root = self.jobs_dir.resolve()
        candidate = self.jobs_dir / job_name
        resolved = candidate.resolve()
        try:
            resolved.relative_to(jobs_root)
        except ValueError as exc:
            raise ValueError(
                "Job name must stay inside the jobs directory"
            ) from exc
        if resolved == jobs_root:
            raise ValueError("Job name must identify a job directory")
        return candidate

    def _persist_job_policy(self, source: str | Path, job_path: Path) -> tuple[Path, bool]:
        """Persist the exact policy bytes in the job dir for artifact restore.

        Returns ``(path, created)``. Existing identical content is reused;
        different content is refused to avoid unintended overwrites.
        """
        _, payload = read_policy_payload(source)
        job_path.mkdir(parents=True, exist_ok=True)
        if job_path.is_symlink():
            raise ValueError("Job directory must not be a symlink")
        policy_path = job_path / SUBAGENT_POLICY_FILENAME
        if policy_path.is_symlink():
            raise ValueError("Policy path must not be a symlink")
        if policy_path.exists():
            if policy_path.read_bytes() != payload:
                raise ValueError(
                    "Job directory already contains a different subagent policy; "
                    "choose a new --job-name"
                )
            return policy_path, False
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(
                "wb", dir=job_path, prefix=".subagent-policy.", delete=False
            ) as handle:
                temporary = Path(handle.name)
                handle.write(payload)
            os.chmod(temporary, 0o600)
            os.replace(temporary, policy_path)
        except Exception:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
            raise
        if hashlib.sha256(policy_path.read_bytes()).hexdigest() != hashlib.sha256(
            payload
        ).hexdigest():
            policy_path.unlink(missing_ok=True)
            raise ValueError("Persisted subagent policy failed hash verification")
        return policy_path, True

    def _build_command(
        self,
        agent: str,
        dataset: str,
        model: str,
        environment: Literal["docker", "openshift"],
        mounts: list[dict[str, str]] = None,
        n_concurrent: int | None = 1,
        agent_env: dict[str, Any] = None,
        agent_kwargs: dict[str, Any] = None,
        task_include_pattern: str = None,
        n_tasks: int = None,
        job_name: str = None,
        agent_version: str = None,
        max_retries: int = None,
        retry_include: list[str] = None,
        skills: list[str] = None,
        subagent_policy: str | Path | None = None,
        allow_agent_host: list[str] = None,
        extra_harbor_args: list[str] = None,
        **kwargs,
    ) -> list[str]:
        """Construct the Harbor CLI arguments for a configured benchmark run."""
        args = []

        # Add agent
        args += ["--agent", agent]

        # Pin agent version: "latest" = skip pin, CLI override > class default
        if agent_version == "latest":
            version = None
        else:
            agent_config = get_agent_config(agent)
            version = agent_version or agent_config.version
        if version:
            args += ["--ak", f"version={version}"]

        # Add dataset
        if Path(dataset).exists():
            args += ["-p", dataset]
        else:
            args += ["-d", dataset]
        if task_include_pattern is not None:
            args += ["-i", task_include_pattern]
        if subagent_policy is not None:
            args += ["--extra-instruction-path", str(subagent_policy)]

        # Add model
        args += ["--model", model]

        # Add agent envvars
        if agent_env is not None:
            for key, value in agent_env.items():
                args += ["--ae", f"{key}={value}"]
        # Add agent kwargs
        if agent_kwargs is not None:
            for key, value in agent_kwargs.items():
                serialized_value = (
                    json.dumps(value, sort_keys=True, separators=(",", ":"))
                    if not isinstance(value, str)
                    else value
                )
                args += ["--ak", f"{key}={serialized_value}"]
        # Add environment
        args += ["--env", environment]
        harbor_parent = os.environ.get("HARBOR_PARENT")
        if environment == "openshift" and harbor_parent:
            args += [
                "--ek",
                f"persistent_env={json.dumps({'HARBOR_PARENT': harbor_parent})}",
            ]
        # Add mounts
        if mounts is not None:
            args += ["--mounts-json", json.dumps(mounts)]

        # Add agent skills using Harbor's repeatable native flag.
        for skill in skills or []:
            args += ["--skill", skill]

        for host in allow_agent_host or []:
            args += ["--allow-agent-host", host]

        # Add number of concurrent tasks when explicitly requested. Omitting the
        # flag lets the Harbor/queue defaults apply.
        if n_concurrent is not None:
            args += ["--n-concurrent", str(n_concurrent)]

        # Add total number of tasks
        if n_tasks is not None:
            args += ["--n-tasks", str(n_tasks)]

        # Add output path args
        if job_name is not None:
            args += ["--job-name", job_name]

        # Add retry configuration
        retries = max_retries if max_retries is not None else self.DEFAULT_MAX_RETRIES
        includes = retry_include if retry_include is not None else self.DEFAULT_RETRY_INCLUDE
        args += ["--max-retries", str(retries)]
        for exc in includes:
            args += ["--retry-include", exc]

        # Append arbitrary Harbor arguments after generated configuration.
        args += extra_harbor_args or []

        # Execute the job
        cmd = ["harbor", "run", "--debug", *args]
        if os.environ.get("CAB_PAUSE_REQUEST_PATH"):
            from coding_agent_bench.preemption import PAUSE_PLUGIN

            cmd += ["--plugin", PAUSE_PLUGIN]

        return cmd

    def build(
        self,
        agent: str,
        dataset: str,
        model_name: str,
        server_url: str,
        environment: Literal["docker", "openshift"],
        dataset_pattern: str = None,
        n_concurrent: int | None = 1,
        n_tasks: int = None,
        model_max_len: int | None = None,
        job_name: str = "default",
        agent_version: str = None,
        max_retries: int = None,
        retry_include: list[str] = None,
        skills: list[str] = None,
        subagents: list[str | Path] | None = None,
        subagent_policy: str | Path | None = None,
        subagent_providers: list[str | Path | dict] | None = None,
        extra_harbor_args: list[str] = None,
        api_key: str | None = None,
        **kwargs,
    ) -> tuple[list[str], Path]:
        """
        Run a harbor job.

        Returns:
            list[str]: Constructed command for the job.
            Path: Path to the job output directory.
        """
        if environment not in ["docker", "openshift"]:
            raise ValueError(f"Invalid environment: {environment}")
        if (
            subagents
            or subagent_policy is not None
            or subagent_providers
        ) and agent != SupportedAgent.opencode:
            raise ValueError("Subagents are only supported with --agent opencode")
        if (subagent_policy is not None or subagent_providers) and not subagents:
            raise ValueError(
                "--subagent-policy and --subagent-provider require at least one --subagent"
            )
        job_path = self._safe_job_path(job_name)
        if model_max_len is None:
            # Keep model-specific limits in the queue's ModelConfig registry rather
            # than requiring every caller to duplicate them in its request.
            from coding_agent_bench.models import MODEL_REGISTRY

            model_config = MODEL_REGISTRY.get(model_name)
            model_max_len = model_config.model_max_len if model_config else 262000

        agent_config = get_agent_config(agent)
        api_key = api_key or os.environ.get(MODEL_API_KEY_ENV)
        provider_definitions = load_subagent_providers(
            subagent_providers,
            primary_provider_id=primary_provider_id(server_url),
        )
        extra_allowed_hosts = list(
            dict.fromkeys(
                host
                for host in (
                    provider.network_host() for provider in provider_definitions
                )
                if host is not None
            )
        )
        result = agent_config.configure(
            model_name=model_name,
            server_url=server_url,
            model_max_len=model_max_len,
            subagents=subagents,
            subagent_policy=subagent_policy,
            subagent_providers=subagent_providers,
            api_key=api_key,
            **kwargs,
        )
        if api_key:
            # Keep the request-scoped credential resolvable by agents that use
            # config-time environment substitution, such as OpenCode. The
            # template (rather than the raw value) keeps the key out of the
            # persisted command and process argv; Harbor resolves it from the
            # process environment at agent creation.
            result.agent_env = {
                **(result.agent_env or {}),
                MODEL_API_KEY_ENV: "${" + MODEL_API_KEY_ENV + "}",
            }

        created_policy = False
        if subagent_policy is None:
            effective_subagent_policy = None
        elif environment == "openshift":
            # Resume runs `harbor jobs resume` against artifacts in the job dir;
            # keeping the policy there lets S3 restore it with the rest of the job.
            effective_subagent_policy, created_policy = self._persist_job_policy(
                subagent_policy, job_path
            )
        else:
            effective_subagent_policy = materialize_inline_policy(subagent_policy)
        if environment == "openshift" and subagent_policy is not None:
            metadata = (
                (result.agent_kwargs or {})
                .get("subagent_metadata", {})
                .get("escalation_policy", {})
                or {}
            )
            recorded = metadata.get("sha256")
            persisted = hashlib.sha256(
                effective_subagent_policy.read_bytes()
            ).hexdigest()
            if recorded != persisted:
                if created_policy:
                    effective_subagent_policy.unlink(missing_ok=True)
                raise ValueError(
                    "Subagent policy changed during job setup; retry the run"
                )
        try:
            cmd = self._build_command(
                agent=agent,
                dataset=dataset,
                model=result.model,
                environment=environment,
                mounts=result.mounts,
                n_concurrent=n_concurrent,
                agent_env=result.agent_env,
                agent_kwargs=result.agent_kwargs,
                task_include_pattern=dataset_pattern,
                n_tasks=n_tasks,
                job_name=job_name,
                agent_version=agent_version,
                max_retries=max_retries,
                retry_include=retry_include,
                skills=skills,
                subagent_policy=effective_subagent_policy,
                allow_agent_host=extra_allowed_hosts,
                extra_harbor_args=extra_harbor_args,
            )
        except Exception:
            if created_policy and effective_subagent_policy is not None:
                effective_subagent_policy.unlink(missing_ok=True)
            elif (
                subagent_policy is not None
                and str(subagent_policy).startswith(SUBAGENT_POLICY_INLINE_PREFIX)
            ):
                effective_subagent_policy.unlink(missing_ok=True)
            raise

        return cmd, job_path
