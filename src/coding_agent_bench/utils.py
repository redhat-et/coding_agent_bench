import os
import re
import shlex
from pathlib import Path

from harbor.skills import resolve_repo_source

from coding_agent_bench.providers import MODEL_API_KEY_ENV
from coding_agent_bench.subagents import ALLOWED_PROVIDER_API_KEY_ENVS

_ENV_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
DEFAULT_STORAGE_ENDPOINT_URL = "http://harbor-storage:9000"
SENSITIVE_ENV_KEYS = frozenset(
    {
        "CAB_MODEL_API_KEY",
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_AUTH_TOKEN",
        "AWS_ACCESS_KEY_ID",
        "AWS_SECRET_ACCESS_KEY",
        "AZURE_API_KEY",
        "DEEPSEEK_API_KEY",
        "GEMINI_API_KEY",
        "GITHUB_TOKEN",
        "GOOGLE_API_KEY",
        "GROQ_API_KEY",
        "LLAMA_API_KEY",
        "MISTRAL_API_KEY",
        "OPENAI_API_KEY",
        "OPENCODE_API_KEY",
        "OPENROUTER_API_KEY",
        "XAI_API_KEY",
    }
)
SENSITIVE_JSON_KEYS = SENSITIVE_ENV_KEYS | {
    "apiKey",
    "Authorization",
    "X-API-Key",
    "X-Auth",
}
# Display-only policy: env/command output can contain arbitrary customer key
# names, so redact anything that looks credential-bearing. This is deliberately
# broader than the exact JSON keys used for structured report redaction.
_SENSITIVE_DISPLAY_KEY_RE = re.compile(
    r"(KEY|SECRET|TOKEN|PASSWORD|CREDENTIAL|AUTH)", re.IGNORECASE
)
# Keep policy explicit and small. Harbor options are otherwise forwarded
# dynamically; add a flag name here only when CAB must prevent passthrough.
BLOCKED_HARBOR_FLAGS: frozenset[str] = frozenset(
    {
        # CAB owns these Harbor options because they determine orchestration,
        # model selection, task input, result storage, and job plugins.
        "--env",
        "-e",
        "--model",
        "-m",
        "--path",
        "-p",
        "--dataset",
        "-d",
        "--mounts-json",
        "--plugin",
        "--jobs-dir",
        "-o",
    }
)
# Harbor options that CAB now generates from its own validated configuration.
# They are blocked only for queue/API passthrough, where the requester is not
# trusted with network policy or instruction-file access; local CLI runs keep
# the existing passthrough behavior.
CAB_OWNED_HARBOR_FLAGS: frozenset[str] = frozenset(
    {
        "--extra-instruction-path",
        "--allow-agent-host",
    }
)
# Agent kwargs that select CAB-owned configuration or read files inside the
# Harbor worker pod. They are reserved for queue/API passthrough only.
RESERVED_AGENT_KWARGS: frozenset[str] = frozenset(
    {
        "opencode_config",
        "subagent_metadata",
        "version",
        "prompt_template_path",
    }
)
# Agent environment variables that configure OpenCode itself. They are reserved
# for queue/API passthrough only.
RESERVED_AGENT_ENVS: frozenset[str] = (
    frozenset(
        {
            MODEL_API_KEY_ENV,
            "OPENCODE_CONFIG",
            "OPENCODE_CONFIG_CONTENT",
            "OPENCODE_CONFIG_DIR",
            # Transport/TLS and code-loading knobs can redirect or intercept
            # credential-bearing traffic or execute caller-supplied code.
            "ALL_PROXY",
            "BASH_ENV",
            "CURL_CA_BUNDLE",
            "ENV",
            "GIT_SSL_NO_VERIFY",
            "HTTPS_PROXY",
            "HTTP_PROXY",
            "LD_LIBRARY_PATH",
            "LD_PRELOAD",
            "NODE_EXTRA_CA_CERTS",
            "NODE_OPTIONS",
            "NODE_TLS_REJECT_UNAUTHORIZED",
            "NO_PROXY",
            "REQUESTS_CA_BUNDLE",
            "SSL_CERT_DIR",
            "SSL_CERT_FILE",
            "all_proxy",
            "http_proxy",
            "https_proxy",
            "no_proxy",
        }
    )
    # Reserve every subagent provider credential name so queue passthrough cannot alias
    # operator material into the task environment or the primary key slot.
    | ALLOWED_PROVIDER_API_KEY_ENVS
)
_AGENT_KWARG_FLAGS = frozenset({"--ak", "--agent-kwarg"})
_AGENT_ENV_FLAGS = frozenset({"--ae", "--agent-env"})


def storage_endpoint_url() -> str:
    """Return the configured storage API endpoint, with an in-cluster default."""
    configured = os.environ.get("STORAGE_ENDPOINT_URL", "").strip().rstrip("/")
    return configured or DEFAULT_STORAGE_ENDPOINT_URL


def cmd_to_string(cmd: list[str]):
    """Format a bash command as a string."""
    cmd_string = shlex.join(redact_command_for_display(cmd))
    return cmd_string


def _is_sensitive_key(key: str) -> bool:
    """Exact/case-insensitive known credential key for structured redaction."""
    if key in SENSITIVE_JSON_KEYS or key.upper() in SENSITIVE_ENV_KEYS:
        return True
    normalized = key.lower().replace("-", "_")
    return normalized in {
        "apikey",
        "api_key",
        "authorization",
        "x_api_key",
        "x_auth",
        "token",
        "access_token",
        "auth_token",
        "id_token",
        "refresh_token",
        "secret",
        "password",
        "credential",
        "credentials",
    }


def _is_sensitive_display_key(key: str) -> bool:
    """Broader display-only policy for commands and environment exports."""
    return _is_sensitive_key(key) or bool(_SENSITIVE_DISPLAY_KEY_RE.search(key))


def _redact_command_argument(argument: str) -> str:
    if "=" not in argument:
        return argument
    key, value = argument.split("=", 1)
    if _is_sensitive_display_key(key):
        return f"{key}=<redacted>"
    if key in {"OPENCODE_CONFIG_CONTENT", "opencode_config"}:
        sensitive_keys = "|".join(
            re.escape(key) for key in sorted(SENSITIVE_JSON_KEYS, key=str.lower)
        )
        redacted_value = re.sub(
            rf'("(?:{sensitive_keys})"\s*:\s*")[^"]+(")',
            r"\1<redacted>\2",
            value,
        )
        return f"{key}={redacted_value}"
    return argument


def redact_command_for_display(cmd: list[str]) -> list[str]:
    """Redact credential-bearing values before rendering a command."""
    return [_redact_command_argument(argument) for argument in cmd]


def validate_remote_skill_sources(skills: list[str] | None) -> None:
    """Require remotely executed skills to use Harbor-supported Git sources."""
    for skill in skills or []:
        try:
            if skill.startswith((".", "/", "~")) or Path(skill).exists():
                raise ValueError
            resolve_repo_source(skill)
        except ValueError as exc:
            raise ValueError(
                f"Remote skill source {skill!r} is not a Git source. "
                "Use org/name[@ref] or an HTTP(S) Git URL; local paths are "
                "only supported for locally orchestrated runs."
            ) from exc


def is_stage_environment() -> bool:
    """Return True if the application is running in stage environment."""
    environment = os.environ.get("ENVIRONMENT", "").lower()
    if environment not in {"prod", "stage"}:
        raise ValueError("ENVIRONMENT must be set to either 'prod' or 'stage'")
    return environment == "stage"


def parse_envs(envs: str | list[str] | None) -> dict[str, str]:
    """Parse repeatable `key=value` entries into a dict.

    Each entry may itself be a comma-separated `key=value,key=value` string,
    preserving the original single-flag form. Later entries override earlier
    ones on key collision.
    """
    if not envs:
        return {}
    entries = [envs] if isinstance(envs, str) else envs
    parsed = {}
    for entry in entries:
        for pair in entry.split(","):
            pair = pair.strip()
            if not pair:
                continue
            if "=" not in pair:
                raise ValueError(f"Invalid --envs entry (expected key=value): {pair!r}")
            key, value = pair.split("=", 1)
            key = key.strip()
            if not _ENV_KEY_RE.match(key):
                raise ValueError(
                    f"Invalid --envs entry (variable name must match [A-Za-z_][A-Za-z0-9_]*): {pair!r}"
                )
            parsed[key] = value
    return parsed


def parse_extra_harbor_lines(lines: list[str] | None) -> list[str]:
    """Split frontend/API Harbor flag lines into command-line tokens."""
    tokens: list[str] = []
    for line in lines or []:
        try:
            tokens.extend(shlex.split(line))
        except ValueError as exc:
            raise ValueError(f"Invalid extra Harbor flags line {line!r}: {exc}") from exc
    return tokens


def harbor_flag_name(token: str) -> str | None:
    """Return an option's name, excluding an optional ``=value`` suffix."""
    if not token.startswith("-") or token == "-":
        return None
    if token.startswith("--"):
        return token.split("=", 1)[0]
    return token[:2]


def _agent_option_value(
    token: str, tokens: list[str], index: int
) -> str | None:
    """Return the KEY=VALUE payload following an ``--ak``/``--ae`` token."""
    if "=" in token:
        return token.split("=", 1)[1]
    if index + 1 < len(tokens):
        return tokens[index + 1]
    return None


def validate_extra_harbor_flags(
    tokens: list[str],
    cab_flags: set[str] | frozenset[str],
    *,
    strict: bool = False,
) -> None:
    """Reject blocked Harbor flags and duplicate CAB-owned options.

    ``strict`` is used for the queue API, where requesters are potentially
    untrusted. It additionally blocks Harbor options and agent kwargs/envs that
    CAB owns or that can read files in the Harbor worker pod. Local CLI runs use
    the default permissive mode.
    """
    for index, token in enumerate(tokens):
        flag = harbor_flag_name(token)
        if flag is None:
            continue
        if flag in BLOCKED_HARBOR_FLAGS:
            raise ValueError(f"Harbor flag {flag!r} is blocked from passthrough")
        if flag in cab_flags:
            raise ValueError(
                f"Harbor flag {flag!r} is already supported by coding-agent-bench"
            )
        if not strict:
            continue
        if flag in CAB_OWNED_HARBOR_FLAGS:
            raise ValueError(
                f"Harbor flag {flag!r} is managed by coding-agent-bench"
            )
        if flag in _AGENT_KWARG_FLAGS or flag in _AGENT_ENV_FLAGS:
            value = _agent_option_value(token, tokens, index)
            key = value.split("=", 1)[0].strip() if value else None
            reserved = (
                RESERVED_AGENT_KWARGS
                if flag in _AGENT_KWARG_FLAGS
                else RESERVED_AGENT_ENVS
            )
            if key in reserved:
                raise ValueError(
                    f"Agent option {key!r} is managed by coding-agent-bench"
                )
            if value is not None and ("$" in value or "{env:" in value):
                raise ValueError(
                    f"Agent option {key!r} must not use environment interpolation"
                )


def envs_to_export_lines(envs: dict[str, str]) -> str:
    """Format env vars as display-only `export KEY=VALUE` lines.

    Values under credential-like names are redacted; non-sensitive experimental
    variables remain visible.
    """
    return "\n".join(
        f"export {key}="
        + (
            "<redacted>"
            if _is_sensitive_display_key(key)
            else shlex.quote(value)
        )
        for key, value in envs.items()
    )
