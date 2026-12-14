"""Outlet lean labels (Left / Lean Left / Center / Lean Right / Right): the reader's own table.

Every label belongs to an outlet, never to an article, and is shown with its status and source:
- status "draft":    suggested by Gemini, not yet reviewed. The UI marks it as a draft everywhere.
- status "approved": the reader accepted or set it.
An outlet with no entry, or with lean "unknown", is shown as Unrated. Nothing is guessed silently.

Left/right is relative to the outlet's own country's politics (Indian "left" ≠ US "left").
Stored as JSON in data/outlet_leans.json (one file, readable and editable by hand).
"""
from __future__ import annotations

import json
import re
import threading
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from .llm import LLMClient, LLMError

LEANS = ["left", "lean_left", "center", "lean_right", "right", "unknown"]
LEAN_LABELS = {"left": "Left", "lean_left": "Lean Left", "center": "Center", "lean_right": "Lean Right",
               "right": "Right", "unknown": "Unrated"}
# The three columns on the Balanced page.
SIDES = ["left", "center", "right"]
SIDE_LABELS = {"left": "From the Left", "center": "From the Center", "right": "From the Right"}
SIDE_OF = {"left": "left", "lean_left": "left", "center": "center", "lean_right": "right", "right": "right"}

DEFAULT_PATH = Path(__file__).resolve().parent.parent / "data" / "outlet_leans.json"
_lock = threading.RLock()


def outlet_key(name: str) -> str:
    """'The Hindu' / 'the  hindu ' -> 'the hindu'. Outlets are keyed by name, because Google News'
    related-coverage links carry only the outlet name, not its domain."""
    return re.sub(r"\s+", " ", (name or "").strip().lower())


@dataclass
class LeanEntry:
    name: str
    lean: str = "unknown"
    status: str = "draft"          # "draft" | "approved"
    reason: str = ""
    country: str = ""
    source: str = ""               # "you" or "gemini:<model>"
    updated: str = ""

    @property
    def side(self) -> str | None:
        return SIDE_OF.get(self.lean)


class LeanTable:
    def __init__(self, path: Path | str = DEFAULT_PATH):
        self.path = Path(path)
        self.entries: dict[str, LeanEntry] = {}
        self.load()

    def load(self) -> None:
        if not self.path.exists():
            self.entries = {}
            return
        raw = json.loads(self.path.read_text(encoding="utf-8") or "{}")
        self.entries = {}
        for k, v in (raw.get("outlets") or {}).items():
            fields = {f: v[f] for f in LeanEntry.__dataclass_fields__ if isinstance(v.get(f), str)}
            e = LeanEntry(**(fields | {"name": v.get("name") or k}))
            if e.lean not in LEANS:
                e.lean = "unknown"
            self.entries[outlet_key(k)] = e

    def save(self) -> None:
        with _lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            data = {"note": "Outlet lean labels for VeriNews. Edit in the app (Media ratings page, editor mode) or here. "
                            "lean: left|lean_left|center|lean_right|right|unknown; status: draft|approved.",
                    "outlets": {k: asdict(e) for k, e in sorted(self.entries.items())}}
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self.path)

    def get(self, outlet_name: str) -> LeanEntry | None:
        return self.entries.get(outlet_key(outlet_name))

    def side_of(self, outlet_name: str) -> str | None:
        """'left' | 'center' | 'right', or None for Unrated."""
        e = self.get(outlet_name)
        return e.side if e else None

    def set(self, outlet_name: str, lean: str, *, status: str = "approved", reason: str | None = None,
            country: str | None = None, source: str = "you") -> LeanEntry:
        if lean not in LEANS:
            raise ValueError(f"lean must be one of {LEANS}")
        k = outlet_key(outlet_name)
        e = self.entries.get(k) or LeanEntry(name=outlet_name.strip())
        e.lean, e.status, e.source = lean, status, source
        if reason is not None:
            e.reason = reason
        if country is not None:
            e.country = country
        e.updated = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        self.entries[k] = e
        return e

    def missing(self, outlet_names: list[str]) -> list[str]:
        """Outlet names with no entry at all (an 'unknown' entry counts as already looked at)."""
        seen, out = set(), []
        for n in outlet_names:
            k = outlet_key(n)
            if k and k not in self.entries and k not in seen:
                seen.add(k)
                out.append(n.strip())
        return out


@contextmanager
def editing(path: Path | str = DEFAULT_PATH):
    """Read-modify-write the table safely: `with editing() as t: t.set(...)`.
    Reloads the file under the lock, so a background labelling job and an editor saving at the
    same time can't overwrite each other's changes. Saves on success only."""
    with _lock:
        table = LeanTable(path)
        yield table
        table.save()


# ---------------- Gemini drafts ----------------
# What a draft label rests on. Only a known editorial record can place an outlet on a side; for the
# rest the label is forced to 'unknown' with a standard reason, whatever lean the model suggested.
# (Models tend to file outlets they can't place under 'center', which would inflate that column.)
BASIS_RECORD = "known_editorial_record"
UNRATED_BASES = {
    "no_known_record": "Not enough is known about this outlet's editorial record to place it.",
    "not_general_news": "Specialist publication that rarely covers politics: not placed on a side.",
    "state_or_official": "State-run or official source: not placed on a political side.",
    "aggregator_or_platform": "Aggregator or platform carrying other outlets' reporting: not placed on a side.",
}
DRAFT_SCHEMA = {
    "type": "OBJECT",
    "properties": {"outlets": {"type": "ARRAY", "items": {
        "type": "OBJECT",
        "properties": {
            "name": {"type": "STRING"},
            "country": {"type": "STRING"},
            "basis": {"type": "STRING", "enum": [BASIS_RECORD, *UNRATED_BASES]},
            "lean": {"type": "STRING", "enum": LEANS},
            "reason": {"type": "STRING"},
        },
        "required": ["name", "basis", "lean", "reason"],
        "propertyOrdering": ["name", "country", "basis", "lean", "reason"],
    }}},
    "required": ["outlets"],
}

DRAFT_SYSTEM = (
    "You help a reader label news outlets by their commonly perceived overall editorial lean. "
    "These are drafts the reader will review. Be conservative: if the outlet is not well known to you, "
    "is a government body, press release service, aggregator, blog, or non-news site, or if its lean is "
    "genuinely disputed, answer 'unknown'. Also answer 'unknown' for specialist or trade publications that "
    "rarely cover politics (technology, gadgets, gaming, sports, entertainment, lifestyle, science, health, "
    "legal or industry news) and for small local outlets you know little about: only rate general-news and "
    "current-affairs outlets with a known editorial record. 'center' is a rating like any other, not a "
    "default for outlets you can't place. Judge the lean relative to the politics of the outlet's own "
    "country, not the US. Never infer lean from the outlet's name alone. "
    "First give the basis: 'known_editorial_record' only if the lean (center included) rests on documented "
    "editorial positions, ownership or party ties, or widely cited media-bias assessments; "
    "'no_known_record' if you know little about it or it has no documented lean (most small local papers "
    "and TV stations); 'not_general_news' for specialist publications; 'state_or_official' for state-run "
    "media, government bodies and official agencies; 'aggregator_or_platform' for aggregators, portals and "
    "platforms that mostly carry others' reporting. The reason must be one short, neutral sentence on what "
    "the label is based on; do not insult or praise."
)
BATCH = 40


def draft_leans(client: LLMClient, outlet_names: list[str]) -> tuple[list[LeanEntry], str | None]:
    """Ask the model for draft labels. Returns (entries with status='draft', error or None).
    Names the model returns that weren't asked for are ignored. An outlet the model skipped in a
    batch that otherwise worked gets an 'unknown' draft, so it isn't asked about again on every page
    load. Outlets in a batch that failed get nothing (they're retried later)."""
    asked = {outlet_key(n): n for n in outlet_names if outlet_key(n)}
    out: list[LeanEntry] = []
    names = list(asked.values())
    error = None
    source = f"gemini:{getattr(client, 'model', 'llm')}"
    for i in range(0, len(names), BATCH):
        chunk = names[i:i + BATCH]
        prompt = ("Draft a lean label for each of these news outlets. Return one item per outlet, using the "
                  "exact name given.\n" + "\n".join(f"- {n}" for n in chunk))
        try:
            res = client.generate_json(prompt, DRAFT_SCHEMA, system=DRAFT_SYSTEM)
        except LLMError as e:
            error = str(e)
            continue
        got = res.get("outlets", []) if isinstance(res, dict) else []
        now = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        done: set[str] = set()
        for item in got:
            if not isinstance(item, dict):
                continue
            k = outlet_key(str(item.get("name", "")))
            if k not in asked or k in done:
                continue
            done.add(k)
            lean = item.get("lean") if item.get("lean") in LEANS else "unknown"
            reason = str(item.get("reason", "")).strip()[:300]
            basis = item.get("basis")
            if basis in UNRATED_BASES or (basis is not None and basis != BASIS_RECORD):
                lean, reason = "unknown", UNRATED_BASES.get(basis, UNRATED_BASES["no_known_record"])
            out.append(LeanEntry(name=asked[k], lean=lean, status="draft", reason=reason,
                                 country=str(item.get("country", "")).strip()[:60],
                                 source=source, updated=now))
        for n in chunk:
            if outlet_key(n) not in done:
                out.append(LeanEntry(name=n, lean="unknown", status="draft",
                                     reason="No label suggested for this outlet.", source=source, updated=now))
    return out, error
