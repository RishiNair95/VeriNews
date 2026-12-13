"""Live smoke test: run the search pipeline over many kinds of topics and report problems.

Usage: .venv\\Scripts\\python scripts\\smoke_search.py
"""
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from news_compare.pipeline import SearchOptions, run_search  # noqa: E402

TOPICS = [
    # (topic, region)
    ("delimitation bill", "India"),
    ("waqf amendment", "India"),
    ("RBI repo rate", "India"),
    ("one nation one election", "India"),
    ("ISRO", "India"),
    ("electoral bonds", "India"),
    ("Trump's tariffs", "United States"),
    ("Gaza ceasefire", "United Kingdom"),
    ("AI", "India"),
    ("cricket", "India"),
    ("GST 2.0", "India"),
    ("climate change policy debate in parliament", "India"),
    ("Manipur", "India"),
    ("xqzvplk nonexistent topic", "India"),
    ("  ", "India"),
]


def check(topic, region):
    t = time.time()
    try:
        r = run_search(topic, SearchOptions(sources=("google_news",), days=7, region=region))
    except Exception as e:  # the UI must never see a raw exception
        return f"CRASH {e.__class__.__name__}: {e}"
    dt = time.time() - t
    n = len(r.articles)
    issues = []
    if r.errors:
        issues.append(f"errors={r.errors}")
    if n == 0:
        issues.append("NO RESULTS")
    no_title = sum(1 for a in r.articles if not a.title)
    no_domain = sum(1 for a in r.articles if not a.outlet_domain)
    no_time = sum(1 for a in r.articles if not a.time)
    if no_title or no_domain or no_time:
        issues.append(f"missing title={no_title} domain={no_domain} time={no_time}")
    # relevance: share of headlines containing at least one topic word (rough)
    words = [w.lower().strip("'\".,") for w in topic.split() if len(w) > 2]
    if n and words:
        rel = sum(1 for a in r.articles if any(w in a.title.lower() for w in words)) / n
        if rel < 0.5:
            issues.append(f"low headline match {rel:.0%}")
    top = Counter(a.outlet_label for a in r.articles).most_common(3)
    return f"{n:3d} arts {len(r.by_outlet):3d} outlets {dt:4.1f}s  {'; '.join(issues) or 'ok'}  top={top}"


if __name__ == "__main__":
    for topic, region in TOPICS:
        print(f"{topic!r:48} [{region[:2]}] {check(topic, region)}")
