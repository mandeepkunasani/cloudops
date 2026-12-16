"""Thin clients for Prometheus and Loki. Every result carries its source and timestamp.

When a backend is not configured we raise NotConfigured; the API turns that into an explicit
"not configured" response instead of inventing numbers.
"""
import time
from datetime import datetime, timezone

import httpx

from ..config import get_settings


# Tests may install an httpx.MockTransport here to stub external HTTP backends.
DEFAULT_TRANSPORT: httpx.BaseTransport | None = None


class NotConfigured(Exception):
    pass


class BackendError(Exception):
    pass


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class Prometheus:
    def __init__(self, url: str | None = None, transport: httpx.BaseTransport | None = None):
        self.url = (url if url is not None else get_settings().prometheus_url) or ""
        self._transport = transport or DEFAULT_TRANSPORT

    @property
    def configured(self) -> bool:
        return bool(self.url)

    def _client(self) -> httpx.Client:
        if not self.configured:
            raise NotConfigured("PROMETHEUS_URL is not set")
        return httpx.Client(base_url=self.url.rstrip("/"), timeout=10, transport=self._transport)

    def _get(self, path: str, params: dict) -> dict:
        try:
            with self._client() as c:
                r = c.get(path, params=params)
        except httpx.HTTPError as e:
            raise BackendError(f"Prometheus unreachable: {e}") from e
        if r.status_code >= 400:
            raise BackendError(f"Prometheus error {r.status_code}: {r.text[:300]}")
        body = r.json()
        if body.get("status") != "success":
            raise BackendError(body.get("error", "query failed"))
        return body["data"]

    def query(self, expr: str) -> list[dict]:
        data = self._get("/api/v1/query", {"query": expr})
        out = []
        for s in data.get("result", []):
            ts, val = s["value"]
            out.append({"labels": s.get("metric", {}), "value": float(val), "timestamp": float(ts)})
        return out

    def scalar(self, expr: str) -> float | None:
        res = self.query(expr)
        if not res:
            return None
        return res[0]["value"]

    def query_range(self, expr: str, minutes: int = 60, step: int | None = None) -> list[dict]:
        end = time.time()
        start = end - minutes * 60
        step = step or max(15, int(minutes * 60 / 120))
        data = self._get("/api/v1/query_range", {"query": expr, "start": start, "end": end, "step": step})
        return [
            {"labels": s.get("metric", {}), "points": [[float(t), float(v)] for t, v in s.get("values", [])]}
            for s in data.get("result", [])
        ]

    def targets(self) -> list[dict]:
        data = self._get("/api/v1/targets", {"state": "active"})
        return [
            {"job": t["labels"].get("job"), "instance": t["labels"].get("instance"), "health": t.get("health"),
             "lastScrape": t.get("lastScrape"), "lastError": t.get("lastError")}
            for t in data.get("activeTargets", [])
        ]


class Loki:
    def __init__(self, url: str | None = None, transport: httpx.BaseTransport | None = None):
        self.url = (url if url is not None else get_settings().loki_url) or ""
        self._transport = transport or DEFAULT_TRANSPORT

    @property
    def configured(self) -> bool:
        return bool(self.url)

    def query_range(self, logql: str, minutes: int = 60, limit: int = 200, direction: str = "backward") -> list[dict]:
        if not self.configured:
            raise NotConfigured("LOKI_URL is not set")
        end = time.time_ns()
        start = end - minutes * 60 * 1_000_000_000
        try:
            with httpx.Client(base_url=self.url.rstrip("/"), timeout=15, transport=self._transport) as c:
                r = c.get("/loki/api/v1/query_range",
                          params={"query": logql, "start": start, "end": end, "limit": limit, "direction": direction})
        except httpx.HTTPError as e:
            raise BackendError(f"Loki unreachable: {e}") from e
        if r.status_code >= 400:
            raise BackendError(f"Loki error {r.status_code}: {r.text[:300]}")
        lines = []
        for stream in r.json().get("data", {}).get("result", []):
            labels = stream.get("stream", {})
            for ts, line in stream.get("values", []):
                lines.append({"timestamp": datetime.fromtimestamp(int(ts) / 1e9, timezone.utc).isoformat(),
                              "labels": labels, "line": line})
        lines.sort(key=lambda x: x["timestamp"], reverse=(direction == "backward"))
        return lines[:limit]

    def labels(self, name: str | None = None) -> list[str]:
        if not self.configured:
            raise NotConfigured("LOKI_URL is not set")
        path = f"/loki/api/v1/label/{name}/values" if name else "/loki/api/v1/labels"
        try:
            with httpx.Client(base_url=self.url.rstrip("/"), timeout=10, transport=self._transport) as c:
                r = c.get(path)
        except httpx.HTTPError as e:
            raise BackendError(f"Loki unreachable: {e}") from e
        return r.json().get("data", []) if r.status_code < 400 else []


def stamp(source: str, data) -> dict:
    return {"source": source, "fetched_at": _now_iso(), "data": data}
