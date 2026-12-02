from __future__ import annotations

import base64
import binascii
import copy
import hashlib
import ipaddress
import json
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

import yaml

from coding_agent_bench.providers import MODEL_API_KEY_ENV, is_openrouter


SUBAGENT_INLINE_PREFIX = "opencode-subagent:"
SUBAGENT_POLICY_INLINE_PREFIX = "opencode-subagent-policy:"
SUBAGENT_PROVIDER_INLINE_PREFIX = "opencode-subagent-provider:"
SUBAGENT_POLICY_FILENAME = "subagent-policy.md"
# Non-secret per-job authorization binding forwarded to the task pod. It lets
# the pod prove the restored provider graph matches what was authorized without
# exposing the operator's global policy allowlists.
PROVIDER_POLICY_SHA256_ENV = "CAB_PROVIDER_POLICY_SHA256"
MAX_SUBAGENT_PAYLOAD_BYTES = 1024 * 1024
_NAME_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_MODEL_RE = re.compile(r"^[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.:@-]+)+$")
_MODEL_ID_RE = re.compile(r"^[A-Za-z0-9_.:@-]+(?:/[A-Za-z0-9_.:@-]+)*$")
_ENV_VAR_NAME = r"[A-Za-z_][A-Za-z0-9_]*"
_ENV_INTERPOLATION_RE = re.compile(rf"^\{{env:({_ENV_VAR_NAME})\}}$")
_ENV_REFERENCE_RE = re.compile(rf"\{{env:({_ENV_VAR_NAME})\}}")
SENSITIVE_PROVIDER_FIELD_RE = re.compile(
    r"(?:^|[_\-])"
    r"(?:api[_\-]?key|access[_\-]?token|auth(?:orization)?|token|"
    r"secret(?:[_\-]?key)?|client[_\-]?secret|password)"
    r"(?:$|[_\-])",
    re.IGNORECASE,
)
# Legacy configs may use explicit non-secret placeholders for no-auth local
# providers. Real literal credentials remain rejected.
_NON_SECRET_CREDENTIAL_PLACEHOLDERS = frozenset(
    {"", "NONE", "sk-no-key-required"}
)
# Recognise camelCase credential names that do not start a field name, e.g.
# ``openaiApiKey``. This must not match benign options such as ``maxTokens``.
_CREDENTIAL_FIELD_SUFFIXES = (
    "apikey",
    "accesstoken",
    "authtoken",
    "refreshtoken",
    "idtoken",
    "authorization",
    "secret",
    "secretkey",
    "clientsecret",
    "password",
)
ALLOWED_PROVIDER_API_KEY_ENVS = frozenset(
    {
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_AUTH_TOKEN",
        "AZURE_API_KEY",
        "DEEPSEEK_API_KEY",
        "GEMINI_API_KEY",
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
PROVIDER_ALLOWED_HOSTS_ENV = "CAB_PROVIDER_ALLOWED_HOSTS"
PROVIDER_CREDENTIAL_HOSTS_ENV = "CAB_PROVIDER_CREDENTIAL_HOSTS"
PROVIDER_ALLOWED_NPM_ENV = "CAB_PROVIDER_ALLOWED_NPM_PACKAGES"
TRUSTED_PRIMARY_HOSTS_ENV = "CAB_TRUSTED_PRIMARY_HOSTS"
# Strict/queue mode only installs known OpenCode provider packages. Operators
# can override this list explicitly.
DEFAULT_PROVIDER_NPM_PACKAGES = frozenset(
    {
        "@ai-sdk/anthropic",
        "@ai-sdk/azure",
        "@ai-sdk/deepseek",
        "@ai-sdk/google",
        "@ai-sdk/groq",
        "@ai-sdk/mistral",
        "@ai-sdk/openai",
        "@ai-sdk/openai-compatible",
        "@ai-sdk/xai",
        "@openrouter/ai-sdk-provider",
    }
)
_NPM_PACKAGE_RE = re.compile(
    r"^(@[A-Za-z0-9][A-Za-z0-9._-]*/)?"
    r"[A-Za-z0-9][A-Za-z0-9._-]*(@[A-Za-z0-9._-]+)?$"
)
# Providers whose canonical host can be inferred when no baseURL is supplied.
DEFAULT_PROVIDER_HOSTS = {
    "anthropic": "api.anthropic.com",
    "deepseek": "api.deepseek.com",
    "google": "generativelanguage.googleapis.com",
    "groq": "api.groq.com",
    "mistral": "api.mistral.ai",
    "openai": "api.openai.com",
    "openrouter": "openrouter.ai",
    "xai": "api.x.ai",
}
# Credential environment variables may only be sent to these hosts unless the
# operator overrides them through CAB_PROVIDER_CREDENTIAL_HOSTS.
DEFAULT_CREDENTIAL_HOSTS = {
    "ANTHROPIC_API_KEY": frozenset({"api.anthropic.com"}),
    "ANTHROPIC_AUTH_TOKEN": frozenset({"api.anthropic.com"}),
    "DEEPSEEK_API_KEY": frozenset({"api.deepseek.com"}),
    "GEMINI_API_KEY": frozenset({"generativelanguage.googleapis.com"}),
    "GOOGLE_API_KEY": frozenset({"generativelanguage.googleapis.com"}),
    "GROQ_API_KEY": frozenset({"api.groq.com"}),
    "MISTRAL_API_KEY": frozenset({"api.mistral.ai"}),
    "OPENAI_API_KEY": frozenset({"api.openai.com"}),
    "OPENROUTER_API_KEY": frozenset({"openrouter.ai"}),
    "XAI_API_KEY": frozenset({"api.x.ai"}),
}
_FRONTMATTER_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*\n?", re.DOTALL)


@dataclass(frozen=True)
class SubagentDefinition:
    name: str
    description: str
    mode: str
    model: str | None
    prompt: str
    metadata: dict[str, Any]
    markdown: str
    source: str
    sha256: str

    def to_opencode_config(self) -> dict[str, Any]:
        config = dict(self.metadata)
        config.pop("name", None)
        config["prompt"] = self.prompt
        return config

    def to_metadata(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "model": self.model,
            "source": self.source,
            "markdown_sha256": self.sha256,
        }


@dataclass(frozen=True)
class SubagentProviderDefinition:
    name: str
    config: dict[str, Any]
    source: str
    sha256: str

    def to_metadata(self) -> dict[str, str]:
        return {
            "name": self.name,
            "source": self.source,
            "sha256": self.sha256,
            "configuration_sha256": self.configuration_sha256(),
        }

    def to_policy_metadata(self) -> dict[str, Any]:
        """Return authorization metadata only; never option or header values."""
        options = self.config.get("options") or {}
        endpoint = options.get("baseURL")
        if endpoint is not None:
            parsed = validate_provider_endpoint(endpoint)
            host = parsed.hostname.rstrip(".").lower()
            scheme = parsed.scheme
            port = parsed.port
        else:
            host = DEFAULT_PROVIDER_HOSTS.get(self.name)
            scheme = "https"
            port = None
        return {
            "name": self.name,
            "npm": self.config.get("npm"),
            "host": host,
            "scheme": scheme,
            "port": port,
            "credential_envs": sorted(self.required_api_key_envs()),
        }

    def configuration_sha256(self) -> str:
        canonical = dict(self.config)
        options = canonical.get("options")
        if isinstance(options, dict):
            options = dict(options)
            options.pop("baseURL", None)
            canonical["options"] = options
        return hashlib.sha256(
            json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()

    def network_host(self) -> str | None:
        endpoint = (self.config.get("options") or {}).get("baseURL")
        if endpoint is None:
            return None
        return validate_provider_endpoint(endpoint).hostname

    def required_api_key_envs(self) -> frozenset[str]:
        return _required_provider_envs(self.config.get("options"))


def _decode_inline(value: str, prefix: str) -> bytes:
    if not value.startswith(prefix):
        raise ValueError(f"Invalid inline subagent payload: {value!r}")
    try:
        return base64.b64decode(value[len(prefix) :], validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("Invalid inline subagent payload encoding") from exc


def _read_subagent(source: str | Path) -> tuple[str, str, bytes]:
    value = str(source)
    if value.startswith(SUBAGENT_INLINE_PREFIX):
        payload = _decode_inline(value, SUBAGENT_INLINE_PREFIX)
        return "<inline remote payload>", _decode_payload(payload), payload
    path = Path(value)
    if not path.is_file():
        raise ValueError(f"OpenCode subagent file not found: {path}")
    payload = path.read_bytes()
    return str(path.resolve()), _decode_payload(payload), payload


def _parse_host_entry(entry: str) -> tuple[str, int | None]:
    """Parse an operator host entry (``host`` or ``host:port``/``[v6]:port``)."""
    value = entry.strip().lower().rstrip(".")
    if not value:
        raise ValueError("Provider host entries must not be empty")
    if "*" in value or "://" in value or "/" in value:
        raise ValueError(f"Invalid provider host entry: {entry!r}")
    port: int | None = None
    if value.startswith("["):
        end = value.find("]")
        if end < 0:
            raise ValueError(f"Invalid provider host entry: {entry!r}")
        host = value[1:end]
        remainder = value[end + 1 :]
        if remainder:
            if not remainder.startswith(":"):
                raise ValueError(f"Invalid provider host entry: {entry!r}")
            port = _parse_host_port(remainder[1:], entry)
    elif value.count(":") == 1:
        host, port_text = value.split(":", 1)
        port = _parse_host_port(port_text, entry)
    else:
        host = value
    if not host or not re.fullmatch(r"[a-z0-9_.:-]+", host):
        raise ValueError(f"Invalid provider host entry: {entry!r}")
    return host, port


def _parse_host_port(value: str, entry: str) -> int:
    if not value.isdigit():
        raise ValueError(f"Invalid provider host entry: {entry!r}")
    port = int(value)
    if not 1 <= port <= 65535:
        raise ValueError(f"Invalid provider host entry: {entry!r}")
    return port


def _operator_hosts(
    env_name: str,
) -> tuple[tuple[str, int | None], ...] | None:
    """Parse a comma-separated operator host allowlist; None when unset."""
    raw = os.environ.get(env_name)
    if raw is None:
        return None
    if not raw.strip():
        raise ValueError(f"{env_name} must contain at least one host")
    entries = tuple(
        _parse_host_entry(part) for part in raw.split(",") if part.strip()
    )
    if not entries:
        raise ValueError(f"{env_name} must contain at least one host")
    return entries


def _provider_allowed_hosts() -> tuple[tuple[str, int | None], ...] | None:
    """Return the operator endpoint allowlist, or None for public-HTTPS policy."""
    return _operator_hosts(PROVIDER_ALLOWED_HOSTS_ENV)


def _trusted_primary_hosts() -> tuple[tuple[str, int | None], ...] | None:
    """Return operator-approved primary model-server hosts, or None."""
    return _operator_hosts(TRUSTED_PRIMARY_HOSTS_ENV)


def is_trusted_primary_endpoint(server_url: str | None) -> bool:
    """Whether operator-managed credentials may be injected for this primary.

    OpenRouter and Nebius placeholders are operator-controlled. Other primary
    endpoints must be explicitly listed in CAB_TRUSTED_PRIMARY_HOSTS.
    """
    if not isinstance(server_url, str) or not server_url.strip():
        return False
    if is_openrouter(server_url):
        return True
    if server_url.lower().startswith("nebius-"):
        return True
    try:
        parsed = urlsplit(server_url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            return False
        port = parsed.port
    except ValueError:
        return False
    entries = _trusted_primary_hosts()
    if entries is None:
        return False
    return _host_allowed(parsed.hostname, parsed.scheme, port, entries)


def _provider_npm_packages() -> frozenset[str]:
    """Return the strict-mode provider npm allowlist."""
    raw = os.environ.get(PROVIDER_ALLOWED_NPM_ENV)
    if raw is None:
        return DEFAULT_PROVIDER_NPM_PACKAGES
    packages = frozenset(part.strip() for part in raw.split(",") if part.strip())
    if not packages:
        raise ValueError(f"{PROVIDER_ALLOWED_NPM_ENV} must contain at least one package")
    for package in packages:
        if not _NPM_PACKAGE_RE.fullmatch(package):
            raise ValueError(
                f"{PROVIDER_ALLOWED_NPM_ENV} contains an invalid package name"
            )
    return packages


def _validate_provider_npm_package(name: str, package: str) -> None:
    allowed = _provider_npm_packages()
    if package not in allowed:
        raise ValueError(
            f"OpenCode provider {name!r} uses npm package {package!r}, which is "
            f"not approved for queue submissions ({PROVIDER_ALLOWED_NPM_ENV})"
        )


def _host_allowed(
    host: str,
    scheme: str,
    port: int | None,
    entries: tuple[tuple[str, int | None], ...],
) -> bool:
    effective_port = port if port is not None else (443 if scheme == "https" else 80)
    normalized = host.rstrip(".").lower()
    return any(
        entry_host == normalized and (entry_port is None or entry_port == effective_port)
        for entry_host, entry_port in entries
    )


def _credential_host_bindings() -> dict[str, frozenset[str]]:
    """Return credential-env-to-host bindings, with operator overrides."""
    bindings = {
        variable: frozenset(hosts)
        for variable, hosts in DEFAULT_CREDENTIAL_HOSTS.items()
    }
    raw = os.environ.get(PROVIDER_CREDENTIAL_HOSTS_ENV)
    if raw is None:
        return bindings
    try:
        document = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"{PROVIDER_CREDENTIAL_HOSTS_ENV} must be a JSON object"
        ) from exc
    if not isinstance(document, dict):
        raise ValueError(f"{PROVIDER_CREDENTIAL_HOSTS_ENV} must be a JSON object")
    for variable, hosts in document.items():
        if not isinstance(variable, str) or not re.fullmatch(_ENV_VAR_NAME, variable):
            raise ValueError(
                f"{PROVIDER_CREDENTIAL_HOSTS_ENV} contains an invalid variable name"
            )
        if not isinstance(hosts, list) or not all(
            isinstance(host, str) for host in hosts
        ):
            raise ValueError(
                f"{PROVIDER_CREDENTIAL_HOSTS_ENV} values must be lists of hosts"
            )
        bindings[variable] = frozenset(
            _parse_host_entry(host)[0] for host in hosts
        )
    return bindings


def _checked_provider_env(field: str | None, variable: str) -> str:
    if variable not in ALLOWED_PROVIDER_API_KEY_ENVS:
        if field is None:
            raise ValueError(
                "OpenCode provider references an unsupported credential "
                "environment variable"
            )
        raise ValueError(
            f"OpenCode provider field {field!r} references an unsupported "
            "credential environment variable"
        )
    return variable


def _is_credential_field(key: str) -> bool:
    if SENSITIVE_PROVIDER_FIELD_RE.search(key):
        return True
    normalized = re.sub(r"[^a-z0-9]", "", key.lower())
    return any(normalized.endswith(suffix) for suffix in _CREDENTIAL_FIELD_SUFFIXES)


def _is_private_or_reserved_literal(host: str) -> bool:
    try:
        parsed = ipaddress.ip_address(host)
    except ValueError:
        return False
    return not parsed.is_global


def _validate_static_endpoint_policy_parts(host: str, scheme: str) -> None:
    if scheme != "https":
        raise ValueError(
            "OpenCode provider endpoint is not permitted: Server URL must use "
            "https scheme for non-allowlisted hosts"
        )
    host = host.rstrip(".").lower()
    if _is_private_or_reserved_literal(host):
        raise ValueError(
            "OpenCode provider endpoint is not permitted: host is a private or "
            "reserved address"
        )
    if host == "localhost" or host.endswith(".localhost") or host.endswith(".local"):
        raise ValueError(
            "OpenCode provider endpoint is not permitted: local hostnames are "
            "not allowed"
        )


def validate_provider_endpoint(
    endpoint: str,
    *,
    strict: bool = False,
    allowed_hosts: tuple[tuple[str, int | None], ...] | None = None,
    resolve_dns: bool = True,
):
    """Validate an OpenCode provider HTTP(S) endpoint.

    ``strict`` is used for queue/API submissions. If the operator configured an
    allowlist, only those hosts are accepted (which permits private/HTTP
    endpoints). Otherwise the endpoint must be public HTTPS, reusing the model
    server host policy. Local CLI runs keep the permissive default.
    """
    if not isinstance(endpoint, str) or not endpoint.strip():
        raise ValueError("OpenCode provider endpoint must be an HTTP(S) URL")
    parsed = urlsplit(endpoint)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("OpenCode provider endpoint must be an HTTP(S) URL")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("OpenCode provider endpoint must not contain credentials")
    if parsed.query or parsed.fragment:
        raise ValueError("OpenCode provider endpoint must not contain a query or fragment")
    if "*" in unquote(parsed.hostname) or "*" in unquote(parsed.path):
        raise ValueError("OpenCode provider endpoint must not contain wildcards")
    if "{" in endpoint or "}" in endpoint:
        raise ValueError(
            "OpenCode provider endpoint must not contain interpolation markers"
        )
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("OpenCode provider endpoint contains an invalid port") from exc
    if port == 0:
        raise ValueError("OpenCode provider endpoint port must be between 1 and 65535")
    if strict:
        host = parsed.hostname.rstrip(".").lower()
        entries = (
            allowed_hosts
            if allowed_hosts is not None
            else _provider_allowed_hosts()
        )
        if entries is not None:
            if not _host_allowed(host, parsed.scheme, port, entries):
                raise ValueError(
                    f"OpenCode provider endpoint host {host!r} is not approved "
                    f"by {PROVIDER_ALLOWED_HOSTS_ENV}"
                )
        elif resolve_dns:
            # Reuse the model-server policy so private, loopback, link-local and
            # reserved addresses cannot be submitted through the queue API.
            from coding_agent_bench.intake.validation import validate_server_url

            errors = validate_server_url(endpoint, require_https=True)
            if errors:
                raise ValueError(
                    "OpenCode provider endpoint is not permitted: "
                    + "; ".join(errors)
                )
        else:
            # Resume-time authorization: avoid DNS while re-checking static
            # scheme/address policy. The endpoint was fully validated at submit.
            _validate_static_endpoint_policy_parts(
                parsed.hostname, parsed.scheme
            )
    return parsed


def _required_provider_envs(
    value: Any, *, field: str | None = None
) -> frozenset[str]:
    """Return credential environment variables referenced by provider options.

    Credential-named fields must be a single ``{env:VARIABLE}`` reference.
    References in other string values (for example an ``X-Auth`` header) are
    collected too, and every variable is still checked against the allowlist.
    """
    required: set[str] = set()
    if isinstance(value, dict):
        for key, item in value.items():
            key_text = str(key)
            if _is_credential_field(key_text):
                if not isinstance(item, str):
                    raise ValueError(
                        f"OpenCode provider credential field {key!r} must be a string"
                    )
                match = _ENV_INTERPOLATION_RE.fullmatch(item)
                if match is None:
                    if item in _NON_SECRET_CREDENTIAL_PLACEHOLDERS:
                        continue
                    raise ValueError(
                        f"OpenCode provider credential field {key!r} must use "
                        "{{env:VARIABLE_NAME}} without a literal secret"
                    )
                required.add(_checked_provider_env(key_text, match.group(1)))
            else:
                required.update(_required_provider_envs(item, field=key_text))
    elif isinstance(value, list):
        for item in value:
            required.update(_required_provider_envs(item, field=field))
    elif isinstance(value, str):
        for match in _ENV_REFERENCE_RE.finditer(value):
            required.add(_checked_provider_env(field, match.group(1)))
    return frozenset(required)


def required_provider_envs_for_config(
    opencode_config: Any,
) -> frozenset[str]:
    """Return credential names referenced by a persisted OpenCode config."""
    if isinstance(opencode_config, str):
        try:
            opencode_config = json.loads(opencode_config)
        except json.JSONDecodeError as exc:
            raise ValueError("Invalid OpenCode configuration JSON") from exc
    if not isinstance(opencode_config, dict):
        raise ValueError("OpenCode configuration must be an object")
    providers = opencode_config.get("provider") or {}
    if not isinstance(providers, dict):
        raise ValueError("OpenCode providers must be a mapping")
    required: set[str] = set()
    for provider in providers.values():
        if isinstance(provider, dict):
            options = provider.get("options") or {}
            required.update(_required_provider_envs(options))
    return frozenset(required)


def _effective_provider_host(name: str, options: dict[str, Any]) -> str | None:
    endpoint = options.get("baseURL")
    if endpoint is not None:
        parsed = validate_provider_endpoint(endpoint)
        return parsed.hostname.rstrip(".").lower()
    return DEFAULT_PROVIDER_HOSTS.get(name)


def _validate_credential_hosts(
    provider_name: str, required: frozenset[str], host: str | None
) -> None:
    """Fail closed unless each referenced credential is bound to the endpoint."""
    if not required:
        return
    bindings = _credential_host_bindings()
    for variable in sorted(required):
        allowed = bindings.get(variable, frozenset())
        if host is None:
            raise ValueError(
                f"OpenCode provider {provider_name!r} references {variable} "
                "without a baseURL; strict validation cannot bind the credential "
                "to a host"
            )
        if not allowed:
            raise ValueError(
                f"OpenCode provider {provider_name!r} references {variable}, "
                "which is not authorized for any provider host; configure "
                f"{PROVIDER_CREDENTIAL_HOSTS_ENV}"
            )
        if host not in allowed:
            raise ValueError(
                f"OpenCode provider {provider_name!r} references {variable}, "
                f"which may only be sent to {', '.join(sorted(allowed))}; "
                f"endpoint host is {host!r}"
            )


def _decode_payload(payload: bytes) -> str:
    if len(payload) > MAX_SUBAGENT_PAYLOAD_BYTES:
        raise ValueError(
            f"OpenCode subagent payload exceeds {MAX_SUBAGENT_PAYLOAD_BYTES} bytes"
        )
    try:
        return payload.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("OpenCode subagent payload must be UTF-8") from exc


def _parse_frontmatter(markdown: str) -> tuple[dict[str, Any], str]:
    match = _FRONTMATTER_RE.match(markdown)
    if not match:
        raise ValueError("OpenCode subagent must start with YAML frontmatter")
    try:
        metadata = yaml.safe_load(match.group(1))
    except yaml.YAMLError as exc:
        raise ValueError(f"Invalid OpenCode subagent frontmatter: {exc}") from exc
    if not isinstance(metadata, dict):
        raise ValueError("OpenCode subagent frontmatter must be a mapping")
    return metadata, markdown[match.end() :]


def load_subagent_definition(source: str | Path) -> SubagentDefinition:
    source_reference, markdown, payload = _read_subagent(source)
    metadata, prompt = _parse_frontmatter(markdown)

    name = metadata.get("name")
    description = metadata.get("description")
    mode = metadata.get("mode")
    model = metadata.get("model")

    if not isinstance(name, str) or not _NAME_RE.fullmatch(name):
        raise ValueError(
            "OpenCode subagent frontmatter 'name' is required and may contain "
            "only letters, numbers, underscores, and hyphens"
        )
    if not isinstance(description, str) or not description.strip():
        raise ValueError(
            f"OpenCode subagent {name!r} requires a non-empty 'description'"
        )
    if mode != "subagent":
        raise ValueError(
            f"OpenCode subagent {name!r} must set mode: subagent"
        )
    if model is not None and (
        not isinstance(model, str)
        or not model.strip()
        or _MODEL_RE.fullmatch(model) is None
    ):
        raise ValueError(
            f"OpenCode subagent {name!r} model must be in provider/model format"
        )
    if not prompt.strip():
        raise ValueError(f"OpenCode subagent {name!r} requires Markdown instructions")
    if "permission" in metadata and not isinstance(metadata["permission"], dict):
        raise ValueError(
            f"OpenCode subagent {name!r} permission metadata must be a mapping"
        )
    try:
        json.dumps(metadata, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"OpenCode subagent {name!r} frontmatter must contain "
            "JSON-compatible values"
        ) from exc

    return SubagentDefinition(
        name=name,
        description=description,
        mode=mode,
        model=model,
        prompt=prompt,
        metadata=metadata,
        markdown=markdown,
        source=source_reference,
        sha256=hashlib.sha256(payload).hexdigest(),
    )


def load_subagent_definitions(sources: list[str | Path] | None) -> list[SubagentDefinition]:
    definitions: list[SubagentDefinition] = []
    names: set[str] = set()
    for source in sources or []:
        definition = load_subagent_definition(source)
        if definition.name in names:
            raise ValueError(
                f"Duplicate OpenCode subagent name: {definition.name}"
            )
        names.add(definition.name)
        definitions.append(definition)
    return definitions


def _read_provider_document(source: str | Path) -> tuple[str, bytes, str]:
    value = str(source)
    if value.startswith(SUBAGENT_PROVIDER_INLINE_PREFIX):
        payload = _decode_inline(value, SUBAGENT_PROVIDER_INLINE_PREFIX)
        return "<inline remote payload>", payload, _decode_payload(payload)
    path = Path(value)
    if not path.is_file():
        raise ValueError(f"OpenCode subagent provider file not found: {path}")
    payload = path.read_bytes()
    return str(path.resolve()), payload, _decode_payload(payload)


def _parse_provider_document(markdown: str) -> dict[str, Any]:
    try:
        if markdown.lstrip().startswith("{"):
            document = json.loads(markdown)
        else:
            document = yaml.safe_load(markdown)
    except (json.JSONDecodeError, yaml.YAMLError) as exc:
        raise ValueError(f"Invalid OpenCode subagent provider document: {exc}") from exc
    if not isinstance(document, dict):
        raise ValueError("OpenCode subagent provider document must be a mapping")
    return document


def validate_subagent_provider_document(
    document: dict[str, Any],
    *,
    primary_provider_id: str = "vllm",
    strict: bool = False,
    allowed_hosts: tuple[tuple[str, int | None], ...] | None = None,
    resolve_dns: bool = True,
) -> list[SubagentProviderDefinition]:
    """Validate an OpenCode provider mapping without embedding credentials.

    ``primary_provider_id`` is the active primary provider id; it is reserved
    so a reviewer provider cannot overwrite the primary endpoint. ``strict``
    enforces queue/API endpoint and credential-host policy; the document is
    deep-copied so caller-owned request data is never mutated.
    """
    document = copy.deepcopy(document)
    definitions: list[SubagentProviderDefinition] = []
    try:
        json.dumps(document, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            "OpenCode subagent provider document must contain JSON-compatible values"
        ) from exc
    for name, config in document.items():
        if not isinstance(name, str) or not _NAME_RE.fullmatch(name):
            raise ValueError(
                "OpenCode provider names may contain only letters, numbers, "
                "underscores, and hyphens"
            )
        if name == primary_provider_id:
            raise ValueError(
                f"OpenCode provider {primary_provider_id!r} is reserved for the "
                "primary model"
            )
        if not isinstance(config, dict):
            raise ValueError(f"OpenCode provider {name!r} must be a mapping")
        if not isinstance(config.get("npm"), str) or not config["npm"].strip():
            raise ValueError(f"OpenCode provider {name!r} requires a non-empty 'npm'")
        if strict:
            _validate_provider_npm_package(name, config["npm"])
        options = config.get("options", {})
        if not isinstance(options, dict):
            raise ValueError(f"OpenCode provider {name!r} options must be a mapping")
        if "baseURL" in options:
            endpoint = validate_provider_endpoint(
                options["baseURL"],
                strict=strict,
                allowed_hosts=allowed_hosts,
                resolve_dns=resolve_dns,
            )
            if endpoint.path.rstrip("/").endswith("/v1"):
                normalized = options["baseURL"].rstrip("/")
            else:
                normalized = options["baseURL"].rstrip("/") + "/v1"
            options["baseURL"] = normalized
        required_envs = _required_provider_envs(options)
        if MODEL_API_KEY_ENV in required_envs:
            raise ValueError(
                f"OpenCode provider {name!r} may not reference the primary "
                f"credential {MODEL_API_KEY_ENV}; reviewer providers must be "
                "credential-free or use an operator-managed credential"
            )
        if strict:
            host = _effective_provider_host(name, options)
            if options.get("baseURL") is None:
                if host is None:
                    raise ValueError(
                        f"OpenCode provider {name!r} requires a baseURL for "
                        "strict validation"
                    )
                entries = _provider_allowed_hosts()
                if entries is not None and not _host_allowed(
                    host, "https", None, entries
                ):
                    raise ValueError(
                        f"OpenCode provider endpoint host {host!r} is not "
                        f"approved by {PROVIDER_ALLOWED_HOSTS_ENV}"
                    )
            _validate_credential_hosts(name, required_envs, host)
        models = config.get("models")
        if not isinstance(models, dict) or not models:
            raise ValueError(
                f"OpenCode provider {name!r} models must be a non-empty mapping"
            )
        for model_id, model_config in models.items():
            if not isinstance(model_id, str) or not _MODEL_ID_RE.fullmatch(model_id):
                raise ValueError(
                    f"OpenCode provider {name!r} contains an invalid model ID"
                )
            if not isinstance(model_config, dict):
                raise ValueError(
                    f"OpenCode provider {name!r} model {model_id!r} must be a mapping"
                )
            limit = model_config.get("limit")
            if limit is not None:
                if not isinstance(limit, dict):
                    raise ValueError(
                        f"OpenCode provider {name!r} model {model_id!r} limit must be a mapping"
                    )
                for key in ("context", "output"):
                    value = limit.get(key)
                    if value is not None and (type(value) is not int or value < 1):
                        raise ValueError(
                            f"OpenCode provider {name!r} model {model_id!r} "
                            f"{key} limit must be a positive integer"
                        )
        definitions.append(
            SubagentProviderDefinition(
                name=name,
                config=config,
                source="<inline document>",
                sha256=hashlib.sha256(
                    json.dumps(config, sort_keys=True, separators=(",", ":")).encode()
                ).hexdigest(),
            )
        )
    if not definitions:
        raise ValueError("OpenCode subagent provider document must define a provider")
    return definitions


def validate_subagent_configuration(
    definitions: list[SubagentDefinition],
    providers: list[SubagentProviderDefinition],
    primary_model_name: str,
    *,
    primary_provider_id: str = "vllm",
) -> None:
    """Validate the complete OpenCode agent/provider/model graph.

    ``primary_provider_id`` identifies the active primary provider so a
    subagent referencing the primary model is accepted for native OpenAI as
    well as vLLM.
    """
    if not definitions:
        if providers:
            raise ValueError("OpenCode subagent providers require a subagent")
        return
    if not isinstance(primary_model_name, str) or not primary_model_name.strip():
        raise ValueError("OpenCode subagent validation requires a primary model")

    referenced_providers = {
        definition.model.split("/", 1)[0]
        for definition in definitions
        if definition.model is not None
    }
    configured_providers = {provider.name for provider in providers}
    primary_providers = {primary_provider_id}
    if referenced_providers - primary_providers - configured_providers:
        raise ValueError(
            "OpenCode subagent model providers are not configured: "
            + ", ".join(
                sorted(
                    referenced_providers - primary_providers - configured_providers
                )
            )
        )
    if configured_providers - referenced_providers:
        raise ValueError(
            "OpenCode subagent providers are not referenced by a subagent: "
            + ", ".join(sorted(configured_providers - referenced_providers))
        )

    providers_by_name = {provider.name: provider for provider in providers}
    for definition in definitions:
        if definition.model is None:
            continue
        provider_name, model_id = definition.model.split("/", 1)
        if provider_name == primary_provider_id:
            if model_id != primary_model_name:
                raise ValueError(
                    f"OpenCode primary provider does not define subagent model "
                    f"{model_id!r}"
                )
            continue
        provider = providers_by_name[provider_name]
        model_ids = set((provider.config.get("models") or {}).keys())
        if model_id not in model_ids:
            raise ValueError(
                f"OpenCode provider {provider_name!r} does not define subagent "
                f"model {model_id!r}"
            )


def load_subagent_providers(
    sources: list[str | Path | dict[str, Any]] | None,
    *,
    primary_provider_id: str = "vllm",
    strict: bool = False,
    allowed_hosts: tuple[tuple[str, int | None], ...] | None = None,
    resolve_dns: bool = True,
) -> list[SubagentProviderDefinition]:
    definitions: list[SubagentProviderDefinition] = []
    names: set[str] = set()
    for source in sources or []:
        if isinstance(source, dict):
            source_payload = json.dumps(
                source, sort_keys=True, separators=(",", ":")
            ).encode("utf-8")
            if len(source_payload) > MAX_SUBAGENT_PAYLOAD_BYTES:
                raise ValueError(
                    f"OpenCode subagent provider payload exceeds "
                    f"{MAX_SUBAGENT_PAYLOAD_BYTES} bytes"
                )
            document_definitions = validate_subagent_provider_document(
                source,
                primary_provider_id=primary_provider_id,
                strict=strict,
                allowed_hosts=allowed_hosts,
                resolve_dns=resolve_dns,
            )
            source_reference = "<inline API document>"
        else:
            source_reference, payload, document = _read_provider_document(source)
            source_payload = payload
            try:
                document_definitions = validate_subagent_provider_document(
                    _parse_provider_document(document),
                    primary_provider_id=primary_provider_id,
                    strict=strict,
                    allowed_hosts=allowed_hosts,
                    resolve_dns=resolve_dns,
                )
            except ValueError:
                raise
        for definition in document_definitions:
            if definition.name in names:
                raise ValueError(
                    f"Duplicate OpenCode subagent provider name: {definition.name}"
                )
            names.add(definition.name)
            if not isinstance(source, dict):
                definitions.append(
                    SubagentProviderDefinition(
                        name=definition.name,
                        config=definition.config,
                        source=source_reference,
                        sha256=hashlib.sha256(source_payload).hexdigest(),
                    )
                )
            else:
                definitions.append(
                    SubagentProviderDefinition(
                        name=definition.name,
                        config=definition.config,
                        source=source_reference,
                        sha256=definition.sha256,
                    )
                )
    return definitions


def validate_subagent_provider_policy(
    sources: list[str | Path | dict[str, Any]] | None,
    *,
    primary_provider_id: str = "vllm",
    resolve_dns: bool = True,
) -> list[SubagentProviderDefinition]:
    """Enforce queue/API endpoint, npm, and credential-host policy.

    Raised errors are safe to return to the requester: they name provider
    fields/hosts/packages but never include credential values. DNS resolution
    is skipped for resume-time reauthorization.
    """
    return load_subagent_providers(
        sources,
        primary_provider_id=primary_provider_id,
        strict=True,
        resolve_dns=resolve_dns,
    )


def validate_primary_credential_binding(
    opencode_config: Any, *, primary_provider_id: str = "vllm"
) -> None:
    """Bind any operator credential on the active primary provider to its host.

    The request-scoped ``CAB_MODEL_API_KEY`` is intentionally exempt: it is
    bound to the submitted primary endpoint by the request, not by the
    reviewer credential-host policy.
    """
    if isinstance(opencode_config, str):
        try:
            opencode_config = json.loads(opencode_config)
        except json.JSONDecodeError as exc:
            raise ValueError("Invalid OpenCode configuration JSON") from exc
    if not isinstance(opencode_config, dict):
        raise ValueError("OpenCode configuration must be an object")
    providers = opencode_config.get("provider") or {}
    if not isinstance(providers, dict):
        raise ValueError("OpenCode providers must be a mapping")
    primary = providers.get(primary_provider_id)
    if not isinstance(primary, dict):
        return
    options = primary.get("options") or {}
    if not isinstance(options, dict):
        raise ValueError("OpenCode primary provider options must be a mapping")
    required = _required_provider_envs(options) - {MODEL_API_KEY_ENV}
    if not required:
        return
    endpoint = options.get("baseURL")
    if endpoint is None:
        raise ValueError(
            "OpenCode primary provider references a credential without a baseURL"
        )
    parsed = validate_provider_endpoint(endpoint)
    host = parsed.hostname.rstrip(".").lower()
    _validate_credential_hosts(primary_provider_id, required, host)


def provider_policy_from_config(
    opencode_config: Any, *, primary_provider_id: str = "vllm"
) -> list[dict[str, Any]]:
    """Derive authorization metadata from a restored OpenCode config.

    The active primary provider is skipped; it is governed by the primary
    endpoint policy. Only non-secret fields are included and entries are
    sorted so the canonical digest is stable.
    """
    if isinstance(opencode_config, str):
        try:
            opencode_config = json.loads(opencode_config)
        except json.JSONDecodeError as exc:
            raise ValueError("Invalid OpenCode configuration JSON") from exc
    if not isinstance(opencode_config, dict):
        raise ValueError("OpenCode configuration must be an object")
    providers = opencode_config.get("provider") or {}
    if not isinstance(providers, dict):
        raise ValueError("OpenCode providers must be a mapping")
    policy: list[dict[str, Any]] = []
    for name, config in providers.items():
        if name == primary_provider_id:
            continue
        if not isinstance(config, dict):
            raise ValueError(f"OpenCode provider {name!r} must be a mapping")
        options = config.get("options") or {}
        if not isinstance(options, dict):
            raise ValueError(
                f"OpenCode provider {name!r} options must be a mapping"
            )
        endpoint = options.get("baseURL")
        if endpoint is not None:
            parsed = validate_provider_endpoint(endpoint)
            host = parsed.hostname.rstrip(".").lower()
            scheme = parsed.scheme
            port = parsed.port
        else:
            host = DEFAULT_PROVIDER_HOSTS.get(name)
            scheme = "https"
            port = None
        policy.append(
            {
                "name": name,
                "npm": config.get("npm"),
                "host": host,
                "scheme": scheme,
                "port": port,
                "credential_envs": sorted(_required_provider_envs(options)),
            }
        )
    policy.sort(key=lambda entry: entry["name"])
    return policy


def build_provider_policy(
    definitions: list[SubagentProviderDefinition],
) -> list[dict[str, Any]]:
    """Build the non-secret policy record persisted for resume authorization."""
    return [definition.to_policy_metadata() for definition in definitions]


def validate_persisted_provider_policy(
    policy: Any, *, primary_provider_id: str = "vllm"
) -> frozenset[str]:
    """Reauthorize a persisted policy record against current operator settings.

    The record contains provider names, npm package, endpoint host/scheme/port,
    and credential variable names only. No option values or credentials are
    stored or consulted.
    """
    if policy is None:
        return frozenset()
    if not isinstance(policy, list):
        raise ValueError("Stored provider policy must be a list")
    required: set[str] = set()
    for entry in policy:
        if not isinstance(entry, dict):
            raise ValueError("Stored provider policy entries must be objects")
        name = entry.get("name")
        npm = entry.get("npm")
        host = entry.get("host")
        scheme = entry.get("scheme", "https")
        port = entry.get("port")
        credential_envs = entry.get("credential_envs", [])
        if not isinstance(name, str) or not _NAME_RE.fullmatch(name):
            raise ValueError("Stored provider policy contains an invalid provider name")
        if name == primary_provider_id:
            raise ValueError(
                f"Stored provider policy may not redefine {primary_provider_id!r}"
            )
        if not isinstance(npm, str) or not npm.strip():
            raise ValueError("Stored provider policy contains an invalid npm package")
        _validate_provider_npm_package(name, npm)
        if not isinstance(host, str) or not host:
            raise ValueError(
                f"Stored provider policy for {name!r} has no bindable host"
            )
        host = host.rstrip(".").lower()
        if scheme not in ("http", "https"):
            raise ValueError("Stored provider policy contains an invalid scheme")
        if port is not None and (
            type(port) is not int or not 1 <= port <= 65535
        ):
            raise ValueError("Stored provider policy contains an invalid port")
        if not isinstance(credential_envs, list) or not all(
            isinstance(variable, str) for variable in credential_envs
        ):
            raise ValueError(
                "Stored provider policy credential_envs must be a list of names"
            )
        entries = _provider_allowed_hosts()
        if entries is not None:
            if not _host_allowed(host, scheme, port, entries):
                raise ValueError(
                    f"OpenCode provider endpoint host {host!r} is not approved "
                    f"by {PROVIDER_ALLOWED_HOSTS_ENV}"
                )
        else:
            _validate_static_endpoint_policy_parts(host, scheme)
        for variable in credential_envs:
            if variable == MODEL_API_KEY_ENV:
                raise ValueError(
                    "Stored provider policy may not treat the primary credential "
                    f"{MODEL_API_KEY_ENV} as a reviewer credential"
                )
            _checked_provider_env(None, variable)
            _validate_credential_hosts(
                name, frozenset({variable}), host
            )
            required.add(variable)
    return frozenset(required)


def canonical_provider_policy(policy: Any) -> list[dict[str, Any]]:
    """Return a stable canonical form of a persisted provider policy."""
    if policy is None:
        return []
    if not isinstance(policy, list):
        raise ValueError("Stored provider policy must be a list")
    return sorted(
        (dict(entry) for entry in policy if isinstance(entry, dict)),
        key=lambda entry: str(entry.get("name")),
    )


def provider_policy_sha256(policy: Any) -> str:
    """Return the canonical SHA-256 digest of a provider policy record."""
    canonical = canonical_provider_policy(policy)
    payload = json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(payload).hexdigest()


def subagents_to_opencode_config(definitions: list[SubagentDefinition]) -> dict[str, Any]:
    return {
        definition.name: definition.to_opencode_config()
        for definition in definitions
    }


def read_policy_payload(source: str | Path) -> tuple[str, bytes]:
    """Return the policy source reference and exact payload bytes."""
    value = str(source)
    if value.startswith(SUBAGENT_POLICY_INLINE_PREFIX):
        payload = _decode_inline(value, SUBAGENT_POLICY_INLINE_PREFIX)
        source_reference = "<inline remote payload>"
    else:
        path = Path(value)
        if not path.is_file():
            raise ValueError(f"OpenCode subagent policy file not found: {path}")
        payload = path.read_bytes()
        source_reference = str(path.resolve())
    policy = _decode_payload(payload)
    if len(payload) > MAX_SUBAGENT_PAYLOAD_BYTES:
        raise ValueError(
            f"OpenCode subagent policy exceeds {MAX_SUBAGENT_PAYLOAD_BYTES} bytes"
        )
    if not policy.strip():
        raise ValueError("OpenCode subagent policy must not be empty")
    return source_reference, payload


def policy_metadata(source: str | Path) -> dict[str, str]:
    source_reference, payload = read_policy_payload(source)
    return {
        "source": source_reference,
        "sha256": hashlib.sha256(payload).hexdigest(),
    }


def materialize_inline_policy(source: str | Path) -> Path:
    value = str(source)
    if not value.startswith(SUBAGENT_POLICY_INLINE_PREFIX):
        return Path(value)
    payload = _decode_inline(value, SUBAGENT_POLICY_INLINE_PREFIX)
    policy_path = None
    try:
        policy_file = tempfile.NamedTemporaryFile(
            "w", suffix=".md", delete=False, encoding="utf-8"
        )
        policy_path = Path(policy_file.name)
        with policy_file:
            policy_file.write(_decode_payload(payload))
        return policy_path
    except Exception:
        if policy_path is not None:
            policy_path.unlink(missing_ok=True)
        raise


def inline_subagent_argument(markdown: str) -> str:
    return SUBAGENT_INLINE_PREFIX + base64.b64encode(markdown.encode("utf-8")).decode("ascii")


def inline_policy_argument(markdown: str) -> str:
    return SUBAGENT_POLICY_INLINE_PREFIX + base64.b64encode(
        markdown.encode("utf-8")
    ).decode("ascii")


def inline_provider_argument(document: dict[str, Any]) -> str:
    payload = json.dumps(document, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return SUBAGENT_PROVIDER_INLINE_PREFIX + base64.b64encode(payload).decode("ascii")


def encode_remote_path_arguments(
    arguments: list[str], option: str, prefix: str
) -> list[str]:
    encoded: list[str] = []
    index = 0
    while index < len(arguments):
        argument = arguments[index]
        if argument == option and index + 1 < len(arguments):
            path = Path(arguments[index + 1])
            if not path.is_file():
                raise ValueError(f"File not found for {option}: {path}")
            encoded.extend(
                [
                    option,
                    prefix
                    + base64.b64encode(path.read_bytes()).decode("ascii"),
                ]
            )
            index += 2
            continue
        if argument.startswith(f"{option}="):
            path = Path(argument.split("=", 1)[1])
            if not path.is_file():
                raise ValueError(f"File not found for {option}: {path}")
            encoded.append(
                option
                + "="
                + prefix
                + base64.b64encode(path.read_bytes()).decode("ascii")
            )
            index += 1
            continue
        encoded.append(argument)
        index += 1
    return encoded
