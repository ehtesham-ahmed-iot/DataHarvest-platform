import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import httpx

from app.core.config import get_settings
from app.core.ssrf import SSRFError, validate_public_url
from app.crawler.browser_pool import PlaywrightBrowserPool
from app.crawler.compliance import DomainThrottler, RobotsComplianceChecker
from app.crawler.extractor import HtmlExtractor


@dataclass
class CrawlSourceConfig:
    base_url: str
    start_urls: list[str]
    engine: str
    item_selector: str
    field_selectors: dict[str, list[str]]
    extraction_mode: str = "listing"
    pagination_selector: str | None = None
    max_pages: int = 3
    throttle_seconds: float = 2.0
    respect_robots_txt: bool = True


@dataclass
class CrawlSessionResult:
    pages_crawled: int = 0
    bytes_downloaded: int = 0
    raw_items: list[dict[str, Any]] = field(default_factory=list)
    dom_fingerprint: str | None = None
    blocked_urls: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    logs: list[dict[str, str]] = field(default_factory=list)
    cancelled: bool = False


def _log_entry(level: str, message: str) -> dict[str, str]:
    return {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "level": level,
        "message": message,
    }


class CrawlEngine:
    """Executes multi-page crawls with retries, Retry-After, SSRF checks, and cancellation."""

    def __init__(self) -> None:
        settings = get_settings()
        self.user_agent = settings.crawler_user_agent
        self.pool_size = settings.playwright_pool_size
        self.timeout_ms = settings.playwright_timeout_ms
        self.allow_private = not settings.enable_ssrf_protection
        self.max_response_bytes = settings.max_response_bytes
        self.max_retries = settings.max_crawl_retries
        self.robots = RobotsComplianceChecker(user_agent=self.user_agent)
        self.throttler = DomainThrottler()
        self.extractor = HtmlExtractor()

    async def run(
        self,
        config: CrawlSourceConfig,
        proxy_url: str | None = None,
        on_progress: Callable[[str, CrawlSessionResult], None] | None = None,
        should_cancel: Callable[[], bool] | None = None,
    ) -> CrawlSessionResult:
        result = CrawlSessionResult()
        visited: set[str] = set()
        queue: list[str] = list(config.start_urls or [config.base_url])

        if config.engine == "playwright":
            async with PlaywrightBrowserPool(
                pool_size=self.pool_size,
                timeout_ms=self.timeout_ms,
                user_agent=self.user_agent,
                allow_private_urls=self.allow_private,
                max_response_bytes=self.max_response_bytes,
            ) as pool:
                await self._crawl_loop(
                    queue=queue,
                    visited=visited,
                    config=config,
                    result=result,
                    fetcher=lambda url: pool.fetch(url, proxy_url=proxy_url),
                    on_progress=on_progress,
                    should_cancel=should_cancel,
                )
        else:
            client_kwargs: dict[str, Any] = {
                "timeout": self.timeout_ms / 1000.0,
                "headers": {"User-Agent": self.user_agent},
                "follow_redirects": True,
            }
            if proxy_url:
                client_kwargs["proxy"] = proxy_url

            async with httpx.AsyncClient(**client_kwargs) as client:
                async def _static_fetch(url: str):
                    resp = await client.get(url)
                    final_url = validate_public_url(str(resp.url), allow_private=self.allow_private)
                    if resp.status_code in (429, 503):
                        retry_after = resp.headers.get("Retry-After")
                        err = httpx.HTTPStatusError(
                            f"HTTP {resp.status_code} (Retry-After={retry_after})",
                            request=resp.request,
                            response=resp,
                        )
                        raise err
                    resp.raise_for_status()
                    content = resp.content
                    if len(content) > self.max_response_bytes:
                        raise ValueError(
                            f"Response exceeded size limit ({len(content)} > {self.max_response_bytes} bytes)"
                        )
                    return type(
                        "StaticPage",
                        (),
                        {
                            "url": final_url,
                            "html": resp.text,
                            "status_code": resp.status_code,
                            "bytes_downloaded": len(content),
                        },
                    )()

                await self._crawl_loop(
                    queue=queue,
                    visited=visited,
                    config=config,
                    result=result,
                    fetcher=_static_fetch,
                    on_progress=on_progress,
                    should_cancel=should_cancel,
                )

        return result

    async def _fetch_with_retry(self, url: str, fetcher: Any, result: CrawlSessionResult) -> Any:
        last_exc: Exception | None = None
        for attempt in range(self.max_retries + 1):
            try:
                page = await fetcher(url)
                if getattr(page, "status_code", None) in (401, 403):
                    result.blocked_urls.append(url)
                    result.logs.append(_log_entry("WARN", f"Blocked (HTTP {page.status_code}): {url}"))
                    return None
                return page
            except httpx.HTTPStatusError as exc:
                status_code = exc.response.status_code
                if status_code in (401, 403):
                    result.blocked_urls.append(url)
                    result.logs.append(_log_entry("WARN", f"Access denied (HTTP {status_code}): {url}"))
                    return None
                last_exc = exc
                if status_code in (429, 500, 502, 503, 504) and attempt < self.max_retries:
                    retry_hdr = exc.response.headers.get("Retry-After")
                    wait_s = float(retry_hdr) if (retry_hdr and retry_hdr.isdigit()) else float(2 ** attempt)
                    wait_s = min(wait_s, 15.0)
                    result.logs.append(_log_entry("WARN", f"HTTP {status_code} on {url}; retrying in {wait_s:.1f}s"))
                    await asyncio.sleep(wait_s)
                    continue
                raise
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_exc = exc
                if attempt < self.max_retries:
                    wait_s = float(2 ** attempt)
                    result.logs.append(_log_entry("WARN", f"Transient error on {url}: {exc}; retrying in {wait_s:.1f}s"))
                    await asyncio.sleep(wait_s)
                    continue
                raise
        if last_exc:
            raise last_exc
        return None

    async def _crawl_loop(
        self,
        queue: list[str],
        visited: set[str],
        config: CrawlSourceConfig,
        result: CrawlSessionResult,
        fetcher: Any,
        on_progress: Callable[[str, CrawlSessionResult], None] | None,
        should_cancel: Callable[[], bool] | None,
    ) -> None:
        while queue and result.pages_crawled < config.max_pages:
            if should_cancel and should_cancel():
                result.cancelled = True
                result.logs.append(_log_entry("WARN", "Crawl cancelled by operator"))
                break

            url = queue.pop(0)
            if url in visited:
                continue
            visited.add(url)

            try:
                validate_public_url(url, allow_private=self.allow_private)
            except SSRFError as exc:
                result.blocked_urls.append(url)
                result.logs.append(_log_entry("ERROR", f"SSRF policy blocked {url}: {exc}"))
                continue

            delay = config.throttle_seconds
            if config.respect_robots_txt:
                allowed, robots_delay = await self.robots.can_fetch(url)
                if not allowed:
                    result.blocked_urls.append(url)
                    result.logs.append(_log_entry("WARN", f"Disallowed by robots.txt: {url}"))
                    continue
                if robots_delay is not None:
                    delay = max(delay, robots_delay)

            await self.throttler.wait_turn(url, delay)
            result.logs.append(_log_entry("INFO", f"Fetching {url}"))
            if on_progress:
                on_progress(url, result)

            try:
                page = await self._fetch_with_retry(url, fetcher, result)
                if page is None:
                    continue
            except Exception as exc:
                result.errors.append(f"{url}: {exc}")
                result.logs.append(_log_entry("ERROR", f"Failed {url}: {exc}"))
                continue

            result.pages_crawled += 1
            result.bytes_downloaded += page.bytes_downloaded

            extracted = self.extractor.extract(
                html=page.html,
                page_url=page.url,
                item_selector=config.item_selector,
                field_selectors=config.field_selectors,
                pagination_selector=config.pagination_selector,
                extraction_mode=config.extraction_mode,
            )
            if result.dom_fingerprint is None and extracted.dom_fingerprint:
                result.dom_fingerprint = extracted.dom_fingerprint

            for item in extracted.items:
                item["_source_page"] = page.url
                result.raw_items.append(item)

            result.logs.append(
                _log_entry("INFO", f"Parsed {len(extracted.items)} items from {page.url} ({page.bytes_downloaded} B)")
            )
            if on_progress:
                on_progress(page.url, result)

            if extracted.next_page_url and extracted.next_page_url not in visited:
                queue.append(extracted.next_page_url)
