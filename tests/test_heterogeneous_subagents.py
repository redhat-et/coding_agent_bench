"""Role-agnostic, heterogeneous OpenCode subagent configuration tests.

These tests assert that subagents are generic: each carries its own name,
prompt, model, provider, endpoint, permissions, and passthrough metadata, and
that multiple unrelated roles can run in one job. A reviewer is only one role.
"""

import json

import pytest
from typer.testing import CliRunner

from coding_agent_bench import api
from coding_agent_bench.agents.configs import OpenCodeAgentConfig
from coding_agent_bench.cli import app
from coding_agent_bench.subagents import (
    load_subagent_definitions,
    load_subagent_providers,
    validate_subagent_configuration,
)


ARCHITECT = """---
name: architect
description: Plans an approach before edits
mode: subagent
model: planner/architect-model
temperature: 0.1
top_p: 0.9
permission:
  edit: deny
  bash: deny
---
You are an architect. Produce a plan and do not edit files.
"""

IMPLEMENTER = """---
name: implementer
description: Makes code changes
mode: subagent
model: coder/code-model
temperature: 0.2
permission:
  edit: allow
  bash: allow
---
You implement the plan and run build commands.
"""

TESTER = """---
name: test-writer
description: Writes and runs tests
mode: subagent
model: tester/test-model
permission:
  edit: allow
  bash: allow
tools:
  webfetch: true
  write: true
---
You design, write, and run tests.
"""

PROVIDERS = {
    "planner": {
        "npm": "@ai-sdk/openai-compatible",
        "name": "Planner endpoint",
        "options": {"baseURL": "https://planner.internal/v1"},
        "models": {"architect-model": {"name": "architect-model"}},
    },
    "coder": {
        "npm": "@ai-sdk/openai-compatible",
        "name": "Coder endpoint",
        "options": {"baseURL": "https://coder.internal/v1"},
        "models": {"code-model": {"name": "code-model"}},
    },
    "tester": {
        "npm": "@ai-sdk/openai-compatible",
        "name": "Tester endpoint",
        "options": {"baseURL": "https://tester.internal/v1"},
        "models": {"test-model": {"name": "test-model"}},
    },
}


def _opencode_config(result):
    value = result.agent_kwargs["opencode_config"]
    return json.loads(value) if isinstance(value, str) else value


@pytest.fixture
def heterogeneous(tmp_path):
    paths = []
    for name, body in (
        ("architect", ARCHITECT),
        ("implementer", IMPLEMENTER),
        ("tester", TESTER),
    ):
        path = tmp_path / f"{name}.md"
        path.write_text(body)
        paths.append(path)
    provider_path = tmp_path / "providers.json"
    provider_path.write_text(json.dumps(PROVIDERS))
    return paths, provider_path


def test_three_heterogeneous_subagents_translate_independently(heterogeneous):
    paths, provider_path = heterogeneous

    result = OpenCodeAgentConfig().configure(
        model_name="primary-model",
        server_url="http://primary:8000",
        subagents=paths,
        subagent_providers=[provider_path],
    )
    config = _opencode_config(result)
    agents = config["agent"]

    assert set(agents) == {"architect", "implementer", "test-writer"}

    assert agents["architect"]["model"] == "planner/architect-model"
    assert agents["implementer"]["model"] == "coder/code-model"
    assert agents["test-writer"]["model"] == "tester/test-model"

    # distinct prompts are preserved verbatim from each definition body
    assert agents["architect"]["prompt"].startswith("You are an architect")
    assert agents["implementer"]["prompt"].startswith("You implement")
    assert agents["test-writer"]["prompt"].startswith("You design")

    # read-only vs writable / executable permissions are honored per role
    assert agents["architect"]["permission"] == {"edit": "deny", "bash": "deny"}
    assert agents["implementer"]["permission"] == {"edit": "allow", "bash": "allow"}
    assert agents["test-writer"]["permission"] == {"edit": "allow", "bash": "allow"}

    # tools passthrough
    assert agents["test-writer"]["tools"] == {"webfetch": True, "write": True}

    # model-specific parameters passthrough
    assert agents["architect"]["temperature"] == 0.1
    assert agents["architect"]["top_p"] == 0.9

    # name is stripped from native config; mode retained
    assert "name" not in agents["architect"]
    assert agents["architect"]["mode"] == "subagent"

    # independent providers + endpoints
    providers = config["provider"]
    assert providers["planner"]["options"]["baseURL"] == "https://planner.internal/v1"
    assert providers["coder"]["options"]["baseURL"] == "https://coder.internal/v1"
    assert providers["tester"]["options"]["baseURL"] == "https://tester.internal/v1"

    metadata = result.agent_kwargs["subagent_metadata"]
    assert {d["name"] for d in metadata["definitions"]} == {
        "architect",
        "implementer",
        "test-writer",
    }
    assert {p["name"] for p in metadata["providers"]} == {"planner", "coder", "tester"}


def test_subagents_can_reference_the_primary_model(tmp_path):
    for name in ("lead", "helper"):
        (tmp_path / f"{name}.md").write_text(
            f"---\nname: {name}\ndescription: {name} role\nmode: subagent\n"
            "model: vllm/primary-model\n---\nPrompt for {name}.\n".format(name=name)
        )
    paths = [tmp_path / "lead.md", tmp_path / "helper.md"]

    result = OpenCodeAgentConfig().configure(
        model_name="primary-model",
        server_url="http://primary:8000",
        subagents=paths,
    )
    config = _opencode_config(result)
    assert config["agent"]["lead"]["model"] == "vllm/primary-model"
    assert config["agent"]["helper"]["model"] == "vllm/primary-model"


def test_primary_reference_uses_native_openai_provider_id(tmp_path):
    path = tmp_path / "helper.md"
    path.write_text(
        "---\nname: helper\ndescription: helper\nmode: subagent\n"
        "model: openai/primary-model\n---\nHelp.\n"
    )
    providers = load_subagent_providers([])
    definitions = load_subagent_definitions([path])
    # Native OpenAI primary provider id must be accepted for the primary ref.
    validate_subagent_configuration(
        definitions, providers, "primary-model", primary_provider_id="openai"
    )


def test_reviewer_example_still_validates():
    paths = ["examples/opencode/reviewer-subagent.md"]
    providers = load_subagent_providers(["examples/opencode/reviewer-provider.json"])
    definitions = load_subagent_definitions(paths)
    validate_subagent_configuration(
        definitions, providers, "primary-model", primary_provider_id="vllm"
    )
    assert definitions[0].name == "reviewer"


def test_api_accepts_multiple_heterogeneous_subagents():
    request = api.CreateJobRequest(
        job_name="heterogeneous",
        agent="opencode",
        dataset="example/dataset",
        model_name="primary-model",
        server_url="http://primary:8000",
        subagents=[ARCHITECT, IMPLEMENTER, TESTER],
        subagent_providers=[PROVIDERS],
    )
    assert len(request.subagents) == 3
    assert request.subagent_providers == [PROVIDERS]


def test_api_rejects_unreferenced_and_unknown_providers():
    with pytest.raises(ValueError, match="not referenced"):
        api.CreateJobRequest(
            job_name="unreferenced",
            agent="opencode",
            dataset="example/dataset",
            model_name="primary-model",
            server_url="http://primary:8000",
            subagents=[ARCHITECT],
            subagent_providers=[{**PROVIDERS}],
        )
    with pytest.raises(ValueError, match="not configured"):
        api.CreateJobRequest(
            job_name="unknown",
            agent="opencode",
            dataset="example/dataset",
            model_name="primary-model",
            server_url="http://primary:8000",
            subagents=[ARCHITECT.replace("planner/architect-model", "ghost/x")],
        )


def test_api_rejects_missing_provider_model():
    bad = {
        "planner": {
            "npm": "@ai-sdk/openai-compatible",
            "options": {"baseURL": "https://planner.internal/v1"},
            "models": {"other-model": {"name": "other-model"}},
        }
    }
    with pytest.raises(ValueError, match="does not define subagent model"):
        api.CreateJobRequest(
            job_name="missing-model",
            agent="opencode",
            dataset="example/dataset",
            model_name="primary-model",
            server_url="http://primary:8000",
            subagents=[ARCHITECT],
            subagent_providers=[bad],
        )


def test_cli_accepts_multiple_subagents(heterogeneous, monkeypatch):
    paths, provider_path = heterogeneous
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    result = CliRunner(env={"COLUMNS": "240"}).invoke(
        app,
        [
            "run",
            "--agent",
            "opencode",
            "--dataset",
            "example/dataset",
            "--model-name",
            "primary-model",
            "--server-url",
            "http://vllm:8000",
            "--subagent",
            str(paths[0]),
            "--subagent",
            str(paths[1]),
            "--subagent",
            str(paths[2]),
            "--subagent-provider",
            str(provider_path),
            "--dry-run",
        ],
    )
    assert result.exit_code == 0, result.output
    # All three role definitions and their independent providers are forwarded
    # into the generated OpenCode config (embedded in Harbor's --ak kwargs).
    for expected in ("architect", "implementer", "test-writer"):
        assert expected in result.output, expected
    for expected in ("planner", "coder", "tester"):
        assert expected in result.output, expected


def test_ui_renders_multi_subagent_controls():
    page = api.build_submit_form_html(["primary-model"], ["opencode"], [], False)
    # Dynamic add/remove controls for subagents and providers.
    assert "opencode_subagents_container" in page
    assert "opencode_providers_container" in page
    assert "addSubagentEntry" in page and "removeSubagentEntry" in page
    assert "addProviderEntry" in page and "removeProviderEntry" in page
    # Submission gathers *all* entries, not a single one.
    assert "#opencode_subagents_container .subagent-markdown" in page
    assert "#opencode_providers_container .subagent-provider-json" in page
    # Backward-compatible single-field ids/classes are preserved.
    assert 'id="opencode_subagent"' in page
    assert 'class="subagent-markdown"' in page
    assert 'id="opencode_subagent_provider"' in page
    assert 'class="subagent-provider-json"' in page
