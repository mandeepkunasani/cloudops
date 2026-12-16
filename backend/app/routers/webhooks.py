import hmac
import json

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..config import get_settings
from ..db import get_db
from ..models import Deployment, Workspace
from ..security import verify_github_signature
from ..services.alerting import ingest_alert, parse_alertmanager
from .common import get_secret
from .deployments import apply_run, event

router = APIRouter(prefix="/api/webhooks", tags=["webhooks"])


@router.post("/github")
async def github_webhook(request: Request, x_hub_signature_256: str | None = Header(default=None),
                         x_github_event: str | None = Header(default=None), db: Session = Depends(get_db)):
    """Receives workflow_run events. Signature (HMAC-SHA256) is verified before the body is parsed."""
    body = await request.body()
    secret = get_settings().github_webhook_secret
    if not secret:
        raise HTTPException(503, "GITHUB_WEBHOOK_SECRET not configured")
    if not verify_github_signature(secret, body, x_hub_signature_256):
        audit.record(db, "webhook.github.signature_invalid", ip=request.client.host if request.client else "")
        raise HTTPException(401, "Invalid signature")
    if x_github_event == "ping":
        return {"ok": True, "pong": True}
    if x_github_event != "workflow_run":
        return {"ok": True, "ignored": x_github_event}
    payload = json.loads(body)
    run = payload.get("workflow_run", {})
    title = (run.get("display_title") or "") + " " + (run.get("name") or "")
    d = db.scalar(select(Deployment).where(Deployment.github_run_id == run.get("id")))
    if d is None:
        for cand in db.scalars(select(Deployment).where(Deployment.github_run_id.is_(None), Deployment.dispatch_token != "")):
            if cand.dispatch_token and cand.dispatch_token in title:
                d = cand
                break
    if d is None:
        return {"ok": True, "matched": False}
    apply_run(db, d, run)
    event(db, d, "github", "webhook", f"workflow_run.{payload.get('action')} received (verified signature)")
    db.commit()
    return {"ok": True, "matched": True, "deployment_id": d.id, "status": d.status}


@router.post("/alertmanager/{workspace_slug}")
async def alertmanager_webhook(workspace_slug: str, request: Request, authorization: str | None = Header(default=None),
                               db: Session = Depends(get_db)):
    """Prometheus Alertmanager webhook receiver. Requires the workspace's alert ingestion token."""
    ws = db.scalar(select(Workspace).where(Workspace.slug == workspace_slug))
    if ws is None:
        raise HTTPException(404, "Unknown workspace")
    expected = get_secret(db, ws.id, "alert_ingest_token")
    supplied = (authorization or "").removeprefix("Bearer ").strip()
    if not expected or not hmac.compare_digest(expected, supplied):
        raise HTTPException(401, "Invalid ingestion token")
    payload = await request.json()
    n = 0
    for a in parse_alertmanager(payload):
        ingest_alert(db, ws.id, source="alertmanager", title=a["title"], severity=a["severity"], labels=a["labels"],
                     value=None, description=a["description"], status=a["status"], fp=a["fp"])
        n += 1
    return {"ok": True, "processed": n}
