"""Credential redaction and reproducibility report tests."""

import json
from pathlib import Path

from typer.testing import CliRunner

from coding_agent_bench.cli import app
from coding_agent_bench.utils import (
    envs_to_export_lines,
    redact_command_for_display,
)
from scripts.calculate_metrics import (
    Metrics,
    _redact_json_text,
    _redact_report_text,
    _redact_sensitive_json,
    _subagent_report_section,
    create_job_report,
)


SECRET = "sk-or-synthetic-distinctive-secret"


def metrics() -> Metrics:
    return Metrics(
        n_tasks=1,
        n_errors=0,
        score=1.0,
        n_input_tokens=10,
        n_cache_tokens=0,
        n_output_tokens=5,
        n_total_tokens=15,
        agent_time_seconds=1,
        total_time_seconds=1,
        cost_usd=0.0,
    )


def _legacy_opencode_config(secret: str = SECRET) -> str:
    return json.dumps(
        {
            "provider": {
                "reviewer": {
                    "options": {
                        "apiKey": secret,
                        "headers": {
                            "Authorization": f"Bearer {secret}",
                            "X-Auth": secret,
                        },
                    }
                }
            }
        }
    )


def _write_job(path: Path, secret: str = SECRET) -> None:
    path.mkdir()
    config = {
        "job_name": path.name,
        "datasets": [{"name": "example/dataset"}],
        "environment": {"type": "docker"},
        "agents": [
            {
                "name": "opencode",
                "model_name": "vllm/primary-model",
                "env": {
                    "OPENCODE_CONFIG_CONTENT": _legacy_opencode_config(secret)
                },
                "kwargs": {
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
                                "sha256": "provider-source-hash",
                                "configuration_sha256": "provider-config-hash",
                            }
                        ],
                        "escalation_policy": {"sha256": "policy-hash"},
                    }
                },
            }
        ],
    }
    result = {
        "n_total_trials": 1,
        "stats": {
            "evals": {
                "evaluation": {
                    "metrics": [{"reward": 1.0}],
                    "exception_stats": {},
                }
            }
        },
        "options": {"apiKey": secret},
    }
    lock = {"created_at": "2026-01-01T00:00:00+00:00"}
    (path / "config.json").write_text(json.dumps(config))
    (path / "result.json").write_text(json.dumps(result))
    (path / "lock.json").write_text(json.dumps(lock))


def test_redact_sensitive_json_handles_nested_strings_and_arrays():
    document = {
        "env": {
            "OPENCODE_CONFIG_CONTENT": json.dumps(
                {
                    "provider": {
                        "reviewer": {
                            "options": {
                                "apiKey": SECRET,
                                "headers": {"X-Auth": SECRET},
                            },
                            "models": [{"id": "m", "token": SECRET}],
                        }
                    }
                }
            )
        }
    }

    redacted = _redact_sensitive_json(document)
    serialized = json.dumps(redacted)

    assert SECRET not in serialized
    assert "<redacted>" in serialized


def test_redact_sensitive_json_preserves_non_json_and_scalar_strings():
    assert _redact_sensitive_json("not json") == "not json"
    assert _redact_sensitive_json("123") == "123"
    assert _redact_sensitive_json({"name": "reviewer"}) == {"name": "reviewer"}


def test_redact_report_text_handles_known_header_keys():
    text = (
        '{"Authorization": "Bearer secret", "X-Auth": "secret", '
        '"X-API-Key": "secret", "apiKey": "secret", "name": "reviewer"}'
    )

    redacted = _redact_report_text(text)

    assert "secret" not in redacted
    assert redacted.count("<redacted>") == 4
    assert '"name": "reviewer"' in redacted


def test_single_and_multi_run_reports_redact_legacy_config(tmp_path):
    first = tmp_path / "one"
    second = tmp_path / "two"
    _write_job(first)
    _write_job(second)

    for job_dirs in ([first], [first, second]):
        report = create_job_report(job_dirs, metrics())

        assert SECRET not in report
        assert "<redacted>" in report
        assert "provider-source-hash" in report
        assert "provider-config-hash" in report
        assert "policy-hash" in report
        assert "reviewer" in report
        assert "primary-model" in report


def test_subagent_report_section_includes_provider_fingerprints():
    section = _subagent_report_section(
        {
            "name": "opencode",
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
                            "name": "openrouter",
                            "sha256": "source-hash",
                            "configuration_sha256": "config-hash",
                        }
                    ],
                    "escalation_policy": {"sha256": "policy-hash"},
                },
            },
        }
    )

    assert "Provider `openrouter`" in section
    assert "source-hash" in section
    assert "config-hash" in section
    assert "policy-hash" in section


def test_envs_to_export_lines_redacts_sensitive_values():
    rendered = envs_to_export_lines(
        {
            "OPENROUTER_API_KEY": SECRET,
            "MY_API_TOKEN": "synthetic-token",
            "PASSWORD": "synthetic-password",
            "PLAIN_EXPERIMENT": "keep-me",
        }
    )

    assert SECRET not in rendered
    assert "synthetic-token" not in rendered
    assert "synthetic-password" not in rendered
    assert "PLAIN_EXPERIMENT=keep-me" in rendered
    assert rendered.count("<redacted>") == 3


def test_command_display_redacts_arbitrary_credential_like_keys():
    rendered = redact_command_for_display(
        ["--ae", "MY_API_TOKEN=synthetic-token", "--ae", "PLAIN=ok"]
    )

    assert rendered[1] == "MY_API_TOKEN=<redacted>"
    assert rendered[3] == "PLAIN=ok"


def test_cli_dry_run_redacts_environment_exports():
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
            "--envs",
            f"OPENROUTER_API_KEY={SECRET}",
            "--envs",
            "MY_API_TOKEN=synthetic-token",
            "--envs",
            "PLAIN_EXPERIMENT=keep-me",
            "--dry-run",
        ],
    )

    assert result.exit_code == 0, result.output
    assert SECRET not in result.output
    assert "synthetic-token" not in result.output
    assert "PLAIN_EXPERIMENT=keep-me" in result.output


def test_redact_json_text_handles_invalid_json_without_crashing():
    text = "not-json " + SECRET

    # Structured report redaction fails closed: malformed input must not pass
    # through raw, so the invalid document is replaced rather than leaked.
    assert _redact_json_text(text) == "<redacted: invalid JSON>"
