# VeriNews

**See every side of the story.** VeriNews shows how outlets across the political spectrum covered the
same story, in **From the Left / From the Center / From the Right** columns, with a link to every
article. It retrieves and organizes coverage; judging emphasis or omissions is the reader's job.

## Run it

```powershell
cd $HOME\Desktop\news-compare
py -3.13 -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\streamlit run app.py
```

Tests: `.venv\Scripts\python -m pytest`. CLI (same search pipeline):
`.venv\Scripts\python -m news_compare "climate policy" --days 7` (add `--json` for machine-readable output).

Settings: copy `.streamlit/secrets.toml.example` to `.streamlit/secrets.toml` (git-ignored) and fill in
`GEMINI_API_KEY` (free key at https://aistudio.google.com/apikey) and optionally `NEWSAPI_KEY`.
Keys are sent in request headers, never in URLs. Set `VERINEWS_EDITOR = "1"` there (or as an
environment variable) only on a copy you run yourself: it turns on the ratings editor.

## Pages

- **Top stories** (start page): today's stories for an edition (India, US, UK, Australia, Canada) and
  section, each with a coverage bar and the first articles from each side. *Coverage gaps* lists stories
  where a side was not found in this search; *All 3 sides* lists stories with all three. The search box
  turns the page into results for any topic (`/?q=topic` links work too).
- **Story page** (`/story?id=…&ed=…&t=…`, shareable with *Copy link*): every article on the story by
  side, plus **Arguments across outlets**: up to three articles from each side are read and their
  arguments listed with the exact sentence each came from (see below). If a link outlives the server's
  memory of the story, the page rebuilds it by searching the headline.
- **News feed**: every story or every article for a section or topic, as Google News lists it.
- **Compare** (workbench): search any topic, tick the articles about one event, then compare their
  arguments in a table or read them side by side with quotes highlighted. *Compare in detail* on a story
  page sends that story's articles here.
- **Media ratings**: every outlet's rating with the reason for it, searchable and downloadable.
- **How it works**: the method, its limits, and privacy, in plain language.

Light and dark mode are a switch in the header (remembered per browser). On phones the columns stack,
long columns fold after six articles, and the section list scrolls sideways.

## Ratings (`data/outlet_leans.json`)

Each outlet has one rating: Left, Lean Left, Center, Lean Right, Right, or Unrated. Left + Lean Left go
in *From the Left*, Lean Right + Right in *From the Right*. A rating describes the **outlet's overall
editorial lean within its own country**, never a single article.

- The first time an outlet appears, a background job asks Gemini for a draft. The model must say what
  the rating rests on; only a **known editorial record** can place an outlet on a side. Small local
  outlets, specialist sites (tech, sports, business trade press…), state or official sources and
  aggregators become **Unrated** with a standard reason, so the Center column isn't padded with
  outlets the model couldn't place.
- Drafts show an asterisk (*Lean Right\**) and "AI suggestion, not yet reviewed" until reviewed.
  With editor mode on, the Media ratings page has an editor to change, approve or add outlets. Writes go
  through `leans.editing()`, which reloads the file under a lock so the background job and the editor
  can't overwrite each other.

## Arguments across outlets

1. The story page picks a cross-section: up to 3 articles from each side, one per outlet, topped up from
   Unrated outlets (9 in all). If a site blocks automated reading, the next outlet from the same side is
   tried.
2. Each article's text is fetched and Gemini lists its arguments, each with a **verbatim excerpt**.
3. Code **checks that every excerpt really appears in the text**; anything else is dropped.
4. Equivalent arguments are grouped across articles by position (in favour, against, conditional,
   other concern, background), as many positions as the coverage contains, never forced into two.
5. Articles that still can't be read can be pasted in by hand; the same excerpt check applies.

Optionally say *what* the positions are for or against (e.g. *the RBI's December rate hike*); left
empty, it is detected from the headlines and shown. Cost: Gemini Flash-Lite has a free tier; on the paid
tier ~10 articles cost about $0.01–0.02. Results are cached per article and model.

## How it works

```
Google News RSS ─► google_news.py ─┐
GDELT (opt-in)  ─► gdelt.py ───────┼─► pipeline.run_search ─► stories.py (stories) ─► balance.py ◄── leans.py
NewsAPI (opt)   ─► newsapi.py ─────┘                                                  (Left/Center/Right)
                                                                                          │
app.py (theme, nav, footer) ─► views/home.py · feed.py ─► views/story.py ─► views/compare.py
                                                              └► article_text.py ─► arguments.py + llm.py
```

- `news_compare/` has no Streamlit imports, so an API or an agent can reuse it as-is. `views/` is the
  site; `views/ui.py` is the design system (palette, CSS, cards, columns, chips).
- Speed: headlines are cached for 10 minutes and served for up to 3 hours while one background thread
  refreshes them (`cache.SWRCache`), and the default front page is loaded when the server starts. The
  first 20 stories are widened in parallel by searching their headlines (Google's own clusters carry only
  ~5 articles). New outlets are rated in the background, never while the reader waits.
- Story grouping for topic searches (`stories.cluster_by_headline`) is average-linkage clustering on
  headline words, ignoring the topic's own words. It can still join or split events, which is why the
  Compare page asks you to check the selection.

## What the APIs actually return (checked live, Dec 2026)

| Source | Fields we get | Snippet? | Time field means | Gotchas |
|---|---|---|---|---|
| GDELT DOC 2.0 (`mode=artlist`) | url, title, seendate, domain, language, sourcecountry, socialimage | **No** | when GDELT *first saw* it | 15–25 s responses; 429 with a plain-text body (stricter than the documented 1 per 5 s); query errors come back as HTTP 200 plain text; `{}` when nothing matches |
| Google News RSS | title ("Headline - Outlet"), link, pubDate, source name + homepage | **No** (description just repeats the title) | published | link is a `news.google.com` redirect; personal, non-commercial use only |
| NewsAPI `/v2/everything` | title, url, source, publishedAt, description, content (~200 chars) | Yes, short | published | **untested here** (no key yet); check the free tier's current terms |

No source returns article bodies, so the publisher's page is fetched **only for articles being
analysed**. Google redirect links are resolved first with `googlenewsdecoder` (an undocumented Google
endpoint, best-effort). Paywalls, 403 blocks and JS-only pages fail, and the UI says so.

## Ground rules → where they live in the code

| Rule | Implementation |
|---|---|
| No forced two sides | Three columns plus Unrated; arguments grouped by however many positions exist |
| No ranking or bias scores | Outlets are never ranked or scored; ratings describe outlets, not articles; articles keep the story's own order |
| Every item links to a URL | Articles without a URL are dropped at parse time; every card links out; exports include URLs |
| Detection ≠ verification | The excerpt check proves where an argument came from, not that it's true; `attribution.DISCLAIMER` is shown with every analysis and stored in exports |
| Absence ≠ evidence | "Not found in this search" everywhere; gap badges only once 3+ articles are rated (`balance.GAP_MIN_RATED`); retrieval-limits note; tested in `test_retrieval_note_wording` |
| Same-event only | Stories come from Google's clusters plus close headline matches; on Compare you tick articles yourself |

## Privacy

No accounts, ads or analytics. Outlet icons load from Google's favicon service (the outlet's domain is
all it receives). Article text goes to Google's Gemini API only when someone presses *Find the
arguments* or new outlets are rated (outlet names only).

## Known limitations

- Ratings are judgement calls and AI drafts can be wrong, especially for regional outlets; every rating
  shows its reason and review status.
- GDELT is often slow or rate-limited (off by default). Failed searches aren't cached, so retrying works.
- Quote detection is English-only regex: expect false positives ("says" in a hypothetical) and misses.
- The model can miss arguments or summarise them imperfectly; the verbatim excerpt is the ground truth.
  "Not found" only covers the text that could be extracted (paywalls; long articles truncated at 20k chars).
- Outlets are matched by name, so two papers with the same name in different countries share a rating.

## Live smoke test

`.venv\Scripts\python scripts\smoke_search.py` runs the search over 15 kinds of topics (Indian policy,
business, international, single words, long sentences, nonsense, blank) and flags crashes, empty
results, missing fields and low headline relevance. On 12 Dec 2026 every real topic returned results in
about 1–3 s; ~78% of articles were readable automatically, and 4% of Gemini's items were dropped by the
excerpt check.

## Next steps

1. Review the remaining AI-drafted ratings.
2. Cross-language coverage (Hindi/Tamil editions of Google News; GDELT is multilingual).
3. Store stories (SQLite) so pages and links survive restarts without a rebuild.
