import time
from collections import defaultdict
from threading import Lock

import redis

from app.core.config import get_settings


class LoginRateLimiter:
    """Sliding-window rate limiter for authentication attempts (Redis with memory fallback)."""

    def __init__(self, max_attempts: int = 10, window_seconds: int = 60) -> None:
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self._memory_hits: dict[str, list[float]] = defaultdict(list)
        self._lock = Lock()
        self._redis: redis.Redis | None = None

    def _get_redis(self) -> redis.Redis | None:
        if self._redis is not None:
            return self._redis
        try:
            client = redis.Redis.from_url(get_settings().redis_url, socket_connect_timeout=1.0, socket_timeout=1.0)
            client.ping()
            self._redis = client
        except Exception:
            self._redis = None
        return self._redis

    def check_and_record(self, client_key: str) -> tuple[bool, int]:
        """Return (allowed, retry_after_seconds)."""
        r = self._get_redis()
        if r is not None:
            key = f"dh:login_rl:{client_key}"
            try:
                count = r.incr(key)
                if count == 1:
                    r.expire(key, self.window_seconds)
                if count > self.max_attempts:
                    ttl = max(1, int(r.ttl(key) or self.window_seconds))
                    return False, ttl
                return True, 0
            except Exception:
                pass

        now = time.monotonic()
        with self._lock:
            hits = [t for t in self._memory_hits[client_key] if (now - t) < self.window_seconds]
            if len(hits) >= self.max_attempts:
                retry_after = max(1, int(self.window_seconds - (now - hits[0])))
                self._memory_hits[client_key] = hits
                return False, retry_after
            hits.append(now)
            self._memory_hits[client_key] = hits
            return True, 0
