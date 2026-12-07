"""Fixed-window rate limiting: Redis when REDIS_URL is set (shared across API replicas),
otherwise an in-process counter (single process dev/tests)."""
from __future__ import annotations

import threading
import time

from fastapi import HTTPException, status

from .config import get_settings


class _Memory:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counts: dict[str, tuple[int, int]] = {}

    def hit(self, key: str, window: int) -> int:
        slot = int(time.time() // window)
        with self._lock:
            s, n = self._counts.get(key, (slot, 0))
            n = n + 1 if s == slot else 1
            self._counts[key] = (slot, n)
            if len(self._counts) > 10_000:
                self._counts = {k: v for k, v in self._counts.items() if v[0] == slot}
            return n


class _Redis:
    def __init__(self, url: str) -> None:
        import redis

        self.r = redis.Redis.from_url(url)

    def hit(self, key: str, window: int) -> int:
        k = f"rl:{key}:{int(time.time() // window)}"
        pipe = self.r.pipeline()
        pipe.incr(k)
        pipe.expire(k, window + 1)
        return int(pipe.execute()[0])


_backend: _Memory | _Redis | None = None


def _get() -> _Memory | _Redis:
    global _backend
    if _backend is None:
        url = get_settings().redis_url
        _backend = _Redis(url) if url else _Memory()
    return _backend


def reset() -> None:
    global _backend
    _backend = None


def check(key: str, limit: int | None = None, window: int = 60) -> None:
    limit = limit or get_settings().rate_limit_per_minute
    try:
        n = _get().hit(key, window)
    except Exception:  # Redis down: fail open rather than block support
        return
    if n > limit:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many requests, please slow down.",
                            headers={"Retry-After": str(window)})
