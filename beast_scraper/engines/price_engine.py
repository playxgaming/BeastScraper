"""Product price extraction (Schema.org JSON-LD / OpenGraph / Microdata) and SQLite price history tracking."""

import asyncio
import hashlib
import json
import re
import time
from collections import Counter
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import aiosqlite
from bs4 import BeautifulSoup

from beast_scraper.engines.search_engine import SearchEngine
from beast_scraper.engines.web_engine import WebScraperEngine
from beast_scraper.schemas import ScrapeRequest


_TRACKING_QUERY_PREFIXES = ("utm_", "fbclid", "gclid", "yclid", "mc_cid", "mc_eid", "ref", "srsltid")

_CURRENCY_SYMBOLS = {
    "$": "USD",
    "US$": "USD",
    "₹": "INR",
    "Rs.": "INR",
    "Rs": "INR",
    "€": "EUR",
    "£": "GBP",
    "¥": "JPY",
}

_PRICE_TEXT_RE = re.compile(
    r"(US\$|\$|₹|Rs\.?|€|£|¥)\s*([0-9]{1,3}(?:,[0-9]{3})*(?:\.[0-9]{1,2})?|[0-9]+(?:\.[0-9]{1,2})?)"
)


def normalize_product_url(url: str) -> str:
    """Strip URL fragments and common tracking query parameters for stable product keys."""
    p = urlparse(url.strip())
    kept = [
        (k, v)
        for k, v in parse_qsl(p.query, keep_blank_values=True)
        if not k.lower().startswith(_TRACKING_QUERY_PREFIXES)
    ]
    clean_query = urlencode(sorted(kept))
    return urlunparse((p.scheme.lower(), p.netloc.lower(), p.path.rstrip("/") or "/", "", clean_query, ""))


def make_product_key(url: str) -> str:
    norm = normalize_product_url(url)
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:20]


def parse_price_value(raw: Any) -> float | None:
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        return round(float(raw), 2) if raw >= 0 else None
    text = str(raw).strip()
    if not text:
        return None
    cleaned = re.sub(r"[^0-9.,]", "", text)
    if not cleaned:
        return None
    # Handle European decimal comma like "1.299,99" or "49,99"
    if "," in cleaned and "." in cleaned:
        if cleaned.rfind(",") > cleaned.rfind("."):
            cleaned = cleaned.replace(".", "").replace(",", ".")
        else:
            cleaned = cleaned.replace(",", "")
    elif "," in cleaned:
        parts = cleaned.split(",")
        if len(parts[-1]) == 2:
            cleaned = "".join(parts[:-1]) + "." + parts[-1]
        else:
            cleaned = "".join(parts)
    try:
        val = float(cleaned)
        return round(val, 2) if val > 0 else None
    except ValueError:
        return None


def _iter_json_ld_nodes(payload: Any):
    if isinstance(payload, list):
        for item in payload:
            yield from _iter_json_ld_nodes(item)
    elif isinstance(payload, dict):
        if "@graph" in payload and isinstance(payload["@graph"], list):
            for node in payload["@graph"]:
                yield from _iter_json_ld_nodes(node)
        yield payload


def _is_product_type(node: dict[str, Any]) -> bool:
    t = node.get("@type")
    if isinstance(t, str):
        return t in {"Product", "IndividualProduct", "ProductModel"}
    if isinstance(t, list):
        return any(x in {"Product", "IndividualProduct", "ProductModel"} for x in t)
    return False


def _extract_offer_fields(offers: Any) -> dict[str, Any]:
    if isinstance(offers, list) and offers:
        chosen = next(
            (o for o in offers if isinstance(o, dict) and (o.get("price") or o.get("lowPrice"))),
            offers[0],
        )
    elif isinstance(offers, dict):
        chosen = offers
    else:
        return {}

    if not isinstance(chosen, dict):
        return {}

    price = parse_price_value(chosen.get("price"))
    low_price = parse_price_value(chosen.get("lowPrice"))
    high_price = parse_price_value(chosen.get("highPrice"))
    if price is None:
        price = low_price

    nested = {}
    if price is None and chosen.get("offers"):
        nested = _extract_offer_fields(chosen.get("offers"))
        price = nested.get("price")
        low_price = low_price or nested.get("low_price")
        high_price = high_price or nested.get("high_price")

    avail = chosen.get("availability") or nested.get("availability")
    if isinstance(avail, str) and "/" in avail:
        avail = avail.rsplit("/", 1)[-1]

    seller_obj = chosen.get("seller")
    seller = (seller_obj.get("name") if isinstance(seller_obj, dict) else seller_obj) or nested.get("seller")

    return {
        "price": price,
        "low_price": low_price,
        "high_price": high_price,
        "currency": chosen.get("priceCurrency") or nested.get("currency"),
        "availability": avail,
        "seller": seller,
    }


def extract_product_from_html(html: str, url: str) -> dict[str, Any]:
    """Extract structured product details and price from Schema.org JSON-LD, OpenGraph, and Microdata."""
    soup = BeautifulSoup(html, "lxml")
    host = (urlparse(url).hostname or "").lower()

    product: dict[str, Any] = {
        "url": url,
        "product_key": make_product_key(url),
        "store": host.removeprefix("www."),
        "title": None,
        "brand": None,
        "sku": None,
        "image": None,
        "price": None,
        "low_price": None,
        "high_price": None,
        "currency": None,
        "availability": None,
        "seller": None,
        "rating": None,
        "review_count": None,
        "extraction_source": None,
    }

    # 1. Schema.org JSON-LD (highest fidelity)
    for tag in soup.find_all("script", attrs={"type": "application/ld+json"}):
        raw = tag.string or tag.get_text()
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except Exception:
            continue

        for node in _iter_json_ld_nodes(data):
            if not _is_product_type(node):
                continue
            product["title"] = product["title"] or node.get("name")
            brand = node.get("brand")
            if isinstance(brand, dict):
                product["brand"] = product["brand"] or brand.get("name")
            elif isinstance(brand, str):
                product["brand"] = product["brand"] or brand
            product["sku"] = product["sku"] or node.get("sku") or node.get("gtin13") or node.get("mpn")

            img = node.get("image")
            if isinstance(img, list) and img:
                img = img[0]
            if isinstance(img, dict):
                img = img.get("url")
            if isinstance(img, str):
                product["image"] = product["image"] or img

            agg = node.get("aggregateRating")
            if isinstance(agg, dict):
                try:
                    if agg.get("ratingValue") is not None:
                        product["rating"] = float(agg["ratingValue"])
                    if agg.get("reviewCount") is not None:
                        product["review_count"] = int(float(agg["reviewCount"]))
                    elif agg.get("ratingCount") is not None:
                        product["review_count"] = int(float(agg["ratingCount"]))
                except (TypeError, ValueError):
                    pass

            offer_fields = _extract_offer_fields(node.get("offers"))
            if offer_fields.get("price") is not None or offer_fields.get("currency"):
                for k, v in offer_fields.items():
                    if product.get(k) is None and v is not None:
                        product[k] = v
                product["extraction_source"] = "json-ld"
            if product["price"] is not None:
                break
        if product["price"] is not None:
            break

    # 2. OpenGraph / Meta / Microdata fallback
    def _meta(prop: str) -> str | None:
        m = soup.find("meta", attrs={"property": prop}) or soup.find("meta", attrs={"name": prop})
        if m and m.get("content"):
            return str(m["content"]).strip()
        return None

    if not product["title"]:
        product["title"] = _meta("og:title") or (
            soup.title.string.strip() if soup.title and soup.title.string else None
        )
    if not product["image"]:
        product["image"] = _meta("og:image")

    if product["price"] is None:
        for prop in ("product:price:amount", "og:price:amount", "twitter:data1"):
            val = parse_price_value(_meta(prop))
            if val is not None:
                product["price"] = val
                product["extraction_source"] = product["extraction_source"] or "opengraph"
                break

    if not product["currency"]:
        product["currency"] = _meta("product:price:currency") or _meta("og:price:currency")

    if product["price"] is None:
        price_el = soup.find(attrs={"itemprop": "price"})
        if price_el:
            val = parse_price_value(price_el.get("content") or price_el.get_text(" ", strip=True))
            if val is not None:
                product["price"] = val
                product["extraction_source"] = product["extraction_source"] or "microdata"
        curr_el = soup.find(attrs={"itemprop": "priceCurrency"})
        if curr_el and not product["currency"]:
            product["currency"] = (curr_el.get("content") or curr_el.get_text(strip=True)) or None

    # 3. Careful regex fallback on visible price-like elements if still missing
    if product["price"] is None:
        for sel in ("[class*='price']", "[id*='price']", "[data-price]"):
            el = soup.select_one(sel)
            if el:
                txt = el.get("data-price") or el.get_text(" ", strip=True)
                m = _PRICE_TEXT_RE.search(txt)
                if m:
                    sym, num = m.group(1), m.group(2)
                    product["price"] = parse_price_value(num)
                    product["currency"] = product["currency"] or _CURRENCY_SYMBOLS.get(sym)
                    product["extraction_source"] = "dom-price"
                    break

    return product


class PriceResearchEngine:
    """Product price extraction, cross-store comparison, and SQLite price-history tracking."""

    def __init__(
        self,
        db_path: Path,
        web_engine: WebScraperEngine,
        search_engine: SearchEngine,
    ) -> None:
        self.db_path = Path(db_path)
        self.web = web_engine
        self.search = search_engine
        self._conn: aiosqlite.Connection | None = None

    async def init(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(self.db_path)
        await self._conn.execute("PRAGMA journal_mode=WAL")
        await self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS tracked_products (
                product_key TEXT PRIMARY KEY,
                url TEXT NOT NULL,
                title TEXT,
                brand TEXT,
                sku TEXT,
                currency TEXT,
                image TEXT,
                target_price REAL,
                latest_price REAL,
                lowest_price REAL,
                highest_price REAL,
                snapshot_count INTEGER NOT NULL DEFAULT 0,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )
            """
        )
        await self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS price_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                product_key TEXT NOT NULL,
                url TEXT NOT NULL,
                price REAL,
                currency TEXT,
                availability TEXT,
                seller TEXT,
                rating REAL,
                review_count INTEGER,
                recorded_at REAL NOT NULL
            )
            """
        )
        await self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_snapshots_key_time ON price_snapshots(product_key, recorded_at)"
        )
        await self._conn.commit()

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    async def record_snapshot(
        self, product: dict[str, Any], target_price: float | None = None
    ) -> dict[str, Any]:
        if self._conn is None:
            return {}
        now = time.time()
        key = product["product_key"]
        price = product.get("price")

        await self._conn.execute(
            """
            INSERT INTO price_snapshots
                (product_key, url, price, currency, availability, seller, rating, review_count, recorded_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                key,
                product["url"],
                price,
                product.get("currency"),
                product.get("availability"),
                product.get("seller"),
                product.get("rating"),
                product.get("review_count"),
                now,
            ),
        )

        async with self._conn.execute(
            "SELECT lowest_price, highest_price, snapshot_count, target_price, created_at FROM tracked_products WHERE product_key = ?",
            (key,),
        ) as cur:
            existing = await cur.fetchone()

        if existing:
            prev_low, prev_high, count, prev_target, created_at = existing
            eff_target = target_price if target_price is not None else prev_target
            if price is not None:
                low = min(prev_low, price) if prev_low is not None else price
                high = max(prev_high, price) if prev_high is not None else price
            else:
                low, high = prev_low, prev_high
            count += 1
        else:
            created_at = now
            eff_target = target_price
            low = price
            high = price
            count = 1

        await self._conn.execute(
            """
            INSERT INTO tracked_products
                (product_key, url, title, brand, sku, currency, image, target_price, latest_price, lowest_price, highest_price, snapshot_count, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(product_key) DO UPDATE SET
                url = excluded.url,
                title = COALESCE(excluded.title, tracked_products.title),
                brand = COALESCE(excluded.brand, tracked_products.brand),
                sku = COALESCE(excluded.sku, tracked_products.sku),
                currency = COALESCE(excluded.currency, tracked_products.currency),
                image = COALESCE(excluded.image, tracked_products.image),
                target_price = COALESCE(excluded.target_price, tracked_products.target_price),
                latest_price = COALESCE(excluded.latest_price, tracked_products.latest_price),
                lowest_price = excluded.lowest_price,
                highest_price = excluded.highest_price,
                snapshot_count = excluded.snapshot_count,
                updated_at = excluded.updated_at
            """,
            (
                key,
                product["url"],
                product.get("title"),
                product.get("brand"),
                product.get("sku"),
                product.get("currency"),
                product.get("image"),
                eff_target,
                price,
                low,
                high,
                count,
                created_at,
                now,
            ),
        )
        await self._conn.commit()
        return {
            "lowest_price": low,
            "highest_price": high,
            "snapshot_count": count,
            "target_price": eff_target,
            "is_all_time_low": price is not None and low is not None and price <= low,
            "target_hit": price is not None and eff_target is not None and price <= eff_target,
        }

    async def extract_and_track(
        self,
        url: str,
        *,
        dynamic: bool = False,
        country: str | None = None,
        track: bool = True,
        target_price: float | None = None,
    ) -> dict[str, Any]:
        scraped = await self.web.scrape(
            ScrapeRequest(
                url=url,
                dynamic=dynamic,
                format="html",
                country=country,
                bypass_cache=True,
            )
        )
        html = scraped["content"] if isinstance(scraped.get("content"), str) else ""
        final_url = scraped.get("final_url") or url
        product = extract_product_from_html(html, final_url)
        product["status_code"] = scraped.get("status_code")
        product["engine"] = scraped.get("engine")

        if track:
            product["tracking"] = await self.record_snapshot(product, target_price=target_price)
        return product

    async def research_product(
        self,
        query: str,
        *,
        max_results: int = 10,
        scrape_top: int = 5,
        country: str | None = None,
        track: bool = True,
    ) -> dict[str, Any]:
        search_res = await self.search.search(
            query=f"{query} price buy", max_results=max_results, country=country
        )
        candidates = [
            r for r in search_res.get("organic_results", []) if r.get("link")
        ][:scrape_top]

        sem = asyncio.Semaphore(4)

        async def _check(row: dict[str, Any]) -> dict[str, Any]:
            async with sem:
                try:
                    prod = await self.extract_and_track(
                        row["link"], country=country, track=track
                    )
                    prod["search_title"] = row.get("title")
                    prod["search_snippet"] = row.get("snippet")
                    return prod
                except Exception as exc:
                    return {
                        "url": row["link"],
                        "search_title": row.get("title"),
                        "error": str(exc),
                    }

        inspected = await asyncio.gather(*(_check(c) for c in candidates))
        priced = [p for p in inspected if p.get("price") is not None]
        priced.sort(key=lambda p: p["price"])
        unpriced = [p for p in inspected if p.get("price") is None]

        curr_counts = Counter((p.get("currency") or "UNKNOWN").upper() for p in priced)
        primary_currency = curr_counts.most_common(1)[0][0] if curr_counts else None
        primary_offers = [
            p for p in priced if (p.get("currency") or "UNKNOWN").upper() == primary_currency
        ]
        prices_only = [p["price"] for p in primary_offers]
        summary = {
            "priced_offers": len(priced),
            "primary_currency": None if primary_currency == "UNKNOWN" else primary_currency,
            "currencies_seen": dict(curr_counts),
            "min_price": min(prices_only) if prices_only else None,
            "max_price": max(prices_only) if prices_only else None,
            "avg_price": round(sum(prices_only) / len(prices_only), 2) if prices_only else None,
            "best_offer": primary_offers[0] if primary_offers else (priced[0] if priced else None),
        }
        return {
            "query": query,
            "summary": summary,
            "offers": priced,
            "other_pages": unpriced,
            "search_results": search_res.get("organic_results", []),
        }

    async def get_history(self, url_or_key: str, limit: int = 200) -> dict[str, Any] | None:
        if self._conn is None:
            return None
        key = (
            url_or_key.strip()
            if re.fullmatch(r"[a-f0-9]{20}", url_or_key.strip())
            else make_product_key(url_or_key)
        )
        async with self._conn.execute(
            """
            SELECT product_key, url, title, brand, sku, currency, image, target_price,
                   latest_price, lowest_price, highest_price, snapshot_count, created_at, updated_at
            FROM tracked_products WHERE product_key = ?
            """,
            (key,),
        ) as cur:
            row = await cur.fetchone()
        if not row:
            return None

        async with self._conn.execute(
            """
            SELECT price, currency, availability, seller, rating, review_count, recorded_at
            FROM price_snapshots WHERE product_key = ?
            ORDER BY recorded_at ASC LIMIT ?
            """,
            (key, limit),
        ) as cur2:
            snap_rows = await cur2.fetchall()

        snapshots = [
            {
                "price": s[0],
                "currency": s[1],
                "availability": s[2],
                "seller": s[3],
                "rating": s[4],
                "review_count": s[5],
                "recorded_at": s[6],
            }
            for s in snap_rows
        ]
        numeric_prices = [s["price"] for s in snapshots if s["price"] is not None]
        avg_price = round(sum(numeric_prices) / len(numeric_prices), 2) if numeric_prices else None

        change_abs = None
        change_pct = None
        if len(numeric_prices) >= 2 and numeric_prices[0]:
            change_abs = round(numeric_prices[-1] - numeric_prices[0], 2)
            change_pct = round((change_abs / numeric_prices[0]) * 100, 2)

        return {
            "product_key": row[0],
            "url": row[1],
            "title": row[2],
            "brand": row[3],
            "sku": row[4],
            "currency": row[5],
            "image": row[6],
            "target_price": row[7],
            "latest_price": row[8],
            "lowest_price": row[9],
            "highest_price": row[10],
            "average_price": avg_price,
            "price_change_abs": change_abs,
            "price_change_pct": change_pct,
            "snapshot_count": row[11],
            "created_at": row[12],
            "updated_at": row[13],
            "is_all_time_low": row[8] is not None and row[9] is not None and row[8] <= row[9],
            "target_hit": row[8] is not None and row[7] is not None and row[8] <= row[7],
            "snapshots": snapshots,
        }

    async def list_tracked(self, limit: int = 50) -> list[dict[str, Any]]:
        if self._conn is None:
            return []
        async with self._conn.execute(
            """
            SELECT product_key, url, title, brand, currency, target_price,
                   latest_price, lowest_price, highest_price, snapshot_count, updated_at
            FROM tracked_products ORDER BY updated_at DESC LIMIT ?
            """,
            (limit,),
        ) as cur:
            rows = await cur.fetchall()
        return [
            {
                "product_key": r[0],
                "url": r[1],
                "title": r[2],
                "brand": r[3],
                "currency": r[4],
                "target_price": r[5],
                "latest_price": r[6],
                "lowest_price": r[7],
                "highest_price": r[8],
                "snapshot_count": r[9],
                "updated_at": r[10],
                "target_hit": r[6] is not None and r[5] is not None and r[6] <= r[5],
            }
            for r in rows
        ]

    async def refresh_tracked(
        self, url: str | None = None, limit: int = 10, dynamic: bool = False
    ) -> dict[str, Any]:
        if url:
            targets = [{"url": url}]
        else:
            targets = await self.list_tracked(limit=limit)

        sem = asyncio.Semaphore(4)

        async def _refresh_one(t: dict[str, Any]) -> dict[str, Any]:
            async with sem:
                try:
                    return await self.extract_and_track(t["url"], dynamic=dynamic, track=True)
                except Exception as exc:
                    return {"url": t["url"], "error": str(exc)}

        results = await asyncio.gather(*(_refresh_one(t) for t in targets))
        return {"refreshed": len(results), "results": results}

    async def delete_tracked(self, product_key: str) -> int:
        if self._conn is None:
            return 0
        await self._conn.execute("DELETE FROM price_snapshots WHERE product_key = ?", (product_key,))
        cur = await self._conn.execute(
            "DELETE FROM tracked_products WHERE product_key = ?", (product_key,)
        )
        await self._conn.commit()
        return cur.rowcount

    async def stats(self) -> dict[str, int]:
        if self._conn is None:
            return {"tracked_products": 0, "snapshots": 0}
        async with self._conn.execute("SELECT COUNT(*) FROM tracked_products") as c1:
            p_cnt = (await c1.fetchone())[0]
        async with self._conn.execute("SELECT COUNT(*) FROM price_snapshots") as c2:
            s_cnt = (await c2.fetchone())[0]
        return {"tracked_products": p_cnt, "snapshots": s_cnt}
