import math
import time
from collections.abc import Callable
from uuid import UUID


class RateLimiter:
    """Up to `per_second` requests at once for each client, then that many every second.

    Kept in this process, so it adds no delay and doesn't depend on Redis. Each copy of the API
    allows this much.
    """

    def __init__(self, per_second: int, now: Callable[[], float] = time.monotonic) -> None:
        self._per_second = per_second
        self._now = now
        # What each client had left, and when that was worked out.
        self._left: dict[UUID, tuple[float, float]] = {}

    def wait_seconds(self, client: UUID) -> int:
        """Count one request. 0 lets it through, otherwise how long to wait before a retry."""
        now = self._now()
        left, since = self._left.get(client, (float(self._per_second), now))
        left = min(left + (now - since) * self._per_second, self._per_second)
        allowed = left >= 1
        self._left[client] = (left - 1 if allowed else left, now)
        return 0 if allowed else math.ceil((1 - left) / self._per_second)
