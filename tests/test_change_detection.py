from decimal import Decimal

from app.quality.change_detection import detect_run_changes
from app.quality.enrichment import enrich_raw_item


def test_detect_run_changes_new_removed_price_content_and_layout():
    prev_1 = enrich_raw_item({"title": "Widget A", "price": "$10.00", "url": "https://x.test/a"})
    prev_2 = enrich_raw_item({"title": "Widget B", "price": "$20.00", "url": "https://x.test/b"})
    prev_3 = enrich_raw_item({"title": "Widget C", "price": "$30.00", "url": "https://x.test/c"})

    curr_1 = enrich_raw_item({"title": "Widget A", "price": "$12.50", "url": "https://x.test/a"})
    curr_2 = enrich_raw_item({"title": "Widget B Updated", "price": "$20.00", "url": "https://x.test/b"})
    curr_4 = enrich_raw_item({"title": "Widget D", "price": "$40.00", "url": "https://x.test/d"})

    changes = detect_run_changes(
        current_items=[curr_1, curr_2, curr_4],
        previous_items=[prev_1, prev_2, prev_3],
        current_fingerprint="fp_new",
        previous_fingerprint="fp_old",
    )

    by_type = {c.change_type: c for c in changes}
    assert "layout_drift" in by_type
    assert "new" in by_type
    assert by_type["new"].new_value == "Widget D"
    assert "removed" in by_type
    assert by_type["removed"].old_value == "Widget C"
    assert "price_changed" in by_type
    assert by_type["price_changed"].price_delta == Decimal("2.50")
    assert by_type["price_changed"].price_pct_change == 25.0
    assert "content_changed" in by_type
    assert by_type["content_changed"].similarity_score is not None


def test_partial_crawl_prevents_false_removals():
    prev_1 = enrich_raw_item({"title": "Widget A", "price": "$10.00", "url": "https://x.test/a"})
    prev_2 = enrich_raw_item({"title": "Widget B", "price": "$20.00", "url": "https://x.test/b"})
    curr_1 = enrich_raw_item({"title": "Widget A", "price": "$10.00", "url": "https://x.test/a"})

    changes = detect_run_changes(
        current_items=[curr_1],
        previous_items=[prev_1, prev_2],
        is_partial_or_failed=True,
    )
    assert all(c.change_type != "removed" for c in changes)
