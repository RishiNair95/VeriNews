"""VeriNews: Streamlit entry point. Page config, keys, header, navigation and footer.
Pages live in views/, all API and data logic in news_compare/.

Run:  .venv\\Scripts\\streamlit run app.py
"""
from __future__ import annotations

import os
from pathlib import Path

import streamlit as st

ROOT = Path(__file__).resolve().parent
ASSETS = ROOT / "assets"

st.set_page_config(page_title="VeriNews", page_icon=str(ASSETS / "icon.png"), layout="wide")

# Keys and settings come from .streamlit/secrets.toml (git-ignored) or environment variables.
for _k in ("NEWSAPI_KEY", "GEMINI_API_KEY", "GEMINI_MODEL", "VERINEWS_EDITOR"):
    try:
        if _k in st.secrets and not os.environ.get(_k):
            os.environ[_k] = str(st.secrets[_k])
    except Exception:
        pass

from views import ui  # noqa: E402
from views.common import warm_headlines  # noqa: E402
from views.theme import theme_switch  # noqa: E402


@st.cache_resource
def _warm_front_page() -> bool:
    """Load the front page in the background when the server starts, so the first reader doesn't wait."""
    warm_headlines()
    return True


_warm_front_page()
ui.inject_css()
st.logo(str(ASSETS / ("logo-dark.svg" if ui.theme() == "dark" else "logo-light.svg")), size="large")

pages = [
    st.Page("views/home.py", title="Top stories", icon=":material/newspaper:", default=True),
    st.Page("views/feed.py", title="News feed", icon=":material/feed:", url_path="feed"),
    st.Page("views/compare.py", title="Compare", icon=":material/compare_arrows:", url_path="compare"),
    st.Page("views/ratings.py", title="Media ratings", icon=":material/balance:", url_path="ratings"),
    st.Page("views/about.py", title="How it works", icon=":material/info:", url_path="about"),
    st.Page("views/story.py", title="Story", icon=":material/article:", url_path="story", visibility="hidden"),
]
pg = st.navigation(pages, position="top")
theme_switch([p.url_path for p in pages])
try:
    pg.run()
finally:
    ui.footer()
