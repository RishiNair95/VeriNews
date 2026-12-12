"""Fetch one article page on demand and extract its main text.

None of the search APIs return article bodies, so quote and attribution
detection needs the publisher's page. We only fetch articles the reader added
to a comparison, one at a time, never as a bulk crawl. Paywalls, consent walls
and JS-only pages will often fail, and the UI says so.
"""
from __future__ import annotations

from dataclasses import dataclass

import requests
import trafilatura

from .google_news import resolve_publisher_url

UA = "Mozilla/5.0 (compatible; news-compare/0.1; personal research tool)"
MAX_BYTES = 3_000_000


@dataclass
class ArticleText:
    requested_url: str
    final_url: str | None
    text: str | None
    error: str | None = None


def fetch_text(url: str, timeout: int = 20) -> ArticleText:
    target = url
    if "news.google.com" in url:
        target = resolve_publisher_url(url)
        if not target:
            return ArticleText(url, None, None,
                               "Couldn't resolve this Google News redirect to the publisher's page. "
                               "Open the link in your browser.")
    try:
        r = requests.get(target, headers={"User-Agent": UA}, timeout=timeout, allow_redirects=True)
    except requests.RequestException as e:
        return ArticleText(url, None, None, f"Could not reach the page ({e.__class__.__name__}).")
    final = r.url
    if r.status_code != 200:
        return ArticleText(url, final, None, f"The publisher's page returned HTTP {r.status_code} "
                                             "(blocked, paywalled or removed). Open the link to read it.")
    html_doc = r.text[:MAX_BYTES]
    text = trafilatura.extract(html_doc, url=final, include_comments=False, include_tables=False,
                               favor_precision=True)
    if not text or len(text) < 200:
        return ArticleText(url, final, None,
                           "Couldn't extract article text (it may be paywalled, behind a consent "
                           "page, or rendered with JavaScript).")
    return ArticleText(url, final, text)
