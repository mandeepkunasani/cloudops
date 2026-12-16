"""Seed demo users, workspace, applications, alert rules and SLOs.

Seeds configuration only. It does NOT create fake deployments, metrics, incidents or resources:
those come from GitHub Actions, Prometheus, Loki and the Kubernetes API at runtime.
"""
import os

from sqlalchemy import select

from .config import get_settings
from .db import SessionLocal
from .models import SLO, AlertRule, Application, Environment, Membership, User, Workspace
from .routers.common import set_secret
from .security import hash_password
from .services.alerting import RULE_TEMPLATES

DEMO_USERS = [
    ("devops@cloudops.local", "Dana DevOps", "devops", "Devops@12345"),
    ("dev@cloudops.local", "Dev Developer", "developer", "Developer@12345"),
    ("viewer@cloudops.local", "Vic Viewer", "viewer", "Viewer@12345"),
]


def run() -> None:
    s = get_settings()
    db = SessionLocal()
    try:
        ws = db.scalar(select(Workspace).where(Workspace.slug == "demo"))
        if ws is None:
            ws = Workspace(name="Demo Workspace", slug="demo", settings={})
            db.add(ws)
            db.flush()
        admin = db.scalar(select(User).where(User.email == s.seed_admin_email))
        if admin is None:
            admin = User(email=s.seed_admin_email, full_name="Super Admin", password_hash=hash_password(s.seed_admin_password),
                         is_super_admin=True)
            db.add(admin)
            db.flush()
            db.add(Membership(user_id=admin.id, workspace_id=ws.id, role="super_admin"))
        for email, name, role, pw in DEMO_USERS:
            u = db.scalar(select(User).where(User.email == email))
            if u is None:
                u = User(email=email, full_name=name, password_hash=hash_password(pw))
                db.add(u)
                db.flush()
                db.add(Membership(user_id=u.id, workspace_id=ws.id, role=role))
        app = db.scalar(select(Application).where(Application.workspace_id == ws.id, Application.name == "demo-app"))
        if app is None:
            app = Application(workspace_id=ws.id, name="demo-app", description="Sample FastAPI service shipped with CloudOps (demo-app/).",
                              repo_full_name=os.getenv("DEMO_APP_REPO", ""), workflow_file="deploy.yml", k8s_namespace="demo",
                              k8s_deployment="demo-app", prometheus_job="demo-app", project="storefront", owner_team="platform")
            db.add(app)
            db.flush()
            for env, approval in (("development", False), ("staging", False), ("production", True)):
                db.add(Environment(workspace_id=ws.id, application_id=app.id, name=env, requires_approval=approval, k8s_namespace="demo"))
        if not db.scalar(select(AlertRule).where(AlertRule.workspace_id == ws.id)):
            for key, t in RULE_TEMPLATES.items():
                db.add(AlertRule(workspace_id=ws.id, name=t["name"], rule_type=key, expr=t["expr"], comparator=t["comparator"],
                                 threshold=t["threshold"], severity=t["severity"]))
        if not db.scalar(select(SLO).where(SLO.workspace_id == ws.id)):
            db.add(SLO(workspace_id=ws.id, application_id=app.id, name="demo-app availability", sli_type="availability",
                       target=99.0, window_days=1, job="demo-app"))
            db.add(SLO(workspace_id=ws.id, application_id=app.id, name="demo-app latency < 300ms", sli_type="latency",
                       target=95.0, window_days=1, job="demo-app", latency_threshold_ms=300))
        db.commit()
        token = os.getenv("ALERT_INGEST_TOKEN")
        if token:
            set_secret(db, ws.id, "alert_ingest_token", token)
        gh = os.getenv("GITHUB_TOKEN")
        if gh:
            set_secret(db, ws.id, "github_token", gh)
        print(f"Seeded workspace 'demo' (id={ws.id}). Admin: {s.seed_admin_email}")
    finally:
        db.close()


if __name__ == "__main__":
    run()
