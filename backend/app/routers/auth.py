import re

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..db import get_db
from ..deps import Context, client_ip, get_context, get_current_user, require
from ..models import ROLES, Membership, User, Workspace
from ..security import create_access_token, hash_password, verify_password

router = APIRouter(prefix="/api", tags=["auth & team"])

# Plain pattern check (EmailStr rejects reserved TLDs such as .local used by the demo accounts)
EMAIL = r"^[^@\s]{1,64}@[A-Za-z0-9.-]{1,190}\.[A-Za-z]{2,24}$"


class LoginIn(BaseModel):
    email: str = Field(pattern=EMAIL, max_length=255)
    password: str = Field(min_length=1, max_length=200)


def _strong(p: str) -> str:
    if len(p) < 10 or not re.search(r"[A-Z]", p) or not re.search(r"[a-z]", p) or not re.search(r"\d", p):
        raise ValueError("Password must be 10+ chars with upper, lower case letters and a digit")
    return p


@router.post("/auth/login")
def login(body: LoginIn, request: Request, db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.email == body.email.lower()))
    if not user or not user.is_active or not verify_password(body.password, user.password_hash):
        audit.record(db, "auth.login_failed", detail={"email": body.email}, ip=client_ip(request))
        raise HTTPException(401, "Invalid email or password")
    audit.record(db, "auth.login", user_id=user.id, ip=client_ip(request))
    return {"access_token": create_access_token(user.id), "token_type": "bearer"}


@router.get("/auth/me")
def me(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if user.is_super_admin:
        workspaces = [{"id": w.id, "name": w.name, "slug": w.slug, "role": "super_admin"}
                      for w in db.scalars(select(Workspace).order_by(Workspace.id))]
    else:
        workspaces = [{"id": m.workspace.id, "name": m.workspace.name, "slug": m.workspace.slug, "role": m.role}
                      for m in user.memberships]
    return {"id": user.id, "email": user.email, "full_name": user.full_name, "is_super_admin": user.is_super_admin,
            "workspaces": workspaces}


class PasswordIn(BaseModel):
    current_password: str
    new_password: str

    @field_validator("new_password")
    @classmethod
    def _check(cls, v: str) -> str:
        return _strong(v)


@router.post("/auth/change-password")
def change_password(body: PasswordIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if not verify_password(body.current_password, user.password_hash):
        raise HTTPException(400, "Current password incorrect")
    user.password_hash = hash_password(body.new_password)
    audit.record(db, "auth.password_changed", user_id=user.id)
    return {"ok": True}


# ---------------- team & access ----------------
class UserIn(BaseModel):
    email: str = Field(pattern=EMAIL, max_length=255)
    full_name: str = Field(default="", max_length=255)
    password: str
    role: str = "viewer"

    @field_validator("password")
    @classmethod
    def _check(cls, v: str) -> str:
        return _strong(v)


class RoleIn(BaseModel):
    role: str


@router.get("/team")
def list_team(ctx: Context = Depends(require("team:read")), db: Session = Depends(get_db)):
    rows = db.scalars(select(Membership).where(Membership.workspace_id == ctx.workspace.id)).all()
    return [{"user_id": m.user.id, "email": m.user.email, "full_name": m.user.full_name, "role": m.role,
             "is_active": m.user.is_active, "is_super_admin": m.user.is_super_admin} for m in rows]


@router.post("/team", status_code=201)
def add_member(body: UserIn, request: Request, ctx: Context = Depends(require("team:write")), db: Session = Depends(get_db)):
    if body.role not in ROLES or body.role == "super_admin":
        raise HTTPException(422, f"role must be one of {ROLES[1:]}")
    user = db.scalar(select(User).where(User.email == body.email.lower()))
    if user is None:
        user = User(email=body.email.lower(), full_name=body.full_name, password_hash=hash_password(body.password))
        db.add(user)
        db.flush()
    if db.scalar(select(Membership).where(Membership.user_id == user.id, Membership.workspace_id == ctx.workspace.id)):
        raise HTTPException(409, "User already in workspace")
    db.add(Membership(user_id=user.id, workspace_id=ctx.workspace.id, role=body.role))
    audit.record(db, "team.member_added", workspace_id=ctx.workspace.id, user_id=ctx.user.id, target=user.email,
                 detail={"role": body.role}, ip=client_ip(request))
    return {"user_id": user.id}


@router.patch("/team/{user_id}")
def change_role(user_id: int, body: RoleIn, ctx: Context = Depends(require("team:write")), db: Session = Depends(get_db)):
    if body.role not in ROLES or body.role == "super_admin":
        raise HTTPException(422, "invalid role")
    m = db.scalar(select(Membership).where(Membership.user_id == user_id, Membership.workspace_id == ctx.workspace.id))
    if not m:
        raise HTTPException(404, "Member not found")
    old = m.role
    m.role = body.role
    audit.record(db, "team.role_changed", workspace_id=ctx.workspace.id, user_id=ctx.user.id, target=m.user.email,
                 detail={"from": old, "to": body.role})
    return {"ok": True}


@router.delete("/team/{user_id}")
def remove_member(user_id: int, ctx: Context = Depends(require("team:write")), db: Session = Depends(get_db)):
    m = db.scalar(select(Membership).where(Membership.user_id == user_id, Membership.workspace_id == ctx.workspace.id))
    if not m:
        raise HTTPException(404, "Member not found")
    email = m.user.email
    db.delete(m)
    audit.record(db, "team.member_removed", workspace_id=ctx.workspace.id, user_id=ctx.user.id, target=email)
    return {"ok": True}


class WorkspaceIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    slug: str = Field(pattern=r"^[a-z0-9-]{2,60}$")


@router.get("/workspaces")
def list_workspaces(ctx: Context = Depends(get_context), db: Session = Depends(get_db)):
    if not ctx.user.is_super_admin:
        return [{"id": m.workspace.id, "name": m.workspace.name, "slug": m.workspace.slug, "role": m.role} for m in ctx.user.memberships]
    return [{"id": w.id, "name": w.name, "slug": w.slug, "members": len(w.memberships)} for w in db.scalars(select(Workspace))]


@router.post("/workspaces", status_code=201)
def create_workspace(body: WorkspaceIn, ctx: Context = Depends(require("team:write")), db: Session = Depends(get_db)):
    if not ctx.user.is_super_admin:
        raise HTTPException(403, "Only super admins create workspaces")
    if db.scalar(select(Workspace).where(Workspace.slug == body.slug)):
        raise HTTPException(409, "Slug in use")
    ws = Workspace(name=body.name, slug=body.slug, settings={})
    db.add(ws)
    db.flush()
    audit.record(db, "workspace.created", workspace_id=ws.id, user_id=ctx.user.id, target=ws.slug)
    return {"id": ws.id}
