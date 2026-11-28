"""Proxy rotation, geo-targeting, health tracking, and live proxy testing."""

import asyncio
import re
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx


@dataclass
class ProxyEntry:
    url: str
    country: str | None = None
    failures: int = 0
    successes: int = 0
    cooldown_until: float = 0.0

    @property
    def masked(self) -> str:
        parsed = urlparse(self.url)
        host = parsed.hostname or ""
        port = f":{parsed.port}" if parsed.port else ""
        return f"{parsed.scheme}://{host}{port}"


class ProxyManager:
    """Manages static proxy pools, geo-tagged entries, and rotating gateway templates."""

    def __init__(
        self,
        proxies_raw: str = "",
        proxy_template: str = "",
        proxy_file: str = "",
        premium_only: bool = False,
    ) -> None:
        self.proxy_template = proxy_template.strip()
        self.premium_only = premium_only
        self._entries: list[ProxyEntry] = []
        self._cursor = 0

        if proxies_raw.strip():
            self.add_many([p.strip() for p in proxies_raw.split(",") if p.strip()])
        if proxy_file.strip():
            p = Path(proxy_file.strip())
            if p.exists():
                lines = [
                    ln.strip()
                    for ln in p.read_text(encoding="utf-8").splitlines()
                    if ln.strip() and not ln.strip().startswith("#")
                ]
                self.add_many(lines)

    @staticmethod
    def _parse_spec(spec: str) -> ProxyEntry:
        if "|" in spec and not spec.startswith(("http://", "https://", "socks5://", "socks4://")):
            country, url = spec.split("|", 1)
            return ProxyEntry(url=url.strip(), country=country.strip().lower() or None)
        return ProxyEntry(url=spec.strip())

    def add_many(self, specs: list[str], replace: bool = False) -> int:
        if replace:
            self._entries.clear()
            self._cursor = 0
        existing = {(e.country, e.url) for e in self._entries}
        added = 0
        for spec in specs:
            entry = self._parse_spec(spec)
            if not re.match(r"^(https?|socks5h?|socks4)://", entry.url):
                raise ValueError(f"Unsupported proxy scheme in: {entry.masked}")
            if (entry.country, entry.url) not in existing:
                self._entries.append(entry)
                existing.add((entry.country, entry.url))
                added += 1
        return added

    def has_proxies(self) -> bool:
        return bool(self._entries or self.proxy_template)

    def acquire(
        self,
        country: str | None = None,
        premium: bool = False,
        explicit_proxy: str | None = None,
        exclude: set[str] | None = None,
    ) -> str | None:
        """Select the next healthy proxy URL, skipping any in `exclude`, or None for direct."""
        if explicit_proxy:
            return explicit_proxy.strip()

        if self.premium_only and not premium and not country:
            return None

        excluded = exclude or set()
        target_country = country.lower().strip() if country else None
        now = time.monotonic()

        candidates = [
            e
            for e in self._entries
            if e.cooldown_until <= now
            and e.url not in excluded
            and (target_country is None or e.country == target_country or e.country is None)
        ]
        if target_country:
            exact = [e for e in candidates if e.country == target_country]
            if exact:
                candidates = exact

        if candidates:
            entry = candidates[self._cursor % len(candidates)]
            self._cursor += 1
            return entry.url

        if self.proxy_template:
            return (
                self.proxy_template.replace("{country}", target_country or "us")
                .replace("{session}", uuid.uuid4().hex[:10])
            )

        return None

    def report_success(self, proxy_url: str | None) -> None:
        if not proxy_url:
            return
        for e in self._entries:
            if e.url == proxy_url:
                e.successes += 1
                e.failures = 0
                e.cooldown_until = 0.0

    def report_failure(self, proxy_url: str | None, cooldown_seconds: float = 60.0) -> None:
        if not proxy_url:
            return
        for e in self._entries:
            if e.url == proxy_url:
                e.failures += 1
                if e.failures >= 2:
                    e.cooldown_until = time.monotonic() + cooldown_seconds

    async def test_all(self, timeout_seconds: float = 8.0) -> list[dict[str, Any]]:
        """Probe configured proxies concurrently against ipify and report latency & exit IP."""
        targets: list[tuple[str | None, str, str]] = [
            (e.country, e.masked, e.url) for e in self._entries
        ]
        if self.proxy_template:
            templated = self.proxy_template.replace("{country}", "us").replace(
                "{session}", uuid.uuid4().hex[:8]
            )
            targets.append(("template", "template://gateway", templated))

        async def _probe(country: str | None, label: str, url: str) -> dict[str, Any]:
            t0 = time.perf_counter()
            try:
                async with httpx.AsyncClient(proxy=url, timeout=timeout_seconds) as client:
                    r = await client.get("https://api.ipify.org?format=json")
                    r.raise_for_status()
                    ip = r.json().get("ip")
                self.report_success(url)
                return {
                    "proxy": label,
                    "country": country,
                    "ok": True,
                    "exit_ip": ip,
                    "latency_ms": int((time.perf_counter() - t0) * 1000),
                }
            except Exception as exc:
                self.report_failure(url)
                return {
                    "proxy": label,
                    "country": country,
                    "ok": False,
                    "error": str(exc),
                    "latency_ms": int((time.perf_counter() - t0) * 1000),
                }

        return await asyncio.gather(*(_probe(c, lbl, u) for c, lbl, u in targets))

    def status(self) -> dict[str, Any]:
        now = time.monotonic()
        return {
            "static_count": len(self._entries),
            "template_configured": bool(self.proxy_template),
            "premium_only": self.premium_only,
            "proxies": [
                {
                    "proxy": e.masked,
                    "country": e.country,
                    "successes": e.successes,
                    "failures": e.failures,
                    "cooling_down": e.cooldown_until > now,
                }
                for e in self._entries
            ],
        }
