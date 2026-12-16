from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..db import get_db
from ..deps import Context, require
from ..models import SLO, Alert, AlertRule, Application
from ..services.alerting import OPS, RULE_TEMPLATES, SEVERITIES, evaluate_rule
from ..services.observability import Loki, Prometheus, stamp
from .common import backend_call, ws_get

router = APIRouter(prefix="/api", tags=["monitoring & logs"])

PRESETS = {
    "cpu_percent": '100 * (1 - avg(rate(node_cpu_seconds_total{mode="idle"}[2m])))',
    "memory_percent": "100 * (1 - sum(node_memory_MemAvailable_bytes) / sum(node_memory_MemTotal_bytes))",
    "disk_percent": '100 * (1 - sum(node_filesystem_avail_bytes{fstype!~"tmpfs|overlay|squashfs"}) / sum(node_filesystem_size_bytes{fstype!~"tmpfs|overlay|squashfs"}))',
    "net_rx_bytes": 'sum(rate(node_network_receive_bytes_total{device!~"lo"}[2m]))',
    "net_tx_bytes": 'sum(rate(node_network_transmit_bytes_total{device!~"lo"}[2m]))',
    "request_rate": "sum(rate(http_requests_total[2m]))",
    "error_rate_percent": '100 * sum(rate(http_requests_total{status=~"5.."}[2m])) / clamp_min(sum(rate(http_requests_total[2m])), 0.000001)',
    "latency_p95_ms": "1000 * histogram_quantile(0.95, sum by (le) (rate(http_request_duration_seconds_bucket[5m])))",
    "latency_p50_ms": "1000 * histogram_quantile(0.50, sum by (le) (rate(http_request_duration_seconds_bucket[5m])))",
    "containers_running": 'count(time() - container_last_seen{name!=""} < 60)',
    "availability_percent": "100 * avg(up)",
    "k8s_workload_ready_percent": "100 * sum(kube_deployment_status_replicas_available) / clamp_min(sum(kube_deployment_spec_replicas), 1)",
}


def prom() -> Prometheus:
    return Prometheus()


@router.get("/monitoring/status")
def status(ctx: Context = Depends(require("monitoring:read"))):
    p, lk = Prometheus(), Loki()
    from ..config import get_settings
    s = get_settings()
    return {"prometheus": {"configured": p.configured, "url": p.url or None},
            "loki": {"configured": lk.configured, "url": lk.url or None},
            "grafana": {"configured": bool(s.grafana_url), "url": s.grafana_url},
            "otel": {"configured": bool(s.otel_exporter_otlp_endpoint)}}


@router.get("/monitoring/overview")
def overview(ctx: Context = Depends(require("monitoring:read")), p: Prometheus = Depends(prom)):
    """Current values for every preset. Missing series are reported as null with 'no data'."""
    def run():
        out = {}
        for k, expr in PRESETS.items():
            try:
                v = p.scalar(expr)
                out[k] = {"value": None if v is None or v != v else round(v, 3), "expr": expr}
            except Exception as e:  # one failing query must not hide the others
                out[k] = {"value": None, "expr": expr, "error": str(e)}
        return stamp("prometheus", out)
    return backend_call(run)


@router.get("/monitoring/series")
def series(metric: str, minutes: int = 60, ctx: Context = Depends(require("monitoring:read")), p: Prometheus = Depends(prom)):
    if metric not in PRESETS:
        raise HTTPException(404, f"Unknown metric; choose from {list(PRESETS)}")
    minutes = max(5, min(minutes, 24 * 60 * 7))
    return backend_call(lambda: stamp("prometheus", p.query_range(PRESETS[metric], minutes)))


class QueryIn(BaseModel):
    expr: str = Field(min_length=1, max_length=2000)
    minutes: int = Field(default=60, ge=5, le=10080)


@router.post("/monitoring/query")
def adhoc(body: QueryIn, ctx: Context = Depends(require("monitoring:read")), p: Prometheus = Depends(prom)):
    """Ad-hoc PromQL (read-only API)."""
    return backend_call(lambda: stamp("prometheus", p.query_range(body.expr, body.minutes)))


@router.get("/monitoring/containers")
def containers(ctx: Context = Depends(require("monitoring:read")), p: Prometheus = Depends(prom)):
    def run():
        cpu = {s["labels"].get("name"): s["value"] for s in p.query('sum by (name) (rate(container_cpu_usage_seconds_total{name!=""}[2m]))')}
        mem = {s["labels"].get("name"): s["value"] for s in p.query('sum by (name) (container_memory_working_set_bytes{name!=""})')}
        seen = {s["labels"].get("name"): s["timestamp"] - s["value"] for s in p.query('max by (name) (container_last_seen{name!=""})')}
        rows = [{"name": n, "cpu_cores": round(cpu.get(n, 0), 4), "memory_mb": round(mem.get(n, 0) / 1048576, 1),
                 "seconds_since_seen": round(age, 1), "health": "healthy" if age < 60 else "stale"} for n, age in seen.items()]
        return stamp("prometheus/cadvisor", sorted(rows, key=lambda r: -r["cpu_cores"]))
    return backend_call(run)


@router.get("/monitoring/targets")
def targets(ctx: Context = Depends(require("monitoring:read")), p: Prometheus = Depends(prom)):
    return backend_call(lambda: stamp("prometheus", p.targets()))


# ---------------- SLOs ----------------
class SLOIn(BaseModel):
    name: str = Field(min_length=2, max_length=160)
    application_id: int | None = None
    sli_type: str = Field(pattern="^(availability|latency)$")
    target: float = Field(gt=0, lt=100)
    window_days: int = Field(default=30, ge=1, le=90)
    job: str = Field(pattern=r"^[A-Za-z0-9_.:-]{1,120}$")
    latency_threshold_ms: float = Field(default=300, gt=0)


def slo_exprs(s: SLO) -> tuple[str, str]:
    w = f"{s.window_days}d"
    if s.sli_type == "availability":
        good = f'sum(increase(http_requests_total{{job="{s.job}",status!~"5.."}}[{w}]))'
    else:
        le = s.latency_threshold_ms / 1000
        good = f'sum(increase(http_request_duration_seconds_bucket{{job="{s.job}",le="{le:g}"}}[{w}]))'
        # same histogram for numerator and denominator so the ratio is consistent
        return good, f'sum(increase(http_request_duration_seconds_count{{job="{s.job}"}}[{w}]))'
    total = f'sum(increase(http_requests_total{{job="{s.job}"}}[{w}]))'
    return good, total


@router.get("/slos")
def list_slos(ctx: Context = Depends(require("monitoring:read")), db: Session = Depends(get_db), p: Prometheus = Depends(prom)):
    out = []
    for s in db.scalars(select(SLO).where(SLO.workspace_id == ctx.workspace.id)):
        good_e, total_e = slo_exprs(s)
        row = {"id": s.id, "name": s.name, "sli_type": s.sli_type, "target": s.target, "window_days": s.window_days,
               "job": s.job, "latency_threshold_ms": s.latency_threshold_ms, "application_id": s.application_id,
               "sli": None, "error_budget_remaining_percent": None, "status": "no_data", "error": None,
               "good_expr": good_e, "total_expr": total_e}
        try:
            good, total = p.scalar(good_e), p.scalar(total_e)
            if good is not None and total:
                sli = min(100.0, 100 * good / total)
                budget = 100 - s.target
                row["sli"] = round(sli, 4)
                row["error_budget_remaining_percent"] = round(100 * (sli - s.target) / budget, 2)
                row["status"] = "meeting" if sli >= s.target else "breaching"
        except Exception as e:
            row["error"] = str(e)
        out.append(row)
    return out


@router.post("/slos", status_code=201)
def create_slo(body: SLOIn, ctx: Context = Depends(require("alerts:write")), db: Session = Depends(get_db)):
    if body.application_id:
        ws_get(db, Application, body.application_id, ctx)
    s = SLO(workspace_id=ctx.workspace.id, **body.model_dump())
    db.add(s)
    audit.record(db, "slo.created", workspace_id=ctx.workspace.id, user_id=ctx.user.id, target=body.name)
    return {"id": s.id}


@router.delete("/slos/{slo_id}")
def delete_slo(slo_id: int, ctx: Context = Depends(require("alerts:write")), db: Session = Depends(get_db)):
    db.delete(ws_get(db, SLO, slo_id, ctx))
    audit.record(db, "slo.deleted", workspace_id=ctx.workspace.id, user_id=ctx.user.id, target=str(slo_id))
    return {"ok": True}


# ---------------- alert rules & alerts ----------------
class RuleIn(BaseModel):
    name: str = Field(min_length=2, max_length=160)
    rule_type: str = Field(pattern="^(high_cpu|memory_pressure|error_rate|service_down|high_latency|custom)$")
    expr: str | None = Field(default=None, max_length=2000)
    comparator: str | None = None
    threshold: float | None = None
    severity: str | None = None
    enabled: bool = True
    auto_incident: bool = True


def rule_out(r: AlertRule) -> dict:
    return {"id": r.id, "name": r.name, "rule_type": r.rule_type, "expr": r.expr, "comparator": r.comparator,
            "threshold": r.threshold, "severity": r.severity, "enabled": r.enabled, "auto_incident": r.auto_incident,
            "last_evaluated_at": r.last_evaluated_at, "last_value": r.last_value, "last_error": r.last_error}


@router.get("/alert-rules/templates")
def templates(ctx: Context = Depends(require("monitoring:read"))):
    return RULE_TEMPLATES


@router.get("/alert-rules")
def list_rules(ctx: Context = Depends(require("monitoring:read")), db: Session = Depends(get_db)):
    return [rule_out(r) for r in db.scalars(select(AlertRule).where(AlertRule.workspace_id == ctx.workspace.id))]


@router.post("/alert-rules", status_code=201)
def create_rule(body: RuleIn, ctx: Context = Depends(require("alerts:write")), db: Session = Depends(get_db)):
    t = RULE_TEMPLATES.get(body.rule_type, {})
    expr = body.expr or t.get("expr")
    if not expr:
        raise HTTPException(422, "custom rules need an expr")
    comparator = body.comparator or t.get("comparator", ">")
    if comparator not in OPS:
        raise HTTPException(422, f"comparator must be one of {list(OPS)}")
    severity = body.severity or t.get("severity", "sev3")
    if severity not in SEVERITIES:
        raise HTTPException(422, "invalid severity")
    r = AlertRule(workspace_id=ctx.workspace.id, name=body.name, rule_type=body.rule_type, expr=expr,
                  comparator=comparator, threshold=body.threshold if body.threshold is not None else t.get("threshold", 0),
                  severity=severity, enabled=body.enabled, auto_incident=body.auto_incident)
    db.add(r)
    db.flush()
    audit.record(db, "alert_rule.created", workspace_id=ctx.workspace.id, user_id=ctx.user.id, target=r.name)
    return rule_out(r)


@router.patch("/alert-rules/{rule_id}")
def update_rule(rule_id: int, body: RuleIn, ctx: Context = Depends(require("alerts:write")), db: Session = Depends(get_db)):
    r = ws_get(db, AlertRule, rule_id, ctx)
    r.name, r.enabled, r.auto_incident = body.name, body.enabled, body.auto_incident
    if body.expr:
        r.expr = body.expr
    if body.comparator in OPS:
        r.comparator = body.comparator
    if body.threshold is not None:
        r.threshold = body.threshold
    if body.severity in SEVERITIES:
        r.severity = body.severity
    audit.record(db, "alert_rule.updated", workspace_id=ctx.workspace.id, user_id=ctx.user.id, target=r.name)
    return rule_out(r)


@router.delete("/alert-rules/{rule_id}")
def delete_rule(rule_id: int, ctx: Context = Depends(require("alerts:write")), db: Session = Depends(get_db)):
    r = ws_get(db, AlertRule, rule_id, ctx)
    db.delete(r)
    audit.record(db, "alert_rule.deleted", workspace_id=ctx.workspace.id, user_id=ctx.user.id, target=r.name)
    return {"ok": True}


@router.post("/alert-rules/{rule_id}/evaluate")
def eval_rule(rule_id: int, ctx: Context = Depends(require("alerts:write")), db: Session = Depends(get_db)):
    return evaluate_rule(db, ws_get(db, AlertRule, rule_id, ctx))


@router.get("/alerts")
def list_alerts(status: str | None = None, ctx: Context = Depends(require("monitoring:read")), db: Session = Depends(get_db)):
    q = select(Alert).where(Alert.workspace_id == ctx.workspace.id)
    if status:
        q = q.where(Alert.status == status)
    return [{"id": a.id, "title": a.title, "severity": a.severity, "status": a.status, "source": a.source, "value": a.value,
             "labels": a.labels, "description": a.description, "starts_at": a.starts_at, "ends_at": a.ends_at,
             "incident_id": a.incident_id} for a in db.scalars(q.order_by(Alert.id.desc()).limit(300))]


# ---------------- logs (Loki) ----------------
class LogQuery(BaseModel):
    query: str = Field(default='{job=~".+"}', max_length=2000)
    minutes: int = Field(default=60, ge=1, le=10080)
    limit: int = Field(default=200, ge=1, le=2000)
    contains: str | None = Field(default=None, max_length=200)


@router.post("/logs/query")
def query_logs(body: LogQuery, ctx: Context = Depends(require("logs:read"))):
    lk = Loki()
    q = body.query
    if body.contains:
        safe = body.contains.replace("\\", "\\\\").replace('"', '\\"')
        q = f'{q} |= "{safe}"'
    return backend_call(lambda: stamp("loki", lk.query_range(q, body.minutes, body.limit)))


@router.get("/logs/labels")
def log_labels(name: str | None = None, ctx: Context = Depends(require("logs:read"))):
    lk = Loki()
    return backend_call(lambda: lk.labels(name))
