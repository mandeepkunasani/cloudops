import asyncio
import logging
import time
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session
from starlette.responses import Response

from .config import get_settings
from .db import SessionLocal, get_db
from .deps import Context, require
from .models import Alert, Application, Deployment, Incident, Resource
from .ratelimit import RateLimitMiddleware
from .routers import applications, auth, deployments, incidents, inventory, kubernetes, monitoring, ops, webhooks

settings = get_settings()
logging.basicConfig(level=logging.INFO, format='{"ts":"%(asctime)s","level":"%(levelname)s","logger":"%(name)s","msg":"%(message)s"}')
log = logging.getLogger("cloudops")

REQS = Counter("http_requests_total", "HTTP requests", ["method", "path", "status"])
LAT = Histogram("http_request_duration_seconds", "Request latency", ["method", "path"],
                buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.2, 0.3, 0.5, 1, 2, 5))


async def background_loop() -> None:
    """Periodic jobs: alert rule evaluation, in-flight deployment sync, hourly cost estimate."""
    from .routers.deployments import sync_one
    from .services import alerting, costs
    from .models import Workspace

    last_cost = 0.0
    while True:
        await asyncio.sleep(settings.alert_eval_interval_seconds)
        db = SessionLocal()
        try:
            await asyncio.to_thread(alerting.evaluate_all, db)
            for d in db.scalars(select(Deployment).where(Deployment.status.in_(("dispatched", "queued", "in_progress")))):
                try:
                    await asyncio.to_thread(sync_one, db, d)
                    db.commit()
                except Exception as e:  # noqa: BLE001
                    log.warning("deployment sync %s failed: %s", d.id, e)
                    db.rollback()
            if settings.prometheus_url and time.time() - last_cost > 3600:
                for ws in db.scalars(select(Workspace)):
                    try:
                        await asyncio.to_thread(costs.collect_estimate, db, ws)
                    except Exception as e:  # noqa: BLE001
                        log.warning("cost collection failed: %s", e)
                last_cost = time.time()
        except Exception as e:  # noqa: BLE001
            log.exception("background loop error: %s", e)
        finally:
            db.close()


@asynccontextmanager
async def lifespan(app: FastAPI):
    task = asyncio.create_task(background_loop()) if settings.enable_background_jobs else None
    yield
    if task:
        task.cancel()


app = FastAPI(title="CloudOps API", version="1.0.0", lifespan=lifespan)
app.add_middleware(RateLimitMiddleware)
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_list, allow_credentials=True,
                   allow_methods=["*"], allow_headers=["*"])


@app.middleware("http")
async def metrics_mw(request: Request, call_next):
    start = time.perf_counter()
    response = await call_next(request)
    route = request.scope.get("route")
    path = getattr(route, "path", "unmatched")
    REQS.labels(request.method, path, str(response.status_code)).inc()
    LAT.labels(request.method, path).observe(time.perf_counter() - start)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


if settings.otel_exporter_otlp_endpoint:
    try:
        from opentelemetry import trace
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
        from opentelemetry.sdk.resources import Resource as OtelResource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor

        provider = TracerProvider(resource=OtelResource.create({"service.name": "cloudops-backend"}))
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=settings.otel_exporter_otlp_endpoint.rstrip("/") + "/v1/traces")))
        trace.set_tracer_provider(provider)
        FastAPIInstrumentor.instrument_app(app)
        log.info("OpenTelemetry tracing enabled")
    except Exception as e:  # noqa: BLE001
        log.warning("OpenTelemetry init failed: %s", e)

for r in (auth, applications, deployments, webhooks, inventory, kubernetes, monitoring, incidents, ops):
    app.include_router(r.router)


@app.get("/health")
def health(db: Session = Depends(get_db)):
    db.execute(text("SELECT 1"))
    return {"status": "ok", "db": "ok"}


@app.get("/metrics")
def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.get("/api/dashboard")
def dashboard(ctx: Context = Depends(require("read")), db: Session = Depends(get_db)):
    ws = ctx.workspace.id
    recent = db.scalars(select(Deployment).where(Deployment.workspace_id == ws).order_by(Deployment.id.desc()).limit(8)).all()
    apps = {a.id: a.name for a in db.scalars(select(Application).where(Application.workspace_id == ws))}
    status_counts = dict(db.execute(select(Deployment.status, func.count()).where(Deployment.workspace_id == ws)
                                    .group_by(Deployment.status)).all())
    health_counts = dict(db.execute(select(Resource.health, func.count()).where(Resource.workspace_id == ws)
                                    .group_by(Resource.health)).all())
    return {
        "applications": len(apps),
        "deployments": status_counts,
        "pending_approvals": status_counts.get("pending_approval", 0),
        "open_incidents": db.scalar(select(func.count()).select_from(Incident).where(Incident.workspace_id == ws, Incident.status != "resolved")),
        "firing_alerts": db.scalar(select(func.count()).select_from(Alert).where(Alert.workspace_id == ws, Alert.status == "firing")),
        "resources_by_health": health_counts,
        "recent_deployments": [{"id": d.id, "application": apps.get(d.application_id), "version": d.version, "status": d.status,
                                "created_at": d.created_at} for d in recent],
    }
