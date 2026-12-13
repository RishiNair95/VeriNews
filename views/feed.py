"""News feed: Google News-style headlines, or every article on a topic, grouped into stories."""
from __future__ import annotations

import html

import streamlit as st

from news_compare import stories as storymod
from news_compare.google_news import REGIONS
from news_compare.models import Article, SourceError
from news_compare.pipeline import SearchOptions, SearchResult
from views.common import cached_search, cached_top_stories, init_state, key_for, set_comparison

ss = init_state()
ss.setdefault("feed_q", "")
ss.setdefault("feed_limit", 15)
PAGE = 15
esc = html.escape


def clear_query():
    ss.feed_q = ""


st.title("🗞️ News feed")
st.caption("Top headlines, or every article on a topic, grouped into stories like Google News. "
           "Every item links to its source. Pick a story and press **Compare this story** to see how "
           "the outlets covered it.")

c_q, c_btn, c_clear = st.columns([6, 1, 1], vertical_alignment="bottom")
c_q.text_input("Search a topic", key="feed_q",
               placeholder="e.g. delimitation bill, RBI repo rate. Leave empty for top headlines")
c_btn.button("Search", type="primary", use_container_width=True)  # Enter in the box works too
c_clear.button("Headlines", use_container_width=True, on_click=clear_query,
               help="Back to top headlines")

o1, o2, o3, o4 = st.columns([2, 2, 2, 2])
region = o1.selectbox("Edition", list(REGIONS), index=0, help="Which country's Google News edition.")
order = o2.segmented_control("Order", ["Top", "Newest"], default="Top",
                             help="Top = Google News' own order. Newest = most recent article first.") or "Top"
query = ss.feed_q.strip()
if query:
    days = o3.selectbox("Time", [1, 3, 7, 14, 30, 90], index=2, format_func=lambda d: f"Past {d} day(s)")
    view = o4.segmented_control("Show", ["Stories", "All articles"], default="Stories") or "Stories"
    section = None
else:
    section = st.pills("Section", list(storymod.SECTIONS), default="Top stories",
                       label_visibility="collapsed") or "Top stories"
    days, view = None, "Stories"

# Reset "show more" whenever what's being shown changes.
sig = (query.lower(), region, section, days, view, order)
if ss.get("feed_sig") != sig:
    ss.feed_sig, ss.feed_limit = sig, PAGE

# ---------------- Load ----------------
result: SearchResult | None = None
try:
    with st.spinner("Loading…"):
        if query:
            result = cached_search(query, ("google_news",), days, 100, True, True, region)
            if result.errors:
                raise SourceError(next(iter(result.errors.values())))
            story_list = storymod.cluster_by_headline(result.articles, query)
        else:
            story_list = cached_top_stories(region, section)
except SourceError as e:
    st.error(f"Couldn't load the feed: {e} Try again in a moment.")
    st.stop()
story_list = storymod.sort_stories(story_list, "newest" if order == "Newest" else "top")


# ---------------- Render helpers ----------------
def link(a: Article, cls: str = "") -> str:
    title = esc(a.title or "(no headline)")
    return f"<a class='{cls}' href='{esc(a.url, quote=True)}' target='_blank' rel='noopener'>{title}</a>"


def byline(a: Article) -> str:
    ago = storymod.time_ago(a.time)
    return f"<b>{esc(a.outlet_label)}</b>" + (f" · {ago}" if ago else "")


st.markdown("""<style>
a.nf-lead {font-size:1.12rem; font-weight:600; line-height:1.35; text-decoration:none !important;
           color:#1a1c1f !important}
a.nf-rel {text-decoration:none !important; color:#1a1c1f !important}
a.nf-lead:hover, a.nf-rel:hover {text-decoration:underline !important; color:#1f6feb !important}
.nf-meta {color:#5f6368; font-size:.82rem}
.nf-item {margin:.55rem 0 0 0; padding-left:.7rem; border-left:3px solid #e3e7ee}
</style>""", unsafe_allow_html=True)


def story_result(s: storymod.Story) -> SearchResult:
    """What the Compare page shows for a story picked here."""
    if result is not None:  # topic search: keep the whole search, select the story
        return result
    return SearchResult(
        topic=s.lead.title, articles=list(s.articles), counts={"google_news": len(s.articles)},
        options=SearchOptions(sources=("google_news",), days=1, region=region),
        notes=["These articles are Google News' own grouping for one headline story, not a topic search. "
               "Search the topic above for wider coverage."])


def render_story(s: storymod.Story, i: int) -> None:
    lead, rest = s.lead, s.articles[1:]
    with st.container(border=True):
        parts = [f"<div class='nf-meta'>{byline(lead)}</div>", link(lead, "nf-lead")]
        for a in rest[:3]:
            parts.append(f"<div class='nf-item'><div class='nf-meta'>{byline(a)}</div>{link(a, 'nf-rel')}</div>")
        st.markdown("".join(parts), unsafe_allow_html=True)
        if len(rest) > 3:
            with st.expander(f"Full coverage: {len(s.articles)} articles"):
                st.markdown("".join(f"<div class='nf-item'><div class='nf-meta'>{byline(a)}</div>"
                                    f"{link(a, 'nf-rel')}</div>" for a in rest[3:]), unsafe_allow_html=True)
        how = "grouped by Google News" if s.grouped_by == "google" else "grouped by similar headlines"
        n_out = len(s.outlets)
        c_info, c_cmp = st.columns([3, 1], vertical_alignment="center")
        c_info.caption(f"{len(s.articles)} article(s) · {n_out} outlet(s) · {how}")
        if n_out >= 2 and c_cmp.button("Compare this story", key=f"cmp_{i}_{key_for(lead.url)}",
                                       use_container_width=True):
            set_comparison(s.articles, story_result(s), lead.title)
            st.switch_page("views/compare.py")


# ---------------- Feed ----------------
if query:
    st.markdown(f"#### Coverage of “{esc(query)}”")
    for note in result.notes:
        st.info(note)
    if not result.articles:
        st.warning("No articles found. Try a shorter topic, different wording, a longer time range, "
                   "or another edition.")
        st.stop()
    multi = sum(1 for s in story_list if len(s.outlets) >= 2)
    st.caption(f"{len(result.articles)} article(s) from {len(result.by_outlet)} outlet(s) in "
               f"{len(story_list)} stories ({multi} covered by 2+ outlets). Google News returns at most "
               "100 articles per search. An outlet missing here was **not found in this search**, which "
               "doesn't mean it didn't cover the topic. Stories are grouped by similar headlines, which "
               "can occasionally join or split events.")
else:
    st.caption(f"{section} · {region} edition · {len(story_list)} stories, as listed by Google News.")

if view == "All articles":
    arts = list(result.articles)  # "Top" = Google's relevance order
    if order == "Newest":
        arts.sort(key=lambda a: a.time.timestamp() if a.time else 0, reverse=True)
    shown = arts[:ss.feed_limit * 2]
    st.markdown("".join(f"<div class='nf-item' style='margin-bottom:.6rem'><div class='nf-meta'>{byline(a)}"
                        f"</div>{link(a, 'nf-rel')}</div>" for a in shown), unsafe_allow_html=True)
    more = len(arts) > len(shown)
else:
    if not story_list:
        st.warning("Nothing to show right now.")
    for i, s in enumerate(story_list[:ss.feed_limit]):
        render_story(s, i)
    more = len(story_list) > ss.feed_limit

if more and st.button("Show more"):
    ss.feed_limit += PAGE
    st.rerun()
