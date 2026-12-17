import json
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urljoin

import httpx
from bs4 import BeautifulSoup, Tag

from app.core.config import get_settings
from app.core.ssrf import validate_public_url
from app.crawler.browser_pool import PlaywrightBrowserPool
from app.crawler.compliance import RobotsComplianceChecker
from app.crawler.extractor import HtmlExtractor

_CAPTCHA_MARKERS = (
    "g-recaptcha",
    "h-captcha",
    "cf-turnstile",
    "challenge-platform",
    "verify you are human",
)

_PRICE_RE = re.compile(r"(?:[$€£₹¥]|USD|EUR|GBP|INR)\s*\d[\d.,]*|\d[\d.,]*\s*(?:€|£|USD|EUR|GBP|INR)")


@dataclass
class AnalyzeResult:
    url: str
    final_url: str
    status_code: int | None
    robots_allowed: bool
    recommended_engine: str
    extraction_mode: str
    suggested_item_selector: str
    suggested_field_selectors: dict[str, list[str]]
    suggested_pagination_selector: str | None
    detected_fields: list[str]
    preview_items: list[dict[str, Any]] = field(default_factory=list)
    json_ld_count: int = 0
    meta_tags_found: dict[str, str] = field(default_factory=dict)
    restricted_reason: str | None = None
    notes: list[str] = field(default_factory=list)


def _extract_json_ld(soup: BeautifulSoup, page_url: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        raw = script.string or script.get_text()
        if not raw or not raw.strip():
            continue
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            continue

        nodes = data if isinstance(data, list) else [data]
        for node in nodes:
            if not isinstance(node, dict):
                continue
            if "@graph" in node and isinstance(node["@graph"], list):
                nodes.extend([g for g in node["@graph"] if isinstance(g, dict)])
                continue
            node_type = str(node.get("@type", "")).lower()
            if node_type in {"product", "offer", "book", "article", "newsarticle"}:
                offers = node.get("offers")
                if isinstance(offers, list) and offers:
                    offers = offers[0]
                price = None
                avail = None
                if isinstance(offers, dict):
                    curr = offers.get("priceCurrency", "")
                    p = offers.get("price")
                    if p is not None:
                        price = f"{curr} {p}".strip()
                    avail = offers.get("availability")
                    if isinstance(avail, str) and "/" in avail:
                        avail = avail.rsplit("/", 1)[-1]
                img = node.get("image")
                if isinstance(img, list) and img:
                    img = img[0]
                if isinstance(img, dict):
                    img = img.get("url")
                items.append(
                    {
                        "title": node.get("name") or node.get("headline"),
                        "price": price,
                        "description": node.get("description"),
                        "url": urljoin(page_url, str(node.get("url"))) if node.get("url") else page_url,
                        "image_url": urljoin(page_url, str(img)) if img else None,
                        "availability": avail,
                    }
                )
    return [it for it in items if it.get("title")]


def _extract_meta_tags(soup: BeautifulSoup) -> dict[str, str]:
    found: dict[str, str] = {}
    for tag in soup.find_all("meta"):
        key = tag.get("property") or tag.get("name")
        val = tag.get("content")
        if isinstance(key, str) and isinstance(val, str) and key.strip() and val.strip():
            if key.lower() in {
                "og:title",
                "og:description",
                "og:image",
                "og:url",
                "description",
                "product:price:amount",
                "product:price:currency",
            }:
                found[key.lower()] = val.strip()
    return found


def _css_for_tag(tag: Tag) -> str:
    classes = [c for c in (tag.get("class") or []) if c and not c.startswith(("js-", "is-"))]
    if classes:
        return f"{tag.name}.{'.'.join(classes[:2])}"
    return tag.name


def _discover_repeated_pattern(soup: BeautifulSoup) -> tuple[str | None, dict[str, list[str]]]:
    """Find the most prominent repeated card/row container and infer field selectors."""
    candidates: Counter[str] = Counter()
    sample_nodes: dict[str, Tag] = {}

    for tag in soup.find_all(["article", "li", "div", "tr"]):
        classes = tag.get("class") or []
        if not classes and tag.name not in {"article", "tr"}:
            continue
        sig = _css_for_tag(tag)
        # Skip tiny nav items without text or links
        text = tag.get_text(" ", strip=True)
        if len(text) < 10:
            continue
        if tag.find(["a", "h1", "h2", "h3", "h4", "span", "p"]):
            candidates[sig] += 1
            sample_nodes.setdefault(sig, tag)

    best_sig: str | None = None
    best_score = 0
    for sig, count in candidates.items():
        if count < 3:
            continue
        node = sample_nodes[sig]
        # Prefer containers that have a heading/link or price
        score = count
        if node.find(["h1", "h2", "h3", "h4"]):
            score += 10
        if _PRICE_RE.search(node.get_text(" ", strip=True)):
            score += 15
        if node.find("img"):
            score += 5
        if score > best_score:
            best_score = score
            best_sig = sig

    if not best_sig:
        return None, {}

    sample = sample_nodes[best_sig]
    fields: dict[str, list[str]] = {}

    # Title
    title_sels: list[str] = []
    for h in ("h1", "h2", "h3", "h4"):
        h_tag = sample.find(h)
        if h_tag:
            a_tag = h_tag.find("a")
            if a_tag and a_tag.get("title"):
                title_sels.append(f"{h} a::attr(title)")
            title_sels.append(f"{h} a" if a_tag else h)
    for cls_hint in (".title", ".product-title", ".name", "span.text", "a"):
        if sample.select_one(cls_hint):
            title_sels.append(cls_hint)
    if title_sels:
        fields["title"] = list(dict.fromkeys(title_sels))

    # Price (prefer innermost/leaf elements with short text so wrapper divs aren't matched)
    price_candidates: list[tuple[int, str]] = []
    for el in sample.find_all(["span", "p", "div", "strong", "b"]):
        if el.find(["div", "p", "ul", "table"]):
            continue
        txt = el.get_text(" ", strip=True)
        if len(txt) <= 45 and _PRICE_RE.search(txt):
            price_candidates.append((len(txt), _css_for_tag(el)))
    if price_candidates:
        price_candidates.sort(key=lambda x: x[0])
        fields["price"] = list(dict.fromkeys(sel for _, sel in price_candidates[:3]))

    # URL
    if sample.find("a", href=True):
        fields["url"] = ["h3 a::attr(href)", "h2 a::attr(href)", "a::attr(href)"]

    # Image
    if sample.find("img"):
        fields["image_url"] = ["img::attr(src)", "img::attr(data-src)"]

    # Auto-detect individual semantic child fields (e.g. .country-capital, .country-population, .country-area)
    _skip_tokens = {"row", "col", "item", "card", "info", "header", "footer", "title", "price", "name", "btn", "button", "badge"}
    for el in sample.find_all(["span", "dd", "td", "small", "div"]):
        classes = el.get("class") or []
        if not classes:
            continue
        # Only leaf-like elements with short text
        if el.find(["div", "p", "ul", "table"]):
            continue
        txt = el.get_text(" ", strip=True)
        if not txt or len(txt) > 120:
            continue
        raw_cls = classes[0].lower()
        # Derive clean field name: "country-capital" -> "capital", "author" -> "author"
        part = raw_cls.split("-")[-1].split("_")[-1]
        if not part or part in _skip_tokens or part in fields or len(part) < 3:
            continue
        sel = _css_for_tag(el)
        if sel not in [s for slist in fields.values() for s in slist]:
            fields[part] = [sel]

    # Description / details fallback if no individual fields were found
    if "description" not in fields and len(fields) <= 2:
        for desc_sel in (".description", ".desc", "p", "small.author", ".country-info", "[class*='info']"):
            if sample.select_one(desc_sel):
                fields["description"] = [desc_sel]
                break

    # Availability
    for avail_sel in (".availability", ".instock", ".stock"):
        if sample.select_one(avail_sel):
            fields["availability"] = [avail_sel]
            break

    return best_sig, fields


def _discover_pagination_selector(soup: BeautifulSoup) -> str | None:
    for sel in ('a[rel="next"]', "li.next a", "a.next", ".pagination a.next"):
        if soup.select_one(sel):
            return sel
    return None


def _needs_js_rendering(html: str, item_selector: str | None) -> bool:
    soup = BeautifulSoup(html, "lxml")
    body = soup.body
    body_text = body.get_text(" ", strip=True) if body else ""
    if item_selector is None and len(body_text) < 200:
        return True
    if item_selector is None and (
        soup.select_one("#root, #app, #__next") is not None
        or "document.write" in html
        or "window.__INITIAL_STATE__" in html
    ):
        return True
    return False


async def analyze_website(
    url: str,
    custom_item_selector: str | None = None,
    custom_field_selectors: dict[str, list[str]] | None = None,
    custom_pagination_selector: str | None = None,
    force_engine: str | None = None,
) -> AnalyzeResult:
    settings = get_settings()
    validated_url = validate_public_url(url, allow_private=not settings.enable_ssrf_protection)

    robots = RobotsComplianceChecker(user_agent=settings.crawler_user_agent)
    robots_allowed, _ = await robots.can_fetch(validated_url)
    if not robots_allowed:
        return AnalyzeResult(
            url=validated_url,
            final_url=validated_url,
            status_code=None,
            robots_allowed=False,
            recommended_engine="static",
            extraction_mode="listing",
            suggested_item_selector="",
            suggested_field_selectors={},
            suggested_pagination_selector=None,
            detected_fields=[],
            restricted_reason="Disallowed by target site's robots.txt policy",
        )

    notes: list[str] = []
    html = ""
    final_url = validated_url
    status_code: int | None = None

    if force_engine != "playwright":
        try:
            async with httpx.AsyncClient(
                timeout=15.0,
                headers={"User-Agent": settings.crawler_user_agent},
                follow_redirects=True,
            ) as client:
                resp = await client.get(validated_url)
                status_code = resp.status_code
                final_url = validate_public_url(str(resp.url), allow_private=not settings.enable_ssrf_protection)
                if status_code in (401, 403):
                    return AnalyzeResult(
                        url=validated_url,
                        final_url=final_url,
                        status_code=status_code,
                        robots_allowed=True,
                        recommended_engine="static",
                        extraction_mode="listing",
                        suggested_item_selector="",
                        suggested_field_selectors={},
                        suggested_pagination_selector=None,
                        detected_fields=[],
                        restricted_reason=f"Target returned HTTP {status_code} (authorization or access restricted)",
                    )
                if status_code == 429:
                    return AnalyzeResult(
                        url=validated_url,
                        final_url=final_url,
                        status_code=status_code,
                        robots_allowed=True,
                        recommended_engine="static",
                        extraction_mode="listing",
                        suggested_item_selector="",
                        suggested_field_selectors={},
                        suggested_pagination_selector=None,
                        detected_fields=[],
                        restricted_reason="Target returned HTTP 429 (rate limited)",
                    )
                resp.raise_for_status()
                html = resp.text[: settings.max_response_bytes]
        except httpx.HTTPError as exc:
            notes.append(f"Static fetch failed: {exc}")

    lower_html = html.lower()
    if any(marker in lower_html for marker in _CAPTCHA_MARKERS):
        return AnalyzeResult(
            url=validated_url,
            final_url=final_url,
            status_code=status_code,
            robots_allowed=True,
            recommended_engine="static",
            extraction_mode="listing",
            suggested_item_selector="",
            suggested_field_selectors={},
            suggested_pagination_selector=None,
            detected_fields=[],
            restricted_reason="Anti-bot or CAPTCHA challenge detected; automated bypass is disabled",
        )

    soup = BeautifulSoup(html, "lxml") if html else BeautifulSoup("", "lxml")
    item_sel, field_sels = _discover_repeated_pattern(soup)
    recommended_engine = "static"

    if force_engine == "playwright" or (force_engine is None and _needs_js_rendering(html, item_sel)):
        recommended_engine = "playwright"
        notes.append("Dynamic JS rendering detected; inspecting via headless Chromium")
        async with PlaywrightBrowserPool(
            pool_size=1,
            timeout_ms=settings.playwright_timeout_ms,
            user_agent=settings.crawler_user_agent,
            allow_private_urls=not settings.enable_ssrf_protection,
        ) as pool:
            rendered = await pool.fetch(validated_url)
            html = rendered.html
            final_url = rendered.url
            status_code = rendered.status_code
            soup = BeautifulSoup(html, "lxml")
            item_sel, field_sels = _discover_repeated_pattern(soup)

    json_ld_items = _extract_json_ld(soup, final_url)
    meta_tags = _extract_meta_tags(soup)
    pag_sel = custom_pagination_selector or _discover_pagination_selector(soup)

    if custom_item_selector and custom_field_selectors:
        item_sel = custom_item_selector
        field_sels = custom_field_selectors
        extraction_mode = "listing"
    elif item_sel and field_sels:
        extraction_mode = "listing"
    else:
        extraction_mode = "single_page"
        item_sel = "body"
        field_sels = {
            "title": ["h1", "title"],
            "price": [".price", "[itemprop='price']"],
            "description": ["p"],
            "image_url": ["img::attr(src)"],
        }

    extractor = HtmlExtractor()
    extracted = extractor.extract(
        html=html,
        page_url=final_url,
        item_selector=item_sel,
        field_selectors=field_sels,
        pagination_selector=pag_sel,
        extraction_mode=extraction_mode,
    )

    preview_items = extracted.items[:10]
    if extraction_mode == "single_page" and json_ld_items:
        preview_items = json_ld_items[:10]
    elif extraction_mode == "single_page" and meta_tags and preview_items:
        preview_items[0].setdefault("title", meta_tags.get("og:title"))
        preview_items[0].setdefault("description", meta_tags.get("og:description") or meta_tags.get("description"))
        preview_items[0].setdefault("image_url", meta_tags.get("og:image"))

    detected_fields = [
        k
        for k in field_sels.keys()
        if any(it.get(k) is not None for it in preview_items)
    ]

    return AnalyzeResult(
        url=validated_url,
        final_url=final_url,
        status_code=status_code,
        robots_allowed=True,
        recommended_engine=recommended_engine,
        extraction_mode=extraction_mode,
        suggested_item_selector=item_sel,
        suggested_field_selectors=field_sels,
        suggested_pagination_selector=pag_sel,
        detected_fields=detected_fields,
        preview_items=preview_items,
        json_ld_count=len(json_ld_items),
        meta_tags_found=meta_tags,
        notes=notes,
    )
