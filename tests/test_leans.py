from datetime import datetime, timezone

from news_compare import balance, google_news, leans
from news_compare.leans import LeanTable
from news_compare.models import Article
from news_compare.stories import Story


def art(title, outlet, url=None):
    return Article(source_api="google_news", url=url or f"https://news.google.com/rss/articles/{abs(hash((title, outlet)))}",
                   title=title, outlet_domain="", outlet_name=outlet,
                   time=datetime(2026, 12, 13, tzinfo=timezone.utc))


class FakeLLM:
    model = "fake-model"

    def __init__(self, reply):
        self.reply, self.prompts = reply, []

    def generate_json(self, prompt, schema, system=None):
        self.prompts.append(prompt)
        return self.reply


def test_table_set_get_and_roundtrip(tmp_path):
    p = tmp_path / "leans.json"
    t = LeanTable(p)
    assert t.get("The Hindu") is None and t.side_of("The Hindu") is None
    t.set("The Hindu", "lean_left", reason="r", country="India")
    t.set("Republic World", "right", status="draft", source="gemini:x")
    t.save()
    t2 = LeanTable(p)
    e = t2.get("  the HINDU ")  # keys ignore case and spacing
    assert (e.lean, e.status, e.source, e.country) == ("lean_left", "approved", "you", "India")
    assert t2.side_of("The Hindu") == "left" and t2.side_of("Republic World") == "right"
    assert t2.get("Republic World").status == "draft"


def test_unknown_lean_is_unrated_and_bad_values_rejected(tmp_path):
    t = LeanTable(tmp_path / "x.json")
    t.set("PIB", "unknown")
    assert t.side_of("PIB") is None
    try:
        t.set("X", "far_left")
        assert False, "should reject"
    except ValueError:
        pass


def test_missing_skips_known_and_duplicates(tmp_path):
    t = LeanTable(tmp_path / "x.json")
    t.set("BBC", "center")
    t.set("Aggregator", "unknown")  # looked at already: not missing
    assert t.missing(["BBC", "NDTV", "ndtv ", "Aggregator", ""]) == ["NDTV"]


def test_corrupt_lean_in_file_becomes_unknown(tmp_path):
    p = tmp_path / "x.json"
    p.write_text('{"outlets": {"foo": {"name": "Foo", "lean": "extreme"}}}', encoding="utf-8")
    assert LeanTable(p).get("Foo").lean == "unknown"


def test_draft_leans_marks_drafts_and_ignores_unasked_names():
    llm = FakeLLM({"outlets": [
        {"name": "the hindu", "lean": "center", "reason": "x", "country": "India"},
        {"name": "Not Asked", "lean": "left", "reason": "y"},
        {"name": "NDTV", "lean": "very_left", "reason": "z"},
    ]})
    drafts, err = leans.draft_leans(llm, ["The Hindu", "NDTV"])
    assert err is None
    by = {d.name: d for d in drafts}
    assert set(by) == {"The Hindu", "NDTV"}            # original spelling kept, extra name dropped
    assert by["The Hindu"].status == "draft" and by["The Hindu"].source == "gemini:fake-model"
    assert by["NDTV"].lean == "unknown"                 # invalid value never becomes a side
    assert "The Hindu" in llm.prompts[0]


def test_balance_buckets_by_side(tmp_path):
    t = LeanTable(tmp_path / "x.json")
    t.set("L", "left"); t.set("LL", "lean_left"); t.set("C", "center"); t.set("R", "lean_right")
    s = Story([art("a", "L"), art("b", "LL"), art("c", "C"), art("d", "R"), art("e", "Nobody")])
    b = balance.balance(s, t)
    assert b.counts == {"left": 2, "center": 1, "right": 1, "unrated": 1}
    assert b.sides_covered == 3
    t.set("R", "unknown")
    assert balance.balance(s, t).sides_covered == 2


def test_wider_query_uses_content_words_in_order():
    assert balance.wider_query("The President gives assent to the Delimitation Bill, says report") == \
        "president gives assent delimitation bill"


def test_expand_story_adds_same_story_results_only(monkeypatch):
    lead = art("President Murmu gives assent to Delimitation Bills on women's reservation", "The Hindu")
    s = Story([lead, art("Related item from Google", "BBC")], grouped_by="google", rank=3)
    found = [
        art("President gives assent to Delimitation Bills linked to women's reservation", "India Today"),
        art("Cricket: India beat Sri Lanka in first ODI", "ESPN"),
        art("Related item from Google", "BBC"),  # duplicate of an article we already have
    ]
    monkeypatch.setattr(google_news, "search", lambda *a, **k: found)
    out = balance.expand_story(s, "India")
    assert [a.outlet_label for a in out.articles] == ["The Hindu", "BBC", "India Today"]
    assert out.added == 1 and out.rank == 3 and out.grouped_by == "google"


def test_expand_story_survives_search_failure(monkeypatch):
    s = Story([art("President Murmu gives assent to Delimitation Bills", "The Hindu")])

    def boom(*a, **k):
        raise RuntimeError("down")
    monkeypatch.setattr(google_news, "search", boom)
    assert balance.expand_story(s) is s
