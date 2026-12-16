from app.crawler.extractor import HtmlExtractor
from app.quality.change_detection import detect_run_changes
from app.quality.deduplication import deduplicate_items
from app.quality.enrichment import enrich_raw_item


def test_controlled_snapshot_diff_price_new_removed_and_layout():
    snap_1_html = """
    <html><body>
      <article class="card">
        <h2><a href="/p/1">Alpha Mouse</a></h2>
        <span class="price">$25.00</span>
        <span class="stock">In Stock</span>
      </article>
      <article class="card">
        <h2><a href="/p/2">Beta Keyboard</a></h2>
        <span class="price">$70.00</span>
        <span class="stock">In Stock</span>
      </article>
    </body></html>
    """
    snap_2_html = """
    <html><body>
      <article class="card-v2">
        <h2><a href="/p/1">Alpha Mouse</a></h2>
        <span class="price">$30.00</span>
        <span class="stock">Low Stock</span>
      </article>
      <article class="card-v2">
        <h2><a href="/p/3">Gamma Monitor</a></h2>
        <span class="price">$220.00</span>
        <span class="stock">In Stock</span>
      </article>
    </body></html>
    """
    ext = HtmlExtractor()
    r1 = ext.extract(
        snap_1_html,
        "https://shop.example.com",
        "article.card",
        {"title": ["h2 a"], "price": [".price"], "availability": [".stock"], "url": ["h2 a::attr(href)"]},
    )
    r2 = ext.extract(
        snap_2_html,
        "https://shop.example.com",
        "article.card-v2",
        {"title": ["h2 a"], "price": [".price"], "availability": [".stock"], "url": ["h2 a::attr(href)"]},
    )

    items_1 = [enrich_raw_item(x) for x in r1.items]
    items_2 = [enrich_raw_item(x) for x in r2.items]
    deduplicate_items(items_1)
    deduplicate_items(items_2)

    changes = detect_run_changes(
        current_items=items_2,
        previous_items=items_1,
        current_fingerprint=r2.dom_fingerprint,
        previous_fingerprint=r1.dom_fingerprint,
    )
    types = {c.change_type for c in changes}
    assert {"new", "removed", "price_changed", "availability_changed", "layout_drift"}.issubset(types)
