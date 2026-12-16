from dataclasses import dataclass, field
from typing import Any

import httpx

from app.core.config import get_settings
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


class CrawlEngine:
    """Executes multi-page crawls across static (httpx) and dynamic (Playwright) targets."""

    def __init__(self) -> None:
        settings = get_settings()
        self.user_agent = settings.crawler_user_agent
        self.pool_size = settings.playwright_pool_size
        self.timeout_ms = settings.playwright_timeout_ms
        self.robots = RobotsComplianceChecker(user_agent=self.user_agent)
        self.throttler = DomainThrottler()
        self.extractor = HtmlExtractor()

    async def run(
        self,
        config: CrawlSourceConfig,
        proxy_url: str | None = None,
    ) -> CrawlSessionResult:
        result = CrawlSessionResult()
        visited: set[str] = set()
        queue: list[str] = list(config.start_urls or [config.base_url])

        if config.engine == "playwright":
            async with PlaywrightBrowserPool(
                pool_size=self.pool_size,
                timeout_ms=self.timeout_ms,
                user_agent=self.user_agent,
            ) as pool:
                await self._crawl_loop(
                    queue=queue,
                    visited=visited,
                    config=config,
                    result=result,
                    fetcher=lambda url: pool.fetch(url, proxy_url=proxy_url),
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
                    resp.raise_for_status()
                    content = resp.content
                    return type(
                        "StaticPage",
                        (),
                        {
                            "url": str(resp.url),
                            "html": resp.text,
                            "bytes_downloaded": len(content),
                        },
                    )()

                await self._crawl_loop(
                    queue=queue,
                    visited=visited,
                    config=config,
                    result=result,
                    fetcher=_static_fetch,
                )

        return result

    async def _crawl_loop(
        self,
        queue: list[str],
        visited: set[str],
        config: CrawlSourceConfig,
        result: CrawlSessionResult,
        fetcher: Any,
    ) -> None:
        while queue and result.pages_crawled < config.max_pages:
            url = queue.pop(0)
            if url in visited:
                continue
            visited.add(url)

            delay = config.throttle_seconds
            if config.respect_robots_txt:
                allowed, robots_delay = await self.robots.can_fetch(url)
                if not allowed:
                    result.blocked_urls.append(url)
                    continue
                if robots_delay is not None:
                    delay = max(delay, robots_delay)

            await self.throttler.wait_turn(url, delay)

            try:
                page = await fetcher(url)
            except Exception as exc:
                result.errors.append(f"{url}: {exc}")
                continue

            result.pages_crawled += 1
            result.bytes_downloaded += page.bytes_downloaded

            extracted = self.extractor.extract(
                html=page.html,
                page_url=page.url,
                item_selector=config.item_selector,
                field_selectors=config.field_selectors,
                pagination_selector=config.pagination_selector,
            )
            if result.dom_fingerprint is None and extracted.dom_fingerprint:
                result.dom_fingerprint = extracted.dom_fingerprint

            for item in extracted.items:
                item.setdefault("_source_page", page.url)
                result.raw_items.append(item)

            if extracted.next_page_url and extracted.next_page_url not in visited:
                queue.append(extracted.next_page_url)
