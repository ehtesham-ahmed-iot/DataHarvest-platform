from app.crawler.extractor import HtmlExtractor

SAMPLE_HTML = """
<html>
  <body>
    <div class="grid">
      <article class="card">
        <h3 class="title-new"><a href="/p/101" title="Mechanical Keyboard">Mech KB</a></h3>
        <span class="price">$89.00</span>
      </article>
      <article class="card">
        <h3><a href="/p/102">USB-C Hub</a></h3>
        <span class="sale-price">$34.50</span>
      </article>
    </div>
    <a class="next" href="/catalog?page=2">Next</a>
  </body>
</html>
"""


def test_html_extractor_fallback_selectors_and_pagination():
    extractor = HtmlExtractor()
    out = extractor.extract(
        html=SAMPLE_HTML,
        page_url="https://store.example.com/catalog?page=1",
        item_selector="article.card",
        field_selectors={
            "title": ["h3.title-new a::attr(title)", "h3 a"],
            "price": [".price", ".sale-price"],
            "url": ["h3 a::attr(href)"],
        },
        pagination_selector="a.next",
    )
    assert len(out.items) == 2
    assert out.items[0]["title"] == "Mechanical Keyboard"
    assert out.items[0]["price"] == "$89.00"
    assert out.items[0]["url"] == "https://store.example.com/p/101"
    assert out.items[1]["title"] == "USB-C Hub"
    assert out.items[1]["price"] == "$34.50"
    assert out.next_page_url == "https://store.example.com/catalog?page=2"
    assert out.dom_fingerprint is not None
