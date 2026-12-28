"""The doctor's summary never states an unproven line, and Gemini can never write a dose. No network."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from mandu_check.summary import build, fill, summarise  # noqa: E402


def line(n, name, strength="500", decision="accept", **o):
    return {"line": n, "decision": decision, "reasons": o.pop("reasons", []),
            "medicine": {"name": name, "strength": strength, "unit": "mg", "frequency": "1-0-1",
                         "duration_days": 5, "food_timing": "after_food", **o}}


PAGES = [
    {"name": "old-1", "lines": [line(1, "Paracetamol"), line(2, "Metformin"),
                                line(3, "Amlodipine", "5", "review", reasons=["strength missing"])]},
    {"name": "old-2", "lines": [line(1, "Metformin", "850"), line(2, "Ibuprofen", "400", "left_out"),
                                line(3, "Atorvastatin", None)]},
]


class Fake:
    key, model = "x", "fake"

    def __init__(self, *sentences, error=None):
        self.raw, self.error, self.seen = json.dumps({"sentences": sentences}), error, None

    def ask(self, medicines):
        self.seen = medicines
        if self.error:
            raise self.error
        return self.raw


def test_only_proven_lines_become_facts():
    r = build(PAGES)
    assert [m["name"] for m in r["medicines"]] == ["Metformin", "Paracetamol"]
    assert [m["differs"] for m in r["medicines"]] == [True, False]
    # Doubted, and accepted but incomplete: both stay open. Left out: gone.
    assert [(o["page"], o["looks_like"]) for o in r["open"]] == [("old-1", "Amlodipine"), ("old-2", "Atorvastatin")]
    assert not r["complete"] and "Ibuprofen" not in json.dumps(r)
    assert not build([{"name": "blurred", "lines": []}])["complete"]


def test_age_only_adds_care():
    child, adult = build(PAGES, 17), build(PAGES, 18)
    assert not child["medicines"] and len(child["open"]) == 5 and not child["complete"]
    assert adult["medicines"] == build(PAGES)["medicines"] and adult["care"] == "adult"
    assert build(PAGES, 65)["care"] == "older" and build(PAGES)["care"] == "unknown" and build(PAGES, 0)["care"] == "child"
    ok = [{"name": "p", "lines": [line(1, "Paracetamol", decision="confirmed")]}]
    assert build(ok, 4)["complete"]


def test_only_proven_lab_rows_become_results():
    def row(n, decision="accept", status="above", **o):
        return {"line": n, "decision": decision, "status": status, "test": "TSH", "reasons": [],
                "as_read": {"test": "TSH", "result": "9.10", "unit": "uIU/mL", "range": "0.40 - 4.00", **o}}
    labs = [{"name": "lab", "lines": [row(1), row(2, "review"), row(3, result=None), row(4, status=None)]}]
    r = build([], 40, labs)
    assert [(x["line"], x["result"], x["status"]) for x in r["lab_results"]] == [(1, "9.10", "above")]
    assert [o["line"] for o in r["open"]] == [2, 3, 4] and not r["complete"]
    high = build([], 40, [{"name": "lab", "lines": [row(1, "review", None, result="9.10 H"), row(2, status="within"), row(3)]}])
    assert high["open"][0]["looks_like"] == "TSH, read as 9.10 H uIU/mL" and high["lab_open"] == 1
    assert [x["status"] for x in high["lab_results"]] == ["above", "within"]  # abnormal first
    assert not build([], 9, labs)["lab_results"]  # under 18 a person checks that the range fits the age
    assert build([], 40, [{"name": "blurred", "lines": []}])["unread_pages"] == ["blurred"]


def test_every_lab_fact_through_the_api_is_true():
    """All 40 saved lab test pages: checked and summarised by the API, compared with what is printed."""
    import os
    os.environ["MANDU_BACKEND"] = "cached"
    os.environ.pop("GEMINI_API_KEY", None)
    from fastapi.testclient import TestClient
    from api import app as api
    from mandu_check import lab
    client, pages, truth = TestClient(api.app), [], {}
    for c in lab.sample_pages():
        res = client.post("/v1/check?profile=lab_report", files={"file": ("p.jpg", (lab.DATA / c["image"]).read_bytes(), "image/jpeg")})
        assert res.status_code == 200, res.text
        pages.append({"name": c["id"], "lines": res.json()["lines"]})
        truth.update({(c["id"], t["test"]): t for t in c["rows"]})
    facts = 0
    for i in range(0, 40, 20):
        res = client.post("/v1/summary", json={"labs": pages[i:i + 20]})
        assert res.status_code == 200, res.text
        for r in res.json()["lab_results"]:
            t = truth[(r["page"], r["test"])]
            assert not t["unreadable"] and all(r[f] == t[f] for f in ("result", "unit", "range", "status")), (r, t)
            facts += 1
    assert (len(pages), facts) == (40, 212), (len(pages), facts)


def test_good_answer_is_filled_from_checked_text():
    g = Fake("Commonly used for diabetes: {M1}.", "Commonly used for fever: {M2}.")
    r = summarise(PAGES, g)
    assert r["ai"]["used"], r["ai"]
    assert "500 mg" in r["ai"]["sentences"][0] and "850 mg" in r["ai"]["sentences"][0]
    assert "Amlodipine" not in json.dumps(g.seen)


def test_bad_answers_are_thrown_away():
    meds = build(PAGES)["medicines"]
    for bad in (["{M1} only."], ["{M1} {M2} {M3}"], ["{M1} {M1} {M2}"], ["{M1} 500 and {M2}"], ["{M1} \u0c6b {M2}"],
                ["{M1}, {M2} and amlodipine"], ["{M1} twice daily, {M2}"], []):
        try:
            fill(json.dumps({"sentences": bad}), meds)
        except ValueError:
            continue
        raise AssertionError(bad)
    for raw in ("not json", "[]", '{"sentences": [1]}'):
        try:
            fill(raw, meds)
        except ValueError:
            continue
        raise AssertionError(raw)


def test_facts_survive_a_failed_or_missing_gemini():
    for g in (None, Fake(error=OSError("down")), Fake("wrong")):
        r = summarise(PAGES, g)
        assert not r["ai"]["used"] and r["ai"]["why_not"] and len(r["medicines"]) == 2


def test_every_fact_on_the_test_pages_is_true():
    """End to end on real Patram outputs, through the API: 75 pages, 20 at a time."""
    import os
    os.environ["MANDU_BACKEND"] = "cached"
    os.environ.pop("GEMINI_API_KEY", None)
    from fastapi.testclient import TestClient
    from api import app as api
    from mandu_check.pipeline import check_prescription
    client, pages, truth = TestClient(api.app), [], {}
    for c in api.ground_truth().values():
        if c["split"] == "test":
            data = (ROOT / "data" / "synth" / c["image"]).read_bytes()
            r = api.add_truth(check_prescription(api.backend(), None, data, api.thresholds()))
            pages.append({"name": c["id"], "lines": r["lines"]})
            truth.update({(c["id"], x["line"]): x["truth"]["correct"] for x in r["lines"]})
    facts = still_open = 0
    for i in range(0, len(pages), 20):
        res = client.post("/v1/summary", json={"pages": pages[i:i + 20]})
        assert res.status_code == 200, res.text
        for m in res.json()["medicines"]:
            assert all(truth[(e["page"], e["line"])] for e in m["entries"]), m
            facts += len(m["entries"])
        still_open += len(res.json()["open"])
    assert (facts, still_open) == (193, 78), (facts, still_open)
    assert client.post("/v1/summary", json={"pages": []}).status_code == 422


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)