"""Lightweight in-memory telemetry for endpoints, engines, and domains."""

from collections import defaultdict
from dataclasses import dataclass
from urllib.parse import urlparse


@dataclass
class DomainStats:
    requests: int = 0
    errors: int = 0
    total_ms: int = 0

    def to_dict(self) -> dict[str, int | float]:
        return {
            "requests": self.requests,
            "errors": self.errors,
            "avg_ms": round(self.total_ms / self.requests, 1) if self.requests else 0.0,
        }


class MetricsTracker:
    """Tracks per-endpoint, per-engine, and per-domain request metrics."""

    def __init__(self) -> None:
        self.total_requests = 0
        self.total_errors = 0
        self.by_endpoint: dict[str, int] = defaultdict(int)
        self.by_engine: dict[str, int] = defaultdict(int)
        self.by_domain: dict[str, DomainStats] = defaultdict(DomainStats)

    def record(
        self,
        endpoint: str,
        *,
        url: str | None = None,
        engine: str | None = None,
        elapsed_ms: int = 0,
        error: bool = False,
    ) -> None:
        self.total_requests += 1
        if error:
            self.total_errors += 1
        self.by_endpoint[endpoint] += 1
        if engine:
            self.by_engine[engine] += 1
        if url:
            host = (urlparse(url).hostname or "").lower()
            if host:
                ds = self.by_domain[host]
                ds.requests += 1
                ds.total_ms += elapsed_ms
                if error:
                    ds.errors += 1

    def snapshot(self) -> dict:
        top_domains = sorted(
            self.by_domain.items(), key=lambda kv: kv[1].requests, reverse=True
        )[:20]
        return {
            "total_requests": self.total_requests,
            "total_errors": self.total_errors,
            "by_endpoint": dict(self.by_endpoint),
            "by_engine": dict(self.by_engine),
            "top_domains": {host: stats.to_dict() for host, stats in top_domains},
        }
