import os
import stat
import textwrap
from types import SimpleNamespace as NS

import pytest

from app.config import get_settings
from app.routers import kubernetes as k8s_router
from app.services import terraform as tf
from app.services.k8s import KubeService, parse_cpu, parse_mem
from app.main import app


# ---------------- inventory ----------------
def test_resource_registration_and_listing(client, devops, viewer):
    r = client.post("/api/inventory", headers=devops, json={"kind": "database", "name": "orders-db",
                    "external_id": "postgres://orders-db:5432", "health": "healthy", "project": "storefront"})
    assert r.status_code == 201
    rows = client.get("/api/inventory?kind=database", headers=viewer).json()
    assert rows[0]["name"] == "orders-db" and rows[0]["last_updated"]
    assert client.post("/api/inventory", headers=viewer, json={"kind": "database", "name": "x", "external_id": "y"}).status_code == 403
    assert client.post("/api/inventory", headers=devops, json={"kind": "pod", "name": "x", "external_id": "y"}).status_code == 422


def test_docker_inventory_sync_from_cadvisor(client, devops, fake):
    fake.prom_default = 1700000000  # container_last_seen == scrape time -> fresh
    r = client.post("/api/inventory/sync/docker", headers=devops)
    assert r.status_code == 200 and r.json()["synced"] == 1
    rows = client.get("/api/inventory?kind=container", headers=devops).json()
    assert rows[0]["provider"] == "docker" and rows[0]["health"] == "healthy"


def test_kubernetes_not_configured_is_explicit(client, devops):
    r = client.get("/api/kubernetes/overview", headers=devops)
    assert r.status_code == 503
    assert r.json()["detail"]["error"] == "not_configured"


# ---------------- kubernetes (fake API objects) ----------------
def _pod(name, phase="Running", ready=True, restarts=0, waiting=None):
    cs = NS(ready=ready, restart_count=restarts, state=NS(waiting=NS(reason=waiting) if waiting else None))
    return NS(metadata=NS(namespace="demo", name=name, labels={"app": "demo"}, creation_timestamp=None),
              status=NS(phase=phase, container_statuses=[cs], pod_ip="10.0.0.1"),
              spec=NS(node_name="kind-control-plane", containers=[NS(name="c", image="demo:1", resources=None)]))


class FakeCore:
    def list_namespaced_pod(self, ns):
        return NS(items=[_pod("ok"), _pod("crash", ready=False, restarts=12, waiting="CrashLoopBackOff")])


class FakeApps:
    def __init__(self):
        self.scaled = None
        self.patched = None

    def patch_namespaced_deployment_scale(self, name, ns, body):
        self.scaled = (ns, name, body)

    def patch_namespaced_deployment(self, name, ns, body):
        self.patched = (ns, name, body)


@pytest.fixture()
def fake_kube():
    apps = FakeApps()
    svc = KubeService(api_client=object())
    svc.core = lambda: FakeCore()
    svc.apps = lambda: apps
    app.dependency_overrides[k8s_router.kube] = lambda: svc
    yield svc, apps
    app.dependency_overrides.clear()


def test_pod_health_and_restart_counts(client, dev, fake_kube):
    pods = client.get("/api/kubernetes/pods?namespace=demo", headers=dev).json()
    by = {p["name"]: p for p in pods}
    assert by["ok"]["health"] == "healthy"
    assert by["crash"]["health"] == "unhealthy" and by["crash"]["restarts"] == 12
    assert by["crash"]["waiting_reasons"] == ["CrashLoopBackOff"]


def test_scale_requires_confirmation_and_permission(client, devops, dev, fake_kube):
    _, apps = fake_kube
    body = {"namespace": "demo", "name": "demo-app", "replicas": 3, "confirm": "wrong"}
    assert client.post("/api/kubernetes/scale", json=body, headers=devops).status_code == 400
    assert client.post("/api/kubernetes/scale", json={**body, "confirm": "demo-app"}, headers=dev).status_code == 403
    assert client.post("/api/kubernetes/scale", json={**body, "confirm": "demo-app", "replicas": 0}, headers=devops).status_code == 403
    r = client.post("/api/kubernetes/scale", json={**body, "confirm": "demo-app"}, headers=devops)
    assert r.status_code == 200 and apps.scaled == ("demo", "demo-app", {"spec": {"replicas": 3}})


def test_safe_restart_is_rolling_annotation(client, devops, fake_kube):
    _, apps = fake_kube
    r = client.post("/api/kubernetes/restart", json={"namespace": "demo", "name": "demo-app", "confirm": "demo-app"}, headers=devops)
    assert r.status_code == 200
    ann = apps.patched[2]["spec"]["template"]["metadata"]["annotations"]
    assert "kubectl.kubernetes.io/restartedAt" in ann


def test_namespace_allowlist(monkeypatch):
    monkeypatch.setattr(get_settings(), "kube_allowed_namespaces", "demo")
    svc = KubeService(api_client=object())
    with pytest.raises(PermissionError):
        svc.scale("kube-system", "coredns", 1)


def test_quantity_parsing():
    assert parse_cpu("250m") == 0.25 and parse_cpu("1500000n") == 0.0015
    assert parse_mem("128Mi") == 128 * 1024 * 1024


# ---------------- monitoring ingestion, alerts, incidents ----------------
def test_monitoring_overview_reports_values_and_source(client, viewer, fake):
    fake.prom = {"node_cpu_seconds_total": 42.5}
    body = client.get("/api/monitoring/overview", headers=viewer).json()
    assert body["source"] == "prometheus" and body["fetched_at"]
    assert body["data"]["cpu_percent"]["value"] == 42.5
    assert body["data"]["memory_percent"]["value"] is None  # no data is shown as no data


def test_alert_rule_creates_alert_and_incident_then_resolves(client, devops, fake):
    rules = client.get("/api/alert-rules", headers=devops).json()
    cpu = next(r for r in rules if r["rule_type"] == "high_cpu")
    fake.prom = {"node_cpu_seconds_total": 97.0}
    res = client.post(f"/api/alert-rules/{cpu['id']}/evaluate", headers=devops).json()
    assert res["firing"] is True
    alerts = client.get("/api/alerts?status=firing", headers=devops).json()
    assert len(alerts) == 1 and alerts[0]["value"] == 97.0
    incidents = client.get("/api/incidents", headers=devops).json()
    assert incidents[0]["title"] == "High CPU usage" and incidents[0]["severity"] == "sev2"
    # re-evaluation while still firing does not duplicate
    client.post(f"/api/alert-rules/{cpu['id']}/evaluate", headers=devops)
    assert len(client.get("/api/alerts", headers=devops).json()) == 1
    fake.prom = {"node_cpu_seconds_total": 20.0}
    client.post(f"/api/alert-rules/{cpu['id']}/evaluate", headers=devops)
    assert client.get("/api/alerts", headers=devops).json()[0]["status"] == "resolved"


def test_service_down_and_error_rate_rules(client, devops, fake):
    rules = {r["rule_type"]: r for r in client.get("/api/alert-rules", headers=devops).json()}
    fake.prom = {"up{": 0.0, 'status=~"5.."': 12.0}
    assert client.post(f"/api/alert-rules/{rules['service_down']['id']}/evaluate", headers=devops).json()["firing"] is True
    assert client.post(f"/api/alert-rules/{rules['error_rate']['id']}/evaluate", headers=devops).json()["firing"] is True
    sev = {a["title"]: a["severity"] for a in client.get("/api/alerts", headers=devops).json()}
    assert sev["Service down (demo-app)"] == "sev1"


def test_alertmanager_ingestion_requires_token(client, admin):
    token = client.post("/api/settings/secrets/alert_ingest_token/rotate", headers=admin).json()["token"]
    payload = {"alerts": [{"status": "firing", "labels": {"alertname": "MemoryPressure", "severity": "critical"},
                           "annotations": {"summary": "Memory pressure on node"}, "fingerprint": "fp1"}]}
    assert client.post("/api/webhooks/alertmanager/demo", json=payload).status_code == 401
    assert client.post("/api/webhooks/alertmanager/demo", json=payload, headers={"Authorization": "Bearer bad"}).status_code == 401
    r = client.post("/api/webhooks/alertmanager/demo", json=payload, headers={"Authorization": f"Bearer {token}"})
    assert r.json()["processed"] == 1
    a = client.get("/api/alerts", headers=admin).json()[0]
    assert a["severity"] == "sev1" and a["source"] == "alertmanager" and a["incident_id"]


def test_incident_lifecycle(client, devops, dev, viewer):
    i = client.post("/api/incidents", headers=dev, json={"title": "Checkout 500s", "severity": "sev2", "service": "demo-app"}).json()
    assert client.post("/api/incidents", headers=viewer, json={"title": "x x x", "severity": "sev2"}).status_code == 403
    assert client.post(f"/api/incidents/{i['id']}/acknowledge", headers=devops).json()["status"] == "acknowledged"
    assert client.post(f"/api/incidents/{i['id']}/acknowledge", headers=devops).status_code == 409
    team = {m["email"]: m["user_id"] for m in client.get("/api/team", headers=devops).json()}
    assert client.post(f"/api/incidents/{i['id']}/assign", headers=devops, json={"user_id": team["viewer@cloudops.local"]}).status_code == 422
    assert client.post(f"/api/incidents/{i['id']}/assign", headers=devops, json={"user_id": team["dev@cloudops.local"]}).json()["assignee"]["email"] == "dev@cloudops.local"
    client.post(f"/api/incidents/{i['id']}/notes", headers=dev, json={"message": "Error spike started after v2 rollout"})
    assert client.post(f"/api/incidents/{i['id']}/status", headers=dev, json={"status": "investigating"}).json()["status"] == "investigating"
    assert client.post(f"/api/incidents/{i['id']}/status", headers=dev, json={"status": "open"}).status_code == 409
    r = client.post(f"/api/incidents/{i['id']}/resolve", headers=dev, json={"resolution": "Rolled back to v1", "root_cause": "Bad config"}).json()
    assert r["status"] == "resolved" and r["time_to_resolve_minutes"] is not None
    client.patch(f"/api/incidents/{i['id']}", headers=dev, json={"action_items": ["Add config validation to CI"]})
    report = client.get(f"/api/incidents/{i['id']}/report", headers=viewer).text
    assert "Rolled back to v1" in report and "Add config validation to CI" in report and "Error spike" in report


def test_logs_query_via_loki(client, dev, fake):
    fake.loki_lines = [("t", '{"level":"error","msg":"boom"}')]
    body = client.post("/api/logs/query", headers=dev, json={"query": '{job="demo"}', "contains": "boom"}).json()
    assert body["source"] == "loki" and "boom" in body["data"][0]["line"]


# ---------------- costs ----------------
def test_cost_synthetic_is_labelled_and_anomaly_detected(client, devops, viewer):
    empty = client.get("/api/costs/summary", headers=viewer).json()
    assert empty["rows"] == 0 and empty["total"] == 0
    client.post("/api/costs/synthetic", headers=devops)
    client.post("/api/costs/budgets", headers=devops, json={"scope": "project", "scope_value": "analytics", "monthly_amount": 1})
    s = client.get("/api/costs/summary", headers=viewer).json()
    assert s["is_synthetic"] is True and s["data_sources"] == ["synthetic"]
    assert {p["name"] for p in s["by_project"]} == {"storefront", "payments", "analytics"}
    assert s["anomalies"], "the injected analytics spike should be detected"
    assert s["budgets"][0]["status"] == "exceeded"


def test_cost_estimate_from_prometheus(client, devops, fake):
    fake.prom = {"container_cpu_usage_seconds_total": 0.5, "container_memory_working_set_bytes": 2 * 1024**3}
    r = client.post("/api/costs/collect", headers=devops).json()
    assert r["rows"] == 1 and r["data_source"] == "estimate:prometheus"
    s = client.get("/api/costs/summary?source=estimate:prometheus", headers=devops).json()
    assert s["is_estimate"] is True and s["total"] == round(0.5 * 0.0416 + 2 * 0.0052, 2)


# ---------------- terraform ----------------
FAKE_TF = textwrap.dedent("""\
    #!/usr/bin/env bash
    case "$1" in
      init) echo "Terraform has been successfully initialized!";;
      validate) echo "Success! The configuration is valid.";;
      plan) echo "Plan: 2 to add, 0 to change, 0 to destroy."; echo plan-bytes > plan.tfplan;;
      show) echo '{"resource_changes":[{"address":"aws_s3_bucket.this","type":"aws_s3_bucket","change":{"actions":["create"]}},{"address":"aws_s3_bucket_versioning.this","type":"aws_s3_bucket_versioning","change":{"actions":["create"]}}]}';;
      apply) echo "Apply complete! Resources: 2 added, 0 changed, 0 destroyed.";;
    esac
""")


@pytest.fixture()
def fake_terraform(tmp_path, monkeypatch):
    p = tmp_path / "terraform"
    p.write_text(FAKE_TF)
    p.chmod(p.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setattr(get_settings(), "terraform_bin", str(p))
    return p


def test_terraform_variable_validation():
    with pytest.raises(tf.TerraformError):
        tf.validate_variables("storage", {"bucket_name": "x; rm -rf /"})
    with pytest.raises(tf.TerraformError):
        tf.validate_variables("storage", {"unknown_var": "x"})
    with pytest.raises(tf.TerraformError):
        tf.validate_variables("../etc", {})


def test_terraform_plan_approval_apply_workflow(client, devops, admin, fake_terraform, monkeypatch):
    tpls = client.get("/api/terraform/templates", headers=devops).json()
    assert {t["name"] for t in tpls["templates"]} >= {"compute", "networking", "storage", "kubernetes", "monitoring"}
    run = client.post("/api/terraform/runs", headers=devops, json={"template": "storage", "variables": {"bucket_name": "cloudops-demo-bucket"}}).json()
    assert run["status"] == "generated"
    # cannot approve before planning
    assert client.post(f"/api/terraform/runs/{run['id']}/approve", headers=admin, json={"confirm": "x"}).status_code == 409
    client.post(f"/api/terraform/runs/{run['id']}/plan", headers=devops)
    planned = client.get(f"/api/terraform/runs/{run['id']}", headers=devops).json()
    assert planned["status"] == "planned", planned
    assert planned["plan_summary"]["counts"]["create"] == 2 and planned["plan_summary"]["destructive"] is False
    sha8 = planned["plan_summary"]["plan_sha256"][:8]
    # four-eyes: creator cannot approve
    assert client.post(f"/api/terraform/runs/{run['id']}/approve", headers=devops, json={"confirm": sha8}).status_code == 403
    assert client.post(f"/api/terraform/runs/{run['id']}/approve", headers=admin, json={"confirm": "wrong"}).status_code == 400
    assert client.post(f"/api/terraform/runs/{run['id']}/approve", headers=admin, json={"confirm": sha8}).json()["status"] == "approved"
    # apply disabled by default
    monkeypatch.delenv("TERRAFORM_APPLY_ENABLED", raising=False)
    assert client.post(f"/api/terraform/runs/{run['id']}/apply", headers=admin).status_code == 409
    monkeypatch.setenv("TERRAFORM_APPLY_ENABLED", "true")
    applied = client.post(f"/api/terraform/runs/{run['id']}/apply", headers=admin).json()
    assert applied["status"] == "applied" and "Apply complete" in applied["apply_output"]


def test_terraform_tampered_plan_blocks_apply(client, devops, admin, fake_terraform, monkeypatch):
    run = client.post("/api/terraform/runs", headers=devops, json={"template": "storage", "variables": {"bucket_name": "cloudops-demo-bucket"}}).json()
    client.post(f"/api/terraform/runs/{run['id']}/plan", headers=devops)
    sha8 = client.get(f"/api/terraform/runs/{run['id']}", headers=devops).json()["plan_summary"]["plan_sha256"][:8]
    client.post(f"/api/terraform/runs/{run['id']}/approve", headers=admin, json={"confirm": sha8})
    (tf.run_dir(run["id"]) / "plan.tfplan").write_text("tampered")
    monkeypatch.setenv("TERRAFORM_APPLY_ENABLED", "true")
    r = client.post(f"/api/terraform/runs/{run['id']}/apply", headers=admin)
    assert r.status_code == 409 and "changed" in r.json()["detail"]


def test_health_and_metrics(client):
    assert client.get("/health").json()["status"] == "ok"
    assert "http_requests_total" in client.get("/metrics").text
