import asyncio
from dataclasses import dataclass
from typing import Any

from playwright.async_api import Browser, BrowserContext, Playwright, async_playwright

from app.core.ssrf import SSRFError, is_safe_url_for_browser, validate_public_url


@dataclass
class RenderedPage:
    url: str
    html: str
    status_code: int | None
    bytes_downloaded: int


class PlaywrightBrowserPool:
    """Manages a bounded pool of headless Chromium contexts for JS-rendered pages."""

    def __init__(
        self,
        pool_size: int = 3,
        timeout_ms: int = 30000,
        user_agent: str = "DataHarvestBot/1.0",
        block_heavy_assets: bool = True,
        allow_private_urls: bool = False,
        max_response_bytes: int = 10 * 1024 * 1024,
    ) -> None:
        self.pool_size = max(1, pool_size)
        self.timeout_ms = timeout_ms
        self.user_agent = user_agent
        self.block_heavy_assets = block_heavy_assets
        self.allow_private_urls = allow_private_urls
        self.max_response_bytes = max_response_bytes
        self._semaphore = asyncio.Semaphore(self.pool_size)
        self._playwright: Playwright | None = None
        self._browser: Browser | None = None

    async def __aenter__(self) -> "PlaywrightBrowserPool":
        self._playwright = await async_playwright().start()
        self._browser = await self._playwright.chromium.launch(
            headless=True,
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if self._browser is not None:
            await self._browser.close()
            self._browser = None
        if self._playwright is not None:
            await self._playwright.stop()
            self._playwright = None

    async def fetch(self, url: str, proxy_url: str | None = None) -> RenderedPage:
        if self._browser is None:
            raise RuntimeError("PlaywrightBrowserPool must be entered via 'async with'")

        validate_public_url(url, allow_private=self.allow_private_urls)

        async with self._semaphore:
            context_kwargs: dict[str, Any] = {
                "user_agent": self.user_agent,
                "ignore_https_errors": False,
            }
            if proxy_url:
                context_kwargs["proxy"] = {"server": proxy_url}

            context: BrowserContext = await self._browser.new_context(**context_kwargs)
            total_bytes = 0
            status_code: int | None = None
            try:
                page = await context.new_page()
                page.set_default_timeout(self.timeout_ms)

                async def _route_handler(route):
                    req_url = route.request.url
                    if req_url.startswith(("http://", "https://")) and not is_safe_url_for_browser(
                        req_url, allow_private=self.allow_private_urls
                    ):
                        await route.abort("accessdenied")
                        return
                    if self.block_heavy_assets and route.request.resource_type in {"image", "media", "font"}:
                        await route.abort()
                        return
                    await route.continue_()

                await page.route("**/*", _route_handler)

                def _on_response(response):
                    nonlocal total_bytes
                    headers = response.headers
                    if "content-length" in headers:
                        try:
                            total_bytes += int(headers["content-length"])
                        except ValueError:
                            pass

                page.on("response", _on_response)
                response = await page.goto(url, wait_until="networkidle")
                if response is not None:
                    status_code = response.status
                final_url = page.url
                if final_url.startswith(("http://", "https://")):
                    if not is_safe_url_for_browser(final_url, allow_private=self.allow_private_urls):
                        raise SSRFError(f"Redirected to blocked destination: {final_url}")

                html = await page.content()
                if len(html.encode("utf-8")) > self.max_response_bytes:
                    html = html[: self.max_response_bytes]
                if total_bytes == 0:
                    total_bytes = len(html.encode("utf-8"))
                return RenderedPage(
                    url=final_url,
                    html=html,
                    status_code=status_code,
                    bytes_downloaded=total_bytes,
                )
            finally:
                await context.close()
