"""Compare coverage: search a topic, pick articles about one event, compare them in detail."""
from __future__ import annotations

import html
import json
from datetime import datetime, timezone

import streamlit as st

from news_compare import arguments as argmod
from news_compare import attribution, llm, newsapi
from news_compare.google_news import REGIONS
from news_compare.models import Article
from news_compare.pipeline import SOURCE_LABELS, retrieval_note
from views import ui
from views.analysis import cached_text, fetch_texts, progress_bar, render_unreadable, run_argument_analysis
from views.common import cached_search, init_state, key_for

st.set_page_config(page_title="VeriNews · Compare coverage")
ss = init_state()


def fmt_time(a: Article) -> str:
    if not a.time:
        return "time not provided"
    return f"{a.time.strftime('%Y-%m-%d %H:%M')} UTC ({a.time_kind})"


# ---------------- Header + search (main page, so it's visible on any screen size) ----------------
ui.page_header("Compare coverage", kicker="Workbench",
               sub="Pick articles about one event and compare them in detail: which arguments each outlet "
                   "carried, and their text side by side with quotes highlighted. VeriNews finds and organizes "
                   "the coverage; judging what's emphasized or left out is up to you.")

with st.form("search"):
    c_topic, c_btn = st.columns([5, 1], vertical_alignment="bottom")
    topic = c_topic.text_input("Topic or event", value="",
                               placeholder="e.g. delimitation bill, RBI repo rate, Gaza ceasefire")
    submitted = c_btn.form_submit_button("Search", type="primary", width="stretch")
    with st.expander("Search options"):
        o1, o2 = st.columns(2)
        regions = list(REGIONS)
        region = o1.selectbox("Google News edition", regions, index=regions.index(ss.edition_pref),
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

if ss.selected:
    sbar = st.container(horizontal=True, vertical_alignment="center", gap="small")
    sbar.markdown(f"<div class='vn-meta'><b>Comparison set:</b> {ui.n(len(ss.selected), 'article')} selected</div>",
                  unsafe_allow_html=True)
    if sbar.button("Clear", icon=":material/close:", type="tertiary", key="cmp_clear",
                   help="Untick every selected article."):
        for url in list(ss.selected):
            ss.pop(f"sel_{key_for(url)}", None)
        ss.selected = {}
        ss.args_result = None
        ss.from_feed = None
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
            ss.from_feed = None

res = ss.result
if res is None:
    st.info("Search a topic above, then tick the articles about one event and open **Arguments across "
            "outlets** to see which outlet carried which argument. Or open any story from **Top stories** and "
            "press **Compare in detail**.", icon=":material/lightbulb:")
    st.stop()

# ---------------- Search status ----------------
cols = st.columns(len(res.options.sources) + 1)
for c, src in zip(cols, res.options.sources):
    if src in res.errors:
        c.error(f"**{SOURCE_LABELS[src]}**: {res.errors[src]}")
    else:
        c.metric(SOURCE_LABELS[src], f"{res.counts.get(src, 0)} articles")
cols[-1].metric("Outlets found", len(res.by_outlet))
from_story = ss.get("from_feed")
if from_story:
    st.success(f"**Story loaded:** {html.escape(from_story)}  \n"
               f"{ui.n(len(ss.selected), 'article')} from across the spectrum added to the comparison. They were "
               "grouped automatically, so untick any that aren't about the same event in **Results by outlet**, "
               "then open **Arguments across outlets** or **Side by side**.", icon=":material/check_circle:")
if 0 < len(res.articles) < 10 and not from_story:
    st.caption(f"Only {ui.n(len(res.articles), 'article')} found. For more, try a longer look-back, a shorter or "
               "more common wording of the topic, or untick **Exact phrase**.")
elif not res.articles and not res.errors:
    st.warning("No articles found. Try a shorter topic, different wording, a longer look-back, or another "
               "Google News edition.")
st.caption(f"Search: “{html.escape(res.topic)}” · last {ui.n(res.options.days, 'day')} · retrieved "
           f"{res.retrieved_at.strftime('%Y-%m-%d %H:%M UTC')}")
for note in res.notes:
    st.caption(note)
st.caption("**Retrieval limits.** " + retrieval_note(res.options))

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
        if c1.button(f"Find arguments in {ui.n(len(sel), 'selected article')}", type="primary"):
            update, done = progress_bar()
            ss.args_result = run_argument_analysis(sel, res.topic, client, ss.proposition, progress=update)
            done()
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

        st.markdown(f"**Analysed {len(ok_arts)} of {ui.n(len(arts), 'article')}: {ui.n(n_args, 'argument')} "
                    f"in {ui.n(len(groups), 'group')}.**  \nPositions are relative to: "
                    f"**{html.escape(ar.get('proposition') or ar['topic'])}**"
                    + ("" if ss.proposition else " (detected from the headlines; edit it above and run again "
                                                 "if it's wrong)"), unsafe_allow_html=True)
        if dropped:
            st.caption(f"{ui.n(dropped, 'item')} the model returned {'was' if dropped == 1 else 'were'} discarded because their quoted excerpt "
                       "could not be found in the article text.")
        if ar["group_error"]:
            st.warning(ar["group_error"])
        if bad_arts:
            with st.expander(f"{ui.n(len(bad_arts), 'article')} could not be analysed (left out of the table)",
                             expanded=True):
                def _rerun_with_paste():
                    with st.spinner("Analysing pasted text…"):
                        ss.args_result = run_argument_analysis(arts, ar["topic"], client, ar.get("proposition", ""))
                    st.rerun()
                render_unreadable(bad_arts, per, _rerun_with_paste, "cmp")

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
            st.dataframe(table, width="stretch", hide_index=True)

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
                label = f"[{argmod.STANCE_LABELS.get(g.stance, g.stance)}] {g.label} · {ui.n(len(g.outlets), 'article')}"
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
    st.dataframe(rows, width="stretch", hide_index=True)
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
