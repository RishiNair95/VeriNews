"""Google News-style feed: articles grouped into "stories".

Two ways a story is formed, and the UI says which:
- grouped_by="google":   Google News' own clusters. Its headline and section feeds list, for each
                         lead article, related coverage from other outlets.
- grouped_by="headlines": our grouping of a topic search (the search feed has no clusters),
                         by shared words in the headlines. It's a heuristic: it can join two
                         separate events or split one, so it's only a starting point for the
                         reader to check.

Stories are ordered as the feed returned them ("top", Google's order) or by newest article.
Outlets are never ranked or scored.
"""
from __future__ import annotations

import hashlib
import html
import math
import re
from dataclasses import dataclass
from datetime import datetime, timezone

import feedparser
import requests

from . import google_news
from .models import Article

BASE = "https://news.google.com/rss"
# Section name shown to the reader -> Google News topic id (None = top stories).
SECTIONS = {
    "Top stories": None,
    "India": "NATION",
    "World": "WORLD",
    "Business": "BUSINESS",
    "Technology": "TECHNOLOGY",
    "Science": "SCIENCE",
    "Health": "HEALTH",
    "Sports": "SPORTS",
    "Entertainment": "ENTERTAINMENT",
}
_MIN_T = datetime.min.replace(tzinfo=timezone.utc)


@dataclass
class Story:
    articles: list[Article]          # lead article first
    grouped_by: str = "google"       # "google" | "headlines"
    rank: int = 0                    # position in the feed (0 = first)
    added: int = 0                   # articles added by a wider headline search (balance.expand_story)

    @property
    def lead(self) -> Article:
        return self.articles[0]

    @property
    def id(self) -> str:
        """Stable id for links to the story page: a hash of the lead article's URL."""
        return hashlib.sha1(self.lead.url.encode()).hexdigest()[:12]

    @property
    def outlets(self) -> list[str]:
        seen: dict[str, None] = {}
        for a in self.articles:
            seen.setdefault(a.outlet_label, None)
        return list(seen)

    @property
    def newest(self) -> datetime | None:
        ts = [a.time for a in self.articles if a.time]
        return max(ts) if ts else None


# ---------------- Google's own clusters (headline / section feeds) ----------------
_LI = re.compile(r'<li>\s*<a href="([^"]+)"[^>]*>(.*?)</a>(?:\s|&nbsp;)*(?:<font[^>]*>(.*?)</font>)?',
                 re.S | re.I)
_TAG = re.compile(r"<[^>]+>")


def _clean(s: str) -> str:
    return html.unescape(_TAG.sub("", s or "")).replace("\xa0", " ").strip()


def parse_clusters(xml: str | bytes) -> list[Story]:
    """Each feed entry is a lead article; its description lists related coverage as <li> items."""
    stories: list[Story] = []
    for i, e in enumerate(feedparser.parse(xml).entries):
        lead = google_news.entry_to_article(e)
        if lead is None:
            continue
        arts = [lead]
        seen = {lead.url, (lead.title.lower(), lead.outlet_label.lower())}
        for url, title, outlet in _LI.findall(e.get("summary", "") or ""):
            url, title, outlet = html.unescape(url), _clean(title), _clean(outlet)
            if not url.startswith("http") or not title:
                continue
            k = (title.lower(), outlet.lower())
            if url in seen or k in seen:
                continue
            seen.update((url, k))
            arts.append(Article(
                source_api="google_news", url=url, title=title, outlet_domain="", outlet_name=outlet,
                time=None, time_kind="published (per Google News)", url_is_redirect=True,
                extra={"from_cluster_of": lead.url}))
        stories.append(Story(arts, grouped_by="google", rank=i))
    return stories


def top_stories(region: str = "India", section: str | None = None,
                session: requests.Session | None = None) -> list[Story]:
    """Google News headlines for an edition, optionally one section ("World", "Business", …)."""
    topic_id = SECTIONS.get(section or "Top stories")
    url = BASE if topic_id is None else f"{BASE}/headlines/section/topic/{topic_id}"
    return parse_clusters(google_news.fetch_feed(url, region=region, session=session))


# ---------------- Our grouping for topic searches ----------------
STOPWORDS = set("""
a an the and or but if of to in on at by for from with without as is are was were be been being it its
this that these those he she they them his her their we our you your i my me not no yes so than then
too very can could will would should may might must shall do does did done has have had having over
under after before about into out up down off again more most less least new news says said say
amid among against between during per via vs what why how when where who whom which while
latest live updates update today day report reports watch video explained explainer here all
""".split())
_WORD = re.compile(r"[^\W_]+", re.U)


def _stem(w: str) -> str:
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
        return w[:-1]
    return w


def headline_tokens(title: str, ignore: set[str] = frozenset()) -> set[str]:
    """Content words of a headline: lowercased, simple plural stem, stopwords and `ignore` removed."""
    out = set()
    for w in _WORD.findall((title or "").lower()):
        w = _stem(w)
        if w in STOPWORDS or w in ignore or (len(w) < 3 and not w.isdigit()):
            continue
        out.add(w)
    return out


def _jaccard(a: set[str], b: set[str]) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


# Tuned on live searches (Dec 2026): 0.3 split one event into several stories; 0.18 started
# merging different events (e.g. FD-rate and loan-rate stories after an RBI hike).
SIMILARITY = 0.22  # average Jaccard to a story's members needed to join it
MIN_SHARED = 2     # and at least this many shared content words with one member


def cluster_by_headline(articles: list[Article], topic: str = "", similarity: float = SIMILARITY,
                        min_shared: int = MIN_SHARED) -> list[Story]:
    """Group a topic search's articles into stories by headline overlap.

    The topic's own words are ignored (every result shares them). Agglomerative, average linkage:
    repeatedly merge the two stories whose headlines overlap most on average, while that average
    clears `similarity` and some pair of headlines shares at least `min_shared` words. Merging the
    closest pairs first makes the result independent of feed order (a short, vague headline can't
    grab an article that clearly belongs to another story), and average linkage keeps chains of
    loosely related headlines from collapsing into one giant story.

    Within a story, and between stories, the feed's own order is kept; the first article leads.

    Implementation: each cluster keeps the SUM of its pairwise similarities to every other cluster
    and the max shared-word count, updated on each merge, and only pairs that share enough words
    are candidates. Similarities are exact integers over a common denominator, so equal averages
    compare equal and ties always break the same way (the later pair in feed order wins).
    100 headlines take a few milliseconds.
    """
    ignore = headline_tokens(topic)
    toks = [headline_tokens(a.title, ignore) for a in articles]
    n = len(articles)
    unions = {len(toks[i] | toks[j]) for i in range(n) for j in range(i + 1, n) if toks[i] and toks[j]}
    denom = math.lcm(*unions) if unions else 1
    sim = [[0] * n for _ in range(n)]      # cluster-pair sums of Jaccard * denom (exact integers)
    shared = [[0] * n for _ in range(n)]   # cluster-pair max shared content words
    cands: set[tuple[int, int]] = set()    # (a, b), a < b, active, sharing >= min_shared words
    for i in range(n):
        for j in range(i + 1, n):
            inter = len(toks[i] & toks[j])
            shared[i][j] = shared[j][i] = inter
            if inter:
                sim[i][j] = sim[j][i] = inter * (denom // len(toks[i] | toks[j]))
            if inter >= min_shared:
                cands.add((i, j))
    members = {i: [i] for i in range(n)}   # cluster slot -> article indexes (slot = its first index)
    while cands:
        score, a, b = max((sim[a][b] / (denom * len(members[a]) * len(members[b])), a, b) for a, b in cands)
        if score < similarity:
            break
        members[a] = sorted(members[a] + members.pop(b))
        cands = {p for p in cands if b not in p}
        for c in members:
            if c != a:
                sim[a][c] = sim[c][a] = sim[a][c] + sim[b][c]
                shared[a][c] = shared[c][a] = max(shared[a][c], shared[b][c])
                if shared[a][c] >= min_shared:
                    cands.add((min(a, c), max(a, c)))
    clusters = sorted(members.values(), key=lambda c: c[0])
    return [Story([articles[i] for i in c], grouped_by="headlines", rank=r) for r, c in enumerate(clusters)]


def sort_stories(stories: list[Story], order: str = "top") -> list[Story]:
    """'top' = the feed's own order; 'newest' = by each story's newest article."""
    if order == "newest":
        return sorted(stories, key=lambda s: s.newest or _MIN_T, reverse=True)
    return sorted(stories, key=lambda s: s.rank)


def time_ago(t: datetime | None, now: datetime | None = None) -> str:
    if t is None:
        return ""
    now = now or datetime.now(timezone.utc)
    s = (now - t).total_seconds()
    if s < 60:
        return "just now"
    if s < 3600:
        m = int(s // 60)
        return f"{m} minute{'s' if m != 1 else ''} ago"
    if s < 86400:
        h = int(s // 3600)
        return f"{h} hour{'s' if h != 1 else ''} ago"
    d = int(s // 86400)
    if d == 1:
        return "yesterday"
    if d < 7:
        return f"{d} days ago"
    return t.strftime("%d %b %Y")
