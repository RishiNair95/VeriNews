"""GDELT DOC 2.0 API client (no key needed).

Observed behaviour (checked against the live API, Dec 2026):
- ArtList JSON fields: url, url_mobile, title, seendate, socialimage, domain,
  language, sourcecountry. No snippet or body text.
- `seendate` (e.g. 20261015T100000Z) is when GDELT first saw the article, not
  the publisher's publish time.
- Responses often take 15-25 s.
- Rate limit: documented as one request per 5 s, but in practice it's stricter
  (429s seen with calls 8 s apart). Over the limit you get HTTP 429
  with a plain-text body, so never call .json() blindly.
- Query errors (phrase too short, bad operator, ...) come back as HTTP 200 with
  a plain-text body.
- No matches comes back as `{}`.
- Coverage is a rolling ~3-month window, multilingual by default.
"""
from __future__ import annotations

import threading
import time
from datetime import datetime, timezone

import requests

from .models import Article, SourceError, normalize_domain

ENDPOINT = "https://api.gdeltproject.org/api/v2/doc/doc"
MIN_INTERVAL_S = 6.0
RETRY_BACKOFF_S = 10.0
MAX_RECORDS_LIMIT = 250

_lock = threading.Lock()
_last_call = 0.0


def _wait_for_slot() -> None:
    """Client-side throttle: keep calls at least MIN_INTERVAL_S apart."""
    global _last_call
    with _lock:
        wait = _last_call + MIN_INTERVAL_S - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _last_call = time.monotonic()


def build_query(topic: str, exact_phrase: bool, language: str | None) -> str:
    topic = topic.strip()
    q = f'"{topic}"' if exact_phrase and " " in topic and not topic.startswith('"') else topic
    if language:
        q += f" sourcelang:{language}"
    return q


def parse_seendate(s: str) -> datetime | None:
    try:
        return datetime.strptime(s, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def parse_response(payload: dict) -> list[Article]:
    out: list[Article] = []
    for a in payload.get("articles", []) or []:
        url = a.get("url")
        if not url:  # rule: nothing without a URL
            continue
        out.append(Article(
            source_api="gdelt",
            url=url,
            title=(a.get("title") or "").strip(),
            outlet_domain=normalize_domain(a.get("domain") or url),
            time=parse_seendate(a.get("seendate", "")),
            time_kind="first seen by GDELT",
            language=a.get("language", ""),
            country=a.get("sourcecountry", ""),
            snippet=None,  # GDELT ArtList returns no snippet
            extra={"socialimage": a.get("socialimage", "")},
        ))
    return out


def search(topic: str, *, max_records: int = 100, timespan: str = "1w",
           exact_phrase: bool = True, language: str | None = "english",
           sort: str = "DateDesc", retries: int = 1, budget_s: float = 35.0,
           session: requests.Session | None = None) -> list[Article]:
    """budget_s caps the total time spent (including retries) so the UI never hangs for minutes."""
    if not topic.strip():
        raise SourceError("Enter a topic to search.")
    params = {
        "query": build_query(topic, exact_phrase, language),
        "mode": "artlist",
        "format": "json",
        "maxrecords": str(max(1, min(max_records, MAX_RECORDS_LIMIT))),
        "timespan": timespan,
        "sort": sort,
    }
    http = session or requests
    deadline = time.monotonic() + budget_s
    backoff = RETRY_BACKOFF_S

    def can_retry(attempt: int) -> bool:
        return attempt < retries and time.monotonic() + backoff < deadline

    for attempt in range(retries + 1):
        _wait_for_slot()
        remaining = max(5.0, deadline - time.monotonic())
        try:
            r = http.get(ENDPOINT, params=params, timeout=min(40.0, remaining))
        except requests.RequestException as e:
            if not can_retry(attempt):
                raise SourceError(f"GDELT unreachable or too slow ({e.__class__.__name__}). Try again shortly.") from e
            time.sleep(backoff)
            backoff *= 2
            continue
        if r.status_code == 429:
            if not can_retry(attempt):
                raise SourceError("GDELT is rate-limiting requests right now (it allows about 1 every "
                                  "5 s per IP). Wait ~30 s and search again.")
            time.sleep(backoff)
            backoff *= 2
            continue
        if r.status_code != 200:
            raise SourceError(f"GDELT returned HTTP {r.status_code}.")
        if "json" not in (r.headers.get("Content-Type") or "").lower():
            msg = r.text.strip().splitlines()[0][:200] if r.text.strip() else "empty response"
            raise SourceError(f"GDELT rejected the query: {msg}")
        try:
            payload = r.json()
        except ValueError as e:
            raise SourceError("GDELT returned malformed JSON.") from e
        return parse_response(payload)
    raise SourceError("GDELT request failed.")
