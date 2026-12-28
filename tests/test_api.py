"""The site must show the same decisions eval.py scores. Run with `python tests/test_api.py` or pytest."""
import os
import sys
from collections import defaultdict
from pathlib import Path

os.environ["MANDU_BACKEND"] = "cached"
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import eval as scoring  # noqa: E402
from api import app as api  # noqa: E402
from mandu_check.checker import Thresholds, check_line  # noqa: E402
from mandu_check.pipeline import check_prescription  # noqa: E402


def test_site_matches_eval():
    b, thr = api.backend(), api.thresholds()
    cases = [c for c in api.ground_truth().values() if c["split"] == "test"]
    p2 = defaultdict(dict)
    for (page, line, field), r in b.p2.items():
        p2[(page, line)][field] = r
    want, *_ = scoring.score(cases, b.p1, p2, thr)
    for tier, langs in scoring.score.by_language.items():  # the language split adds up to the headline
        for key in ("accept", "review", "silent_errors"):
            assert sum(c[key] for c in langs.values()) == want[tier][key], (tier, key)
    got = {"raw": [0, 0], "full": [0, 0]}
    for c in cases:
        data = (ROOT / "data" / "synth" / c["image"]).read_bytes()
        for x in api.add_truth(check_prescription(b, None, data, thr))["lines"]:
            for tier, key in (("raw", "raw_decision"), ("full", "decision")):
                if x[key] == "accept":
                    got[tier][0] += 1
                    got[tier][1] += not x["truth"]["correct"]
    for tier in got:
        assert got[tier] == [want[tier]["accept"], want[tier]["silent_errors"]], (tier, got[tier], want[tier])


def test_low_confidence_is_one_reason():
    line = {"name": "Paracetamol", "strength": "650", "unit": "mg", "frequency": "1-0-1", "duration": "5 days",
            "timing": "after food", "crossed_out": False, "unclear_fields": []}
    p2 = {f: {"text": t, "mean_prob": 0.5} for f, t in
          (("strength", "650 mg"), ("frequency", "BD"), ("duration", "5 days"), ("crossed_out", "no"))}
    d = check_line(line, p2, "full", Thresholds())
    assert d["decision"] == "review" and len(d["reasons"]) == 1, d


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
