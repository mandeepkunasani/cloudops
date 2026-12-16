import json
import os
import sys
import tempfile
from pathlib import Path

_tmp = tempfile.mkdtemp(prefix="cloudops-test-")
os.environ.setdefault("DATABASE_URL", f"sqlite:///{_tmp}/test.db")
os.environ["ENABLE_BACKGROUND_JOBS"] = "false"
os.environ["REDIS_URL"] = ""
os.environ["PROMETHEUS_URL"] = "http://prometheus.test"
os.environ["LOKI_URL"] = "http://loki.test"
os.environ["GITHUB_WEBHOOK_SECRET"] = "whsec-test"
os.environ["JWT_SECRET"] = "test-secret"
os.environ["TERRAFORM_WORKDIR"] = f"{_tmp}/tf"
os.environ["RATE_LIMIT_PER_MINUTE"] = "100000"
os.environ["LOGIN_RATE_LIMIT_PER_MINUTE"] = "1000"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import httpx  # noqa: E402
import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import ratelimit, seed  # noqa: E402
from app.db import Base, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.services import observability  # noqa: E402


class FakeBackends:
    """Programmable stand-in for Prometheus, Loki and the GitHub API."""

    def __init__(self):
        self.prom: dict[str, float | None] = {}
        self.prom_default: float | None = None
        self.github_runs: list[dict] = []
        self.dispatches: list[dict] = []
        self.jobs: dict[int, list[dict]] = {}
        self.job_logs: dict[int, str] = {}
        self.loki_lines: list[tuple[str, str]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        host, path = request.url.host, request.url.path
        if host == "prometheus.test":
            if path == "/api/v1/query":
                q = request.url.params["query"]
                val = next((v for k, v in self.prom.items() if k in q), self.prom_default)
                result = [] if val is None else [{"metric": {"name": "demo-app", "job": "demo-app"}, "value": [1700000000, str(val)]}]
                return httpx.Response(200, json={"status": "success", "data": {"resultType": "vector", "result": result}})
            if path == "/api/v1/query_range":
                return httpx.Response(200, json={"status": "success", "data": {"result": [
                    {"metric": {}, "values": [[1700000000, "1"], [1700000060, "2"]]}]}})
            if path == "/api/v1/targets":
                return httpx.Response(200, json={"status": "success", "data": {"activeTargets": [
                    {"labels": {"job": "demo-app", "instance": "demo-app:8000"}, "health": "up"}]}})
        if host == "loki.test":
            return httpx.Response(200, json={"data": {"result": [
                {"stream": {"job": "demo"}, "values": [[str(1700000000000000000 + i), line] for i, (_, line) in enumerate(self.loki_lines)]}]}})
        if host == "api.github.com":
            if request.method == "POST" and path.endswith("/dispatches"):
                body = json.loads(request.content)
                self.dispatches.append(body)
                return httpx.Response(204)
            if path.endswith("/runs") and "/workflows/" in path:
                return httpx.Response(200, json={"workflow_runs": self.github_runs})
            if "/actions/runs/" in path and path.endswith("/jobs"):
                run_id = int(path.split("/")[-2])
                return httpx.Response(200, json={"jobs": self.jobs.get(run_id, [])})
            if "/actions/runs/" in path:
                run_id = int(path.split("/")[-1])
                run = next(r for r in self.github_runs if r["id"] == run_id)
                return httpx.Response(200, json=run)
            if "/actions/jobs/" in path and path.endswith("/logs"):
                return httpx.Response(200, text=self.job_logs.get(int(path.split("/")[-2]), ""))
        return httpx.Response(404, json={"error": f"unmocked {host}{path}"})


@pytest.fixture()
def fake():
    f = FakeBackends()
    observability.DEFAULT_TRANSPORT = httpx.MockTransport(f.handler)
    yield f
    observability.DEFAULT_TRANSPORT = None


@pytest.fixture(autouse=True)
def fresh_db():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    seed.run()
    ratelimit.reset_memory()
    yield


@pytest.fixture()
def client():
    return TestClient(app)


PASSWORDS = {
    "admin@cloudops.local": "Admin@12345", "devops@cloudops.local": "Devops@12345",
    "dev@cloudops.local": "Developer@12345", "viewer@cloudops.local": "Viewer@12345",
}


def login(client, email: str) -> dict:
    r = client.post("/api/auth/login", json={"email": email, "password": PASSWORDS[email]})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture()
def admin(client):
    return login(client, "admin@cloudops.local")


@pytest.fixture()
def devops(client):
    return login(client, "devops@cloudops.local")


@pytest.fixture()
def dev(client):
    return login(client, "dev@cloudops.local")


@pytest.fixture()
def viewer(client):
    return login(client, "viewer@cloudops.local")
