import hashlib
import logging
import operator
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Alert, AlertRule, Incident, IncidentEvent, utcnow
from .observability import BackendError, NotConfigured, Prometheus

log = logging.getLogger("cloudops.alerting")

RULE_TEMPLATES = {
    "high_cpu": {
        "name": "High CPU usage", "comparator": ">", "threshold": 85, "severity": "sev2",
        "expr": '100 * (1 - avg(rate(node_cpu_seconds_total{mode="idle"}[2m])))',
    },
    "memory_pressure": {
        "name": "Memory pressure", "comparator": ">", "threshold": 90, "severity": "sev2",
        "expr": "100 * (1 - sum(node_memory_MemAvailable_bytes) / sum(node_memory_MemTotal_bytes))",
    },
    "error_rate": {
        "name": "Elevated HTTP 5xx error rate (demo-app)", "comparator": ">", "threshold": 5, "severity": "sev2",
        "expr": '100 * sum(rate(http_requests_total{job="demo-app",status=~"5.."}[2m])) / clamp_min(sum(rate(http_requests_total{job="demo-app"}[2m])), 0.000001)',
    },
    "service_down": {
        "name": "Service down (demo-app)", "comparator": "<", "threshold": 1, "severity": "sev1",
        "expr": 'min(up{job="demo-app"})',
    },
    "high_latency": {
        "name": "High p95 latency (demo-app)", "comparator": ">", "threshold": 500, "severity": "sev3",
        "expr": '1000 * histogram_quantile(0.95, sum by (le) (rate(http_request_duration_seconds_bucket{job="demo-app"}[5m])))',
    },
}

OPS = {">": operator.gt, ">=": operator.ge, "<": operator.lt, "<=": operator.le, "==": operator.eq}
SEVERITIES = ("sev1", "sev2", "sev3", "sev4")


def fingerprint(*parts: str) -> str:
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:32]


def open_incident_for_alert(db: Session, alert: Alert) -> Incident:
    """Attach the alert to an open incident with the same title, or open a new one."""
    inc = db.scalar(select(Incident).where(Incident.workspace_id == alert.workspace_id, Incident.title == alert.title,
                                           Incident.status != "resolved"))
    if inc is None:
        inc = Incident(workspace_id=alert.workspace_id, title=alert.title, severity=alert.severity, status="open",
                       service=alert.labels.get("job", "") if alert.labels else "", summary=alert.description)
        db.add(inc)
        db.flush()
        db.add(IncidentEvent(incident_id=inc.id, kind="created", message=f"Incident opened automatically from alert #{alert.id} ({alert.source})"))
    db.add(IncidentEvent(incident_id=inc.id, kind="alert",
                         message=f"Alert firing: {alert.title} value={alert.value} labels={alert.labels}"))
    alert.incident_id = inc.id
    return inc


def ingest_alert(db: Session, workspace_id: int, *, source: str, title: str, severity: str, labels: dict,
                 value: float | None, description: str, status: str, fp: str, rule_id: int | None = None,
                 auto_incident: bool = True) -> Alert:
    if severity not in SEVERITIES:
        severity = "sev3"
    existing = db.scalar(select(Alert).where(Alert.workspace_id == workspace_id, Alert.fingerprint == fp,
                                             Alert.status == "firing"))
    if status == "resolved":
        if existing:
            existing.status = "resolved"
            existing.ends_at = utcnow()
            if existing.incident_id:
                db.add(IncidentEvent(incident_id=existing.incident_id, kind="alert", message=f"Alert resolved: {title}"))
        db.commit()
        return existing  # type: ignore[return-value]
    if existing:
        existing.value = value
        db.commit()
        return existing
    alert = Alert(workspace_id=workspace_id, rule_id=rule_id, source=source, fingerprint=fp, title=title,
                  severity=severity, status="firing", value=value, labels=labels, description=description)
    db.add(alert)
    db.flush()
    if auto_incident:
        open_incident_for_alert(db, alert)
    db.commit()
    return alert


def evaluate_rule(db: Session, rule: AlertRule, prom: Prometheus | None = None) -> dict:
    prom = prom or Prometheus()
    rule.last_evaluated_at = utcnow()
    try:
        value = prom.scalar(rule.expr)
    except (NotConfigured, BackendError) as e:
        rule.last_error = str(e)
        db.commit()
        return {"rule_id": rule.id, "error": str(e)}
    rule.last_value = value
    rule.last_error = "" if value is not None else "Query returned no data"
    fp = fingerprint("rule", str(rule.id))
    firing = value is not None and OPS[rule.comparator](value, rule.threshold)
    ingest_alert(db, rule.workspace_id, source="rule", title=rule.name, severity=rule.severity,
                 labels={"rule_type": rule.rule_type}, value=value,
                 description=f"{rule.expr} {rule.comparator} {rule.threshold} (observed {value})",
                 status="firing" if firing else "resolved", fp=fp, rule_id=rule.id, auto_incident=rule.auto_incident)
    db.commit()
    return {"rule_id": rule.id, "value": value, "firing": firing}


def evaluate_all(db: Session) -> list[dict]:
    rules = db.scalars(select(AlertRule).where(AlertRule.enabled.is_(True))).all()
    return [evaluate_rule(db, r) for r in rules]


def parse_alertmanager(payload: dict) -> list[dict]:
    out = []
    for a in payload.get("alerts", []):
        labels = a.get("labels", {})
        ann = a.get("annotations", {})
        sev = labels.get("severity", "sev3")
        sev = {"critical": "sev1", "high": "sev2", "warning": "sev3", "info": "sev4"}.get(sev, sev)
        out.append({
            "title": ann.get("summary") or labels.get("alertname", "alert"),
            "severity": sev, "labels": labels, "description": ann.get("description", ""),
            "status": "resolved" if a.get("status") == "resolved" else "firing",
            "fp": a.get("fingerprint") or fingerprint(*(f"{k}={v}" for k, v in sorted(labels.items()))),
            "starts_at": a.get("startsAt"),
        })
    return out


def now() -> datetime:
    return datetime.now(timezone.utc)
