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

import threading
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import feedparser
import requests

from .models import Article, SourceError, normalize_domain

ENDPOINT = "https://news.google.com/rss/search"
UA = "Mozilla/5.0 (news-compare personal research tool)"

# Google News "editions": which country's outlets are favoured. The US edition
# mostly misses Indian outlets on Indian stories, so the region is a setting.
REGIONS = {
    "India": ("en-IN", "IN", "IN:en"),
    "United States": ("en-US", "US", "US:en"),
    "United Kingdom": ("en-GB", "GB", "GB:en"),
    "Australia": ("en-AU", "AU", "AU:en"),
    "Canada": ("en-CA", "CA", "CA:en"),
}


def _parse_time(s: str) -> datetime | None:
    try:
        return parsedate_to_datetime(s).astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None


def entry_to_article(e) -> Article | None:
    """One feedparser entry -> Article (None if it has no link)."""
    link = e.get("link")
    if not link:
        return None
    src = e.get("source") or {}
    outlet_name = (src.get("title") or "").strip()
    title = (e.get("title") or "").strip()
    suffix = f" - {outlet_name}"
    if outlet_name and title.endswith(suffix):
        title = title[: -len(suffix)].strip()
    return Article(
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
    )


def parse_feed(xml: str | bytes) -> list[Article]:
    return [a for a in (entry_to_article(e) for e in feedparser.parse(xml).entries) if a]


def fetch_feed(url: str, *, region: str = "India", params: dict | None = None,
               session: requests.Session | None = None) -> bytes:
    """GET a Google News RSS URL for an edition; raises SourceError with a readable message."""
    hl, gl, ceid = REGIONS.get(region, REGIONS["India"])
    http = session or requests
    try:
        r = http.get(url, params={**(params or {}), "hl": hl, "gl": gl, "ceid": ceid},
                     headers={"User-Agent": UA}, timeout=30)
    except requests.RequestException as e:
        raise SourceError(f"Google News unreachable: {e.__class__.__name__}") from e
    if r.status_code != 200:
        raise SourceError(f"Google News RSS returned HTTP {r.status_code}.")
    return r.content


def search(topic: str, *, exact_phrase: bool = True, when: str | None = "7d",
           region: str = "India", session: requests.Session | None = None) -> list[Article]:
    if not topic.strip():
        raise SourceError("Enter a topic to search.")
    q = topic.strip()
    if exact_phrase and " " in q and not q.startswith('"'):
        q = f'"{q}"'
    if when:
        q += f" when:{when}"
    return parse_feed(fetch_feed(ENDPOINT, region=region, params={"q": q}, session=session))


_decode_lock = threading.Lock()
_last_decode = 0.0
DECODE_SPACING_S = 0.7


def resolve_publisher_url(google_url: str, attempts: int = 3) -> str | None:
    """Best-effort: turn a news.google.com/rss/articles/... link into the publisher URL.
    Decodes are spaced out and retried, because Google intermittently refuses bursts."""
    global _last_decode
    if "news.google.com" not in google_url:
        return google_url
    try:
        from googlenewsdecoder import gnewsdecoder
    except ImportError:
        return None
    delay = 2.0
    for attempt in range(attempts):
        with _decode_lock:
            wait = _last_decode + DECODE_SPACING_S - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            _last_decode = time.monotonic()
        try:
            r = gnewsdecoder(google_url, interval=None)
        except Exception:
            r = None
        if isinstance(r, dict) and r.get("success") and str(r.get("decoded_url", "")).startswith("http"):
            return r["decoded_url"]
        if attempt < attempts - 1:
            time.sleep(delay)
            delay *= 2
    return None
