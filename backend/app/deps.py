from dataclasses import dataclass

import jwt
from fastapi import Depends, Header, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from .db import get_db
from .models import Membership, User, Workspace
from .security import decode_token

bearer = HTTPBearer(auto_error=False)

# Permission matrix. super_admin is implicit for everything.
PERMISSIONS: dict[str, set[str]] = {
    "read": {"devops", "developer", "viewer"},
    "app:read": {"devops", "developer"},
    "app:write": {"devops"},
    "deploy:read": {"devops", "developer"},
    "deploy:create": {"devops", "developer"},
    "deploy:approve": {"devops"},
    "k8s:read": {"devops", "developer", "viewer"},
    "k8s:operate": {"devops"},
    "inventory:write": {"devops"},
    "terraform:read": {"devops", "developer"},
    "terraform:plan": {"devops"},
    "terraform:approve": {"devops"},
    "monitoring:read": {"devops", "developer", "viewer"},
    "logs:read": {"devops", "developer"},
    "alerts:write": {"devops"},
    "incident:read": {"devops", "developer", "viewer"},
    "incident:write": {"devops", "developer"},
    "cost:read": {"devops", "developer", "viewer"},
    "cost:write": {"devops"},
    "team:read": {"devops", "developer", "viewer"},
    "team:write": set(),  # super admin only
    "settings:write": {"devops"},
    "audit:read": {"devops"},
}


@dataclass
class Context:
    user: User
    workspace: Workspace
    role: str

    def can(self, perm: str) -> bool:
        return self.role == "super_admin" or self.role in PERMISSIONS.get(perm, set())


def get_current_user(
    creds: HTTPAuthorizationCredentials | None = Depends(bearer), db: Session = Depends(get_db)
) -> User:
    if creds is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated")
    try:
        payload = decode_token(creds.credentials)
    except jwt.PyJWTError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired token")
    user = db.get(User, int(payload["sub"]))
    if not user or not user.is_active:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "User inactive")
    return user


def get_context(
    x_workspace_id: int | None = Header(default=None),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Context:
    """Resolve the active workspace. Workspace isolation: every query below uses ctx.workspace.id."""
    if x_workspace_id is None:
        m = db.scalar(select(Membership).where(Membership.user_id == user.id).order_by(Membership.id))
        if m is None and user.is_super_admin:
            ws = db.scalar(select(Workspace).order_by(Workspace.id))
            if ws is None:
                raise HTTPException(404, "No workspace exists")
            return Context(user, ws, "super_admin")
        if m is None:
            raise HTTPException(403, "No workspace membership")
        return Context(user, m.workspace, "super_admin" if user.is_super_admin else m.role)
    ws = db.get(Workspace, x_workspace_id)
    if ws is None:
        raise HTTPException(404, "Workspace not found")
    if user.is_super_admin:
        return Context(user, ws, "super_admin")
    m = db.scalar(select(Membership).where(Membership.user_id == user.id, Membership.workspace_id == ws.id))
    if m is None:
        raise HTTPException(403, "Not a member of this workspace")
    return Context(user, ws, m.role)


def require(perm: str):
    def checker(ctx: Context = Depends(get_context)) -> Context:
        if not ctx.can(perm):
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"Role '{ctx.role}' lacks permission '{perm}'")
        return ctx

    return checker


def client_ip(request: Request) -> str:
    return request.client.host if request.client else ""
