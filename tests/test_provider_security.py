"""Queue/API provider endpoint and credential-host policy tests."""

import asyncio
import json
import socket

import pytest
from fastapi import HTTPException

from coding_agent_bench import api
from coding_agent_bench.subagents import (
    load_subagent_providers,
    validate_subagent_provider_policy,
)


@pytest.fixture(autouse=True)
def clean_policy_env(monkeypatch):
    monkeypatch.delenv("CAB_PROVIDER_ALLOWED_HOSTS", raising=False)
    monkeypatch.delenv("CAB_PROVIDER_CREDENTIAL_HOSTS", raising=False)
    monkeypatch.delenv("CAB_PROVIDER_ALLOWED_NPM_PACKAGES", raising=False)


@pytest.fixture
def public_dns(monkeypatch):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("1.2.3.4", 443))
        ],
    )


@pytest.fixture
def private_dns(monkeypatch):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.5", 443))
        ],
    )


@pytest.fixture
def queue(tmp_path, monkeypatch):
    previous_store = api.job_store
    previous_queue = list(api._job_queue)
    api.job_store = api.JobStore(tmp_path / "jobs.db")
    api._job_queue.clear()
    monkeypatch.setattr(api, "_job_event", asyncio.Event())
    try:
        yield
    finally:
        api.job_store = previous_store
        api._job_queue[:] = previous_queue


def provider(
    host: str | None = "https://openrouter.ai/api/v1",
    *,
    name: str = "reviewer",
    api_key: str | None = "{env:OPENROUTER_API_KEY}",
):
    options = {}
    if host is not None:
        options["baseURL"] = host
    if api_key is not None:
        options["apiKey"] = api_key
    return {
        name: {
            "npm": "@ai-sdk/openai-compatible",
            "options": options,
            "models": {"strong-model": {"name": "Strong model"}},
        }
    }


def test_strict_rejects_private_literal_endpoint(public_dns):
    with pytest.raises(ValueError, match="not permitted"):
        validate_subagent_provider_policy(
            [provider("https://127.0.0.1/v1", api_key=None)]
        )


def test_strict_rejects_public_http_endpoint(public_dns):
    with pytest.raises(ValueError, match="not permitted"):
        validate_subagent_provider_policy(
            [provider("http://reviewer.example.com/v1", api_key=None)]
        )


def test_strict_rejects_private_resolved_endpoint(private_dns):
    with pytest.raises(ValueError, match="not permitted"):
        validate_subagent_provider_policy(
            [provider("https://internal.example.com/v1", api_key=None)]
        )


def test_strict_rejects_unlisted_public_host_when_allowlist_is_set(
    monkeypatch, public_dns
):
    monkeypatch.setenv("CAB_PROVIDER_ALLOWED_HOSTS", "internal-vllm:8000")

    with pytest.raises(ValueError, match="not approved"):
        validate_subagent_provider_policy(
            [provider("https://openrouter.ai/api/v1", api_key=None)]
        )


def test_strict_allows_allowlisted_private_http_endpoint(monkeypatch):
    monkeypatch.setenv("CAB_PROVIDER_ALLOWED_HOSTS", "internal-vllm:8000")

    validate_subagent_provider_policy(
        [provider("http://internal-vllm:8000/v1", api_key=None)]
    )


def test_strict_allows_bound_credential_on_allowlisted_private_host(monkeypatch):
    monkeypatch.setenv("CAB_PROVIDER_ALLOWED_HOSTS", "internal-vllm:8000")
    monkeypatch.setenv(
        "CAB_PROVIDER_CREDENTIAL_HOSTS",
        '{"OPENAI_API_KEY": ["internal-vllm"]}',
    )

    validate_subagent_provider_policy(
        [
            provider(
                "http://internal-vllm:8000/v1",
                api_key="{env:OPENAI_API_KEY}",
            )
        ]
    )


@pytest.mark.parametrize(
    "raw", ["", " ", "*.example.com", "https://host", "host:0", "host:not-a-port"]
)
def test_invalid_allowed_hosts_config_fails_closed(monkeypatch, raw):
    monkeypatch.setenv("CAB_PROVIDER_ALLOWED_HOSTS", raw)

    with pytest.raises(
        ValueError, match="CAB_PROVIDER_ALLOWED_HOSTS|Invalid provider host entry"
    ):
        validate_subagent_provider_policy([provider()])


def test_strict_rejects_unbound_credential(public_dns):
    with pytest.raises(ValueError, match="may only be sent to openrouter.ai"):
        validate_subagent_provider_policy(
            [provider("https://attacker.example.com/v1")]
        )


def test_strict_allows_bound_credential(public_dns):
    validate_subagent_provider_policy(
        [provider("https://openrouter.ai/api/v1")]
    )


def test_strict_operator_binding_override(monkeypatch, public_dns):
    monkeypatch.setenv(
        "CAB_PROVIDER_CREDENTIAL_HOSTS",
        '{"OPENAI_API_KEY": ["reviewer.example.com"]}',
    )

    validate_subagent_provider_policy(
        [
            provider(
                "https://reviewer.example.com/v1",
                api_key="{env:OPENAI_API_KEY}",
            )
        ]
    )


def test_strict_rejects_credential_for_unknown_provider_without_baseurl():
    with pytest.raises(ValueError, match="requires a baseURL"):
        validate_subagent_provider_policy(
            [provider(None, name="custom", api_key="{env:OPENAI_API_KEY}")]
        )


def test_strict_infers_known_provider_host():
    validate_subagent_provider_policy(
        [provider(None, name="openai", api_key="{env:OPENAI_API_KEY}")]
    )


def test_strict_rejects_unknown_provider_without_baseurl():
    with pytest.raises(ValueError, match="requires a baseURL"):
        validate_subagent_provider_policy(
            [provider(None, name="custom", api_key=None)]
        )


def test_strict_allowlist_checks_inferred_provider_host(monkeypatch):
    monkeypatch.setenv("CAB_PROVIDER_ALLOWED_HOSTS", "internal-vllm:8000")

    with pytest.raises(ValueError, match="not approved"):
        validate_subagent_provider_policy(
            [provider(None, name="openai", api_key=None)]
        )


def test_strict_rejects_credential_without_authorized_host(public_dns):
    with pytest.raises(ValueError, match="not authorized for any provider host"):
        validate_subagent_provider_policy(
            [provider("https://opencode.ai/v1", api_key="{env:OPENCODE_API_KEY}")]
        )


def test_invalid_credential_host_config_fails_closed(monkeypatch, public_dns):
    monkeypatch.setenv("CAB_PROVIDER_CREDENTIAL_HOSTS", "{not-json")

    with pytest.raises(ValueError, match="must be a JSON object"):
        validate_subagent_provider_policy([provider()])


def test_endpoint_interpolation_is_rejected_in_both_modes():
    document = provider("https://reviewer.example.com/{env:OPENROUTER_API_KEY}")

    with pytest.raises(ValueError, match="interpolation"):
        load_subagent_providers([document])
    with pytest.raises(ValueError, match="interpolation"):
        load_subagent_providers([document], strict=True)


def test_create_job_rejects_unbound_provider_credential(queue, public_dns):
    request = api.CreateJobRequest(
        job_name="strict-provider",
        agent="opencode",
        dataset="example/dataset",
        model_name="primary-model",
        server_url="https://model.example.com",
        subagents=[
            """---
name: reviewer
description: Review code
mode: subagent
model: reviewer/strong-model
---
Review.
"""
        ],
        subagent_providers=[provider("https://attacker.example.com/v1")],
    )

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(api.create_job(request))

    assert exc_info.value.status_code == 400
    assert "may only be sent to openrouter.ai" in exc_info.value.detail


def test_create_job_rejects_bound_operator_reviewer_credential(
    queue, public_dns, monkeypatch
):
    request = api.CreateJobRequest(
        job_name="bound-provider",
        agent="opencode",
        dataset="example/dataset",
        model_name="primary-model",
        server_url="https://model.example.com",
        subagents=[
            """---
name: reviewer
description: Review code
mode: subagent
model: reviewer/strong-model
---
Review.
"""
        ],
        subagent_providers=[provider("https://openrouter.ai/api/v1")],
    )

    # Even a correctly host-bound operator credential is rejected: it cannot be
    # injected into an untrusted task container.
    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(api.create_job(request))

    assert exc_info.value.status_code == 400
    assert "Operator-managed subagent provider credentials" in exc_info.value.detail
    assert len(api._job_queue) == 0


def test_create_job_allows_credential_free_provider(queue, public_dns):
    request = api.CreateJobRequest(
        job_name="credential-free-provider",
        agent="opencode",
        dataset="example/dataset",
        model_name="primary-model",
        server_url="https://model.example.com",
        subagents=[
            """---
name: reviewer
description: Review code
mode: subagent
model: reviewer/strong-model
---
Review.
"""
        ],
        subagent_providers=[provider(api_key=None)],
    )

    response = asyncio.run(api.create_job(request))

    assert response.job_id
    assert len(api._job_queue) == 1
    row = api.job_store.get(response.job_id)
    assert json.loads(row["provider_envs"]) == []


@pytest.mark.parametrize(
    "role", ["implementer", "architect", "test-writer", "security-auditor"]
)
def test_create_job_rejects_operator_credentials_for_any_role(
    queue, public_dns, role
):
    """Credential restrictions are role-agnostic, not reviewer-only."""
    subagent = (
        f"---\nname: {role}\ndescription: A {role} role\nmode: subagent\n"
        f"model: {role}/strong-model\n---\nDo the {role} work.\n"
    )
    request = api.CreateJobRequest(
        job_name=f"role-{role}",
        agent="opencode",
        dataset="example/dataset",
        model_name="primary-model",
        server_url="https://model.example.com",
        subagents=[subagent],
        subagent_providers=[provider(name=role)],
    )

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(api.create_job(request))

    assert exc_info.value.status_code == 400
    assert "Operator-managed subagent provider credentials" in exc_info.value.detail
    assert len(api._job_queue) == 0


@pytest.mark.parametrize(
    "role", ["implementer", "architect", "test-writer", "research-agent"]
)
def test_create_job_allows_credential_free_provider_for_any_role(
    queue, public_dns, role
):
    """A credential-free provider works for any subagent role, not just reviewers."""
    subagent = (
        f"---\nname: {role}\ndescription: A {role} role\nmode: subagent\n"
        f"model: {role}/strong-model\n---\nDo the {role} work.\n"
    )
    request = api.CreateJobRequest(
        job_name=f"cf-{role}",
        agent="opencode",
        dataset="example/dataset",
        model_name="primary-model",
        server_url="https://model.example.com",
        subagents=[subagent],
        subagent_providers=[provider(name=role, api_key=None)],
    )

    response = asyncio.run(api.create_job(request))

    assert response.job_id
    row = api.job_store.get(response.job_id)
    assert json.loads(row["provider_envs"]) == []
