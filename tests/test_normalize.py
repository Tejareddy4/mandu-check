"""Run with `python tests/test_normalize.py` or pytest."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from mandu_check import normalize as N  # noqa: E402
from mandu_check.checker import Thresholds, check_line  # noqa: E402
from mandu_check.parse import parse_pass1  # noqa: E402


def test_frequency():
    for text, want in [("1-0-1", "1-0-1"), ("1 - 0 - 1", "1-0-1"), ("1 0 1", "1-0-1"), ("BD", "1-0-1"),
                       ("bd.", "1-0-1"), ("TDS", "1-1-1"), ("OD", "1-0-0"), ("HS", "0-0-1"),
                       ("BD (twice a day)", "1-0-1"), ("0-0-0", None), ("unclear", None), ("weekly", None)]:
        assert N.frequency(text) == want, (text, N.frequency(text))


def test_duration():
    for text, want in [("x 5 days", 5), ("5d", 5), ("for 10 days", 10), ("x 1 week", 7), ("2 weeks", 14),
                       ("x six days", 6), ("", None), (None, None), ("BLANK", None), ("forever", None)]:
        assert N.duration_days(text) == want, (text, N.duration_days(text))


def test_timing():
    for text, want in [("after food", "after_food"), ("A/F", "after_food"), ("(खाने के बाद)", "after_food"),
                       ("భోజనం తర్వాత", "after_food"), ("bhojanam tarvata", "after_food"),
                       ("खाने से पहले", "before_food"), ("B/F", "before_food"), ("", "none"), (None, "none"),
                       ("(A/F)", "after_food"), ("(B/F)", "before_food"), ("()", None), ("(TDS)", None),
                       ("???", None)]:
        assert N.timing(text) == want, (text, N.timing(text))


def test_strength():
    assert N.strength("650", "mg") == ("650", "mg")
    assert N.strength("500mg") == ("500", "mg")
    assert N.strength("60,000 IU") == ("60000", "IU")
    assert N.strength("0.5", "mg") == ("0.5", "mg")
    assert N.strength("UNCLEAR") is None
    assert N.strength("650") is None  # no unit, never guess


def test_checker_rules():
    thr = Thresholds()
    good = {"form": "Tab", "name": "Paracetamol", "strength": "650", "unit": "mg", "frequency": "1-0-1",
            "duration": "5 days", "timing": "after food", "crossed_out": False, "unclear_fields": []}
    assert check_line(good, None, "rules", thr)["decision"] == "accept"
    assert check_line(good, None, "full", thr)["decision"] == "review"  # no second reading
    bad_dose = dict(good, strength="6500")
    assert check_line(bad_dose, None, "rules", thr)["decision"] == "review"
    assert check_line(dict(good, crossed_out=True), None, "raw", thr)["decision"] == "drop"
    for tier in ("rules", "full"):  # a pharmacist must confirm a crossed-out line, never a silent drop
        assert check_line(dict(good, crossed_out=True), None, tier, thr)["decision"] == "review"
    assert check_line(dict(good, unclear_fields=["strength"]), None, "raw", thr)["decision"] == "review"
    assert check_line(dict(good, name="Hydroxyzlne"), None, "rules", thr)["decision"] == "review"


def test_parse():
    text = 'Here you go:\n```json\n{"medicines": [{"name": "Cetirizine", "strength": "10", "unit": "mg", "crossed_out": "false"}]}\n```'
    lines = parse_pass1(text)
    assert len(lines) == 1 and lines[0]["name"] == "Cetirizine" and lines[0]["crossed_out"] is False
    assert parse_pass1("not json") == []


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
