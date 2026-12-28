"""Lab report checks. python tests/test_lab.py"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mandu_check import lab

ROW = {"test": "Haemoglobin", "result": "10.4", "unit": "g/dL", "range": "12.0 - 16.0", "flag": "L", "unclear": []}
SAME = {"text": "10.4 | g/dL | 12.0 - 16.0", "min_prob": 0.99}


def decide(second=SAME, level="full", **change):
    return lab.check_row({**ROW, **change}, second, level, 0.7)


def test_reading_text():
    assert lab.number("2,50,000") == 250000 and lab.number("4.50") == 4.5
    for bad in ("", None, "<0.5", "4.", ".5", "1O.4", "10 4", "Positive", "-3", "1,2", "१२"):
        assert lab.number(bad) is None, bad
    assert lab.limits("12.0 - 16.0") == (12, 16, True) and lab.limits("4,000 to 11,000") == (4000, 11000, True)
    assert lab.limits("< 200") == (None, 200, False) and lab.limits("up to 40") == (None, 40, True)
    for bad in ("", None, "16 - 12", "M: 13-17 F: 12-15", "12", "- 16"):
        assert lab.limits(bad) is None, bad
    assert lab.status(200, (None, 200, False)) == "above" and lab.status(40, (None, 40, True)) == "within"
    assert lab.test_name("hb") == "Haemoglobin" and lab.test_name("Bilirubin") is None


def test_accepts_only_a_proven_row():
    d = decide()
    assert d["decision"] == "accept" and d["status"] == "below", d
    for change in ({"test": "Hbb"}, {"result": None}, {"result": "10,4"}, {"unit": "mg/dL"}, {"range": None}, {"flag": ""},
                   {"flag": "H"}, {"flag": "?"}, {"unclear": ["result"]}, {"result": "104", "flag": "H"}, {"result": "1.04"}):
        assert decide(**change)["decision"] == "review", change


def test_second_reading_must_agree_and_be_confident():
    for text in ("", "UNCLEAR", "10.4", "14.0 | g/dL | 12.0 - 16.0", "10.4 | mg/dL | 12.0 - 16.0", "10.4 | g/dL | 13.0 - 17.0"):
        assert decide({"text": text, "min_prob": 1.0})["decision"] == "review", text
    assert decide({**SAME, "min_prob": 0.5})["decision"] == "review"
    assert decide(None)["decision"] == "review"
    assert decide(None, level="rules")["decision"] == "accept"


def test_same_test_twice_goes_to_a_person():
    text = json.dumps({"tests": [ROW, ROW]})
    assert [d["decision"] for d in lab.check_page({"read": {"text": text}, "second": {"0": SAME, "1": SAME}}, "full", 0.7)] == ["review"] * 2
    assert lab.parse("no json") == [] and lab.parse('{"tests": "x"}') == []


def test_truth_passes_its_own_checks():
    """A perfect reading of every page is accepted, except the rows made unreadable."""
    class Perfect:
        def ask(self, case, prompt, max_new_tokens=0):
            rows = case["rows"]
            if prompt == lab.PROMPT:
                text = json.dumps({"tests": [{**r, "result": None if r["unreadable"] else r["result"],
                                              "flag": {"above": "H", "below": "L"}.get(r["status"])} for r in rows]})
            else:
                r = next(r for r in rows if f"row for {r['test']} in" in prompt)
                text = f"{r['result']} | {r['unit']} | {r['range']}"
            return {"text": text, "min_prob": 1.0}

    cases = lab._jsonl(lab.DATA / "ground_truth.jsonl")
    assert len(cases) == 44 and sum(c["split"] == "test" for c in cases) == 40
    for c in cases:
        rec, truth = lab.read_page(Perfect(), c), {r["test"]: r for r in c["rows"]}
        for d, row, r in zip(lab.check_page(rec, "full", lab.frozen_limit()), lab.parse(rec["read"]["text"]), c["rows"]):
            assert (d["decision"] == "accept") == (not r["unreadable"]), (c["id"], r, d)
            assert d["decision"] == "review" or lab.is_true(d, row, truth)


if __name__ == "__main__":
    for name, f in list(globals().items()):
        if name.startswith("test_"):
            f()
            print("ok", name)
