"""State, caches and background jobs shared by the app's pages."""
from __future__ import annotations

import hashlib
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import streamlit as st

from news_compare import llm
from news_compare import stories as storymod
from news_compare.balance import expand_story
from news_compare.cache import SWRCache
from news_compare.google_news import REGIONS
from news_compare.leans import LeanTable, draft_leans, editing, outlet_key
from news_compare.models import Article
from news_compare.pipeline import SearchOptions, SearchResult, run_search

SEARCH_TTL_S = 900
HEADLINES_TTL_S = 600          # serve headlines up to 10 min old without refreshing
HEADLINES_MAX_STALE_S = 3 * 3600
EXPAND_FIRST = 20              # headline stories widened with a search on their headline
EXPAND_WORKERS = 6
DEFAULT_EDITION = "India"


def init_state():
    ss = st.session_state
    ss.setdefault("selected", {})      # url -> Article (the comparison set)
    ss.setdefault("texts", {})         # url -> ArticleText
    ss.setdefault("result", None)      # SearchResult shown on the Compare page
    ss.setdefault("args_result", None)
    ss.setdefault("manual_texts", {})  # url -> text the reader pasted for a blocked article
    ss.setdefault("proposition", "")
    ss.setdefault("edition_pref", DEFAULT_EDITION)
    return ss


def key_for(url: str) -> str:
    return hashlib.sha1(url.encode()).hexdigest()[:12]


# ---------------- edition (a reader preference shared by all pages) ----------------
def edition_picker(container, key: str, label: str = "Edition") -> str:
    """Compact selectbox for the Google News edition. Each page has its own widget key; the choice is
    kept in session state, so it carries over between pages."""
    ss = st.session_state
    opts = list(REGIONS)
    if ss.get("edition_pref") not in opts:
        ss.edition_pref = DEFAULT_EDITION

    def _sync():
        ss.edition_pref = ss[key]
    return container.selectbox(label, opts, index=opts.index(ss.edition_pref), key=key, on_change=_sync,
                               icon=":material/public:", label_visibility="collapsed",
                               format_func=edition_name)


_SHORT = {"United States": "US", "United Kingdom": "UK"}


def edition_name(region: str) -> str:
    """'US edition', 'India edition'."""
    return f"{_SHORT.get(region, region)} edition"


def editor_mode() -> bool:
    """Editing outlet ratings is for the site's editor only: on when VERINEWS_EDITOR is set to 1/true
    (in .streamlit/secrets.toml or the environment). Visitors see the ratings read-only."""
    return str(os.environ.get("VERINEWS_EDITOR", "")).strip().lower() in {"1", "true", "yes", "on"}


# ---------------- topic search ----------------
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
    learn_domains(res.articles)
    if not res.errors:
        cache[key] = res
    return res


# ---------------- headline stories (stale-while-revalidate) ----------------
@st.cache_resource
def _headlines() -> SWRCache:
    return SWRCache(ttl=HEADLINES_TTL_S, max_stale=HEADLINES_MAX_STALE_S)


@st.cache_resource
def _expand_cache() -> dict:
    return {}


@st.cache_resource
def _domains() -> dict:
    return {}


EXPAND_TTL_S = 600


def _expand_all(stories: list[storymod.Story], region: str, cache: dict) -> list[storymod.Story]:
    """Widen Google's ~5-article headline clusters with a search on each lead headline, in parallel.
    Plain-dict cache (safe from worker threads), 10 min per story. No Streamlit calls in here:
    it also runs in background threads."""
    now = datetime.now(timezone.utc)

    def one(s: storymod.Story) -> storymod.Story:
        k = (s.lead.url, region)
        hit = cache.get(k)
        if hit and (now - hit[0]).total_seconds() < EXPAND_TTL_S:
            return hit[1]
        out = expand_story(s, region)
        cache[k] = (now, out)
        return out

    if not stories:
        return []
    with ThreadPoolExecutor(max_workers=EXPAND_WORKERS) as pool:
        return list(pool.map(one, stories))


def _headline_loader(region: str, section: str, expand_cache: dict, domains: dict):
    def load() -> list[storymod.Story]:
        base = storymod.top_stories(region, section)
        out = _expand_all(base[:EXPAND_FIRST], region, expand_cache) + base[EXPAND_FIRST:]
        _learn(domains, [a for s in out for a in s.articles])
        return out
    return load


def headline_stories(region: str, section: str):
    """(stories, Entry) for an edition's section. Served from memory when possible; refreshed in the
    background every 10 minutes, so readers rarely wait. Raises SourceError if Google News can't be
    reached and nothing is cached."""
    entry = _headlines().get((region, section), _headline_loader(region, section, _expand_cache(), _domains()))
    return entry.value, entry


def refresh_headlines(region: str, section: str) -> None:
    _headlines().invalidate((region, section))


def warm_headlines(region: str = DEFAULT_EDITION, section: str = "Top stories") -> None:
    """Start loading the front page in the background (called once when the server starts)."""
    _headlines().warm((region, section), _headline_loader(region, section, _expand_cache(), _domains()))


def headline_error(region: str, section: str) -> str | None:
    return _headlines().last_error.get((region, section))


def expand_stories(stories: list[storymod.Story], region: str) -> list[storymod.Story]:
    """Widen more stories on demand ('Show more' past the first EXPAND_FIRST)."""
    out = _expand_all(stories, region, _expand_cache())
    learn_domains([a for s in out for a in s.articles])
    return out


# ---------------- outlet domains (for icons) ----------------
def _learn(domains: dict, articles: list[Article]) -> None:
    for a in articles:
        if a.outlet_domain and a.outlet_name:
            domains.setdefault(outlet_key(a.outlet_name), a.outlet_domain)


def learn_domains(articles: list[Article]) -> None:
    _learn(_domains(), articles)


def domains() -> dict[str, str]:
    """outlet key -> domain. Google's related-coverage links carry only the outlet's name, so the
    domain comes from another article by the same outlet, when we've seen one."""
    return _domains()


# ---------------- story registry (for story links) ----------------
REGISTRY_TTL_S = 24 * 3600


@st.cache_resource
def _registry() -> dict:
    return {}


def remember(stories: list[storymod.Story], region: str) -> None:
    reg, now = _registry(), time.time()
    for s in stories:
        reg[s.id] = (now, s, region)
    if len(reg) > 4000:  # forget the oldest quarter
        for k, _ in sorted(reg.items(), key=lambda kv: kv[1][0])[:1000]:
            reg.pop(k, None)


def recall(story_id: str) -> tuple[storymod.Story, str] | None:
    hit = _registry().get(story_id)
    if not hit or time.time() - hit[0] > REGISTRY_TTL_S:
        return None
    return hit[1], hit[2]


def story_link_params(s: storymod.Story, region: str) -> dict:
    """Query string for the story page. The headline is included so a shared link still works after
    the server has forgotten the story (it's searched again)."""
    return {"id": s.id, "ed": region, "t": s.lead.title[:200]}


# ---------------- outlet ratings: draft new outlets in the background ----------------
_draft_lock = threading.Lock()
_drafting: set[str] = set()
_draft_failed: dict[str, float] = {}
_last_draft_error: dict[str, str] = {}
DRAFT_RETRY_S = 600


def label_new_outlets(names: list[str]) -> int:
    """Ask Gemini for draft ratings of outlets not in the table yet, in a background thread, so pages
    never wait for it. Returns how many outlets are being rated right now (0 without a Gemini key).
    New ratings show up on the next page load; until then those outlets show as Unrated."""
    client = llm.get_client()
    if client is None:
        return 0
    table = LeanTable()
    now = time.time()
    with _draft_lock:
        todo = [n for n in table.missing(names)
                if outlet_key(n) not in _drafting and now - _draft_failed.get(outlet_key(n), 0) > DRAFT_RETRY_S]
        _drafting.update(outlet_key(n) for n in todo)
        busy = len(_drafting)
    if not todo:
        return busy

    def work():
        try:
            drafts, err = draft_leans(client, todo)
            with editing() as t:
                for d in drafts:
                    if t.get(d.name) is None:  # never overwrite a rating someone set meanwhile
                        t.set(d.name, d.lean, status="draft", reason=d.reason, country=d.country, source=d.source)
            done = {outlet_key(d.name) for d in drafts}
            failed = [n for n in todo if outlet_key(n) not in done]
            if err:
                _last_draft_error["msg"] = err
        except Exception as e:  # never let a background job crash the app
            failed = todo
            _last_draft_error["msg"] = f"{e.__class__.__name__}: {e}"
        finally:
            with _draft_lock:
                for n in todo:
                    _drafting.discard(outlet_key(n))
        with _draft_lock:
            for n in failed:
                _draft_failed[outlet_key(n)] = time.time()

    threading.Thread(target=work, daemon=True, name="label-new-outlets").start()
    return busy


def last_label_error() -> str | None:
    return _last_draft_error.get("msg")


# ---------------- hand-off to the Compare page ----------------
def story_result(story: storymod.Story, search: SearchResult | None, region: str) -> SearchResult:
    """What the Compare page shows for a story picked elsewhere."""
    if search is not None:  # topic search: keep the whole search, select the story
        return search
    return SearchResult(
        topic=story.lead.title, articles=list(story.articles), counts={"google_news": len(story.articles)},
        options=SearchOptions(sources=("google_news",), days=3, region=region),
        notes=["These articles are one headline story (Google News' grouping plus a search on its headline), "
               "not a topic search. Search the topic above for wider coverage."])


def set_comparison(articles: list[Article], result: SearchResult, story_title: str) -> None:
    """Replace the comparison set."""
    ss = st.session_state
    ss.from_feed = story_title
    for k in [k for k in ss.keys() if str(k).startswith("sel_")]:
        del ss[k]
    ss.selected = {a.url: a for a in articles}
    ss.result = result
    ss.args_result = None
    ss.proposition = ""
