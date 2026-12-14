"""Argument analysis shared by the Story and Compare pages.

For each chosen article: fetch its text → ask Gemini for the arguments it presents, each with a
verbatim excerpt → keep only excerpts found in the text (checked in code) → group equivalent
arguments across articles. Texts and model answers are cached per server, so re-running is free.
"""
from __future__ import annotations

import hashlib
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from typing import Callable

import streamlit as st

from news_compare import arguments as argmod
from news_compare.article_text import ArticleText, fetch_text
from news_compare.models import Article

Progress = Callable[[float, str], None]


@st.cache_resource
def _text_cache() -> dict:
    return {}


@st.cache_resource
def _llm_cache() -> dict:
    return {}


def cached_text(url: str) -> ArticleText:
    c = _text_cache()
    if url in c:
        return c[url]
    t = fetch_text(url)
    if not t.error:  # don't cache failures, so a retry really retries
        c[url] = t
    return t


def fetch_texts(articles: list[Article], progress: Progress | None = None,
                span: tuple[float, float] = (0.0, 0.4)) -> None:
    """Fetch missing article texts in parallel into session state (plain dict cache: safe to fill
    from worker threads). Text the reader pasted for a blocked article wins over a failed fetch."""
    ss = st.session_state
    c = _text_cache()
    todo = list(dict.fromkeys(a.url for a in articles if a.url not in c and a.url not in ss.manual_texts))
    fresh: dict[str, ArticleText] = {}
    if todo:
        with ThreadPoolExecutor(max_workers=6) as pool:
            futures = {pool.submit(fetch_text, u): u for u in todo}
            for k, f in enumerate(as_completed(futures), 1):
                url = futures[f]
                t = f.result()
                fresh[url] = t
                if not t.error:  # failures aren't cached, so trying again really retries them
                    c[url] = t
                if progress:
                    progress(span[0] + (span[1] - span[0]) * k / len(todo),
                             f"Reading the articles ({k} of {len(todo)})…")
    for a in articles:
        if a.url in ss.manual_texts:
            ss.texts[a.url] = ArticleText(a.url, "text pasted by you", ss.manual_texts[a.url])
        else:
            ss.texts[a.url] = c.get(a.url) or fresh[a.url]


def fetch_plan(plan: list[tuple[list[Article], int]], progress: Progress | None = None) -> list[Article]:
    """Read the planned articles (see balance.sample_plan). Where a site blocks automated reading,
    try the next outlet from the same side. Returns the articles to analyse: the readable ones, plus
    unreadable ones only where a side ran out of alternatives (so the reader can paste their text)."""
    ss = st.session_state
    fetch_texts([a for cands, n in plan for a in cands[:n]], progress, (0.0, 0.25))
    extra = []
    for cands, n in plan:
        bad = sum(1 for a in cands[:n] if ss.texts[a.url].error)
        extra += cands[n:n + bad + 1] if bad else []
    if extra:
        fetch_texts(extra, progress, (0.25, 0.4))
    out = []
    for cands, n in plan:
        ok = [a for a in cands if a.url in ss.texts and not ss.texts[a.url].error][:n]
        out += ok + [a for a in cands[:n] if ss.texts[a.url].error][: n - len(ok)]
    return out


def run_argument_analysis(sel: list[Article], topic: str, client, proposition: str = "",
                          progress: Progress | None = None, prefetched: bool = False) -> dict:
    """`prefetched`: the caller already put every article's text in session state (fetch_plan)."""
    ss = st.session_state
    if not prefetched:
        fetch_texts(sel, progress)
    if not proposition.strip():
        if progress:
            progress(0.42, "Working out what people are for or against…")
        proposition = argmod.suggest_proposition(client, topic, [a.title for a in sel])
    cache = _llm_cache()
    per_article: dict[str, argmod.ArticleArguments] = {}
    jobs = []
    for a in sel:
        t = ss.texts[a.url]
        if t.error or not t.text:
            per_article[a.url] = argmod.ArticleArguments(a.url, a.outlet_label, error=t.error)
            continue
        k = (client.model, proposition.lower(), a.url, hashlib.sha1(t.text.encode()).hexdigest())
        if k in cache:
            per_article[a.url] = cache[k]
        else:
            jobs.append((k, a, t.text))

    def work(job):
        k, a, text = job
        return k, a.url, argmod.extract_arguments(client, topic=topic, article_url=a.url, outlet=a.outlet_label,
                                                  headline=a.title, text=text, proposition=proposition)
    if jobs:
        # 3 at a time: free-tier LLM limits are per minute, and the client retries on 429.
        with ThreadPoolExecutor(max_workers=3) as pool:
            futures = [pool.submit(work, j) for j in jobs]
            for n, f in enumerate(as_completed(futures), 1):
                k, url, r = f.result()
                per_article[url] = r
                if not r.error:
                    cache[k] = r
                if progress:
                    progress(0.45 + 0.4 * n / len(jobs), f"Finding the arguments ({n} of {len(jobs)} articles)…")
    if progress:
        progress(0.9, "Grouping the same arguments across outlets…")
    all_args = [x for a in sel for x in per_article[a.url].arguments]
    groups, gerr = argmod.group_arguments(client, topic, all_args, proposition=proposition)
    if progress:
        progress(1.0, "Done")
    return {"urls": [a.url for a in sel], "topic": topic, "proposition": proposition, "model": client.model,
            "per_article": per_article, "groups": groups, "group_error": gerr,
            "at": datetime.now(timezone.utc)}


def progress_bar() -> tuple[Progress, Callable[[], None]]:
    """A progress bar for run_argument_analysis, and a function that removes it."""
    slot = st.empty()
    bar = slot.progress(0.0, "Starting…")

    def update(frac: float, text: str) -> None:
        bar.progress(min(max(frac, 0.0), 1.0), text)
    return update, slot.empty


def render_unreadable(bad_arts: list[Article], per: dict, rerun: Callable[[], None], key_prefix: str) -> None:
    """Articles that couldn't be read automatically, each with a box to paste its text."""
    ss = st.session_state
    st.caption("Some sites block automated reading or are paywalled. Open the article in your browser, copy its "
               "text, paste it here and press the button. The same excerpt check applies to pasted text.")
    for a in bad_arts:
        st.markdown(f"**[{a.outlet_label}: {a.title}]({a.url})**  \n"
                    f"<small>{(per[a.url].error or '').replace('<', '&lt;')}</small>", unsafe_allow_html=True)
        k = f"{key_prefix}_{hashlib.sha1(a.url.encode()).hexdigest()[:10]}"
        pasted = st.text_area("Paste article text", key=f"paste_{k}", height=100, label_visibility="collapsed",
                              placeholder="Paste the article text here (at least a few paragraphs)…")
        if st.button("Use pasted text", key=f"usepaste_{k}"):
            if len(pasted.strip()) < 200:
                st.error("That's too short to be an article. Paste the full text.")
            else:
                ss.manual_texts[a.url] = pasted.strip()
                rerun()
