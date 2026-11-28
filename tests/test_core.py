"""Offline unit tests for core utilities, FTS5 knowledge store, price extraction, and parser helpers."""

import pytest

from beast_scraper.core.cache import AsyncSQLiteCache
from beast_scraper.core.knowledge import KnowledgeStore
from beast_scraper.core.proxy_manager import ProxyManager
from beast_scraper.core.rate_limit import validate_target_url
from beast_scraper.engines.papers_engine import build_bibtex, undo_inverted_index
from beast_scraper.engines.price_engine import extract_product_from_html, parse_price_value
from beast_scraper.engines.web_engine import _extract_structured
from beast_scraper.engines.youtube_engine import extract_video_id, format_chapter_markdown


def test_undo_inverted_index():
    inv = {"Attention": [0], "Is": [1], "All": [2], "You": [3], "Need": [4]}
    assert undo_inverted_index(inv) == "Attention Is All You Need"
    assert undo_inverted_index(None) is None


def test_build_bibtex():
    bib = build_bibtex(
        {
            "title": "Attention Is All You Need",
            "authors": ["Ashish Vaswani", "Noam Shazeer"],
            "year": 2017,
            "arxiv_id": "1706.03762",
        }
    )
    assert "@article{vaswani2017," in bib
    assert "eprint={1706.03762}" in bib


def test_extract_video_id():
    assert extract_video_id("dQw4w9WgXcQ") == "dQw4w9WgXcQ"
    assert extract_video_id("https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=10") == "dQw4w9WgXcQ"
    assert extract_video_id("https://youtu.be/dQw4w9WgXcQ") == "dQw4w9WgXcQ"
    assert extract_video_id("https://www.youtube.com/shorts/dQw4w9WgXcQ") == "dQw4w9WgXcQ"
    with pytest.raises(ValueError):
        extract_video_id("https://example.com/not-youtube")


def test_chapter_markdown_formatting():
    segments = [
        {"start": 2.0, "text": "Welcome everyone"},
        {"start": 65.0, "text": "Here is the demo"},
    ]
    chapters = [
        {"start_time": 0, "title": "Intro"},
        {"start_time": 60, "title": "Demo"},
    ]
    md = format_chapter_markdown(segments, chapters)
    assert "### 00:00 — Intro" in md
    assert "### 01:00 — Demo" in md
    assert "`[01:05]` Here is the demo" in md


def test_parse_price_value_and_product_jsonld():
    assert parse_price_value("1,299.99") == 1299.99
    assert parse_price_value("1.299,99") == 1299.99
    assert parse_price_value("49,999") == 49999.0

    html = """
    <html>
      <head>
        <script type="application/ld+json">
        {
          "@context": "https://schema.org",
          "@graph": [
            {
              "@type": "Product",
              "name": "Sony WH-1000XM5",
              "sku": "WH1000XM5B",
              "brand": {"@type": "Brand", "name": "Sony"},
              "aggregateRating": {"@type": "AggregateRating", "ratingValue": "4.8", "reviewCount": "1420"},
              "offers": {
                "@type": "Offer",
                "price": "348.00",
                "priceCurrency": "USD",
                "availability": "https://schema.org/InStock",
                "seller": {"@type": "Organization", "name": "AudioWorld"}
              }
            }
          ]
        }
        </script>
      </head>
      <body></body>
    </html>
    """
    prod = extract_product_from_html(html, "https://www.audioworld.example/xm5")
    assert prod["title"] == "Sony WH-1000XM5"
    assert prod["brand"] == "Sony"
    assert prod["sku"] == "WH1000XM5B"
    assert prod["price"] == 348.0
    assert prod["currency"] == "USD"
    assert prod["availability"] == "InStock"
    assert prod["seller"] == "AudioWorld"
    assert prod["rating"] == 4.8
    assert prod["review_count"] == 1420
    assert prod["extraction_source"] == "json-ld"


def test_extract_product_opengraph_fallback():
    html = """
    <html>
      <head>
        <meta property="og:title" content="Mechanical Keyboard">
        <meta property="product:price:amount" content="129.50">
        <meta property="product:price:currency" content="EUR">
      </head>
      <body></body>
    </html>
    """
    prod = extract_product_from_html(html, "https://shop.example.com/kb")
    assert prod["title"] == "Mechanical Keyboard"
    assert prod["price"] == 129.5
    assert prod["currency"] == "EUR"
    assert prod["extraction_source"] == "opengraph"


def test_nested_aggregate_offer_and_tracking_url_strip():
    from beast_scraper.engines.price_engine import make_product_key

    assert make_product_key("https://shop.com/item?id=5&utm_source=google&fbclid=abc") == make_product_key(
        "https://shop.com/item?id=5"
    )
    html = """
    <html><head><script type="application/ld+json">
    {"@type":"Product","name":"Monitor","offers":{"@type":"AggregateOffer","offers":[{"@type":"Offer","price":"249.99","priceCurrency":"USD"}]}}
    </script></head><body></body></html>
    """
    prod = extract_product_from_html(html, "https://shop.com/item?id=5")
    assert prod["price"] == 249.99
    assert prod["currency"] == "USD"
    assert _extract_structured("", "https://example.com", "markdown", None, True, True)["content"] == ""


def test_proxy_manager_geo_exclusion_and_cooldown():
    pm = ProxyManager(
        proxies_raw="us|http://u:p@1.1.1.1:8000,us|http://u:p@3.3.3.3:8000,in|http://u:p@2.2.2.2:8000",
        proxy_template="http://u-{country}-{session}:p@gate.example.com:7777",
    )
    assert pm.acquire(country="in") == "http://u:p@2.2.2.2:8000"
    p1 = pm.acquire(country="us")
    p2 = pm.acquire(country="us", exclude={p1})
    assert p1 != p2

    for p in (p1, p2):
        pm.report_failure(p)
        pm.report_failure(p)
    fallback = pm.acquire(country="us")
    assert fallback is not None and "u-us-" in fallback


def test_validate_target_url_blocks_private():
    assert validate_target_url("https://example.com/page") == "https://example.com/page"
    with pytest.raises(ValueError):
        validate_target_url("http://127.0.0.1:8000/admin")
    assert validate_target_url("http://127.0.0.1:8000/admin", allow_private=True).startswith(
        "http://127.0.0.1"
    )


def test_extract_structured_html():
    html = """
    <html>
      <head>
        <title>Sample Article</title>
        <meta name="description" content="A test description">
      </head>
      <body>
        <article>
          <h1>Main Heading</h1>
          <p>Hello world paragraph with enough text to extract cleanly.</p>
          <a href="/docs">Docs</a>
          <img src="/logo.png" alt="Logo">
        </article>
      </body>
    </html>
    """
    res = _extract_structured(
        html=html,
        base_url="https://example.com/post",
        fmt="json",
        css_selector=None,
        want_links=True,
        want_images=True,
    )
    assert res["title"] == "Main Heading"
    assert res["description"] == "A test description"
    assert res["links"] == [{"text": "Docs", "url": "https://example.com/docs"}]
    assert res["images"] == [{"alt": "Logo", "url": "https://example.com/logo.png"}]
    assert res["content"]["headings"][0]["text"] == "Main Heading"


@pytest.mark.asyncio
async def test_two_tier_cache_roundtrip(tmp_path):
    cache = AsyncSQLiteCache(tmp_path / "test_cache.db", default_ttl=60, max_memory_items=10)
    await cache.init()
    try:
        params = {"url": "https://example.com"}
        assert await cache.get("scrape", params) is None
        await cache.set("scrape", params, {"status_code": 200})

        hit = await cache.get("scrape", params)
        assert hit == {"status_code": 200}
        assert cache.memory_hits == 1

        cache._mem.clear()
        hit2 = await cache.get("scrape", params)
        assert hit2 == {"status_code": 200}
        assert cache.sqlite_hits == 1
        assert (await cache.stats())["active_entries"] == 1
        assert await cache.clear("scrape") == 1
    finally:
        await cache.close()


@pytest.mark.asyncio
async def test_knowledge_store_fts5(tmp_path):
    kb = KnowledgeStore(tmp_path / "test_kb.db")
    await kb.init()
    try:
        doc_id = await kb.upsert(
            source_type="paper",
            title="Attention Is All You Need",
            url="https://arxiv.org/pdf/1706.03762.pdf",
            content="The dominant sequence transduction models are based on self-attention transformers.",
            metadata={"arxiv_id": "1706.03762"},
        )
        hits = await kb.query("transformers attention", source_type="paper")
        assert len(hits) == 1
        assert hits[0]["doc_id"] == doc_id
        assert (await kb.get_doc(doc_id))["title"] == "Attention Is All You Need"
        assert (await kb.stats())["total_docs"] == 1
        assert await kb.clear() == 1
    finally:
        await kb.close()
