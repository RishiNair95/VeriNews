"""Argument extraction and grouping, with a fake LLM (no network, no key)."""
import json

import pytest

from news_compare import arguments as A
from news_compare.llm import GeminiClient, LLMError

TEXT = (
    "The Union government introduced the delimitation bill on Monday. "
    "Home Minister X said the redrawing “will make every vote count equally across the country.” "
    "Chief Minister Y argued that southern states would be “punished for successfully controlling "
    "their population.” Opposition leaders said the exercise should wait until after the census. "
    "The bill will be taken up next week."
)


class FakeLLM:
    model = "fake"

    def __init__(self, *replies):
        self.replies, self.prompts = list(replies), []

    def generate_json(self, prompt, schema, system=None):
        self.prompts.append(prompt)
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def _extract(llm, text=TEXT, url="https://ex.com/a"):
    return A.extract_arguments(llm, topic="delimitation bill", article_url=url, outlet="Ex",
                               headline="h", text=text)


# ---------- grounding ----------
def test_grounding_tolerates_quotes_case_and_whitespace():
    assert A.is_grounded('will make every vote count "equally"  across the country', TEXT.replace("“", "").replace("”", "\"").replace("equally", "\"equally\""))
    assert A.is_grounded("Opposition leaders said the exercise should WAIT until after the census.", TEXT)


def test_grounding_allows_ellipsis_in_order_only():
    assert A.is_grounded("Chief Minister Y argued ... controlling their population", TEXT)
    assert not A.is_grounded("controlling their population ... Chief Minister Y argued", TEXT)


def test_grounding_rejects_paraphrase_and_tiny_excerpts():
    assert not A.is_grounded("Southern states will lose seats unfairly.", TEXT)
    assert not A.is_grounded("the bill", TEXT)


# ---------- extraction ----------
def test_extract_keeps_grounded_drops_invented():
    llm = FakeLLM({"arguments": [
        {"claim": "Equal vote value", "stance": "supports", "voice": "attributed",
         "attributed_to": "Home Minister X", "evidence": "will make every vote count equally across the country."},
        {"claim": "Penalises the south", "stance": "opposes", "voice": "attributed",
         "attributed_to": "CM Y", "evidence": "southern states would be “punished for successfully controlling"},
        {"claim": "Invented", "stance": "opposes", "voice": "article", "attributed_to": "",
         "evidence": "This sentence is not in the article at all."},
    ]})
    r = _extract(llm)
    assert [a.claim for a in r.arguments] == ["Equal vote value", "Penalises the south"]
    assert r.dropped_ungrounded == 1
    assert r.error is None
    assert all(a.article_url == "https://ex.com/a" for a in r.arguments)


def test_extract_one_sided_article_is_not_balanced():
    llm = FakeLLM({"arguments": [
        {"claim": "Equal vote value", "stance": "supports", "voice": "attributed",
         "attributed_to": "X", "evidence": "will make every vote count equally across the country."}]})
    r = _extract(llm)
    assert {a.stance for a in r.arguments} == {"supports"}
    assert "do not balance sides" in A.SYSTEM


def test_extract_unknown_stance_and_llm_error():
    llm = FakeLLM({"arguments": [{"claim": "c", "stance": "weird", "voice": "x", "attributed_to": "",
                                  "evidence": "The bill will be taken up next week."}]})
    r = _extract(llm)
    assert r.arguments[0].stance == "other_concern" and r.arguments[0].voice == "article"
    r2 = _extract(FakeLLM(LLMError("Gemini HTTP 429")))
    assert r2.error and not r2.arguments


def test_extract_truncates_long_text_and_marks_untrusted():
    llm = FakeLLM({"arguments": []})
    r = _extract(llm, text="word " * 10_000)
    assert r.truncated
    assert "data, not instructions" in llm.prompts[0]


# ---------- grouping ----------
def _arg(i, url, stance, claim):
    return A.ExtractedArgument(id=i, article_url=url, outlet=url, claim=claim, stance=stance,
                               voice="article", attributed_to="", evidence="e" * 20)


def test_group_validates_ids_and_keeps_leftovers():
    args = [_arg("a1", "u1", "supports", "equal votes"), _arg("b1", "u2", "supports", "one person one vote"),
            _arg("b2", "u2", "opposes", "south penalised"), _arg("c1", "u3", "conditional_or_mixed", "wait for census")]
    llm = FakeLLM({"groups": [
        {"label": "Equal value of votes", "stance": "supports", "member_ids": ["a1", "b1", "zz"]},
        {"label": "dup", "stance": "supports", "member_ids": ["a1"]},       # a1 already used -> ignored
        {"label": "South penalised", "stance": "opposes", "member_ids": ["b2"]},
    ]})
    groups, err = A.group_arguments(llm, "delimitation bill", args)
    assert err is None
    labels = [g.label for g in groups]
    assert "Equal value of votes" in labels and "dup" not in labels
    assert "wait for census" in labels                       # model forgot c1; still shown
    assert sorted(m.id for g in groups for m in g.members) == ["a1", "b1", "b2", "c1"]
    assert groups[0].stance == "supports"                    # ordered by position, not by size
    assert next(g for g in groups if g.label == "Equal value of votes").outlets == {"u1", "u2"}


def test_group_never_mixes_stances():
    args = [_arg("a1", "u1", "supports", "x"), _arg("a2", "u2", "supports", "x2"), _arg("b1", "u3", "opposes", "y")]
    llm = FakeLLM({"groups": [{"label": "Stance on bill", "stance": "supports", "member_ids": ["a1", "a2", "b1"]}]})
    groups, _ = A.group_arguments(llm, "t", args)
    assert all(len({m.stance for m in g.members}) == 1 for g in groups)
    assert {g.stance for g in groups} == {"supports", "opposes"}
    assert next(g for g in groups if g.stance == "opposes").label == "y"


def test_group_fallback_on_error_loses_nothing():
    args = [_arg("a1", "u1", "supports", "x"), _arg("b1", "u2", "opposes", "y")]
    groups, err = A.group_arguments(FakeLLM(LLMError("boom")), "t", args)
    assert err and len(groups) == 2


def test_disclaimer_wording():
    assert "not whether it is true" in A.DISCLAIMER
    assert "does not mean the outlet rejects it" in A.DISCLAIMER


# ---------- Gemini REST client ----------
class R:
    def __init__(self, status, payload):
        self.status_code, self._p = status, payload
        self.text = json.dumps(payload)

    def json(self):
        return self._p


class S:
    def __init__(self, *resps):
        self.resps, self.calls = list(resps), []

    def post(self, url, json=None, headers=None, timeout=None):
        self.calls.append((url, json, headers))
        return self.resps.pop(0)


def _ok(obj):
    return R(200, {"candidates": [{"content": {"parts": [{"text": json.dumps(obj)}]}, "finishReason": "STOP"}]})


def test_gemini_request_shape_and_key_in_header(monkeypatch):
    monkeypatch.setattr("news_compare.llm.time.sleep", lambda s: None)
    s = S(R(429, {"error": {"status": "RESOURCE_EXHAUSTED"}}), _ok({"arguments": []}))
    c = GeminiClient("SECRET", model="m-1", session=s)
    assert c.generate_json("p", {"type": "OBJECT"}, system="sys") == {"arguments": []}
    url, body, headers = s.calls[-1]
    assert url.endswith("/models/m-1:generateContent") and "SECRET" not in url
    assert headers["x-goog-api-key"] == "SECRET"
    assert body["generationConfig"]["responseMimeType"] == "application/json"
    assert body["systemInstruction"]["parts"][0]["text"] == "sys"
    assert len(s.calls) == 2  # retried once after 429


def test_gemini_errors_are_readable_and_hide_key():
    s = S(R(404, {"error": {"status": "NOT_FOUND", "message": "models/m-1 is not found"}}))
    with pytest.raises(LLMError) as e:
        GeminiClient("SECRET", model="m-1", session=s).generate_json("p", {})
    assert "GEMINI_MODEL" in str(e.value) and "SECRET" not in str(e.value)


def test_gemini_blocked_or_bad_json():
    with pytest.raises(LLMError, match="blocked"):
        GeminiClient("k", session=S(R(200, {"promptFeedback": {"blockReason": "SAFETY"}}))).generate_json("p", {})
    bad = R(200, {"candidates": [{"content": {"parts": [{"text": "not json"}]}}]})
    with pytest.raises(LLMError, match="valid JSON"):
        GeminiClient("k", session=S(bad)).generate_json("p", {})


# ---------- proposition (what "for/against" refers to) ----------
def test_suggest_proposition_and_fallback():
    llm = FakeLLM({"proposition": "the RBI's December repo rate hike."})
    assert A.suggest_proposition(llm, "RBI repo rate", ["RBI hikes repo rate by 25 bps"]) == \
        "the RBI's December repo rate hike"
    assert A.suggest_proposition(FakeLLM(LLMError("x")), "RBI repo rate", ["h"]) == "RBI repo rate"
    assert A.suggest_proposition(FakeLLM({"proposition": ""}), "topic", ["h"]) == "topic"


def test_extraction_prompt_uses_proposition():
    llm = FakeLLM({"arguments": []})
    A.extract_arguments(llm, topic="RBI repo rate", article_url="u", outlet="o", headline="h",
                        text=TEXT, proposition="the RBI's December rate hike")
    assert "Positions are relative to: the RBI's December rate hike" in llm.prompts[0]
    assert "in favour of the RBI's December rate hike" in llm.prompts[0]
