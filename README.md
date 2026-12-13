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

Keys: copy `.streamlit/secrets.toml.example` to `.streamlit/secrets.toml` (git-ignored) and fill in
`GEMINI_API_KEY` (free key at https://aistudio.google.com/apikey) and optionally `NEWSAPI_KEY`.
Keys are sent in request headers, never in URLs.

## Pages

- **Balanced news** (start page): each story's coverage in **From the Left / From the Center / From the
  Right** columns, with a coverage bar and a "Missing a side" filter. Headline stories (Google's ~5-article
  clusters) are widened with a search on the lead headline, so each side has more to show. A side with
  nothing shows "Not found in this search".
- **Outlet labels**: the Left / Lean Left / Center / Lean Right / Right / Unrated label for each outlet,
  stored in `data/outlet_leans.json`. The first time an outlet appears, Gemini drafts a label and a
  one-line reason. Drafts are marked *draft* everywhere until you approve or change them here. Labels
  describe **outlets, not articles**, and left/right is judged within the outlet's own country. Drafts
  can vary between runs and be wrong for regional outlets, which is why review matters.
- **News feed**: like Google News. With the search box empty, it shows top headlines for an
  edition, with section tabs (India, World, Business, …). Each story is **Google News' own cluster**: a
  lead article plus coverage from other outlets. Type a topic to see **every article on it** (up to
  Google's 100), grouped into stories by similar headlines, or switch to **All articles**. Every item
  links to its source. **Compare this story** sends a story's articles to the Compare page.
- **Compare coverage**: the comparison tool below.

Story grouping for topic searches (`news_compare/stories.py`) is agglomerative, average-linkage clustering
on headline words, ignoring the topic's own words. It's tuned on live searches but can still join
or split events, so the Compare page asks you to check the selection before analysing.

## Main workflow: arguments across outlets

1. Search a topic (e.g. *delimitation bill*) on the Compare page, or press **Compare this story** in the feed. **Search options** has the Google News
   edition (default India), look-back window and sources. GDELT is off by default (slow, often
   rate-limited). If an exact-phrase search finds almost nothing, the app retries with all words and says so.
2. In **Results by outlet**, tick articles about the **same event**.
3. In **Arguments across outlets**, optionally say **what people are for or against** (e.g. *the RBI's
   December rate hike*). Leave it empty and the app detects it from the headlines and shows it.
   Positions are always relative to this, because a broad topic has no sides.
4. Press *Find arguments*. For each article the tool:
   fetches the text → asks Gemini to list the arguments, each with a **verbatim excerpt** →
   **checks in code that the excerpt really appears in the text** (anything else is dropped and counted) →
   groups equivalent arguments across articles (as many positions as exist, never forced into two sides).
5. Blocked or paywalled article? Open it in your browser, copy the text, and paste it into the app.
   The same excerpt check applies.
6. You get a table of **argument × outlet** (✓ = found in that article's text), the arguments each article
   presented (by position), and every argument with its excerpt and source link.

Cost: Gemini Flash-Lite has a free tier (Google may use free-tier content to improve its products; only
public news text is sent). On the paid tier, ~10 articles cost around $0.01–0.02.
Results are cached per article and model, so re-running costs nothing.

## How it works

```
topic ─► gdelt.py ─────┐
      ─► google_news.py ├─► pipeline.run_search (parallel, dedupe, group by domain) ─► app.py (Streamlit)
      ─► newsapi.py ────┘                                                           └► __main__.py (CLI)
headlines/sections ─► stories.py (Google's clusters) ─► views/feed.py ─► "Compare this story" ─► views/compare.py
topic search results ─► stories.cluster_by_headline ─┘          (app.py = page config + navigation)
reader selects same-event articles ─► article_text.py (fetch page on demand)
                                    ├► attribution.py (regex quote/attribution detection)
                                    └► arguments.py + llm.py (Gemini: extract → verify excerpt → group)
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

- GDELT is often slow or rate-limited. It has a ~35 s total budget, then shows an error while the other
  sources still return results. Failed searches aren't cached, so searching again retries.
- Quote detection is English-only regex. Expect false positives ("says" in a hypothetical) and misses
  (reported speech without cue words, quotes under 3 words).
- Outlet = domain, so `edition.cnn.com` and `cnn.com` count as separate outlets.
- Google News items carry only the outlet's homepage until the link is resolved.

## Live smoke test

`.venv\Scripts\python scripts\smoke_search.py` runs the search over 15 kinds of topics (Indian
policy, business, international, single words, long sentences, nonsense, blank) and flags crashes,
empty results, missing fields and low headline relevance.

Results on 12 Dec 2026: every real topic returned results in about 1–3 s; ~78% of articles from 60 different
outlets were readable automatically (the rest are blocked/paywalled → paste fallback); Gemini
extraction ran on 12 articles across 3 topics with 0 errors and 4% of items dropped by the excerpt check.

## Known limitations of argument extraction

- The model can miss arguments or summarise them imperfectly; the verbatim excerpt is the ground truth.
- The excerpt check proves an argument came *from the article*, not that it is *true*.
- "Not found" in the table only covers the text we could extract (paywalls, long articles truncated at 20k chars).
- The `stance` buckets are relative to the search topic; "Other concern" and "Conditional / mixed" exist so
  nothing is forced into for/against.

## Next steps (toward the agentic version)

1. Cross-language search (GDELT is multilingual; Hindi/Tamil editions of Google News).
2. Auto-suggest which search results are the same event (the reader still confirms).
3. Persist topic pages (SQLite) and refresh on a schedule.
