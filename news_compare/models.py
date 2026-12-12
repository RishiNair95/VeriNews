"""Shared data model. Every Article must carry a URL it came from."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from urllib.parse import urlparse


def normalize_domain(url_or_domain: str) -> str:
    """'https://www.BBC.co.uk/news/x' -> 'bbc.co.uk'. Used as the outlet key."""
    s = (url_or_domain or "").strip().lower()
    if "://" in s:
        s = urlparse(s).netloc
    s = s.split("/")[0].split(":")[0]
    if s.startswith("www."):
        s = s[4:]
    return s


@dataclass
class Article:
    source_api: str                 # "gdelt" | "google_news" | "newsapi"
    url: str                        # link the reader can open (see url_is_redirect)
    title: str
    outlet_domain: str              # normalized domain, e.g. "bbc.co.uk"
    outlet_name: str = ""           # human name if the API gives one
    time: datetime | None = None    # UTC
    time_kind: str = ""             # what `time` means, e.g. "published" or "first seen by GDELT"
    language: str = ""
    country: str = ""
    snippet: str | None = None      # only what the API actually returned; None = not provided
    url_is_redirect: bool = False   # True for Google News links (they redirect to the publisher)
    extra: dict = field(default_factory=dict)

    @property
    def outlet_label(self) -> str:
        return self.outlet_name or self.outlet_domain or "unknown outlet"

    def to_dict(self) -> dict:
        d = asdict(self)
        d["time"] = self.time.isoformat() if self.time else None
        return d


class SourceError(Exception):
    """A news source failed. Message is safe to show to the user."""
