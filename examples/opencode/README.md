# OpenCode subagent examples

OpenCode subagents are **generic, role-agnostic agents**. A code **reviewer is
just one example**. The same mechanism configures architects, implementers,
test-generation agents, documentation writers, research agents, debugging
agents, security auditors, and any other role you need. There is no fixed
enumeration of roles.

Each subagent is an independent Markdown definition. Its YAML frontmatter sets
that subagent's `name`, `description`, `model` (`provider/model-id`),
`permission` (and optionally `tools`, `temperature`, `top_p`, and other
OpenCode metadata); its body is the system prompt. Multiple heterogeneous
subagents can run in one benchmark job, each with its own model, provider,
endpoint, permissions, and prompt.

## Files

- `reviewer-subagent.md`, `reviewer-provider.json`,
  `reviewer-escalation-policy.md` — a single read-only reviewer.
- `architect-subagent.md`, `implementer-subagent.md`,
  `test-generation-subagent.md`, `multi-subagent-providers.json`,
  `multi-subagent-policy.md` — three heterogeneous subagents in one run.

## Roles you can implement without framework changes

Reviewer, software architect, implementation agent, test-generation agent,
documentation agent, research agent, debugging agent, security auditor, and any
other role expressible as a Markdown definition with a prompt and permissions.

## Configure via CLI

Subagent definitions and providers are file paths; all three flags are
repeatable except the single policy file.

```bash
coding-agent-bench run \
  --agent opencode \
  --dataset example/dataset \
  --model-name primary-model \
  --server-url http://vllm:8000 \
  --subagent examples/opencode/architect-subagent.md \
  --subagent examples/opencode/implementer-subagent.md \
  --subagent examples/opencode/test-generation-subagent.md \
  --subagent-provider examples/opencode/multi-subagent-providers.json \
  --subagent-policy examples/opencode/multi-subagent-policy.md
```

Run `--dry-run` to print the generated Harbor command without executing.

## Configure via API

`POST /jobs` accepts the same content inline. `subagents` is a list of Markdown
strings; `subagent_providers` is a list of provider mapping objects; the policy
is a Markdown string.

```json
{
  "job_name": "heterogeneous",
  "agent": "opencode",
  "dataset": "example/dataset",
  "model_name": "primary-model",
  "server_url": "http://vllm:8000",
  "subagents": ["<contents of architect-subagent.md>", "<contents of implementer-subagent.md>", "<contents of test-generation-subagent.md>"],
  "subagent_providers": [{"planner": {"...": "..."}, "coder": {"...": "..."}, "tester": {"...": "..."}}],
  "subagent_policy": "<contents of multi-subagent-policy.md>"
}
```

## Configure via UI

In **Submit New Job → Advanced Options** choose the `opencode` agent:

- Use **+ Add subagent** to add one entry per subagent; each entry is a Markdown
  definition. **Remove subagent** deletes an entry.
- Use **+ Add provider** to add one JSON provider mapping per entry.
- Enter the optional delegation policy in the policy field.

All entries are submitted together as `subagents` and `subagent_providers`.

## Models, providers, endpoints

- `model: provider/model-id` selects a provider and model for that subagent.
- Independent providers are declared as a mapping (`provider-name -> config`)
  with `npm`, `options.baseURL`, and `models`. Each declared provider must be
  referenced by at least one subagent, and each referenced `model-id` must exist
  in that provider's `models`.
- A subagent may instead reference the active primary model with
  `model: <primary-provider-id>/<primary-model-name>` (for example
  `vllm/primary-model`, or `openai/...` for native OpenAI). That reference needs
  no provider JSON and reuses the primary credentials.

The framework validates the agent/provider/model graph (names, references,
credential env names, endpoint/credential binding) and passes the rest of the
frontmatter through to OpenCode for native validation.

## Delegation guidance

`--subagent-policy` / `subagent_policy` is a single Markdown block appended to
each task instruction. It steers **when** and **which** subagent the primary
agent invokes. Delegation is **advisory**: the primary agent decides whether to
call a subagent through OpenCode's `task` tool. Express role-specific delegation
inside that one policy (see `multi-subagent-policy.md`). Primary-agent settings
beyond model/server/agent version are outside this framework's scope.

## Provider authentication: local vs queued

| Scenario | Local CLI | Queued / remote job |
| --- | --- | --- |
| Primary model credential | `--api-key` / `--api-key-env` (`CAB_MODEL_API_KEY`) | Per-job `X-Model-API-Key` secret |
| Subagent referencing primary model | Uses primary credential | Uses primary credential |
| Credential-free subagent provider (no `apiKey`) | Supported | Supported |
| Operator-managed subagent provider credential (e.g. `{env:OPENROUTER_API_KEY}`) | Supported, allowlisted env names only | **Rejected** (untrusted task code could read the secret) |

Queued jobs never inject operator-managed subagent provider credentials; use a
credential-free provider, a subagent bound to the primary model, or run
locally. Credential names are matched against the fixed allowlist
`ALLOWED_PROVIDER_API_KEY_ENVS`; `CAB_MODEL_API_KEY` may be used only by the
primary model, never by a subagent provider. These restrictions apply equally to
every subagent role — not only reviewers.

## Running the example

The shipped subagents use credential-free providers under
`https://*.internal/v1`. For a **local** Docker run the permissive endpoint
policy applies. For a **queued** run, either point the providers at public HTTPS
endpoints or add the hosts to `CAB_PROVIDER_ALLOWED_HOSTS`. The simplest runnable
setup references the primary model from every subagent instead of a separate
provider; see `README.md` in the repository root for the full capability matrix.
