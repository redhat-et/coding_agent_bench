# Coding Agent Bench

Reproducible benchmarks for coding agents and models using Harbor

## Features

- Complete instructions for running popular benchmarks with open models
- CLI utility to simplify benchmark runs against self-hosted models
- Deployable queue service for scheduling benchmark runs in OpenShift 
- Leaderboards for popular benchmarks with instructions for reproducing results
- Full manifests for deploying open models on OpenShift with vLLM

## Table of Contents

- [Features](#features)
- [Leaderboards](#leaderboards)
  - [SWE-Bench Verified (pass@1, N=500)](#swe-bench-verified-pass1-n500)
  - [SWE-Bench Pro - Ansible Tasks (pass@1, N=96)](#swe-bench-pro---ansible-tasks-pass1-n96)
  - [Terminal Bench 2.0 (pass@1, N=87)](#terminal-bench-20-pass1-n87)
- [CLI Utility](#cli-utility)
  - [Prerequisites](#prerequisites)
  - [Run a Benchmark](#run-a-benchmark)
  - [Use Agent Skills](#use-agent-skills)
- [Queue Service](#queue-service)
  - [Set up the service](#set-up-the-service)
  - [Use the service](#use-the-service)
  - [(Optional) Connect to Nebius](#optional-connect-to-nebius)
  - [(Optional) Set Up the Intake Poller](#optional-set-up-the-intake-poller)
- [Harbor Command Examples](#harbor-command-examples)
  - [Claude Code vLLM](#claude-code-vllm)
  - [Codex vLLM](#codex-vllm)
  - [OpenClaw vLLM](#openclaw-vllm)
  - [OpenCode vLLM](#opencode-vllm)
  - [OpenHands vLLM](#openhands-vllm)
  - [Pi vLLM](#pi-vllm)
  - [Qwen Code vLLM](#qwen-code-vllm)
  - [Claude Code Anthropic](#claude-code-anthropic)
  - [Claude Code VertexAI](#claude-code-vertexai)
  - [Codex OpenAI](#codex-openai)
- [Deploy models with vLLM](#deploy-models-with-vllm)
- [SWE-Bench Acceleration](#swe-bench-acceleration)
  - [Use accelerated images for SWE-bench-verified](#use-accelerated-images-for-swe-bench-verified)
  - [Pre-pull base images](#pre-pull-base-images)
- [Run with Openshift](#run-with-openshift)
  - [Run Tasks in Openshift (Orchestrate Locally)](#run-tasks-in-openshift-orchestrate-locally)
  - [Run Tasks and Orchestrate in Openshift](#run-tasks-and-orchestrate-in-openshift)
- [Debugging Runs](#debugging-runs)
- [WIP](#wip)
  - [Run with Gemini and Gemini CLI](#run-with-gemini-and-gemini-cli)
  - [Run with vLLM and Gemini CLI](#run-with-vllm-and-gemini-cli)
- [Developers](#developers)
  - [Bumping the Project Version](#bumping-the-project-version)
  - [Deploying Changes](#deploying-changes)


## Leaderboards

<h3>✨ <a href="https://huggingface.co/spaces/taagarwa/coding-agent-leaderboard">Check out our Coding Agent Leaderboard on HuggingFace</a> ✨</h3>

### SWE-Bench Verified (pass@1, N=500)

| Model                          | Harness     | Score                                                            | Cost            |
| ------------------------------ | ----------- | ---------------------------------------------------------------- | --------------- |
| Opus 4.8                       | Claude Code | [86.8%](./benchmarks/SWE_Bench_Opus_4.8_Claude_Code.md)          | $395            |
| Opus 4.8                       | OpenCode    | [83.4%](./benchmarks/SWE_Bench_Opus_4.8_OpenCode.md)             | $320            |
| GPT 5.5                        | Codex       | [79.8%](./benchmarks/SWE_Bench_GPT_5.5_Codex.md)                 | $443            |
| Sonnet 4.6                     | Claude Code | [79.6%](https://www.anthropic.com/news/claude-sonnet-4-6)        | N/A             |
| RedHatAI/Qwen3.6-35B-A3B-NVFP4 | Pi          | [65.0%](./benchmarks/SWE_Bench_Qwen3.6_35b_NVFP4_Pi.md)          | $51<sup>†</sup> |
| RedHatAI/Qwen3.6-35B-A3B-NVFP4 | Qwen Code   | [63.8%](./benchmarks/SWE_Bench_Qwen3.6_35b_NVFP4_Qwen_Code.md)   | $37<sup>†</sup> |
| RedHatAI/Qwen3.6-35B-A3B-NVFP4 | Claude Code | [63.2%](./benchmarks/SWE_Bench_Qwen3.6_35b_NVFP4_Claude_Code.md) | $48<sup>†</sup> |
| RedHatAI/Qwen3.6-35B-A3B-NVFP4 | OpenClaw    | [58.8%](./benchmarks/SWE_Bench_Qwen3.6_35b_NVFP4_OpenClaw.md)    | $33<sup>†</sup> |
| RedHatAI/Qwen3.6-35B-A3B-NVFP4 | OpenCode    | [54.8%](./benchmarks/SWE_Bench_Qwen3.6_35b_NVFP4_OpenCode.md)    | $67<sup>†</sup> |


### SWE-Bench Pro - Ansible Tasks (pass@1, N=96)

| Model                          | Harness     | Score                                                                        | Cost            |
| ------------------------------ | ----------- | ---------------------------------------------------------------------------- | --------------- |
| Opus 4.8                       | OpenCode    | [78.1%](./benchmarks/SWE_Bench_Pro_Ansible_Opus_4.8_OpenCode.md)             | $151            |
| Opus 4.8                       | Claude Code | [69.8%](./benchmarks/SWE_Bench_Pro_Ansible_Opus_4.8_Claude_Code.md)          | $186            |
| GPT 5.5                        | Codex       | [60.4%](./benchmarks/SWE_Bench_Pro_Ansible_GPT_5.5_Codex.md)                 | $188            |
| GPT 5.5                        | OpenCode    | [57.3%](./benchmarks/SWE_Bench_Pro_Ansible_GPT_5.5_OpenCode.md)              | $111            |
| Opus 4.6                       | Claude Code | [51.0%](./benchmarks/SWE_Bench_Pro_Ansible_Opus_4.6_Claude_Code.md)          | $172            |
| Sonnet 4.6                     | Claude Code | [50.0%](./benchmarks/SWE_Bench_Pro_Ansible_Sonnet_4.6_Claude_Code.md)        | $184            |
| RedHatAI/Qwen3.6-35B-A3B-NVFP4 | Pi          | [47.9%](./benchmarks/SWE_Bench_Pro_Ansible_Qwen3.6_35b_NVFP4_Pi.md)          | $13<sup>†</sup> |
| RedHatAI/Qwen3.6-35B-A3B-NVFP4 | Claude Code | [45.6%](./benchmarks/SWE_Bench_Pro_Ansible_Qwen3.6_35b_NVFP4_Claude_Code.md) | $10<sup>†</sup> |
| RedHatAI/Qwen3.6-35B-A3B-NVFP4 | Qwen Code   | [43.8%](./benchmarks/SWE_Bench_Pro_Ansible_Qwen3.6_35b_NVFP4_Qwen_Code.md)   | $9<sup>†</sup>  |
| RedHatAI/Qwen3.6-35B-A3B-NVFP4 | OpenClaw    | [40.6%](./benchmarks/SWE_Bench_Pro_Ansible_Qwen3.6_35b_NVFP4_OpenClaw.md)    | $9<sup>†</sup>  |
| RedHatAI/Qwen3.6-35B-A3B-NVFP4 | OpenCode    | [37.5%](./benchmarks/SWE_Bench_Pro_Ansible_Qwen3.6_35b_NVFP4_OpenCode.md)    | $11<sup>†</sup> |


### Terminal Bench 2.0 (pass@1, N=87)

| Model                          | Harness  | Score                                                              | Cost            |
| ------------------------------ | -------- | ------------------------------------------------------------------ | --------------- |
| RedHatAI/Qwen3.6-35B-A3B-NVFP4 | Pi       | [36.0%](./benchmarks/Terminal_Bench_Qwen3.6_35b_NVFP4_Pi.md)       | $11<sup>†</sup> |
| RedHatAI/Qwen3.6-35B-A3B-NVFP4 | OpenCode | [30.3%](./benchmarks/Terminal_Bench_Qwen3.6_35b_NVFP4_OpenCode.md) | $11<sup>†</sup> |
| RedHatAI/Qwen3.6-35B-A3B-NVFP4 | OpenClaw | [20.2%](./benchmarks/Terminal_Bench_Qwen3.6_35b_NVFP4_OpenClaw.md) | $10<sup>†</sup> |



More coming soon...

<sup>†</sup> - Cost estimates for OSS models are calculated by ($4 per A100 GPU hour × agent benchmark duration).

## CLI Utility

The CLI utility will help you configure and run a benchmark jobs with Harbor for self-hosted models.
It automatically constructs and runs the Harbor job command for your specified benchmark, agent, self-hosted model.

### Prerequisites

- Install dependencies with uv
    
    ```bash
    uv sync
    ```

- [Set up a vLLM server](#deploy-models-with-vllm), or other Anthropic- and OpenAI-compatible server
- Select a benchmark from among the options in [Harbor Hub](https://hub.harborframework.com/)

### Run a Benchmark

The following is the minimal configuration needed to run a job with the CLI:

```sh
uv run coding-agent-bench run \
    --agent <agent> \
    --dataset <benchmark-name> \
    --model-name <model-name> \
    --server-url <server-url>
```

For example, to run `swe-bench/swe-bench-verified` in Claude Code against a self-hosted model:

```sh
uv run coding-agent-bench run \
    --agent claude-code \
    --dataset scale-ai/swe-bench-pro \
    --model-name my-model \
    --server-url http://my.server.url
```

If you want to see a preview of Harbor command that would be run for a given set of arguments without actually running the job, add the `--dry-run` flag.

For an authenticated self-hosted OpenAI- or Anthropic-compatible server, provide
the model key without placing it in shell history:

```sh
export MY_MODEL_KEY="<model-api-key>"
uv run coding-agent-bench run \
    --agent claude-code \
    --dataset scale-ai/swe-bench-pro \
    --model-name my-model \
    --server-url https://my.server.url \
    --api-key-env MY_MODEL_KEY
```

`--api-key <key>` is also supported, but is more likely to be exposed through
shell history or process listings. Remote CLI runs and queue API jobs use a
per-job OpenShift Secret; the key is not included in the persisted command or
jobs database. OpenRouter uses the same per-job key flow.

OpenRouter is configured as a normal model endpoint using its URL, for example
`https://openrouter.ai/api`, together with `--api-key-env` or `--api-key`. The
legacy `openrouter` server URL value is not supported. Claude Code uses
OpenRouter's bearer-token authentication automatically when the endpoint
hostname is `openrouter.ai`; other agents use their normal OpenAI-compatible
configuration.

> [!note]
> Additional configuration options are available, use `uv run coding-agent-bench run --help` to see them.

### Use Agent Skills

Pass one or more skill directories or Git sources with the repeatable `--skill`
option (`--skills` is an alias). Harbor installs the resolved skills into the
agent used by the benchmark.

To test a skill from your local filesystem:

```sh
uv run coding-agent-bench run \
    --agent opencode \
    --dataset swe-bench/swe-bench-verified \
    --model-name my-model \
    --server-url http://my.server.url \
    --skill ./my-skills
```

Git sources make skills easy to share and reproduce. Repeat the option to test
multiple skill collections, for example Superpowers together with Caveman:

```sh
uv run coding-agent-bench run \
    --agent claude-code \
    --dataset swe-bench/swe-bench-verified \
    --model-name my-model \
    --server-url http://my.server.url \
    --skill obra/superpowers \
    --skill juliusbrussee/caveman
```

Harbor accepts `org/name` and `org/name@ref` shorthand and HTTP(S) Git URLs.
Repository shorthand loads skills from the repository's `skills/` directory.
Use a full URL such as
`https://github.com/org/repo/tree/<ref>/<subdir>` to select another directory.
Pin a tag or named branch with `@ref` (or in the full URL) when comparing
benchmark runs. Harbor resolves the reference to a commit and records that
commit in the job lock file for reproducibility.

### Automatic leaderboard results

Every job started through the queue UI/API or CAB CLI automatically saves
`jobs/<job-name>/leaderboard-metadata.json` before Harbor starts. It contains
the job's model identifier, harness/version, skills, and dataset identity.
Managed Nebius jobs also record their allocated GPU type/count in
`model.gpu_type` / `model.gpu_count`; `environment` describes where Harbor runs.
Saved metadata using the earlier environment GPU fields is moved to `model`
when a candidate is refreshed. Common facts
such as harness URLs are resolved by the leaderboard's catalog.

For managed Nebius servers, CAB also records `model.kv_cache_dtype` from the
vLLM launch arguments, including hardware-specific overrides. This is KV-cache
storage precision, separate from model weight `precision`. A configured `auto`
stays `auto`; CAB does not infer the resolved dtype from model names or logs.
External endpoints and unknown configurations omit this field unless explicitly
supplied in model metadata. Export/resume preserves the saved value; historical
results are not backfilled from today's serving configuration.

CAB records one `configuration.reasoning_effort` value. For managed Nebius
runs it uses the explicit vLLM chat-template default, when present. If you
enforce a different effort through the harness, provide the known effective value
in `leaderboard_metadata.configuration.reasoning_effort` to override it for
that run. This metadata does not change serving or harness behavior. CAB does
not infer implicit defaults or audit requests. If no effort is specified, the
leaderboard displays **Not mentioned**.

Dataset names are generic:

- Harbor Hub: the submitted dataset name, for example `owner/dataset`; a
  requested `@ref` such as `@v2` is kept in `benchmark.version`.
- GitHub: `owner/repository/subdirectory`. The repository URL, selected
  directory, requested ref, and resolved commit SHA are kept separately in
  `benchmark.dataset_source`.

After **any exit**, including failure, pause, or stop, an available Harbor
`result.json` is combined with that metadata to create
`jobs/<job-name>/leaderboard-result.json`. No custom metadata is required.
The file contains:

- `benchmark`, `model`, `harness`, `configuration`, and `environment`: job facts,
  including Harbor's resolved dataset hash and task filters.
- `metrics`: recorded score, completed trial count, errors, tokens, costs, and
  available timings. Unknown values are null, not fabricated zeros.
- `run`: status, exit code, timestamps, selected total and completed trial counts,
  and whether the run completed.

The selected total is not a claim about the full public benchmark's size.
Partial runs still get a snapshot. A resume restores the metadata and refreshes
**the same result file** from the latest Harbor artifacts before upload, whether
the resume completes or stops again. If Harbor never writes `result.json`, there
is no result to export. Abrupt pod loss cannot upload files from a lost volume.

Optional `--leaderboard-metadata` / queue `leaderboard_metadata` overrides can
provide a display label, precision, or known external GPU details. Publication
remains manual. The CLI uses the same exporter as the queue's pre-upload hook.

### Export from downloaded artifacts

The manual command uses the same result builder as the queue, including partial
runs. It reads the job's saved metadata automatically; overrides are optional.

```sh
uv run python scripts/calculate_metrics.py jobs/my-harbor-job \
  --leaderboard-output candidates/leaderboard-result.json
```

Running it again refreshes the output atomically. Each export describes exactly
one Harbor job; separate submissions are never averaged together, even when
their inputs match. A paused/resumed continuation updates the same Harbor job
and refreshes its existing result file.
`--num-gpus` explicitly requests the existing GPU cost estimate and marks it in
`run.cost_estimated`; otherwise recorded costs (or null) are retained.

The existing Markdown reporting workflow is also available:

```sh
uv run python scripts/calculate_metrics.py jobs/my-harbor-job --report
uv run python scripts/calculate_metrics.py jobs/run-1 jobs/run-2 --report
```

`--report` writes to `benchmarks/` using `scripts/templates/report_template.md`.
Multiple compatible runs are averaged only for this reporting/metrics command;
`--leaderboard-output` always accepts exactly one job and never averages submissions.

`benchmark.name` is the readable label, without requested `@latest`, tag, or commit
suffixes by default. Requested refs and resolved revisions remain in the version,
source provenance, and environment configuration fields. `benchmark.id` is derived from the source,
resolved Hub hash/GitHub commit, directory, and Harbor's resolved set of
canonical selected task names. Equivalent filters that select the same tasks
share an identity; a different selected task set does not. Display labels,
requested aliases, and observed result counts do not replace the pinned source
identity. Exports require task names from a usable `lock.json` and a known
dataset source; incomplete artifacts without these do not produce a candidate snapshot.

CAB uses the supplied dataset name without benchmark-specific renaming or URL
lookup. Task subsets keep that name and are distinguished by their hash and
recorded selection. Optional benchmark metadata can supply a display name or URL.

Timing follows Harbor's serialized phase data: an explicit null agent phase
means it never started and contributes zero. An absent field, incomplete
timestamp pair, or negative duration stays null. Multi-step agent timings are
summed per step; totals and averages remain null if any required timing is unknown.
Queued trials cancelled before starting contribute zero execution time.

Publication remains manual: review the snapshot and copy it into the leaderboard
repository when ready. Direct standalone `harbor jobs resume` can use the manual
command above to refresh its snapshot afterward.

## Queue Service

The queue service is a FastAPI application that can be deployed on OpenShift to queue and run benchmarks automatically.
Benchmark results are stored in RustFS for later review.

```mermaid
sequenceDiagram
    Requestor->>Queue Service: Request Benchmark Run
    Queue Service->>Queue Service: Wait in Queue
    Queue Service->>Openshift Job: Start Benchmark Job
    Openshift Job->>Harbor Orchestrator Pod: Start Harbor Run
    loop For Each Task
        Harbor Orchestrator Pod->>Task Pod: Run Task Pod
        Task Pod->>Harbor Orchestrator Pod: Save Results
    end
    Harbor Orchestrator Pod->>RustFS: Save Benchmark Results
    Harbor Orchestrator Pod->>Openshift Job: Complete
    Queue Service-->>Openshift Job: Poll for completion
    Openshift Job->>Queue Service: Complete
    Queue Service->>Openshift Job: Cleanup
    Queue Service->>Queue Service: Start Next Job
```

### Set up the service

1. Log in to your cluster:

    ```sh
    oc login --server=<server> --token=<token>
    ```

2. Copy the Secret templates locally, fill in their values, and do not commit the resulting files:

    ```sh
    cp deploy/storage/base/secret.example.yaml deploy/storage/base/secret.yaml
    cp deploy/job-queue/base/secret.example.yaml deploy/job-queue/base/secret.yaml
    ```

    Apply the Secrets separately to the target project before deploying the services:

    ```sh
    oc apply -f deploy/storage/base/secret.yaml -n <project>
    oc apply -f deploy/job-queue/base/secret.yaml -n <project>
    ```

3. Deploy the RustFS storage service to store job artifacts:

    ```sh
    oc apply -k deploy/storage/overlays/prod -n <project>
    ```

4. Deploy the Job Queue service:

    ```sh
    oc apply -k deploy/job-queue/overlays/prod -n <project>
    ```

5. Get the route for the deployed API service:

    ```sh
    export JOB_QUEUE_URL="https://$(oc get route job-queue-route -n <project> --output jsonpath='{.spec.host}')"
    open $JOB_QUEUE_URL/docs
    ```

### Use the service

Queue up a new benchmark task. Skills submitted to the queue must be public Git
sources because the OpenShift job cannot access paths on the requestor's local
filesystem:

```sh
curl -X POST $JOB_QUEUE_URL/jobs \
    -d '{"job_name": "test", "agent": "pi", "dataset": "swe-bench/swe-bench-verified", "model_name": "qwen3.6-27b", "server_url": "<server-url>", "n_tasks": 1, "skills": ["obra/superpowers@<ref>"]}' \
    -H "Content-Type: application/json" \
    -H "X-API-Key: <your-api-key>"
```

For an authenticated model endpoint, add the key as a request header. It is
not part of the JSON request body:

```sh
curl -X POST $JOB_QUEUE_URL/jobs \
    -d '{"job_name":"authenticated-test","agent":"pi","dataset":"swe-bench/swe-bench-verified","model_name":"qwen3.6-27b","server_url":"https://model.example.com","n_tasks":1}' \
    -H "Content-Type: application/json" \
    -H "X-API-Key: <your-api-key>" \
    -H "X-Model-API-Key: <model-api-key>"
```

The queue stores only a boolean indicating that a model key was supplied. The
key itself is held in memory and passed to the parent OpenShift Job through a
short-lived, per-job Secret. If automatic Nebius recovery follows a successful
preemption, it reuses that Secret. If the Secret is unavailable or recovery is
exhausted, manual resume requires a fresh `X-Model-API-Key` header.

```json
{
    "message":"Job created.",
    "job_id":"b5ef13c8-8909-4bf1-b5b1-43354e9f395c", 
    ... 
}
```

View the queued/running/completed tasks:

```sh
open $JOB_QUEUE_URL/ui
```

Or list them from the API:

```sh
curl $JOB_QUEUE_URL/jobs -H "X-API-Key: <your-api-key>"
```

### Run a GitHub-hosted dataset

In the job form's **Advanced Options**, enter a GitHub repository as
`owner/repository` or a full GitHub URL and, if needed, a branch, tag, or commit.
For a private repository, enter a
fine-grained GitHub token with read-only Contents access. Public repositories can
leave the token blank. The job pod downloads the repository directly from GitHub
when the job starts.

The optional token is sent in the `X-GitHub-Token` header, held only in queue
memory while waiting, and passed to the running pod over `oc exec` stdin. It is
not saved in SQLite, files, environment variables, commands, pod specs, Secrets,
or application logs. It is discarded after dataset preparation or cancellation;
the form clears it after submission. The queue API key (`X-API-Key`) is separate
and remains required for public and private datasets.

SQLite stores only a boolean indicating that a GitHub token was supplied; the
token itself is never persisted. This is treated conservatively as a possible
private-repository marker. After a preemption checkpoint, jobs with this marker
wait for manual resume and a fresh token instead of attempting an unauthenticated
automatic download. Public-repository jobs without a supplied token can still
resume automatically.

Git history and submodules are not included. **Dataset Directory in Repository**
defaults to `tasks`. Change it to a relative path to one Harbor task folder, or to a dataset
directory whose immediate child directories are Harbor tasks. For example, use
`benchmarks/my-dataset` if that contains `task-one/task.toml`,
`task-two/task.toml`, and so on. Leave it blank if the repository root itself
is the task or dataset directory. This follows Harbor's local `--path` format:
it checks for a task at the selected path, otherwise it enumerates its immediate
child directories as tasks. It does not search for a `tasks/` directory or infer
the location from a `dataset.toml` automatically.

Downloads are limited to 512 MiB compressed and 2 GiB unpacked within each job's
4 GiB ephemeral dataset volume. There is no archive staging on the queue server.
The pod finishes downloading, safely extracts the archive, and checks for valid
Harbor tasks before execution. Partial downloads and archives are deleted after
preparation; extracted data disappears when the pod is deleted.

The resolved Git commit is recorded with the repository and subdirectory before
Harbor starts. Resume re-downloads that exact commit into the new job pod, then
restores job results. Supply a fresh `X-GitHub-Token` header on
`POST /jobs/{job_id}/resume` for private repositories; the original token is not
retained. Paused jobs that used a token are excluded from automatic Nebius
recovery and remain available in the UI's manual-resume section, where you can
provide a fresh token. Jobs whose initial dataset preparation never completed
must be resubmitted. A queue restart can still adopt a running pod whose dataset
was already prepared. Public repositories can be downloaded again without
credentials.

API submissions use the same job fields as usual plus:

```json
{
  "github_dataset": {
    "repository_url": "https://github.com/owner/repository",
    "ref": "main",
    "subdirectory": "tasks"
  }
}
```

If `subdirectory` is omitted from an API request, it defaults to `tasks`; use
an empty string to select the repository root.

The GitHub token is an optional request header, never a JSON job field.

Cancel a running or queued job:

```sh
curl -X DELETE $JOB_QUEUE_URL/jobs/<job_id> -H "X-API-Key: <your-api-key>"
```

#### Resume snapshots in object storage

Resumed jobs keep recovery snapshots under
`s3://results-staging/<original-job-name>/<attempt>/` before syncing updated
artifacts to `s3://results/<original-job-name>/`.

After a successful resume and sync, manifest-owned staging objects for that job are removed
only when Harbor reports every trial completed, with no pending, running,
cancelled, or errored trials, and the current pod has no pause request. Paused,
failed, or incompletely synced runs retain their snapshots. A cleanup failure is
logged without failing the completed benchmark. Each new snapshot marker records
the exact job, attempt, and uploaded file names. Cleanup deletes only those keys,
so nested job names and unrelated objects remain intact. Legacy snapshots without
ownership manifests are retained. If deletion partially fails, its manifest stays
available for a later cleanup attempt.

A job stuck in `pausing` can be cancelled through `DELETE /jobs/<job_id>` when
OpenShift confirms its parent Job is absent or terminally failed and its checkpoint is still
unconfirmed. Cancellation is queued for workload cleanup and survives service
restarts; it does not mark the checkpoint as usable. Jobs with live parents,
or whose checkpoints are being finalized, remain protected from this path.
Jobs with legacy parents without cooperative-pause support are marked `failed`
with a checkpoint-unconfirmed error, stopping automatic retries. Their parents
and unuploaded local results are retained for manual recovery.

Paused-job recovery attempts are scheduled through the serial worker even while
other jobs are running. Recovery does not compete with an active job for the
shared Nebius instance, and a failed attempt leaves the job paused for a later retry.

The stage and production deployment overlays set `CODING_AGENT_BENCH_IMAGE` to
the queue's own image so benchmark and resume workers use matching code. When
running a custom queue image outside these overlays, set this variable to the
same image reference.

### (Optional) Connect to Nebius

The queue service supports starting and stopping vLLM server instances automatically using [Nebius](https://nebius.com/).
When enabled, the queue service will create a Nebius VM, SSH into the instance, start the vLLM server for the next model in the queue, run the benchmark job against that model, swap the running model for the next model in the queue, then spin down the Nebius VM when the queue is empty.

To connect the queue service to Nebius, first [set up an AI Cloud account](https://docs.nebius.com/signup-billing/sign-up).

After setting up the account, [install the CLI](https://docs.nebius.com/cli/install) and [login to your account](https://docs.nebius.com/cli/configure).

Then run the following commands to create a service account in your project:

```sh
# Create a service account
export SA_ID=$(nebius iam service-account create \
  --name <service_account_name> \
  --format json | jq -r '.metadata.id')

# Create and attach an authorized key to the service account
nebius iam auth-public-key generate \
  --service-account-id $SA_ID \
  --output ~/.nebius/$SA_ID-credentials.json
```

Once the service account is created, copy [`deploy/job-queue/base/nebius-secret.example.yaml`](./deploy/job-queue/base/nebius-secret.example.yaml), fill in its values, and apply it separately. Do not commit the resulting file:

```sh
cp deploy/job-queue/base/nebius-secret.example.yaml deploy/job-queue/base/nebius-secret.yaml
oc apply -f deploy/job-queue/base/nebius-secret.yaml -n <project>
```

```yaml
kind: Secret
metadata:
  name: nebius-secret
type: Opaque
stringData:
  NEBIUS_ENABLED: "1"
  NEBIUS_SERVICE_ACCOUNT_CREDS: |
    <service-account-file-content>
  NEBIUS_USER: <nebius-user>
  NEBIUS_PARENT_ID: <nebius-parent-id>
  NEBIUS_TENANT_ID: <nebius-tenant-id>
  NEBIUS_SERVICE_ACCOUNT_ID: <nebius-service-account-id>
  NEBIUS_SUBNET_ID: <nebius-subnet-id>
  NEBIUS_INSTANCE_NAME_PREFIX: job-queue-worker
  NEBIUS_IDLE_TIMEOUT_SECONDS: "600"
  HF_TOKEN: <hugging-face-token>
```

When creating a job, set `server_url` to `nebius-<resource>` to use a managed Nebius instance with the specified GPU resource (e.g. `nebius-h200`, `nebius-b200`). Available resources are defined in `RESOURCE_CONFIG_REGISTRY`.

### (Optional) Set Up the Intake Poller

The intake poller is an optional CronJob to pull requests from a Google Sheet and submit them to the job queue.
You can read more about this service in the [intake poller docs](./deploy/README.md#intake-poller).

First, copy the secret in [`deploy/intake-poller/secret.example.yaml`](./deploy/intake-poller/secret.example.yaml), fill in the values according to the [intake poller docs](./deploy/README.md#intake-poller), and apply it separately. Do not commit this file.

```sh
cp deploy/intake-poller/base/secret.example.yaml deploy/intake-poller/base/secret.yaml 
oc apply -f deploy/intake-poller/base/secret.yaml -n <project>
```

Then create the CronJob:

```sh
oc apply -k deploy/intake-poller/overlays/prod -n <project>
```

## Harbor Command Examples

**Prerequisites:**

- Install [Harbor](https://www.harborframework.com/docs/getting-started)
- [Set up a vLLM server](#deploy-models-with-vllm), or other Anthropic- and OpenAI-compatible server
- Set your benchmark in your environment from among the options in [Harbor Hub](https://hub.harborframework.com/), e.g.:

    ```bash
    export BENCHMARK='swe-bench/swe-bench-verified'
    ```

- If you need to filter tasks in your benchmark by name, add the `-i` flag with your glob pattern to your `harbor run` command, e.g. `-i "*ansible*"`

**Directory:**

| Harness     | Model Server | Example                        | Status    |
| ----------- | ------------ | ------------------------------ | --------- |
| Claude Code | vLLM         | [Link](#claude-code-vllm)      | Validated |
| Codex       | vLLM         | [Link](#codex-vllm)            | Testing   |
| OpenClaw    | vLLM         | [Link](#openclaw-vllm)         | Validated |
| OpenCode    | vLLM         | [Link](#opencode-vllm)         | Validated |
| OpenHands    | vLLM         | [Link](#openhands-vllm)         | Validated |
| Pi          | vLLM         | [Link](#pi-vllm)               | Validated |
| Qwen Code   | vLLM         | [Link](#qwen-code-vllm)        | Validated |
| Claude Code | Anthropic    | [Link](#claude-code-anthropic) | Validated |
| Claude Code | VertexAI     | [Link](#claude-code-vertexai)  | Validated |
| Codex       | OpenAI       | [Link](#codex-openai)          | Validated |

> [!note]
> To use with a locally hosted model (e.g. llama.cpp) use a vLLM example and set `SERVER_URL=http://host.docker.internal:<server-port>`

### Claude Code vLLM

Set the following variables in your environ:

```bash
export SERVER_URL=
export MODEL_NAME=
```

Then run:

```bash
harbor run --agent claude-code -d $BENCHMARK \
    --ae ANTHROPIC_BASE_URL=$SERVER_URL \
    --ae ANTHROPIC_API_KEY='sk-no-key-required' \
    --ae ANTHROPIC_MODEL=$MODEL_NAME \
    --ae ANTHROPIC_DEFAULT_OPUS_MODEL=$MODEL_NAME \
    --ae ANTHROPIC_DEFAULT_SONNET_MODEL=$MODEL_NAME \
    --ae ANTHROPIC_DEFAULT_HAIKU_MODEL=$MODEL_NAME
```

### Codex vLLM

Set the following variables in your environ:

```bash
export SERVER_URL=
export MODEL_NAME=
```

Use the utility script to create the `config.toml` file:

```bash
uv run scripts/codex_config_toml.py $MODEL_NAME $SERVER_URL
```

Then run:

```bash
harbor run --agent codex -d $BENCHMARK \
    -m vllm/$MODEL_NAME \
    --ae CODEX_HOME=/root/.codex/ \
    --mounts-json '[ { "type": "bind", "source":"/path/to/coding-agent-bench/config.toml", "target": "/root/.codex/config.toml" } ]'
```

### OpenClaw vLLM

Set the following variables in your environ:

```sh
export MODEL_NAME=
export SERVER_URL=
export OPENAI_BASE_URL=$SERVER_URL/v1
export OPENAI_API_KEY='NONE'
```

Then run:

```sh
harbor run --agent openclaw -p $DATASET_DIR/swe-bench-verified \
    -m openai/$MODEL_NAME \
    --agent-kwarg thinking=off \
    --n-concurrent 8
```

### OpenCode vLLM

Set the following variables in your environ:

```bash
export MODEL_NAME=
```

Set the content of your OpenCode config in your environ. Remember to replace the `<server-url>` with your vLLM server url and the `<model-name>` with your served model name:

```bash
export OPENCODE_CONFIG_CONTENT='{"$schema":"https://opencode.ai/config.json","model":"vllm/<model-name>","provider":{"vllm":{"npm":"@ai-sdk/openai-compatible","name":"vLLM","options":{"baseURL":"<server-url>"},"models":{"<model-name>":{"name":"<model-name>","limit":{"context":196500,"output":65500}}}}}}'
```

Then run:

```sh
harbor run --agent opencode -p $DATASET_DIR/swe-bench-verified \
    -m vllm/$MODEL_NAME \
    --ae "OPENCODE_CONFIG_CONTENT=$OPENCODE_CONFIG_CONTENT"
```

### OpenHands vLLM

Set the following variables in your environ:

```bash
export MODEL_NAME=
export SERVER_URL=
export LLM_API_KEY="NONE"
```

Then run:

```bash
harbor run -d $BENCHMARK \
  -a openhands-sdk \
  -m hosted_vllm/$MODEL_NAME \
  --ae HOSTED_VLLM_API_BASE=$SERVER_URL/v1
```

### Pi vLLM

Set the following variables in your environ:

```bash
export MODEL_NAME=
```

Create a `models.json` file with your vLLM server information:

```bash
export PI_MODELS_JSON='{ "providers": { "vllm": { "baseUrl": "<server-url>", "api": "openai-completions", "apiKey": "NONE", "models": [{ "id": "gemma4-26b", "name": "<model-name>", "contextWindow": 262000 }] } } }'
echo $PI_MODELS_JSON > models.json
```

Then run:

```bash
harbor run --agent pi -d $BENCHMARK \
    -m vllm/$MODEL_NAME \
    --ae PI_OFFLINE=1 \
    --ae PI_CODING_AGENT_DIR=/root/.pi/agent \
    --mounts-json '[ { "type": "bind", "source":"/path/to/models.json", "target": "/root/.pi/agent/models.json" } ]'
```

### Qwen Code vLLM

Set the following variables in your environ:

```bash
export MODEL_NAME=
export SERVER_URL=
export OPENAI_BASE_URL=$SERVER_URL/v1
export OPENAI_API_KEY='NONE'
```

Then run:

```bash
harbor run --agent qwen-coder -d $BENCHMARK \
    -i $DATASET_PATTERN \
    -m $MODEL_NAME
```

### Claude Code Anthropic

Copy `.env.example` to `.env` and set the following variables:

```
ANTHROPIC_API_KEY=
```

Then run:

```bash
set -a
source .env

harbor run --agent claude-code -d $BENCHMARK \
    -m claude-opus-4-8
```

### Claude Code VertexAI

Set the following variables in your environ:

```bash
export CLOUD_ML_REGION=
export ANTHROPIC_VERTEX_PROJECT_ID=
export ANTHROPIC_MODEL=
```

Then run:

```bash
harbor run --agent claude-code -d $BENCHMARK \
    --ae CLAUDE_CODE_USE_VERTEX=1 \
    --ae CLOUD_ML_REGION=$CLOUD_ML_REGION \
    --ae ANTHROPIC_VERTEX_PROJECT_ID=$ANTHROPIC_VERTEX_PROJECT_ID \
    --ae ANTHROPIC_MODEL=$ANTHROPIC_MODEL \
    --ae GOOGLE_APPLICATION_CREDENTIALS='/app/.config/gcloud/application_default_credentials.json' \
    --mounts-json '[ { "type": "bind", "source":"~/.config/gcloud/application_default_credentials.json", "target": "/app/.config/gcloud/application_default_credentials.json" } ]'
```

### Codex OpenAI

Copy `.env.example` to `.env` and set the following variables:

```
OPENAI_API_KEY=
```

Then run:

```bash
set -a
source .env

harbor run --agent codex -d $BENCHMARK \
    -m gpt-5.5
```

## Deploy models with vLLM

Check out [`deploy/qwen-all-in-one.yml`](./deploy/qwen-all-in-one.yml) for a sample vLLM deployment of [RedHatAI/Qwen3.6-35B-A3B-NVFP4](https://huggingface.co/RedHatAI/Qwen3.6-35B-A3B-NVFP4).

Apply to your cluster by running:

```sh
oc apply -f deploy/qwen-all-in-one.yml
```

## SWE-Bench Acceleration

### Use accelerated images for SWE-bench-verified

1. Download the SWE-Bench-Verified tasks

```sh
harbor download swe-bench/swe-bench-verified
```

2. Replace images with the accelerated ones from [Epoch AI](https://epoch.ai/blog/swebench-docker)

```sh
uv run scripts/replace_swe_bench_images.py <path-to-dataset>
```

### Pre-pull base images

1. Download the dataset

```sh
harbor download <dataset>
```

2. Pull all the base images

```sh
uv run scripts/pull_images.py <path-to-dataset>
```

## Run with Openshift

### Run Tasks in Openshift (Orchestrate Locally)

Login to your cluster and select a project:

```bash
oc login --token=<token> --server=<server>
oc project <project>
```

Create ServiceAccounts and RoleBindings to run tasks:

```bash
oc apply -f deploy/job-queue/base/harbor-task-sa.yaml
```

Then in your `harbor` command, add the flag:

```bash
--env openshift
```

### Run Tasks and Orchestrate in Openshift

Login to your cluster and select a project:

```bash
oc login --token=<token> --server=<server>
oc project <project>
```

Create ServiceAccounts and RoleBindings to run tasks and orchestrate:

```bash
oc apply -f deploy/job-queue/base/task-sa.yaml
oc apply -f deploy/job-queue/base/orchestrator-sa.yaml
```

Copy the storage secret, fill in the values, and apply it separately. Do not commit the resulting file:

```bash
cp deploy/storage/base/secret.example.yaml deploy/storage/base/secret.yaml
oc apply -f deploy/storage/base/secret.yaml -n <project>
```

Create the RustFS deployment to store your job results:

```bash
oc apply -k deploy/storage/overlays/prod
```

Using the CLI, start a job with the `--remote` flag enabled and set `--environment openshift`, e.g.:

```bash
uv run coding-agent-bench run \
    --agent claude-code \
    --dataset scale-ai/swe-bench-pro \
    --model-name my-model \
    --server-url http://my.server.url \
    --remote \
    --environment openshift
```

Skills used by a remote OpenShift Job must be public Git sources. Local paths
are rejected because they are not available inside the orchestrator pod. The
pod also needs outbound network access to the Git host.

```bash
uv run coding-agent-bench run \
    --agent claude-code \
    --dataset swe-bench/swe-bench-verified \
    --model-name my-model \
    --server-url http://my.server.url \
    --skill obra/superpowers@<ref> \
    --remote \
    --environment openshift
```

## Debugging Runs

Each run leaves the agent's raw trajectory at `jobs/<job>/<scenario>/agent/<agent>.txt`
(one JSON event per line). Render one readably by pointing at the scenario dir:

```sh
uv run scripts/manual/parse_agent_log.py jobs/<job-name>/<scenario>
```

Recognized logs: `claude-code.txt`, `opencode.txt`, `pi.txt`. Chain-of-thought is hidden
by default (`--show-reasoning` to include it) and tool output is capped at 1000 chars
(`--limit N`, `--limit 0` for everything).

## WIP

### Run with Gemini and Gemini CLI

```bash
export GOOGLE_CLOUD_PROJECT="<your-project>"

harbor run --agent gemini-cli -d $BENCHMARK \
    -m $MODEL_NAME
```

### Run with vLLM and Gemini CLI

```bash
harbor run --agent gemini-cli -d $BENCHMARK \
    --ae GOOGLE_GEMINI_BASE_URL=$SERVER_URL \
    --ae GEMINI_MODEL=$MODEL_NAME \
    -m $MODEL_NAME
```

## Developers

### Bumping the Project Version

Version bumping is managed with `bump-my-version`.

First, create a new release branch for your version (e.g. v1.2.3)

```sh
git checkout -b release/v1.2.3
```

Bump the major/minor/patch version with

```sh
bump-my-version bump <major/minor/patch>
```

Then push the changes to the remote repository

```sh
git push origin release/v1.2.3
git push origin v1.2.3
```

Once merged, the CI will automatically build a new image tagged for the version and push it to GHCR.

### Deploying Changes

Three things need to happen before changes can be seen in the job queue service or other deployed resources:

1. The changes need to be merged into the main branch
2. The main branch needs to be [version bumped](#bumping-the-project-version), a PR created and merged, and an image for the new version successfully built
3. The job queue service and other resources need to be manually redeployed
