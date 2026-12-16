from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import audit
from ..config import get_settings
from ..db import get_db
from ..deps import Context, require
from ..models import Application, Resource, utcnow
from ..services.k8s import KubeService
from ..services.observability import BackendError, NotConfigured, Prometheus
from .common import ws_get

router = APIRouter(prefix="/api/inventory", tags=["inventory"])

KINDS = ("application", "container", "cluster", "namespace", "pod", "deployment", "service", "node", "database",
         "storage", "cloud")


class ResourceIn(BaseModel):
    kind: str = Field(pattern="^(database|storage|cloud|service|application)$")
    name: str = Field(min_length=1, max_length=255)
    external_id: str = Field(min_length=1, max_length=500, description="Host/endpoint/ARN identifying the resource")
    project: str = Field(default="default", max_length=120)
    environment: str = Field(default="", max_length=60)
    status: str = Field(default="unknown", max_length=60)
    health: str = Field(default="unknown", pattern="^(healthy|degraded|unhealthy|unknown)$")
    meta: dict = {}


def res_out(r: Resource) -> dict:
    return {"id": r.id, "kind": r.kind, "name": r.name, "provider": r.provider, "external_id": r.external_id,
            "status": r.status, "health": r.health, "project": r.project, "environment": r.environment,
            "meta": r.meta, "last_updated": r.last_updated, "created_at": r.created_at}


def upsert(db: Session, ws_id: int, kind: str, provider: str, external_id: str, **fields) -> Resource:
    r = db.scalar(select(Resource).where(Resource.workspace_id == ws_id, Resource.kind == kind,
                                         Resource.provider == provider, Resource.external_id == external_id))
    if r is None:
        r = Resource(workspace_id=ws_id, kind=kind, provider=provider, external_id=external_id, name=fields.get("name", external_id))
        db.add(r)
    for k, v in fields.items():
        setattr(r, k, v)
    r.last_updated = utcnow()
    return r


def mark_missing(db: Session, ws_id: int, provider: str, kinds: tuple, seen: set[tuple]) -> int:
    n = 0
    for r in db.scalars(select(Resource).where(Resource.workspace_id == ws_id, Resource.provider == provider,
                                               Resource.kind.in_(kinds))):
        if (r.kind, r.external_id) not in seen and r.status != "not_found":
            r.status, r.health, r.last_updated = "not_found", "unknown", utcnow()
            n += 1
    return n


@router.get("")
def list_resources(kind: str | None = None, provider: str | None = None, q: str | None = None,
                   ctx: Context = Depends(require("read")), db: Session = Depends(get_db)):
    stmt = select(Resource).where(Resource.workspace_id == ctx.workspace.id)
    if kind:
        stmt = stmt.where(Resource.kind == kind)
    if provider:
        stmt = stmt.where(Resource.provider == provider)
    if q:
        stmt = stmt.where(Resource.name.ilike(f"%{q}%"))
    rows = [res_out(r) for r in db.scalars(stmt.order_by(Resource.kind, Resource.name).limit(2000))]
    apps = db.scalars(select(Application).where(Application.workspace_id == ctx.workspace.id)).all()
    if kind in (None, "application"):
        rows = [{"id": f"app-{a.id}", "kind": "application", "name": a.name, "provider": "cloudops",
                 "external_id": a.repo_full_name or a.name, "status": a.current_version or "registered", "health": "unknown",
                 "project": a.project, "environment": "", "meta": {"repo": a.repo_full_name, "namespace": a.k8s_namespace},
                 "last_updated": a.created_at, "created_at": a.created_at} for a in apps] + rows
    return rows


@router.get("/summary")
def summary(ctx: Context = Depends(require("read")), db: Session = Depends(get_db)):
    rows = db.execute(select(Resource.kind, Resource.health, func.count()).where(Resource.workspace_id == ctx.workspace.id)
                      .group_by(Resource.kind, Resource.health)).all()
    out: dict[str, dict] = {}
    for kind, health, n in rows:
        out.setdefault(kind, {"total": 0})
        out[kind]["total"] += n
        out[kind][health] = n
    last = db.scalar(select(func.max(Resource.last_updated)).where(Resource.workspace_id == ctx.workspace.id))
    return {"by_kind": out, "last_sync": last}


@router.post("", status_code=201)
def register(body: ResourceIn, ctx: Context = Depends(require("inventory:write")), db: Session = Depends(get_db)):
    r = upsert(db, ctx.workspace.id, body.kind, "manual", body.external_id, name=body.name, project=body.project,
               environment=body.environment, status=body.status, health=body.health, meta=body.meta)
    db.flush()
    audit.record(db, "inventory.registered", workspace_id=ctx.workspace.id, user_id=ctx.user.id, target=f"{body.kind}:{body.name}")
    return res_out(r)


@router.delete("/{res_id}")
def delete(res_id: int, ctx: Context = Depends(require("inventory:write")), db: Session = Depends(get_db)):
    r = ws_get(db, Resource, res_id, ctx)
    db.delete(r)
    audit.record(db, "inventory.removed", workspace_id=ctx.workspace.id, user_id=ctx.user.id, target=f"{r.kind}:{r.name}")
    return {"ok": True}


def sync_kubernetes(db: Session, ws_id: int, k: KubeService) -> dict:
    seen: set[tuple] = set()
    ov = k.overview()
    cluster_id = k.settings.kube_context or "in-cluster"
    upsert(db, ws_id, "cluster", "kubernetes", cluster_id, name=cluster_id, status=ov["server_version"],
           health="healthy" if ov["nodes_ready"] == ov["nodes"] else "degraded", meta=ov)
    seen.add(("cluster", cluster_id))
    for n in k.namespaces():
        upsert(db, ws_id, "namespace", "kubernetes", n["name"], name=n["name"], status=n["status"] or "", health="healthy", meta=n)
        seen.add(("namespace", n["name"]))
    try:
        for n in k.nodes():
            upsert(db, ws_id, "node", "kubernetes", n["name"], name=n["name"], status="Ready" if n["ready"] else "NotReady",
                   health="healthy" if n["ready"] and not n["pressure"] else "unhealthy", meta=n)
            seen.add(("node", n["name"]))
    except PermissionError:
        pass  # least-privilege accounts may not list nodes
    for p in k.pods(None):
        eid = f"{p['namespace']}/{p['name']}"
        upsert(db, ws_id, "pod", "kubernetes", eid, name=p["name"], status=p["phase"], health=p["health"],
               environment=p["namespace"], meta={k2: p[k2] for k2 in ("ready", "restarts", "node", "waiting_reasons", "containers")})
        seen.add(("pod", eid))
    for d in k.deployments(None):
        eid = f"{d['namespace']}/{d['name']}"
        upsert(db, ws_id, "deployment", "kubernetes", eid, name=d["name"], status=f"{d['ready_replicas']}/{d['replicas']} ready",
               health=d["health"], environment=d["namespace"], meta={"images": d["images"], "replicas": d["replicas"]})
        seen.add(("deployment", eid))
    for s in k.services(None):
        eid = f"{s['namespace']}/{s['name']}"
        upsert(db, ws_id, "service", "kubernetes", eid, name=s["name"], status=s["type"], health="healthy",
               environment=s["namespace"], meta={"cluster_ip": s["cluster_ip"], "ports": s["ports"], "dns": s["dns"]})
        seen.add(("service", eid))
    missing = mark_missing(db, ws_id, "kubernetes", ("cluster", "namespace", "node", "pod", "deployment", "service"), seen)
    return {"synced": len(seen), "marked_missing": missing}


def sync_docker(db: Session, ws_id: int, prom: Prometheus) -> dict:
    """Docker containers as seen by cAdvisor (scraped by Prometheus) – no Docker socket access needed."""
    seen: set[tuple] = set()
    last_seen = prom.query('container_last_seen{name!=""}')
    cpu = {s["labels"].get("name"): s["value"] for s in prom.query('rate(container_cpu_usage_seconds_total{name!=""}[2m])')}
    mem = {s["labels"].get("name"): s["value"] for s in prom.query('container_memory_working_set_bytes{name!=""}')}
    for s in last_seen:
        lb = s["labels"]
        name = lb.get("name")
        age = s["timestamp"] - s["value"]
        upsert(db, ws_id, "container", "docker", name, name=name, status="running" if age < 60 else "stale",
               health="healthy" if age < 60 else "unknown",
               project=lb.get("container_label_cloudops_project") or lb.get("container_label_com_docker_compose_project", "default"),
               environment=lb.get("container_label_cloudops_environment", ""),
               meta={"image": lb.get("image"), "cpu_cores": round(cpu.get(name, 0), 4),
                     "memory_mb": round(mem.get(name, 0) / 1024 / 1024, 1), "source": "cadvisor via prometheus"})
        seen.add(("container", name))
    missing = mark_missing(db, ws_id, "docker", ("container",), seen)
    return {"synced": len(seen), "marked_missing": missing}


def sync_aws(db: Session, ws_id: int) -> dict:
    s = get_settings()
    if not s.aws_enabled:
        raise NotConfigured("AWS integration disabled (set AWS_ENABLED=true and configure an AWS profile/role)")
    import boto3

    session = boto3.Session(profile_name=s.aws_profile, region_name=s.aws_region) if s.aws_profile else boto3.Session(region_name=s.aws_region)
    seen = set()
    for res in session.client("ec2").describe_instances().get("Reservations", []):
        for i in res["Instances"]:
            tags = {t["Key"]: t["Value"] for t in i.get("Tags", [])}
            state = i["State"]["Name"]
            upsert(db, ws_id, "cloud", "aws", i["InstanceId"], name=tags.get("Name", i["InstanceId"]), status=state,
                   health="healthy" if state == "running" else "unknown", project=tags.get("project", "default"),
                   environment=tags.get("environment", ""), meta={"type": i["InstanceType"], "service": "ec2", "az": i["Placement"]["AvailabilityZone"]})
            seen.add(("cloud", i["InstanceId"]))
    for b in session.client("s3").list_buckets().get("Buckets", []):
        upsert(db, ws_id, "storage", "aws", b["Name"], name=b["Name"], status="exists", health="unknown", meta={"service": "s3"})
        seen.add(("storage", b["Name"]))
    for d in session.client("rds").describe_db_instances().get("DBInstances", []):
        upsert(db, ws_id, "database", "aws", d["DBInstanceArn"], name=d["DBInstanceIdentifier"], status=d["DBInstanceStatus"],
               health="healthy" if d["DBInstanceStatus"] == "available" else "degraded", meta={"engine": d["Engine"], "class": d["DBInstanceClass"]})
        seen.add(("database", d["DBInstanceArn"]))
    return {"synced": len(seen), "marked_missing": mark_missing(db, ws_id, "aws", ("cloud", "storage", "database"), seen)}


@router.post("/sync/{source}")
def sync(source: str, ctx: Context = Depends(require("inventory:write")), db: Session = Depends(get_db)):
    try:
        if source == "kubernetes":
            res = sync_kubernetes(db, ctx.workspace.id, KubeService())
        elif source == "docker":
            res = sync_docker(db, ctx.workspace.id, Prometheus())
        elif source == "aws":
            res = sync_aws(db, ctx.workspace.id)
        else:
            raise HTTPException(404, "source must be kubernetes, docker or aws")
    except NotConfigured as e:
        raise HTTPException(503, {"error": "not_configured", "message": str(e)})
    except (BackendError, PermissionError) as e:
        raise HTTPException(502, {"error": "backend_error", "message": str(e)})
    audit.record(db, f"inventory.sync.{source}", workspace_id=ctx.workspace.id, user_id=ctx.user.id, detail=res)
    return res
