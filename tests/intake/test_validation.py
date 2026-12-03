import socket

from coding_agent_bench.intake.validation import validate_row, validate_server_url


def test_valid_row_returns_no_errors():
    """Accept a public HTTPS model endpoint."""
    errors = validate_row(
        agent="codex",
        dataset="swe-bench/swe-bench-verified",
        server_url="https://vllm.example.com",
    )
    assert errors == []


def test_unknown_agent():
    """Reject an agent outside the supported intake set."""
    errors = validate_row(
        agent="not-a-real-agent",
        dataset="swe-bench/swe-bench-verified",
        server_url="https://vllm.example.com",
    )
    assert len(errors) == 1
    assert "agent" in errors[0].lower()


def test_dataset_is_not_restricted():
    """Allow a non-empty dataset name for manual review."""
    errors = validate_row(
        agent="codex",
        dataset="fake-dataset-999",
        server_url="https://vllm.example.com",
    )
    assert errors == []


def test_empty_dataset():
    """Reject a request without a dataset name."""
    errors = validate_row(
        agent="codex",
        dataset=" ",
        server_url="https://vllm.example.com",
    )
    assert errors == ["Dataset is empty"]


def test_invalid_url_no_scheme():
    """Reject a model endpoint without an HTTPS scheme."""
    errors = validate_row(
        agent="codex",
        dataset="swe-bench/swe-bench-verified",
        server_url="vllm.example.com",
    )
    assert len(errors) == 1
    assert "url" in errors[0].lower()


def test_invalid_url_http_not_https():
    """Reject plaintext model endpoints."""
    errors = validate_row(
        agent="codex",
        dataset="swe-bench/swe-bench-verified",
        server_url="http://vllm.example.com",
    )
    assert len(errors) == 1
    assert "https" in errors[0].lower()


def test_empty_url():
    """Reject an empty model endpoint."""
    errors = validate_row(
        agent="codex",
        dataset="swe-bench/swe-bench-verified",
        server_url="",
    )
    assert len(errors) >= 1


def test_openrouter_url_accepted():
    """Validate OpenRouter as an ordinary HTTPS endpoint."""
    errors = validate_row(
        agent="codex",
        dataset="swe-bench/swe-bench-verified",
        server_url="https://openrouter.ai/api",
    )
    assert errors == []


def test_managed_nebius_resource_is_accepted():
    """Accept a managed-Nebius resource token instead of requiring its future URL."""
    errors = validate_row(
        agent="codex",
        dataset="swe-bench/swe-bench-verified",
        server_url="nebius-h200",
    )
    assert errors == []


def test_unknown_nebius_resource_is_rejected():
    """Reject managed-Nebius tokens that are not in the resource registry."""
    errors = validate_row(
        agent="codex",
        dataset="swe-bench/swe-bench-verified",
        server_url="nebius-unknown",
    )
    assert len(errors) == 1
    assert "nebius" in errors[0].lower()


def test_multiple_errors():
    """Report independent agent, dataset, and URL validation errors."""
    errors = validate_row(
        agent="bad-agent",
        dataset="",
        server_url="not-a-url",
    )
    assert len(errors) == 3


def test_server_host_does_not_require_allowlist():
    """Accept a public model host without operator-managed configuration."""
    assert validate_server_url("https://other.example.com") == []


def test_literal_private_address_is_rejected():
    """Reject loopback addresses even without a hostname allowlist."""
    errors = validate_server_url("https://127.0.0.1:8443")
    assert any("private" in error.lower() or "reserved" in error.lower() for error in errors)


def test_dns_private_address_is_rejected(monkeypatch):
    """Reject a hostname that resolves to a private address."""
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", 443))
        ],
    )
    errors = validate_server_url("https://vllm.example.com")
    assert any("private" in error.lower() for error in errors)


def _private_dns(monkeypatch, address="192.168.127.2"):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 443))
        ],
    )


def test_allowlisted_host_permits_private_http(monkeypatch):
    """A named in-cluster endpoint may use HTTP and a private address."""
    monkeypatch.setenv(
        "MODEL_ENDPOINT_ALLOWED_HOSTS",
        "semantic-router.coding-agent-bench-with-vllm-sr.svc",
    )
    _private_dns(monkeypatch)
    url = "http://semantic-router.coding-agent-bench-with-vllm-sr.svc:8899"
    assert validate_server_url(url) == []


def test_allowlist_is_case_and_whitespace_insensitive(monkeypatch):
    monkeypatch.setenv("MODEL_ENDPOINT_ALLOWED_HOSTS", "  Semantic-Router.SVC , other ")
    _private_dns(monkeypatch)
    assert validate_server_url("http://semantic-router.svc:8899") == []


def test_private_host_is_still_rejected_without_allowlist(monkeypatch):
    monkeypatch.delenv("MODEL_ENDPOINT_ALLOWED_HOSTS", raising=False)
    _private_dns(monkeypatch)
    errors = validate_server_url("https://semantic-router.svc:8899")
    assert any("private" in error.lower() for error in errors)


def test_allowlist_does_not_permit_credentials_or_bad_ports(monkeypatch):
    monkeypatch.setenv("MODEL_ENDPOINT_ALLOWED_HOSTS", "semantic-router.svc")
    _private_dns(monkeypatch)
    assert validate_server_url("http://user:pass@semantic-router.svc:8899")
    assert validate_server_url("http://semantic-router.svc:99999")


def test_allowlisted_host_must_still_resolve(monkeypatch):
    monkeypatch.setenv("MODEL_ENDPOINT_ALLOWED_HOSTS", "semantic-router.svc")

    def _fail(*args, **kwargs):
        raise socket.gaierror("nope")

    monkeypatch.setattr(socket, "getaddrinfo", _fail)
    errors = validate_server_url("http://semantic-router.svc:8899")
    assert any("could not be resolved" in error for error in errors)
