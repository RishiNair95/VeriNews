"""Streamlit entry point: page config, keys, and navigation. Pages live in views/,
all API and data logic in news_compare/.

Run:  .venv\\Scripts\\streamlit run app.py
"""
from __future__ import annotations

import os

import streamlit as st

st.set_page_config(page_title="News Compare", page_icon="📰", layout="wide")

# Keys come from .streamlit/secrets.toml (git-ignored) or environment variables.
for _k in ("NEWSAPI_KEY", "GEMINI_API_KEY", "GEMINI_MODEL"):
    try:
        if _k in st.secrets and not os.environ.get(_k):
            os.environ[_k] = str(st.secrets[_k])
    except Exception:
        pass

from views.theme import theme_switch  # noqa: E402

theme_switch()

pg = st.navigation([
    st.Page("views/balanced.py", title="Balanced news", icon="⚖️", default=True),
    st.Page("views/feed.py", title="News feed", icon="🗞️"),
    st.Page("views/compare.py", title="Compare coverage", icon="🔍"),
    st.Page("views/labels.py", title="Outlet labels", icon="🏷️"),
], position="top")
pg.run()
