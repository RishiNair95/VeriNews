"""Streamlit UI. All API and data logic lives in news_compare/. This file only displays it.

Run:  .venv\\Scripts\\streamlit run app.py
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone

import streamlit as st

from news_compare import attribution, newsapi
from news_compare.article_text import fetch_text
from news_compare.models import Article
from news_compare.pipeline import SOURCE_LABELS, SearchOptions, run_search, retrieval_note

st.set_page_config(page_title="News Compare", page_icon="📰", layout="wide")

# Optional: pick up NEWSAPI_KEY from .streamlit/secrets.toml if present.
try:
    if "NEWSAPI_KEY" in st.secrets and not os.environ.get("NEWSAPI_KEY"):
        os.environ["NEWSAPI_KEY"] = st.secrets["NEWSAPI_KEY"]
except Exception:
    pass

ss = st.session_state
ss.setdefault("selected", {})      # url -> Article
ss.setdefault("texts", {})         # url -> ArticleText
ss.setdefault("result", None)


def key_for(url: str) -> str:
    return hashlib.sha1(url.encode()).hexdigest()[:12]


def fmt_time(a: Article) -> str:
    if not a.time:
        return "time not provided"
    return f"{a.time.strftime('%Y-%m-%d %H:%M')} UTC ({a.time_kind})"


SEARCH_TTL_S = 900


@st.cache_resource
def _search_cache() -> dict:
    return {}


def cached_search(topic: str, sources: tuple, days: int, max_records: int, exact: bool, english: bool):
    """Reuse the same search for 15 min. That matters with a rate-limited API.
    Results where a source failed are NOT cached, so a temporary 429 doesn't stick."""
    key = (topic.lower(), sources, days, max_records, exact, english)
    cache, now = _search_cache(), datetime.now(timezone.utc)
    hit = cache.get(key)
    if hit and (now - hit.retrieved_at).total_seconds() < SEARCH_TTL_S:
        return hit
    res = run_search(topic, SearchOptions(sources=sources, days=days, max_records=max_records,
                                          exact_phrase=exact, english_only=english))
    if not res.errors:
        cache[key] = res
    return res


@st.cache_data(ttl=3600, show_spinner=False)
def cached_text(url: str):
    return fetch_text(url)


# ---------------- Sidebar: search ----------------
with st.sidebar:
    st.header("Search")
    with st.form("search"):
        topic = st.text_input("Topic or event", value="climate policy")
        exact = st.checkbox("Exact phrase", value=True,
                            help="Wraps multi-word topics in quotes. Unticked = all words, any order.")
        days = st.slider("Look back (days)", 1, 90, 7, help="GDELT covers ~the last 3 months.")
        max_records = st.slider("Max GDELT records", 10, 250, 100, step=10)
        english = st.checkbox("English-language sources only", value=True)
        st.markdown("**Sources**")
        use_gdelt = st.checkbox(SOURCE_LABELS["gdelt"], value=True)
        use_gn = st.checkbox(SOURCE_LABELS["google_news"], value=True)
        has_key = bool(newsapi.api_key())
        use_newsapi = st.checkbox(SOURCE_LABELS["newsapi"], value=has_key, disabled=not has_key,
                                  help=None if has_key else "Set NEWSAPI_KEY to enable.")
        submitted = st.form_submit_button("Search", type="primary", use_container_width=True)

    st.divider()
    st.markdown(f"**Comparison set:** {len(ss.selected)} article(s)")
    if ss.selected and st.button("Clear comparison set", use_container_width=True):
        for url in list(ss.selected):
            ss.pop(f"sel_{key_for(url)}", None)
        ss.selected = {}
        st.rerun()

if submitted:
    sources = tuple(s for s, on in [("gdelt", use_gdelt), ("google_news", use_gn), ("newsapi", use_newsapi)] if on)
    if not topic.strip():
        st.sidebar.error("Enter a topic.")
    elif not sources:
        st.sidebar.error("Pick at least one source.")
    else:
        with st.spinner("Querying sources in parallel. GDELT is slow (often 15-25 s) and rate-limited, so this can take up to a minute…"):
            ss.result = cached_search(topic.strip(), sources, days, max_records, exact, english)

# ---------------- Header ----------------
st.title("📰 News Compare")
st.caption("See how different outlets covered the same story, side by side. The tool finds and organizes "
           "coverage. Deciding what's emphasized or left out is up to you. It doesn't rank outlets or score bias.")

res = ss.result
if res is None:
    st.info("Enter a topic in the sidebar and press **Search**.")
    st.stop()

# ---------------- Search status ----------------
cols = st.columns(len(res.options.sources) + 1)
for c, src in zip(cols, res.options.sources):
    if src in res.errors:
        c.error(f"**{SOURCE_LABELS[src]}**: {res.errors[src]}")
    else:
        c.metric(SOURCE_LABELS[src], f"{res.counts.get(src, 0)} articles")
cols[-1].metric("Outlets found", len(res.by_outlet))
st.caption(f"Search: “{res.topic}” · last {res.options.days} day(s) · retrieved "
           f"{res.retrieved_at.strftime('%Y-%m-%d %H:%M UTC')}")
st.info("**Retrieval limits.** " + retrieval_note(res.options))

tab_results, tab_compare, tab_outlets = st.tabs(
    ["1 · Results by outlet", f"2 · Compare ({len(ss.selected)})", "Outlets found in this search"])


def on_toggle(a: Article, k: str):
    if ss.get(k):
        ss.selected[a.url] = a
    else:
        ss.selected.pop(a.url, None)


# ---------------- Tab 1: results grouped by outlet ----------------
with tab_results:
    st.markdown("A topic search mixes **separate events**. Tick the articles that cover the *same event* "
                "to add them to the comparison.")
    flt = st.text_input("Filter headlines or outlets", placeholder="e.g. COP31, EU, Reuters")
    shown = 0
    for outlet, arts in res.by_outlet.items():
        arts = [a for a in arts if not flt or flt.lower() in (a.title + " " + a.outlet_label + " " + outlet).lower()]
        if not arts:
            continue
        shown += 1
        name = arts[0].outlet_name
        label = f"{outlet}" + (f" · {name}" if name and name.lower() != outlet else "") + f" ({len(arts)})"
        with st.expander(label, expanded=bool(flt)):
            for a in arts:
                k = f"sel_{key_for(a.url)}"
                ss.setdefault(k, a.url in ss.selected)
                c1, c2 = st.columns([0.06, 0.94])
                c1.checkbox("select", key=k, on_change=on_toggle, args=(a, k), label_visibility="collapsed")
                redirect = " ↪ via Google News" if a.url_is_redirect else ""
                c2.markdown(f"[{a.title or '(no headline)'}]({a.url}){redirect}  \n"
                            f"<small>{fmt_time(a)} · source: {SOURCE_LABELS[a.source_api]}"
                            f"{' · ' + a.language if a.language else ''}"
                            f"{' · ' + a.country if a.country else ''}</small>",
                            unsafe_allow_html=True)
    if shown == 0:
        st.warning("No articles match." if flt else "No articles found in this search.")

# ---------------- Tab 2: side-by-side comparison ----------------
with tab_compare:
    sel: list[Article] = list(ss.selected.values())
    if not sel:
        st.info("Nothing selected yet. Tick articles about the same event in **Results by outlet**.")
    else:
        st.markdown(
            "Side by side: headline, outlet, time, and whatever snippet the API returned. "
            "Quote and attribution highlighting needs the article text, so the tool fetches the "
            "publisher's page only when you ask.")
        top = st.columns([1, 1, 2])
        if top[0].button("Fetch text for all", help="Fetches each publisher page once (cached for 1 h)."):
            with st.spinner("Fetching article pages…"):
                for a in sel:
                    ss.texts[a.url] = cached_text(a.url)
        export = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "search_topic": res.topic,
            "note": "Coverage comparison. Highlighted lines are pattern detections, not verified facts.",
            "articles": [],
        }
        per_row = 3
        for i in range(0, len(sel), per_row):
            row = st.columns(per_row)
            for col, a in zip(row, sel[i:i + per_row]):
                with col.container(border=True):
                    st.markdown(f"**{a.outlet_label}**  \n<small>{a.outlet_domain}</small>", unsafe_allow_html=True)
                    st.markdown(f"**{a.title or '(no headline)'}**")
                    st.caption(fmt_time(a))
                    st.markdown(f"🔗 [Open source article]({a.url})")
                    if a.url_is_redirect:
                        st.caption("Google News link: redirects to the publisher in your browser.")
                    st.markdown("**Snippet**")
                    if a.snippet:
                        st.write(a.snippet)
                    else:
                        st.caption(f"No snippet: {SOURCE_LABELS[a.source_api]} doesn't return one.")

                    t = ss.texts.get(a.url)
                    if t is None:
                        if st.button("Fetch text & detect quotes", key=f"fetch_{key_for(a.url)}"):
                            with st.spinner("Fetching…"):
                                ss.texts[a.url] = cached_text(a.url)
                            st.rerun()
                    flags = []
                    if t is not None and a.url_is_redirect and t.final_url:
                        st.caption(f"Publisher URL: {t.final_url}")
                    if t is not None:
                        if t.error:
                            st.warning(t.error)
                        else:
                            flags = attribution.detect(t.text)
                            st.markdown(f"**Quote / attribution lines detected: {len(flags)}**")
                            with st.container(height=320):
                                for f in flags:
                                    st.markdown(
                                        f"<div style='margin-bottom:.6em'><small>[{', '.join(f.kinds)}]</small> "
                                        f"{attribution.highlight_html(f.sentence, f.spans)}</div>",
                                        unsafe_allow_html=True)
                                if not flags:
                                    st.caption("None detected.")
                            with st.expander("Full extracted text"):
                                st.caption(f"Extracted from {t.final_url}")
                                st.text(t.text)
                    d = a.to_dict()
                    d["publisher_url"] = t.final_url if t is not None else None
                    d["detected_lines"] = [{"kinds": f.kinds, "cues": f.cues, "sentence": f.sentence} for f in flags]
                    export["articles"].append(d)
                    if st.button("Remove", key=f"rm_{key_for(a.url)}"):
                        ss.selected.pop(a.url, None)
                        ss.pop(f"sel_{key_for(a.url)}", None)
                        st.rerun()
        st.warning(attribution.DISCLAIMER, icon="⚠️")
        top[1].download_button("Export comparison (JSON)", json.dumps(export, indent=2, ensure_ascii=False),
                               file_name="comparison.json", mime="application/json")

# ---------------- Tab 3: outlets found ----------------
with tab_outlets:
    st.markdown("Outlets **found in this search**, listed A to Z. The order isn't a ranking, and the counts "
                "only show what the APIs returned, not how much each outlet covered the story.")
    rows = [{"Outlet (domain)": o,
             "Name": next((a.outlet_name for a in arts if a.outlet_name), ""),
             "Articles in results": len(arts),
             "Found via": ", ".join(sorted({SOURCE_LABELS[a.source_api] for a in arts}))}
            for o, arts in res.by_outlet.items()]
    st.dataframe(rows, use_container_width=True, hide_index=True)
    q = st.text_input("Check an outlet", placeholder="e.g. bbc.co.uk or Reuters")
    if q:
        ql = q.lower().strip()
        hits = [r for r in rows if ql in r["Outlet (domain)"] or ql in r["Name"].lower()]
        if hits:
            st.success("Found in this search: " + ", ".join(r["Outlet (domain)"] for r in hits))
        else:
            st.info(f"**{q}**: not found in this search. That doesn't mean the outlet didn't cover "
                    "the story, only that these sources didn't return it for this query and time window.")
    st.info("**Retrieval limits.** " + retrieval_note(res.options))
