import json
import os
import subprocess
import threading
import shutil
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest


OPENCODE_BINARY = os.environ.get("OPENCODE_BINARY")
if OPENCODE_BINARY and not Path(OPENCODE_BINARY).is_absolute():
    OPENCODE_BINARY = shutil.which(OPENCODE_BINARY)


def _sse_chunk(model, delta, finish_reason=None):
    return {
        "id": "chatcmpl-test",
        "object": "chat.completion.chunk",
        "created": 1,
        "model": model,
        "choices": [
            {"index": 0, "delta": delta, "finish_reason": finish_reason}
        ],
    }


def _sse(*chunks):
    return (
        "".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks)
        + "data: [DONE]\n\n"
    )


class _MockModelHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    requests: list[dict]

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        self.requests.append(
            {
                "headers": dict(self.headers),
                "server_port": self.server.server_port,
                **body,
            }
        )
        has_tools = bool(body.get("tools"))
        has_tool_result = any(
            message.get("role") == "tool" for message in body.get("messages", [])
        )

        if not has_tools:
            payload = self._stream(
                body["model"],
                {"role": "assistant", "content": "session title"},
            )
        elif body["model"] == "primary" and not has_tool_result:
            arguments = json.dumps(
                {
                    "description": "Request review",
                    "prompt": "Review this controlled delegation test.",
                    "subagent_type": "reviewer",
                }
            )
            payload = self._stream(
                "primary",
                {
                    "role": "assistant",
                    "tool_calls": [
                        {
                            "index": 0,
                            "id": "call_reviewer",
                            "type": "function",
                            "function": {
                                "name": "task",
                                "arguments": arguments,
                            },
                        }
                    ],
                },
                "tool_calls",
            )
        elif body["model"] == "reviewer":
            payload = self._stream(
                "reviewer",
                {
                    "role": "assistant",
                    "content": "REVIEWER_MODEL_USED:reviewer;FINDING:delegation works",
                },
            )
        else:
            payload = self._stream(
                "primary",
                {"role": "assistant", "content": "PRIMARY_CONSUMED_REVIEW:delegation works"},
            )

        data = payload.encode()
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("cache-control", "no-cache")
        self.send_header("connection", "close")
        self.end_headers()
        self.wfile.write(data)
        self.wfile.flush()
        self.close_connection = True

    def _stream(self, model, delta, finish_reason=None):
        return _sse(
            _sse_chunk(model, delta, finish_reason),
            _sse_chunk(model, {}, "stop" if finish_reason is None else finish_reason),
        )

    def log_message(self, *_args):
        pass


@pytest.mark.skipif(
    OPENCODE_BINARY is None,
    reason="Set OPENCODE_BINARY to the pinned OpenCode 1.18.1 executable",
)
def test_opencode_1_18_1_routes_and_delegates(tmp_path):
    version = subprocess.run(
        [OPENCODE_BINARY, "--version"],
        capture_output=True,
        text=True,
        timeout=15,
        check=True,
    ).stdout.strip()
    assert version == "1.18.1"

    handler_requests: list[dict] = []
    _MockModelHandler.requests = handler_requests
    primary_server = ThreadingHTTPServer(("127.0.0.1", 0), _MockModelHandler)
    reviewer_server = ThreadingHTTPServer(("127.0.0.1", 0), _MockModelHandler)
    primary_endpoint = f"http://127.0.0.1:{primary_server.server_port}/v1"
    reviewer_endpoint = f"http://127.0.0.1:{reviewer_server.server_port}/v1"
    threading.Thread(target=primary_server.serve_forever, daemon=True).start()
    threading.Thread(target=reviewer_server.serve_forever, daemon=True).start()
    try:
        home = tmp_path / "home"
        config_dir = home / ".config" / "opencode"
        config_dir.mkdir(parents=True)
        config = {
            "$schema": "https://opencode.ai/config.json",
            "model": "mock/primary",
            "provider": {
                "mock": {
                    "npm": "@ai-sdk/openai-compatible",
                    "name": "Mock",
                    "options": {
                        "baseURL": primary_endpoint,
                        "apiKey": "{env:MOCK_PRIMARY_KEY}",
                    },
                    "models": {"primary": {"name": "Primary"}},
                },
                "reviewer": {
                    "npm": "@ai-sdk/openai-compatible",
                    "name": "Reviewer",
                    "options": {
                        "baseURL": reviewer_endpoint,
                        "apiKey": "{env:MOCK_REVIEWER_KEY}",
                    },
                    "models": {
                        "reviewer": {
                            "name": "Reviewer",
                            "limit": {"context": 1000, "output": 250},
                        }
                    },
                }
            },
            "agent": {
                "reviewer": {
                    "description": "Review code",
                    "mode": "subagent",
                    "model": "reviewer/reviewer",
                    "permission": {"edit": "deny", "bash": "deny"},
                    "prompt": "Review the request and report findings.",
                }
            },
        }
        (config_dir / "opencode.json").write_text(json.dumps(config))

        result = subprocess.run(
            [
                OPENCODE_BINARY,
                "run",
                "--format=json",
                "--model=mock/primary",
                "Use the reviewer subagent.",
            ],
            cwd=tmp_path,
            env={
                "HOME": str(home),
                "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                "MOCK_PRIMARY_KEY": "mock-primary-key",
                "MOCK_REVIEWER_KEY": "mock-reviewer-key",
                "NO_COLOR": "1",
            },
            capture_output=True,
            text=True,
            timeout=45,
        )
    finally:
        primary_server.shutdown()
        primary_server.server_close()
        reviewer_server.shutdown()
        reviewer_server.server_close()

    assert result.returncode == 0, result.stderr
    assert [request["model"] for request in handler_requests] == [
        "primary",
        "primary",
        "reviewer",
        "primary",
    ]
    assert all(
        request["headers"].get("Authorization")
        == (
            "Bearer mock-primary-key"
            if request["server_port"] == primary_server.server_port
            else "Bearer mock-reviewer-key"
        )
        for request in handler_requests
    )
    assert [request["server_port"] for request in handler_requests] == [
        primary_server.server_port,
        primary_server.server_port,
        reviewer_server.server_port,
        primary_server.server_port,
    ]
    reviewer_request = handler_requests[2]
    assert reviewer_request["messages"][0]["content"].startswith(
        "Review the request and report findings."
    )
    assert (
        "exact model ID is reviewer/reviewer"
        in reviewer_request["messages"][0]["content"]
    )
    assert '"tool":"task"' in result.stdout
    assert '"modelID":"reviewer"' in result.stdout
    assert "PRIMARY_CONSUMED_REVIEW:delegation works" in result.stdout


@pytest.mark.skipif(
    OPENCODE_BINARY is None,
    reason="Set OPENCODE_BINARY to the pinned OpenCode 1.18.1 executable",
)
def test_opencode_1_18_1_reports_unavailable_reviewer_model_without_fallback(tmp_path):
    version = subprocess.run(
        [OPENCODE_BINARY, "--version"],
        capture_output=True,
        text=True,
        timeout=15,
        check=True,
    ).stdout.strip()
    assert version == "1.18.1"

    handler_requests: list[dict] = []
    _MockModelHandler.requests = handler_requests
    server = ThreadingHTTPServer(("127.0.0.1", 0), _MockModelHandler)
    endpoint = f"http://127.0.0.1:{server.server_port}/v1"
    threading.Thread(target=server.serve_forever, daemon=True).start()

    home = tmp_path / "home"
    config_dir = home / ".config" / "opencode"
    config_dir.mkdir(parents=True)
    config = {
        "$schema": "https://opencode.ai/config.json",
        "model": "mock/primary",
        "provider": {
            "mock": {
                "npm": "@ai-sdk/openai-compatible",
                "name": "Mock",
                "options": {
                    "baseURL": endpoint,
                    "apiKey": "mock-key",
                },
                "models": {"primary": {"name": "Primary"}},
            }
        },
        "agent": {
            "reviewer": {
                "description": "Review code",
                "mode": "subagent",
                "model": "mock/reviewer",
                "permission": {"edit": "deny", "bash": "deny"},
                "prompt": "Review the request and report findings.",
            }
        },
    }
    (config_dir / "opencode.json").write_text(json.dumps(config))

    try:
        result = subprocess.run(
            [
                OPENCODE_BINARY,
                "run",
                "--format=json",
                "--model=mock/primary",
                "Use the reviewer subagent.",
            ],
            cwd=tmp_path,
            env={"HOME": str(home), "PATH": "/usr/bin:/bin", "NO_COLOR": "1"},
            capture_output=True,
            text=True,
            timeout=45,
        )
    finally:
        server.shutdown()
        server.server_close()

    output = result.stderr + result.stdout
    assert "Model not found: mock/reviewer." in output
    assert '"status":"error"' in output
    assert not any(request["model"] == "reviewer" for request in handler_requests)


class _HeterogeneousHandler(_MockModelHandler):
    """Routes primary -> implementer (a non-reviewer subagent)."""

    requests: list[dict] = []

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        self.requests.append(
            {
                "headers": dict(self.headers),
                "server_port": self.server.server_port,
                "model": body.get("model"),
                "tools": [
                    tool.get("function", {}).get("name")
                    for tool in body.get("tools", [])
                ],
                "messages": body.get("messages", []),
            }
        )
        has_tools = bool(body.get("tools"))
        has_tool_result = any(
            message.get("role") == "tool" for message in body.get("messages", [])
        )

        if not has_tools:
            payload = self._stream(
                body["model"], {"role": "assistant", "content": "session title"}
            )
        elif body["model"] == "primary" and not has_tool_result:
            arguments = json.dumps(
                {
                    "description": "Implement the change",
                    "prompt": "Implement the documented change and report back.",
                    "subagent_type": "implementer",
                }
            )
            payload = self._stream(
                "primary",
                {
                    "role": "assistant",
                    "tool_calls": [
                        {
                            "index": 0,
                            "id": "call_implementer",
                            "type": "function",
                            "function": {"name": "task", "arguments": arguments},
                        }
                    ],
                },
                "tool_calls",
            )
        elif body["model"] == "implementer":
            payload = self._stream(
                "implementer",
                {
                    "role": "assistant",
                    "content": "IMPLEMENTER_MODEL_USED:implementer;DONE",
                },
            )
        else:
            payload = self._stream(
                body["model"],
                {
                    "role": "assistant",
                    "content": "PRIMARY_CONSUMED_IMPLEMENTATION:delegation works",
                },
            )

        data = payload.encode()
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("cache-control", "no-cache")
        self.send_header("connection", "close")
        self.end_headers()
        self.wfile.write(data)
        self.wfile.flush()
        self.close_connection = True


@pytest.mark.skipif(
    OPENCODE_BINARY is None,
    reason="Set OPENCODE_BINARY to the pinned OpenCode 1.18.1 executable",
)
def test_opencode_1_18_1_delegates_to_non_reviewer_subagent(tmp_path):
    version = subprocess.run(
        [OPENCODE_BINARY, "--version"],
        capture_output=True,
        text=True,
        timeout=15,
        check=True,
    ).stdout.strip()
    assert version == "1.18.1"

    handler_requests: list[dict] = []
    _HeterogeneousHandler.requests = handler_requests
    primary_server = ThreadingHTTPServer(("127.0.0.1", 0), _HeterogeneousHandler)
    worker_server = ThreadingHTTPServer(("127.0.0.1", 0), _HeterogeneousHandler)
    primary_endpoint = f"http://127.0.0.1:{primary_server.server_port}/v1"
    worker_endpoint = f"http://127.0.0.1:{worker_server.server_port}/v1"
    threading.Thread(target=primary_server.serve_forever, daemon=True).start()
    threading.Thread(target=worker_server.serve_forever, daemon=True).start()
    try:
        home = tmp_path / "home"
        config_dir = home / ".config" / "opencode"
        config_dir.mkdir(parents=True)
        config = {
            "$schema": "https://opencode.ai/config.json",
            "model": "mock/primary",
            "provider": {
                "mock": {
                    "npm": "@ai-sdk/openai-compatible",
                    "name": "Mock",
                    "options": {
                        "baseURL": primary_endpoint,
                        "apiKey": "{env:MOCK_PRIMARY_KEY}",
                    },
                    "models": {"primary": {"name": "Primary"}},
                },
                "worker": {
                    "npm": "@ai-sdk/openai-compatible",
                    "name": "Worker",
                    "options": {
                        "baseURL": worker_endpoint,
                        "apiKey": "{env:MOCK_WORKER_KEY}",
                    },
                    "models": {
                        "architect": {
                            "name": "Architect",
                            "limit": {"context": 1000, "output": 250},
                        },
                        "implementer": {
                            "name": "Implementer",
                            "limit": {"context": 1000, "output": 250},
                        },
                    },
                },
            },
            "agent": {
                "architect": {
                    "description": "Plan the change",
                    "mode": "subagent",
                    "model": "worker/architect",
                    "permission": {"edit": "deny", "bash": "deny"},
                    "prompt": "You are the architect. Plan only.",
                },
                "implementer": {
                    "description": "Implement the change",
                    "mode": "subagent",
                    "model": "worker/implementer",
                    "permission": {"edit": "allow", "bash": "allow"},
                    "prompt": "You are the implementer. Make the change.",
                },
            },
        }
        (config_dir / "opencode.json").write_text(json.dumps(config))

        result = subprocess.run(
            [
                OPENCODE_BINARY,
                "run",
                "--format=json",
                "--model=mock/primary",
                "Delegate the change to the implementer subagent.",
            ],
            cwd=tmp_path,
            env={
                "HOME": str(home),
                "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                "MOCK_PRIMARY_KEY": "mock-primary-key",
                "MOCK_WORKER_KEY": "mock-worker-key",
                "NO_COLOR": "1",
            },
            capture_output=True,
            text=True,
            timeout=60,
        )
    finally:
        primary_server.shutdown()
        primary_server.server_close()
        worker_server.shutdown()
        worker_server.server_close()

    assert result.returncode == 0, result.stderr

    # Primary delegates to the implementer; the implementer is invoked on the
    # worker endpoint with the worker model and credential; primary consumes it.
    assert [request["model"] for request in handler_requests] == [
        "primary",
        "primary",
        "implementer",
        "primary",
    ]
    assert [request["server_port"] for request in handler_requests] == [
        primary_server.server_port,
        primary_server.server_port,
        worker_server.server_port,
        primary_server.server_port,
    ]
    implementer_request = handler_requests[2]
    assert (
        implementer_request["headers"].get("Authorization")
        == "Bearer mock-worker-key"
    )
    assert implementer_request["messages"][0]["content"].startswith(
        "You are the implementer"
    )
    implementer_content = " ".join(
        str(message.get("content", "")) for message in implementer_request["messages"]
    )
    assert "Implement the documented change" in implementer_content

    # A second, heterogeneous, read-only subagent was configured but not used.
    assert all(request["model"] != "architect" for request in handler_requests)

    # Verify advertised tool availability for the configured agent permissions.
    # Runtime permission enforcement is handled by OpenCode: the implementer is
    # offered bash but not the 'task' tool, while the primary retains 'task'.
    assert "task" not in implementer_request["tools"]
    assert "bash" in implementer_request["tools"]
    assert "task" in handler_requests[1]["tools"]

    assert '"tool":"task"' in result.stdout
    assert "PRIMARY_CONSUMED_IMPLEMENTATION:delegation works" in result.stdout
