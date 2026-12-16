from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..deps import Context
from ..models import Secret
from ..security import decrypt_secret, encrypt_secret
from ..services.observability import BackendError, NotConfigured


def ws_get(db: Session, model, obj_id: int, ctx: Context):
    """Fetch an object only if it belongs to the caller's workspace (workspace isolation)."""
    obj = db.get(model, obj_id)
    if obj is None or getattr(obj, "workspace_id", None) != ctx.workspace.id:
        raise HTTPException(404, f"{model.__name__} not found")
    return obj


def get_secret(db: Session, workspace_id: int, name: str) -> str | None:
    s = db.scalar(select(Secret).where(Secret.workspace_id == workspace_id, Secret.name == name))
    return decrypt_secret(s.ciphertext) if s else None


def set_secret(db: Session, workspace_id: int, name: str, value: str) -> None:
    s = db.scalar(select(Secret).where(Secret.workspace_id == workspace_id, Secret.name == name))
    if s:
        s.ciphertext = encrypt_secret(value)
    else:
        db.add(Secret(workspace_id=workspace_id, name=name, ciphertext=encrypt_secret(value)))
    db.commit()


def backend_call(fn):
    """Translate integration failures into honest HTTP responses."""
    try:
        return fn()
    except NotConfigured as e:
        raise HTTPException(503, {"error": "not_configured", "message": str(e)})
    except PermissionError as e:
        raise HTTPException(403, {"error": "forbidden", "message": str(e)})
    except BackendError as e:
        raise HTTPException(502, {"error": "backend_error", "message": str(e)})
    except ValueError as e:
        raise HTTPException(422, {"error": "invalid", "message": str(e)})
