"""News feed: Google News-style headlines, or every article on a topic, grouped into stories."""
from __future__ import annotations

import streamlit as st

from news_compare import stories as storymod
from news_compare.models import Article, SourceError
from views import ui
from views.common import (cached_search, domains, edition_name, edition_picker, headline_stories, init_state, remember,
                          story_link_params)

st.set_page_config(page_title="VeriNews · News feed")
ss = init_state()
PAGE = 15
DAYS = {1: "Past day", 3: "Past 3 days", 7: "Past week", 30: "Past month", 90: "Past 3 months"}


def clear_search():
    ss.q = ""


c_title, c_ed = st.columns([4, 1], vertical_alignment="bottom")
with c_title:
    ui.page_header("News feed", kicker="Every article, as Google News lists it",
                   sub="Headlines by section, or every article on a topic grouped into stories. Open a story for "
                       "its coverage by side and the arguments outlets carried.")
region = edition_picker(c_ed, "feed_ed")

c_q, c_go = st.columns([6, 1], vertical_alignment="bottom")
c_q.text_input("Search", key="q", bind="query-params", icon=":material/search:", label_visibility="collapsed",
               placeholder="Search any topic to see every article on it, e.g. delimitation bill")
c_go.button("Search", type="primary", width="stretch", key="feed_go")
query = (ss.get("q") or "").strip()

o1, o2, o3 = st.columns([2, 2, 1], vertical_alignment="center")
order = o1.segmented_control("Order", ["Top", "Newest"], default="Top", key="order", bind="query-params",
                             label_visibility="collapsed",
                             help="Top = Google News' own order. Newest = most recent article first.") or "Top"
section, days, view = None, None, "Stories"
if query:
    view = o2.segmented_control("Show", ["Stories", "All articles"], default="Stories", key="view",
                                bind="query-params", label_visibility="collapsed") or "Stories"
    days = st.segmented_control("Time", list(DAYS), default=7, format_func=DAYS.get, key="days",
                                bind="query-params", label_visibility="collapsed") or 7
    o3.button("Clear search", icon=":material/close:", on_click=clear_search, width="stretch",
              key="feed_clear")
else:
    section = st.pills("Section", list(storymod.SECTIONS), default="Top stories", key="section",
                       bind="query-params", label_visibility="collapsed") or "Top stories"

sig = (query.lower(), region, section, days, view, order)
if ss.get("feed_sig") != sig:
    ss.feed_sig, ss.feed_limit = sig, PAGE

# ---------------- load ----------------
result = None
try:
    if query:
        with st.spinner(f"Searching for “{query}”…"):
            result = cached_search(query, ("google_news",), days, 100, True, True, region)
        if result.errors:
            raise SourceError(next(iter(result.errors.values())))
        story_list = storymod.cluster_by_headline(result.articles, query)
    else:
        with st.spinner("Loading headlines…"):
            story_list, _ = headline_stories(region, section)
except SourceError as e:
    st.error(f"**Couldn't load the feed right now.** {e} This is usually temporary.", icon=":material/cloud_off:")
    if st.button("Try again", icon=":material/refresh:"):
        st.rerun()
    st.stop()
story_list = storymod.sort_stories(story_list, "newest" if order == "Newest" else "top")
remember(story_list, region)
doms = domains()


def item(a: Article, big: bool = False) -> str:
    return ui.article(a, None, doms, big=big)


def render_story(s: storymod.Story, i: int) -> None:
    lead, rest = s.lead, s.articles[1:]
    params = story_link_params(s, region)
    with st.container(border=True, key=f"vnfeed_{i}"):
        st.markdown(ui.source_line(lead, None, doms), unsafe_allow_html=True)
        with st.container(key=f"vnh_f{i}"):
            st.page_link("views/story.py", label=ui.md_label(lead.title), query_params=params)
        if rest:
            st.markdown("".join(f"<div class='vn-rel'>{item(a)}</div>" for a in rest[:3]), unsafe_allow_html=True)
        n_out = len(s.outlets)
        how = "grouped by Google News" if s.grouped_by == "google" else "grouped by similar headlines"
        c_info, c_link = st.columns([3, 2], vertical_alignment="center")
        c_info.markdown(f"<div class='vn-meta'>{ui.n(len(s.articles), 'article')} · {ui.n(n_out, 'outlet')} · {how}</div>",
                        unsafe_allow_html=True)
        with c_link:
            st.page_link("views/story.py", label="Full coverage by side", icon=":material/arrow_forward:",
                         icon_position="right", query_params=params)


if query:
    if not result.articles:
        st.info("No articles found. Try a shorter topic, different wording, a longer time range, or another edition.",
                icon=":material/search_off:")
        st.stop()
    multi = sum(1 for s in story_list if len(s.outlets) >= 2)
    ui.note(f"<b>{len(result.articles)}</b> articles from <b>{len(result.by_outlet)}</b> outlets in "
            f"{len(story_list)} stories ({multi} covered by 2+ outlets). Google News returns at most 100 articles per "
            "search. An outlet missing here was <i>not found in this search</i>. Stories are grouped by similar "
            "headlines, which can occasionally join or split events.")
    for n in result.notes:
        ui.note(ui.esc(n))
else:
    ui.note(f"{section} · {edition_name(region)} · {len(story_list)} stories, as listed by Google News.")
st.write("")

if view == "All articles":
    arts = list(result.articles)
    if order == "Newest":
        arts.sort(key=lambda a: a.time.timestamp() if a.time else 0, reverse=True)
    shown = arts[:ss.feed_limit * 2]
    st.markdown("".join(f"<div class='vn-rel' style='margin-bottom:.4rem'>{item(a)}</div>" for a in shown),
                unsafe_allow_html=True)
    more = len(arts) - len(shown)
else:
    if not story_list:
        st.info("Nothing to show right now.", icon=":material/inbox:")
    for i, s in enumerate(story_list[:ss.feed_limit]):
        render_story(s, i)
    more = len(story_list) - ss.feed_limit

if more > 0 and st.button(f"Show more ({more} more)", width="stretch", key="feed_more"):
    ss.feed_limit += PAGE
    st.rerun()
