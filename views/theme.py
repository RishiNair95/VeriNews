"""Light / dark switch, shown at the top right of every page.

Streamlit keeps the reader's theme choice in the browser's localStorage, under one key per page path
(`stActiveTheme-<path>-v2`, value "Light" or "Dark"), and reads it when the page loads. There's no
Python API to change it, so the switch writes that key for every page of the app and reloads the page.
This switches the whole app, tables included, which CSS overrides can't do.
Reloading starts a fresh session, so the current comparison selection is cleared.
"""
from __future__ import annotations

import json

import streamlit as st
import streamlit.components.v1 as components

PAGE_PATHS = ["/", "/balanced", "/feed", "/compare", "/labels"]
_KEY_VERSION = 2  # Streamlit 1.68 frontend: CACHED_THEME_VERSION


def _apply(mode: str) -> None:
    paths = json.dumps(PAGE_PATHS)
    components.html(f"""<script>
      const w = window.parent;
      const paths = new Set({paths}.concat([w.location.pathname]));
      for (const p of paths) w.localStorage.setItem(`stActiveTheme-${{p}}-v{_KEY_VERSION}`, JSON.stringify("{mode}"));
      w.location.reload();
    </script>""", height=0)


def theme_switch() -> None:
    current = st.context.theme.type or "light"
    _, right = st.columns([5, 1])
    dark = right.toggle("🌙 Dark", value=current == "dark", key="dark_mode_switch",
                        help="Switch between light and dark mode. The page reloads to apply it.")
    if dark != (current == "dark"):
        _apply("Dark" if dark else "Light")
