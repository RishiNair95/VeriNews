"""Light / dark switch, pinned to the top right of the header on every page (CSS in views/ui.py).

Streamlit keeps the reader's theme choice in the browser's localStorage, under one key per page path
(`stActiveTheme-<path>-v2`, value "Light" or "Dark"), read when a page loads. There's no Python API
to change it, so the switch writes that key for every page of the site and reloads the page. This
switches the whole site, tables included, which CSS overrides can't do.
Reloading starts a fresh session, so an in-progress comparison selection is cleared.
"""
from __future__ import annotations

import json

import streamlit as st

_KEY_VERSION = 2  # Streamlit 1.68 frontend: CACHED_THEME_VERSION


def _apply(mode: str, paths: list[str]) -> None:
    # Runs in the page itself (no iframe). Only our own constants go into the script.
    st.html(f"""<script>
      const paths = new Set({json.dumps(paths)}.concat([window.location.pathname]));
      for (const p of paths) window.localStorage.setItem(`stActiveTheme-${{p}}-v{_KEY_VERSION}`, JSON.stringify("{mode}"));
      window.location.reload();
    </script>""", unsafe_allow_javascript=True)


def theme_switch(url_paths: list[str]) -> None:
    """`url_paths`: every page's URL path without the slash ("" for the home page)."""
    current = st.context.theme.type or "light"
    dark = st.toggle(":material/dark_mode: Dark", value=current == "dark", key="theme_toggle")
    if dark != (current == "dark"):
        _apply("Dark" if dark else "Light", sorted({"/" + p.strip("/") for p in url_paths} | {"/"}))
