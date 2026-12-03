import json
import os
from pathlib import Path

from coding_agent_bench.agents.base import AgentConfig, AgentConfigResult
from coding_agent_bench.helpers.codex import codex_create_toml
from coding_agent_bench.models.configs import Qwen_Qwen3_8_27B, Qwen_Qwen3_8_27B_FP8
from coding_agent_bench.providers import (
    ANTHROPIC_AUTH_HEADER,
    BEARER_AUTH_HEADER,
    MODEL_API_KEY_ENV,
    is_openai,
    is_openrouter,
    primary_provider_id,
    resolve_provider,
)
from coding_agent_bench.subagents import (
    load_subagent_definitions,
    load_subagent_providers,
    policy_metadata,
    subagents_to_opencode_config,
    validate_subagent_configuration,
)


def _restored_agent_mount(
    config: dict, agent_name: str, target: str
) -> tuple[dict, Path] | None:
    """Return the saved agent and bind-mount source for a target, if present."""
    agents = config.get("agents") or []
    if isinstance(config.get("agent"), dict):
        agents = [*agents, config["agent"]]
    agent = next((item for item in agents if item.get("name") == agent_name), None)
    if agent is None:
        return None
    for mount in (config.get("environment") or {}).get("mounts") or []:
        if mount.get("target") == target and mount.get("source"):
            return agent, Path(mount["source"])
    return None


class OracleAgentConfig(AgentConfig):
    """Non-LLM oracle agent. Passes the model through with no extra configuration."""

    name = "oracle"

    def configure(self, **kwargs) -> AgentConfigResult:
        if kwargs.get("api_key"):
            raise ValueError("oracle is a non-LLM agent and cannot use a model API key")
        return AgentConfigResult(model=kwargs["model_name"])


class ClaudeCodeAgentConfig(AgentConfig):
    """Claude Code agent. Configures Anthropic API env vars pointing at the served model."""

    name = "claude-code"
    version = "2.1.220"

    def configure(self, **kwargs) -> AgentConfigResult:
        model_name = kwargs["model_name"]
        server_url = kwargs["server_url"]
        base_url, api_key, _ = resolve_provider(server_url, kwargs.get("api_key"))
        auth_header = BEARER_AUTH_HEADER if is_openrouter(server_url) else ANTHROPIC_AUTH_HEADER
        agent_env = {
            "ANTHROPIC_BASE_URL": base_url,
            "ANTHROPIC_MODEL": model_name,
            "ANTHROPIC_DEFAULT_OPUS_MODEL": model_name,
            "ANTHROPIC_DEFAULT_SONNET_MODEL": model_name,
            "ANTHROPIC_DEFAULT_HAIKU_MODEL": model_name,
        }
        agent_kwargs = None
        if model_name in (Qwen_Qwen3_8_27B.name, Qwen_Qwen3_8_27B_FP8.name):
            agent_kwargs = {"reasoning_effort": "xhigh"}
        if api_key:
            if auth_header == ANTHROPIC_AUTH_HEADER:
                agent_env["ANTHROPIC_API_KEY"] = api_key
            elif auth_header == BEARER_AUTH_HEADER:
                # Bearer-auth gateways use Claude Code's auth token variable.
                agent_env["ANTHROPIC_API_KEY"] = ""
                agent_env["ANTHROPIC_AUTH_TOKEN"] = api_key
        else:
            agent_env["ANTHROPIC_API_KEY"] = "sk-no-key-required"
        return AgentConfigResult(
            model=model_name,
            agent_env=agent_env,
            agent_kwargs=agent_kwargs,
        )


class CodexAgentConfig(AgentConfig):
    """Codex agent. Generates a config.toml and bind-mounts it into the container."""

    name = "codex"
    version = "0.145.0"

    def restore_mounts(self, config: dict, server_url: str) -> None:
        restored = _restored_agent_mount(
            config, self.name, "/root/.codex/config.toml"
        )
        if restored is None:
            return
        agent, path = restored
        path.parent.mkdir(parents=True, exist_ok=True)
        codex_create_toml(
            model_name=str(agent.get("model_name") or "").removeprefix("vllm/"),
            server_url=server_url,
            outpath=path,
            requires_auth=MODEL_API_KEY_ENV in (agent.get("env") or {}),
        )

    def configure(self, **kwargs) -> AgentConfigResult:
        model_name = kwargs["model_name"]
        server_url = kwargs["server_url"]
        base_url, api_key, _ = resolve_provider(server_url, kwargs.get("api_key"))

        outpath = Path("config.toml").absolute()
        codex_create_toml(
            model_name=model_name,
            server_url=base_url,
            outpath=outpath,
            requires_auth=bool(api_key),
        )
        print(f"Created config.toml at {outpath}")

        mounts = [
            {
                "type": "bind",
                "source": str(outpath),
                "target": "/root/.codex/config.toml",
            }
        ]

        agent_env = {"CODEX_HOME": "/root/.codex/"}
        if api_key:
            agent_env[MODEL_API_KEY_ENV] = api_key

        return AgentConfigResult(
            model="vllm/" + model_name,
            agent_env=agent_env,
            mounts=mounts,
        )


class OpenClawAgentConfig(AgentConfig):
    """OpenClaw agent. Configures OpenAI-compatible API env vars."""

    name = "openclaw"
    version = "2026.6.1"

    def configure(self, **kwargs) -> AgentConfigResult:
        model_name = kwargs["model_name"]
        server_url = kwargs["server_url"]
        base_url, api_key, _ = resolve_provider(server_url, kwargs.get("api_key"))
        agent_env = {
            "OPENAI_BASE_URL": base_url.rstrip("/").removesuffix("/v1") + "/v1",
            "OPENAI_API_KEY": api_key or "sk-no-key-required",
        }
        return AgentConfigResult(model="vllm/" + model_name, agent_env=agent_env)


class OpenCodeAgentConfig(AgentConfig):
    """OpenCode agent. Builds a JSON config with the active primary provider."""

    name = "opencode"
    version = "1.18.1"

    def configure(self, **kwargs) -> AgentConfigResult:
        model_name = kwargs["model_name"]
        server_url = kwargs["server_url"]
        model_max_len = kwargs.get("model_max_len", 262000)
        base_url, api_key, _ = resolve_provider(server_url, kwargs.get("api_key"))

        native_openai = is_openai(server_url)
        provider_id = primary_provider_id(server_url)
        model = provider_id + "/" + model_name
        options = {"baseURL": base_url.rstrip("/").removesuffix("/v1") + "/v1"}
        if api_key:
            # Let OpenCode resolve the credential from the task environment.
            # This is its supported substitution syntax and avoids embedding
            # the key in OPENCODE_CONFIG_CONTENT itself.
            options["apiKey"] = "{env:" + MODEL_API_KEY_ENV + "}"
        model_config = {"name": model_name}
        if not native_openai:
            model_config["limit"] = {
                "context": int(model_max_len * 0.75),
                "output": int(model_max_len * 0.25),
            }
        opencode_config = {
            "$schema": "https://opencode.ai/config.json",
            "model": model,
            "provider": {
                provider_id: {
                    "npm": "@ai-sdk/openai" if native_openai else "@ai-sdk/openai-compatible",
                    "name": "OpenAI" if native_openai else "vLLM",
                    "options": options,
                    "models": {model_name: model_config},
                }
            },
        }

        subagents = load_subagent_definitions(kwargs.get("subagents"))
        subagent_policy = kwargs.get("subagent_policy")
        if subagent_policy is not None and not subagents:
            raise ValueError(
                "OpenCode subagent policy requires at least one subagent"
            )
        providers = load_subagent_providers(
            kwargs.get("subagent_providers"),
            primary_provider_id=provider_id,
        )
        agent_env = {
            "OPENCODE_CONFIG_CONTENT": json.dumps(opencode_config),
        }
        if providers and not subagents:
            raise ValueError("OpenCode subagent providers require a subagent")
        if subagents:
            validate_subagent_configuration(
                subagents,
                providers,
                model_name,
                primary_provider_id=provider_id,
            )
            required_envs = {
                variable
                for provider in providers
                for variable in provider.required_api_key_envs()
            }
            for provider in providers:
                opencode_config["provider"][provider.name] = provider.config
            for variable in sorted(required_envs):
                if not os.environ.get(variable):
                    raise ValueError(
                        f"OpenCode subagent provider requires {variable} to be set"
                    )
                # Harbor resolves ${VAR} from its process environment at agent
                # creation. Keeping the value as a template prevents it from
                # appearing in --ae arguments and persisted job metadata.
                agent_env[variable] = "${" + variable + "}"
            opencode_config["agent"] = subagents_to_opencode_config(subagents)
            metadata = {
                "definitions": [
                    definition.to_metadata() for definition in subagents
                ],
                "providers": [provider.to_metadata() for provider in providers],
            }
            if subagent_policy is not None:
                metadata["escalation_policy"] = policy_metadata(subagent_policy)
            agent_kwargs = {
                "opencode_config": json.dumps(opencode_config),
                "subagent_metadata": metadata,
            }
        else:
            # Harbor's OpenCode adapter writes this native config file
            # immediately before execution. Harbor parses --ak values as JSON,
            # so keep this as JSON text for nested provider options.
            agent_kwargs = {"opencode_config": json.dumps(opencode_config)}

        agent_env["OPENCODE_CONFIG_CONTENT"] = json.dumps(opencode_config)
        if api_key:
            # Keep the primary key as a process-environment template so it
            # never appears in the persisted command or process argv.
            agent_env[MODEL_API_KEY_ENV] = "${" + MODEL_API_KEY_ENV + "}"
        return AgentConfigResult(
            model=model, agent_env=agent_env, agent_kwargs=agent_kwargs
        )


class OpenHandsSdkAgentConfig(AgentConfig):
    """OpenHands agent. Sets environment variables for a vLLM provider."""
    
    name = "openhands-sdk"

    def configure(self, **kwargs) -> AgentConfigResult:
        model_name = kwargs["model_name"]
        server_url = kwargs["server_url"]

        # Set LLM API in host environment
        os.environ["LLM_API_KEY"] = "NONE"
        
        # Configure the environment
        model = "hosted_vllm/" + model_name
        api_base = server_url.rstrip("/").removesuffix("/v1") + "/v1"

        agent_env = {
            "HOSTED_VLLM_API_BASE": api_base,
        }
        return AgentConfigResult(model=model, agent_env=agent_env)


class PiAgentConfig(AgentConfig):
    """Pi agent. Generates a models.json and bind-mounts it into the container."""

    name = "pi"
    version = "0.73.1"

    def restore_mounts(self, config: dict, server_url: str) -> None:
        restored = _restored_agent_mount(
            config, self.name, "/root/.pi/agent/models.json"
        )
        if restored is None:
            return
        agent, path = restored
        native_openai = is_openai(server_url)
        provider_id = "openai" if native_openai else "vllm"
        model = str(agent.get("model_name") or "")
        model = model.removeprefix("vllm/").removeprefix("openai/")
        if path.exists():
            models_json = json.loads(path.read_text())
        else:
            models_json = {
                "providers": {
                    provider_id: {
                        "api": "openai-responses" if native_openai else "openai-completions",
                        "apiKey": (
                            "${" + MODEL_API_KEY_ENV + "}"
                            if os.environ.get(MODEL_API_KEY_ENV)
                            else "NONE"
                        ),
                        "models": [{"id": model, "name": model}],
                    }
                }
            }
        provider = models_json.setdefault("providers", {}).setdefault(provider_id, {})
        provider["baseUrl"] = (
            server_url.rstrip("/").removesuffix("/v1") + "/v1"
        )
        provider["api"] = "openai-responses" if native_openai else "openai-completions"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(models_json))

    def configure(self, **kwargs) -> AgentConfigResult:
        model_name = kwargs["model_name"]
        server_url = kwargs["server_url"]
        model_max_len = kwargs.get("model_max_len", 262000)
        base_url, api_key, _ = resolve_provider(server_url, kwargs.get("api_key"))
        native_openai = is_openai(server_url)
        provider_id = "openai" if native_openai else "vllm"

        models_json = {
            "providers": {
                provider_id: {
                    "baseUrl": base_url.rstrip("/").removesuffix("/v1") + "/v1",
                    "api": "openai-responses" if native_openai else "openai-completions",
                    "apiKey": (
                        "${" + MODEL_API_KEY_ENV + "}" if api_key else "NONE"
                    ),
                    "models": [
                        {
                            "id": model_name,
                            "name": model_name,
                            "contextWindow": model_max_len,
                        }
                    ],
                }
            }
        }

        tmp = Path("models.json").absolute()
        with open(tmp, "w") as f:
            json.dump(models_json, f)
        print(f"Created models.json at {tmp}")

        mounts = [
            {
                "type": "bind",
                "source": str(tmp),
                "target": "/root/.pi/agent/models.json",
            }
        ]

        agent_env = {"PI_OFFLINE": "1", "PI_CODING_AGENT_DIR": "/root/.pi/agent"}
        return AgentConfigResult(
            model=provider_id + "/" + model_name, agent_env=agent_env, mounts=mounts
        )
