import hashlib
from dataclasses import dataclass
from typing import Any
from urllib.parse import urljoin

from bs4 import BeautifulSoup, Tag


@dataclass
class ExtractionOutput:
    items: list[dict[str, Any]]
    next_page_url: str | None
    dom_fingerprint: str | None


def _select_value(container: Tag, selector_expr: str) -> str | None:
    """
    Evaluate a CSS selector expression with optional ::attr(name) suffix.
    Example: 'a.product-link::attr(href)' or 'span.price'.
    """
    attr_name: str | None = None
    css = selector_expr.strip()
    if "::attr(" in css and css.endswith(")"):
        css_part, attr_part = css.split("::attr(", 1)
        css = css_part.strip()
        attr_name = attr_part[:-1].strip()

    target = container if css in ("", ":scope") else container.select_one(css)
    if target is None:
        return None

    if attr_name:
        val = target.get(attr_name)
        if isinstance(val, list):
            val = " ".join(val)
        return val.strip() if isinstance(val, str) and val.strip() else None

    if target.name == "img":
        for img_attr in ("src", "data-src"):
            val = target.get(img_attr)
            if isinstance(val, str) and val.strip():
                return val.strip()

    text = target.get_text(" ", strip=True)
    return text if text else None


def compute_dom_fingerprint(containers: list[Tag], sample_size: int = 5) -> str | None:
    """
    Build a deterministic structural hash of the first N matched item containers.
    Detects layout shifts when tag hierarchy or class signatures change.
    """
    if not containers:
        return None
    signatures: list[str] = []
    for node in containers[:sample_size]:
        parts: list[str] = []
        for el in [node, *node.find_all(True, limit=25)]:
            classes = ".".join(sorted(el.get("class") or []))
            parts.append(f"{el.name}:{classes}")
        signatures.append(">".join(parts))
    digest = hashlib.sha256("|".join(signatures).encode("utf-8")).hexdigest()
    return digest[:16]


class HtmlExtractor:
    """Extracts structured records from HTML using fallback CSS selector chains."""

    def extract(
        self,
        html: str,
        page_url: str,
        item_selector: str,
        field_selectors: dict[str, list[str]],
        pagination_selector: str | None = None,
        extraction_mode: str = "listing",
    ) -> ExtractionOutput:
        soup = BeautifulSoup(html, "lxml")
        if extraction_mode == "single_page":
            containers = soup.select(item_selector) if item_selector and item_selector != ":root" else [soup]
            if not containers:
                containers = [soup]
        else:
            containers = soup.select(item_selector)
        fingerprint = compute_dom_fingerprint(containers)

        extracted: list[dict[str, Any]] = []
        for node in containers:
            record: dict[str, Any] = {}
            for field_name, selectors in field_selectors.items():
                value: str | None = None
                for selector in selectors:
                    value = _select_value(node, selector)
                    if value is not None:
                        break
                if value is not None and field_name in {"url", "link", "image", "image_url"}:
                    value = urljoin(page_url, value)
                record[field_name] = value
            extracted.append(record)

        next_page_url: str | None = None
        if pagination_selector:
            next_el = soup.select_one(pagination_selector)
            if next_el is not None:
                href = next_el.get("href")
                if isinstance(href, str) and href.strip():
                    next_page_url = urljoin(page_url, href.strip())

        return ExtractionOutput(
            items=extracted,
            next_page_url=next_page_url,
            dom_fingerprint=fingerprint,
        )
