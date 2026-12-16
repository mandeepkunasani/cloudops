"""Kubernetes integration. Only talks to an explicitly configured cluster (kubeconfig path + context,
or in-cluster service account). Credentials should be the least-privilege ServiceAccount from
k8s/cloudops-rbac.yaml. Mutating operations are limited to scale and rollout-restart."""
from datetime import datetime, timezone

from ..config import get_settings
from .observability import BackendError, NotConfigured

try:
    from kubernetes import client, config
    from kubernetes.client.rest import ApiException
except Exception:  # pragma: no cover
    client = None  # type: ignore
    config = None  # type: ignore
    ApiException = Exception  # type: ignore


def _ts(v) -> str | None:
    return v.isoformat() if v else None


class KubeService:
    def __init__(self, api_client=None):
        self._api_client = api_client
        self.settings = get_settings()

    @property
    def configured(self) -> bool:
        return self._api_client is not None or self.settings.kube_in_cluster or bool(self.settings.kubeconfig_path)

    def _client(self):
        if self._api_client is not None:
            return self._api_client
        if client is None:
            raise NotConfigured("kubernetes python client not installed")
        if self.settings.kube_in_cluster:
            config.load_incluster_config()
            self._api_client = client.ApiClient()
        elif self.settings.kubeconfig_path:
            try:
                self._api_client = config.new_client_from_config(
                    config_file=self.settings.kubeconfig_path, context=self.settings.kube_context or None)
            except Exception as e:
                raise BackendError(f"Cannot load kubeconfig: {e}") from e
        else:
            raise NotConfigured("No cluster configured: set KUBECONFIG_PATH (+ KUBE_CONTEXT) or KUBE_IN_CLUSTER=true")
        return self._api_client

    def core(self):
        return client.CoreV1Api(self._client())

    def apps(self):
        return client.AppsV1Api(self._client())

    def custom(self):
        return client.CustomObjectsApi(self._client())

    def _check_ns(self, ns: str) -> None:
        allowed = self.settings.allowed_namespaces
        if allowed and ns not in allowed:
            raise PermissionError(f"Namespace '{ns}' is outside KUBE_ALLOWED_NAMESPACES")

    def _wrap(self, fn):
        try:
            return fn()
        except ApiException as e:  # type: ignore[misc]
            status = getattr(e, "status", None)
            if status == 403:
                raise PermissionError(f"Cluster RBAC denied this request: {getattr(e, 'reason', '')}") from e
            raise BackendError(f"Kubernetes API error {status}: {getattr(e, 'reason', e)}") from e
        except (NotConfigured, PermissionError, BackendError):
            raise
        except Exception as e:
            raise BackendError(f"Kubernetes unreachable: {e}") from e

    # ---------- read ----------
    def overview(self) -> dict:
        def run():
            v = client.VersionApi(self._client()).get_code()
            nodes = self.nodes()
            namespaces = self.namespaces()
            pods = self.pods(None)
            return {
                "server_version": v.git_version,
                "nodes": len(nodes),
                "nodes_ready": sum(1 for n in nodes if n["ready"]),
                "namespaces": len(namespaces),
                "pods": len(pods),
                "pods_running": sum(1 for p in pods if p["phase"] == "Running"),
                "pods_unhealthy": sum(1 for p in pods if p["health"] != "healthy"),
                "total_restarts": sum(p["restarts"] for p in pods),
                "fetched_at": datetime.now(timezone.utc).isoformat(),
            }
        return self._wrap(run)

    def namespaces(self) -> list[dict]:
        def run():
            allowed = self.settings.allowed_namespaces
            if allowed:
                return [{"name": n, "status": "Allowed (listing restricted)", "created": None} for n in allowed]
            items = self.core().list_namespace().items
            return [{"name": n.metadata.name, "status": n.status.phase, "created": _ts(n.metadata.creation_timestamp)} for n in items]
        return self._wrap(run)

    def nodes(self) -> list[dict]:
        def run():
            out = []
            for n in self.core().list_node().items:
                conds = {c.type: c.status for c in (n.status.conditions or [])}
                out.append({
                    "name": n.metadata.name,
                    "ready": conds.get("Ready") == "True",
                    "pressure": [k for k in ("MemoryPressure", "DiskPressure", "PIDPressure") if conds.get(k) == "True"],
                    "kubelet": n.status.node_info.kubelet_version,
                    "os": n.status.node_info.os_image,
                    "capacity": {"cpu": n.status.capacity.get("cpu"), "memory": n.status.capacity.get("memory")},
                    "allocatable": {"cpu": n.status.allocatable.get("cpu"), "memory": n.status.allocatable.get("memory")},
                    "created": _ts(n.metadata.creation_timestamp),
                })
            return out
        return self._wrap(run)

    def _ns_iter(self, ns: str | None):
        if ns:
            self._check_ns(ns)
            return [ns]
        allowed = self.settings.allowed_namespaces
        return allowed or [None]

    def pods(self, ns: str | None) -> list[dict]:
        def run():
            out = []
            for n in self._ns_iter(ns):
                items = (self.core().list_namespaced_pod(n) if n else self.core().list_pod_for_all_namespaces()).items
                for p in items:
                    statuses = p.status.container_statuses or []
                    restarts = sum(c.restart_count for c in statuses)
                    ready = sum(1 for c in statuses if c.ready)
                    waiting = [c.state.waiting.reason for c in statuses if c.state and c.state.waiting and c.state.waiting.reason]
                    phase = p.status.phase
                    if phase in ("Succeeded",):
                        health = "healthy"
                    elif phase != "Running" or waiting or ready < len(statuses):
                        health = "unhealthy" if (waiting or phase in ("Failed", "Unknown")) else "degraded"
                    else:
                        health = "degraded" if restarts > 5 else "healthy"
                    out.append({
                        "namespace": p.metadata.namespace, "name": p.metadata.name, "phase": phase,
                        "node": p.spec.node_name, "ready": f"{ready}/{len(statuses)}", "restarts": restarts,
                        "waiting_reasons": waiting, "health": health, "pod_ip": p.status.pod_ip,
                        "labels": p.metadata.labels or {}, "created": _ts(p.metadata.creation_timestamp),
                        "containers": [{"name": c.name, "image": c.image,
                                        "requests": (c.resources.requests or {}) if c.resources else {},
                                        "limits": (c.resources.limits or {}) if c.resources else {}} for c in p.spec.containers],
                    })
            return out
        return self._wrap(run)

    def deployments(self, ns: str | None) -> list[dict]:
        def run():
            out = []
            for n in self._ns_iter(ns):
                items = (self.apps().list_namespaced_deployment(n) if n else self.apps().list_deployment_for_all_namespaces()).items
                for d in items:
                    desired = d.spec.replicas or 0
                    ready = d.status.ready_replicas or 0
                    out.append({
                        "namespace": d.metadata.namespace, "name": d.metadata.name, "replicas": desired,
                        "ready_replicas": ready, "updated_replicas": d.status.updated_replicas or 0,
                        "available_replicas": d.status.available_replicas or 0,
                        "images": [c.image for c in d.spec.template.spec.containers],
                        "health": "healthy" if ready >= desired and desired > 0 else ("unhealthy" if ready == 0 and desired > 0 else "degraded"),
                        "conditions": [{"type": c.type, "status": c.status, "reason": c.reason, "message": c.message} for c in (d.status.conditions or [])],
                        "created": _ts(d.metadata.creation_timestamp),
                    })
            return out
        return self._wrap(run)

    def services(self, ns: str | None) -> list[dict]:
        def run():
            out = []
            for n in self._ns_iter(ns):
                items = (self.core().list_namespaced_service(n) if n else self.core().list_service_for_all_namespaces()).items
                for s in items:
                    out.append({
                        "namespace": s.metadata.namespace, "name": s.metadata.name, "type": s.spec.type,
                        "cluster_ip": s.spec.cluster_ip, "selector": s.spec.selector or {},
                        "ports": [{"port": p.port, "target": str(p.target_port), "protocol": p.protocol, "node_port": p.node_port} for p in (s.spec.ports or [])],
                        "dns": f"{s.metadata.name}.{s.metadata.namespace}.svc.cluster.local",
                    })
            return out
        return self._wrap(run)

    def events(self, ns: str | None, limit: int = 100) -> list[dict]:
        def run():
            out = []
            for n in self._ns_iter(ns):
                items = (self.core().list_namespaced_event(n) if n else self.core().list_event_for_all_namespaces()).items
                for e in items:
                    out.append({
                        "namespace": e.metadata.namespace, "type": e.type, "reason": e.reason, "message": e.message,
                        "object": f"{e.involved_object.kind}/{e.involved_object.name}", "count": e.count,
                        "last_seen": _ts(e.last_timestamp or e.event_time or e.metadata.creation_timestamp),
                    })
            out.sort(key=lambda x: x["last_seen"] or "", reverse=True)
            return out[:limit]
        return self._wrap(run)

    def pod_metrics(self, ns: str | None) -> dict:
        """Resource consumption from metrics-server (metrics.k8s.io). Reports availability honestly."""
        def run():
            try:
                items = []
                for n in self._ns_iter(ns):
                    if n:
                        r = self.custom().list_namespaced_custom_object("metrics.k8s.io", "v1beta1", n, "pods")
                    else:
                        r = self.custom().list_cluster_custom_object("metrics.k8s.io", "v1beta1", "pods")
                    items.extend(r.get("items", []))
            except ApiException as e:  # type: ignore[misc]
                return {"available": False, "reason": f"metrics-server not available ({getattr(e, 'status', '')})", "pods": []}
            pods = []
            for it in items:
                cpu = sum(parse_cpu(c["usage"]["cpu"]) for c in it.get("containers", []))
                mem = sum(parse_mem(c["usage"]["memory"]) for c in it.get("containers", []))
                pods.append({"namespace": it["metadata"]["namespace"], "name": it["metadata"]["name"],
                             "cpu_cores": round(cpu, 4), "memory_mb": round(mem / 1024 / 1024, 1), "window": it.get("window"),
                             "timestamp": it.get("timestamp")})
            return {"available": True, "pods": pods}
        return self._wrap(run)

    # ---------- operations (least privilege: patch deployments/scale only) ----------
    def scale(self, ns: str, name: str, replicas: int) -> dict:
        self._check_ns(ns)
        if replicas < 0 or replicas > 50:
            raise ValueError("replicas must be between 0 and 50")
        def run():
            self.apps().patch_namespaced_deployment_scale(name, ns, {"spec": {"replicas": replicas}})
            return {"namespace": ns, "name": name, "replicas": replicas}
        return self._wrap(run)

    def rollout_restart(self, ns: str, name: str) -> dict:
        """Equivalent of `kubectl rollout restart`: rolling, respects the deployment's maxUnavailable."""
        self._check_ns(ns)
        now = datetime.now(timezone.utc).isoformat()
        body = {"spec": {"template": {"metadata": {"annotations": {"kubectl.kubernetes.io/restartedAt": now}}}}}
        def run():
            self.apps().patch_namespaced_deployment(name, ns, body)
            return {"namespace": ns, "name": name, "restartedAt": now}
        return self._wrap(run)


def parse_cpu(v: str) -> float:
    v = str(v)
    if v.endswith("n"):
        return int(v[:-1]) / 1e9
    if v.endswith("u"):
        return int(v[:-1]) / 1e6
    if v.endswith("m"):
        return int(v[:-1]) / 1e3
    return float(v)


def parse_mem(v: str) -> float:
    v = str(v)
    units = {"Ki": 1024, "Mi": 1024**2, "Gi": 1024**3, "Ti": 1024**4, "K": 1e3, "M": 1e6, "G": 1e9}
    for u, m in units.items():
        if v.endswith(u):
            return float(v[: -len(u)]) * m
    return float(v)
