"""Optional NewsAPI.org client. Active only when NEWSAPI_KEY is set.

Per NewsAPI's docs: /v2/everything returns source{id,name}, author, title,
description, url, urlToImage, publishedAt, content (content is truncated at ~200
chars). Check the free tier's current terms before relying on it: it has been
limited to development use with delayed articles.
Not yet tested against the live API (no key at build time).
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

import requests

from .models import Article, SourceError, normalize_domain

ENDPOINT = "https://newsapi.org/v2/everything"


def api_key() -> str | None:
    return os.environ.get("NEWSAPI_KEY") or None


def parse_response(payload: dict) -> list[Article]:
    out = []
    for a in payload.get("articles", []) or []:
        url = a.get("url")
        if not url or a.get("title") == "[Removed]":
            continue
        try:
            t = datetime.fromisoformat((a.get("publishedAt") or "").replace("Z", "+00:00"))
        except ValueError:
            t = None
        snippet = " ".join(x for x in [a.get("description"), a.get("content")] if x) or None
        out.append(Article(
            source_api="newsapi",
            url=url,
            title=(a.get("title") or "").strip(),
            outlet_domain=normalize_domain(url),
            outlet_name=((a.get("source") or {}).get("name") or "").strip(),
            time=t,
            time_kind="published (per NewsAPI)",
            snippet=snippet,
            extra={"author": a.get("author")},
        ))
    return out


def search(topic: str, *, days: int = 7, page_size: int = 100, language: str = "en",
           exact_phrase: bool = True, key: str | None = None,
           session: requests.Session | None = None) -> list[Article]:
    key = key or api_key()
    if not key:
        raise SourceError("NewsAPI key not set (NEWSAPI_KEY).")
    q = topic.strip()
    if exact_phrase and " " in q and not q.startswith('"'):
        q = f'"{q}"'
    params = {
        "q": q, "language": language, "pageSize": min(page_size, 100), "sortBy": "publishedAt",
        "from": (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d"),
    }
    http = session or requests
    try:
        # Key goes in a header, not the URL, so it never lands in logs or history.
        r = http.get(ENDPOINT, params=params, headers={"X-Api-Key": key}, timeout=30)
    except requests.RequestException as e:
        raise SourceError(f"NewsAPI unreachable: {e.__class__.__name__}") from e
    try:
        payload = r.json()
    except ValueError as e:
        raise SourceError(f"NewsAPI returned non-JSON (HTTP {r.status_code}).") from e
    if payload.get("status") != "ok":
        raise SourceError(f"NewsAPI error: {payload.get('code')}: {payload.get('message', '')[:200]}")
    return parse_response(payload)
