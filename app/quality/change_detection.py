from dataclasses import dataclass
from decimal import Decimal
from difflib import SequenceMatcher
from typing import Protocol


class ComparableItem(Protocol):
    item_key: str
    content_hash: str
    title: str
    price_amount: Decimal | None
    description: str | None
    is_valid: bool
    is_duplicate: bool


@dataclass
class DetectedChange:
    item_key: str
    change_type: str  # new | removed | price_changed | content_changed | layout_drift
    field_name: str | None = None
    old_value: str | None = None
    new_value: str | None = None
    price_delta: Decimal | None = None
    price_pct_change: float | None = None
    similarity_score: float | None = None


def detect_run_changes(
    current_items: list[ComparableItem],
    previous_items: list[ComparableItem],
    current_fingerprint: str | None = None,
    previous_fingerprint: str | None = None,
) -> list[DetectedChange]:
    changes: list[DetectedChange] = []

    if previous_fingerprint and current_fingerprint and previous_fingerprint != current_fingerprint:
        changes.append(
            DetectedChange(
                item_key="__layout__",
                change_type="layout_drift",
                field_name="dom_fingerprint",
                old_value=previous_fingerprint,
                new_value=current_fingerprint,
            )
        )

    curr_map = {it.item_key: it for it in current_items if it.is_valid and not it.is_duplicate}
    prev_map = {it.item_key: it for it in previous_items if it.is_valid and not it.is_duplicate}

    # New listings
    for key, curr in curr_map.items():
        if key not in prev_map:
            changes.append(
                DetectedChange(
                    item_key=key,
                    change_type="new",
                    field_name="title",
                    new_value=curr.title,
                )
            )
            continue

        prev = prev_map[key]
        # Price change check
        if curr.price_amount != prev.price_amount and (
            curr.price_amount is not None or prev.price_amount is not None
        ):
            delta: Decimal | None = None
            pct: float | None = None
            if curr.price_amount is not None and prev.price_amount is not None:
                delta = curr.price_amount - prev.price_amount
                if prev.price_amount != 0:
                    pct = round(float(delta / prev.price_amount) * 100.0, 2)
            changes.append(
                DetectedChange(
                    item_key=key,
                    change_type="price_changed",
                    field_name="price_amount",
                    old_value=str(prev.price_amount) if prev.price_amount is not None else None,
                    new_value=str(curr.price_amount) if curr.price_amount is not None else None,
                    price_delta=delta,
                    price_pct_change=pct,
                )
            )

        # Content change check (title/description/hash)
        if curr.content_hash != prev.content_hash:
            if curr.title != prev.title:
                sim = round(SequenceMatcher(None, prev.title, curr.title).ratio(), 4)
                changes.append(
                    DetectedChange(
                        item_key=key,
                        change_type="content_changed",
                        field_name="title",
                        old_value=prev.title,
                        new_value=curr.title,
                        similarity_score=sim,
                    )
                )
            elif curr.description != prev.description:
                sim = round(
                    SequenceMatcher(None, prev.description or "", curr.description or "").ratio(),
                    4,
                )
                changes.append(
                    DetectedChange(
                        item_key=key,
                        change_type="content_changed",
                        field_name="description",
                        old_value=prev.description,
                        new_value=curr.description,
                        similarity_score=sim,
                    )
                )

    # Removed listings (only if previous run had items)
    if prev_map:
        for key, prev in prev_map.items():
            if key not in curr_map:
                changes.append(
                    DetectedChange(
                        item_key=key,
                        change_type="removed",
                        field_name="title",
                        old_value=prev.title,
                    )
                )

    return changes
