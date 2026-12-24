"""In-memory sliding-window rate limiting.

Deliberately small and dependency free so it can be swapped for Redis later:
the only contract is ``await limiter.check(key) -> (allowed, retry_after)``.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import deque

from app.utils.errors import ErrorCode, MediaFetchError

logger = logging.getLogger("mediafetch.ratelimit")


class SlidingWindowRateLimiter:
    """Allow at most ``limit`` requests per ``window_seconds`` for a key."""

    def __init__(self, limit: int, window_seconds: int = 60, *, max_keys: int = 10_000) -> None:
        self.limit = max(0, limit)
        self.window_seconds = max(1, window_seconds)
        self.max_keys = max_keys
        self._hits: dict[str, deque[float]] = {}
        self._lock = asyncio.Lock()

    @property
    def enabled(self) -> bool:
        return self.limit > 0

    async def check(self, key: str) -> tuple[bool, int]:
        """Record a hit for ``key``.

        Returns ``(allowed, retry_after_seconds)``. When limiting is disabled
        the call always succeeds.
        """
        if not self.enabled:
            return True, 0

        now = time.monotonic()
        cutoff = now - self.window_seconds

        async with self._lock:
            bucket = self._hits.get(key)
            if bucket is None:
                if len(self._hits) >= self.max_keys:
                    self._prune(cutoff)
                bucket = deque()
                self._hits[key] = bucket

            while bucket and bucket[0] <= cutoff:
                bucket.popleft()

            if len(bucket) >= self.limit:
                retry_after = max(1, int(bucket[0] + self.window_seconds - now) + 1)
                return False, retry_after

            bucket.append(now)
            return True, 0

    def _prune(self, cutoff: float) -> None:
        stale = [key for key, bucket in self._hits.items() if not bucket or bucket[-1] <= cutoff]
        for key in stale:
            self._hits.pop(key, None)

    async def reset(self) -> None:
        async with self._lock:
            self._hits.clear()


async def enforce_rate_limit(limiter: SlidingWindowRateLimiter, key: str) -> None:
    """Raise ``RATE_LIMITED`` when the caller exceeded its budget."""
    allowed, retry_after = await limiter.check(key)
    if allowed:
        return
    logger.warning("rate limit exceeded", extra={"client": key, "retry_after": retry_after})
    raise MediaFetchError(
        ErrorCode.RATE_LIMITED,
        f"Too many requests. Please retry in {retry_after} second(s).",
        status_code=429,
        extra={"retry_after": retry_after},
    )
