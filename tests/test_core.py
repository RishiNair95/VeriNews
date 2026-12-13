"""Offline tests: fixtures are real API responses captured Dec 2026. No network."""
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from news_compare import attribution, gdelt, google_news, newsapi
from news_compare.models import Article, SourceError, normalize_domain
from news_compare.pipeline import SearchOptions, dedupe, group_by_outlet, retrieval_note

FIX = Path(__file__).parent / "fixtures"


# ---------- models ----------
@pytest.mark.parametrize("raw,expected", [
    ("https://www.BBC.co.uk/news/x", "bbc.co.uk"),
    ("www.reuters.com", "reuters.com"),
    ("http://example.com:8080/a", "example.com"),
    ("", ""),
])
def test_normalize_domain(raw, expected):
    assert normalize_domain(raw) == expected


# ---------- GDELT ----------
def test_gdelt_parse_real_fixture():
    arts = gdelt.parse_response(json.loads((FIX / "gdelt_artlist.json").read_text(encoding="utf-8")))
    assert arts, "fixture should contain articles"
    for a in arts:
        assert a.url.startswith("http")
        assert a.snippet is None                     # GDELT gives no snippet; don't invent one
        assert a.time_kind == "first seen by GDELT"  # seendate is not publish time
        assert a.time.tzinfo is not None
        assert "www." not in a.outlet_domain


def test_gdelt_empty_and_missing_url():
    assert gdelt.parse_response({}) == []
    assert gdelt.parse_response({"articles": [{"title": "no url"}]}) == []


def test_gdelt_seendate():
    assert gdelt.parse_seendate("20261015T100000Z") == datetime(2026, 10, 15, 10, tzinfo=timezone.utc)
    assert gdelt.parse_seendate("garbage") is None


def test_gdelt_build_query():
    assert gdelt.build_query("climate policy", True, "english") == '"climate policy" sourcelang:english'
    assert gdelt.build_query("climate policy", False, None) == "climate policy"
    assert gdelt.build_query("brexit", True, None) == "brexit"  # single word: no quotes


class FakeResp:
    def __init__(self, status, body, ctype):
        self.status_code, self.text, self.headers = status, body, {"Content-Type": ctype}

    def json(self):
        return json.loads(self.text)


class FakeSession:
    def __init__(self, responses):
        self.responses, self.calls = list(responses), 0

    def get(self, *a, **k):
        self.calls += 1
        return self.responses.pop(0)


@pytest.fixture
def no_sleep(monkeypatch):
    monkeypatch.setattr(gdelt.time, "sleep", lambda s: None)


def test_gdelt_retries_on_429(no_sleep):
    body = (FIX / "gdelt_artlist.json").read_text(encoding="utf-8")
    s = FakeSession([FakeResp(429, "Please limit requests to one every 5 seconds", ""),
                     FakeResp(200, body, "application/json; charset=utf-8")])
    assert gdelt.search("climate policy", session=s)
    assert s.calls == 2


def test_gdelt_gives_up_after_retries(no_sleep):
    s = FakeSession([FakeResp(429, "slow down", "")] * 3)
    with pytest.raises(SourceError, match="rate-limiting"):
        gdelt.search("climate policy", retries=2, session=s)


def test_gdelt_respects_time_budget(no_sleep):
    s = FakeSession([FakeResp(429, "slow down", "")] * 3)
    with pytest.raises(SourceError):
        gdelt.search("climate policy", retries=2, budget_s=1, session=s)
    assert s.calls == 1  # backoff (10 s) exceeds the 1 s budget, so no retry


def test_gdelt_plaintext_query_error(no_sleep):
    s = FakeSession([FakeResp(200, "The specified phrase is too short.", "text/html")])
    with pytest.raises(SourceError, match="too short"):
        gdelt.search("ab cd", session=s)


# ---------- Google News ----------
def test_google_news_parse_real_fixture():
    arts = google_news.parse_feed((FIX / "gnews.xml").read_bytes())
    assert len(arts) == 3
    a = arts[0]
    assert a.outlet_name == "Bloomberg"
    assert a.outlet_domain == "bloomberg.com"
    assert not a.title.endswith("- Bloomberg")   # outlet suffix stripped
    assert a.url_is_redirect and "news.google.com" in a.url
    assert a.snippet is None
    assert a.time.tzinfo is not None


# ---------- NewsAPI ----------
def test_newsapi_parse_skips_removed():
    payload = {"status": "ok", "articles": [
        {"title": "[Removed]", "url": "https://removed.com"},
        {"title": "Real", "url": "https://www.example.com/a", "source": {"name": "Example"},
         "description": "Desc.", "content": "Body…", "publishedAt": "2026-12-01T10:00:00Z"}]}
    arts = newsapi.parse_response(payload)
    assert len(arts) == 1 and arts[0].snippet == "Desc. Body…" and arts[0].outlet_domain == "example.com"


def test_newsapi_requires_key(monkeypatch):
    monkeypatch.delenv("NEWSAPI_KEY", raising=False)
    with pytest.raises(SourceError, match="key"):
        newsapi.search("x")


# ---------- pipeline ----------
def _a(url, domain, t=None):
    return Article(source_api="gdelt", url=url, title="t", outlet_domain=domain, time=t)


def test_dedupe_and_group():
    t1 = datetime(2026, 1, 1, tzinfo=timezone.utc)
    t2 = datetime(2026, 1, 2, tzinfo=timezone.utc)
    arts = [_a("https://z.com/1", "z.com", t1), _a("https://z.com/1/", "z.com"),
            _a("https://a.com/1", "a.com", t1), _a("https://a.com/2", "a.com", t2), _a("https://a.com/3", "a.com")]
    arts = dedupe(arts)
    assert len(arts) == 4
    g = group_by_outlet(arts)
    assert list(g) == ["a.com", "z.com"]                    # alphabetical, not ranked by count
    assert [a.url for a in g["a.com"]][:2] == ["https://a.com/2", "https://a.com/1"]  # newest first, None last


def test_retrieval_note_wording():
    note = retrieval_note(SearchOptions())
    assert "not found in this search" in note
    assert "didn't cover" in note  # we explicitly warn against that inference


# ---------- attribution ----------
def test_detects_quotes_and_attribution():
    text = ('The minister said the plan would cut emissions. Critics were unconvinced. '
            '“This is a disaster for farmers,” one group wrote. Prices rose 3%. '
            'According to the report, output fell.')
    flags = attribution.detect(text)
    kinds = [f.kinds for f in flags]
    assert ["attribution"] in kinds
    assert ["quote", "attribution"] in kinds
    assert len(flags) == 3
    assert not any("Prices rose" in f.sentence for f in flags)


def test_short_quoted_term_not_a_quote():
    assert attribution.detect('The so-called "green" bill passed.') == []


def test_highlight_escapes_html():
    s = 'He said <script>x</script> "hello there friend"'
    flags = attribution.detect(s)
    out = attribution.highlight_html(flags[0].sentence, flags[0].spans)
    assert "<script>" not in out and "&lt;script&gt;" in out and "<mark>said</mark>" in out


def test_disclaimer_says_not_verification():
    assert "not verification" in attribution.DISCLAIMER


# ---------- exact-phrase fallback ----------
def test_exact_phrase_falls_back_to_all_words(monkeypatch):
    from news_compare import pipeline
    from news_compare.pipeline import SearchResult

    def fake_once(topic, o):
        n = 0 if o.exact_phrase else 7
        return SearchResult(topic=topic, options=o,
                            articles=[_a(f"https://x{i}.com/a", f"x{i}.com") for i in range(n)])
    monkeypatch.setattr(pipeline, "_run_once", fake_once)
    r = pipeline.run_search("climate change policy debate in parliament", SearchOptions())
    assert len(r.articles) == 7 and r.notes and "any order" in r.notes[0]
    assert r.options.exact_phrase is True  # reports what the reader asked for


def test_no_fallback_when_exact_has_enough(monkeypatch):
    from news_compare import pipeline
    from news_compare.pipeline import SearchResult
    calls = []

    def fake_once(topic, o):
        calls.append(o.exact_phrase)
        return SearchResult(topic=topic, options=o,
                            articles=[_a(f"https://x{i}.com/a", f"x{i}.com") for i in range(20)])
    monkeypatch.setattr(pipeline, "_run_once", fake_once)
    r = pipeline.run_search("delimitation bill", SearchOptions())
    assert calls == [True] and not r.notes
