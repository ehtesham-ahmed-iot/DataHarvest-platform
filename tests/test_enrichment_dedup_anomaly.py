from decimal import Decimal

from app.quality.anomaly import detect_anomalies
from app.quality.deduplication import deduplicate_items
from app.quality.enrichment import enrich_raw_item, normalize_url, parse_price


def test_parse_price_us_and_eu():
    assert parse_price("$1,299.99") == (Decimal("1299.99"), "USD")
    assert parse_price("€ 49,50") == (Decimal("49.50"), "EUR")
    assert parse_price("£51.77") == (Decimal("51.77"), "GBP")
    assert parse_price("1.234,56 €") == (Decimal("1234.56"), "EUR")


def test_normalize_url_strips_tracking():
    raw = "HTTPS://Example.COM/products/item-1/?utm_source=ads&id=42&fbclid=xyz"
    assert normalize_url(raw) == "https://example.com/products/item-1?id=42"


def test_deduplication_exact_and_fuzzy():
    items = [
        enrich_raw_item({"title": "ThinkPad X1 Carbon Gen 11", "price": "$1499.00", "url": "https://shop.test/1"}),
        enrich_raw_item({"title": "ThinkPad X1 Carbon Gen 11", "price": "$1499.00", "url": "https://shop.test/1?utm_source=nav"}),
        enrich_raw_item({"title": "ThinkPad X1 Carbon Gen 11 Laptop", "price": "$1499.00", "url": "https://shop.test/2"}),
        enrich_raw_item({"title": "MacBook Air M3", "price": "$1099.00", "url": "https://shop.test/3"}),
    ]
    dups = deduplicate_items(items, similarity_threshold=0.85)
    assert dups == 2
    assert items[0].is_duplicate is False
    assert items[1].is_duplicate is True
    assert items[2].is_duplicate is True
    assert items[3].is_duplicate is False


def test_anomaly_detection_historical_shift():
    item_a = enrich_raw_item({"title": "SSD 1TB", "price": "$25.00", "url": "https://shop.test/ssd"})
    item_b = enrich_raw_item({"title": "RAM 32GB", "price": "$95.00", "url": "https://shop.test/ram"})
    historical = {
        item_a.item_key: Decimal("100.00"),  # 75% drop -> anomaly
        item_b.item_key: Decimal("90.00"),   # 5.5% change -> normal
    }
    flagged = detect_anomalies([item_a, item_b], historical_prices=historical, pct_threshold=50.0)
    assert flagged == 1
    assert item_a.is_anomaly is True
    assert item_b.is_anomaly is False
