from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..db import get_db
from ..deps import Context, require
from ..models import Application, Deployment, Environment
from ..services.github import GitHubClient
from .common import backend_call, get_secret, ws_get

router = APIRouter(prefix="/api/applications", tags=["applications"])

NAME = r"^[a-z0-9][a-z0-9-]{1,62}$"
K8S_NAME = r"^([a-z0-9]([-a-z0-9]*[a-z0-9])?)?$"


class AppIn(BaseModel):
    name: str = Field(pattern=NAME)
    description: str = Field(default="", max_length=2000)
    repo_full_name: str = Field(default="", pattern=r"^([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)?$")
    default_branch: str = Field(default="main", pattern=r"^[A-Za-z0-9._/-]{1,120}$")
    workflow_file: str = Field(default="deploy.yml", pattern=r"^[A-Za-z0-9._-]+\.ya?ml$")
    k8s_namespace: str = Field(default="", pattern=K8S_NAME)
    k8s_deployment: str = Field(default="", pattern=K8S_NAME)
    prometheus_job: str = Field(default="", max_length=120)
    project: str = Field(default="default", pattern=r"^[a-z0-9-]{1,60}$")
    owner_team: str = Field(default="", max_length=120)


class AppPatch(BaseModel):
    description: str | None = Field(default=None, max_length=2000)
    repo_full_name: str | None = Field(default=None, pattern=r"^([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)?$")
    default_branch: str | None = None
    workflow_file: str | None = Field(default=None, pattern=r"^[A-Za-z0-9._-]+\.ya?ml$")
    k8s_namespace: str | None = Field(default=None, pattern=K8S_NAME)
    k8s_deployment: str | None = Field(default=None, pattern=K8S_NAME)
    prometheus_job: str | None = None
    project: str | None = None
    owner_team: str | None = None


class EnvIn(BaseModel):
    name: str = Field(pattern=r"^[a-z0-9-]{2,40}$")
    requires_approval: bool = False
    k8s_namespace: str = Field(default="", pattern=K8S_NAME)
    variables: dict[str, str] = {}


def app_out(a: Application, db: Session) -> dict:
    last = db.scalar(select(Deployment).where(Deployment.application_id == a.id).order_by(Deployment.id.desc()))
    return {
        "id": a.id, "name": a.name, "description": a.description, "repo_full_name": a.repo_full_name,
        "default_branch": a.default_branch, "workflow_file": a.workflow_file, "k8s_namespace": a.k8s_namespace,
        "k8s_deployment": a.k8s_deployment, "prometheus_job": a.prometheus_job, "project": a.project,
        "owner_team": a.owner_team, "current_version": a.current_version, "created_at": a.created_at,
        "environments": [{"id": e.id, "name": e.name, "requires_approval": e.requires_approval,
                          "k8s_namespace": e.k8s_namespace, "current_version": e.current_version, "variables": e.variables}
                         for e in a.environments],
        "last_deployment": {"id": last.id, "status": last.status, "version": last.version, "created_at": last.created_at} if last else None,
    }


@router.get("")
def list_apps(ctx: Context = Depends(require("app:read")), db: Session = Depends(get_db)):
    apps = db.scalars(select(Application).where(Application.workspace_id == ctx.workspace.id).order_by(Application.name)).all()
    return [app_out(a, db) for a in apps]


@router.post("", status_code=201)
def register_app(body: AppIn, ctx: Context = Depends(require("app:write")), db: Session = Depends(get_db)):
    if db.scalar(select(Application).where(Application.workspace_id == ctx.workspace.id, Application.name == body.name)):
        raise HTTPException(409, "Application name already registered")
    a = Application(workspace_id=ctx.workspace.id, **body.model_dump())
    db.add(a)
    db.flush()
    for env, approval in (("development", False), ("staging", False), ("production", True)):
        db.add(Environment(workspace_id=ctx.workspace.id, application_id=a.id, name=env, requires_approval=approval,
                           k8s_namespace=body.k8s_namespace))
    audit.record(db, "application.registered", workspace_id=ctx.workspace.id, user_id=ctx.user.id, target=a.name)
    db.refresh(a)
    return app_out(a, db)


@router.get("/{app_id}")
def get_app(app_id: int, ctx: Context = Depends(require("app:read")), db: Session = Depends(get_db)):
    return app_out(ws_get(db, Application, app_id, ctx), db)


@router.patch("/{app_id}")
def update_app(app_id: int, body: AppPatch, ctx: Context = Depends(require("app:write")), db: Session = Depends(get_db)):
    a = ws_get(db, Application, app_id, ctx)
    changes = body.model_dump(exclude_none=True)
    for k, v in changes.items():
        setattr(a, k, v)
    audit.record(db, "application.updated", workspace_id=ctx.workspace.id, user_id=ctx.user.id, target=a.name, detail=changes)
    return app_out(a, db)


@router.delete("/{app_id}")
def delete_app(app_id: int, confirm: str = "", ctx: Context = Depends(require("app:write")), db: Session = Depends(get_db)):
    a = ws_get(db, Application, app_id, ctx)
    if confirm != a.name:
        raise HTTPException(400, "Destructive action: pass ?confirm=<application name>")
    db.delete(a)
    audit.record(db, "application.deleted", workspace_id=ctx.workspace.id, user_id=ctx.user.id, target=a.name)
    return {"ok": True}


@router.post("/{app_id}/environments", status_code=201)
def add_env(app_id: int, body: EnvIn, ctx: Context = Depends(require("app:write")), db: Session = Depends(get_db)):
    a = ws_get(db, Application, app_id, ctx)
    if any(e.name == body.name for e in a.environments):
        raise HTTPException(409, "Environment exists")
    db.add(Environment(workspace_id=ctx.workspace.id, application_id=a.id, **body.model_dump()))
    audit.record(db, "environment.created", workspace_id=ctx.workspace.id, user_id=ctx.user.id, target=f"{a.name}/{body.name}")
    db.refresh(a)
    return app_out(a, db)


@router.patch("/{app_id}/environments/{env_id}")
def update_env(app_id: int, env_id: int, body: EnvIn, ctx: Context = Depends(require("app:write")), db: Session = Depends(get_db)):
    e = ws_get(db, Environment, env_id, ctx)
    if e.application_id != app_id:
        raise HTTPException(404, "Environment not found")
    e.requires_approval = body.requires_approval
    e.k8s_namespace = body.k8s_namespace
    e.variables = body.variables
    audit.record(db, "environment.updated", workspace_id=ctx.workspace.id, user_id=ctx.user.id, target=e.name,
                 detail={"requires_approval": body.requires_approval})
    return {"ok": True}


@router.get("/{app_id}/github")
def github_info(app_id: int, ctx: Context = Depends(require("app:read")), db: Session = Depends(get_db)):
    """Live repository + recent Actions runs, straight from the GitHub API."""
    a = ws_get(db, Application, app_id, ctx)
    if not a.repo_full_name:
        raise HTTPException(400, "Application has no GitHub repository configured")
    gh = GitHubClient(get_secret(db, ctx.workspace.id, "github_token"))

    def run():
        repo = gh.repo(a.repo_full_name)
        runs = gh.list_runs(a.repo_full_name, 15)
        return {
            "repo": {"full_name": repo["full_name"], "default_branch": repo["default_branch"], "html_url": repo["html_url"],
                     "private": repo["private"], "pushed_at": repo.get("pushed_at")},
            "runs": [{"id": r["id"], "name": r.get("name"), "title": r.get("display_title"), "status": r["status"],
                      "conclusion": r.get("conclusion"), "branch": r.get("head_branch"), "sha": r.get("head_sha", "")[:7],
                      "event": r.get("event"), "url": r.get("html_url"), "created_at": r.get("created_at")} for r in runs],
        }
    return backend_call(run)
