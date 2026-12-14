"""VeriNews look and feel: colours, CSS, and the HTML pieces every page shares.

Everything here returns HTML strings (rendered with st.markdown(..., unsafe_allow_html=True)) or
injects CSS. All text that comes from feeds is escaped. Colours for Left / Center / Right have a
light and a dark version, both readable on their background (text >= 4.5:1).
"""
from __future__ import annotations

import html
import re
from datetime import datetime, timezone
from urllib.parse import quote

import streamlit as st

from news_compare import stories as storymod
from news_compare.balance import BalancedStory, distinct_outlets
from news_compare.leans import LEAN_LABELS, SIDE_LABELS, SIDES, LeanEntry, LeanTable, outlet_key
from news_compare.models import Article

esc = html.escape
BRAND = "VeriNews"
TAGLINE = "See every side of the story"
REPO_URL = "https://github.com/RishiNair95/VeriNews"

SIDE_SHORT = {"left": "Left", "center": "Center", "right": "Right", "unrated": "Unrated"}

_PALETTE = {
    "light": {
        "text": {"left": "#1d4ed8", "center": "#6d28d9", "right": "#b91c1c", "unrated": "#4b5563"},
        "bar": {"left": "#3b82f6", "center": "#8b5cf6", "right": "#ef4444", "unrated": "#9ca3af"},
        "muted": "rgba(31,35,41,.64)", "faint": "rgba(31,35,41,.45)", "border": "rgba(31,35,41,.12)",
        "track": "rgba(31,35,41,.08)", "surface": "#f7f7f5", "chip_alpha": ".09", "chip_border": ".32",
        "accent": "#0f7a64",
    },
    "dark": {
        "text": {"left": "#93c5fd", "center": "#c4b5fd", "right": "#fca5a5", "unrated": "#c0c4cc"},
        "bar": {"left": "#60a5fa", "center": "#a78bfa", "right": "#f87171", "unrated": "#6b7280"},
        "muted": "rgba(236,236,232,.66)", "faint": "rgba(236,236,232,.45)", "border": "rgba(236,236,232,.13)",
        "track": "rgba(236,236,232,.10)", "surface": "#1c1e22", "chip_alpha": ".16", "chip_border": ".42",
        "accent": "#4fc3a1",
    },
}


def theme() -> str:
    return "dark" if st.context.theme.type == "dark" else "light"


def palette() -> dict:
    return _PALETTE[theme()]


def _rgba(hex_color: str, alpha: str) -> str:
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    return f"rgba({r},{g},{b},{alpha})"


def inject_css() -> None:
    p = palette()
    side_vars = "".join(
        f"--vn-{s}:{p['text'][s]};--vn-{s}-bar:{p['bar'][s]};"
        f"--vn-{s}-bg:{_rgba(p['bar'][s], p['chip_alpha'])};--vn-{s}-bd:{_rgba(p['bar'][s], p['chip_border'])};"
        for s in [*SIDES, "unrated"])
    st.markdown(f"""<style>
:root {{{side_vars}--vn-muted:{p['muted']};--vn-faint:{p['faint']};--vn-border:{p['border']};
  --vn-track:{p['track']};--vn-surface:{p['surface']};--vn-accent:{p['accent']};
  --vn-serif:"Source Serif",Georgia,"Times New Roman",serif;}}
/* ---------- page frame ---------- */
[data-testid="stMainBlockContainer"] {{max-width:1180px; padding-left:1.4rem; padding-right:1.4rem}}
[data-testid="stHeader"] {{border-bottom:1px solid var(--vn-border)}}
[data-testid="stStatusWidget"], [data-testid="stDecoration"] {{display:none !important}}
.st-key-theme_toggle {{position:fixed !important; top:18px; right:1.1rem; z-index:1000001; width:auto !important}}
.st-key-theme_toggle label p {{font-size:.85rem}}
h1, h2, h3 {{letter-spacing:-.01em}}
/* ---------- type ---------- */
.vn-kicker {{font-size:.74rem; font-weight:700; letter-spacing:.08em; text-transform:uppercase; color:var(--vn-muted)}}
.vn-h1 {{font-family:var(--vn-serif); font-size:2.3rem; font-weight:700; line-height:1.15; margin:.1rem 0 .25rem 0}}
.vn-sub {{color:var(--vn-muted); font-size:.98rem; margin:0 0 .4rem 0; max-width:46rem}}
.vn-meta {{font-size:.78rem; color:var(--vn-muted)}}
.vn-meta b {{font-weight:600}}
.vn-dot {{opacity:.5; margin:0 .3rem}}
/* ---------- headline links (st.page_link inside a keyed container) ---------- */
[class*="st-key-vnh_"], [class*="st-key-vnhero_"] {{width:100%}}
[class*="st-key-vnh_"] .stElementContainer, [class*="st-key-vnhero_"] .stElementContainer {{width:100% !important}}
[class*="st-key-vnh_"] a, [class*="st-key-vnhero_"] a {{padding:0 !important; background:transparent !important;
  min-height:0 !important; border:none !important; display:block !important; border-radius:0 !important;
  color:inherit !important}}
[class*="st-key-vnh_"] a p, [class*="st-key-vnh_"] a span, [class*="st-key-vnhero_"] a p, [class*="st-key-vnhero_"] a span {{
  font-family:var(--vn-serif) !important; font-weight:700 !important; line-height:1.24 !important;
  color:inherit !important; white-space:normal !important; text-align:left !important}}
[class*="st-key-vnh_"] a p, [class*="st-key-vnh_"] a span {{font-size:1.38rem !important}}
[class*="st-key-vnhero_"] a p, [class*="st-key-vnhero_"] a span {{font-size:1.95rem !important}}
[class*="st-key-vnh_"] a:hover p, [class*="st-key-vnhero_"] a:hover p {{text-decoration:underline; text-underline-offset:3px}}
/* ---------- coverage bar ---------- */
.vn-bar {{display:flex; height:7px; border-radius:4px; overflow:hidden; background:var(--vn-track); margin:.45rem 0 .3rem 0}}
.vn-bar > div {{height:100%}}
.vn-bar .left {{background:var(--vn-left-bar)}} .vn-bar .center {{background:var(--vn-center-bar)}}
.vn-bar .right {{background:var(--vn-right-bar)}}
.vn-legend {{font-size:.8rem; color:var(--vn-muted); display:flex; flex-wrap:wrap; gap:.15rem .9rem}}
.vn-legend b {{font-weight:700}}
.vn-legend .left b {{color:var(--vn-left)}} .vn-legend .center b {{color:var(--vn-center)}}
.vn-legend .right b {{color:var(--vn-right)}}
/* ---------- chips & badges ---------- */
.vn-chip {{display:inline-block; font-size:.68rem; font-weight:600; line-height:1.45; padding:0 .42rem;
  border-radius:999px; border:1px solid; white-space:nowrap; vertical-align:1px}}
.vn-chip.left {{color:var(--vn-left); background:var(--vn-left-bg); border-color:var(--vn-left-bd)}}
.vn-chip.center {{color:var(--vn-center); background:var(--vn-center-bg); border-color:var(--vn-center-bd)}}
.vn-chip.right {{color:var(--vn-right); background:var(--vn-right-bg); border-color:var(--vn-right-bd)}}
.vn-chip.unrated {{color:var(--vn-unrated); background:var(--vn-unrated-bg); border-color:var(--vn-unrated-bd)}}
.vn-chip.draft {{border-style:dashed}}
.vn-badge {{display:inline-block; font-size:.72rem; font-weight:600; padding:.05rem .5rem; border-radius:6px;
  border:1px solid var(--vn-border); color:var(--vn-muted); white-space:nowrap}}
.vn-badge.gap {{color:var(--vn-unrated)}}
.vn-badge.gap.left {{color:var(--vn-left); border-color:var(--vn-left-bd); background:var(--vn-left-bg)}}
.vn-badge.gap.center {{color:var(--vn-center); border-color:var(--vn-center-bd); background:var(--vn-center-bg)}}
.vn-badge.gap.right {{color:var(--vn-right); border-color:var(--vn-right-bd); background:var(--vn-right-bg)}}
/* ---------- articles ---------- */
.vn-cols {{display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:1.2rem; margin-top:.7rem}}
.vn-cols.two {{grid-template-columns:repeat(2,minmax(0,1fr))}}
.vn-sideh {{font-size:.72rem; font-weight:700; letter-spacing:.07em; text-transform:uppercase;
  border-bottom:2px solid; padding-bottom:.3rem; margin-bottom:.6rem}}
.vn-sideh.left {{color:var(--vn-left); border-color:var(--vn-left-bar)}}
.vn-sideh.center {{color:var(--vn-center); border-color:var(--vn-center-bar)}}
.vn-sideh.right {{color:var(--vn-right); border-color:var(--vn-right-bar)}}
.vn-sideh.unrated {{color:var(--vn-unrated); border-color:var(--vn-unrated-bar)}}
.vn-sideh .n {{opacity:.75; font-weight:600}}
.vn-art {{margin:0 0 .85rem 0}}
.vn-src {{display:flex; align-items:center; flex-wrap:wrap; gap:.3rem; font-size:.76rem; color:var(--vn-muted);
  margin-bottom:.12rem}}
.vn-src .o {{font-weight:600; color:inherit}}
a.vn-a {{color:inherit !important; text-decoration:none !important; font-weight:600; font-size:.95rem;
  line-height:1.36; display:inline}}
a.vn-a:hover {{text-decoration:underline !important; text-underline-offset:2px}}
a.vn-a.lg {{font-size:1.05rem}}
.vn-empty {{font-size:.85rem; color:var(--vn-faint); font-style:italic; padding:.1rem 0 .6rem 0}}
.vn-more {{font-size:.8rem; color:var(--vn-muted); font-weight:600}}
details.vn-fold > summary {{font-size:.85rem; font-weight:600; color:var(--vn-accent); cursor:pointer;
  list-style:none; padding:.2rem 0 .7rem 0}}
details.vn-fold > summary::-webkit-details-marker {{display:none}}
details.vn-fold > summary::after {{content:" ▾"}}
details.vn-fold[open] > summary {{display:none}}
.vn-av {{position:relative; display:inline-flex; align-items:center; justify-content:center; width:16px;
  height:16px; border-radius:4px; font-size:.6rem; font-weight:700; color:#fff; flex:none; overflow:hidden}}
.vn-av i {{position:absolute; inset:0; background-size:cover; background-position:center; background-color:#fff}}
/* ---------- feed list (no sides) ---------- */
.vn-rel {{border-left:3px solid var(--vn-border); padding-left:.75rem; margin:.55rem 0 0 0}}
/* ---------- misc ---------- */
.vn-note {{font-size:.86rem; color:var(--vn-muted); border-left:3px solid var(--vn-border); padding:.1rem 0 .1rem .75rem}}
.vn-footer {{margin-top:3rem; padding-top:1.2rem; border-top:1px solid var(--vn-border); font-size:.82rem;
  color:var(--vn-muted); line-height:1.6}}
.vn-footer a {{color:inherit !important}}
.vn-footer .brand {{font-family:var(--vn-serif); font-weight:700; font-size:1.05rem; color:inherit}}
.vn-stat {{border:1px solid var(--vn-border); border-radius:.6rem; padding:.7rem .9rem; height:100%}}
.vn-stat .k {{font-size:.74rem; color:var(--vn-muted); text-transform:uppercase; letter-spacing:.06em; font-weight:700}}
.vn-stat .v {{font-family:var(--vn-serif); font-size:1.6rem; font-weight:700; line-height:1.2}}
@media (max-width: 720px) {{
  .st-key-home_go, .st-key-feed_go {{display:none !important}}
  .st-key-section, .st-key-section [data-testid="stButtonGroup"] {{max-width:100% !important; width:100% !important}}
  .st-key-section [role="radiogroup"] {{flex-wrap:nowrap !important; overflow-x:auto; scrollbar-width:none;
    -webkit-overflow-scrolling:touch; padding-bottom:2px}}
  .st-key-section [role="radiogroup"]::-webkit-scrollbar {{display:none}}
  .st-key-section [role="radiogroup"] button {{flex:none}}
  .vn-cols, .vn-cols.two {{grid-template-columns:1fr; gap:.6rem}}
  .vn-h1 {{font-size:1.75rem}}
  [class*="st-key-vnh_"] a p, [class*="st-key-vnh_"] a span {{font-size:1.18rem !important}}
  [class*="st-key-vnhero_"] a p, [class*="st-key-vnhero_"] a span {{font-size:1.45rem !important}}
  [data-testid="stMainBlockContainer"] {{padding-left:.9rem; padding-right:.9rem}}
  .st-key-theme_toggle {{top:18px; right:.8rem}}
}}
</style>""", unsafe_allow_html=True)


# ---------------- small pieces ----------------
def md_label(text: str) -> str:
    """Escape Markdown so a headline can be a page_link label as-is."""
    return re.sub(r"([\\`*_{}\[\]()#+\-.!|>~<])", r"\\\1", (text or "").strip()) or "(no headline)"


def ago(t: datetime | None) -> str:
    return storymod.time_ago(t)


def n(count: int, word: str, plural: str | None = None) -> str:
    """'1 article', '3 articles'."""
    return f"{count:,} {word if count == 1 else (plural or word + 's')}"


def today_str() -> str:
    return datetime.now(timezone.utc).strftime("%A, %d %B %Y")


def entry_status(e: LeanEntry | None) -> str:
    if e is None or e.lean == "unknown":
        return "Unrated: no rating for this outlet."
    who = {"you": "set by the editor", "claude-review": "reviewed by Claude for the editor"}.get(e.source, "")
    if e.status == "draft":
        who = "AI suggestion (Gemini), not reviewed yet"
    return f"{LEAN_LABELS[e.lean]}: {who}. {e.reason}".strip()


def chip(e: LeanEntry | None) -> str:
    if e is None or e.lean == "unknown":
        return f"<span class='vn-chip unrated' title='{esc(entry_status(e), quote=True)}'>Unrated</span>"
    draft = " draft" if e.status == "draft" else ""
    label = LEAN_LABELS[e.lean] + ("*" if draft else "")
    return f"<span class='vn-chip {e.side}{draft}' title='{esc(entry_status(e), quote=True)}'>{label}</span>"


_AV_COLORS = ["#0f766e", "#7c3aed", "#b45309", "#be123c", "#1d4ed8", "#4d7c0f", "#a21caf", "#0e7490"]


def avatar(name: str, domain: str = "") -> str:
    """Outlet icon: the site's favicon if we know its domain, over a coloured initial."""
    n = (name or "?").strip()
    initial = esc(next((ch for ch in n if ch.isalnum()), "?").upper())
    color = _AV_COLORS[sum(map(ord, n.lower())) % len(_AV_COLORS)]
    img = (f"<i style=\"background-image:url('https://www.google.com/s2/favicons?domain={quote(domain)}&sz=64')\"></i>"
           if domain else "")
    return f"<span class='vn-av' style='background:{color}' aria-hidden='true'>{initial}{img}</span>"


def source_line(a: Article, table: LeanTable | None, domains: dict[str, str], show_time: bool = True) -> str:
    name = a.outlet_label
    dom = a.outlet_domain or domains.get(outlet_key(name), "")
    parts = [avatar(name, dom), f"<span class='o'>{esc(name)}</span>"]
    if table is not None:
        parts.append(chip(table.get(name)))
    t = ago(a.time) if show_time else ""
    if t:
        parts.append(f"<span>· {esc(t)}</span>")
    return f"<div class='vn-src'>{''.join(parts)}</div>"


def article(a: Article, table: LeanTable | None, domains: dict[str, str], big: bool = False) -> str:
    return (f"<div class='vn-art'>{source_line(a, table, domains)}"
            f"<a class='vn-a{' lg' if big else ''}' href='{esc(a.url, quote=True)}' target='_blank' "
            f"rel='noopener noreferrer'>{esc(a.title or '(no headline)')}</a></div>")


def coverage_bar(b: BalancedStory, legend: bool = True) -> str:
    c = b.counts
    rated = b.rated
    segs = "".join(f"<div class='{s}' style='width:{100 * c[s] / rated:.2f}%'></div>" for s in SIDES if rated and c[s])
    label = ", ".join(f"{c[s]} {SIDE_SHORT[s]}" for s in SIDES) + f", {c['unrated']} unrated"
    out = f"<div class='vn-bar' role='img' aria-label='Coverage found: {esc(label, quote=True)}'>{segs}</div>"
    if legend:
        items = "".join(f"<span class='{s}'><b>{c[s]}</b> {SIDE_SHORT[s]}</span>" for s in SIDES)
        out += f"<div class='vn-legend'>{items}<span><b>{c['unrated']}</b> Unrated</span></div>"
    return out


def gap_badges(b: BalancedStory) -> str:
    return "".join(f"<span class='vn-badge gap {s}' title='No article from a {SIDE_SHORT[s].lower()}-rated outlet "
                   f"was found in this search. That does not mean none covered it.'>No {SIDE_SHORT[s]} found</span> "
                   for s in b.gaps)


def side_columns(b: BalancedStory, table: LeanTable, domains: dict[str, str], per_side: int = 2,
                 sides: list[str] = SIDES, big: bool = False, fold: int = 0) -> str:
    """Left / Center / Right columns. per_side > 0: a preview (one article per outlet, then '+N more').
    per_side == 0: every article; with fold > 0, articles past the first `fold` sit behind a
    'Show N more' toggle (plain <details>, no script), so on a phone, where the columns stack,
    the next side is a short scroll away."""
    cols = []
    for s in sides:
        arts = b.by_side.get(s, [])
        shown = distinct_outlets(arts, per_side) if per_side else arts
        body = "".join(article(a, table, domains, big) for a in shown[:fold or None]) or \
            "<div class='vn-empty'>Not found in this search</div>"
        if fold and len(shown) > fold:
            rest = shown[fold:]
            where = f" from the {SIDE_SHORT[s].lower()}" if s != "unrated" else ""
            body += (f"<details class='vn-fold'><summary>Show {len(rest)} more{where}</summary>"
                     + "".join(article(a, table, domains, big) for a in rest) + "</details>")
        more = len(arts) - len(shown)
        if more > 0:
            body += f"<div class='vn-more'>+{more} more from the {SIDE_SHORT[s].lower()}</div>" if s != "unrated" \
                else f"<div class='vn-more'>+{more} more</div>"
        head = SIDE_LABELS.get(s, "Unrated outlets")
        cols.append(f"<div><div class='vn-sideh {s}'>{head} <span class='n'>· {len(arts)}</span></div>{body}</div>")
    klass = "vn-cols" + (" two" if len(sides) == 2 else "")
    return f"<div class='{klass}'>{''.join(cols)}</div>"


def story_meta(b: BalancedStory, extra: str = "") -> str:
    s = b.story
    bits = [f"<b>{len(s.outlets)}</b> outlets", f"{len(s.articles)} articles"]
    newest = ago(s.newest)
    if newest:
        bits.append(f"updated {esc(newest)}")
    if extra:
        bits.append(extra)
    return "<div class='vn-meta'>" + "<span class='vn-dot'>·</span>".join(bits) + "</div>"


def page_header(title: str, sub: str = "", kicker: str = "") -> None:
    st.markdown((f"<div class='vn-kicker'>{esc(kicker)}</div>" if kicker else "")
                + f"<div class='vn-h1' role='heading' aria-level='1'>{esc(title)}</div>"
                + (f"<p class='vn-sub'>{sub}</p>" if sub else ""), unsafe_allow_html=True)


def note(text_html: str) -> None:
    st.markdown(f"<div class='vn-note'>{text_html}</div>", unsafe_allow_html=True)


def footer() -> None:
    st.markdown(f"""<div class='vn-footer'>
<div><span class='brand'>{BRAND}</span> · {TAGLINE}.</div>
<div>Headlines and links come from Google News; every article belongs to its publisher. Left, Center and Right
describe outlets, not individual articles, and an empty column means <i>not found in this search</i>.
VeriNews doesn't rank outlets or judge whether a story is true.</div>
<div><a href='/about' target='_self'>How it works</a> · <a href='/ratings' target='_self'>Media ratings</a> ·
<a href='{REPO_URL}' target='_blank' rel='noopener'>Source code</a></div>
</div>""", unsafe_allow_html=True)
