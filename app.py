"""Streamlit UI. All API and data logic lives in news_compare/. This file only displays it.

Run:  .venv\\Scripts\\streamlit run app.py
"""
from __future__ import annotations

import hashlib
import html
import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import streamlit as st

from news_compare import arguments as argmod
from news_compare import attribution, llm, newsapi
from news_compare.article_text import ArticleText, fetch_text
from news_compare.google_news import REGIONS
from news_compare.models import Article
from news_compare.pipeline import SOURCE_LABELS, SearchOptions, run_search, retrieval_note

st.set_page_config(page_title="News Compare", page_icon="📰", layout="wide")

# Keys come from .streamlit/secrets.toml (git-ignored) or environment variables.
for _k in ("NEWSAPI_KEY", "GEMINI_API_KEY", "GEMINI_MODEL"):
    try:
        if _k in st.secrets and not os.environ.get(_k):
            os.environ[_k] = str(st.secrets[_k])
    except Exception:
        pass

ss = st.session_state
ss.setdefault("selected", {})      # url -> Article
ss.setdefault("texts", {})         # url -> ArticleText
ss.setdefault("result", None)
ss.setdefault("args_result", None)
ss.setdefault("manual_texts", {})  # url -> text the reader pasted for a blocked article
ss.setdefault("proposition", "")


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


def cached_search(topic: str, sources: tuple, days: int, max_records: int, exact: bool, english: bool,
                  region: str):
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


@st.cache_resource
def _text_cache() -> dict:
    return {}


@st.cache_resource
def _llm_cache() -> dict:
    return {}


def cached_text(url: str):
    c = _text_cache()
    if url in c:
        return c[url]
    t = fetch_text(url)
    if not t.error:  # don't cache failures, so a retry really retries
        c[url] = t
    return t


def fetch_texts(articles: list[Article]) -> None:
    """Fetch missing article texts in parallel (plain dict cache: safe to fill from worker threads)."""
    c = _text_cache()
    todo = [a.url for a in articles if a.url not in c and a.url not in ss.manual_texts]
    fresh = {}
    if todo:
        with ThreadPoolExecutor(max_workers=6) as pool:
            for url, t in zip(todo, pool.map(fetch_text, todo)):
                fresh[url] = t
                if not t.error:  # failures aren't cached, so pressing the button again retries them
                    c[url] = t
    for a in articles:
        if a.url in ss.manual_texts:  # reader-pasted text wins over a failed fetch
            ss.texts[a.url] = ArticleText(a.url, "text pasted by you", ss.manual_texts[a.url])
        else:
            ss.texts[a.url] = c.get(a.url) or fresh[a.url]


def run_argument_analysis(sel: list[Article], topic: str, client, proposition: str = "") -> dict:
    fetch_texts(sel)
    if not proposition.strip():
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
        return k, a.url, argmod.extract_arguments(client, topic=topic, article_url=a.url,
                                                  outlet=a.outlet_label, headline=a.title, text=text,
                                                  proposition=proposition)
    if jobs:
        # 3 at a time: free-tier LLM limits are per minute, and the client retries on 429.
        with ThreadPoolExecutor(max_workers=3) as pool:
            for k, url, r in pool.map(work, jobs):
                per_article[url] = r
                if not r.error:
                    cache[k] = r
    all_args = [x for a in sel for x in per_article[a.url].arguments]
    groups, gerr = argmod.group_arguments(client, topic, all_args, proposition=proposition)
    return {"urls": [a.url for a in sel], "topic": topic, "proposition": proposition, "model": client.model,
            "per_article": per_article, "groups": groups, "group_error": gerr,
            "at": datetime.now(timezone.utc)}


# ---------------- Header + search (main page, so it's visible on any screen size) ----------------
st.title("📰 News Compare")
st.caption("See how different outlets covered the same story, side by side. The tool finds and organizes "
           "coverage. Deciding what's emphasized or left out is up to you. It doesn't rank outlets or score bias.")

with st.form("search"):
    c_topic, c_btn = st.columns([5, 1], vertical_alignment="bottom")
    topic = c_topic.text_input("Topic or event", value="delimitation bill",
                               placeholder="e.g. delimitation bill, RBI repo rate, Gaza ceasefire")
    submitted = c_btn.form_submit_button("Search", type="primary", use_container_width=True)
    with st.expander("Search options"):
        o1, o2 = st.columns(2)
        region = o1.selectbox("Google News edition", list(REGIONS), index=0,
                              help="Which country's outlets Google News favours.")
        days = o2.slider("Look back (days)", 1, 90, 7)
        exact = o1.checkbox("Exact phrase", value=True,
                            help="Match the topic as a phrase. If that finds almost nothing, the app "
                                 "automatically retries with all words in any order.")
        english = o2.checkbox("English-language sources only", value=True)
        st.markdown("**Sources**")
        s1, s2, s3 = st.columns(3)
        use_gn = s1.checkbox(SOURCE_LABELS["google_news"], value=True)
        use_gdelt = s2.checkbox(SOURCE_LABELS["gdelt"], value=False,
                                help="Off by default: slow (15-35 s) and often rate-limited. "
                                     "Tick it for wider, multilingual coverage.")
        has_key = bool(newsapi.api_key())
        use_newsapi = s3.checkbox(SOURCE_LABELS["newsapi"], value=has_key, disabled=not has_key,
                                  help=None if has_key else "Set NEWSAPI_KEY to enable.")
        max_records = st.slider("Max GDELT records", 10, 250, 100, step=10, disabled=False)

with st.sidebar:
    st.markdown(f"**Comparison set:** {len(ss.selected)} article(s)")
    if ss.selected and st.button("Clear comparison set", use_container_width=True):
        for url in list(ss.selected):
            ss.pop(f"sel_{key_for(url)}", None)
        ss.selected = {}
        ss.args_result = None
        st.rerun()

if submitted:
    sources = tuple(s for s, on in [("gdelt", use_gdelt), ("google_news", use_gn), ("newsapi", use_newsapi)] if on)
    if not topic.strip():
        st.error("Enter a topic.")
    elif not sources:
        st.error("Pick at least one source under **Search options**.")
    else:
        msg = ("Searching… (GDELT is slow and rate-limited, so this can take up to ~35 s)" if use_gdelt
               else "Searching…")
        with st.spinner(msg):
            ss.result = cached_search(topic.strip(), sources, days, max_records, exact, english, region)

res = ss.result
if res is None:
    st.info("Type a topic above and press **Search**. Then tick the articles about one event and open "
            "**Arguments across outlets** to see which outlet carried which argument.")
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
for note in res.notes:
    st.warning(note)
if 0 < len(res.articles) < 10:
    st.caption(f"Only {len(res.articles)} article(s) found. For more, try a longer look-back, a shorter or "
               "more common wording of the topic, or untick **Exact phrase**.")
elif not res.articles and not res.errors:
    st.warning("No articles found. Try a shorter topic, different wording, a longer look-back, or another "
               "Google News edition.")
st.info("**Retrieval limits.** " + retrieval_note(res.options))

tab_results, tab_args, tab_compare, tab_outlets = st.tabs(
    ["1 · Results by outlet", f"2 · Arguments across outlets ({len(ss.selected)})",
     "3 · Side by side", "Outlets found in this search"])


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
                # Headline is the checkbox label (works on narrow screens); link and details below it.
                label = (a.title or "(no headline)").replace("[", "(").replace("]", ")")
                st.checkbox(label, key=k, on_change=on_toggle, args=(a, k))
                redirect = " (via Google News)" if a.url_is_redirect else ""
                st.markdown(f"<div style='margin:-0.6rem 0 0.9rem 1.8rem'><small>"
                            f"<a href='{html.escape(a.url, quote=True)}' target='_blank'>Open article</a>{redirect}"
                            f" · {fmt_time(a)} · {SOURCE_LABELS[a.source_api]}"
                            f"{' · ' + html.escape(a.language) if a.language else ''}"
                            f"{' · ' + html.escape(a.country) if a.country else ''}</small></div>",
                            unsafe_allow_html=True)
    if shown == 0:
        st.warning("No articles match." if flt else "No articles found in this search.")

# ---------------- Tab 2: arguments across outlets ----------------
def outlet_columns(arts: list[Article]) -> dict[str, str]:
    """url -> unique column name (two articles from one outlet get #2)."""
    names, seen = {}, {}
    for a in arts:
        base = a.outlet_label
        seen[base] = seen.get(base, 0) + 1
        names[a.url] = base if seen[base] == 1 else f"{base} #{seen[base]}"
    return names


with tab_args:
    sel = list(ss.selected.values())
    client = llm.get_client()
    st.markdown(
        "For the articles you selected, the tool reads each article's text and lists **the arguments it "
        "presents**: in favour, against, conditional, or other concerns, as many positions as the "
        "coverage really contains. You can then see which outlet carried which argument, and "
        "which arguments an outlet's article left out.")
    if not sel:
        st.info("Select articles about the **same event** in **Results by outlet** first.")
    elif client is None:
        st.warning("Argument extraction needs a Gemini API key. Create a free key at "
                   "https://aistudio.google.com/apikey, then add `GEMINI_API_KEY = \"...\"` to "
                   "`.streamlit/secrets.toml` in the project folder and restart the app.")
    else:
        st.text_input(
            "For or against what?", key="proposition",
            placeholder="Leave empty to detect it from the headlines, e.g. “the Delimitation Bill”",
            help="Positions (in favour / against) are relative to this. A broad topic like 'RBI repo rate' "
                 "has no sides; a specific proposal like 'the RBI's December rate hike' does.")
        c1, c2 = st.columns([1, 2])
        if c1.button(f"Find arguments in {len(sel)} selected article(s)", type="primary"):
            with st.spinner("Fetching article texts and asking the model (a few seconds per article; "
                            "cached afterwards)…"):
                ss.args_result = run_argument_analysis(sel, res.topic, client, ss.proposition)
        c2.caption(f"Model: `{client.model}`. Article text is sent to Google's Gemini API.")

    ar = ss.args_result
    if ar and sel:
        if set(ar["urls"]) != {a.url for a in sel}:
            st.warning("Your selection changed since this analysis. Run it again to include the changes.")
        arts = [ss.selected.get(u) for u in ar["urls"] if u in ss.selected] or sel
        per = ar["per_article"]
        ok_arts = [a for a in arts if a.url in per and not per[a.url].error]
        bad_arts = [a for a in arts if a.url in per and per[a.url].error]
        groups: list[argmod.ArgumentGroup] = ar["groups"]
        n_args = sum(len(g.members) for g in groups)
        dropped = sum(per[a.url].dropped_ungrounded for a in ok_arts)

        st.markdown(f"**Analysed {len(ok_arts)} of {len(arts)} article(s): {n_args} argument(s) "
                    f"in {len(groups)} group(s).**  \nPositions are relative to: "
                    f"**{html.escape(ar.get('proposition') or ar['topic'])}**"
                    + ("" if ss.proposition else " (detected from the headlines; edit it above and run again "
                                                 "if it's wrong)"), unsafe_allow_html=True)
        if dropped:
            st.caption(f"{dropped} item(s) the model returned were discarded because their quoted excerpt "
                       "could not be found in the article text.")
        if ar["group_error"]:
            st.warning(ar["group_error"])
        if bad_arts:
            with st.expander(f"{len(bad_arts)} article(s) could not be analysed (left out of the table)",
                             expanded=True):
                st.caption("Some sites block automated reading or are paywalled. You can open the article "
                           "in your browser, copy its text, paste it here and run again. The same excerpt "
                           "check applies to pasted text.")
                for a in bad_arts:
                    st.markdown(f"**[{html.escape(a.outlet_label)}: {html.escape(a.title)}]({a.url})**  \n"
                                f"<small>{html.escape(per[a.url].error or '')}</small>", unsafe_allow_html=True)
                    pasted = st.text_area("Paste article text", key=f"paste_{key_for(a.url)}", height=100,
                                          label_visibility="collapsed",
                                          placeholder="Paste the article text here (at least a few paragraphs)…")
                    if st.button("Use pasted text", key=f"usepaste_{key_for(a.url)}"):
                        if len(pasted.strip()) < 200:
                            st.error("That's too short to be an article. Paste the full text.")
                        else:
                            ss.manual_texts[a.url] = pasted.strip()
                            with st.spinner("Analysing pasted text…"):
                                ss.args_result = run_argument_analysis(arts, ar["topic"], client,
                                                                       ar.get("proposition", ""))
                            st.rerun()

        if groups:
            cols_map = outlet_columns(ok_arts)
            st.markdown("#### Which outlet carried which argument")
            st.caption("✓ = found in that article's text. Empty = **not found in this article's text** "
                       "(not that the outlet rejects it). Rows are grouped by position, not ranked.")
            table = []
            for g in groups:
                row = {"Position": argmod.STANCE_LABELS.get(g.stance, g.stance), "Argument": g.label}
                for a in ok_arts:
                    row[cols_map[a.url]] = "✓" if a.url in g.outlets else ""
                table.append(row)
            st.dataframe(table, use_container_width=True, hide_index=True)

            st.markdown("#### What each article argued")
            st.caption("Counts of arguments found in each article's text, by position. A one-sided "
                       "count describes that article's text only; it is not a bias score.")
            pcols = st.columns(min(len(ok_arts), 4) or 1)
            for i, a in enumerate(ok_arts):
                counts: dict[str, int] = {}
                for x in per[a.url].arguments:
                    counts[x.stance] = counts.get(x.stance, 0) + 1
                with pcols[i % len(pcols)].container(border=True):
                    st.markdown(f"**{cols_map[a.url]}**  \n[{a.title}]({a.url})")
                    if counts:
                        st.markdown("  \n".join(f"{argmod.STANCE_LABELS[s]}: {counts[s]}"
                                                for s in argmod.STANCES if s in counts))
                    else:
                        st.caption("No arguments found in the extracted text.")
                    if per[a.url].truncated:
                        st.caption("Long article: only the first part was analysed.")

            st.markdown("#### Arguments with evidence")
            for g in groups:
                label = f"[{argmod.STANCE_LABELS.get(g.stance, g.stance)}] {g.label} · {len(g.outlets)} article(s)"
                with st.expander(label):
                    for m in g.members:
                        t = ss.texts.get(m.article_url)
                        link = (t.final_url if t is not None and t.final_url else m.article_url)
                        who = (f"attributed to <b>{html.escape(m.attributed_to)}</b>" if m.voice == "attributed" and m.attributed_to
                               else "attributed to an unnamed source" if m.voice == "attributed"
                               else "in the article's own voice")
                        st.markdown(f"<b>{html.escape(cols_map.get(m.article_url, m.outlet))}</b>: "
                                    f"{html.escape(m.claim)}  \n"
                                    f"<small>{who} · [source]({link})</small>", unsafe_allow_html=True)
                        st.markdown("> " + m.evidence.replace("\n", " "))
        elif ok_arts:
            st.info("No arguments were found in the readable articles' text.")

        st.warning(argmod.DISCLAIMER, icon="⚠️")
        export = {
            "generated_at": ar["at"].isoformat(), "topic": ar["topic"], "model": ar["model"],
            "positions_relative_to": ar.get("proposition"),
            "note": argmod.DISCLAIMER.replace("**", ""),
            "articles": [{**a.to_dict(), "publisher_url": getattr(ss.texts.get(a.url), "final_url", None),
                          "analysis_error": per[a.url].error if a.url in per else None,
                          "arguments": [argmod.to_dict(x) for x in per[a.url].arguments] if a.url in per else []}
                         for a in arts],
            "groups": [{"label": g.label, "stance": g.stance, "argument_ids": [m.id for m in g.members]}
                       for g in groups],
        }
        st.download_button("Export arguments (JSON)", json.dumps(export, indent=2, ensure_ascii=False),
                           file_name="arguments.json", mime="application/json")

# ---------------- Tab 3: side-by-side comparison ----------------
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
                fetch_texts(sel)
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
                    st.markdown(f"<b>{html.escape(a.outlet_label)}</b>  \n<small>{a.outlet_domain}</small>",
                                unsafe_allow_html=True)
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

# ---------------- Tab 4: outlets found ----------------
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
