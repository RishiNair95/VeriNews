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
from .stories import STOPWORDS, Story, _WORD, _jaccard, cluster_by_headline, headline_tokens

# A side counts as a coverage gap only when the story has at least this many articles from rated
# outlets: with one or two articles, an empty side says nothing.
GAP_MIN_RATED = 3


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

    @property
    def rated(self) -> int:
        return sum(len(self.by_side.get(s, [])) for s in SIDES)

    @property
    def gaps(self) -> list[str]:
        """Sides with no article in this search, for stories with enough rated coverage to say so.
        'Not found in this search', never 'didn't cover it'."""
        if self.rated < GAP_MIN_RATED:
            return []
        return [s for s in SIDES if not self.by_side.get(s)]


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


def distinct_outlets(articles: list[Article], limit: int | None = None) -> list[Article]:
    """Articles in order, at most one per outlet (for previews: two headlines from one outlet
    in a three-line preview hide the others)."""
    seen, out = set(), []
    for a in articles:
        k = a.outlet_label.strip().lower()
        if k in seen:
            continue
        seen.add(k)
        out.append(a)
        if limit is not None and len(out) >= limit:
            break
    return out


def sample_plan(b: BalancedStory, per_side: int = 3, total: int = 9,
                depth: int = 6) -> list[tuple[list[Article], int]]:
    """Which articles to read for argument analysis: [(candidates, how many to use)] for Left, Center
    and Right, then Unrated outlets to top up to `total`. Candidates are one article per outlet, in
    story order, `depth` deep, so an outlet whose site blocks automated reading can be swapped for
    another outlet from the same side. Reading every article of a 60-article story would be slow
    and costly, and mostly repeat the same points."""
    plan, used = [], 0
    for side in SIDES:
        cands = distinct_outlets(b.by_side.get(side, []), depth)
        n = min(per_side, len(cands))
        plan.append((cands, n))
        used += n
    unrated = distinct_outlets(b.by_side.get("unrated", []), depth)
    plan.append((unrated, min(len(unrated), max(0, total - used))))
    return plan


def pick_sample(b: BalancedStory, per_side: int = 3, total: int = 9) -> list[Article]:
    """The first choice of articles from sample_plan(): up to `per_side` from each side (one per
    outlet), topped up from Unrated outlets."""
    return [a for cands, n in sample_plan(b, per_side, total) for a in cands[:n]]


def rebuild_story(title: str, region: str = "India", days: int = 7,
                  session: requests.Session | None = None, min_match: float = 0.5) -> Story | None:
    """Find a story again from its headline (for shared links after the server forgot the story).
    Searches the headline's key words, takes the closest headline as the lead, and groups the
    results around it. None if nothing close enough is found or the search fails."""
    q = wider_query(title, n=8)
    if len(q.split()) < 2:
        return None
    try:
        found = google_news.search(q, exact_phrase=False, when=f"{days}d", region=region, session=session)
    except Exception:
        return None
    want = headline_tokens(title)
    scored = [(_jaccard(want, headline_tokens(a.title)), -i, a) for i, a in enumerate(found)]
    if not scored:
        return None
    score, _, lead = max(scored, key=lambda x: (x[0], x[1]))
    if score < min_match:
        return None
    rest, keys = [], {_key(lead)}
    for a in found:
        if a is lead or _key(a) in keys:
            continue
        keys.add(_key(a))
        rest.append(a)
    mine = next(c for c in cluster_by_headline([lead, *rest]) if c.articles[0] is lead)
    return Story(list(mine.articles), grouped_by="headlines", rank=0)
