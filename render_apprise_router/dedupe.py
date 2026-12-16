"""Remember recent webhook IDs so Render's retries don't send duplicates.

Render keeps `webhook-id` the same across retries, which span about 33 hours.
This is in memory only, so a restart forgets what it has seen.
"""

from __future__ import annotations

import threading
import time
from collections import OrderedDict


class SeenIDs:
    def __init__(self, ttl_seconds: float = 48 * 3600, max_size: int = 10_000, clock=time.monotonic):
        self._ttl = ttl_seconds
        self._max = max_size
        self._clock = clock
        self._seen: OrderedDict[str, float] = OrderedDict()
        self._lock = threading.Lock()

    def check_and_add(self, key: str) -> bool:
        """Return True if `key` was already seen (and not expired); record it otherwise."""
        now = self._clock()
        with self._lock:
            while self._seen:
                oldest, at = next(iter(self._seen.items()))
                if now - at < self._ttl and len(self._seen) < self._max:
                    break
                self._seen.popitem(last=False)
            if key in self._seen:
                return True
            self._seen[key] = now
            return False
