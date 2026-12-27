"""In-process sliding-window rate limiter (per key). Raises RateLimited with Retry-After.

One API process per environment locally; a shared store (Postgres or Redis) replaces this when the
API scales out (AWS phase).
"""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from collections.abc import Callable

from ledgerlens.core.errors import RateLimited


class RateLimiter:
    def __init__(self, now: Callable[[], float] = time.monotonic) -> None:
        self._now = now
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def hit(self, key: str, limit: int, window_seconds: float) -> None:
        """Record one request for `key`, or raise RateLimited if the window is full."""
        if limit <= 0:
            return
        now = self._now()
        with self._lock:
            hits = self._hits.setdefault(key, deque())
            while hits and hits[0] <= now - window_seconds:
                hits.popleft()
            if len(hits) >= limit:
                retry_after = math.ceil(hits[0] + window_seconds - now)
                raise RateLimited(max(1, retry_after))
            hits.append(now)
            if len(self._hits) > 50_000:
                self._prune(now, window_seconds)

    def _prune(self, now: float, window_seconds: float) -> None:
        for key in [k for k, v in self._hits.items() if not v or v[-1] <= now - window_seconds]:
            del self._hits[key]

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()
