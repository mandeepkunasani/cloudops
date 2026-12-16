from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..db import get_db
from ..deps import Context, require
from ..models import Alert, Incident, IncidentEvent, Membership, User, utcnow
from ..services.alerting import SEVERITIES
from .common import ws_get

router = APIRouter(prefix="/api/incidents", tags=["incidents"])

TRANSITIONS = {
    "open": {"acknowledged", "investigating", "resolved"},
    "acknowledged": {"investigating", "resolved"},
    "investigating": {"resolved"},
    "resolved": {"investigating"},  # reopen
}


class IncidentIn(BaseModel):
    title: str = Field(min_length=3, max_length=255)
    severity: str = Field(pattern="^sev[1-4]$")
    service: str = Field(default="", max_length=160)
    summary: str = Field(default="", max_length=5000)


class NoteIn(BaseModel):
    message: str = Field(min_length=1, max_length=5000)


class AssignIn(BaseModel):
    user_id: int


class StatusIn(BaseModel):
    status: str


class ResolveIn(BaseModel):
    resolution: str = Field(min_length=3, max_length=5000)
    root_cause: str = Field(default="", max_length=5000)


class PostmortemIn(BaseModel):
    summary: str | None = Field(default=None, max_length=10000)
    root_cause: str | None = Field(default=None, max_length=10000)
    resolution: str | None = Field(default=None, max_length=10000)
    action_items: list[str] | None = None


def out(i: Incident, db: Session, full: bool = False) -> dict:
    assignee = db.get(User, i.assignee_id) if i.assignee_id else None
    r = {"id": i.id, "title": i.title, "severity": i.severity, "status": i.status, "service": i.service,
         "assignee": {"id": assignee.id, "email": assignee.email} if assignee else None, "created_at": i.created_at,
         "acknowledged_at": i.acknowledged_at, "resolved_at": i.resolved_at, "summary": i.summary,
         "root_cause": i.root_cause, "resolution": i.resolution, "action_items": i.action_items,
         "time_to_ack_minutes": round((i.acknowledged_at - i.created_at).total_seconds() / 60, 1) if i.acknowledged_at else None,
         "time_to_resolve_minutes": round((i.resolved_at - i.created_at).total_seconds() / 60, 1) if i.resolved_at else None}
    if full:
        users = {u.id: u.email for u in db.scalars(select(User))}
        r["timeline"] = [{"id": e.id, "kind": e.kind, "message": e.message, "user": users.get(e.user_id),
                          "at": e.created_at} for e in i.events]
        r["alerts"] = [{"id": a.id, "title": a.title, "status": a.status, "value": a.value, "starts_at": a.starts_at,
                        "ends_at": a.ends_at, "source": a.source} for a in db.scalars(select(Alert).where(Alert.incident_id == i.id))]
    return r


def ev(db: Session, i: Incident, kind: str, msg: str, user_id: int | None) -> None:
    db.add(IncidentEvent(incident_id=i.id, kind=kind, message=msg, user_id=user_id))


@router.get("")
def list_incidents(status: str | None = None, ctx: Context = Depends(require("incident:read")), db: Session = Depends(get_db)):
    q = select(Incident).where(Incident.workspace_id == ctx.workspace.id)
    if status:
        q = q.where(Incident.status == status)
    return [out(i, db) for i in db.scalars(q.order_by(Incident.id.desc()).limit(300))]


@router.post("", status_code=201)
def create(body: IncidentIn, ctx: Context = Depends(require("incident:write")), db: Session = Depends(get_db)):
    i = Incident(workspace_id=ctx.workspace.id, created_by=ctx.user.id, **body.model_dump())
    db.add(i)
    db.flush()
    ev(db, i, "created", f"Incident declared by {ctx.user.email}", ctx.user.id)
    audit.record(db, "incident.created", workspace_id=ctx.workspace.id, user_id=ctx.user.id, target=str(i.id))
    return out(i, db, True)


@router.get("/{inc_id}")
def get(inc_id: int, ctx: Context = Depends(require("incident:read")), db: Session = Depends(get_db)):
    return out(ws_get(db, Incident, inc_id, ctx), db, True)


@router.post("/{inc_id}/acknowledge")
def acknowledge(inc_id: int, ctx: Context = Depends(require("incident:write")), db: Session = Depends(get_db)):
    i = ws_get(db, Incident, inc_id, ctx)
    if i.status != "open":
        raise HTTPException(409, f"Cannot acknowledge an incident in status '{i.status}'")
    i.status, i.acknowledged_at = "acknowledged", utcnow()
    if i.assignee_id is None:
        i.assignee_id = ctx.user.id
    ev(db, i, "ack", f"Acknowledged by {ctx.user.email}", ctx.user.id)
    db.commit()
    return out(i, db, True)


@router.post("/{inc_id}/assign")
def assign(inc_id: int, body: AssignIn, ctx: Context = Depends(require("incident:write")), db: Session = Depends(get_db)):
    i = ws_get(db, Incident, inc_id, ctx)
    m = db.scalar(select(Membership).where(Membership.user_id == body.user_id, Membership.workspace_id == ctx.workspace.id))
    if m is None or m.role == "viewer":
        raise HTTPException(422, "Assignee must be a non-viewer member of this workspace")
    i.assignee_id = body.user_id
    ev(db, i, "assign", f"Assigned to {m.user.email} by {ctx.user.email}", ctx.user.id)
    db.commit()
    return out(i, db, True)


@router.post("/{inc_id}/notes")
def note(inc_id: int, body: NoteIn, ctx: Context = Depends(require("incident:write")), db: Session = Depends(get_db)):
    i = ws_get(db, Incident, inc_id, ctx)
    ev(db, i, "note", body.message, ctx.user.id)
    db.commit()
    return out(i, db, True)


@router.post("/{inc_id}/status")
def set_status(inc_id: int, body: StatusIn, ctx: Context = Depends(require("incident:write")), db: Session = Depends(get_db)):
    i = ws_get(db, Incident, inc_id, ctx)
    if body.status == "resolved":
        raise HTTPException(422, "Use /resolve with a resolution summary")
    if body.status not in TRANSITIONS.get(i.status, set()):
        raise HTTPException(409, f"Invalid transition {i.status} → {body.status}")
    if body.status == "investigating" and i.status == "resolved":
        i.resolved_at = None
        ev(db, i, "status", f"Reopened by {ctx.user.email}", ctx.user.id)
    if i.acknowledged_at is None:
        i.acknowledged_at = utcnow()
    ev(db, i, "status", f"{i.status} → {body.status}", ctx.user.id)
    i.status = body.status
    db.commit()
    return out(i, db, True)


@router.post("/{inc_id}/resolve")
def resolve(inc_id: int, body: ResolveIn, ctx: Context = Depends(require("incident:write")), db: Session = Depends(get_db)):
    i = ws_get(db, Incident, inc_id, ctx)
    if i.status == "resolved":
        raise HTTPException(409, "Already resolved")
    i.status, i.resolved_at, i.resolution = "resolved", utcnow(), body.resolution
    if body.root_cause:
        i.root_cause = body.root_cause
    if i.acknowledged_at is None:
        i.acknowledged_at = i.resolved_at
    ev(db, i, "resolved", f"Resolved by {ctx.user.email}: {body.resolution}", ctx.user.id)
    audit.record(db, "incident.resolved", workspace_id=ctx.workspace.id, user_id=ctx.user.id, target=str(i.id))
    return out(i, db, True)


@router.patch("/{inc_id}")
def update(inc_id: int, body: PostmortemIn, ctx: Context = Depends(require("incident:write")), db: Session = Depends(get_db)):
    i = ws_get(db, Incident, inc_id, ctx)
    for k, v in body.model_dump(exclude_none=True).items():
        setattr(i, k, v)
    db.commit()
    return out(i, db, True)


@router.patch("/{inc_id}/severity")
def severity(inc_id: int, body: StatusIn, ctx: Context = Depends(require("incident:write")), db: Session = Depends(get_db)):
    i = ws_get(db, Incident, inc_id, ctx)
    if body.status not in SEVERITIES:
        raise HTTPException(422, "severity must be sev1..sev4")
    ev(db, i, "severity", f"Severity {i.severity} → {body.status}", ctx.user.id)
    i.severity = body.status
    db.commit()
    return out(i, db, True)


@router.get("/{inc_id}/report", response_class=PlainTextResponse)
def report(inc_id: int, ctx: Context = Depends(require("incident:read")), db: Session = Depends(get_db)):
    """Post-incident report (Markdown) built only from recorded facts."""
    d = out(ws_get(db, Incident, inc_id, ctx), db, True)
    lines = [f"# Post-incident report: {d['title']}", "",
             f"- **Incident:** #{d['id']}  |  **Severity:** {d['severity']}  |  **Status:** {d['status']}",
             f"- **Service:** {d['service'] or 'n/a'}",
             f"- **Opened:** {d['created_at']}", f"- **Acknowledged:** {d['acknowledged_at'] or '—'} (TTA {d['time_to_ack_minutes']} min)",
             f"- **Resolved:** {d['resolved_at'] or '—'} (TTR {d['time_to_resolve_minutes']} min)",
             f"- **Owner:** {d['assignee']['email'] if d['assignee'] else 'unassigned'}", "",
             "## Summary", d["summary"] or "_Not written yet._", "", "## Root cause", d["root_cause"] or "_Not determined yet._", "",
             "## Resolution", d["resolution"] or "_Not resolved yet._", "", "## Related alerts"]
    lines += [f"- #{a['id']} {a['title']} ({a['source']}) value={a['value']} {a['starts_at']} → {a['ends_at'] or 'firing'}" for a in d["alerts"]] or ["- none"]
    lines += ["", "## Timeline"]
    lines += [f"- `{e['at']}` **{e['kind']}** {('(' + e['user'] + ') ') if e['user'] else ''}{e['message']}" for e in d["timeline"]]
    lines += ["", "## Action items"] + ([f"- [ ] {a}" for a in d["action_items"]] or ["- none recorded"])
    return "\n".join(lines) + "\n"
