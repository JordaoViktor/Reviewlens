from __future__ import annotations

import threading
import time
from collections import defaultdict, deque

from reviewlens.errors import RateLimitExceeded


class SlidingWindowLimiter:
    """In-process sliding window limiter.

    Suitable for the single-node local deployment. Multi-replica deployments should replace this with
    a shared limiter (for example Redis) while keeping the same call sites.
    """

    def __init__(self) -> None:
        self._buckets: dict[tuple[str, str], deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def check(
        self,
        scope: str,
        key: str,
        limit: int,
        *,
        window_seconds: float = 60.0,
        message: str = "Too many requests; retry shortly.",
    ) -> None:
        if limit <= 0:
            return
        now = time.monotonic()
        with self._lock:
            bucket = self._buckets[(scope, key)]
            while bucket and now - bucket[0] > window_seconds:
                bucket.popleft()
            if len(bucket) >= limit:
                retry_after = max(1, int(window_seconds - (now - bucket[0])) + 1)
                raise RateLimitExceeded(message, retry_after=retry_after)
            bucket.append(now)

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()


limiter = SlidingWindowLimiter()
