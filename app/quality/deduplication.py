from difflib import SequenceMatcher

from app.quality.enrichment import EnrichedItem


def deduplicate_items(
    items: list[EnrichedItem],
    similarity_threshold: float = 0.92,
) -> int:
    """
    Mark exact and near-duplicate items in-place.
    Returns count of items flagged as duplicates.
    """
    seen_keys: dict[str, int] = {}
    seen_hashes: dict[str, int] = {}
    accepted_indices: list[int] = []
    dup_count = 0

    for idx, item in enumerate(items):
        if item.item_key in seen_keys:
            item.is_duplicate = True
            item.duplicate_of_index = seen_keys[item.item_key]
            dup_count += 1
            continue

        if item.content_hash in seen_hashes:
            item.is_duplicate = True
            item.duplicate_of_index = seen_hashes[item.content_hash]
            dup_count += 1
            continue

        # Fuzzy title + price check against already accepted items
        matched_idx: int | None = None
        for prev_idx in accepted_indices:
            prev = items[prev_idx]
            if item.price_amount != prev.price_amount:
                continue
            ratio = SequenceMatcher(None, item.title.lower(), prev.title.lower()).ratio()
            if ratio >= similarity_threshold:
                matched_idx = prev_idx
                break

        if matched_idx is not None:
            item.is_duplicate = True
            item.duplicate_of_index = matched_idx
            dup_count += 1
            continue

        seen_keys[item.item_key] = idx
        seen_hashes[item.content_hash] = idx
        accepted_indices.append(idx)

    return dup_count
