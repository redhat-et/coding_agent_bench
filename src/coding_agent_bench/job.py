import shlex
import shutil
import subprocess
import asyncio
import logging
import os

import json
from pydantic import SecretStr

from coding_agent_bench.github_datasets import DATASET_ROOT, GitHubDataset

from coding_agent_bench.preemption import PAUSE_REQUEST_PATH
from coding_agent_bench.subagents import (
    ALLOWED_PROVIDER_API_KEY_ENVS,
    PROVIDER_POLICY_SHA256_ENV,
    load_subagent_providers,
)
from coding_agent_bench.utils import storage_endpoint_url
from coding_agent_bench import VERSION
from coding_agent_bench.providers import MODEL_API_KEY_ENV


DEFAULT_CODING_AGENT_BENCH_IMAGE = f"ghcr.io/redhat-et/coding_agent_bench:v{VERSION}"


def _job_image() -> str:
    """Allow isolated deployments to run the queue's matching image."""
    return os.environ.get("CODING_AGENT_BENCH_IMAGE", DEFAULT_CODING_AGENT_BENCH_IMAGE)


logger = logging.getLogger(__name__)


def _provider_env_names(command: list[str]) -> frozenset[str]:
    """Read encoded subagent provider credential names without their values."""
    names: set[str] = set()
    for index, argument in enumerate(command):
        if argument == "--subagent-provider" and index + 1 < len(command):
            source = command[index + 1]
        elif argument.startswith("--subagent-provider="):
            source = argument.split("=", 1)[1]
        else:
            continue
        for provider in load_subagent_providers([source]):
            names.update(provider.required_api_key_envs())
    return frozenset(
        name for name in names if name in ALLOWED_PROVIDER_API_KEY_ENVS
    )


def _ensure_no_operator_provider_credentials(provider_envs) -> None:
    """Fail closed instead of injecting operator subagent provider credentials.

    Operator-managed subagent provider credentials are not permitted in queue task
    containers: the benchmark task is untrusted code and can read any variable
    in its environment. Credential-free subagent providers and the request-scoped
    primary key remain supported.
    """
    names = sorted(set(provider_envs or ()))
    if names:
        raise ValueError(
            "Operator-managed subagent provider credentials cannot be injected into a "
            "task pod: " + ", ".join(names)
        )


def _build_logged_shell_step(command: list[str], job_dir: str) -> str:
    """Stream command output to the pod and console.log, retaining both exit codes.

    The caller must use Bash and upload results before exiting with harbor_rc.
    Append mode preserves console output from earlier resume attempts.
    """
    return (
        f"mkdir -p {shlex.quote(job_dir)} || exit $?; "
        f"{shlex.join(command)} 2>&1 | tee -a {shlex.quote(job_dir + '/console.log')}; "
        'harbor_status=("${PIPESTATUS[@]}"); harbor_rc=${harbor_status[0]}; '
        'if [ "$harbor_rc" -eq 0 ]; then harbor_rc=${harbor_status[1]}; fi;'
    )


class OpenshiftJob:
    @classmethod
    def preflight(cls) -> None:
        if not shutil.which("oc"):
            raise SystemExit(
                "oc CLI is not installed or not on PATH. "
                "Please install the OpenShift CLI and try again."
            )
        try:
            subprocess.run(
                ["oc", "whoami"],
                capture_output=True,
                timeout=10,
                check=True,
            )
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
            raise SystemExit(
                "Not logged in to an OpenShift cluster. "
                "Please run 'oc login' and try again."
            )

    def __init__(self, job_name: str, clean_legacy_pods: bool = False):
        self._job_name = job_name
        self._pod_name = f"coding-agent-bench--{self._job_name}"[:58]
        self._clean_legacy_pods = clean_legacy_pods

    @property
    def model_api_key_secret_name(self) -> str:
        return f"cab-model-key-{self._job_name}"[:63]

    async def create_model_api_key_secret(
        self, api_key: SecretStr, *, queue_owned: bool = False
    ) -> None:
        """Create the per-job credential Secret without putting it in argv."""
        labels = {
            "app": "coding-agent-bench",
            "coding-agent-bench-job": self._job_name,
            "coding-agent-bench-purpose": "model-api-key",
        }
        if queue_owned:
            labels["coding-agent-bench-owner"] = "queue"
        secret = {
            "apiVersion": "v1",
            "kind": "Secret",
            "metadata": {
                "name": self.model_api_key_secret_name,
                "labels": labels,
            },
            "type": "Opaque",
            "stringData": {"key": api_key.get_secret_value()},
        }
        await self._run_oc_command(["apply", "-f", "-"], stdin_data=json.dumps(secret).encode())

    async def delete_model_api_key_secret(self) -> None:
        await self._run_oc_command(
            ["delete", "secret", self.model_api_key_secret_name, "--ignore-not-found"],
            check=False,
            timeout_sec=30,
        )

    async def model_api_key_secret_exists(self) -> bool:
        stdout, _ = await self._run_oc_command(
            ["get", "secret", self.model_api_key_secret_name, "-o", "name"],
            check=False,
            timeout_sec=30,
        )
        return bool((stdout or "").strip())

    async def attach_model_api_key_secret(self) -> None:
        """Tie the Secret to the Job so Kubernetes can garbage-collect it."""
        stdout, _ = await self._run_oc_command(
            ["get", f"job/{self._pod_name}", "-o", "jsonpath={.metadata.uid}"],
            timeout_sec=30,
        )
        uid = (stdout or "").strip()
        if not uid:
            raise RuntimeError(f"OpenShift returned no UID for job {self._pod_name}")
        patch = json.dumps({"metadata": {"ownerReferences": [{
            "apiVersion": "batch/v1", "kind": "Job", "name": self._pod_name,
            "uid": uid, "controller": False, "blockOwnerDeletion": False,
        }]}})
        await self._run_oc_command(
            ["patch", "secret", self.model_api_key_secret_name, "--type", "merge", "-p", patch],
            timeout_sec=30,
        )

    @staticmethod
    def with_github_dataset(spec: dict) -> dict:
        """Gate both new and resume pods until dataset preparation succeeds."""
        pod = spec["spec"]["template"]["spec"]
        pod["volumes"].append(
            {"name": "github-dataset", "emptyDir": {"sizeLimit": "4Gi"}}
        )
        container = pod["containers"][0]
        container["volumeMounts"].append(
            {"name": "github-dataset", "mountPath": str(DATASET_ROOT)}
        )
        ready = shlex.quote(str(DATASET_ROOT / "ready"))
        container["args"][0] = (
            "attempt=0; "
            f"while [ ! -f {ready} ] && [ \"$attempt\" -lt 900 ]; do "
            "sleep 1; attempt=$((attempt + 1)); done; "
            f"[ -f {ready} ] || {{ echo 'Dataset preparation timed out' >&2; exit 1; }}; "
            + container["args"][0]
        )
        # A failed pod cannot retry without a fresh in-memory credential handoff.
        spec["spec"]["backoffLimit"] = 0
        return spec

    def _resume_job_spec(
        self,
        shell_command: str,
        model_api_key_secret: str | None = None,
        provider_envs=None,
        provider_policy_sha256: str | None = None,
    ) -> dict:
        """Build a pod spec for a resume job with a raw shell command."""
        _ensure_no_operator_provider_credentials(provider_envs)
        env = [
            {"name": "HOME", "value": "/tmp"},
            {"name": "HARBOR_PARENT", "value": self._pod_name},
            {"name": "CAB_PAUSE_REQUEST_PATH", "value": PAUSE_REQUEST_PATH},
            {"name": "STORAGE_ENDPOINT_URL", "value": storage_endpoint_url()},
        ]
        if model_api_key_secret:
            env.append({
                "name": MODEL_API_KEY_ENV,
                "valueFrom": {"secretKeyRef": {"name": model_api_key_secret, "key": "key"}},
            })
        if provider_policy_sha256:
            env.append(
                {"name": PROVIDER_POLICY_SHA256_ENV, "value": provider_policy_sha256}
            )
        return {
            "apiVersion": "batch/v1",
            "kind": "Job",
            "metadata": {"name": self._pod_name, "labels": {"app": "harbor"}},
            "spec": {
                "backoffLimit": 0,
                "ttlSecondsAfterFinished": 3600,
                "template": {
                    "spec": {
                        "restartPolicy": "Never",
                        "serviceAccountName": "harbor-orchestrator",
                        "securityContext": {"fsGroup": 1001},
                        "volumes": [{"name": "jobs", "emptyDir": {}}],
                        "containers": [
                            {
                                "name": "harbor",
                                "image": _job_image(),
                                "imagePullPolicy": "Always",
                                "command": ["bash", "-c"],
                                "args": [shell_command],
                                "env": env,
                                "volumeMounts": [{"name": "jobs", "mountPath": "/app/jobs"}],
                                "envFrom": [
                                    {"secretRef": {"name": "harbor-storage"}}
                                ],
                            }
                        ],
                    }
                }
            },
        }

    def _job_spec(
        self,
        command: list[str],
        before_script: list[str] = None,
        model_api_key_secret: str | None = None,
        provider_envs=None,
        provider_policy_sha256: str | None = None,
    ) -> dict:
        """Build a benchmark pod that logs output and uploads results before exit."""
        _ensure_no_operator_provider_credentials(provider_envs)
        # Queue pod names use the job UUID; artifacts use Harbor's --job-name.
        artifact_name = self._job_name
        for index, arg in enumerate(command):
            if arg == "--job-name" and index + 1 < len(command):
                artifact_name = command[index + 1]
            elif arg.startswith("--job-name="):
                artifact_name = arg.split("=", 1)[1]
        logged_command = _build_logged_shell_step(
            ["uv", "run", "--no-sync", "--no-cache", *command],
            f"/app/jobs/{artifact_name}",
        )
        env: list[dict] = [
            {"name": "HARBOR_PARENT", "value": self._pod_name},
            {"name": "CAB_PAUSE_REQUEST_PATH", "value": PAUSE_REQUEST_PATH},
            {"name": "STORAGE_ENDPOINT_URL", "value": storage_endpoint_url()},
        ]
        if model_api_key_secret:
            env.append(
                {
                    "name": MODEL_API_KEY_ENV,
                    "valueFrom": {
                        "secretKeyRef": {
                            "name": model_api_key_secret,
                            "key": "key",
                        }
                    },
                }
            )
        if provider_policy_sha256:
            env.append(
                {"name": PROVIDER_POLICY_SHA256_ENV, "value": provider_policy_sha256}
            )
        volumes = [{"name": "jobs", "emptyDir": {}}]
        volume_mounts = [{"name": "jobs", "mountPath": "/app/jobs"}]

        return {
            "apiVersion": "batch/v1",
            "kind": "Job",
            "metadata": {"name": self._pod_name, "labels": {"app": "harbor"}},
            "spec": {
                "backoffLimit": 0,
                "template": {
                    "spec": {
                        "restartPolicy": "Never",
                        "serviceAccountName": "harbor-orchestrator",
                        "securityContext": {"fsGroup": 1001},
                        "volumes": volumes,
                        "containers": [
                            {
                                "name": "harbor",
                                "image": _job_image(),
                                "imagePullPolicy": "Always",
                                "command": ["bash", "-c"],
                                "args": [
                                    # Preserve partial results without hiding Harbor's failure.
                                    ("" if before_script is None else (shlex.join(before_script) + " || exit $?; "))
                                    + logged_command
                                    + " export AWS_ACCESS_KEY_ID=\"$STORAGE_ACCESS_KEY\""
                                    + " AWS_SECRET_ACCESS_KEY=\"$STORAGE_SECRET_KEY\""
                                    + " AWS_DEFAULT_REGION=us-east-1"
                                    + " AWS_EC2_METADATA_DISABLED=true"
                                    + " && (uv run --no-sync --no-cache aws --endpoint-url \"$STORAGE_ENDPOINT_URL\""
                                    + " s3api head-bucket --bucket results >/dev/null 2>&1"
                                    + " || uv run --no-sync --no-cache aws --endpoint-url \"$STORAGE_ENDPOINT_URL\""
                                    + " s3 mb s3://results"
                                    # A concurrent job may have created the bucket first.
                                    + " || uv run --no-sync --no-cache aws --endpoint-url \"$STORAGE_ENDPOINT_URL\""
                                    + " s3api head-bucket --bucket results)"
                                    + " && uv run --no-sync --no-cache aws --endpoint-url \"$STORAGE_ENDPOINT_URL\""
                                    + " s3 cp --recursive /app/jobs/ s3://results/"
                                    + " || exit $?; exit \"$harbor_rc\""
                                ],
                                "env": env,
                                "volumeMounts": volume_mounts,
                                "envFrom": [
                                    {"secretRef": {"name": "harbor-storage"}}
                                ],
                            }
                        ],
                    }
                }
            },
        }

    async def _run_oc_command(
        self,
        command: list[str],
        check: bool = True,
        timeout_sec: int | None = None,
        stdin_data: bytes | None = None,
    ) -> tuple[str, str]:
        full_command = ["oc"] + command

        process = await asyncio.create_subprocess_exec(
            *full_command,
            stdin=asyncio.subprocess.PIPE if stdin_data else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )

        try:
            if timeout_sec:
                stdout_bytes, stderr_bytes = await asyncio.wait_for(
                    process.communicate(input=stdin_data), timeout=timeout_sec
                )
            else:
                stdout_bytes, stderr_bytes = await process.communicate(input=stdin_data)
        except (asyncio.TimeoutError, asyncio.CancelledError) as exc:
            process.terminate()
            try:
                stdout_bytes, stderr_bytes = await asyncio.wait_for(
                    process.communicate(), timeout=5
                )
            except asyncio.TimeoutError:
                process.kill()
                stdout_bytes, stderr_bytes = await process.communicate()
            if isinstance(exc, asyncio.CancelledError):
                raise
            raise RuntimeError(f"oc command timed out after {timeout_sec} seconds: {' '.join(full_command)}")

        stdout = stdout_bytes.decode(errors="replace") if stdout_bytes else None
        stderr = stderr_bytes.decode(errors="replace") if stderr_bytes else None
        return_code = process.returncode or 0

        if check and return_code != 0:
            raise RuntimeError(
                f"oc command failed: {' '.join(full_command)}. "
                f"Return code: {return_code}. "
                f"Stdout: {stdout}. "
                f"Stderr: {stderr}."
            )

        return stdout, stderr

    async def _get_job(self) -> dict | None:
        """Return the OpenShift Job resource, or None when it does not exist."""
        try:
            stdout, _ = await self._run_oc_command(
                ["get", f"job/{self._pod_name}", "-o", "json"],
                timeout_sec=30,
            )
        except RuntimeError as exc:
            if "notfound" in str(exc).lower() or "not found" in str(exc).lower():
                return None
            raise
        if not stdout:
            raise RuntimeError(f"oc returned no data for job/{self._pod_name}")
        try:
            return json.loads(stdout)
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"oc returned invalid JSON for job/{self._pod_name}") from exc

    async def request_pause(self, reason: str, wait_seconds: int = 600) -> bool:
        """Cancel trials cooperatively and wait for successful result upload.

        Unlike user cancellation, a preemption must not kill the Harbor process
        or parent pod: the plugin records pending trials and the shell uploads
        them. False means the caller must retain the parent and retry later.
        """
        stdout, _ = await self._run_oc_command(
            ["get", "pod", f"--selector=job-name={self._pod_name}", "-o", "json"],
            timeout_sec=30,
        )
        pods = json.loads(stdout or "{}").get("items", [])
        pod = next((p for p in pods if p.get("status", {}).get("phase") == "Running"), None)
        if pod is None:
            return False
        environment = [
            e for c in pod.get("spec", {}).get("containers", []) for e in c.get("env", [])
        ]
        request_path = next(
            (
                e.get("value")
                for e in environment
                if e.get("name") == "CAB_PAUSE_REQUEST_PATH"
            ),
            None,
        )
        if not request_path:
            raise RuntimeError("Parent pod predates cooperative pause support; retaining it for manual recovery")
        script = (
            "import json, pathlib, datetime; "
            f"path = pathlib.Path({request_path!r}); "
            f"request = {{'reason': {reason!r}, "
            "'requested_at': datetime.datetime.now(datetime.timezone.utc).isoformat()}; "
            "temporary = path.with_suffix('.tmp'); "
            "temporary.write_text(json.dumps(request)); temporary.replace(path)"
        )
        await self._run_oc_command(
            ["exec", pod["metadata"]["name"], "-c", "harbor", "--", "python3", "-c", script],
            timeout_sec=30,
        )
        deadline = asyncio.get_running_loop().time() + wait_seconds
        while True:
            job = await self._get_job()
            conditions = {
                c.get("type") for c in (job or {}).get("status", {}).get("conditions", [])
                if c.get("status") == "True"
            }
            if "Complete" in conditions:
                return True  # The shell reports success only after the S3 upload.
            if "Failed" in conditions or job is None:
                return False
            if asyncio.get_running_loop().time() >= deadline:
                return False
            await asyncio.sleep(2)

    async def _signal_job_pod(self, wait_seconds: int = 60) -> bool | None:
        """Send SIGTERM to the harbor process inside the job pod so it
        can run its own cleanup (stopping task pods via
        OpenshiftEnvironment.stop).

        Waits up to wait_seconds for the pod to exit; the pod's script
        uploads results to object storage after harbor returns, so pausing passes a
        budget large enough to cover that upload before the job is deleted.
        Returns True if the pod reached a terminal phase within the budget,
        False if it was still running when the wait expired (the checkpoint
        upload may then be incomplete), or None if no job pod existed.
        """
        stdout, _ = await self._run_oc_command(
            [
                "get", "pod",
                f"--selector=job-name={self._pod_name}",
                "-o", "jsonpath={.items[0].metadata.name}",
            ],
            check=False,
        )
        pod_name = (stdout or "").strip()
        if not pod_name:
            return

        await self._run_oc_command(
            [
                "exec", pod_name, "--", "sh", "-c",
                "for f in /proc/[0-9]*/cmdline; do "
                "pid=${f#/proc/}; pid=${pid%/cmdline}; "
                "[ \"$pid\" = 1 ] && continue; "
                "[ \"$pid\" = \"$$\" ] && continue; "
                "cmd=$(tr '\\0' ' ' < \"$f\" 2>/dev/null) || continue; "
                "case \"$cmd\" in *'harbor run'*|*'harbor jobs resume'*) "
                "kill -TERM \"$pid\" 2>/dev/null || true;; esac; done",
            ],
            check=False,
        )

        for _ in range(max(1, wait_seconds // 2)):
            result_stdout, _ = await self._run_oc_command(
                [
                    "get", "pod", pod_name,
                    "-o", "jsonpath={.status.phase}",
                ],
                check=False,
            )
            phase = (result_stdout or "").strip()
            if phase in ("Succeeded", "Failed", ""):
                return True
            await asyncio.sleep(2)

        logger.warning(
            f"Job pod {pod_name} still {phase or 'running'} after {wait_seconds}s wait"
        )
        return False

    async def _delete_harbor_pods(self):
        """Delete task pods whose environment identifies this parent Job."""
        stdout, _ = await self._run_oc_command(
            ["get", "pods", "--selector=app=harbor,harbor-session", "-o", "json"],
            timeout_sec=60,
        )
        pods = json.loads(stdout or "{}").get("items", [])
        pod_names = []
        for pod in pods:
            env = [
                item
                for container in pod.get("spec", {}).get("containers", [])
                for item in container.get("env", [])
            ]
            has_parent = any(item.get("name") == "HARBOR_PARENT" for item in env)
            matches_parent = any(
                item.get("name") == "HARBOR_PARENT"
                and item.get("value") == self._pod_name
                for item in env
            )
            labels = pod.get("metadata", {}).get("labels", {})
            matches_legacy_parent = (
                self._clean_legacy_pods
                and not has_parent
                and labels.get("harbor-parent") == self._pod_name
            )
            if matches_parent or matches_legacy_parent:
                pod_names.append(pod["metadata"]["name"])
        if not pod_names:
            return
        await self._run_oc_command(
            ["delete", "pods", *pod_names, "--ignore-not-found"],
            timeout_sec=60,
        )

    async def _delete_job(self):
        """Delete the job and assoicated pods."""
        delete_error = None
        try:
            await self._run_oc_command(
                ["delete", f"job/{self._pod_name}", "--cascade=foreground", "--ignore-not-found"],
                timeout_sec=60,
            )
        except Exception as exc:
            delete_error = exc
        finally:
            await self._delete_harbor_pods()

        if delete_error:
            raise delete_error

    async def _wait_for_job_pod_ready(self, timeout_sec: int = 300) -> None:
        """Wait for the job pod to be ready."""
        for elapsed in range(timeout_sec):
            stdout, _ = await self._run_oc_command(
                [
                    "get",
                    "pod",
                    f"--selector=job-name={self._pod_name}",
                    "-o",
                    "json",
                ],
                check=False,
            )
            if not stdout:
                if elapsed % 10 == 0:
                    print(
                        f"No pods found for job {self._pod_name} ({elapsed}s elapsed)"
                    )
                await asyncio.sleep(1)
                continue

            pods = json.loads(stdout).get("items", [])
            if not pods:
                await asyncio.sleep(1)
                continue

            pod = pods[0]
            phase = pod.get("status", {}).get("phase", "")

            if phase == "Running":
                container_statuses = pod.get("status", {}).get(
                    "containerStatuses", []
                )
                if container_statuses and all(
                    cs.get("ready") for cs in container_statuses
                ):
                    return

            elif phase == "Succeeded":
                return

            elif phase in ("Failed", "Unknown", "Error"):
                reason = pod.get("status", {}).get("reason", "")
                message = pod.get("status", {}).get("message", "")
                raise RuntimeError(
                    f"Job pod for {self._pod_name} entered terminal phase "
                    f"'{phase}': reason={reason}, message={message}"
                )

            elif phase == "Pending":
                for cs in pod.get("status", {}).get("containerStatuses", []):
                    waiting = cs.get("state", {}).get("waiting", {})
                    waiting_reason = waiting.get("reason", "")
                    if waiting_reason in ("ImagePullBackOff", "ErrImagePull"):
                        raise RuntimeError(
                            f"Failed to pull image for job {self._pod_name}: "
                            f"{waiting.get('message', waiting_reason)}"
                        )

            if elapsed % 10 == 0:
                print(
                    f"Job pod status: {phase} ({elapsed}s elapsed)"
                )

            await asyncio.sleep(1)

        raise RuntimeError(
            f"Job pod for {self._pod_name} not ready after {timeout_sec} seconds"
        )

    async def _wait_for_job_terminal(self) -> None:
        """Wait until the Job completes or fails before releasing its Secret."""
        while True:
            try:
                job = await self._get_job()
            except RuntimeError:
                await asyncio.sleep(5)
                continue
            conditions = {
                condition.get("type")
                for condition in (job or {}).get("status", {}).get("conditions", [])
                if condition.get("status") == "True"
            }
            if job is None or conditions.intersection({"Complete", "Failed"}):
                return
            await asyncio.sleep(5)

    async def prepare_github_dataset(self, source: GitHubDataset, token: SecretStr | None) -> str:
        """Pass credentials over exec stdin, never through pod specs or argv."""
        stdout, _ = await self._run_oc_command(
            [
                "get",
                "pod",
                f"--selector=job-name={self._pod_name}",
                "-o",
                "jsonpath={.items[0].metadata.name}",
            ]
        )
        pod_name = (stdout or "").strip()
        if not pod_name:
            raise RuntimeError(f"No pod found for job {self._pod_name}")

        payload = source.model_dump()
        payload["token"] = token.get_secret_value() if token else ""
        try:
            stdout, _ = await self._run_oc_command(
                ["exec", "-i", pod_name, "--", "uv", "run", "--no-sync", "--no-cache",
                 "python", "-m", "coding_agent_bench.github_datasets"],
                stdin_data=json.dumps(payload).encode(),
                timeout_sec=600,
                check=False,
            )
            result = json.loads(stdout or "{}")
            commit = result.get("commit")
            if commit:
                # Validate untrusted subprocess output before storing or logging.
                validated = GitHubDataset.model_validate({**source.model_dump(), "commit": commit})
                if source.commit and source.commit != validated.commit:
                    raise ValueError("Commit mismatch")
                return validated.commit
            error = result.get("error")
            if not isinstance(error, str):
                error = None
        except Exception:
            raise RuntimeError("GitHub dataset preparation failed or timed out") from None
        finally:
            payload.clear()
            token = None
        messages = {
            "github_fetch_failed": "Could not download GitHub dataset; check repository/ref and provide a fresh token for private repos",
            "invalid_dataset_archive": "GitHub dataset archive is invalid, exceeds size limits, or the selected directory contains no valid Harbor tasks",
        }
        raise RuntimeError(messages.get(error, "GitHub dataset preparation failed"))

    async def release_github_dataset(self) -> None:
        """Release the waiting pod only after the resolved commit is persisted."""
        stdout, _ = await self._run_oc_command(
            ["get", "pod", f"--selector=job-name={self._pod_name}",
             "-o", "jsonpath={.items[0].metadata.name}"]
        )
        await self._run_oc_command(
            ["exec", (stdout or "").strip(), "--", "sh", "-c",
             f"test -f {shlex.quote(str(DATASET_ROOT / 'prepared'))}"
             f" && touch {shlex.quote(str(DATASET_ROOT / 'ready'))}"],
            timeout_sec=30,
        )

    async def run_async(
        self,
        command: list[str],
        before_script: list[str] = None,
        model_api_key_secret: str | None = None,
        provider_policy_sha256: str | None = None,
    ):
        job_spec = self._job_spec(
            command, before_script,
            model_api_key_secret=model_api_key_secret,
            provider_policy_sha256=provider_policy_sha256,
        )
        job_json = json.dumps(job_spec)

        try:
            await self._run_oc_command(
                ["apply", "-f", "-"],
                stdin_data=job_json.encode(),
            )
            if model_api_key_secret:
                await self.attach_model_api_key_secret()

            await self._wait_for_job_pod_ready()
            if model_api_key_secret:
                try:
                    await self._wait_for_job_terminal()
                finally:
                    await self.delete_model_api_key_secret()
        except (asyncio.CancelledError, KeyboardInterrupt):
            await self._signal_job_pod()
            await self._delete_job()
            raise
        except BaseException:
            await self._delete_job()
            raise

    def run(
        self,
        command: list[str],
        before_script: list[str] = None,
        model_api_key_secret: str | None = None,
        provider_policy_sha256: str | None = None,
    ):
        return asyncio.run(
            self.run_async(
                command,
                before_script,
                model_api_key_secret=model_api_key_secret,
                provider_policy_sha256=provider_policy_sha256,
            )
        )

    async def _cleanup_async(self):
        await self._signal_job_pod()
        await self._delete_job()

    def cleanup(self):
        asyncio.run(self._cleanup_async())
