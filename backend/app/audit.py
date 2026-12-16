from sqlalchemy.orm import Session

from .models import AuditLog

_REDACT = {"password", "token", "secret", "value", "private_key", "access_key"}


def _clean(detail: dict | None) -> dict:
    if not detail:
        return {}
    return {k: ("***" if any(r in k.lower() for r in _REDACT) else v) for k, v in detail.items()}


def record(db: Session, action: str, *, workspace_id: int | None = None, user_id: int | None = None,
           target: str = "", detail: dict | None = None, ip: str = "", commit: bool = True) -> None:
    db.add(AuditLog(workspace_id=workspace_id, user_id=user_id, action=action, target=target, detail=_clean(detail), ip=ip))
    if commit:
        db.commit()
