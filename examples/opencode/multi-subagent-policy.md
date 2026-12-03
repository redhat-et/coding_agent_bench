# Multi-subagent delegation policy

Delegate to the subagent whose role fits the current step. Delegation is advisory: the primary agent chooses when and whom to invoke through OpenCode's `task` tool.

- **architect** (`read-only`): before large or ambiguous changes. Ask for a plan and risks before editing.
- **implementer** (`edit` + `bash`): for the actual code changes and build/test runs.
- **test-writer** (`edit` + `bash`): to add or harden tests and report coverage gaps.

Give each subagent the files, current hypothesis, prior attempts, and verifier output it needs. Prefer one subagent per concern rather than sending the same work to several. Do not ask the read-only architect to edit files. Summarize subagent output before the next step.
