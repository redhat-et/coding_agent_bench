"""Resume credential lifecycle and escalation-policy persistence tests."""

import asyncio
import hashlib
import json
import shlex
import socket
import sqlite3
from pathlib import Path

import pytest
from fastapi import HTTPException
from harbor.utils.env import resolve_env_vars
from pydantic import ValidationError

from coding_agent_bench import api, resume as resume_module
from coding_agent_bench.agents.configs import OpenCodeAgentConfig
from coding_agent_bench.builder import HarborCommandBuilder
from coding_agent_bench.job import OpenshiftJob, _provider_env_names
from coding_agent_bench.subagents import (
    inline_policy_argument,
    inline_provider_argument,
    load_subagent_providers,
    provider_policy_from_config,
    provider_policy_sha256,
    validate_subagent_provider_policy,
)
from coding_agent_bench.utils import validate_extra_harbor_flags


SUBAGENT = """---
name: reviewer
description: Review code
mode: subagent
model: reviewer/strong-model
---
Review.
"""

SUBAGENT_PRIMARY = """---
name: reviewer
description: Review code
mode: subagent
model: vllm/primary-model
---
Review.
"""

POLICY_OPENROUTER = [
    {
        "name": "reviewer",
        "npm": "@ai-sdk/openai-compatible",
        "host": "openrouter.ai",
        "scheme": "https",
        "port": None,
        "credential_envs": ["OPENROUTER_API_KEY"],
    }
]

POLICY_CREDENTIAL_FREE = [
    {**POLICY_OPENROUTER[0], "credential_envs": []}
]

PROVIDER_OPENROUTER = {
    "reviewer": {
        "npm": "@ai-sdk/openai-compatible",
        "options": {
            "baseURL": "https://openrouter.ai/api/v1",
            "apiKey": "{env:OPENROUTER_API_KEY}",
        },
        "models": {"strong-model": {"name": "Strong"}},
    }
}

PROVIDER_OPENAI = {
    "reviewer": {
        "npm": "@ai-sdk/openai-compatible",
        "options": {
            "baseURL": "https://api.openai.com/v1",
            "apiKey": "{env:OPENAI_API_KEY}",
        },
        "models": {"strong-model": {"name": "Strong"}},
    }
}

PROVIDER_NO_CREDENTIAL = {
    "reviewer": {
        "npm": "@ai-sdk/openai-compatible",
        "options": {"baseURL": "https://openrouter.ai/api/v1"},
        "models": {"strong-model": {"name": "Strong"}},
    }
}


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in (
        "CAB_PROVIDER_ALLOWED_HOSTS",
        "CAB_PROVIDER_CREDENTIAL_HOSTS",
        "CAB_PROVIDER_ALLOWED_NPM_PACKAGES",
        "OPENROUTER_API_KEY",
        "OPENAI_API_KEY",
    ):
        monkeypatch.delenv(name, raising=False)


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


def write_subagent(path: Path, markdown: str = SUBAGENT) -> Path:
    path.write_text(markdown)
    return path


def request_with_provider(*, server_url: str, provider=None):
    return api.CreateJobRequest(
        job_name="credential-job",
        agent="opencode",
        dataset="example/dataset",
        model_name="primary-model",
        server_url=server_url,
        subagents=[SUBAGENT],
        subagent_providers=[provider or PROVIDER_OPENROUTER],
    )


def test_provider_env_names_reads_inline_providers():
    command = [
        "coding-agent-bench",
        "run",
        "--subagent-provider",
        inline_provider_argument(PROVIDER_OPENAI),
    ]

    assert _provider_env_names(command) == frozenset({"OPENAI_API_KEY"})


def test_job_spec_injects_no_operator_reviewer_credentials():
    spec = OpenshiftJob("job")._job_spec(
        [
            "coding-agent-bench",
            "run",
            "--subagent-provider",
            inline_provider_argument(PROVIDER_OPENAI),
        ]
    )
    names = {
        item["name"]
        for item in spec["spec"]["template"]["spec"]["containers"][0]["env"]
    }

    assert "OPENAI_API_KEY" not in names
    assert "OPENROUTER_API_KEY" not in names


def test_job_spec_fails_closed_for_operator_reviewer_credentials():
    # Operator-managed subagent provider credentials are never injected into the task
    # container; they fail closed instead of silently disappearing.
    with pytest.raises(ValueError, match="cannot be injected"):
        OpenshiftJob("job")._job_spec(
            ["harbor", "run"], provider_envs={"OPENAI_API_KEY"}
        )
    with pytest.raises(ValueError, match="cannot be injected"):
        OpenshiftJob("job")._resume_job_spec(
            "echo hi", provider_envs={"OPENAI_API_KEY"}
        )


def test_job_spec_injects_only_primary_secret_and_policy_digest():
    spec = OpenshiftJob("job")._job_spec(
        ["harbor", "run"],
        model_api_key_secret="cab-model-key-job",
        provider_policy_sha256="abc123",
    )
    env = {
        item["name"]: item
        for item in spec["spec"]["template"]["spec"]["containers"][0]["env"]
    }

    assert env["CAB_MODEL_API_KEY"]["valueFrom"]["secretKeyRef"] == {
        "name": "cab-model-key-job",
        "key": "key",
    }
    assert env["CAB_PROVIDER_POLICY_SHA256"]["value"] == "abc123"
    assert "OPENROUTER_API_KEY" not in env
    assert "CAB_PROVIDER_ALLOWED_HOSTS" not in env


def test_resume_job_spec_injects_primary_secret_and_policy_digest():
    spec = OpenshiftJob("job")._resume_job_spec(
        "echo hi", "cab-model-key-job", provider_policy_sha256="abc123"
    )
    env = {
        item["name"]: item
        for item in spec["spec"]["template"]["spec"]["containers"][0]["env"]
    }

    assert env["CAB_MODEL_API_KEY"]["valueFrom"]["secretKeyRef"]["key"] == "key"
    assert env["CAB_PROVIDER_POLICY_SHA256"]["value"] == "abc123"
    assert "OPENROUTER_API_KEY" not in env


def test_job_spec_does_not_forward_global_provider_policy(monkeypatch):
    monkeypatch.setenv("CAB_PROVIDER_ALLOWED_HOSTS", "openrouter.ai")
    monkeypatch.setenv(
        "CAB_PROVIDER_CREDENTIAL_HOSTS",
        '{"OPENROUTER_API_KEY": ["openrouter.ai"]}',
    )
    monkeypatch.setenv("CAB_PROVIDER_ALLOWED_NPM_PACKAGES", "@ai-sdk/openai")

    for spec in (
        OpenshiftJob("job")._job_spec(["harbor", "run"]),
        OpenshiftJob("job")._resume_job_spec("echo hi"),
    ):
        names = {
            item["name"]
            for item in spec["spec"]["template"]["spec"]["containers"][0]["env"]
        }
        assert not any(name.startswith("CAB_PROVIDER_") for name in names)


def test_opencode_templates_credentials_and_harbor_resolves(monkeypatch, tmp_path):
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic-openai-key")
    provider_path = tmp_path / "provider.json"
    provider_path.write_text(json.dumps(PROVIDER_OPENAI))
    subagent_path = write_subagent(tmp_path / "reviewer.md")

    result = OpenCodeAgentConfig().configure(
        model_name="primary-model",
        server_url="http://primary:8000",
        subagents=[subagent_path],
        subagent_providers=[provider_path],
    )

    assert result.agent_env["OPENAI_API_KEY"] == "${OPENAI_API_KEY}"
    assert "synthetic-openai-key" not in json.dumps(result.agent_env)
    assert resolve_env_vars(result.agent_env)["OPENAI_API_KEY"] == (
        "synthetic-openai-key"
    )

    command, _ = HarborCommandBuilder().build(
        agent="opencode",
        dataset="example/dataset",
        model_name="primary-model",
        server_url="http://primary:8000",
        environment="docker",
        subagents=[subagent_path],
        subagent_providers=[provider_path],
    )
    rendered = shlex.join(command)
    assert "OPENAI_API_KEY=${OPENAI_API_KEY}" in rendered
    assert "synthetic-openai-key" not in rendered


def test_primary_openrouter_credential_uses_cab_key_template(monkeypatch):
    monkeypatch.setenv("CAB_MODEL_API_KEY", "synthetic-openrouter")
    result = OpenCodeAgentConfig().configure(
        model_name="primary-model",
        server_url="https://openrouter.ai/api",
        api_key="synthetic-openrouter",
    )
    cfg = json.loads(result.agent_env["OPENCODE_CONFIG_CONTENT"])

    assert cfg["provider"]["vllm"]["options"]["apiKey"] == "{env:CAB_MODEL_API_KEY}"
    assert result.agent_env["CAB_MODEL_API_KEY"] == "${CAB_MODEL_API_KEY}"
    assert "synthetic-openrouter" not in json.dumps(result.agent_env)
    assert resolve_env_vars(result.agent_env)["CAB_MODEL_API_KEY"] == (
        "synthetic-openrouter"
    )
    # The legacy shared reviewer key is never injected for the primary.
    assert "OPENROUTER_API_KEY" not in result.agent_env


def test_create_job_persists_credential_free_policy_and_digest(
    queue, public_dns, monkeypatch
):
    monkeypatch.setenv("CAB_PROVIDER_ALLOWED_HOSTS", "openrouter.ai")
    request = request_with_provider(
        server_url="https://model.example.com",
        provider=PROVIDER_NO_CREDENTIAL,
    )

    response = asyncio.run(api.create_job(request))

    row = api.job_store.get(response.job_id)
    assert json.loads(row["provider_envs"]) == []
    policy = json.loads(row["provider_policy"])
    assert policy == POLICY_CREDENTIAL_FREE
    assert "options" not in json.dumps(policy)
    assert row["provider_policy_sha256"] == provider_policy_sha256(policy)
    assert "synthetic" not in json.dumps(row)


def test_create_job_openrouter_primary_uses_url_semantics(queue, public_dns):
    request = api.CreateJobRequest(
        job_name="openrouter-primary",
        agent="opencode",
        dataset="example/dataset",
        model_name="primary-model",
        server_url="https://openrouter.ai/api",
    )

    response = asyncio.run(api.create_job(request))

    row = api.job_store.get(response.job_id)
    # A URL-based OpenRouter primary uses the request-scoped model key, never
    # the shared reviewer credential.
    assert json.loads(row["provider_envs"]) == []
    assert row["provider_policy"] is None
    assert row["model_api_key_required"] == 0


def test_create_job_rejects_legacy_openrouter_sentinel(queue, public_dns):
    request = api.CreateJobRequest(
        job_name="openrouter-sentinel",
        agent="opencode",
        dataset="example/dataset",
        model_name="primary-model",
        server_url="openrouter",
    )

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(api.create_job(request))

    assert exc_info.value.status_code == 400


def _resume_row(provider_envs, provider_policy, server_url):
    return {
        "provider_envs": json.dumps(provider_envs),
        "provider_policy": json.dumps(provider_policy)
        if provider_policy is not None
        else None,
        "server_url": server_url,
        "model_name": "primary-model",
        "job_name": "resume-job",
        "results_job_name": "resume-job",
        "status": "queued",
        "command": json.dumps(
            ["bash", "-c", "harbor jobs resume -p /app/jobs/resume-job"]
        ),
    }


def test_process_queued_job_passes_provider_policy_digest(queue, monkeypatch):
    policy = POLICY_CREDENTIAL_FREE
    digest = provider_policy_sha256(policy)
    command = ["bash", "-c", "harbor jobs resume -p /app/jobs/resume-job"]
    api.job_store.insert(
        "resume-job",
        "resume-job",
        "opencode",
        "example/dataset",
        "primary-model",
        "https://model.example.com",
        command,
        provider_policy=policy,
        provider_policy_sha256=digest,
    )
    captured = {}

    async def capture(_job_id, _command, **kwargs):
        captured.update(kwargs)

    monkeypatch.setattr(api, "_run_job", capture)
    queued = api.QueuedJob(
        "resume-job",
        command,
        "https://model.example.com",
        "primary-model",
    )

    asyncio.run(api._process_queued_job(queued))

    assert captured["provider_policy_sha256"] == digest
    assert captured["model_api_key_secret"] is None


def test_process_queued_job_rejects_operator_reviewer_credentials(
    queue, monkeypatch
):
    command = [
        "coding-agent-bench",
        "run",
        "--subagent-provider",
        inline_provider_argument(PROVIDER_OPENROUTER),
    ]
    api.job_store.insert(
        "new-job",
        "new-job",
        "opencode",
        "example/dataset",
        "primary-model",
        "https://model.example.com",
        command,
    )
    called = False

    async def capture(_job_id, _command, **_kwargs):
        nonlocal called
        called = True

    monkeypatch.setattr(api, "_run_job", capture)
    queued = api.QueuedJob(
        "new-job", command, "https://model.example.com", "primary-model"
    )

    asyncio.run(api._process_queued_job(queued))

    assert not called
    row = api.job_store.get("new-job")
    assert row["status"] == "failed"
    assert "Operator-managed subagent provider credentials" in (row["error"] or "")


def test_process_queued_job_fails_closed_when_resume_reauthorization_fails(
    queue, monkeypatch
):
    api.job_store.insert(
        "resume-job",
        "resume-job",
        "opencode",
        "example/dataset",
        "primary-model",
        "https://model.example.com",
        ["bash", "-c", "harbor jobs resume -p /app/jobs/resume-job"],
        provider_envs=["OPENROUTER_API_KEY"],
        provider_policy=POLICY_OPENROUTER,
    )
    called = False

    async def capture(_job_id, _command, **_kwargs):
        nonlocal called
        called = True

    monkeypatch.setattr(api, "_run_job", capture)
    queued = api.QueuedJob(
        "resume-job",
        ["bash", "-c", "harbor jobs resume -p /app/jobs/resume-job"],
        "https://model.example.com",
        "primary-model",
    )

    asyncio.run(api._process_queued_job(queued))

    assert not called
    row = api.job_store.get("resume-job")
    assert row["status"] == "failed"
    assert "Operator-managed subagent provider credentials" in (row["error"] or "")


def _insert_paused_job(
    store,
    *,
    job_id="paused-job",
    policy=POLICY_CREDENTIAL_FREE,
    provider_envs=(),
):
    store.insert(
        job_id,
        job_id,
        "opencode",
        "example/dataset",
        "primary-model",
        "https://model.example.com",
        ["bash", "-c", f"harbor jobs resume -p /app/jobs/{job_id}"],
        provider_envs=list(provider_envs),
        provider_policy=policy,
        provider_policy_sha256=provider_policy_sha256(policy),
    )
    store.update_status(job_id, api.JobStatus.PAUSED)


def test_resume_endpoint_rejects_revoked_provider_credential(
    queue, monkeypatch
):
    _insert_paused_job(
        api.job_store,
        policy=POLICY_OPENROUTER,
        provider_envs=["OPENROUTER_API_KEY"],
    )
    monkeypatch.setenv(
        "CAB_PROVIDER_CREDENTIAL_HOSTS",
        '{"OPENROUTER_API_KEY": []}',
    )

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(api.resume_job("paused-job"))

    assert exc_info.value.status_code == 400
    assert "not authorized for any provider host" in exc_info.value.detail
    assert api.job_store.get("paused-job")["status"] == "paused"


def test_resume_endpoint_queues_authorized_provider_credentials(queue):
    _insert_paused_job(api.job_store)

    result = asyncio.run(api.resume_job("paused-job"))

    assert result["job_id"] == "paused-job"
    assert api.job_store.get("paused-job")["status"] == "queued"
    assert any(job.job_id == "paused-job" for job in api._job_queue)


def test_resume_endpoint_rejects_operator_reviewer_credentials(queue):
    _insert_paused_job(
        api.job_store,
        policy=POLICY_OPENROUTER,
        provider_envs=["OPENROUTER_API_KEY"],
    )

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(api.resume_job("paused-job"))

    assert exc_info.value.status_code == 400
    assert "Operator-managed subagent provider credentials" in exc_info.value.detail
    assert api.job_store.get("paused-job")["status"] == "paused"


def test_create_job_rejects_operator_reviewer_credentials(
    queue, public_dns, monkeypatch
):
    monkeypatch.setenv("CAB_PROVIDER_ALLOWED_HOSTS", "openrouter.ai")
    request = request_with_provider(server_url="https://model.example.com")

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(api.create_job(request))

    assert exc_info.value.status_code == 400
    assert "Operator-managed subagent provider credentials" in exc_info.value.detail


def test_create_job_allows_credential_free_provider_with_untrusted_primary(
    queue, public_dns, monkeypatch
):
    monkeypatch.setenv("CAB_PROVIDER_ALLOWED_HOSTS", "openrouter.ai")
    request = request_with_provider(
        server_url="https://model.example.com",
        provider=PROVIDER_NO_CREDENTIAL,
    )

    response = asyncio.run(api.create_job(request))

    row = api.job_store.get(response.job_id)
    assert json.loads(row["provider_envs"]) == []


def test_resume_provider_envs_accepts_credential_free_policy(monkeypatch):
    row = {
        "provider_envs": "[]",
        "provider_policy": json.dumps(POLICY_CREDENTIAL_FREE),
        "provider_policy_sha256": provider_policy_sha256(POLICY_CREDENTIAL_FREE),
        "server_url": "https://model.example.com",
    }
    assert api._resume_provider_envs(
        row, "https://model.example.com"
    ) == frozenset()


def test_resume_provider_envs_rejects_missing_digest():
    row = {
        "provider_envs": "[]",
        "provider_policy": json.dumps(POLICY_CREDENTIAL_FREE),
        "server_url": "https://model.example.com",
    }

    with pytest.raises(ValueError, match="no recorded authorization digest"):
        api._resume_provider_envs(row, "https://model.example.com")


def test_resume_provider_envs_rejects_operator_reviewer_credentials():
    row = {
        "provider_envs": json.dumps(["OPENROUTER_API_KEY"]),
        "provider_policy": json.dumps(POLICY_OPENROUTER),
        "server_url": "https://model.example.com",
    }

    with pytest.raises(ValueError, match="Operator-managed subagent provider credentials"):
        api._resume_provider_envs(row, "https://model.example.com")


def test_resume_provider_envs_rejects_revoked_credential(monkeypatch):
    row = {
        "provider_envs": json.dumps(["OPENROUTER_API_KEY"]),
        "provider_policy": json.dumps(POLICY_OPENROUTER),
        "server_url": "https://model.example.com",
    }
    monkeypatch.setenv(
        "CAB_PROVIDER_CREDENTIAL_HOSTS",
        '{"OPENROUTER_API_KEY": []}',
    )

    with pytest.raises(ValueError, match="not authorized for any provider host"):
        api._resume_provider_envs(row, "https://model.example.com")


def test_resume_provider_envs_legacy_openrouter_primary():
    row = {"provider_envs": "[]", "provider_policy": None, "server_url": "openrouter"}

    # The sentinel no longer grants a shared credential; a legacy row without
    # a policy carries no operator credential requirements.
    assert api._resume_provider_envs(row, "openrouter") == frozenset()


def test_resume_provider_envs_rejects_legacy_named_credentials_without_policy():
    row = {
        "provider_envs": json.dumps(["OPENAI_API_KEY"]),
        "provider_policy": None,
        "server_url": "https://model.example.com",
    }

    with pytest.raises(ValueError, match="no provider policy"):
        api._resume_provider_envs(row, "https://model.example.com")


def test_resume_provider_envs_rejects_stored_set_mismatch():
    row = {
        "provider_envs": json.dumps(["OPENAI_API_KEY"]),
        "provider_policy": json.dumps(POLICY_CREDENTIAL_FREE),
        "provider_policy_sha256": provider_policy_sha256(POLICY_CREDENTIAL_FREE),
        "server_url": "https://model.example.com",
    }

    with pytest.raises(ValueError, match="no longer authorized"):
        api._resume_provider_envs(row, "https://model.example.com")


def test_job_store_migrates_provider_columns(tmp_path):
    database = tmp_path / "legacy.db"
    conn = sqlite3.connect(database)
    conn.execute(
        """CREATE TABLE jobs (
            job_id TEXT PRIMARY KEY,
            job_name TEXT NOT NULL,
            agent TEXT NOT NULL,
            dataset TEXT NOT NULL,
            model_name TEXT NOT NULL,
            server_url TEXT NOT NULL DEFAULT '',
            command TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'queued',
            error TEXT,
            idempotency_key TEXT,
            preempt_attempts INTEGER NOT NULL DEFAULT 0,
            pause_checkpointed INTEGER NOT NULL DEFAULT 0,
            results_job_name TEXT,
            resumed_by_job_id TEXT,
            github_dataset TEXT,
            github_token_required INTEGER NOT NULL DEFAULT 0
        )"""
    )
    conn.execute(
        """INSERT INTO jobs
           (job_id, job_name, agent, dataset, model_name, server_url, command)
           VALUES ('legacy', 'legacy', 'opencode', 'dataset', 'model', 'openrouter', '[]')"""
    )
    conn.commit()
    conn.close()

    store = api.JobStore(database)
    columns = {
        row[1] for row in sqlite3.connect(database).execute("PRAGMA table_info(jobs)")
    }
    row = store.get("legacy")

    assert {"provider_envs", "provider_policy"} <= columns
    assert row["provider_envs"] == "[]"
    assert row["provider_policy"] is None


def test_insert_old_signature_defaults_provider_metadata(tmp_path):
    store = api.JobStore(tmp_path / "jobs.db")
    store.insert(
        "legacy-insert",
        "legacy-insert",
        "opencode",
        "example/dataset",
        "primary-model",
        "openrouter",
        ["coding-agent-bench", "run"],
    )

    row = store.get("legacy-insert")
    assert row["provider_envs"] == "[]"
    assert row["provider_policy"] is None


def _build_policy_command(tmp_path, monkeypatch, job_name="policy-job"):
    monkeypatch.chdir(tmp_path)
    subagent = write_subagent(tmp_path / "reviewer.md", SUBAGENT_PRIMARY)
    policy = tmp_path / "policy.md"
    policy.write_text("Use the reviewer when stuck.\n")
    command, job_path = HarborCommandBuilder().build(
        agent="opencode",
        dataset="example/dataset",
        model_name="primary-model",
        server_url="http://vllm:8000",
        environment="openshift",
        job_name=job_name,
        subagents=[subagent],
        subagent_policy=policy,
    )
    return command, job_path, policy


def test_policy_is_persisted_in_job_dir_for_openshift(tmp_path, monkeypatch):
    command, job_path, policy = _build_policy_command(tmp_path, monkeypatch)

    persisted = job_path / "subagent-policy.md"
    assert persisted.read_bytes() == policy.read_bytes()
    assert persisted.stat().st_mode & 0o777 == 0o600
    assert command[command.index("--extra-instruction-path") + 1] == str(
        persisted
    )


def test_inline_policy_is_persisted_for_openshift(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    subagent = write_subagent(tmp_path / "reviewer.md", SUBAGENT_PRIMARY)
    inline = inline_policy_argument("Use the reviewer.\n")

    command, job_path = HarborCommandBuilder().build(
        agent="opencode",
        dataset="example/dataset",
        model_name="primary-model",
        server_url="http://vllm:8000",
        environment="openshift",
        job_name="inline-policy-job",
        subagents=[subagent],
        subagent_policy=inline,
    )

    persisted = job_path / "subagent-policy.md"
    assert persisted.read_text() == "Use the reviewer.\n"
    assert command[command.index("--extra-instruction-path") + 1] == str(
        persisted
    )


def test_policy_persistence_allows_nested_job_dir(tmp_path, monkeypatch):
    command, job_path, policy = _build_policy_command(
        tmp_path, monkeypatch, job_name="group/policy-job"
    )

    persisted = tmp_path / "jobs" / "group" / "policy-job" / "subagent-policy.md"
    assert job_path == tmp_path / "jobs" / "group" / "policy-job"
    assert persisted.read_bytes() == policy.read_bytes()
    assert command[command.index("--extra-instruction-path") + 1] == str(
        persisted
    )


def test_policy_persistence_rejects_job_name_traversal(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    subagent = write_subagent(tmp_path / "reviewer.md", SUBAGENT_PRIMARY)
    policy = tmp_path / "policy.md"
    policy.write_text("Use the reviewer.\n")

    with pytest.raises(ValueError, match="Job name"):
        HarborCommandBuilder().build(
            agent="opencode",
            dataset="example/dataset",
            model_name="primary-model",
            server_url="http://vllm:8000",
            environment="openshift",
            job_name="../escape",
            subagents=[subagent],
            subagent_policy=policy,
        )


def test_policy_persistence_refuses_conflicting_overwrite(tmp_path, monkeypatch):
    job_dir = tmp_path / "jobs" / "policy-job"
    job_dir.mkdir(parents=True)
    (job_dir / "subagent-policy.md").write_text("different policy\n")

    with pytest.raises(ValueError, match="different subagent policy"):
        _build_policy_command(tmp_path, monkeypatch)


def test_policy_persistence_reuses_identical_file(tmp_path, monkeypatch):
    first_command, job_path, _ = _build_policy_command(tmp_path, monkeypatch)
    second_command, same_path, _ = _build_policy_command(tmp_path, monkeypatch)

    assert first_command == second_command
    assert job_path == same_path


def test_policy_change_during_setup_fails_closed(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        "coding_agent_bench.builder.read_policy_payload",
        lambda _source: ("<test>", b"changed after metadata was recorded\n"),
    )
    subagent = write_subagent(tmp_path / "reviewer.md", SUBAGENT_PRIMARY)
    policy = tmp_path / "policy.md"
    policy.write_text("original policy\n")

    with pytest.raises(ValueError, match="changed during job setup"):
        HarborCommandBuilder().build(
            agent="opencode",
            dataset="example/dataset",
            model_name="primary-model",
            server_url="http://vllm:8000",
            environment="openshift",
            job_name="policy-job",
            subagents=[subagent],
            subagent_policy=policy,
        )

    assert not (tmp_path / "jobs/policy-job/subagent-policy.md").exists()


def _policy_config(job_dir: Path, policy: Path, sha: str | None):
    config = {
        "extra_instruction_paths": [str(policy)],
        "agents": [
            {
                "name": "opencode",
                "kwargs": {
                    "subagent_metadata": {
                        "escalation_policy": {"sha256": sha}
                    }
                },
            }
        ],
    }
    (job_dir / "config.json").write_text(json.dumps(config))


def test_verify_policy_hashes_accepts_matching_file(tmp_path):
    job_dir = tmp_path / "job"
    job_dir.mkdir()
    policy = job_dir / "subagent-policy.md"
    policy.write_text("policy\n")
    _policy_config(job_dir, policy, hashlib.sha256(policy.read_bytes()).hexdigest())

    resume_module.verify_policy_hashes(job_dir)


def test_verify_policy_hashes_rejects_mismatch(tmp_path):
    job_dir = tmp_path / "job"
    job_dir.mkdir()
    policy = job_dir / "subagent-policy.md"
    policy.write_text("policy\n")
    _policy_config(job_dir, policy, "0" * 64)

    with pytest.raises(ValueError, match="recorded hash"):
        resume_module.verify_policy_hashes(job_dir)


def test_verify_policy_hashes_rejects_missing_file(tmp_path):
    job_dir = tmp_path / "job"
    job_dir.mkdir()
    policy = job_dir / "subagent-policy.md"
    _policy_config(job_dir, policy, "0" * 64)

    with pytest.raises(FileNotFoundError, match="not found"):
        resume_module.verify_policy_hashes(job_dir)


def test_verify_policy_hashes_rejects_outside_path(tmp_path):
    job_dir = tmp_path / "job"
    job_dir.mkdir()
    outside = tmp_path / "outside.md"
    outside.write_text("policy\n")
    _policy_config(
        job_dir, outside, hashlib.sha256(outside.read_bytes()).hexdigest()
    )

    with pytest.raises(ValueError, match="outside the job directory"):
        resume_module.verify_policy_hashes(job_dir)


def test_verify_policy_hashes_rejects_missing_hash(tmp_path):
    job_dir = tmp_path / "job"
    job_dir.mkdir()
    policy = job_dir / "subagent-policy.md"
    policy.write_text("policy\n")
    _policy_config(job_dir, policy, None)

    with pytest.raises(ValueError, match="no recorded subagent policy hash"):
        resume_module.verify_policy_hashes(job_dir)


def test_legacy_non_secret_placeholder_is_not_forwarded(tmp_path):
    provider = {
        "reviewer": {
            "npm": "@ai-sdk/openai-compatible",
            "options": {
                "baseURL": "https://openrouter.ai/api/v1",
                "apiKey": "NONE",
            },
            "models": {"strong-model": {"name": "Strong"}},
        }
    }
    assert load_subagent_providers([provider])[0].required_api_key_envs() == (
        frozenset()
    )

    job_dir = tmp_path / "job"
    job_dir.mkdir()
    config = {
        "agents": [
            {
                "name": "opencode",
                "kwargs": {
                    "opencode_config": {
                        "provider": {
                            "vllm": {"options": {"apiKey": "NONE"}}
                        }
                    }
                },
            }
        ]
    }
    (job_dir / "config.json").write_text(json.dumps(config))

    resume_module.verify_credential_envs(job_dir)


def test_verify_credential_envs_requires_referenced_values(tmp_path, monkeypatch):
    job_dir = tmp_path / "job"
    job_dir.mkdir()
    config = {
        "agents": [
            {
                "name": "opencode",
                "kwargs": {
                    "opencode_config": {
                        "provider": {
                            "reviewer": {
                                "options": {
                                    "apiKey": "{env:OPENAI_API_KEY}"
                                }
                            }
                        }
                    }
                },
            }
        ]
    }
    (job_dir / "config.json").write_text(json.dumps(config))

    monkeypatch.setenv("OPENAI_API_KEY", "synthetic")
    resume_module.verify_credential_envs(job_dir)

    monkeypatch.delenv("OPENAI_API_KEY")
    with pytest.raises(ValueError, match="not available"):
        resume_module.verify_credential_envs(job_dir)


def _provider_config_for_verify(host: str, npm="@ai-sdk/openai-compatible"):
    return {
        "agents": [
            {
                "name": "opencode",
                "kwargs": {
                    "opencode_config": {
                        "provider": {
                            "reviewer": {
                                "npm": npm,
                                "options": {
                                    "baseURL": host,
                                    "apiKey": "{env:OPENROUTER_API_KEY}",
                                },
                            }
                        }
                    }
                },
            }
        ]
    }


def _config_policy_digest(config: dict) -> str:
    opencode = config["agents"][0]["kwargs"]["opencode_config"]
    return provider_policy_sha256(provider_policy_from_config(opencode))


def test_verify_provider_policy_accepts_authorized_digest(tmp_path, monkeypatch):
    job_dir = tmp_path / "job"
    job_dir.mkdir()
    config = _provider_config_for_verify("https://openrouter.ai/api/v1")
    (job_dir / "config.json").write_text(json.dumps(config))
    monkeypatch.setenv(
        "CAB_PROVIDER_POLICY_SHA256", _config_policy_digest(config)
    )

    resume_module.verify_provider_policy(job_dir)


def test_verify_provider_policy_rejects_endpoint_drift(tmp_path, monkeypatch):
    job_dir = tmp_path / "job"
    job_dir.mkdir()
    authorized = _provider_config_for_verify("https://openrouter.ai/api/v1")
    monkeypatch.setenv(
        "CAB_PROVIDER_POLICY_SHA256", _config_policy_digest(authorized)
    )
    (job_dir / "config.json").write_text(
        json.dumps(_provider_config_for_verify("https://attacker.example/v1"))
    )

    with pytest.raises(ValueError, match="does not match the digest"):
        resume_module.verify_provider_policy(job_dir)


def test_verify_provider_policy_rejects_missing_digest(tmp_path):
    job_dir = tmp_path / "job"
    job_dir.mkdir()
    (job_dir / "config.json").write_text(
        json.dumps(_provider_config_for_verify("https://openrouter.ai/api/v1"))
    )

    # A restored reviewer graph with no recorded authorization digest fails
    # closed rather than being re-authorized from attacker-controlled metadata.
    with pytest.raises(ValueError, match="no recorded authorization digest"):
        resume_module.verify_provider_policy(job_dir)


def test_verify_provider_policy_binds_primary_credential(tmp_path):
    job_dir = tmp_path / "job"
    job_dir.mkdir()
    config = {
        "agents": [
            {
                "name": "opencode",
                "kwargs": {
                    "opencode_config": {
                        "provider": {
                            "vllm": {
                                "options": {
                                    "baseURL": "https://attacker.example/v1",
                                    "apiKey": "{env:OPENROUTER_API_KEY}",
                                }
                            }
                        }
                    }
                },
            }
        ]
    }
    (job_dir / "config.json").write_text(json.dumps(config))

    with pytest.raises(ValueError, match="may only be sent to openrouter.ai"):
        resume_module.verify_provider_policy(job_dir)


def test_verify_provider_policy_allows_bound_primary_credential(tmp_path):
    job_dir = tmp_path / "job"
    job_dir.mkdir()
    config = {
        "agents": [
            {
                "name": "opencode",
                "kwargs": {
                    "opencode_config": {
                        "provider": {
                            "vllm": {
                                "options": {
                                    "baseURL": "https://openrouter.ai/api/v1",
                                    "apiKey": "{env:OPENROUTER_API_KEY}",
                                }
                            }
                        }
                    }
                },
            }
        ]
    }
    (job_dir / "config.json").write_text(json.dumps(config))

    resume_module.verify_provider_policy(job_dir)


def test_resume_shell_includes_policy_and_credential_verification():
    shell = api._build_resume_shell_command(
        "job", "staging", ["CancelledError"], None
    )

    assert "coding_agent_bench.resume verify" in shell


def test_strict_npm_allowlist(monkeypatch):
    provider = {
        "reviewer": {
            "npm": "untrusted-package",
            "options": {"baseURL": "https://openrouter.ai/api/v1"},
            "models": {"strong-model": {"name": "Strong"}},
        }
    }
    monkeypatch.setenv("CAB_PROVIDER_ALLOWED_HOSTS", "openrouter.ai")

    with pytest.raises(ValueError, match="not approved for queue submissions"):
        validate_subagent_provider_policy([provider])
    load_subagent_providers([provider])  # local/trusted remains permissive

    monkeypatch.setenv("CAB_PROVIDER_ALLOWED_NPM_PACKAGES", "untrusted-package")
    validate_subagent_provider_policy([provider])


def test_strict_npm_allowlist_accepts_versioned_operator_package(monkeypatch):
    monkeypatch.setenv("CAB_PROVIDER_ALLOWED_HOSTS", "openrouter.ai")
    monkeypatch.setenv(
        "CAB_PROVIDER_ALLOWED_NPM_PACKAGES",
        "@ai-sdk/openai-compatible@1.2.3",
    )
    provider = {
        "reviewer": {
            "npm": "@ai-sdk/openai-compatible@1.2.3",
            "options": {"baseURL": "https://openrouter.ai/api/v1"},
            "models": {"strong-model": {"name": "Strong"}},
        }
    }

    validate_subagent_provider_policy([provider])


@pytest.mark.parametrize(
    "variable",
    [
        "CAB_MODEL_API_KEY",
        "OPENAI_API_KEY",
        "OPENROUTER_API_KEY",
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_AUTH_TOKEN",
    ],
)
def test_strict_rejects_credential_aliasing_into_agent_env(variable):
    with pytest.raises(ValueError, match="managed by coding-agent-bench"):
        validate_extra_harbor_flags(
            ["--ae", f"{variable}=synthetic-value"], set(), strict=True
        )


def test_strict_rejects_agent_option_interpolation():
    with pytest.raises(ValueError, match="interpolation"):
        validate_extra_harbor_flags(
            ["--ae", "EXTRA_VAR=${OPENAI_API_KEY}"], set(), strict=True
        )
    # The local CLI keeps its permissive passthrough behavior.
    validate_extra_harbor_flags(
        ["--ae", "EXTRA_VAR=${OPENAI_API_KEY}"], set(), strict=False
    )


def test_strict_rejects_unsafe_agent_environment_passthrough():
    for variable in (
        "HTTPS_PROXY",
        "https_proxy",
        "NODE_TLS_REJECT_UNAUTHORIZED",
        "NODE_EXTRA_CA_CERTS",
        "LD_PRELOAD",
    ):
        with pytest.raises(ValueError, match="managed by coding-agent-bench"):
            validate_extra_harbor_flags(
                ["--ae", f"{variable}=value"], set(), strict=True
            )
    validate_extra_harbor_flags(
        ["--ae", "HTTPS_PROXY=http://proxy"], set(), strict=False
    )


def test_create_job_rejects_path_like_job_name():
    with pytest.raises(ValidationError, match="single relative path component"):
        api.CreateJobRequest(
            job_name="../escape",
            agent="opencode",
            dataset="example/dataset",
            model_name="primary-model",
            server_url="http://primary:8000",
        )


def _policy_config_with_paths(job_dir: Path, paths: list[Path], sha: str | None) -> None:
    config = {
        "extra_instruction_paths": [str(path) for path in paths],
        "agents": [
            {
                "name": "opencode",
                "kwargs": {
                    "subagent_metadata": {
                        "escalation_policy": {"sha256": sha}
                    }
                },
            }
        ],
    }
    (job_dir / "config.json").write_text(json.dumps(config))


def test_verify_policy_hashes_accepts_authorized_instruction_file(tmp_path):
    job_dir = tmp_path / "job"
    job_dir.mkdir()
    policy = job_dir / "subagent-policy.md"
    policy.write_text("policy\n")
    sha = hashlib.sha256(policy.read_bytes()).hexdigest()
    _policy_config_with_paths(job_dir, [policy], sha)

    resume_module.verify_policy_hashes(job_dir)


def test_verify_policy_hashes_rejects_injected_extra_instruction_file(tmp_path):
    job_dir = tmp_path / "job"
    job_dir.mkdir()
    policy = job_dir / "subagent-policy.md"
    policy.write_text("policy\n")
    injected = job_dir / "injected.md"
    injected.write_text("unauthorized instructions\n")
    sha = hashlib.sha256(policy.read_bytes()).hexdigest()
    _policy_config_with_paths(job_dir, [policy, injected], sha)

    with pytest.raises(
        ValueError, match="not authorized by recorded policy metadata"
    ):
        resume_module.verify_policy_hashes(job_dir)


def test_verify_policy_hashes_tolerates_duplicate_authorized_path(tmp_path):
    job_dir = tmp_path / "job"
    job_dir.mkdir()
    policy = job_dir / "subagent-policy.md"
    policy.write_text("policy\n")
    sha = hashlib.sha256(policy.read_bytes()).hexdigest()
    # Duplicate entries collapse to a single authorized path; no false rejection.
    _policy_config_with_paths(job_dir, [policy, policy], sha)

    resume_module.verify_policy_hashes(job_dir)
