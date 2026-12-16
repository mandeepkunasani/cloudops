import secrets as pysecrets
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..db import get_db
from ..deps import Context, client_ip, require
from ..models import Application, Deployment, DeploymentEvent, Environment, utcnow
from ..services.github import GitHubClient, diagnose, map_run_status
from ..services.observability import BackendError, NotConfigured
from .common import backend_call, get_secret, ws_get

router = APIRouter(prefix="/api/deployments", tags=["deployments"])

TERMINAL = {"success", "failure", "cancelled", "rejected", "dispatch_failed"}


class DeployIn(BaseModel):
    application_id: int
    environment_id: int
    version: str = Field(pattern=r"^[A-Za-z0-9._/-]{1,120}$", description="Git branch, tag or SHA")
    notes: str = Field(default="", max_length=2000)


class DecisionIn(BaseModel):
    comment: str = Field(default="", max_length=2000)


def event(db: Session, d: Deployment, source: str, kind: str, message: str) -> None:
    db.add(DeploymentEvent(deployment_id=d.id, source=source, kind=kind, message=message))


def out(d: Deployment, db: Session, with_events: bool = False) -> dict:
    app = db.get(Application, d.application_id)
    env = db.get(Environment, d.environment_id)
    r = {
        "id": d.id, "application": app.name if app else None, "application_id": d.application_id,
        "environment": env.name if env else None, "environment_id": d.environment_id, "version": d.version,
        "commit_sha": d.commit_sha, "status": d.status, "conclusion": d.conclusion, "is_rollback": d.is_rollback,
        "rollback_of_id": d.rollback_of_id, "github_run_id": d.github_run_id, "github_run_url": d.github_run_url,
        "requested_by": d.requested_by, "approved_by": d.approved_by, "approved_at": d.approved_at,
        "started_at": d.started_at, "finished_at": d.finished_at, "created_at": d.created_at, "notes": d.notes,
        "diagnosis": d.diagnosis,
        "duration_seconds": (d.finished_at - d.started_at).total_seconds() if d.finished_at and d.started_at else None,
    }
    if with_events:
        r["events"] = [{"id": e.id, "source": e.source, "kind": e.kind, "message": e.message, "created_at": e.created_at} for e in d.events]
    return r


def dispatch(db: Session, d: Deployment, ctx_user_id: int | None) -> None:
    """Trigger the GitHub Actions workflow. Status stays 'dispatched' until GitHub reports back."""
    app = db.get(Application, d.application_id)
    env = db.get(Environment, d.environment_id)
    if not app.repo_full_name:
        d.status = "dispatch_failed"
        event(db, d, "system", "dispatch_failed", "Application has no GitHub repository configured")
        return
    gh = GitHubClient(get_secret(db, d.workspace_id, "github_token"))
    try:
        gh.dispatch_workflow(app.repo_full_name, app.workflow_file, app.default_branch, {
            "application": app.name, "environment": env.name, "version": d.version,
            "namespace": env.k8s_namespace or app.k8s_namespace or "default",
            "deployment": app.k8s_deployment or app.name, "cloudops_token": d.dispatch_token,
        })
    except (NotConfigured, BackendError) as e:
        d.status = "dispatch_failed"
        event(db, d, "system", "dispatch_failed", str(e))
        return
    d.status = "dispatched"
    event(db, d, "system", "dispatched",
          f"workflow_dispatch sent to {app.repo_full_name}/{app.workflow_file}@{app.default_branch}; awaiting GitHub confirmation")


def apply_run(db: Session, d: Deployment, run: dict) -> None:
    """Update a deployment from a GitHub workflow_run payload (API or webhook)."""
    new = map_run_status(run)
    if d.github_run_id is None:
        d.github_run_id = run["id"]
        d.github_run_url = run.get("html_url", "")
        event(db, d, "github", "run_linked", f"Linked to GitHub Actions run #{run.get('run_number', run['id'])}")
    d.commit_sha = run.get("head_sha", d.commit_sha) or d.commit_sha
    if run.get("run_started_at") and not d.started_at:
        d.started_at = datetime.fromisoformat(run["run_started_at"].replace("Z", "+00:00"))
    if new != d.status:
        event(db, d, "github", "status", f"GitHub run status: {run.get('status')} conclusion: {run.get('conclusion')}")
        d.status = new
        d.conclusion = run.get("conclusion") or ""
        if new in TERMINAL:
            d.finished_at = datetime.fromisoformat(run["updated_at"].replace("Z", "+00:00")) if run.get("updated_at") else utcnow()
        if new == "success":
            app = db.get(Application, d.application_id)
            env = db.get(Environment, d.environment_id)
            env.current_version = d.version
            if env.name == "production":
                app.current_version = d.version


def sync_one(db: Session, d: Deployment) -> None:
    app = db.get(Application, d.application_id)
    gh = GitHubClient(get_secret(db, d.workspace_id, "github_token"))
    if d.github_run_id is None:
        run = gh.find_run_by_token(app.repo_full_name, app.workflow_file, d.dispatch_token)
        if run is None:
            return
    else:
        run = gh.get_run(app.repo_full_name, d.github_run_id)
    apply_run(db, d, run)
    if d.status == "failure" and not d.diagnosis:
        run_diagnosis(db, d, gh, app.repo_full_name)


def run_diagnosis(db: Session, d: Deployment, gh: GitHubClient, repo: str) -> None:
    jobs = gh.run_jobs(repo, d.github_run_id)
    logs = {}
    for j in jobs:
        if j.get("conclusion") == "failure":
            try:
                logs[j["id"]] = gh.job_log(repo, j["id"])[-200_000:]
            except BackendError:
                pass
    d.diagnosis = diagnose(jobs, logs)
    event(db, d, "system", "diagnosis", d.diagnosis["summary"])


@router.get("")
def list_deployments(application_id: int | None = None, status: str | None = None, limit: int = 100,
                     ctx: Context = Depends(require("deploy:read")), db: Session = Depends(get_db)):
    q = select(Deployment).where(Deployment.workspace_id == ctx.workspace.id)
    if application_id:
        q = q.where(Deployment.application_id == application_id)
    if status:
        q = q.where(Deployment.status == status)
    return [out(d, db) for d in db.scalars(q.order_by(Deployment.id.desc()).limit(min(limit, 500)))]


@router.post("", status_code=201)
def create_deployment(body: DeployIn, request: Request, ctx: Context = Depends(require("deploy:create")),
                      db: Session = Depends(get_db)):
    app = ws_get(db, Application, body.application_id, ctx)
    env = ws_get(db, Environment, body.environment_id, ctx)
    if env.application_id != app.id:
        raise HTTPException(422, "Environment does not belong to application")
    d = Deployment(workspace_id=ctx.workspace.id, application_id=app.id, environment_id=env.id, version=body.version,
                   status="pending_approval" if env.requires_approval else "approved", requested_by=ctx.user.id,
                   dispatch_token=pysecrets.token_hex(8), notes=body.notes)
    db.add(d)
    db.flush()
    event(db, d, "user", "requested", f"{ctx.user.email} requested {app.name}@{body.version} → {env.name}")
    if env.requires_approval:
        event(db, d, "system", "approval_required", f"Environment '{env.name}' requires approval by a DevOps engineer")
    else:
        dispatch(db, d, ctx.user.id)
    audit.record(db, "deployment.requested", workspace_id=ctx.workspace.id, user_id=ctx.user.id,
                 target=f"{app.name}/{env.name}@{body.version}", ip=client_ip(request))
    return out(d, db, True)


@router.get("/{dep_id}")
def get_deployment(dep_id: int, ctx: Context = Depends(require("deploy:read")), db: Session = Depends(get_db)):
    return out(ws_get(db, Deployment, dep_id, ctx), db, True)


@router.post("/{dep_id}/approve")
def approve(dep_id: int, body: DecisionIn, request: Request, ctx: Context = Depends(require("deploy:approve")),
            db: Session = Depends(get_db)):
    d = ws_get(db, Deployment, dep_id, ctx)
    if d.status != "pending_approval":
        raise HTTPException(409, f"Deployment is '{d.status}', not pending approval")
    if d.requested_by == ctx.user.id and ctx.role != "super_admin":
        raise HTTPException(403, "Four-eyes rule: you cannot approve your own deployment")
    d.status, d.approved_by, d.approved_at = "approved", ctx.user.id, utcnow()
    event(db, d, "user", "approved", f"Approved by {ctx.user.email}. {body.comment}".strip())
    dispatch(db, d, ctx.user.id)
    audit.record(db, "deployment.approved", workspace_id=ctx.workspace.id, user_id=ctx.user.id, target=str(d.id),
                 ip=client_ip(request))
    return out(d, db, True)


@router.post("/{dep_id}/reject")
def reject(dep_id: int, body: DecisionIn, ctx: Context = Depends(require("deploy:approve")), db: Session = Depends(get_db)):
    d = ws_get(db, Deployment, dep_id, ctx)
    if d.status != "pending_approval":
        raise HTTPException(409, "Not pending approval")
    d.status, d.finished_at = "rejected", utcnow()
    event(db, d, "user", "rejected", f"Rejected by {ctx.user.email}. {body.comment}".strip())
    audit.record(db, "deployment.rejected", workspace_id=ctx.workspace.id, user_id=ctx.user.id, target=str(d.id))
    return out(d, db, True)


@router.post("/{dep_id}/sync")
def sync(dep_id: int, ctx: Context = Depends(require("deploy:read")), db: Session = Depends(get_db)):
    d = ws_get(db, Deployment, dep_id, ctx)
    if d.status in ("pending_approval", "rejected", "dispatch_failed"):
        return out(d, db, True)
    backend_call(lambda: sync_one(db, d))
    db.commit()
    return out(d, db, True)


@router.post("/{dep_id}/diagnose")
def diagnose_failure(dep_id: int, ctx: Context = Depends(require("deploy:read")), db: Session = Depends(get_db)):
    d = ws_get(db, Deployment, dep_id, ctx)
    if d.status != "failure" or not d.github_run_id:
        raise HTTPException(409, "Diagnosis is available for failed deployments linked to a GitHub run")
    app = db.get(Application, d.application_id)
    gh = GitHubClient(get_secret(db, ctx.workspace.id, "github_token"))
    backend_call(lambda: run_diagnosis(db, d, gh, app.repo_full_name))
    db.commit()
    return d.diagnosis


@router.get("/{dep_id}/logs")
def logs(dep_id: int, ctx: Context = Depends(require("deploy:read")), db: Session = Depends(get_db)):
    """CloudOps timeline + the real GitHub Actions job logs."""
    d = ws_get(db, Deployment, dep_id, ctx)
    result = {"timeline": [{"at": e.created_at, "source": e.source, "message": e.message} for e in d.events], "jobs": []}
    if d.github_run_id:
        app = db.get(Application, d.application_id)
        gh = GitHubClient(get_secret(db, ctx.workspace.id, "github_token"))

        def run():
            for j in gh.run_jobs(app.repo_full_name, d.github_run_id):
                text = ""
                if j.get("status") == "completed":
                    try:
                        text = gh.job_log(app.repo_full_name, j["id"])[-100_000:]
                    except BackendError as e:
                        text = f"(log unavailable: {e})"
                result["jobs"].append({"id": j["id"], "name": j["name"], "status": j["status"], "conclusion": j.get("conclusion"),
                                       "steps": [{"name": s["name"], "status": s["status"], "conclusion": s.get("conclusion")} for s in j.get("steps", [])],
                                       "log": text})
            return result
        return backend_call(run)
    return result


@router.post("/{dep_id}/rollback", status_code=201)
def rollback(dep_id: int, request: Request, ctx: Context = Depends(require("deploy:create")), db: Session = Depends(get_db)):
    """Redeploy the last version that GitHub confirmed successful in the same environment before this one."""
    d = ws_get(db, Deployment, dep_id, ctx)
    prev = db.scalar(select(Deployment).where(
        Deployment.environment_id == d.environment_id, Deployment.status == "success", Deployment.id < d.id,
        Deployment.version != d.version).order_by(Deployment.id.desc()))
    if prev is None:
        raise HTTPException(409, "No earlier successful deployment with a different version to roll back to")
    env = db.get(Environment, d.environment_id)
    r = Deployment(workspace_id=ctx.workspace.id, application_id=d.application_id, environment_id=d.environment_id,
                   version=prev.version, status="pending_approval" if env.requires_approval else "approved",
                   requested_by=ctx.user.id, dispatch_token=pysecrets.token_hex(8), is_rollback=True, rollback_of_id=d.id,
                   notes=f"Rollback of deployment #{d.id} to last good version {prev.version} (#{prev.id})")
    db.add(r)
    db.flush()
    event(db, r, "user", "rollback_requested", r.notes)
    if not env.requires_approval:
        dispatch(db, r, ctx.user.id)
    audit.record(db, "deployment.rollback_requested", workspace_id=ctx.workspace.id, user_id=ctx.user.id,
                 target=f"{d.id}->{prev.version}", ip=client_ip(request))
    return out(r, db, True)
