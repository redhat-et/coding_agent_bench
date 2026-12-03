import base64
import json
import shlex

import pytest

from coding_agent_bench import api
from coding_agent_bench.agents.configs import OpenCodeAgentConfig
from coding_agent_bench.builder import HarborCommandBuilder
from coding_agent_bench.job import OpenshiftJob
from coding_agent_bench.subagents import (
    SUBAGENT_PROVIDER_INLINE_PREFIX,
    encode_remote_path_arguments,
    inline_provider_argument,
    inline_subagent_argument,
    load_subagent_providers,
)
from scripts.calculate_metrics import run_identity


def _opencode_config(result):
    """OpenCode config is JSON text on the agent kwargs (Harbor contract)."""
    value = result.agent_kwargs["opencode_config"]
    return json.loads(value) if isinstance(value, str) else value


SUBAGENT_MARKDOWN = """---
name: reviewer
description: Review code
mode: subagent
model: reviewer/strong-model
permission:
  edit: deny
  bash: deny
---
Review the implementation.
"""

PROVIDER_DOCUMENT = {
    "reviewer": {
        "npm": "@ai-sdk/openai-compatible",
        "name": "Reviewer",
        "options": {
            "baseURL": "https://reviewer.example.com/api",
            "apiKey": "{env:OPENAI_API_KEY}",
        },
        "models": {
            "strong-model": {
                "name": "Strong model",
                "limit": {"context": 1000, "output": 250},
            }
        },
    }
}


@pytest.fixture
def inputs(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-openai-test")
    subagent = tmp_path / "reviewer.md"
    subagent.write_text(SUBAGENT_MARKDOWN)
    provider = tmp_path / "reviewer.json"
    provider.write_text(json.dumps(PROVIDER_DOCUMENT))
    return subagent, provider


def test_independent_provider_preserves_endpoint_limits_and_credentials(inputs):
    subagent, provider = inputs

    result = OpenCodeAgentConfig().configure(
        model_name="primary-model",
        server_url="http://primary:8000",
        model_max_len=1000,
        subagents=[subagent],
        subagent_providers=[provider],
    )
    config = _opencode_config(result)

    assert config["provider"]["vllm"]["options"]["baseURL"] == "http://primary:8000/v1"
    reviewer = config["provider"]["reviewer"]
    assert reviewer["options"]["baseURL"] == "https://reviewer.example.com/api/v1"
    assert reviewer["options"]["apiKey"] == "{env:OPENAI_API_KEY}"
    assert reviewer["models"]["strong-model"]["limit"] == {
        "context": 1000,
        "output": 250,
    }
    assert config["agent"]["reviewer"]["model"] == "reviewer/strong-model"
    metadata = result.agent_kwargs["subagent_metadata"]["providers"][0]
    assert metadata["name"] == "reviewer"
    assert metadata["sha256"] != metadata["configuration_sha256"]


@pytest.mark.parametrize(
    ("document", "message"),
    [
        ({"vllm": {}}, "reserved"),
        ({"reviewer": {"npm": "x", "options": {"baseURL": "ftp://x"}}}, "HTTP"),
        (
            {"reviewer": {"npm": "x", "options": {"baseURL": "https://*.example"}}},
            "wildcard",
        ),
        (
            {"reviewer": {"npm": "x", "options": {"baseURL": "https://x:0"}}},
            "port",
        ),
        (
            {"reviewer": {"npm": "x", "options": {"apiKey": "raw-secret"}}},
            "must use",
        ),
        (
            {"reviewer": {"npm": "x", "options": {"apiKey": "{env:AWS_SECRET_ACCESS_KEY}"}}},
            "unsupported credential",
        ),
        (
            {
                "reviewer": {
                    "npm": "x",
                    "models": {"m": {"limit": {"context": 0}}},
                }
            },
            "positive integer",
        ),
        ({"reviewer": {"npm": "x"}}, "mapping"),
    ],
)
def test_invalid_provider_documents(document, message):
    with pytest.raises(ValueError, match=message):
        load_subagent_providers([document])


def test_duplicate_provider_names_are_rejected(tmp_path):
    first = tmp_path / "first.json"
    second = tmp_path / "second.json"
    first.write_text(json.dumps(PROVIDER_DOCUMENT))
    second.write_text(json.dumps(PROVIDER_DOCUMENT))

    with pytest.raises(ValueError, match="Duplicate OpenCode subagent provider name"):
        load_subagent_providers([first, second])


def test_provider_requires_subagent_and_opencode_harness(inputs):
    _, provider = inputs

    with pytest.raises(ValueError, match="require at least one --subagent"):
        HarborCommandBuilder().build(
            agent="opencode",
            dataset="example/dataset",
            model_name="primary-model",
            server_url="http://primary:8000",
            environment="docker",
            subagent_providers=[provider],
        )
    with pytest.raises(ValueError, match="only supported with --agent opencode"):
        HarborCommandBuilder().build(
            agent="oracle",
            dataset="example/dataset",
            model_name="primary-model",
            server_url="http://primary:8000",
            environment="docker",
            subagents=["unused"],
            subagent_providers=[provider],
        )


def test_local_command_adds_reviewer_network_host_and_serializes_json(inputs):
    subagent, provider = inputs

    command, _ = HarborCommandBuilder().build(
        agent="opencode",
        dataset="example/dataset",
        model_name="primary-model",
        server_url="http://primary:8000",
        environment="docker",
        subagents=[subagent],
        subagent_providers=[provider],
    )

    assert command[command.index("--allow-agent-host") + 1] == "reviewer.example.com"
    argument = next(
        value
        for flag, value in zip(command, command[1:])
        if flag == "--ak" and value.startswith("opencode_config=")
    )
    key, value = argument.split("=", 1)
    assert key == "opencode_config"
    assert json.loads(value)["provider"]["reviewer"]["options"]["apiKey"] == (
        "{env:OPENAI_API_KEY}"
    )


def test_remote_provider_is_encoded_and_operator_secret_is_not_injected(inputs):
    _, provider = inputs
    arguments = encode_remote_path_arguments(
        ["coding-agent-bench", "run", "--subagent-provider", str(provider)],
        "--subagent-provider",
        SUBAGENT_PROVIDER_INLINE_PREFIX,
    )
    encoded = arguments[-1]
    assert encoded.startswith(SUBAGENT_PROVIDER_INLINE_PREFIX)
    assert load_subagent_providers([encoded])[0].name == "reviewer"

    openrouter_document = {
        "reviewer": {
            "npm": "@ai-sdk/openai-compatible",
            "options": {
                "baseURL": "https://openrouter.ai/api/v1",
                "apiKey": "{env:OPENROUTER_API_KEY}",
            },
            "models": {"model": {}},
        }
    }
    command = [
        "coding-agent-bench",
        "run",
        "--subagent-provider",
        inline_provider_argument(openrouter_document),
    ]
    env = OpenshiftJob("provider-test")._job_spec(command)["spec"]["template"][
        "spec"
    ]["containers"][0]["env"]
    names = [item["name"] for item in env]
    # Operator subagent provider credentials are never forwarded into the task pod.
    assert "OPENROUTER_API_KEY" not in names
    assert shlex.join(command) in OpenshiftJob("provider-test")._job_spec(command)[
        "spec"
    ]["template"]["spec"]["containers"][0]["args"][0]


def test_api_and_ui_support_provider_configuration():
    request = api.CreateJobRequest(
        job_name="provider-job",
        agent="opencode",
        dataset="example/dataset",
        model_name="primary-model",
        server_url="http://primary:8000",
        subagents=[SUBAGENT_MARKDOWN],
        subagent_providers=[PROVIDER_DOCUMENT],
    )
    command = api.build_cli_command(request)

    assert command[command.index("--subagent") + 1].startswith(
        "opencode-subagent:"
    )
    provider_argument = command[command.index("--subagent-provider") + 1]
    assert base64.b64decode(provider_argument.removeprefix(
        SUBAGENT_PROVIDER_INLINE_PREFIX
    )) == json.dumps(
        PROVIDER_DOCUMENT, sort_keys=True, separators=(",", ":")
    ).encode()
    assert api.inline_subagent_argument is inline_subagent_argument

    page = api.build_submit_form_html(["primary-model"], ["opencode"], [], False)
    assert "opencode_subagent_provider" in page


def _write_identity(path, endpoint, output_limit=250, provider_id="vllm"):
    path.mkdir(parents=True)
    (path / "config.json").write_text(
        json.dumps(
            {
                "datasets": [{"name": "example/dataset"}],
                "agents": [
                    {
                        "name": "opencode",
                        "model_name": f"{provider_id}/primary-model",
                        "kwargs": {
                            "version": "1.18.1",
                            "subagent_metadata": {
                                "definitions": [
                                    {
                                        "name": "reviewer",
                                        "model": "reviewer/strong-model",
                                        "markdown_sha256": "definition-hash",
                                    }
                                ],
                                "providers": [
                                    {
                                        "name": "reviewer",
                                        "source": "source",
                                        "sha256": "source-hash",
                                        "configuration_sha256": "provider-config-hash",
                                    }
                                ],
                            },
                            "opencode_config": {
                                "provider": {
                                    "reviewer": {
                                        "options": {"baseURL": endpoint},
                                        "models": {
                                            "strong-model": {
                                                "limit": {
                                                    "context": 1000,
                                                    "output": output_limit,
                                                }
                                            }
                                        },
                                    }
                                }
                            },
                        },
                    }
                ],
            }
        )
    )


def test_run_identity_ignores_only_provider_endpoint_changes(tmp_path):
    _write_identity(tmp_path / "one", "https://one.example.com/v1")
    _write_identity(tmp_path / "two", "https://two.example.com/v1")
    _write_identity(tmp_path / "limits", "https://one.example.com/v1", 300)

    assert run_identity(tmp_path / "one") == run_identity(tmp_path / "two")
    assert run_identity(tmp_path / "one") != run_identity(tmp_path / "limits")


def _write_primary_identity(path, endpoint):
    path.mkdir(parents=True)
    (path / "config.json").write_text(
        json.dumps(
            {
                "datasets": [{"name": "example/dataset"}],
                "agents": [
                    {
                        "name": "opencode",
                        "model_name": "vllm/primary-model",
                        "kwargs": {
                            "opencode_config": {
                                "model": "vllm/primary-model",
                                "provider": {
                                    "vllm": {
                                        "options": {"baseURL": endpoint},
                                        "models": {"primary-model": {"name": "m"}},
                                    }
                                },
                            }
                        },
                    }
                ],
            }
        )
    )


def test_run_identity_ignores_primary_provider_endpoint_changes(tmp_path):
    _write_primary_identity(tmp_path / "one", "https://one.example.com/v1")
    _write_primary_identity(tmp_path / "two", "https://two.example.com/v1")

    assert run_identity(tmp_path / "one") == run_identity(tmp_path / "two")


def test_run_identity_distinguishes_primary_provider(tmp_path):
    _write_identity(tmp_path / "vllm", "https://one.example.com/v1")
    _write_identity(
        tmp_path / "openai",
        "https://api.openai.com/v1",
        provider_id="openai",
    )

    # Native OpenAI and vLLM runs for the same model name must not average.
    assert run_identity(tmp_path / "vllm") != run_identity(tmp_path / "openai")


def test_subagent_may_reference_native_openai_primary():
    subagent = SUBAGENT_MARKDOWN.replace(
        "reviewer/strong-model", "openai/primary-model"
    )

    result = OpenCodeAgentConfig().configure(
        model_name="primary-model",
        server_url="https://api.openai.com/v1",
        api_key="sk-test",
        subagents=[inline_subagent_argument(subagent)],
    )

    config = _opencode_config(result)
    assert config["model"] == "openai/primary-model"
    assert config["agent"]["reviewer"]["model"] == "openai/primary-model"


def test_reviewer_provider_named_active_primary_is_rejected():
    provider = {
        "openai": {
            "npm": "@ai-sdk/openai",
            "options": {
                "baseURL": "https://api.openai.com/v1",
                "apiKey": "{env:OPENAI_API_KEY}",
            },
            "models": {"strong-model": {"name": "Strong model"}},
        }
    }
    subagent = SUBAGENT_MARKDOWN.replace(
        "reviewer/strong-model", "openai/strong-model"
    )

    with pytest.raises(ValueError, match="reserved for the primary"):
        OpenCodeAgentConfig().configure(
            model_name="primary-model",
            server_url="https://api.openai.com/v1",
            api_key="sk-test",
            subagents=[inline_subagent_argument(subagent)],
            subagent_providers=[provider],
        )


def test_reviewer_provider_named_openai_allowed_when_primary_is_vllm(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-openai-test")
    provider = {
        "openai": {
            "npm": "@ai-sdk/openai",
            "options": {
                "baseURL": "https://api.openai.com/v1",
                "apiKey": "{env:OPENAI_API_KEY}",
            },
            "models": {"strong-model": {"name": "Strong model"}},
        }
    }
    subagent = SUBAGENT_MARKDOWN.replace(
        "reviewer/strong-model", "openai/strong-model"
    )

    result = OpenCodeAgentConfig().configure(
        model_name="primary-model",
        server_url="http://primary:8000",
        subagents=[inline_subagent_argument(subagent)],
        subagent_providers=[provider],
    )

    assert "openai" in _opencode_config(result)["provider"]


def test_local_primary_templates_reviewer_credential(monkeypatch, tmp_path):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-credential-test")
    subagent = tmp_path / "reviewer.md"
    subagent.write_text(
        SUBAGENT_MARKDOWN.replace("reviewer/strong-model", "reviewer/zai-org/glm-5-3")
    )
    provider = {
        "reviewer": {
            "npm": "@ai-sdk/openai-compatible",
            "options": {
                "baseURL": "https://openrouter.ai/api/v1",
                "apiKey": "{env:OPENROUTER_API_KEY}",
            },
            "models": {"zai-org/glm-5-3": {"name": "GLM"}},
        }
    }

    result = OpenCodeAgentConfig().configure(
        model_name="primary-model",
        server_url="http://primary:8000",
        subagents=[subagent],
        subagent_providers=[provider],
    )

    config = _opencode_config(result)
    assert result.agent_env["OPENROUTER_API_KEY"] == "${OPENROUTER_API_KEY}"
    assert config["provider"]["reviewer"]["options"]["apiKey"] == (
        "{env:OPENROUTER_API_KEY}"
    )
    assert config["agent"]["reviewer"]["model"] == "reviewer/zai-org/glm-5-3"
    assert "sk-or-credential-test" not in json.dumps(config)


def test_missing_reviewer_credential_is_rejected(inputs, monkeypatch):
    subagent, provider = inputs
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    with pytest.raises(ValueError, match="requires OPENAI_API_KEY"):
        OpenCodeAgentConfig().configure(
            model_name="primary-model",
            server_url="http://primary:8000",
            subagents=[subagent],
            subagent_providers=[provider],
        )


def test_nested_header_credentials_are_forwarded(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "anthropic-header-test")
    monkeypatch.setenv("OPENAI_API_KEY", "openai-header-test")
    provider = {
        "reviewer": {
            "npm": "@ai-sdk/openai-compatible",
            "options": {
                "baseURL": "https://reviewer.example.com/api",
                "headers": {
                    "Authorization": "{env:ANTHROPIC_AUTH_TOKEN}",
                    "X-Auth": "{env:ANTHROPIC_AUTH_TOKEN}",
                    "X-Trace": "trace-{env:OPENAI_API_KEY}",
                },
            },
            "models": {"strong-model": {"name": "Strong model"}},
        }
    }

    result = OpenCodeAgentConfig().configure(
        model_name="primary-model",
        server_url="http://primary:8000",
        subagents=[inline_subagent_argument(SUBAGENT_MARKDOWN)],
        subagent_providers=[provider],
    )

    assert result.agent_env["ANTHROPIC_AUTH_TOKEN"] == "${ANTHROPIC_AUTH_TOKEN}"
    assert result.agent_env["OPENAI_API_KEY"] == "${OPENAI_API_KEY}"
    headers = _opencode_config(result)["provider"]["reviewer"][
        "options"
    ]["headers"]
    assert headers["Authorization"] == "{env:ANTHROPIC_AUTH_TOKEN}"
    assert headers["X-Auth"] == "{env:ANTHROPIC_AUTH_TOKEN}"
    assert headers["X-Trace"] == "trace-{env:OPENAI_API_KEY}"


def test_max_tokens_option_is_not_treated_as_a_credential():
    provider = {
        "reviewer": {
            "npm": "@ai-sdk/openai-compatible",
            "options": {
                "baseURL": "https://reviewer.example.com/api",
                "maxTokens": 4096,
                "maxOutputTokens": 1024,
                "tokenBudget": 512,
            },
            "models": {"strong-model": {"name": "Strong model"}},
        }
    }

    definition = load_subagent_providers([provider])[0]

    assert definition.required_api_key_envs() == frozenset()


def test_credential_like_header_rejects_literal_and_embedded_secret():
    for value in ("literal-secret", "Bearer {env:OPENAI_API_KEY}"):
        provider = {
            "reviewer": {
                "npm": "@ai-sdk/openai-compatible",
                "options": {
                    "baseURL": "https://reviewer.example.com/api",
                    "headers": {"X-Auth": value},
                },
                "models": {"strong-model": {"name": "Strong model"}},
            }
        }
        with pytest.raises(ValueError, match="without a literal secret"):
            load_subagent_providers([provider])


def test_unsupported_env_reference_in_non_credential_field_is_rejected():
    provider = {
        "reviewer": {
            "npm": "@ai-sdk/openai-compatible",
            "options": {
                "baseURL": "https://reviewer.example.com/api",
                "headers": {"X-Trace": "{env:AWS_SECRET_ACCESS_KEY}"},
            },
            "models": {"strong-model": {"name": "Strong model"}},
        }
    }

    with pytest.raises(ValueError, match="unsupported credential environment"):
        load_subagent_providers([provider])


def test_provider_document_input_is_not_mutated():
    provider = {
        "reviewer": {
            "npm": "@ai-sdk/openai-compatible",
            "options": {"baseURL": "https://reviewer.example.com/api"},
            "models": {"strong-model": {"name": "Strong model"}},
        }
    }

    load_subagent_providers([provider])

    assert provider["reviewer"]["options"]["baseURL"] == (
        "https://reviewer.example.com/api"
    )


def test_hierarchical_model_ids_are_preserved(inputs):
    subagent, provider = inputs
    subagent.write_text(
        subagent.read_text().replace("reviewer/strong-model", "reviewer/zai-org/glm-5-3")
    )
    provider.write_text(
        json.dumps(
            {
                "reviewer": {
                    "npm": "@ai-sdk/openai-compatible",
                    "options": {
                        "baseURL": "https://reviewer.example.com/api",
                        "apiKey": "{env:OPENAI_API_KEY}",
                    },
                    "models": {"zai-org/glm-5-3": {"name": "GLM"}},
                }
            }
        )
    )

    result = OpenCodeAgentConfig().configure(
        model_name="primary-model",
        server_url="http://primary:8000",
        subagents=[subagent],
        subagent_providers=[provider],
    )

    config = _opencode_config(result)
    assert config["provider"]["reviewer"]["models"] == {
        "zai-org/glm-5-3": {"name": "GLM"}
    }
    assert config["agent"]["reviewer"]["model"] == "reviewer/zai-org/glm-5-3"


def test_invalid_model_reference_segments_are_rejected():
    with pytest.raises(ValueError, match="provider/model format"):
        api.CreateJobRequest(
            job_name="invalid-model",
            agent="opencode",
            dataset="example/dataset",
            model_name="primary-model",
            server_url="http://primary:8000",
            subagents=[SUBAGENT_MARKDOWN.replace("reviewer/strong-model", "reviewer//model")],
        )


def test_missing_primary_model_reference_rejects_cli_api_and_configuration(inputs):
    subagent, _ = inputs
    subagent.write_text(
        subagent.read_text().replace("reviewer/strong-model", "vllm/missing-model")
    )

    with pytest.raises(ValueError, match="does not define subagent model"):
        HarborCommandBuilder().build(
            agent="opencode",
            dataset="example/dataset",
            model_name="primary-model",
            server_url="http://primary:8000",
            environment="docker",
            subagents=[subagent],
        )
    with pytest.raises(ValueError, match="does not define subagent model"):
        api.CreateJobRequest(
            job_name="invalid-primary-reference",
            agent="opencode",
            dataset="example/dataset",
            model_name="primary-model",
            server_url="http://primary:8000",
            subagents=[subagent.read_text()],
        )
    with pytest.raises(ValueError, match="does not define subagent model"):
        OpenCodeAgentConfig().configure(
            model_name="primary-model",
            server_url="http://primary:8000",
            subagents=[subagent],
        )


def test_central_validation_allows_no_subagents_or_providers():
    result = OpenCodeAgentConfig().configure(
        model_name="primary-model",
        server_url="http://primary:8000",
    )

    # No subagent graph is emitted; the base OpenCode provider config is still
    # supplied for Harbor's native config file.
    assert "subagent_metadata" not in result.agent_kwargs
    assert "agent" not in _opencode_config(result)
    assert result.agent_env["OPENCODE_CONFIG_CONTENT"]


def _api_request(**overrides):
    values = {
        "job_name": "subagent-policy",
        "agent": "opencode",
        "dataset": "example/dataset",
        "model_name": "primary-model",
        "server_url": "http://primary:8000",
    }
    values.update(overrides)
    return api.CreateJobRequest(**values)


def test_no_subagents_without_policy_is_accepted():
    request = _api_request()

    assert request.subagent_policy is None


@pytest.mark.parametrize("policy", ["", "   ", "\n"])
def test_no_subagents_with_empty_policy_is_rejected(policy):
    with pytest.raises(ValueError, match="require a subagent"):
        _api_request(subagent_policy=policy)


def test_no_subagents_with_non_empty_policy_is_rejected():
    with pytest.raises(ValueError, match="require a subagent"):
        _api_request(subagent_policy="Escalate to the reviewer.")


@pytest.mark.parametrize("agent", ["claude-code", "codex"])
def test_non_opencode_agent_with_policy_is_rejected(agent):
    with pytest.raises(ValueError, match="only supported for OpenCode"):
        _api_request(agent=agent, subagent_policy="")


def test_subagents_with_valid_policy_are_accepted():
    policy = "Escalate to the reviewer subagent."
    request = _api_request(
        subagents=[SUBAGENT_MARKDOWN],
        subagent_providers=[PROVIDER_DOCUMENT],
        subagent_policy=policy,
    )

    assert request.subagent_policy == policy


@pytest.mark.parametrize("policy", ["", "  \n"])
def test_empty_subagent_policy_is_rejected_by_api(policy):
    with pytest.raises(ValueError, match="must not be empty"):
        _api_request(
            job_name="empty-policy",
            subagents=[SUBAGENT_MARKDOWN],
            subagent_policy=policy,
        )



def test_multiple_providers_are_all_configured(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-openai-test")
    provider = {
        **PROVIDER_DOCUMENT,
        "reviewer-two": PROVIDER_DOCUMENT["reviewer"],
    }
    second_markdown = SUBAGENT_MARKDOWN.replace(
        "name: reviewer", "name: reviewer-two"
    ).replace("reviewer/strong-model", "reviewer-two/strong-model")
    result = OpenCodeAgentConfig().configure(
        model_name="primary-model",
        server_url="http://primary:8000",
        subagents=[
            inline_subagent_argument(SUBAGENT_MARKDOWN),
            inline_subagent_argument(second_markdown),
        ],
        subagent_providers=[provider],
    )

    assert set(_opencode_config(result)["provider"]) == {
        "vllm", "reviewer", "reviewer-two"
    }


def test_nested_credential_fields_and_endpoint_components_are_rejected():
    document = {
        "reviewer": {
            "npm": "@ai-sdk/openai-compatible",
            "options": {
                "baseURL": "https://reviewer.example.com/api",
                "headers": {"Authorization": "Bearer literal-secret"},
            },
            "models": {"model": {}},
        }
    }
    with pytest.raises(ValueError, match="without a literal secret"):
        load_subagent_providers([document])

    document["reviewer"]["options"]["headers"] = {"X-API-Key": "literal-secret"}
    with pytest.raises(ValueError, match="without a literal secret"):
        load_subagent_providers([document])

    for endpoint in (
        "https://user:pass@reviewer.example.com/api",
        "https://reviewer.example.com/api?query=1",
        "https://reviewer.example.com/api#fragment",
    ):
        with pytest.raises(ValueError, match="endpoint must not contain"):
            load_subagent_providers(
                [{**PROVIDER_DOCUMENT, "reviewer": {
                    **PROVIDER_DOCUMENT["reviewer"],
                    "options": {"baseURL": endpoint},
                }}]
            )


def test_api_create_and_list_responses_redact_credentials():
    command = [
        "coding-agent-bench",
        "ANTHROPIC_AUTH_TOKEN=anthropic-secret",
        "opencode_config={\"provider\":{\"r\":{\"options\":{\"apiKey\":\"nested-secret\",\"Authorization\":\"Bearer nested-secret\",\"X-API-Key\":\"header-secret\"}}}}",
    ]
    row = {
        "job_id": "redaction-job",
        "job_name": "redaction-job",
        "agent": "opencode",
        "dataset": "dataset",
        "model_name": "model",
        "server_url": "http://primary:8000",
        "status": "queued",
        "command": json.dumps(command),
    }
    created = api._job_create_response(row, "Job created.")
    listed = api._job_response(row)

    assert "anthropic-secret" not in str(created.command)
    assert "nested-secret" not in str(created.command)
    assert "header-secret" not in str(created.command)
    assert "anthropic-secret" not in listed.command
    assert "nested-secret" not in listed.command
    assert "header-secret" not in listed.command


def test_configure_rejects_subagent_policy_without_subagent():
    """The config layer must not silently drop an explicit subagent policy."""
    with pytest.raises(
        ValueError, match="subagent policy requires at least one subagent"
    ):
        OpenCodeAgentConfig().configure(
            model_name="primary-model",
            server_url="http://primary:8000",
            subagent_policy="# Use subagents selectively.\n",
        )
