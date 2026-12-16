"""Terraform workspace, cost analytics, platform settings and audit log."""
import secrets as pysecrets

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..config import get_settings
from ..db import SessionLocal, get_db
from ..deps import Context, client_ip, require
from ..models import AuditLog, Budget, Secret, TerraformRun, User, Workspace, utcnow
from ..services import costs as cost_svc
from ..services import terraform as tf
from ..services.k8s import KubeService
from ..services.observability import BackendError, Loki, NotConfigured, Prometheus
from .common import get_secret, set_secret, ws_get

router = APIRouter(prefix="/api", tags=["terraform, costs, settings"])


# ---------------- Terraform ----------------
class TfIn(BaseModel):
    template: str = Field(pattern=r"^[a-z0-9-]{2,60}$")
    variables: dict = {}


def tf_out(r: TerraformRun) -> dict:
    return {"id": r.id, "template": r.template, "variables": r.variables, "status": r.status,
            "validate_output": r.validate_output, "plan_output": r.plan_output, "plan_summary": r.plan_summary,
            "apply_output": r.apply_output, "created_by": r.created_by, "approved_by": r.approved_by,
            "approved_at": r.approved_at, "created_at": r.created_at}


@router.get("/terraform/templates")
def tf_templates(ctx: Context = Depends(require("terraform:read"))):
    import shutil
    return {"templates": tf.list_templates(), "terraform_available": shutil.which(get_settings().terraform_bin) is not None}


@router.get("/terraform/runs")
def tf_runs(ctx: Context = Depends(require("terraform:read")), db: Session = Depends(get_db)):
    return [tf_out(r) for r in db.scalars(select(TerraformRun).where(TerraformRun.workspace_id == ctx.workspace.id)
                                          .order_by(TerraformRun.id.desc()).limit(100))]


@router.get("/terraform/runs/{run_id}")
def tf_run(run_id: int, ctx: Context = Depends(require("terraform:read")), db: Session = Depends(get_db)):
    return tf_out(ws_get(db, TerraformRun, run_id, ctx))


@router.post("/terraform/runs", status_code=201)
def tf_generate(body: TfIn, ctx: Context = Depends(require("terraform:plan")), db: Session = Depends(get_db)):
    try:
        clean = tf.validate_variables(body.template, body.variables)
    except tf.TerraformError as e:
        raise HTTPException(422, str(e))
    r = TerraformRun(workspace_id=ctx.workspace.id, template=body.template, variables=clean, created_by=ctx.user.id)
    db.add(r)
    db.flush()
    tf.prepare(r.id, body.template, clean)
    audit.record(db, "terraform.generated", workspace_id=ctx.workspace.id, user_id=ctx.user.id, target=f"run {r.id}",
                 detail={"template": body.template})
    return tf_out(r)


def _bg_validate_plan(run_id: int) -> None:
    db = SessionLocal()
    try:
        r = db.get(TerraformRun, run_id)
        try:
            ok, output = tf.init_and_validate(run_id)
            r.validate_output = output
            if not ok:
                r.status = "validation_failed"
                return
            r.status = "validated"
            db.commit()
            ok, output, summary = tf.plan(run_id)
            r.plan_output, r.plan_summary = output, summary
            r.status = "planned" if ok else "plan_failed"
        except tf.TerraformError as e:
            r.status, r.validate_output = "error", str(e)
        except Exception as e:  # timeouts etc.
            r.status, r.validate_output = "error", f"{type(e).__name__}: {e}"
    finally:
        db.commit()
        db.close()


@router.post("/terraform/runs/{run_id}/plan")
def tf_plan(run_id: int, bg: BackgroundTasks, ctx: Context = Depends(require("terraform:plan")), db: Session = Depends(get_db)):
    r = ws_get(db, TerraformRun, run_id, ctx)
    if r.status in ("approved", "applying", "applied"):
        raise HTTPException(409, f"Run is {r.status}")
    r.status, r.approved_by, r.approved_at = "planning", None, None
    db.commit()
    bg.add_task(_bg_validate_plan, r.id)
    audit.record(db, "terraform.plan_requested", workspace_id=ctx.workspace.id, user_id=ctx.user.id, target=f"run {r.id}")
    return tf_out(r)


class ApproveIn(BaseModel):
    confirm: str = Field(description="Type the plan sha256 prefix (first 8 chars) to approve")


@router.post("/terraform/runs/{run_id}/approve")
def tf_approve(run_id: int, body: ApproveIn, request: Request, ctx: Context = Depends(require("terraform:approve")),
               db: Session = Depends(get_db)):
    r = ws_get(db, TerraformRun, run_id, ctx)
    if r.status != "planned":
        raise HTTPException(409, "Only a successfully planned run can be approved")
    sha = r.plan_summary.get("plan_sha256", "")
    if not sha or body.confirm != sha[:8]:
        raise HTTPException(400, "Confirmation mismatch: enter the first 8 characters of the plan hash")
    if r.created_by == ctx.user.id and ctx.role != "super_admin":
        raise HTTPException(403, "Four-eyes rule: a different engineer must approve this plan")
    r.status, r.approved_by, r.approved_at = "approved", ctx.user.id, utcnow()
    audit.record(db, "terraform.approved", workspace_id=ctx.workspace.id, user_id=ctx.user.id, target=f"run {r.id}",
                 detail={"plan_sha256": sha, "destructive": r.plan_summary.get("destructive")}, ip=client_ip(request))
    return tf_out(r)


@router.post("/terraform/runs/{run_id}/reject")
def tf_reject(run_id: int, ctx: Context = Depends(require("terraform:approve")), db: Session = Depends(get_db)):
    r = ws_get(db, TerraformRun, run_id, ctx)
    if r.status not in ("planned", "approved"):
        raise HTTPException(409, "Nothing to reject")
    r.status = "rejected"
    audit.record(db, "terraform.rejected", workspace_id=ctx.workspace.id, user_id=ctx.user.id, target=f"run {r.id}")
    return tf_out(r)


@router.post("/terraform/runs/{run_id}/apply")
def tf_apply(run_id: int, request: Request, ctx: Context = Depends(require("terraform:approve")), db: Session = Depends(get_db)):
    r = ws_get(db, TerraformRun, run_id, ctx)
    if r.status != "approved" or not r.approved_by:
        raise HTTPException(409, "Apply requires an approved plan")
    try:
        r.status = "applying"
        db.commit()
        ok, output = tf.apply(r.id, r.plan_summary.get("plan_sha256", ""))
    except tf.TerraformError as e:
        r.status = "approved"
        db.commit()
        raise HTTPException(409, str(e))
    r.apply_output, r.status = output, "applied" if ok else "apply_failed"
    audit.record(db, "terraform.applied" if ok else "terraform.apply_failed", workspace_id=ctx.workspace.id,
                 user_id=ctx.user.id, target=f"run {r.id}", ip=client_ip(request))
    return tf_out(r)


# ---------------- Costs ----------------
class BudgetIn(BaseModel):
    scope: str = Field(pattern="^(total|project|environment)$")
    scope_value: str = Field(default="", max_length=120)
    monthly_amount: float = Field(gt=0)


class RatesIn(BaseModel):
    cpu_core_hour: float = Field(ge=0)
    memory_gb_hour: float = Field(ge=0)
    storage_gb_month: float = Field(ge=0)
    currency: str = Field(default="USD", pattern="^[A-Z]{3}$")


@router.get("/costs/summary")
def cost_summary(days: int = 30, source: str | None = None, ctx: Context = Depends(require("cost:read")),
                 db: Session = Depends(get_db)):
    if source not in (None, "estimate:prometheus", "synthetic", "aws:cost-explorer"):
        raise HTTPException(422, "invalid source")
    return cost_svc.summarize(db, ctx.workspace, max(1, min(days, 365)), source)


@router.post("/costs/collect")
def cost_collect(ctx: Context = Depends(require("cost:write")), db: Session = Depends(get_db)):
    try:
        n = cost_svc.collect_estimate(db, ctx.workspace)
    except NotConfigured as e:
        raise HTTPException(503, {"error": "not_configured", "message": str(e)})
    except BackendError as e:
        raise HTTPException(502, {"error": "backend_error", "message": str(e)})
    return {"rows": n, "data_source": "estimate:prometheus"}


@router.post("/costs/synthetic")
def cost_synthetic(ctx: Context = Depends(require("cost:write")), db: Session = Depends(get_db)):
    n = cost_svc.generate_synthetic(db, ctx.workspace)
    audit.record(db, "costs.synthetic_generated", workspace_id=ctx.workspace.id, user_id=ctx.user.id, detail={"rows": n})
    return {"rows": n, "data_source": "synthetic"}


@router.delete("/costs/synthetic")
def cost_synthetic_clear(ctx: Context = Depends(require("cost:write")), db: Session = Depends(get_db)):
    from ..models import CostSnapshot
    n = db.query(CostSnapshot).filter(CostSnapshot.workspace_id == ctx.workspace.id, CostSnapshot.data_source == "synthetic").delete()
    db.commit()
    return {"deleted": n}


@router.post("/costs/budgets", status_code=201)
def add_budget(body: BudgetIn, ctx: Context = Depends(require("cost:write")), db: Session = Depends(get_db)):
    b = Budget(workspace_id=ctx.workspace.id, **body.model_dump())
    db.add(b)
    audit.record(db, "costs.budget_created", workspace_id=ctx.workspace.id, user_id=ctx.user.id, detail=body.model_dump())
    return {"id": b.id}


@router.delete("/costs/budgets/{budget_id}")
def del_budget(budget_id: int, ctx: Context = Depends(require("cost:write")), db: Session = Depends(get_db)):
    db.delete(ws_get(db, Budget, budget_id, ctx))
    db.commit()
    return {"ok": True}


@router.put("/costs/rates")
def set_rates(body: RatesIn, ctx: Context = Depends(require("cost:write")), db: Session = Depends(get_db)):
    ws = db.get(Workspace, ctx.workspace.id)
    ws.settings = {**(ws.settings or {}), "cost_rates": body.model_dump()}
    audit.record(db, "costs.rates_updated", workspace_id=ctx.workspace.id, user_id=ctx.user.id, detail=body.model_dump())
    return body.model_dump()


@router.get("/costs/aws")
def aws_costs(ctx: Context = Depends(require("cost:read"))):
    try:
        return {"data_source": "aws:cost-explorer", "rows": cost_svc.aws_cost_explorer()}
    except Exception as e:
        raise HTTPException(503, {"error": "not_configured", "message": str(e)})


# ---------------- Settings / secrets / audit ----------------
SECRET_NAMES = {"github_token", "alert_ingest_token"}


class SecretIn(BaseModel):
    value: str = Field(min_length=8, max_length=4000)


@router.get("/settings")
def get_settings_view(ctx: Context = Depends(require("read")), db: Session = Depends(get_db)):
    s = get_settings()
    names = [x.name for x in db.scalars(select(Secret).where(Secret.workspace_id == ctx.workspace.id))]
    return {
        "workspace": {"id": ctx.workspace.id, "name": ctx.workspace.name, "slug": ctx.workspace.slug},
        "role": ctx.role,
        "integrations": {
            "prometheus": Prometheus().configured, "loki": Loki().configured, "grafana_url": s.grafana_url,
            "kubernetes": KubeService().configured, "kube_context": s.kube_context,
            "github_token_stored": "github_token" in names, "github_webhook_secret": bool(s.github_webhook_secret),
            "alert_ingest_token_stored": "alert_ingest_token" in names, "aws_enabled": s.aws_enabled,
            "aws_profile": s.aws_profile, "aws_region": s.aws_region, "terraform_bin": s.terraform_bin,
            "otel": bool(s.otel_exporter_otlp_endpoint),
        },
        "secrets": [{"name": n, "set": True} for n in names],  # values are never returned
        "cost_rates": cost_svc.rates(ctx.workspace),
        "environment": s.environment,
    }


@router.put("/settings/secrets/{name}")
def put_secret(name: str, body: SecretIn, request: Request, ctx: Context = Depends(require("settings:write")),
               db: Session = Depends(get_db)):
    if name not in SECRET_NAMES:
        raise HTTPException(404, f"Unknown secret; allowed: {sorted(SECRET_NAMES)}")
    set_secret(db, ctx.workspace.id, name, body.value)
    audit.record(db, "settings.secret_set", workspace_id=ctx.workspace.id, user_id=ctx.user.id, target=name, ip=client_ip(request))
    return {"name": name, "set": True}


@router.post("/settings/secrets/alert_ingest_token/rotate")
def rotate_ingest(ctx: Context = Depends(require("settings:write")), db: Session = Depends(get_db)):
    token = pysecrets.token_urlsafe(32)
    set_secret(db, ctx.workspace.id, "alert_ingest_token", token)
    audit.record(db, "settings.alert_token_rotated", workspace_id=ctx.workspace.id, user_id=ctx.user.id)
    return {"token": token, "note": "Shown once. Put it in Alertmanager's webhook bearer token."}


@router.delete("/settings/secrets/{name}")
def del_secret(name: str, ctx: Context = Depends(require("settings:write")), db: Session = Depends(get_db)):
    s = db.scalar(select(Secret).where(Secret.workspace_id == ctx.workspace.id, Secret.name == name))
    if not s:
        raise HTTPException(404, "Not set")
    db.delete(s)
    audit.record(db, "settings.secret_deleted", workspace_id=ctx.workspace.id, user_id=ctx.user.id, target=name)
    return {"ok": True}


@router.get("/settings/github/check")
def github_check(ctx: Context = Depends(require("settings:write")), db: Session = Depends(get_db)):
    from ..services.github import GitHubClient
    token = get_secret(db, ctx.workspace.id, "github_token")
    gh = GitHubClient(token)
    try:
        with gh._client() as c:
            r = c.get("/user")
        return {"ok": r.status_code == 200, "status": r.status_code, "login": r.json().get("login") if r.status_code == 200 else None,
                "scopes": r.headers.get("x-oauth-scopes")}
    except NotConfigured as e:
        raise HTTPException(503, str(e))
    except Exception as e:
        raise HTTPException(502, f"GitHub unreachable: {e}")


@router.get("/audit")
def audit_log(limit: int = 200, ctx: Context = Depends(require("audit:read")), db: Session = Depends(get_db)):
    users = {u.id: u.email for u in db.scalars(select(User))}
    rows = db.scalars(select(AuditLog).where(AuditLog.workspace_id == ctx.workspace.id).order_by(AuditLog.id.desc()).limit(min(limit, 1000)))
    return [{"id": a.id, "action": a.action, "user": users.get(a.user_id), "target": a.target, "detail": a.detail,
             "ip": a.ip, "at": a.created_at} for a in rows]
