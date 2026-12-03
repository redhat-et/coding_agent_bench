from urllib.parse import urlparse


MODEL_API_KEY_ENV = "CAB_MODEL_API_KEY"
BEARER_AUTH_HEADER = "Authorization"
ANTHROPIC_AUTH_HEADER = "x-api-key"
# Subagent-provider credential name only. Unlike the removed sentinel, this
# constant never implies that OpenRouter is selected by server_url.
OPENROUTER_API_KEY_ENV = "OPENROUTER_API_KEY"


def is_openrouter(server_url: str) -> bool:
    """Return True when server_url uses OpenRouter's hostname."""
    parsed = urlparse(server_url)
    return parsed.hostname is not None and parsed.hostname.rstrip(".").lower() == "openrouter.ai"


def is_openai(server_url: str) -> bool:
    """Return True for the official OpenAI API endpoint."""
    parsed = urlparse(server_url)
    return parsed.scheme in {"http", "https"} and parsed.hostname == "api.openai.com"


def resolve_provider(
    server_url: str, api_key: str | None = None
) -> tuple[str, str | None, str]:
    """Return the submitted URL, key, and default Anthropic auth header."""
    return server_url, api_key, ANTHROPIC_AUTH_HEADER


def primary_provider_id(server_url: str) -> str:
    """Return the OpenCode provider id used for the active primary endpoint.

    Native OpenAI uses ``openai``; every compatible (vLLM, Nebius, OpenRouter)
    endpoint uses ``vllm``. This single helper keeps provider identity
    consistent across configuration, validation, resume, and reporting.
    """
    return "openai" if is_openai(server_url) else "vllm"
