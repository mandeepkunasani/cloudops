"""GitHub Actions integration. CloudOps never marks a deployment successful on its own:
status comes only from the GitHub Actions run (via webhook or API sync)."""
import re

import httpx

from ..config import get_settings
from . import observability
from .observability import BackendError, NotConfigured


class GitHubClient:
    def __init__(self, token: str | None, transport: httpx.BaseTransport | None = None):
        self.token = token
        self.base = get_settings().github_api_url.rstrip("/")
        self._transport = transport or observability.DEFAULT_TRANSPORT

    def _client(self) -> httpx.Client:
        if not self.token:
            raise NotConfigured("No GitHub token stored for this workspace (Settings → Integrations)")
        return httpx.Client(base_url=self.base, timeout=20, follow_redirects=True, transport=self._transport,
                            headers={"Authorization": f"Bearer {self.token}", "Accept": "application/vnd.github+json",
                                     "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "CloudOps"})

    def _req(self, method: str, path: str, **kw) -> httpx.Response:
        try:
            with self._client() as c:
                r = c.request(method, path, **kw)
        except httpx.HTTPError as e:
            raise BackendError(f"GitHub unreachable: {e}") from e
        if r.status_code >= 400:
            raise BackendError(f"GitHub API {r.status_code}: {r.text[:300]}")
        return r

    def repo(self, full_name: str) -> dict:
        return self._req("GET", f"/repos/{full_name}").json()

    def dispatch_workflow(self, full_name: str, workflow_file: str, ref: str, inputs: dict) -> None:
        self._req("POST", f"/repos/{full_name}/actions/workflows/{workflow_file}/dispatches", json={"ref": ref, "inputs": inputs})

    def find_run_by_token(self, full_name: str, workflow_file: str, token: str) -> dict | None:
        r = self._req("GET", f"/repos/{full_name}/actions/workflows/{workflow_file}/runs",
                      params={"event": "workflow_dispatch", "per_page": 30}).json()
        for run in r.get("workflow_runs", []):
            title = (run.get("display_title") or "") + " " + (run.get("name") or "")
            if token in title:
                return run
        return None

    def get_run(self, full_name: str, run_id: int) -> dict:
        return self._req("GET", f"/repos/{full_name}/actions/runs/{run_id}").json()

    def run_jobs(self, full_name: str, run_id: int) -> list[dict]:
        return self._req("GET", f"/repos/{full_name}/actions/runs/{run_id}/jobs").json().get("jobs", [])

    def job_log(self, full_name: str, job_id: int) -> str:
        return self._req("GET", f"/repos/{full_name}/actions/jobs/{job_id}/logs").text

    def list_runs(self, full_name: str, per_page: int = 20) -> list[dict]:
        return self._req("GET", f"/repos/{full_name}/actions/runs", params={"per_page": per_page}).json().get("workflow_runs", [])


def map_run_status(run: dict) -> str:
    status = run.get("status")
    conclusion = run.get("conclusion")
    if status == "completed":
        if conclusion == "success":
            return "success"
        if conclusion in ("cancelled", "skipped"):
            return "cancelled"
        return "failure"
    if status == "in_progress":
        return "in_progress"
    return "queued"


DIAGNOSIS_PATTERNS: list[tuple[str, str, str]] = [
    (r"ImagePullBackOff|ErrImagePull|manifest unknown|pull access denied", "image_pull",
     "Container image could not be pulled. Check the image tag exists and registry credentials (imagePullSecrets)."),
    (r"CrashLoopBackOff|Back-off restarting failed container", "crash_loop",
     "The new pods start and crash. Inspect pod logs for the startup error and recent config changes."),
    (r"OOMKilled|out of memory|JavaScript heap out of memory", "oom",
     "Process ran out of memory. Raise memory limits or fix the memory regression."),
    (r"progress deadline exceeded|timed out waiting for the condition|deadline exceeded", "rollout_timeout",
     "Rollout did not become ready in time. Check readiness probes and pod events."),
    (r"(\d+) failed|FAILED tests?|AssertionError|Tests failed", "tests",
     "Test step failed. Fix failing tests before redeploying."),
    (r"npm ERR!|ModuleNotFoundError|Could not resolve dependencies|No matching distribution", "dependencies",
     "Dependency installation failed. Check lockfiles and package versions."),
    (r"denied: |403 Forbidden|Resource not accessible by integration|permission denied|Unauthorized", "permissions",
     "A credential or permission is missing (registry, cluster or GitHub token scopes)."),
    (r"error: the server doesn't have a resource type|Unable to connect to the server|connection refused", "cluster_access",
     "The workflow could not reach the Kubernetes API. Check the KUBECONFIG secret and network access."),
    (r"Dockerfile|failed to solve|COPY failed", "docker_build", "Docker build failed. See the build step log."),
]


def diagnose(jobs: list[dict], logs: dict[int, str]) -> dict:
    """Evidence-based diagnosis: every finding cites the step and log lines it came from."""
    failed_steps = []
    for j in jobs:
        for s in j.get("steps", []) or []:
            if s.get("conclusion") == "failure":
                failed_steps.append({"job": j.get("name"), "step": s.get("name"), "number": s.get("number")})
    findings = []
    for job_id, text in logs.items():
        lines = text.splitlines()
        for pattern, category, advice in DIAGNOSIS_PATTERNS:
            rx = re.compile(pattern, re.IGNORECASE)
            hits = [ln.strip()[:300] for ln in lines if rx.search(ln)]
            if hits:
                findings.append({"category": category, "advice": advice, "job_id": job_id, "evidence": hits[:5]})
    errors = []
    for job_id, text in logs.items():
        errors += [ln.strip()[:300] for ln in text.splitlines() if "##[error]" in ln or ln.strip().lower().startswith("error")][:10]
    return {
        "failed_steps": failed_steps,
        "findings": findings,
        "error_lines": errors[:20],
        "summary": (findings[0]["advice"] if findings else
                    ("Failed step: " + failed_steps[0]["step"] if failed_steps else "No failure evidence found in available logs.")),
    }
