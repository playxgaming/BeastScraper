"""5-source research paper search (OpenAlex, arXiv, Semantic Scholar, Crossref, Europe PMC), citation graphs, and PDF-to-Markdown."""

import asyncio
import re
import tempfile
from pathlib import Path
from typing import Any

import defusedxml.ElementTree as ET
import httpx
import pymupdf4llm


_ARXIV_ID_RE = re.compile(
    r"(?:arxiv\.org/(?:abs|pdf)/|10\.48550/arXiv\.|^)(\d{4}\.\d{4,5}(?:v\d+)?|[a-z\-]+/\d{7})",
    re.I,
)


def undo_inverted_index(inv_index: dict[str, list[int]] | None) -> str | None:
    """Reconstruct plaintext abstract from OpenAlex abstract_inverted_index."""
    if not inv_index:
        return None
    words = [(pos, word) for word, positions in inv_index.items() for pos in positions]
    words.sort(key=lambda pair: pair[0])
    return " ".join(word for _, word in words)


def _normalize_title(title: str | None) -> str:
    if not title:
        return ""
    return re.sub(r"[^a-z0-9]+", "", title.lower())


def build_bibtex(paper: dict[str, Any]) -> str:
    authors = " and ".join(paper.get("authors") or ["Unknown"])
    year = str(paper.get("year") or "n.d.")
    first_author = (paper.get("authors") or ["paper"])[0].split()[-1].lower()
    key = re.sub(r"[^a-z0-9]", "", f"{first_author}{year}")
    title = (paper.get("title") or "Untitled").replace("{", "").replace("}", "")
    lines = [
        f"@article{{{key},",
        f"  title={{{title}}},",
        f"  author={{{authors}}},",
        f"  year={{{year}}},",
    ]
    if paper.get("venue"):
        lines.append(f"  journal={{{paper['venue']}}},")
    if paper.get("doi"):
        lines.append(f"  doi={{{paper['doi']}}},")
    if paper.get("arxiv_id"):
        lines.append(f"  eprint={{{paper['arxiv_id']}}},")
        lines.append("  archivePrefix={arXiv},")
    if paper.get("url"):
        lines.append(f"  url={{{paper['url']}}},")
    lines.append("}")
    return "\n".join(lines)


class PapersEngine:
    """Pooled scholarly search across 5 free APIs + OpenAlex citation graphs + PyMuPDF4LLM extraction."""

    def __init__(self, pdf_max_mb: int = 30) -> None:
        self.pdf_max_bytes = pdf_max_mb * 1024 * 1024
        self._client: httpx.AsyncClient | None = None

    async def init(self) -> None:
        self._client = httpx.AsyncClient(
            timeout=25.0,
            follow_redirects=True,
            limits=httpx.Limits(max_keepalive_connections=20, max_connections=50),
            headers={"User-Agent": "BeastScraper/0.2 (mailto:local@localhost)"},
        )

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    def _get_client(self) -> tuple[httpx.AsyncClient, bool]:
        if self._client is not None:
            return self._client, False
        return (
            httpx.AsyncClient(
                timeout=25.0,
                follow_redirects=True,
                headers={"User-Agent": "BeastScraper/0.2 (mailto:local@localhost)"},
            ),
            True,
        )

    def _parse_openalex_work(self, w: dict[str, Any]) -> dict[str, Any]:
        oa = w.get("open_access") or {}
        loc = w.get("primary_location") or {}
        src = loc.get("source") or {}
        doi = (w.get("doi") or "").replace("https://doi.org/", "") or None
        return {
            "source": "openalex",
            "openalex_id": (w.get("id") or "").split("/")[-1] or None,
            "title": w.get("title"),
            "year": w.get("publication_year"),
            "venue": src.get("display_name"),
            "citations": w.get("cited_by_count", 0),
            "doi": doi,
            "arxiv_id": None,
            "authors": [
                a["author"]["display_name"]
                for a in w.get("authorships", [])
                if a.get("author", {}).get("display_name")
            ][:10],
            "is_oa": bool(oa.get("is_oa")),
            "pdf_url": loc.get("pdf_url") or oa.get("oa_url"),
            "url": w.get("doi") or w.get("id"),
            "abstract": undo_inverted_index(w.get("abstract_inverted_index")),
        }

    async def _search_openalex(self, client: httpx.AsyncClient, query: str, limit: int) -> list[dict[str, Any]]:
        resp = await client.get(
            "https://api.openalex.org/works",
            params={
                "search": query,
                "select": "id,title,doi,publication_year,cited_by_count,open_access,abstract_inverted_index,authorships,primary_location",
                "per-page": limit,
            },
        )
        resp.raise_for_status()
        return [self._parse_openalex_work(w) for w in resp.json().get("results", [])]

    async def _search_arxiv(self, client: httpx.AsyncClient, query: str, limit: int) -> list[dict[str, Any]]:
        resp = await client.get(
            "https://export.arxiv.org/api/query",
            params={"search_query": f"all:{query}", "start": 0, "max_results": limit},
        )
        resp.raise_for_status()
        ns = {"a": "http://www.w3.org/2005/Atom"}
        root = ET.fromstring(resp.text)
        out = []
        for entry in root.findall("a:entry", ns):
            abs_url = entry.findtext("a:id", "", ns).strip()
            aid = abs_url.split("/abs/")[-1]
            published = entry.findtext("a:published", "", ns)
            out.append(
                {
                    "source": "arxiv",
                    "title": " ".join(entry.findtext("a:title", "", ns).split()),
                    "year": int(published[:4]) if published[:4].isdigit() else None,
                    "venue": "arXiv",
                    "citations": None,
                    "doi": None,
                    "arxiv_id": aid,
                    "authors": [
                        a.findtext("a:name", "", ns).strip()
                        for a in entry.findall("a:author", ns)
                        if a.findtext("a:name", "", ns)
                    ][:10],
                    "is_oa": True,
                    "pdf_url": f"https://arxiv.org/pdf/{aid}.pdf",
                    "url": abs_url,
                    "abstract": " ".join(entry.findtext("a:summary", "", ns).split()),
                }
            )
        return out

    async def _search_semantic_scholar(
        self, client: httpx.AsyncClient, query: str, limit: int
    ) -> list[dict[str, Any]]:
        resp = await client.get(
            "https://api.semanticscholar.org/graph/v1/paper/search",
            params={
                "query": query,
                "limit": limit,
                "fields": "title,year,venue,citationCount,authors,externalIds,openAccessPdf,abstract,url",
            },
        )
        resp.raise_for_status()
        out = []
        for p in resp.json().get("data", []):
            ext = p.get("externalIds") or {}
            oa_pdf = p.get("openAccessPdf") or {}
            out.append(
                {
                    "source": "semantic_scholar",
                    "title": p.get("title"),
                    "year": p.get("year"),
                    "venue": p.get("venue") or None,
                    "citations": p.get("citationCount"),
                    "doi": ext.get("DOI"),
                    "arxiv_id": ext.get("ArXiv"),
                    "authors": [a.get("name") for a in p.get("authors", []) if a.get("name")][:10],
                    "is_oa": bool(oa_pdf.get("url") or ext.get("ArXiv")),
                    "pdf_url": oa_pdf.get("url")
                    or (f"https://arxiv.org/pdf/{ext['ArXiv']}.pdf" if ext.get("ArXiv") else None),
                    "url": p.get("url"),
                    "abstract": p.get("abstract"),
                }
            )
        return out

    async def _search_crossref(self, client: httpx.AsyncClient, query: str, limit: int) -> list[dict[str, Any]]:
        resp = await client.get(
            "https://api.crossref.org/works",
            params={"query": query, "rows": limit},
        )
        resp.raise_for_status()
        out = []
        for item in resp.json().get("message", {}).get("items", []):
            titles = item.get("title") or []
            if not titles:
                continue
            authors = [
                f"{a.get('given', '')} {a.get('family', '')}".strip()
                for a in item.get("author", [])
                if a.get("family") or a.get("given")
            ][:10]
            date_parts = ((item.get("published") or {}).get("date-parts") or [[None]])[0]
            year = date_parts[0] if date_parts else None
            links = item.get("link") or []
            pdf_url = next(
                (lk.get("URL") for lk in links if "pdf" in (lk.get("content-type") or "").lower()),
                None,
            )
            abstract = item.get("abstract")
            if abstract:
                abstract = re.sub(r"<[^>]+>", " ", abstract)
                abstract = " ".join(abstract.split())
            out.append(
                {
                    "source": "crossref",
                    "title": titles[0],
                    "year": year,
                    "venue": (item.get("container-title") or [None])[0],
                    "citations": item.get("is-referenced-by-count"),
                    "doi": item.get("DOI"),
                    "arxiv_id": None,
                    "authors": authors,
                    "is_oa": bool(pdf_url),
                    "pdf_url": pdf_url,
                    "url": item.get("URL"),
                    "abstract": abstract,
                }
            )
        return out

    async def _search_europe_pmc(
        self, client: httpx.AsyncClient, query: str, limit: int
    ) -> list[dict[str, Any]]:
        resp = await client.get(
            "https://www.ebi.ac.uk/europepmc/webservices/rest/search",
            params={"query": query, "format": "json", "pageSize": limit, "resultType": "core"},
        )
        resp.raise_for_status()
        out = []
        for r in resp.json().get("resultList", {}).get("result", []):
            pmcid = r.get("pmcid")
            is_oa = r.get("isOpenAccess") == "Y"
            pdf_url = (
                f"https://europepmc.org/backend/ptpmcrender.fcgi?accid={pmcid}&blobtype=pdf"
                if pmcid and is_oa
                else None
            )
            authors = [s.strip() for s in (r.get("authorString") or "").split(",") if s.strip()][:10]
            year_raw = str(r.get("pubYear") or "")
            out.append(
                {
                    "source": "europe_pmc",
                    "title": r.get("title"),
                    "year": int(year_raw) if year_raw.isdigit() else None,
                    "venue": r.get("journalTitle"),
                    "citations": r.get("citedByCount"),
                    "doi": r.get("doi"),
                    "arxiv_id": None,
                    "authors": authors,
                    "is_oa": is_oa,
                    "pdf_url": pdf_url,
                    "url": f"https://europepmc.org/article/MED/{r['pmid']}" if r.get("pmid") else None,
                    "abstract": r.get("abstractText"),
                }
            )
        return out

    async def search(self, query: str, limit: int = 10) -> dict[str, Any]:
        client, should_close = self._get_client()
        try:
            results = await asyncio.gather(
                self._search_openalex(client, query, limit),
                self._search_arxiv(client, query, limit),
                self._search_semantic_scholar(client, query, limit),
                self._search_crossref(client, query, limit),
                self._search_europe_pmc(client, query, limit),
                return_exceptions=True,
            )
        finally:
            if should_close:
                await client.aclose()

        merged: list[dict[str, Any]] = []
        errors: dict[str, str] = {}
        source_names = ["openalex", "arxiv", "semantic_scholar", "crossref", "europe_pmc"]
        seen_keys: dict[str, dict[str, Any]] = {}

        for name, item in zip(source_names, results):
            if isinstance(item, Exception):
                errors[name] = str(item)
                continue
            for p in item:
                dedup_key = (
                    f"doi:{p['doi'].lower()}"
                    if p.get("doi")
                    else f"arxiv:{p['arxiv_id'].split('v')[0]}"
                    if p.get("arxiv_id")
                    else f"title:{_normalize_title(p.get('title'))}"
                )
                if dedup_key in seen_keys:
                    existing = seen_keys[dedup_key]
                    for field in ("pdf_url", "doi", "arxiv_id", "abstract", "citations", "venue", "openalex_id"):
                        if not existing.get(field) and p.get(field):
                            existing[field] = p[field]
                    if p.get("is_oa"):
                        existing["is_oa"] = True
                    if name not in existing["sources"]:
                        existing["sources"].append(name)
                else:
                    p["sources"] = [name]
                    p["bibtex"] = build_bibtex(p)
                    seen_keys[dedup_key] = p
                    merged.append(p)

        merged.sort(key=lambda x: (bool(x.get("pdf_url")), x.get("citations") or 0), reverse=True)
        return {
            "query": query,
            "count": len(merged),
            "papers": merged[: limit * 2],
            "source_errors": errors or None,
        }

    async def citations(self, identifier: str, limit: int = 10) -> dict[str, Any]:
        """Fetch OpenAlex citation graph (papers citing this work + papers it references)."""
        ident = identifier.strip()
        client, should_close = self._get_client()
        try:
            arxiv_match = _ARXIV_ID_RE.search(ident)
            if ident.startswith("W") and ident[1:].isdigit():
                work_resp = await client.get(f"https://api.openalex.org/works/{ident}")
                work = work_resp.json() if work_resp.status_code == 200 else None
            elif "/" in ident:
                doi = ident.replace("https://doi.org/", "")
                work_resp = await client.get(f"https://api.openalex.org/works/https://doi.org/{doi}")
                work = work_resp.json() if work_resp.status_code == 200 else None
            elif arxiv_match:
                aid = arxiv_match.group(1).split("v")[0]
                work_resp = await client.get(
                    f"https://api.openalex.org/works/https://doi.org/10.48550/arXiv.{aid}"
                )
                work = work_resp.json() if work_resp.status_code == 200 else None
            else:
                work_resp = await client.get(
                    "https://api.openalex.org/works", params={"search": ident, "per-page": 1}
                )
                work = (work_resp.json().get("results") or [None])[0] if work_resp.status_code == 200 else None

            if not work or not work.get("id"):
                raise ValueError(f"Could not resolve paper in OpenAlex for: {identifier}")

            oa_id = work["id"].split("/")[-1]
            ref_ids = [r.split("/")[-1] for r in (work.get("referenced_works") or [])[:limit]]

            citing_task = client.get(
                "https://api.openalex.org/works",
                params={
                    "filter": f"cites:{oa_id}",
                    "sort": "cited_by_count:desc",
                    "select": "id,title,doi,publication_year,cited_by_count,open_access,abstract_inverted_index,authorships,primary_location",
                    "per-page": limit,
                },
            )
            refs_task = (
                client.get(
                    "https://api.openalex.org/works",
                    params={
                        "filter": f"openalex_id:{'|'.join(ref_ids)}",
                        "select": "id,title,doi,publication_year,cited_by_count,open_access,abstract_inverted_index,authorships,primary_location",
                        "per-page": limit,
                    },
                )
                if ref_ids
                else asyncio.sleep(0, result=None)
            )
            citing_resp, refs_resp = await asyncio.gather(citing_task, refs_task)
        finally:
            if should_close:
                await client.aclose()

        cited_by = (
            [self._parse_openalex_work(w) for w in citing_resp.json().get("results", [])]
            if citing_resp and citing_resp.status_code == 200
            else []
        )
        references = (
            [self._parse_openalex_work(w) for w in refs_resp.json().get("results", [])]
            if refs_resp is not None and refs_resp.status_code == 200
            else []
        )
        return {
            "paper": self._parse_openalex_work(work),
            "cited_by_count": len(cited_by),
            "cited_by": cited_by,
            "references_count": len(references),
            "references": references,
        }

    async def resolve_and_parse(
        self,
        identifier: str,
        page_chunks: bool = False,
        max_pages: int | None = None,
    ) -> dict[str, Any]:
        ident = identifier.strip()
        metadata: dict[str, Any] = {"identifier": ident}
        pdf_url: str | None = None

        client, should_close = self._get_client()
        try:
            arxiv_match = _ARXIV_ID_RE.search(ident)
            if ident.lower().startswith(("http://", "https://")) and ident.lower().endswith(".pdf"):
                pdf_url = ident
            elif arxiv_match:
                aid = arxiv_match.group(1)
                pdf_url = f"https://arxiv.org/pdf/{aid}.pdf"
                metadata["arxiv_id"] = aid
            else:
                doi = ident.replace("https://doi.org/", "")
                r = await client.get(
                    f"https://api.openalex.org/works/https://doi.org/{doi}"
                    if "/" in doi
                    else "https://api.openalex.org/works",
                    params=None if "/" in doi else {"search": ident, "per-page": 1},
                )
                if r.status_code == 200:
                    data = r.json()
                    work = data if "/" in doi else (data.get("results") or [None])[0]
                    if work:
                        oa = work.get("open_access") or {}
                        loc = work.get("primary_location") or {}
                        pdf_url = loc.get("pdf_url") or oa.get("oa_url")
                        metadata.update(
                            {
                                "title": work.get("title"),
                                "year": work.get("publication_year"),
                                "doi": (work.get("doi") or "").replace("https://doi.org/", "") or None,
                                "authors": [
                                    a["author"]["display_name"]
                                    for a in work.get("authorships", [])
                                    if a.get("author", {}).get("display_name")
                                ],
                                "abstract": undo_inverted_index(work.get("abstract_inverted_index")),
                            }
                        )

            if not pdf_url:
                raise ValueError(
                    f"Could not find an open-access PDF URL for '{identifier}'. Try passing a direct PDF URL or arXiv ID."
                )

            resp = await client.get(pdf_url, timeout=60.0)
            resp.raise_for_status()
            if len(resp.content) > self.pdf_max_bytes:
                raise ValueError(
                    f"PDF exceeds max allowed size ({self.pdf_max_bytes // (1024 * 1024)} MB)."
                )
        finally:
            if should_close:
                await client.aclose()

        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
            tmp.write(resp.content)
            tmp_path = Path(tmp.name)

        try:
            pages_arg = list(range(max_pages)) if max_pages else None
            extracted = await asyncio.to_thread(
                pymupdf4llm.to_markdown,
                str(tmp_path),
                pages=pages_arg,
                page_chunks=page_chunks,
            )
        finally:
            tmp_path.unlink(missing_ok=True)

        metadata["pdf_url"] = pdf_url
        metadata["bibtex"] = build_bibtex(metadata)
        if page_chunks:
            metadata["pages"] = extracted
        else:
            metadata["markdown"] = extracted
        return metadata
