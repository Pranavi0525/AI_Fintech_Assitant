"""Small in-memory sliding-window rate limiter (per process; enough for a demo gateway)."""
from __future__ import annotations

import time
from collections import defaultdict, deque

from fastapi import HTTPException


class RateLimiter:
    def __init__(self):
        self._hits: dict[str, deque] = defaultdict(deque)

    def check(self, key: str, limit: int, window: int) -> None:
        now = time.monotonic()
        q = self._hits[key]
        while q and now - q[0] > window:
            q.popleft()
        if len(q) >= limit:
            retry = max(1, int(window - (now - q[0])))
            raise HTTPException(429, f"Too many requests. Try again in {retry} seconds.",
                                headers={"Retry-After": str(retry)})
        q.append(now)
        if len(self._hits) > 5000:  # keep memory bounded
            for k in [k for k, v in self._hits.items() if not v]:
                del self._hits[k]
