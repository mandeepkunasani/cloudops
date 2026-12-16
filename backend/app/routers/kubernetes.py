from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from .. import audit
from ..db import get_db
from ..deps import Context, client_ip, require
from ..services.k8s import KubeService
from .common import backend_call

router = APIRouter(prefix="/api/kubernetes", tags=["kubernetes"])


def kube() -> KubeService:
    return KubeService()


@router.get("/status")
def status(ctx: Context = Depends(require("k8s:read")), k: KubeService = Depends(kube)):
    s = k.settings
    return {"configured": k.configured, "in_cluster": s.kube_in_cluster, "kubeconfig_path": bool(s.kubeconfig_path),
            "context": s.kube_context, "allowed_namespaces": s.allowed_namespaces}


@router.get("/overview")
def overview(ctx: Context = Depends(require("k8s:read")), k: KubeService = Depends(kube)):
    return backend_call(k.overview)


@router.get("/namespaces")
def namespaces(ctx: Context = Depends(require("k8s:read")), k: KubeService = Depends(kube)):
    return backend_call(k.namespaces)


@router.get("/nodes")
def nodes(ctx: Context = Depends(require("k8s:read")), k: KubeService = Depends(kube)):
    return backend_call(k.nodes)


@router.get("/pods")
def pods(namespace: str | None = None, ctx: Context = Depends(require("k8s:read")), k: KubeService = Depends(kube)):
    return backend_call(lambda: k.pods(namespace))


@router.get("/deployments")
def deployments(namespace: str | None = None, ctx: Context = Depends(require("k8s:read")), k: KubeService = Depends(kube)):
    return backend_call(lambda: k.deployments(namespace))


@router.get("/services")
def services(namespace: str | None = None, ctx: Context = Depends(require("k8s:read")), k: KubeService = Depends(kube)):
    return backend_call(lambda: k.services(namespace))


@router.get("/events")
def events(namespace: str | None = None, ctx: Context = Depends(require("k8s:read")), k: KubeService = Depends(kube)):
    return backend_call(lambda: k.events(namespace))


@router.get("/metrics")
def metrics(namespace: str | None = None, ctx: Context = Depends(require("k8s:read")), k: KubeService = Depends(kube)):
    return backend_call(lambda: k.pod_metrics(namespace))


class ScaleIn(BaseModel):
    namespace: str = Field(pattern=r"^[a-z0-9-]{1,63}$")
    name: str = Field(pattern=r"^[a-z0-9.-]{1,253}$")
    replicas: int = Field(ge=0, le=50)
    confirm: str = Field(description="Must equal the deployment name")


class RestartIn(BaseModel):
    namespace: str = Field(pattern=r"^[a-z0-9-]{1,63}$")
    name: str = Field(pattern=r"^[a-z0-9.-]{1,253}$")
    confirm: str


@router.post("/scale")
def scale(body: ScaleIn, request: Request, ctx: Context = Depends(require("k8s:operate")),
          k: KubeService = Depends(kube), db=Depends(get_db)):
    if body.confirm != body.name:
        raise HTTPException(400, "Confirmation required: 'confirm' must equal the deployment name")
    if body.replicas == 0 and ctx.role != "super_admin":
        raise HTTPException(403, "Scaling to zero is a destructive action reserved for super admins")
    res = backend_call(lambda: k.scale(body.namespace, body.name, body.replicas))
    audit.record(db, "k8s.scale", workspace_id=ctx.workspace.id, user_id=ctx.user.id,
                 target=f"{body.namespace}/{body.name}", detail={"replicas": body.replicas}, ip=client_ip(request))
    return res


@router.post("/restart")
def restart(body: RestartIn, request: Request, ctx: Context = Depends(require("k8s:operate")),
            k: KubeService = Depends(kube), db=Depends(get_db)):
    if body.confirm != body.name:
        raise HTTPException(400, "Confirmation required: 'confirm' must equal the deployment name")
    res = backend_call(lambda: k.rollout_restart(body.namespace, body.name))
    audit.record(db, "k8s.rollout_restart", workspace_id=ctx.workspace.id, user_id=ctx.user.id,
                 target=f"{body.namespace}/{body.name}", ip=client_ip(request))
    return res
