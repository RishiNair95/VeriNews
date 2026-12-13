"""Run the sources, merge, dedupe, group by outlet. UI-free so a CLI, FastAPI or an agent can reuse it."""
from __future__ import annotations

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone

from . import gdelt, google_news, newsapi
from .models import Article, SourceError

SOURCE_LABELS = {"gdelt": "GDELT DOC 2.0", "google_news": "Google News RSS", "newsapi": "NewsAPI"}

RETRIEVAL_NOTE = (
    "These results come only from the sources queried above, within their limits "
    "(GDELT: about the last 3 months, capped at {gdelt_max} records; Google News RSS: up to ~100 items; "
    "NewsAPI: plan-dependent). Many outlets are not indexed, and an outlet that covered the story "
    "may still be missing here. If an outlet isn't listed, it was **not found in this search**. "
    "That doesn't mean it didn't cover the story."
)


@dataclass
class SearchOptions:
    sources: tuple[str, ...] = ("google_news",)  # GDELT is opt-in: slow and often rate-limited
    days: int = 7
    max_records: int = 100
    exact_phrase: bool = True
    english_only: bool = True
    region: str = "India"          # Google News edition


@dataclass
class SearchResult:
    topic: str
    options: SearchOptions
    articles: list[Article]
    counts: dict[str, int] = field(default_factory=dict)
    errors: dict[str, str] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)   # things the reader should know about this search
    retrieved_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    @property
    def by_outlet(self) -> dict[str, list[Article]]:
        return group_by_outlet(self.articles)


def dedupe(articles: list[Article]) -> list[Article]:
    seen, out = set(), []
    for a in articles:
        key = a.url.split("#")[0].rstrip("/")
        if key in seen:
            continue
        seen.add(key)
        out.append(a)
    return out


def group_by_outlet(articles: list[Article]) -> dict[str, list[Article]]:
    """Outlet key = normalized domain. Within an outlet, newest first. Outlets sorted A-Z.

    Outlets are sorted alphabetically on purpose: sorting by article count would
    look like a ranking of which outlet matters more.
    """
    groups: dict[str, list[Article]] = defaultdict(list)
    for a in articles:
        groups[a.outlet_domain or a.outlet_name.lower().strip() or "unknown"].append(a)
    min_t = datetime.min.replace(tzinfo=timezone.utc)
    return {k: sorted(v, key=lambda a: a.time or min_t, reverse=True)
            for k, v in sorted(groups.items())}


def _timespan(days: int) -> str:
    return f"{days}d"


MIN_EXACT_RESULTS = 5


def run_search(topic: str, options: SearchOptions | None = None) -> SearchResult:
    """Search all chosen sources. If an exact-phrase search finds almost nothing (common for long,
    sentence-like topics), retry once with all words in any order and say so in `notes`."""
    o = options or SearchOptions()
    res = _run_once(topic, o)
    if o.exact_phrase and " " in topic.strip() and len(res.articles) < MIN_EXACT_RESULTS:
        loose = _run_once(topic, replace(o, exact_phrase=False))
        if len(loose.articles) > len(res.articles):
            loose.options = o
            loose.notes.append(
                f"Only {len(res.articles)} result(s) contained the exact phrase “{topic.strip()}”, so these "
                "results match all the words in any order. They may include less relevant articles.")
            return loose
    return res


def _run_once(topic: str, o: SearchOptions) -> SearchResult:
    collected: list[Article] = []
    counts, errors = {}, {}
    calls = {
        "gdelt": lambda: gdelt.search(topic, max_records=o.max_records, timespan=_timespan(o.days),
                                      exact_phrase=o.exact_phrase,
                                      language="english" if o.english_only else None),
        "google_news": lambda: google_news.search(topic, exact_phrase=o.exact_phrase, when=f"{o.days}d",
                                                    region=o.region),
        "newsapi": lambda: newsapi.search(topic, days=o.days, page_size=o.max_records,
                                          exact_phrase=o.exact_phrase),
    }
    # Sources are independent, so query them in parallel: a slow or rate-limited
    # GDELT shouldn't hold up Google News.
    with ThreadPoolExecutor(max_workers=len(o.sources) or 1) as pool:
        futures = {src: pool.submit(calls[src]) for src in o.sources}
    for src in o.sources:  # keep source order stable
        try:
            arts = futures[src].result()
            counts[src] = len(arts)
            collected.extend(arts)
        except SourceError as e:
            errors[src] = str(e)
            counts[src] = 0
        except Exception as e:  # unexpected bug in one source must not kill the others
            errors[src] = f"Unexpected error: {e.__class__.__name__}"
            counts[src] = 0
    return SearchResult(topic=topic, options=o, articles=dedupe(collected), counts=counts, errors=errors)


def retrieval_note(options: SearchOptions) -> str:
    return RETRIEVAL_NOTE.format(gdelt_max=options.max_records)
