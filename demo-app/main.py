"""demo-app: a small real service used to exercise CloudOps end to end.

Exposes Prometheus metrics (/metrics), JSON logs on stdout (collected by Promtail -> Loki),
OpenTelemetry traces (when OTEL_EXPORTER_OTLP_ENDPOINT is set) and a /chaos endpoint so you can
inject real errors and latency and watch alerts and incidents fire.
"""
import asyncio
import json
import logging
import os
import random
import sys
import time

from fastapi import FastAPI, HTTPException, Request
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest
from pydantic import BaseModel, Field
from starlette.responses import Response

VERSION = os.getenv("APP_VERSION", "dev")
CHAOS_TOKEN = os.getenv("CHAOS_TOKEN", "")


class JsonFormatter(logging.Formatter):
    def format(self, record):
        base = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(record.created)), "level": record.levelname.lower(),
                "msg": record.getMessage(), "service": "demo-app", "version": VERSION}
        base.update(getattr(record, "extra_fields", {}))
        return json.dumps(base)


handler = logging.StreamHandler(sys.stdout)
handler.setFormatter(JsonFormatter())
log = logging.getLogger("demo-app")
log.addHandler(handler)
log.setLevel(logging.INFO)

REQS = Counter("http_requests_total", "HTTP requests", ["method", "path", "status"])
LAT = Histogram("http_request_duration_seconds", "Latency", ["method", "path"],
                buckets=(0.01, 0.025, 0.05, 0.1, 0.2, 0.3, 0.5, 1, 2, 5))
INFO = Gauge("app_info", "Build info", ["version"])
INFO.labels(VERSION).set(1)

chaos = {"error_rate": 0.0, "extra_latency_ms": 0}
app = FastAPI(title="demo-app", version=VERSION)

if os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT"):
    from opentelemetry import trace
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    tp = TracerProvider(resource=Resource.create({"service.name": "demo-app", "service.version": VERSION}))
    tp.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=os.environ["OTEL_EXPORTER_OTLP_ENDPOINT"].rstrip("/") + "/v1/traces")))
    trace.set_tracer_provider(tp)
    FastAPIInstrumentor.instrument_app(app)


@app.middleware("http")
async def observe(request: Request, call_next):
    start = time.perf_counter()
    status = 500
    try:
        if request.url.path.startswith("/api") and chaos["extra_latency_ms"]:
            await asyncio.sleep(chaos["extra_latency_ms"] / 1000 * random.uniform(0.7, 1.3))
        if request.url.path.startswith("/api") and random.random() < chaos["error_rate"]:
            raise HTTPException(503, "chaos: injected failure")
        response = await call_next(request)
        status = response.status_code
        return response
    except HTTPException as e:
        status = e.status_code
        return Response(json.dumps({"detail": e.detail}), status_code=e.status_code, media_type="application/json")
    finally:
        dur = time.perf_counter() - start
        route = request.scope.get("route")
        path = getattr(route, "path", request.url.path)
        if path != "/metrics":
            REQS.labels(request.method, path, str(status)).inc()
            LAT.labels(request.method, path).observe(dur)
            rec = logging.LogRecord("demo-app", logging.ERROR if status >= 500 else logging.INFO, "", 0,
                                    f"{request.method} {path} {status}", None, None)
            rec.extra_fields = {"path": path, "status": status, "duration_ms": round(dur * 1000, 1)}
            log.handle(rec)


@app.get("/healthz")
def healthz():
    return {"status": "ok", "version": VERSION}


@app.get("/metrics")
def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


ITEMS = [{"id": i, "name": f"item-{i}", "price": round(5 + i * 1.5, 2)} for i in range(1, 21)]


@app.get("/api/items")
def items():
    return ITEMS


@app.get("/api/items/{item_id}")
def item(item_id: int):
    for it in ITEMS:
        if it["id"] == item_id:
            return it
    raise HTTPException(404, "not found")


@app.post("/api/checkout")
async def checkout():
    await asyncio.sleep(random.uniform(0.02, 0.12))
    return {"order_id": random.randint(1000, 9999), "status": "accepted"}


class Chaos(BaseModel):
    error_rate: float = Field(ge=0, le=1)
    extra_latency_ms: int = Field(ge=0, le=10000)


@app.get("/chaos")
def get_chaos():
    return chaos


@app.post("/chaos")
def set_chaos(body: Chaos, request: Request):
    if CHAOS_TOKEN and request.headers.get("x-chaos-token") != CHAOS_TOKEN:
        raise HTTPException(401, "bad chaos token")
    chaos.update(body.model_dump())
    log.warning(f"chaos settings changed: {chaos}")
    return chaos
