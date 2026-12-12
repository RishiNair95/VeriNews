"""Google News RSS search, used as a cross-check source.

Observed behaviour (Dec 2026):
- <title> is "Headline - Outlet name"; <source url="https://outlet.com">Outlet</source>.
- <link> is a news.google.com redirect, not the publisher URL. We keep it and flag it
  (url_is_redirect=True). resolve_publisher_url() decodes it on demand, only for
  articles the reader selected. It uses `googlenewsdecoder`, which relies on an
  undocumented Google endpoint and may break; callers must handle None.
- <description> only repeats the headline and outlet, so we don't treat it as a snippet.
- Returns up to ~100 items. The feed's terms allow personal, non-commercial
  feed-reader use only.
"""
from __future__ import annotations

from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import feedparser
import requests

from .models import Article, SourceError, normalize_domain

ENDPOINT = "https://news.google.com/rss/search"
UA = "Mozilla/5.0 (news-compare personal research tool)"


def _parse_time(s: str) -> datetime | None:
    try:
        return parsedate_to_datetime(s).astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None


def parse_feed(xml: str | bytes) -> list[Article]:
    feed = feedparser.parse(xml)
    out: list[Article] = []
    for e in feed.entries:
        link = e.get("link")
        if not link:
            continue
        src = e.get("source") or {}
        outlet_name = (src.get("title") or "").strip()
        title = (e.get("title") or "").strip()
        suffix = f" - {outlet_name}"
        if outlet_name and title.endswith(suffix):
            title = title[: -len(suffix)].strip()
        out.append(Article(
            source_api="google_news",
            url=link,
            title=title,
            outlet_domain=normalize_domain(src.get("href") or ""),
            outlet_name=outlet_name,
            time=_parse_time(e.get("published", "")),
            time_kind="published (per Google News)",
            snippet=None,
            url_is_redirect=True,
            extra={"outlet_homepage": src.get("href", "")},
        ))
    return out


def search(topic: str, *, exact_phrase: bool = True, when: str | None = "7d",
           hl: str = "en-US", gl: str = "US", ceid: str = "US:en",
           session: requests.Session | None = None) -> list[Article]:
    if not topic.strip():
        raise SourceError("Enter a topic to search.")
    q = topic.strip()
    if exact_phrase and " " in q and not q.startswith('"'):
        q = f'"{q}"'
    if when:
        q += f" when:{when}"
    http = session or requests
    try:
        r = http.get(ENDPOINT, params={"q": q, "hl": hl, "gl": gl, "ceid": ceid},
                     headers={"User-Agent": UA}, timeout=30)
    except requests.RequestException as e:
        raise SourceError(f"Google News unreachable: {e.__class__.__name__}") from e
    if r.status_code != 200:
        raise SourceError(f"Google News RSS returned HTTP {r.status_code}.")
    return parse_feed(r.content)


def resolve_publisher_url(google_url: str) -> str | None:
    """Best-effort: turn a news.google.com/rss/articles/... link into the publisher URL."""
    if "news.google.com" not in google_url:
        return google_url
    try:
        from googlenewsdecoder import gnewsdecoder
        r = gnewsdecoder(google_url, interval=None)
    except Exception:
        return None
    if isinstance(r, dict) and r.get("success") and str(r.get("decoded_url", "")).startswith("http"):
        return r["decoded_url"]
    return None
