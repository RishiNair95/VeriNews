"""How it works: what VeriNews does, how, and what it deliberately doesn't do."""
from __future__ import annotations

import streamlit as st

from news_compare.leans import LeanTable
from views import ui

st.set_page_config(page_title="VeriNews · How it works")
n_outlets = len(LeanTable().entries)

ui.page_header("How VeriNews works", kicker="About",
               sub="VeriNews shows how outlets across the political spectrum cover the same story, so you can "
                   "see every side and decide for yourself. Every headline links to the publisher.")

c1, c2, c3 = st.columns(3)
for c, (k, v) in zip([c1, c2, c3], [("Stories", "refreshed every 10 min"), ("Outlets rated", str(n_outlets)),
                                    ("Editions", "India, US, UK, Australia, Canada")]):
    c.markdown(f"<div class='vn-stat'><div class='k'>{k}</div><div class='v' style='font-size:1.15rem'>{v}</div></div>",
               unsafe_allow_html=True)
st.write("")

st.markdown("""
### 1. Finding the stories
Top stories come from **Google News**, which groups each story's coverage from a handful of outlets. VeriNews then
searches the story's headline to find **more outlets covering the same event**, and keeps only articles whose
headlines match it closely. A topic search returns up to 100 recent articles, grouped into stories by similar
headlines. Grouping is automatic, so it can occasionally join two related events or split one.

### 2. Left, Center and Right
Each article goes into a column according to the **outlet's** rating: *Left* and *Lean Left* go under
**From the Left**, *Center* under **From the Center**, *Lean Right* and *Right* under **From the Right**. Outlets
without a rating, such as government bodies, aggregators, specialist sites and outlets whose lean is unclear,
are listed under **Unrated**. Ratings are judged within each outlet's own country. See all of them, with the reason for each, on
**Media ratings**.

A rating describes an outlet's overall editorial lean. It doesn't say any single article is biased, and VeriNews
never scores articles.

### 3. "Not found in this search"
An empty column, or a *No Right found* badge, means no article from an outlet on that side turned up **in this
search**. That's not proof the side ignored the story: Google News returns a sample of coverage, and many outlets
aren't indexed. **Coverage gaps** lists stories like this, so you can look further.

### 4. Arguments across outlets
On any story page, **Find the arguments** reads up to three articles from each side and lists the arguments each
one makes (in favour, against, with conditions, or other concerns), however many positions the coverage really
contains. An AI model (Google Gemini) does the reading, and **every argument comes with an exact sentence from the
article**, which VeriNews checks really appears in the text. Anything it can't find is thrown away. That proves
where an argument came from, **not whether it's true**.

### What VeriNews doesn't do
- It doesn't rank outlets or score how biased an article is.
- It doesn't force a story into two sides: arguments are grouped by however many positions exist.
- It doesn't judge whether claims are true. It shows who said what, with links to check.
- It doesn't track you: no accounts, ads or analytics.
""")

with st.expander("Sources, limits and privacy", icon=":material/policy:"):
    st.markdown(f"""
- **Google News RSS** provides headlines and links. Its terms allow personal, non-commercial use; a commercial launch
  would need a licensed news API. Links open the publisher's site via a Google News redirect.
- **Article text** is fetched only when you ask for the arguments of a story, and only for the few articles
  analysed. About one in five sites blocks automated reading; you can paste the text yourself instead.
- **Google Gemini** receives the text of those articles to find the arguments, and outlet names to suggest
  ratings. Nothing about you is sent.
- **Outlet icons** load from Google's public favicon service, which sees only the outlets' web addresses.
- **Your settings** (light or dark mode) are kept in your own browser.
- **Source code**: [{ui.REPO_URL.removeprefix('https://')}]({ui.REPO_URL}).
""")

st.page_link("views/home.py", label="Back to today's top stories", icon=":material/arrow_back:")
