"""Short-lived analysis cache.

Re-extracting metadata for every download would double the network cost and
make format ids drift. A small TTL cache keeps ``POST /api/analyze`` and the
download worker consistent. It is deliberately in-memory: swapping it for
Redis is a matter of implementing the same three methods.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import OrderedDict

from app.models.media import MediaInfo

logger = logging.getLogger("mediafetch.cache")


class AnalysisCache:
    """Thread-safe TTL cache keyed by normalised URL."""

    def __init__(self, *, ttl_seconds: int = 900, max_entries: int = 128) -> None:
        self.ttl_seconds = max(30, ttl_seconds)
        self.max_entries = max(8, max_entries)
        self._entries: OrderedDict[str, tuple[float, MediaInfo]] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, url: str) -> MediaInfo | None:
        now = time.monotonic()
        with self._lock:
            entry = self._entries.get(url)
            if entry is None:
                return None
            stored_at, info = entry
            if now - stored_at > self.ttl_seconds:
                self._entries.pop(url, None)
                return None
            self._entries.move_to_end(url)
            return info

    def put(self, url: str, info: MediaInfo) -> None:
        with self._lock:
            self._entries[url] = (time.monotonic(), info)
            self._entries.move_to_end(url)
            while len(self._entries) > self.max_entries:
                evicted, _ = self._entries.popitem(last=False)
                logger.debug("analysis cache evicted", extra={"domain": evicted[:120]})

    def invalidate(self, url: str) -> None:
        with self._lock:
            self._entries.pop(url, None)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)
