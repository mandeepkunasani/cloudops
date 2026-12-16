import time
from collections import defaultdict

from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

from .config import get_settings

settings = get_settings()

try:
    import redis  # type: ignore

    _redis = redis.Redis.from_url(settings.redis_url, socket_connect_timeout=0.3) if settings.redis_url else None
    if _redis is not None:
        _redis.ping()
except Exception:  # Redis optional; fall back to per-process memory
    _redis = None

_memory: dict[str, list[float]] = defaultdict(list)

EXEMPT = ("/health", "/metrics", "/docs", "/openapi.json")


def _hit(key: str, limit: int, window: int = 60) -> bool:
    if _redis is not None:
        bucket = f"rl:{key}:{int(time.time() // window)}"
        try:
            n = _redis.incr(bucket)
            if n == 1:
                _redis.expire(bucket, window)
            return n <= limit
        except Exception:
            pass
    now = time.time()
    hits = [t for t in _memory[key] if now - t < window]
    hits.append(now)
    _memory[key] = hits
    return len(hits) <= limit


class RateLimitMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        if path.startswith(EXEMPT) or settings.rate_limit_per_minute <= 0:
            return await call_next(request)
        ip = request.client.host if request.client else "unknown"
        if path.endswith("/auth/login"):
            ok = _hit(f"login:{ip}", settings.login_rate_limit_per_minute)
        else:
            ok = _hit(f"api:{ip}", settings.rate_limit_per_minute)
        if not ok:
            return JSONResponse({"detail": "Rate limit exceeded"}, status_code=429)
        return await call_next(request)


def reset_memory() -> None:
    _memory.clear()
