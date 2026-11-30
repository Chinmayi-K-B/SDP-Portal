"""A small in-process sliding-window rate limiter for authentication endpoints.

Limitation (documented): counters live in this process's memory, so with several API workers each keeps its own count and a
restart clears them. The client address is the TCP peer; X-Forwarded-For is NOT trusted, so behind a reverse proxy configure
the proxy to pass the real address (e.g. uvicorn --proxy-headers with a trusted proxy list).
"""
import threading
import time
from collections import defaultdict, deque


class RateLimiter:
    def __init__(self) -> None:
        self._hits: dict[str, deque] = defaultdict(deque)
        self._lock = threading.Lock()

    def hit(self, key: str, limit: int, window_seconds: int = 60) -> int:
        """Record one attempt. Returns 0 if allowed, else the number of seconds to wait."""
        now = time.monotonic()
        with self._lock:
            q = self._hits[key]
            while q and now - q[0] >= window_seconds:
                q.popleft()
            if len(q) >= limit:
                return max(1, int(window_seconds - (now - q[0])) + 1)
            q.append(now)
            return 0

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


limiter = RateLimiter()
