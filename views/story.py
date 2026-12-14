"""Story page: one story's full coverage by side, and the arguments outlets carried.

Opened from any story card (`/story?id=…&ed=…&t=…`). The id finds the story in the server's
registry; if the server has forgotten it (restart, old link), the headline in `t` is searched again.
"""
from __future__ import annotations

import json

import streamlit as st

from news_compare import arguments as argmod
from news_compare import llm
from news_compare.balance import balance, rebuild_story, sample_plan
from news_compare.google_news import REGIONS
from news_compare.leans import LEAN_LABELS, LeanTable, outlet_key
from views import ui
from views.analysis import fetch_plan, progress_bar, render_unreadable, run_argument_analysis
from views.common import (domains, edition_name, expand_stories, init_state, label_new_outlets, recall, remember,
                          set_comparison, story_result)

st.set_page_config(page_title="VeriNews · Story")
ss = init_state()
ss.setdefault("story_args", {})

qp = st.query_params
sid, title = qp.get("id", ""), (qp.get("t") or "").strip()
region = qp.get("ed") if qp.get("ed") in REGIONS else ss.edition_pref


@st.cache_data(ttl=1800, show_spinner=False)
def _rebuild(title: str, region: str):
    return rebuild_story(title, region)


st.page_link("views/home.py", label="Top stories", icon=":material/arrow_back:")

story = None
hit = recall(sid) if sid else None
if hit:
    story, region = hit
elif title:
    with st.spinner("Finding this story…"):
        story = _rebuild(title, region)
    if story is not None:
        remember([story], region)

if story is None:
    ui.page_header("Story not found", sub="This link points to a story that's no longer in the news we're "
                   "tracking, or the link is incomplete.")
    if title:
        st.page_link("views/home.py", label=f"Search for “{title[:80]}”", icon=":material/search:",
                     query_params={"q": " ".join(title.split()[:8])})
    st.stop()

if story.grouped_by == "google" and story.added == 0:
    with st.spinner("Finding coverage from more outlets…"):
        story = expand_stories([story], region)[0]
    remember([story], region)

table = LeanTable()
doms = domains()
b = balance(story, table)


def rating_label(outlet: str) -> str:
    e = table.get(outlet)
    return LEAN_LABELS[e.lean] if e else "Unrated"

label_new_outlets([a.outlet_label for a in story.articles])
lead = story.lead
st.set_page_config(page_title=f"{lead.title[:70]} · VeriNews")

# ---------------- header ----------------
how = ("Grouped by Google News" + (f", plus {story.added} more found by searching the headline" if story.added else "")
       if story.grouped_by == "google" else "Grouped by similar headlines")
ui.page_header(lead.title, kicker=edition_name(region))
st.markdown(ui.story_meta(b, how), unsafe_allow_html=True)

c_bar, c_share = st.columns([4, 1], vertical_alignment="center")
with c_bar:
    st.markdown(ui.coverage_bar(b) + (f"<div style='margin-top:.35rem'>{ui.gap_badges(b)}</div>" if b.gaps else ""),
                unsafe_allow_html=True)
with c_share:
    st.html(f"""<button id="vn-copy" style="width:100%;padding:.45rem .6rem;border-radius:.5rem;cursor:pointer;
      border:1px solid {ui.palette()['border']};background:transparent;color:inherit;font:inherit;font-size:.85rem">
      🔗 Copy link</button>
      <script>
        const b = document.getElementById("vn-copy");
        b.onclick = async () => {{
          try {{ await navigator.clipboard.writeText(window.location.href); b.textContent = "✓ Link copied"; }}
          catch (e) {{ b.textContent = "Copy the address bar"; }}
          setTimeout(() => b.textContent = "🔗 Copy link", 2500);
        }};
      </script>""", unsafe_allow_javascript=True)

if b.gaps:
    ui.note("No article from " + " or ".join(f"<b>{ui.SIDE_SHORT[s].lower()}</b>-rated outlets" for s in b.gaps)
            + " was found in this search. That doesn't mean none covered it: Google News returns a sample of "
              "coverage, and many outlets aren't indexed.")

tab_cov, tab_args = st.tabs([f"Coverage by side · {len(story.articles)}", "Arguments across outlets"])

# ---------------- coverage ----------------
with tab_cov:
    st.markdown(ui.side_columns(b, table, doms, per_side=0, fold=6), unsafe_allow_html=True)
    if b.by_side["unrated"]:
        st.markdown("<div style='height:.6rem'></div>"
                    + ui.side_columns(b, table, doms, per_side=0, sides=["unrated"], fold=6), unsafe_allow_html=True)
    ui.note("Each headline links to the publisher through Google News. Ratings describe the outlet, not the "
            "article: hover a label to see why it was given and whether it was reviewed.")

# ---------------- arguments ----------------
STANCE_ORDER = argmod.STANCES
plan = sample_plan(b)
first_pick = [a for cands, n in plan for a in cands[:n]]

with tab_args:
    st.markdown("VeriNews reads a cross-section of this story, **up to 3 articles from each side** (one per outlet), "
                "and lists the arguments each one makes, for and against, with the **exact sentence it came from**. "
                "AI can miss or misread arguments, so every quote links back to its article.")
    ar = ss.story_args.get(story.id)
    in_story = {a.url: a for a in story.articles}
    sample = [in_story[u] for u in ar["urls"] if u in in_story] if ar else first_pick
    st.markdown(("**Articles read:** " if ar else "**Articles to read** (a blocked site is swapped for another "
                                                  "outlet from the same side): ") + " ".join(
        f"<span style='white-space:nowrap'>{ui.avatar(a.outlet_label, a.outlet_domain or doms.get(outlet_key(a.outlet_label), ''))}"
        f" {ui.esc(a.outlet_label)} {ui.chip(table.get(a.outlet_label))}</span>&nbsp;" for a in sample),
        unsafe_allow_html=True)
    client = llm.get_client()
    if len(first_pick) < 2:
        st.info("This story has too few articles to compare arguments.", icon=":material/info:")
    elif client is None:
        st.info("Argument analysis needs a Gemini API key on the server (see the README).", icon=":material/key:")
    else:
        prop = st.text_input("For or against what? (optional)", key=f"prop_{story.id}",
                             placeholder="Leave empty to detect it from the headlines, e.g. “the Delimitation Bill”",
                             help="Positions (in favour / against) are relative to this.")
        a1, a2 = st.columns([2, 3], vertical_alignment="center")
        go = a1.button("Find the arguments" if ar is None else "Analyse again", type="primary",
                       icon=":material/forum:", width="stretch", key=f"go_{story.id}")
        a2.caption(f"Takes about 20–40 seconds. Article text is sent to Google's Gemini API (`{client.model}`); "
                   "results are cached.")
        if go:
            update, done = progress_bar()
            chosen = fetch_plan(plan, update)
            ss.story_args[story.id] = run_argument_analysis(chosen, lead.title, client, prop, progress=update,
                                                            prefetched=True)
            done()
            st.rerun()

    if ar is not None:
        per = ar["per_article"]
        arts = [a for a in sample if a.url in per]
        ok = [a for a in arts if not per[a.url].error]
        bad = [a for a in arts if per[a.url].error]
        groups: list[argmod.ArgumentGroup] = ar["groups"]
        by_url = {a.url: a for a in arts}
        st.markdown(f"#### {sum(len(g.members) for g in groups)} arguments from {len(ok)} of {len(arts)} articles")
        st.caption(f"Positions are relative to: **{ar.get('proposition') or ar['topic']}**. "
                   "Grouped by position, not ranked. An outlet missing from an argument means it wasn't found in "
                   "that article's text, not that the outlet disagrees.")
        if ar["group_error"]:
            st.warning(ar["group_error"])
        if not groups and ok:
            st.info("No arguments were found in the readable articles. They may only report events.")
        for stance in STANCE_ORDER:
            gs = [g for g in groups if g.stance == stance]
            if not gs:
                continue
            st.markdown(f"<div class='vn-sideh unrated' style='margin-top:1rem'>{argmod.STANCE_LABELS[stance]} "
                        f"<span class='n'>· {len(gs)}</span></div>", unsafe_allow_html=True)
            for g in gs:
                outlets = []
                for url in dict.fromkeys(m.article_url for m in g.members):
                    a = by_url.get(url)
                    if a is not None:
                        outlets.append(f"<span style='white-space:nowrap'>{ui.esc(a.outlet_label)} "
                                       f"{ui.chip(table.get(a.outlet_label))}</span>")
                with st.container(border=True):
                    st.markdown(f"<div style='font-weight:650;font-size:1.02rem;line-height:1.35'>{ui.esc(g.label)}</div>"
                                f"<div class='vn-meta' style='margin-top:.3rem'>Found in: {' · '.join(outlets)}</div>",
                                unsafe_allow_html=True)
                    with st.expander(f"Show the quote{'s' if len(g.members) > 1 else ''} ({len(g.members)})"):
                        for m in g.members:
                            a = by_url.get(m.article_url)
                            who = (f"attributed to {m.attributed_to}" if m.voice == "attributed" and m.attributed_to
                                   else "attributed to an unnamed source" if m.voice == "attributed"
                                   else "in the article's own voice")
                            st.markdown(f"<div class='vn-meta'><b>{ui.esc(a.outlet_label if a else m.outlet)}</b> · "
                                        f"{ui.esc(who)} · <a href='{ui.esc(m.article_url, quote=True)}' target='_blank' "
                                        f"rel='noopener'>open article</a></div>", unsafe_allow_html=True)
                            st.markdown("> " + m.evidence.replace("\n", " "))
        if bad:
            with st.expander(f"{ui.n(len(bad), 'article')} couldn't be read automatically"):
                def _again():
                    with st.spinner("Analysing pasted text…"):
                        ss.story_args[story.id] = run_argument_analysis(sample, lead.title, client,
                                                                        ar.get("proposition", ""))
                    st.rerun()
                render_unreadable(bad, per, _again, f"st_{story.id}")
        st.caption(argmod.DISCLAIMER.replace("**", ""))
        export = {"story": lead.title, "generated_at": ar["at"].isoformat(), "model": ar["model"],
                  "positions_relative_to": ar.get("proposition"),
                  "articles": [{"outlet": a.outlet_label, "url": a.url, "title": a.title,
                                "outlet_rating": rating_label(a.outlet_label), "error": per[a.url].error}
                               for a in arts],
                  "arguments": [{"position": argmod.STANCE_LABELS.get(g.stance, g.stance), "label": g.label,
                                 "quotes": [{"outlet": m.outlet, "url": m.article_url, "claim": m.claim,
                                             "evidence": m.evidence, "attributed_to": m.attributed_to}
                                            for m in g.members]} for g in groups]}
        st.download_button("Download the arguments (JSON)", json.dumps(export, indent=2, ensure_ascii=False),
                           file_name="arguments.json", mime="application/json", icon=":material/download:")

    st.divider()
    st.markdown("**Want to choose the articles yourself, or read them side by side with quotes highlighted?**")
    if st.button("Compare in detail", icon=":material/compare_arrows:", key=f"cmp_{story.id}"):
        set_comparison(sample or story.articles, story_result(story, None, region), lead.title)
        st.switch_page("views/compare.py")

st.write("")
ui.note(f"Lead article: <a href='{ui.esc(lead.url, quote=True)}' target='_blank' rel='noopener'>"
        f"{ui.esc(lead.outlet_label)}: {ui.esc(lead.title)}</a> · "
        "<a href='/ratings' target='_self'>How each outlet is rated</a>")
