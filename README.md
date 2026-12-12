# News Compare (v1)

See how different outlets covered the same story, side by side, with a link to every source.
The tool **retrieves and organizes** coverage. Judging emphasis or omissions is the reader's job.

## Run it

```powershell
cd $HOME\Desktop\news-compare
py -3.13 -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\streamlit run app.py
```

CLI (same pipeline): `.venv\Scripts\python -m news_compare "climate policy" --days 7`
(add `--json` for machine-readable output). Tests: `.venv\Scripts\python -m pytest`.

Optional NewsAPI: put `NEWSAPI_KEY = "..."` in `.streamlit/secrets.toml` (git-ignored), or set the
`NEWSAPI_KEY` environment variable. The key is sent in a header, never in the URL.

## How it works

```
topic ─► gdelt.py ─────┐
      ─► google_news.py ├─► pipeline.run_search (parallel, dedupe, group by domain) ─► app.py (Streamlit)
      ─► newsapi.py ────┘                                                           └► __main__.py (CLI)
reader selects same-event articles ─► article_text.py (fetch page on demand) ─► attribution.py (detect)
```

`news_compare/` has no Streamlit imports, so FastAPI or an LLM agent can reuse it as-is.

## What the APIs actually return (checked live, Dec 2026)

| Source | Fields we get | Snippet? | Time field means | Gotchas |
|---|---|---|---|---|
| GDELT DOC 2.0 (`mode=artlist`) | url, title, seendate, domain, language, sourcecountry, socialimage | **No** | when GDELT *first saw* it | 15–25 s responses; 429 with a plain-text body (stricter than the documented 1 per 5 s); query errors come back as HTTP 200 plain text; `{}` when nothing matches |
| Google News RSS | title ("Headline - Outlet"), link, pubDate, source name + homepage | **No** (description just repeats the title) | published | link is a `news.google.com` redirect; personal, non-commercial use only |
| NewsAPI `/v2/everything` | title, url, source, publishedAt, description, content (~200 chars) | Yes, short | published | **untested here** (no key yet); check the free tier's current terms |

Because no source returns article bodies, quote and attribution highlighting fetches the publisher's
page **only for articles you added to a comparison**. Google redirect links are resolved first with
`googlenewsdecoder` (an undocumented Google endpoint, best-effort). Paywalls, 403 blocks and JS-only
pages fail, and the UI says so.

## Ground rules → where they live in the code

| Rule | Implementation |
|---|---|
| No forced two sides | No sides at all: articles are grouped by outlet only |
| No ranking or bias scores | Outlets sorted A–Z (not by count); no tone or bias fields shown |
| Every item links to a URL | Articles without a URL are dropped at parse time; every card links out; the export includes URLs |
| Detection ≠ verification | `attribution.DISCLAIMER` is shown under every comparison and stored in the export |
| Absence ≠ evidence | "Not found in this search" wording + retrieval-limits note; tested in `test_retrieval_note_wording` |
| Same-event only | You tick articles manually; the topic search is never treated as one event |

## Known limitations

- GDELT is often slow or rate-limited. It has a 60 s total budget, then shows an error while the other
  sources still return results. Failed searches aren't cached, so searching again retries.
- Quote detection is English-only regex. Expect false positives ("says" in a hypothetical) and misses
  (reported speech without cue words, quotes under 3 words).
- Outlet = domain, so `edition.cnn.com` and `cnn.com` count as separate outlets.
- Google News items carry only the outlet's homepage until the link is resolved.

## Next steps (toward the agentic version)

1. LLM framing summary per selected article, grounded only in the extracted text, citing sentences.
2. Claim extraction with per-claim source URLs (still detection, never verification).
3. Cross-language search (GDELT is multilingual: untick "English only").
4. Persist topic pages (SQLite) and refresh on a schedule.
