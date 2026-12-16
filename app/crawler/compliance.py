import asyncio
import time
from dataclasses import dataclass
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

import httpx


@dataclass
class _RobotsCacheEntry:
    parser: RobotFileParser
    fetched_at: float


class RobotsComplianceChecker:
    """Fetches, caches, and evaluates robots.txt rules per origin."""

    def __init__(self, user_agent: str, cache_ttl_seconds: int = 3600) -> None:
        self.user_agent = user_agent
        self.cache_ttl_seconds = cache_ttl_seconds
        self._cache: dict[str, _RobotsCacheEntry] = {}
        self._lock = asyncio.Lock()

    async def can_fetch(self, url: str) -> tuple[bool, float | None]:
        parsed = urlparse(url)
        origin = f"{parsed.scheme}://{parsed.netloc}"
        entry = await self._get_entry(origin)
        if entry is None:
            # If robots.txt is unreachable, default to allowing with no extra delay.
            return True, None
        allowed = entry.parser.can_fetch(self.user_agent, url)
        delay = entry.parser.crawl_delay(self.user_agent)
        return allowed, float(delay) if delay is not None else None

    async def _get_entry(self, origin: str) -> _RobotsCacheEntry | None:
        now = time.monotonic()
        cached = self._cache.get(origin)
        if cached and (now - cached.fetched_at) < self.cache_ttl_seconds:
            return cached

        async with self._lock:
            cached = self._cache.get(origin)
            if cached and (now - cached.fetched_at) < self.cache_ttl_seconds:
                return cached

            robots_url = f"{origin}/robots.txt"
            parser = RobotFileParser()
            parser.set_url(robots_url)
            try:
                async with httpx.AsyncClient(
                    timeout=10.0,
                    headers={"User-Agent": self.user_agent},
                    follow_redirects=True,
                ) as client:
                    resp = await client.get(robots_url)
                if resp.status_code == 200:
                    parser.parse(resp.text.splitlines())
                elif resp.status_code in (401, 403):
                    parser.disallow_all = True
                else:
                    parser.allow_all = True
            except httpx.HTTPError:
                return None

            entry = _RobotsCacheEntry(parser=parser, fetched_at=time.monotonic())
            self._cache[origin] = entry
            return entry


class DomainThrottler:
    """Enforces minimum per-domain request spacing."""

    def __init__(self) -> None:
        self._last_request: dict[str, float] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    async def wait_turn(self, url: str, min_delay_seconds: float) -> None:
        if min_delay_seconds <= 0:
            return
        domain = urlparse(url).netloc.lower()
        lock = self._locks.setdefault(domain, asyncio.Lock())
        async with lock:
            last = self._last_request.get(domain)
            if last is not None:
                elapsed = time.monotonic() - last
                remaining = min_delay_seconds - elapsed
                if remaining > 0:
                    await asyncio.sleep(remaining)
            self._last_request[domain] = time.monotonic()
