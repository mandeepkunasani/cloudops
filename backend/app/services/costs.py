"""Cost analytics.

Data sources, always labelled in API responses and the UI:
  * "estimate:prometheus" – real CPU/memory usage from Prometheus (cAdvisor) x the workspace rate card.
  * "aws:cost-explorer"   – real billing data, only when AWS integration is configured.
  * "synthetic"           – generated demo history; never mixed silently with real data.
"""
import math
import random
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import Budget, CostSnapshot, Workspace
from .observability import Prometheus

DEFAULT_RATES = {"cpu_core_hour": 0.0416, "memory_gb_hour": 0.0052, "storage_gb_month": 0.10, "currency": "USD"}

CPU_EXPR = ('sum by (container_label_cloudops_project, container_label_cloudops_environment, name) '
            '(rate(container_cpu_usage_seconds_total{name!=""}[5m]))')
MEM_EXPR = ('sum by (container_label_cloudops_project, container_label_cloudops_environment, name) '
            '(container_memory_working_set_bytes{name!=""})')


def rates(ws: Workspace) -> dict:
    return {**DEFAULT_RATES, **(ws.settings or {}).get("cost_rates", {})}


def collect_estimate(db: Session, ws: Workspace, prom: Prometheus | None = None, hours: float = 1.0) -> int:
    """Take one snapshot of current usage and price it with the rate card. Returns rows written."""
    prom = prom or Prometheus()
    r = rates(ws)
    cpu = prom.query(CPU_EXPR)
    mem = prom.query(MEM_EXPR)
    usage: dict[tuple, dict] = defaultdict(lambda: {"cpu": 0.0, "mem": 0.0})
    for s in cpu:
        lb = s["labels"]
        usage[(lb.get("container_label_cloudops_project") or "unlabelled", lb.get("container_label_cloudops_environment") or "", lb.get("name", ""))]["cpu"] += s["value"]
    for s in mem:
        lb = s["labels"]
        usage[(lb.get("container_label_cloudops_project") or "unlabelled", lb.get("container_label_cloudops_environment") or "", lb.get("name", ""))]["mem"] += s["value"] / 1024**3
    start = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    n = 0
    for (project, env, name), u in usage.items():
        cost = u["cpu"] * hours * r["cpu_core_hour"] + u["mem"] * hours * r["memory_gb_hour"]
        db.add(CostSnapshot(workspace_id=ws.id, period_start=start, period_hours=hours, project=project,
                            environment=env, resource=name, cpu_core_hours=u["cpu"] * hours,
                            memory_gb_hours=u["mem"] * hours, cost=round(cost, 6), data_source="estimate:prometheus"))
        n += 1
    db.commit()
    return n


def generate_synthetic(db: Session, ws: Workspace, days: int = 30, seed: int = 7) -> int:
    """Labelled synthetic history for demos (data_source='synthetic')."""
    rng = random.Random(seed)
    db.query(CostSnapshot).filter(CostSnapshot.workspace_id == ws.id, CostSnapshot.data_source == "synthetic").delete()
    r = rates(ws)
    combos = [("storefront", "production", 2.0), ("storefront", "staging", 0.6), ("payments", "production", 1.4),
              ("analytics", "production", 3.0), ("analytics", "development", 0.4)]
    start = (datetime.now(timezone.utc) - timedelta(days=days)).replace(hour=0, minute=0, second=0, microsecond=0)
    n = 0
    for d in range(days):
        day = start + timedelta(days=d)
        for project, env, base in combos:
            cpu = base * 24 * (1 + 0.15 * math.sin(d / 3) + rng.uniform(-0.05, 0.05))
            if project == "analytics" and d == days - 4:
                cpu *= 2.6  # visible anomaly
            mem = cpu * 2.2
            cost = cpu * r["cpu_core_hour"] + mem * r["memory_gb_hour"]
            db.add(CostSnapshot(workspace_id=ws.id, period_start=day, period_hours=24, project=project, environment=env,
                                resource=f"{project}-{env}", cpu_core_hours=cpu, memory_gb_hours=mem,
                                cost=round(cost, 4), data_source="synthetic"))
            n += 1
    db.commit()
    return n


def summarize(db: Session, ws: Workspace, days: int = 30, source: str | None = None) -> dict:
    since = datetime.now(timezone.utc) - timedelta(days=days)
    q = select(CostSnapshot).where(CostSnapshot.workspace_id == ws.id, CostSnapshot.period_start >= since)
    if source:
        q = q.where(CostSnapshot.data_source == source)
    rows = db.scalars(q).all()
    by_project: dict[str, float] = defaultdict(float)
    by_env: dict[str, float] = defaultdict(float)
    by_day: dict[str, float] = defaultdict(float)
    sources = set()
    cpu = mem = 0.0
    for r in rows:
        by_project[r.project] += r.cost
        by_env[r.environment or "unlabelled"] += r.cost
        by_day[r.period_start.date().isoformat()] += r.cost
        cpu += r.cpu_core_hours
        mem += r.memory_gb_hours
        sources.add(r.data_source)
    trend = [{"date": k, "cost": round(v, 4)} for k, v in sorted(by_day.items())]
    total = sum(by_project.values())
    # anomaly: day cost > mean + 2.5 std of the trailing window
    anomalies = []
    vals = [t["cost"] for t in trend]
    for i, t in enumerate(trend):
        window = vals[max(0, i - 7):i]
        if len(window) >= 5:
            mean = sum(window) / len(window)
            std = (sum((v - mean) ** 2 for v in window) / len(window)) ** 0.5
            if std > 0 and t["cost"] > mean + 2.5 * std:
                anomalies.append({"date": t["date"], "cost": t["cost"], "baseline": round(mean, 4),
                                  "reason": f"{t['cost']:.2f} vs 7-day mean {mean:.2f} (>2.5σ)"})
    days_seen = max(1, len(trend))
    projected = total / days_seen * 30
    budgets = []
    for b in db.scalars(select(Budget).where(Budget.workspace_id == ws.id)).all():
        if b.scope == "total":
            spent = total
        elif b.scope == "project":
            spent = by_project.get(b.scope_value, 0)
        else:
            spent = by_env.get(b.scope_value, 0)
        proj = spent / days_seen * 30
        budgets.append({"id": b.id, "scope": b.scope, "scope_value": b.scope_value, "monthly_amount": b.monthly_amount,
                        "spent": round(spent, 2), "projected": round(proj, 2),
                        "status": "exceeded" if spent > b.monthly_amount else ("at_risk" if proj > b.monthly_amount else "ok")})
    return {
        "currency": rates(ws)["currency"], "rates": rates(ws), "data_sources": sorted(sources),
        "is_estimate": all(s != "aws:cost-explorer" for s in sources),
        "is_synthetic": "synthetic" in sources,
        "total": round(total, 2), "projected_monthly": round(projected, 2),
        "cpu_core_hours": round(cpu, 2), "memory_gb_hours": round(mem, 2),
        "by_project": [{"name": k, "cost": round(v, 2)} for k, v in sorted(by_project.items(), key=lambda x: -x[1])],
        "by_environment": [{"name": k, "cost": round(v, 2)} for k, v in sorted(by_env.items(), key=lambda x: -x[1])],
        "trend": trend, "anomalies": anomalies, "budgets": budgets, "rows": len(rows),
    }


def aws_cost_explorer(days: int = 30) -> list[dict]:
    """Real billing via AWS Cost Explorer using the standard credential chain (no stored keys)."""
    s = get_settings()
    if not s.aws_enabled:
        raise RuntimeError("AWS integration disabled (AWS_ENABLED=false)")
    import boto3  # optional dependency

    session = boto3.Session(profile_name=s.aws_profile) if s.aws_profile else boto3.Session()
    ce = session.client("ce", region_name="us-east-1")
    end = datetime.now(timezone.utc).date()
    start = end - timedelta(days=days)
    r = ce.get_cost_and_usage(TimePeriod={"Start": start.isoformat(), "End": end.isoformat()}, Granularity="DAILY",
                              Metrics=["UnblendedCost"], GroupBy=[{"Type": "TAG", "Key": "project"}])
    out = []
    for day in r.get("ResultsByTime", []):
        for g in day.get("Groups", []):
            out.append({"date": day["TimePeriod"]["Start"], "project": g["Keys"][0].split("$")[-1] or "untagged",
                        "cost": float(g["Metrics"]["UnblendedCost"]["Amount"])})
    return out
