"""CLI: python -m news_compare "climate policy" [--days 7] [--sources gdelt,google_news] [--json]

Same pipeline as the UI. Handy for scripting now, and as a tool an agent can call later.
"""
import argparse
import json
import sys

from .pipeline import SOURCE_LABELS, SearchOptions, retrieval_note, run_search


def main() -> int:
    p = argparse.ArgumentParser(prog="news_compare")
    p.add_argument("topic")
    p.add_argument("--days", type=int, default=7)
    p.add_argument("--max-records", type=int, default=100)
    p.add_argument("--sources", default="google_news", help="comma list: google_news,gdelt,newsapi")
    p.add_argument("--any-words", action="store_true", help="don't treat the topic as an exact phrase")
    p.add_argument("--all-languages", action="store_true")
    p.add_argument("--json", action="store_true")
    a = p.parse_args()

    opts = SearchOptions(sources=tuple(s.strip() for s in a.sources.split(",") if s.strip()),
                         days=a.days, max_records=a.max_records,
                         exact_phrase=not a.any_words, english_only=not a.all_languages)
    res = run_search(a.topic, opts)
    if a.json:
        json.dump({"topic": res.topic, "retrieved_at": res.retrieved_at.isoformat(),
                   "counts": res.counts, "errors": res.errors,
                   "retrieval_note": retrieval_note(opts),
                   "by_outlet": {k: [x.to_dict() for x in v] for k, v in res.by_outlet.items()}},
                  sys.stdout, indent=2, ensure_ascii=False)
        return 0
    for src in opts.sources:
        status = res.errors.get(src) or f"{res.counts.get(src, 0)} articles"
        print(f"[{SOURCE_LABELS.get(src, src)}] {status}")
    for outlet, arts in res.by_outlet.items():
        print(f"\n== {outlet} ({len(arts)})")
        for x in arts:
            when = x.time.strftime("%Y-%m-%d %H:%M UTC") if x.time else "time n/a"
            print(f"  - {x.title}\n    {when} | {x.url}")
    print("\n" + retrieval_note(opts).replace("**", ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
