"""YouTube metadata, search, chapter-aware transcripts, comments, and Atom RSS channel feeds."""

import asyncio
import re
from typing import Any

import defusedxml.ElementTree as ET
import httpx
import yt_dlp
from youtube_transcript_api import YouTubeTranscriptApi
from youtube_transcript_api.formatters import SRTFormatter, TextFormatter

from beast_scraper.core.proxy_manager import ProxyManager


_YT_ID_RE = re.compile(r"(?:v=|youtu\.be/|shorts/|embed/|live/)([A-Za-z0-9_-]{11})")
_CHANNEL_ID_RE = re.compile(r"(UC[A-Za-z0-9_-]{22})")


def extract_video_id(url_or_id: str) -> str:
    raw = url_or_id.strip()
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", raw):
        return raw
    match = _YT_ID_RE.search(raw)
    if not match:
        raise ValueError(f"Could not extract YouTube video ID from: {url_or_id}")
    return match.group(1)


def _format_ts(seconds: float) -> str:
    total = int(seconds)
    hrs, rem = divmod(total, 3600)
    mins, secs = divmod(rem, 60)
    if hrs:
        return f"{hrs:02d}:{mins:02d}:{secs:02d}"
    return f"{mins:02d}:{secs:02d}"


def format_chapter_markdown(
    segments: list[dict[str, Any]], chapters: list[dict[str, Any]]
) -> str:
    """Group transcript lines under chapter headings if chapters exist."""
    if not chapters:
        return "\n".join(f"- `[{_format_ts(s['start'])}]` {s['text']}" for s in segments)

    lines: list[str] = []
    chap_idx = 0
    current_heading = None
    for s in segments:
        t = s["start"]
        while chap_idx + 1 < len(chapters) and t >= (chapters[chap_idx + 1].get("start_time") or 0):
            chap_idx += 1
        ch = chapters[chap_idx]
        if t >= (ch.get("start_time") or 0) and ch.get("title") != current_heading:
            current_heading = ch.get("title")
            lines.append(f"\n### {_format_ts(ch.get('start_time') or 0)} — {current_heading}\n")
        lines.append(f"- `[{_format_ts(t)}]` {s['text']}")
    return "\n".join(lines).strip()


class YouTubeEngine:
    """Scrapes YouTube metadata, search, chaptered transcripts, comments, and channel RSS feeds."""

    def __init__(self, proxy_manager: ProxyManager) -> None:
        self.proxy_manager = proxy_manager

    async def info(self, url_or_id: str, country: str | None = None) -> dict[str, Any]:
        proxy_url = self.proxy_manager.acquire(country=country)
        target = url_or_id.strip()
        if re.fullmatch(r"[A-Za-z0-9_-]{11}", target):
            target = f"https://www.youtube.com/watch?v={target}"

        opts: dict[str, Any] = {
            "quiet": True,
            "no_warnings": True,
            "skip_download": True,
            "extract_flat": "in_playlist",
        }
        if proxy_url:
            opts["proxy"] = proxy_url

        def _run() -> dict[str, Any]:
            with yt_dlp.YoutubeDL(opts) as ydl:
                data = ydl.extract_info(target, download=False)
                if data.get("_type") == "playlist":
                    return {
                        "type": "playlist",
                        "id": data.get("id"),
                        "title": data.get("title"),
                        "channel": data.get("channel") or data.get("uploader"),
                        "entries_count": len(data.get("entries") or []),
                        "entries": [
                            {
                                "id": e.get("id"),
                                "title": e.get("title"),
                                "url": e.get("url") or f"https://www.youtube.com/watch?v={e.get('id')}",
                                "duration": e.get("duration"),
                            }
                            for e in (data.get("entries") or [])[:50]
                        ],
                    }
                return {
                    "type": "video",
                    "id": data.get("id"),
                    "title": data.get("title"),
                    "channel": data.get("channel") or data.get("uploader"),
                    "channel_id": data.get("channel_id"),
                    "channel_url": data.get("channel_url"),
                    "duration": data.get("duration"),
                    "view_count": data.get("view_count"),
                    "like_count": data.get("like_count"),
                    "upload_date": data.get("upload_date"),
                    "thumbnail": data.get("thumbnail"),
                    "description": data.get("description"),
                    "tags": data.get("tags") or [],
                    "categories": data.get("categories") or [],
                    "chapters": data.get("chapters") or [],
                    "webpage_url": data.get("webpage_url"),
                }

        return await asyncio.to_thread(_run)

    async def search(self, query: str, limit: int = 10, country: str | None = None) -> dict[str, Any]:
        proxy_url = self.proxy_manager.acquire(country=country)
        opts: dict[str, Any] = {
            "quiet": True,
            "no_warnings": True,
            "skip_download": True,
            "extract_flat": True,
        }
        if proxy_url:
            opts["proxy"] = proxy_url

        def _run() -> list[dict[str, Any]]:
            with yt_dlp.YoutubeDL(opts) as ydl:
                data = ydl.extract_info(f"ytsearch{limit}:{query}", download=False)
                return [
                    {
                        "id": e.get("id"),
                        "title": e.get("title"),
                        "channel": e.get("channel") or e.get("uploader"),
                        "duration": e.get("duration"),
                        "view_count": e.get("view_count"),
                        "url": f"https://www.youtube.com/watch?v={e.get('id')}",
                    }
                    for e in (data.get("entries") or [])
                ]

        videos = await asyncio.to_thread(_run)
        return {"query": query, "count": len(videos), "videos": videos}

    async def transcript(
        self,
        url_or_id: str,
        languages: list[str] | None = None,
        fmt: str = "json",
        include_chapters: bool = False,
    ) -> dict[str, Any]:
        vid = extract_video_id(url_or_id)
        langs = languages or ["en"]

        def _run() -> dict[str, Any]:
            ytt = YouTubeTranscriptApi()
            available = [
                {
                    "language": t.language,
                    "language_code": t.language_code,
                    "is_generated": t.is_generated,
                }
                for t in ytt.list(vid)
            ]
            fetched = ytt.fetch(vid, languages=langs)
            segments = [
                {"start": s.start, "duration": s.duration, "text": s.text}
                for s in fetched
            ]
            plain_text = TextFormatter().format_transcript(fetched)
            return {
                "video_id": vid,
                "url": f"https://www.youtube.com/watch?v={vid}",
                "language": getattr(fetched, "language_code", langs[0]),
                "available_languages": available,
                "segment_count": len(segments),
                "text": plain_text,
                "segments": segments,
                "srt": SRTFormatter().format_transcript(fetched) if fmt == "srt" else None,
            }

        data = await asyncio.to_thread(_run)
        chapters: list[dict[str, Any]] = []
        title: str | None = None
        if include_chapters and fmt == "markdown":
            try:
                meta = await self.info(vid)
                chapters = meta.get("chapters") or []
                title = meta.get("title")
            except Exception:
                pass

        if fmt == "srt":
            formatted = data.pop("srt")
        elif fmt == "markdown":
            data.pop("srt", None)
            formatted = format_chapter_markdown(data["segments"], chapters)
        elif fmt == "text":
            data.pop("srt", None)
            formatted = data["text"]
        else:
            data.pop("srt", None)
            formatted = None

        data["title"] = title
        data["chapters"] = chapters or None
        data["formatted"] = formatted
        if fmt != "json":
            data["segments"] = None
        return data

    async def comments(
        self, url_or_id: str, limit: int = 25, country: str | None = None
    ) -> dict[str, Any]:
        vid = extract_video_id(url_or_id)
        proxy_url = self.proxy_manager.acquire(country=country)
        opts: dict[str, Any] = {
            "quiet": True,
            "no_warnings": True,
            "skip_download": True,
            "getcomments": True,
            "extractor_args": {"youtube": {"max_comments": [str(limit), "all", "0", "0"]}},
        }
        if proxy_url:
            opts["proxy"] = proxy_url

        def _run() -> dict[str, Any]:
            with yt_dlp.YoutubeDL(opts) as ydl:
                data = ydl.extract_info(f"https://www.youtube.com/watch?v={vid}", download=False)
                raw_comments = (data.get("comments") or [])[:limit]
                return {
                    "video_id": vid,
                    "title": data.get("title"),
                    "comment_count": len(raw_comments),
                    "comments": [
                        {
                            "author": c.get("author"),
                            "text": c.get("text"),
                            "likes": c.get("like_count"),
                            "is_pinned": c.get("is_pinned"),
                            "time_text": c.get("_time_text"),
                            "parent": c.get("parent"),
                        }
                        for c in raw_comments
                    ],
                }

        return await asyncio.to_thread(_run)

    async def channel_feed(self, channel: str, limit: int = 15) -> dict[str, Any]:
        """Fetch latest uploads via YouTube's zero-rate-limit Atom RSS feed."""
        raw = channel.strip()
        m = _CHANNEL_ID_RE.search(raw)
        channel_id = m.group(1) if m else None

        async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
            if not channel_id:
                target = (
                    raw
                    if raw.startswith(("http://", "https://"))
                    else f"https://www.youtube.com/{raw.lstrip('/')}"
                )
                r = await client.get(
                    target,
                    headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
                )
                r.raise_for_status()
                found = _CHANNEL_ID_RE.search(r.text)
                if not found:
                    raise ValueError(f"Could not resolve UC... channel ID from: {channel}")
                channel_id = found.group(1)

            rss_url = f"https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}"
            feed_resp = await client.get(rss_url)
            feed_resp.raise_for_status()

        ns = {
            "a": "http://www.w3.org/2005/Atom",
            "yt": "http://www.youtube.com/xml/schemas/2015",
            "media": "http://search.yahoo.com/mrss/",
        }
        root = ET.fromstring(feed_resp.text)
        videos = []
        for entry in root.findall("a:entry", ns)[:limit]:
            vid = entry.findtext("yt:videoId", "", ns)
            link_el = entry.find("a:link", ns)
            desc_el = entry.find("media:group/media:description", ns)
            videos.append(
                {
                    "id": vid,
                    "title": entry.findtext("a:title", "", ns),
                    "url": link_el.get("href") if link_el is not None else f"https://www.youtube.com/watch?v={vid}",
                    "published": entry.findtext("a:published", "", ns),
                    "description": desc_el.text if desc_el is not None else None,
                }
            )
        return {
            "channel_id": channel_id,
            "channel_title": root.findtext("a:title", "", ns),
            "rss_url": rss_url,
            "count": len(videos),
            "videos": videos,
        }
