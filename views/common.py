"""State and cached data shared by the app's pages."""
from __future__ import annotations

import hashlib
from datetime import datetime, timezone

import streamlit as st

from news_compare import stories as storymod
from news_compare.models import Article
from news_compare.pipeline import SearchOptions, SearchResult, run_search

SEARCH_TTL_S = 900


def init_state():
    ss = st.session_state
    ss.setdefault("selected", {})      # url -> Article (the comparison set)
    ss.setdefault("texts", {})         # url -> ArticleText
    ss.setdefault("result", None)      # SearchResult shown on the Compare page
    ss.setdefault("args_result", None)
    ss.setdefault("manual_texts", {})  # url -> text the reader pasted for a blocked article
    ss.setdefault("proposition", "")
    return ss


def key_for(url: str) -> str:
    return hashlib.sha1(url.encode()).hexdigest()[:12]


@st.cache_resource
def _search_cache() -> dict:
    return {}


def cached_search(topic: str, sources: tuple, days: int, max_records: int, exact: bool, english: bool,
                  region: str) -> SearchResult:
    """Reuse the same search for 15 min. That matters with a rate-limited API.
    Results where a source failed are NOT cached, so a temporary 429 doesn't stick."""
    key = (topic.lower(), sources, days, max_records, exact, english, region)
    cache, now = _search_cache(), datetime.now(timezone.utc)
    hit = cache.get(key)
    if hit and (now - hit.retrieved_at).total_seconds() < SEARCH_TTL_S:
        return hit
    res = run_search(topic, SearchOptions(sources=sources, days=days, max_records=max_records,
                                          exact_phrase=exact, english_only=english, region=region))
    if not res.errors:
        cache[key] = res
    return res


@st.cache_data(ttl=600, show_spinner=False)
def cached_top_stories(region: str, section: str) -> list[storymod.Story]:
    """Headlines refresh every 10 min. Errors raise, and Streamlit doesn't cache exceptions."""
    return storymod.top_stories(region, section)


def set_comparison(articles: list[Article], result: SearchResult, story_title: str) -> None:
    """Replace the comparison set (used by 'Compare this story' on the feed)."""
    ss = st.session_state
    ss.from_feed = story_title
    for k in [k for k in ss.keys() if str(k).startswith("sel_")]:
        del ss[k]
    ss.selected = {a.url: a for a in articles}
    ss.result = result
    ss.args_result = None
    ss.proposition = ""
