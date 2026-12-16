import hashlib
import hmac
import json

from tests.conftest import login


def _setup_app(client, admin, fake):
    client.put("/api/settings/secrets/github_token", json={"value": "ghp_testtoken123"}, headers=admin)
    r = client.post("/api/applications", headers=admin, json={
        "name": "web", "repo_full_name": "acme/web", "workflow_file": "deploy.yml", "k8s_namespace": "demo"})
    assert r.status_code == 201, r.text
    app = r.json()
    envs = {e["name"]: e["id"] for e in app["environments"]}
    return app, envs


def _run(run_id, token, status="completed", conclusion="success"):
    return {"id": run_id, "run_number": 7, "name": "Deploy", "display_title": f"CloudOps deploy web v1 [{token}]",
            "status": status, "conclusion": conclusion, "head_sha": "abc1234def", "html_url": f"https://github.com/acme/web/actions/runs/{run_id}",
            "run_started_at": "2026-01-01T10:00:00Z", "updated_at": "2026-01-01T10:03:00Z"}


def test_register_application_creates_environments(client, admin, fake):
    app, envs = _setup_app(client, admin, fake)
    assert set(envs) == {"development", "staging", "production"}
    prod = next(e for e in app["environments"] if e["name"] == "production")
    assert prod["requires_approval"] is True


def test_application_validation(client, admin):
    assert client.post("/api/applications", json={"name": "Bad Name!"}, headers=admin).status_code == 422
    assert client.post("/api/applications", json={"name": "ok-name", "repo_full_name": "not a repo"}, headers=admin).status_code == 422


def test_deploy_dispatches_and_status_only_from_github(client, admin, dev, fake):
    app, envs = _setup_app(client, admin, fake)
    d = client.post("/api/deployments", headers=dev, json={"application_id": app["id"], "environment_id": envs["staging"], "version": "v1.2.0"}).json()
    assert d["status"] == "dispatched"  # NOT success: we have no confirmation yet
    assert fake.dispatches[0]["inputs"]["version"] == "v1.2.0"
    token = fake.dispatches[0]["inputs"]["cloudops_token"]

    # Sync before GitHub has a run -> stays dispatched
    assert client.post(f"/api/deployments/{d['id']}/sync", headers=dev).json()["status"] == "dispatched"

    fake.github_runs = [_run(555, token, status="in_progress", conclusion=None)]
    assert client.post(f"/api/deployments/{d['id']}/sync", headers=dev).json()["status"] == "in_progress"

    fake.github_runs = [_run(555, token)]
    out = client.post(f"/api/deployments/{d['id']}/sync", headers=dev).json()
    assert out["status"] == "success" and out["github_run_id"] == 555 and out["commit_sha"] == "abc1234def"
    app_after = client.get(f"/api/applications/{app['id']}", headers=admin).json()
    assert next(e for e in app_after["environments"] if e["name"] == "staging")["current_version"] == "v1.2.0"


def test_dispatch_failure_is_reported_honestly(client, admin, fake):
    r = client.post("/api/applications", headers=admin, json={"name": "norepo"})
    envs = {e["name"]: e["id"] for e in r.json()["environments"]}
    d = client.post("/api/deployments", headers=admin, json={"application_id": r.json()["id"], "environment_id": envs["development"], "version": "main"}).json()
    assert d["status"] == "dispatch_failed"


def test_production_requires_approval_and_four_eyes(client, admin, devops, fake):
    app, envs = _setup_app(client, admin, fake)
    d = client.post("/api/deployments", headers=devops, json={"application_id": app["id"], "environment_id": envs["production"], "version": "v2"}).json()
    assert d["status"] == "pending_approval" and fake.dispatches == []
    # requester cannot self-approve
    assert client.post(f"/api/deployments/{d['id']}/approve", json={}, headers=devops).status_code == 403
    dev = login(client, "dev@cloudops.local")
    assert client.post(f"/api/deployments/{d['id']}/approve", json={}, headers=dev).status_code == 403  # role lacks approve
    ok = client.post(f"/api/deployments/{d['id']}/approve", json={"comment": "lgtm"}, headers=admin)
    assert ok.status_code == 200 and ok.json()["status"] == "dispatched"
    assert len(fake.dispatches) == 1


def test_reject(client, admin, devops, fake):
    app, envs = _setup_app(client, admin, fake)
    d = client.post("/api/deployments", headers=devops, json={"application_id": app["id"], "environment_id": envs["production"], "version": "v3"}).json()
    r = client.post(f"/api/deployments/{d['id']}/reject", json={"comment": "freeze"}, headers=admin)
    assert r.json()["status"] == "rejected"


def test_failed_deployment_diagnosis_and_rollback(client, admin, fake):
    app, envs = _setup_app(client, admin, fake)
    body = {"application_id": app["id"], "environment_id": envs["staging"]}
    d1 = client.post("/api/deployments", headers=admin, json={**body, "version": "v1"}).json()
    fake.github_runs = [_run(100, fake.dispatches[0]["inputs"]["cloudops_token"])]
    assert client.post(f"/api/deployments/{d1['id']}/sync", headers=admin).json()["status"] == "success"

    d2 = client.post("/api/deployments", headers=admin, json={**body, "version": "v2"}).json()
    tok2 = fake.dispatches[1]["inputs"]["cloudops_token"]
    fake.github_runs.append(_run(200, tok2, conclusion="failure"))
    fake.jobs[200] = [{"id": 9, "name": "deploy", "conclusion": "failure", "status": "completed",
                       "steps": [{"name": "kubectl rollout status", "number": 5, "conclusion": "failure", "status": "completed"}]}]
    fake.job_logs[9] = "pulling image\nWarning  Failed  ErrImagePull: manifest unknown\n##[error]Process completed with exit code 1."
    out = client.post(f"/api/deployments/{d2['id']}/sync", headers=admin).json()
    assert out["status"] == "failure"
    assert out["diagnosis"]["findings"][0]["category"] == "image_pull"
    assert out["diagnosis"]["failed_steps"][0]["step"] == "kubectl rollout status"

    logs = client.get(f"/api/deployments/{d2['id']}/logs", headers=admin).json()
    assert "ErrImagePull" in logs["jobs"][0]["log"]

    rb = client.post(f"/api/deployments/{d2['id']}/rollback", headers=admin)
    assert rb.status_code == 201
    assert rb.json()["version"] == "v1" and rb.json()["is_rollback"] is True


def _sig(body: bytes) -> str:
    return "sha256=" + hmac.new(b"whsec-test", body, hashlib.sha256).hexdigest()


def test_github_webhook_signature_verification(client, admin, fake):
    app, envs = _setup_app(client, admin, fake)
    d = client.post("/api/deployments", headers=admin, json={"application_id": app["id"], "environment_id": envs["development"], "version": "v9"}).json()
    token = fake.dispatches[0]["inputs"]["cloudops_token"]
    payload = json.dumps({"action": "completed", "workflow_run": _run(777, token)}).encode()

    bad = client.post("/api/webhooks/github", content=payload, headers={"X-GitHub-Event": "workflow_run", "X-Hub-Signature-256": "sha256=deadbeef"})
    assert bad.status_code == 401
    missing = client.post("/api/webhooks/github", content=payload, headers={"X-GitHub-Event": "workflow_run"})
    assert missing.status_code == 401
    assert client.get(f"/api/deployments/{d['id']}", headers=admin).json()["status"] == "dispatched"

    good = client.post("/api/webhooks/github", content=payload, headers={"X-GitHub-Event": "workflow_run", "X-Hub-Signature-256": _sig(payload)})
    assert good.status_code == 200 and good.json()["matched"] is True
    assert client.get(f"/api/deployments/{d['id']}", headers=admin).json()["status"] == "success"
