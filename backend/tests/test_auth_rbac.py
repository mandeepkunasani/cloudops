from app import ratelimit
from app.config import get_settings


def test_login_and_me(client, admin):
    r = client.get("/api/auth/me", headers=admin)
    assert r.status_code == 200
    body = r.json()
    assert body["is_super_admin"] is True
    assert body["workspaces"][0]["slug"] == "demo"


def test_bad_password_rejected(client):
    r = client.post("/api/auth/login", json={"email": "admin@cloudops.local", "password": "wrong"})
    assert r.status_code == 401


def test_missing_and_invalid_token(client):
    assert client.get("/api/applications").status_code == 401
    assert client.get("/api/applications", headers={"Authorization": "Bearer nope"}).status_code == 401


def test_login_rate_limit(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "login_rate_limit_per_minute", 3)
    ratelimit.reset_memory()
    codes = [client.post("/api/auth/login", json={"email": "x@y.io", "password": "bad"}).status_code for _ in range(5)]
    assert codes[:3] == [401, 401, 401]
    assert 429 in codes[3:]


def test_viewer_cannot_register_application(client, viewer):
    r = client.post("/api/applications", json={"name": "svc-a"}, headers=viewer)
    assert r.status_code == 403


def test_developer_reads_apps_but_cannot_write(client, dev):
    assert client.get("/api/applications", headers=dev).status_code == 200
    assert client.post("/api/applications", json={"name": "svc-b"}, headers=dev).status_code == 403


def test_viewer_cannot_read_logs_or_deployments(client, viewer):
    assert client.post("/api/logs/query", json={}, headers=viewer).status_code == 403
    assert client.get("/api/deployments", headers=viewer).status_code == 403
    assert client.get("/api/monitoring/status", headers=viewer).status_code == 200


def test_only_super_admin_manages_team(client, admin, devops):
    payload = {"email": "new@cloudops.local", "full_name": "New", "password": "NewUser@12345", "role": "developer"}
    assert client.post("/api/team", json=payload, headers=devops).status_code == 403
    assert client.post("/api/team", json=payload, headers=admin).status_code == 201
    weak = {**payload, "email": "weak@cloudops.local", "password": "short"}
    assert client.post("/api/team", json=weak, headers=admin).status_code == 422


def test_workspace_isolation(client, admin, devops):
    ws = client.post("/api/workspaces", json={"name": "Other", "slug": "other"}, headers=admin).json()["id"]
    other = {**admin, "X-Workspace-ID": str(ws)}
    app_id = client.post("/api/applications", json={"name": "secret-svc"}, headers=other).json()["id"]
    # devops is not a member of 'other'
    assert client.get("/api/applications", headers={**devops, "X-Workspace-ID": str(ws)}).status_code == 403
    # and cannot reach the object through their own workspace either
    assert client.get(f"/api/applications/{app_id}", headers=devops).status_code == 404


def test_audit_log_records_actions_and_redacts(client, admin):
    client.put("/api/settings/secrets/github_token", json={"value": "ghp_supersecretvalue"}, headers=admin)
    rows = client.get("/api/audit", headers=admin).json()
    assert any(r["action"] == "settings.secret_set" for r in rows)
    assert "ghp_supersecretvalue" not in str(rows)
    settings = client.get("/api/settings", headers=admin).json()
    assert "ghp_supersecretvalue" not in str(settings)
    assert settings["integrations"]["github_token_stored"] is True
