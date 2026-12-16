import hashlib
import json
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from pydantic import BaseModel, Field, ValidationError, field_validator

_CURRENCY_SYMBOLS: dict[str, str] = {
    "$": "USD",
    "US$": "USD",
    "€": "EUR",
    "£": "GBP",
    "₹": "INR",
    "¥": "JPY",
    "CAD": "CAD",
    "AUD": "AUD",
    "USD": "USD",
    "EUR": "EUR",
    "GBP": "GBP",
    "INR": "INR",
}

_TRACKING_PARAMS = {"utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content", "fbclid", "gclid", "ref"}


def parse_price(raw_price: str | int | float | Decimal | None) -> tuple[Decimal | None, str | None]:
    if raw_price is None:
        return None, None
    if isinstance(raw_price, (int, float, Decimal)):
        return Decimal(str(raw_price)).quantize(Decimal("0.01")), None

    text = str(raw_price).strip()
    if not text:
        return None, None

    currency: str | None = None
    for token, code in _CURRENCY_SYMBOLS.items():
        if token in text:
            currency = code
            break

    match = re.search(r"[-+]?\d[\d.,\s]*\d|[-+]?\d", text)
    if not match:
        return None, currency

    num_str = match.group(0).replace(" ", "")
    if "," in num_str and "." in num_str:
        if num_str.rfind(",") > num_str.rfind("."):
            num_str = num_str.replace(".", "").replace(",", ".")
        else:
            num_str = num_str.replace(",", "")
    elif "," in num_str:
        parts = num_str.split(",")
        if len(parts[-1]) == 2:
            num_str = num_str.replace(",", ".")
        else:
            num_str = num_str.replace(",", "")

    try:
        amount = Decimal(num_str).quantize(Decimal("0.01"))
    except InvalidOperation:
        return None, currency
    return amount, currency


def normalize_url(url: str | None) -> str | None:
    if not url:
        return None
    cleaned = url.strip()
    if not cleaned:
        return None
    parsed = urlparse(cleaned)
    if not parsed.scheme or not parsed.netloc:
        return cleaned
    filtered_qs = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=False)
        if k.lower() not in _TRACKING_PARAMS
    ]
    path = parsed.path.rstrip("/") or "/"
    return urlunparse(
        (
            parsed.scheme.lower(),
            parsed.netloc.lower(),
            path,
            "",
            urlencode(sorted(filtered_qs)),
            "",
        )
    )


class RawScrapedItem(BaseModel):
    title: str = Field(..., min_length=1, max_length=512)
    url: str | None = None
    price: str | int | float | Decimal | None = None
    description: str | None = None
    image_url: str | None = None
    availability: str | None = None
    external_id: str | None = None
    extra_data: dict[str, Any] = Field(default_factory=dict)

    @field_validator("title")
    @classmethod
    def clean_title(cls, v: str) -> str:
        collapsed = " ".join(v.split())
        if not collapsed:
            raise ValueError("title cannot be blank")
        return collapsed

    @field_validator("description", "availability")
    @classmethod
    def clean_optional_text(cls, v: str | None) -> str | None:
        if v is None:
            return None
        collapsed = " ".join(v.split())
        return collapsed or None


@dataclass
class EnrichedItem:
    item_key: str
    content_hash: str
    title: str
    url: str | None
    source_page_url: str | None
    image_url: str | None
    availability: str | None
    price_amount: Decimal | None
    currency: str | None
    raw_price: str | None
    description: str | None
    raw_data: dict[str, Any] = field(default_factory=dict)
    extra_data: dict[str, Any] = field(default_factory=dict)
    is_valid: bool = True
    validation_errors: list[str] = field(default_factory=list)
    is_duplicate: bool = False
    duplicate_of_index: int | None = None
    is_anomaly: bool = False
    anomaly_reason: str | None = None


def enrich_raw_item(
    raw: dict[str, Any],
    required_fields: list[str] | None = None,
) -> EnrichedItem:
    known_keys = {
        "title",
        "url",
        "price",
        "description",
        "image_url",
        "image",
        "availability",
        "external_id",
        "_source_page",
    }
    raw_snapshot = {k: v for k, v in raw.items() if k != "_source_page"}
    extra = {k: v for k, v in raw.items() if k not in known_keys and v is not None}

    raw_price_str = str(raw["price"]).strip() if raw.get("price") is not None else None
    raw_image = raw.get("image_url") or raw.get("image")
    payload = {
        "title": raw.get("title") or "",
        "url": raw.get("url"),
        "price": raw.get("price"),
        "description": raw.get("description"),
        "image_url": raw_image,
        "availability": raw.get("availability"),
        "external_id": raw.get("external_id"),
        "extra_data": extra,
    }

    errors: list[str] = []
    try:
        validated = RawScrapedItem(**payload)
        is_valid = True
        title = validated.title
        norm_url = normalize_url(validated.url)
        norm_img = normalize_url(validated.image_url)
        availability = validated.availability
        description = validated.description
        price_amount, currency = parse_price(validated.price)
    except ValidationError as exc:
        is_valid = False
        errors.extend(f"{'.'.join(str(x) for x in err['loc'])}: {err['msg']}" for err in exc.errors())
        title = " ".join(str(raw.get("title") or "Untitled").split())[:512] or "Untitled"
        norm_url = normalize_url(raw.get("url"))
        norm_img = normalize_url(raw_image)
        availability = " ".join(str(raw.get("availability")).split()) if raw.get("availability") else None
        description = " ".join(str(raw.get("description")).split()) if raw.get("description") else None
        price_amount, currency = parse_price(raw.get("price"))

    if raw_price_str and price_amount is None:
        is_valid = False
        errors.append(f"price: could not parse numeric value from '{raw_price_str}'")

    if required_fields:
        for req in required_fields:
            if req == "price" and price_amount is None:
                is_valid = False
                errors.append("price: required by quality rules")
            elif req != "price" and not raw.get(req):
                is_valid = False
                errors.append(f"{req}: required by quality rules")

    ext_id = raw.get("external_id")
    key_basis = str(ext_id).strip() if ext_id else (norm_url or title.lower())
    item_key = hashlib.sha256(key_basis.encode("utf-8")).hexdigest()[:32]

    hash_payload = {
        "title": title.lower(),
        "price": str(price_amount) if price_amount is not None else None,
        "currency": currency,
        "availability": availability.lower() if availability else None,
        "description": description.lower() if description else None,
        "extra": extra,
    }
    content_hash = hashlib.sha256(
        json.dumps(hash_payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()

    return EnrichedItem(
        item_key=item_key,
        content_hash=content_hash,
        title=title,
        url=norm_url,
        source_page_url=raw.get("_source_page"),
        image_url=norm_img,
        availability=availability,
        price_amount=price_amount,
        currency=currency,
        raw_price=raw_price_str,
        description=description,
        raw_data=raw_snapshot,
        extra_data=extra,
        is_valid=is_valid,
        validation_errors=errors,
    )
