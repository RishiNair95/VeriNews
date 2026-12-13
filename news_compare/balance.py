"""Split a story's coverage into Left / Center / Right columns using the reader's outlet lean table.

A column is "not found in this search" when no article from a rated outlet on that side is in the
story. That says nothing about whether such outlets covered it: it's absence, not evidence.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import requests

from . import google_news
from .leans import SIDES, LeanTable
from .models import Article
from .stories import STOPWORDS, Story, _WORD, cluster_by_headline


@dataclass
class BalancedStory:
    story: Story
    by_side: dict[str, list[Article]] = field(default_factory=dict)   # left/center/right/unrated

    @property
    def counts(self) -> dict[str, int]:
        return {k: len(v) for k, v in self.by_side.items()}

    @property
    def sides_covered(self) -> int:
        return sum(1 for s in SIDES if self.by_side.get(s))


def balance(story: Story, table: LeanTable) -> BalancedStory:
    by_side: dict[str, list[Article]] = {s: [] for s in [*SIDES, "unrated"]}
    for a in story.articles:
        by_side[table.side_of(a.outlet_label) or "unrated"].append(a)
    return BalancedStory(story, by_side)


def wider_query(title: str, n: int = 6) -> str:
    """The first `n` content words of a headline, as a loose (any-order) search query."""
    words, seen = [], set()
    for w in _WORD.findall((title or "").lower()):
        if w in STOPWORDS or (len(w) < 3 and not w.isdigit()) or w in seen:
            continue
        seen.add(w)
        words.append(w)
    return " ".join(words[:n])


def _key(a: Article) -> tuple[str, str]:
    return a.title.strip().lower(), a.outlet_label.strip().lower()


def expand_story(story: Story, region: str = "India", days: int = 3,
                 session: requests.Session | None = None) -> Story:
    """Google's headline clusters list only ~5 articles. Search the lead headline's key words and add
    the results that group with this story by headline similarity. Google's own articles are all kept.
    On any search failure the story is returned unchanged."""
    q = wider_query(story.lead.title)
    if len(q.split()) < 3:
        return story
    try:
        found = google_news.search(q, exact_phrase=False, when=f"{days}d", region=region, session=session)
    except Exception:
        return story
    have_urls = {a.url for a in story.articles}
    have_keys = {_key(a) for a in story.articles}
    fresh = []
    for a in found:
        if a.url in have_urls or _key(a) in have_keys:
            continue
        have_urls.add(a.url)
        have_keys.add(_key(a))
        fresh.append(a)
    if not fresh:
        return story
    # Cluster the lead together with the new results; keep those that land in the lead's story.
    clusters = cluster_by_headline([story.lead, *fresh])
    mine = next((c for c in clusters if c.articles and c.articles[0] is story.lead), None)
    added = [a for a in (mine.articles[1:] if mine else [])]
    if not added:
        return story
    return Story([*story.articles, *added], grouped_by=story.grouped_by, rank=story.rank, added=len(added))
