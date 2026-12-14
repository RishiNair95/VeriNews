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


def test_draft_leans_only_a_known_record_places_an_outlet_on_a_side():
    llm = FakeLLM({"outlets": [
        {"name": "Reuters", "basis": "known_editorial_record", "lean": "center", "reason": "Wire service."},
        {"name": "KXYZ 7", "basis": "no_known_record", "lean": "center", "reason": "Local station, neutral."},
        {"name": "State Agency", "basis": "state_or_official", "lean": "right", "reason": "Official line."},
        {"name": "Yahoo", "basis": "aggregator_or_platform", "lean": "center", "reason": "Aggregator."},
        {"name": "Gadget Blog", "basis": "made_up_value", "lean": "lean_left", "reason": "?"},
    ]})
    by = {d.name: d for d in leans.draft_leans(llm, ["Reuters", "KXYZ 7", "State Agency", "Yahoo",
                                                      "Gadget Blog"])[0]}
    assert by["Reuters"].lean == "center" and by["Reuters"].reason == "Wire service."
    assert all(by[n].lean == "unknown" for n in ["KXYZ 7", "State Agency", "Yahoo", "Gadget Blog"])
    assert by["State Agency"].reason == leans.UNRATED_BASES["state_or_official"]   # standard wording


def test_draft_leans_skipped_outlets_become_unknown_but_failed_batches_dont():
    drafts, err = leans.draft_leans(FakeLLM({"outlets": [{"name": "BBC", "lean": "center", "reason": "x"}]}),
                                    ["BBC", "Tiny Blog"])
    assert err is None
    by = {d.name: d for d in drafts}
    assert by["BBC"].lean == "center" and by["Tiny Blog"].lean == "unknown"  # looked at: not asked again

    class Down(FakeLLM):
        def generate_json(self, *a, **k):
            raise leans.LLMError("429")
    drafts, err = leans.draft_leans(Down(None), ["BBC"])
    assert drafts == [] and "429" in err                                      # retried on a later visit


def test_editing_reloads_so_concurrent_changes_survive(tmp_path):
    p = tmp_path / "x.json"
    with leans.editing(p) as t:
        t.set("BBC", "center")
    stale = LeanTable(p)                       # someone loaded the table earlier...
    with leans.editing(p) as t:                # ...then a background job added an outlet
        t.set("Reuters", "center", status="draft", source="gemini:x")
    with leans.editing(p) as t:                # an edit applied through editing() keeps both
        t.set("BBC", "lean_left", reason="test")
    final = LeanTable(p)
    assert final.get("Reuters") is not None and final.get("BBC").lean == "lean_left"
    assert stale.get("Reuters") is None


def test_gaps_need_enough_rated_coverage(tmp_path):
    t = LeanTable(tmp_path / "x.json")
    t.set("L", "left"); t.set("C1", "center"); t.set("C2", "center"); t.set("C3", "center")
    two = balance.balance(Story([art("a", "C1"), art("b", "C2")]), t)
    assert two.gaps == []                                    # too little to say anything
    b = balance.balance(Story([art("a", "C1"), art("b", "C2"), art("c", "L"), art("d", "X")]), t)
    assert b.gaps == ["right"] and b.rated == 3


def test_pick_sample_one_per_outlet_per_side_topped_up_from_unrated(tmp_path):
    t = LeanTable(tmp_path / "x.json")
    for n, lean in [("L1", "left"), ("L2", "lean_left"), ("C1", "center"), ("C2", "center"),
                    ("C3", "center"), ("C4", "center"), ("R1", "right")]:
        t.set(n, lean)
    arts = [art("l1", "L1"), art("l1 again", "L1"), art("l2", "L2"), art("c1", "C1"), art("c2", "C2"),
            art("c3", "C3"), art("c4", "C4"), art("r1", "R1"), art("u1", "U1"), art("u1b", "U1"), art("u2", "U2")]
    sample = balance.pick_sample(balance.balance(Story(arts), t), per_side=3, total=8)
    assert [a.outlet_label for a in sample] == ["L1", "L2", "C1", "C2", "C3", "R1", "U1", "U2"]


def test_sample_plan_keeps_spare_outlets_for_blocked_sites(tmp_path):
    t = LeanTable(tmp_path / "x.json")
    for i in range(1, 6):
        t.set(f"L{i}", "left")
    t.set("C1", "center")
    arts = [art(f"l{i}", f"L{i}") for i in range(1, 6)] + [art("c", "C1"), art("u", "U1")]
    (left, nl), (center, nc), (right, nr), (unrated, nu) = balance.sample_plan(
        balance.balance(Story(arts), t), per_side=3, total=9, depth=4)
    assert [a.outlet_label for a in left] == ["L1", "L2", "L3", "L4"] and nl == 3   # one spare beyond 3
    assert (nc, nr, nu) == (1, 0, 1) and right == []


def test_rebuild_story_finds_headline_and_groups_around_it(monkeypatch):
    want = "President Murmu gives assent to Delimitation Bills on women's reservation"
    found = [
        art("Cricket: India beat Sri Lanka in first ODI", "ESPN"),
        art("President Murmu gives assent to Delimitation Bills on women's reservation", "The Hindu"),
        art("President gives assent to Delimitation Bills linked to women's reservation", "India Today"),
    ]
    monkeypatch.setattr(google_news, "search", lambda *a, **k: found)
    s = balance.rebuild_story(want, "India")
    assert [a.outlet_label for a in s.articles] == ["The Hindu", "India Today"]
    monkeypatch.setattr(google_news, "search", lambda *a, **k: found[:1])
    assert balance.rebuild_story(want, "India") is None          # nothing close enough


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
