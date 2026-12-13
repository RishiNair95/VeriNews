"""Balanced news: each story's coverage in From the Left / From the Center / From the Right columns.

Columns come from the reader's outlet lean table (news_compare/leans.py), which describes outlets,
not individual articles. Gemini drafts a label the first time a new outlet shows up. Drafts are
marked as drafts until the reader approves or changes them on the Outlet labels page.
"""
from __future__ import annotations

import html

import streamlit as st

from news_compare import llm
from news_compare import stories as storymod
from news_compare.balance import BalancedStory, balance
from news_compare.google_news import REGIONS
from news_compare.leans import LEAN_LABELS, SIDE_LABELS, SIDES, LeanTable, draft_leans
from news_compare.models import Article, SourceError
from news_compare.pipeline import SearchResult
from views.common import (cached_search, cached_top_stories, expand_stories, init_state, key_for,
                          set_comparison, story_result)

ss = init_state()
ss.setdefault("bal_q", "")
ss.setdefault("bal_limit", 10)
PAGE = 10
esc = html.escape
COLORS = ({"left": "#60a5fa", "center": "#a78bfa", "right": "#f87171", "unrated": "#6b7280"}
          if st.context.theme.type == "dark" else
          {"left": "#2563eb", "center": "#7c3aed", "right": "#dc2626", "unrated": "#9ca3af"})


def clear_query():
    ss.bal_q = ""


st.title("⚖️ Balanced news")
st.caption("Each story's coverage split into **From the Left**, **From the Center** and **From the Right**, "
           "so you can see how each side covers it, and which side isn't covering it. Every headline links "
           "to its source.")

c_q, c_btn, c_clear = st.columns([6, 1, 1], vertical_alignment="bottom")
c_q.text_input("Search a topic", key="bal_q",
               placeholder="e.g. delimitation bill. Leave empty for top headlines")
c_btn.button("Search", type="primary", use_container_width=True, key="bal_search")
c_clear.button("Headlines", use_container_width=True, on_click=clear_query, key="bal_head")

o1, o2, o3 = st.columns([2, 2, 3])
region = o1.selectbox("Edition", list(REGIONS), index=0, key="bal_region")
query = ss.bal_q.strip()
days = o2.selectbox("Time", [1, 3, 7, 14, 30], index=2, format_func=lambda d: f"Past {d} day(s)",
                    key="bal_days", disabled=not query)
show = o3.segmented_control("Show", ["All stories", "All 3 sides", "Missing a side"], default="All stories",
                            key="bal_show",
                            help="Missing a side = stories where one side had no article in this search.") \
    or "All stories"
section = None
if not query:
    section = st.pills("Section", list(storymod.SECTIONS), default="Top stories", key="bal_section",
                       label_visibility="collapsed") or "Top stories"

sig = (query.lower(), region, section, days, show)
if ss.get("bal_sig") != sig:
    ss.bal_sig, ss.bal_limit = sig, PAGE

# ---------------- Load stories ----------------
result: SearchResult | None = None
try:
    with st.spinner("Loading stories and finding coverage from each side…"):
        if query:
            result = cached_search(query, ("google_news",), days, 100, True, True, region)
            if result.errors:
                raise SourceError(next(iter(result.errors.values())))
            story_list = [s for s in storymod.cluster_by_headline(result.articles, query) if len(s.outlets) >= 2]
        else:
            # Google's clusters are ~5 articles; widen the ones on screen with a headline search.
            base = cached_top_stories(region, section)
            n = min(len(base), ss.bal_limit + (PAGE if show != "All stories" else 0))
            story_list = expand_stories(base[:n], region) + base[n:]
except SourceError as e:
    st.error(f"Couldn't load stories: {e} Try again in a moment.")
    st.stop()

# ---------------- Lean labels: draft any new outlets ----------------
table = LeanTable()
on_screen = story_list[:ss.bal_limit + PAGE]
missing = table.missing([a.outlet_label for s in on_screen for a in s.articles])
client = llm.get_client()
if missing and client is not None:
    with st.spinner(f"Drafting lean labels for {len(missing)} new outlet(s) with Gemini…"):
        drafts, err = draft_leans(client, missing)
    for d in drafts:
        table.set(d.name, d.lean, status="draft", reason=d.reason, country=d.country, source=d.source)
    if drafts:
        table.save()
    if err:
        st.warning(f"Some outlets couldn't be labelled right now ({err}). They show as Unrated.")
elif missing:
    st.info(f"{len(missing)} outlet(s) have no lean label, so they show as Unrated. Add a Gemini key to get "
            "draft labels, or label them yourself on **Outlet labels**.")

n_draft = sum(1 for e in table.entries.values() if e.status == "draft" and e.lean != "unknown")
n_you = sum(1 for e in table.entries.values() if e.status == "approved" and e.source == "you")
n_claude = sum(1 for e in table.entries.values() if e.status == "approved" and e.source == "claude-review")
st.info(f"**About the columns.** Left / Center / Right are labels for **outlets**, from your outlet table "
        f"({n_you} set by you, {n_claude} reviewed by Claude for you, {n_draft} AI draft(s) not yet reviewed). They don't rate individual articles. "
        "Left and right are judged within each outlet's own country. Review or change them on "
        "**Outlet labels**. A side with nothing in a story was **not found in this search**, which doesn't "
        "mean no outlet on that side covered it.", icon="ℹ️")

balanced = [balance(s, table) for s in story_list]
if show == "All 3 sides":
    balanced = [b for b in balanced if b.sides_covered == 3]
elif show == "Missing a side":
    balanced = [b for b in balanced if b.sides_covered < 3 and b.sides_covered >= 1
                and len(b.story.articles) >= 3]

# ---------------- Rendering ----------------
st.markdown("""<style>
a.bn-title {font-size:1.25rem; font-weight:700; line-height:1.3; text-decoration:none !important;
            color:inherit !important}
a.bn-title:hover, a.bn-h:hover {text-decoration:underline !important}
a.bn-h {text-decoration:none !important; color:inherit !important; font-weight:600; line-height:1.3}
.bn-meta {opacity:.7; font-size:.8rem}
.bn-side {font-weight:700; font-size:.78rem; letter-spacing:.04em; text-transform:uppercase;
          padding-bottom:.25rem; margin-bottom:.4rem; border-bottom:3px solid}
.bn-chip {display:inline-block; font-size:.7rem; padding:0 .4rem; border-radius:999px; color:#fff;
          margin-left:.25rem; vertical-align:1px}
.bn-chip.draft {opacity:.75; font-style:italic}
.bn-empty {opacity:.5; font-size:.85rem; font-style:italic}
.bn-art {margin-bottom:.7rem}
.bn-bar {display:flex; height:8px; border-radius:4px; overflow:hidden; margin:.35rem 0 .2rem 0;
         background:rgba(128,128,128,.22)}
</style>""", unsafe_allow_html=True)


def chip(a: Article) -> str:
    e = table.get(a.outlet_label)
    if e is None or e.lean == "unknown":
        return f"<span class='bn-chip' style='background:{COLORS['unrated']}'>Unrated</span>"
    side = e.side or "unrated"
    draft = e.status == "draft"
    who = (" (AI draft, not reviewed)" if draft else " (reviewed by Claude for you)"
           if e.source == "claude-review" else " (set by you)" if e.source == "you" else "")
    tip = esc(f"{LEAN_LABELS[e.lean]}{who}. {e.reason}", quote=True)
    return (f"<span class='bn-chip{' draft' if draft else ''}' style='background:{COLORS[side]}' title='{tip}'>"
            f"{LEAN_LABELS[e.lean]}{' · draft' if draft else ''}</span>")


def art_html(a: Article) -> str:
    ago = storymod.time_ago(a.time)
    return (f"<div class='bn-art'><div class='bn-meta'><b>{esc(a.outlet_label)}</b>{chip(a)}"
            f"{' · ' + ago if ago else ''}</div>"
            f"<a class='bn-h' href='{esc(a.url, quote=True)}' target='_blank' rel='noopener'>"
            f"{esc(a.title or '(no headline)')}</a></div>")


def coverage_bar(b: BalancedStory) -> str:
    c = b.counts
    rated = sum(c[s] for s in SIDES)
    segs = "".join(f"<div style='width:{100 * c[s] / rated:.1f}%; background:{COLORS[s]}'></div>"
                   for s in SIDES if rated and c[s])
    text = " · ".join(f"<span style='color:{COLORS[s]}'><b>{c[s]}</b> {s.title()}</span>" for s in SIDES)
    return (f"<div class='bn-bar'>{segs}</div><div class='bn-meta'>Coverage found: {text} · "
            f"<b>{c['unrated']}</b> Unrated</div>")


def render(b: BalancedStory, i: int) -> None:
    s = b.story
    with st.container(border=True):
        lead = s.lead
        st.markdown(f"<a class='bn-title' href='{esc(lead.url, quote=True)}' target='_blank' rel='noopener'>"
                    f"{esc(lead.title)}</a>{coverage_bar(b)}", unsafe_allow_html=True)
        cols = st.columns(3)
        for col, side in zip(cols, SIDES):
            arts = b.by_side[side]
            body = "".join(art_html(a) for a in arts[:2]) if arts else \
                "<div class='bn-empty'>Not found in this search</div>"
            more = f"<div class='bn-meta'>+{len(arts) - 2} more</div>" if len(arts) > 2 else ""
            col.markdown(f"<div class='bn-side' style='color:{COLORS[side]}; border-color:{COLORS[side]}'>"
                         f"{SIDE_LABELS[side]}</div>{body}{more}", unsafe_allow_html=True)
        with st.expander(f"All coverage: {len(s.articles)} article(s) from {len(s.outlets)} outlet(s)"):
            for side in [*SIDES, "unrated"]:
                arts = b.by_side[side]
                if not arts:
                    continue
                label = SIDE_LABELS.get(side, "Unrated outlets")
                st.markdown(f"<div class='bn-side' style='color:{COLORS[side]}; border-color:{COLORS[side]}'>"
                            f"{label} ({len(arts)})</div>" + "".join(art_html(a) for a in arts),
                            unsafe_allow_html=True)
        how = ("grouped by Google News" + (f", plus {s.added} found by searching the headline" if s.added else "")
               if s.grouped_by == "google" else "grouped by similar headlines")
        c_info, c_btn = st.columns([3, 1], vertical_alignment="center")
        c_info.caption(how)
        if c_btn.button("Compare arguments", key=f"bal_cmp_{i}_{key_for(lead.url)}", use_container_width=True,
                        help="Open this story on the Compare page to see which arguments each outlet carried."):
            set_comparison(s.articles, story_result(s, result, region), lead.title)
            st.switch_page("views/compare.py")


if query:
    st.markdown(f"#### Coverage of “{esc(query)}”")
    for note in result.notes:
        st.info(note)
    st.caption(f"{len(result.articles)} article(s) from {len(result.by_outlet)} outlet(s). Only stories covered "
               "by 2+ outlets are shown here; see **News feed** for every article.")
if not balanced:
    st.warning("No stories match. Try **All stories**, another section, or a different topic.")
for i, b in enumerate(balanced[:ss.bal_limit]):
    render(b, i)
if len(balanced) > ss.bal_limit and st.button("Show more stories"):
    ss.bal_limit += PAGE
    st.rerun()
