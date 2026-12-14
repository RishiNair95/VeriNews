"""Top stories (home page): the day's news, each story's coverage split into Left / Center / Right.

Columns come from the outlet ratings table (news_compare/leans.py), which describes outlets, not
articles. Headline stories are Google News' own clusters, widened with a search on each headline;
topic searches are grouped into stories by similar headlines. An empty column means "not found in
this search", never "didn't cover it".
"""
from __future__ import annotations

import streamlit as st

from news_compare import stories as storymod
from news_compare.balance import BalancedStory, balance
from news_compare.leans import LeanTable
from news_compare.models import SourceError
from views import ui
from views.common import (EXPAND_FIRST, cached_search, domains, edition_name, edition_picker, expand_stories, headline_error,
                          headline_stories, init_state, label_new_outlets, refresh_headlines, remember,
                          story_link_params)

st.set_page_config(page_title="VeriNews · Top stories")
ss = init_state()
PAGE = 12
SHOW = ["All stories", "Coverage gaps", "All 3 sides"]
DAYS = {1: "Past day", 3: "Past 3 days", 7: "Past week", 30: "Past month"}


def clear_search():
    ss.q = ""


# ---------------- header: title, edition, search ----------------
c_title, c_ed = st.columns([4, 1], vertical_alignment="bottom")
with c_title:
    ui.page_header("Top stories", kicker=ui.today_str())
region = edition_picker(c_ed, "home_ed")

c_q, c_go = st.columns([6, 1], vertical_alignment="bottom")
c_q.text_input("Search", key="q", bind="query-params", icon=":material/search:", label_visibility="collapsed",
               placeholder="Search any topic: delimitation bill, RBI repo rate, Gaza ceasefire…")
c_go.button("Search", type="primary", width="stretch", key="home_go")
query = (ss.get("q") or "").strip()

section = "Top stories"
days = 7
if query:
    r1, r2 = st.columns([3, 2], vertical_alignment="center")
    r1.markdown(f"<div class='vn-h1' role='heading' aria-level='2' style='font-size:1.6rem'>"
                f"Results for “{ui.esc(query)}”</div>",
                unsafe_allow_html=True)
    with r2:
        d1, d2 = st.columns([3, 2], vertical_alignment="center")
        days = d1.segmented_control("Time", list(DAYS), default=7, format_func=DAYS.get, key="days",
                                    bind="query-params", label_visibility="collapsed") or 7
        d2.button("Clear search", icon=":material/close:", on_click=clear_search, width="stretch",
                  key="home_clear")
else:
    section = st.pills("Section", list(storymod.SECTIONS), default="Top stories", key="section",
                       bind="query-params", label_visibility="collapsed") or "Top stories"

bar = st.container(horizontal=True, vertical_alignment="center", key="home_bar", gap="small")
show = bar.segmented_control(
    "Show", SHOW, default="All stories", key="show", bind="query-params", label_visibility="collapsed",
    help="Coverage gaps: stories where no article from at least one side was found in this search.") or "All stories"

sig = (query.lower(), region, section, days, show)
if ss.get("home_sig") != sig:
    ss.home_sig, ss.home_limit = sig, PAGE

# ---------------- load ----------------
result, entry = None, None
try:
    if query:
        with st.spinner(f"Searching for “{query}”…"):
            result = cached_search(query, ("google_news",), days, 100, True, True, region)
        if result.errors:
            raise SourceError(next(iter(result.errors.values())))
        story_list = [s for s in storymod.cluster_by_headline(result.articles, query) if len(s.outlets) >= 2]
    else:
        with st.spinner("Loading today's top stories and finding coverage from each side…"):
            story_list, entry = headline_stories(region, section)
        need = ss.home_limit + (PAGE if show != "All stories" else 0)
        if need > EXPAND_FIRST and len(story_list) > EXPAND_FIRST:
            with st.spinner("Finding coverage for more stories…"):
                story_list = (story_list[:EXPAND_FIRST] + expand_stories(story_list[EXPAND_FIRST:need], region)
                              + story_list[need:])
except SourceError as e:
    st.error(f"**Couldn't load the news right now.** {e} This is usually temporary.", icon=":material/cloud_off:")
    if st.button("Try again", icon=":material/refresh:"):
        st.rerun()
    st.stop()

remember(story_list, region)
table = LeanTable()
busy = label_new_outlets([a.outlet_label for s in story_list[:ss.home_limit + PAGE] for a in s.articles])
balanced: list[BalancedStory] = [balance(s, table) for s in story_list]
if show == "Coverage gaps":
    balanced = [b for b in balanced if b.gaps]
elif show == "All 3 sides":
    balanced = [b for b in balanced if b.sides_covered == 3]

if entry is not None:
    bar.space("stretch")
    stale = headline_error(region, section) and entry.age_s() > 1800
    bar.markdown(f"<div class='vn-meta'>Updated {ui.ago(entry.fetched_at)}"
                 f"{' · refreshing…' if entry.refreshing else ''}"
                 f"{' · couldn’t reach Google News lately' if stale else ''}</div>", unsafe_allow_html=True)
    if bar.button("", icon=":material/refresh:", type="tertiary", key="home_refresh",
                  help="Fetch the latest headlines now."):
        refresh_headlines(region, section)
        st.rerun()

ui.note("Columns group outlets by their overall lean in their own country, not the article's "
        "(* = AI suggestion, not yet reviewed). Empty means <i>not found in this search</i>. "
        "<a href='/about' target='_self'>How it works</a>"
        + (f" · rating {ui.n(busy, 'new outlet')} in the background" if busy else ""))
st.write("")

# ---------------- cards ----------------
doms = domains()


def card(b: BalancedStory, i: int, hero: bool) -> None:
    s = b.story
    params = story_link_params(s, region)
    with st.container(border=True, key=f"vncard_{i}"):
        st.markdown(ui.story_meta(b, ui.gap_badges(b).strip()), unsafe_allow_html=True)
        with st.container(key=f"{'vnhero' if hero else 'vnh'}_{i}"):
            st.page_link("views/story.py", label=ui.md_label(s.lead.title), query_params=params)
        st.markdown(ui.coverage_bar(b) + ui.side_columns(b, table, doms, per_side=3 if hero else 2, big=hero),
                    unsafe_allow_html=True)
        st.page_link("views/story.py", label=f"Full coverage and arguments · {len(s.articles)} articles",
                     icon=":material/arrow_forward:", icon_position="right", query_params=params)


if query:
    n_out = len(result.by_outlet)
    ui.note(f"{len(result.articles)} articles from {n_out} outlets in the {DAYS.get(days, '').lower()} "
            f"({edition_name(region)}), grouped into stories by similar headlines. Showing the {len(story_list)} "
            "stories covered by 2+ outlets. Google News returns at most 100 articles per search.")
    for n in result.notes:
        ui.note(ui.esc(n))
    st.page_link("views/feed.py", label="See every article on this topic in the News feed",
                 icon=":material/arrow_forward:", icon_position="right", query_params={"q": query})

if not balanced:
    if show != "All stories":
        st.info(f"No stories match **{show}** right now. Try **All stories**.", icon=":material/filter_alt_off:")
    elif query:
        st.info("No story about this topic was covered by two or more outlets in this time window. Try a shorter "
                "or more common wording, a longer time range, or another edition.", icon=":material/search_off:")
    else:
        st.info("No stories to show right now. Try another section or edition.", icon=":material/inbox:")

for i, b in enumerate(balanced[:ss.home_limit]):
    card(b, i, hero=(i == 0 and not query and show == "All stories"))

if len(balanced) > ss.home_limit:
    if st.button(f"Show more stories ({len(balanced) - ss.home_limit} more)", width="stretch",
                 key="home_more"):
        ss.home_limit += PAGE
        st.rerun()
