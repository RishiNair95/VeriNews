"""Detect quote and attribution lines in English article text.

This is pattern DETECTION only. A flagged line means the text *contains*
something shaped like a quote or attribution. It does not mean the quote is
accurate, that the person said it, or that the claim is true.
"""
from __future__ import annotations

import html
import re
from dataclasses import dataclass, field

DISCLAIMER = (
    "Highlighted lines were **detected by text patterns** (quotation marks, and words like "
    "\"said\" or \"according to\"). This is detection, not verification: the tool has not "
    "checked that any quote is accurate or that any claim is true. Open the source to read it in context."
)

ATTRIBUTION_CUES = [
    r"according to", r"said", r"says", r"say", r"told", r"tells", r"stated", r"states",
    r"claimed", r"claims", r"alleged", r"alleges", r"added", r"noted", r"argued", r"argues",
    r"insisted", r"denied", r"denies", r"warned", r"warns", r"announced", r"wrote",
    r"tweeted", r"posted", r"explained", r"acknowledged", r"admitted", r"suggested",
    r"in a statement", r"in an interview", r"a spokesperson", r"a spokesman", r"a spokeswoman",
]
_CUE_RE = re.compile(r"\b(" + "|".join(ATTRIBUTION_CUES) + r")\b", re.IGNORECASE)
# Curly quotes, or straight double quotes, wrapping at least 3 words.
_QUOTE_RE = re.compile(r"(“[^”]{8,}?”|\"[^\"]{8,}?\")")
_SENT_SPLIT_RE = re.compile(r"(?:(?<=[.!?])|(?<=[.!?][”\"’)]))\s+(?=[“\"A-Z0-9(])|\n+")


@dataclass
class Flag:
    sentence: str
    kinds: list[str] = field(default_factory=list)   # "quote", "attribution"
    cues: list[str] = field(default_factory=list)
    spans: list[tuple[int, int]] = field(default_factory=list)


def split_sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENT_SPLIT_RE.split(text or "") if s and s.strip()]


def detect(text: str) -> list[Flag]:
    flags = []
    for s in split_sentences(text):
        f = Flag(sentence=s)
        for m in _QUOTE_RE.finditer(s):
            if len(m.group(0).split()) >= 3:
                if "quote" not in f.kinds:
                    f.kinds.append("quote")
                f.spans.append(m.span())
        for m in _CUE_RE.finditer(s):
            if "attribution" not in f.kinds:
                f.kinds.append("attribution")
            f.cues.append(m.group(0).lower())
            f.spans.append(m.span())
        if f.kinds:
            flags.append(f)
    return flags


def highlight_html(sentence: str, spans: list[tuple[int, int]]) -> str:
    """HTML-escape the sentence and wrap the matched spans in <mark>."""
    merged: list[list[int]] = []
    for a, b in sorted(spans):
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    out, pos = [], 0
    for a, b in merged:
        out.append(html.escape(sentence[pos:a]))
        out.append(f"<mark>{html.escape(sentence[a:b])}</mark>")
        pos = b
    out.append(html.escape(sentence[pos:]))
    return "".join(out)
