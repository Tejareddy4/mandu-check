"""Decide, per medicine line, whether a Patram reading can be auto-accepted.

Three levels are compared on the same cached Patram outputs:
  raw   - trust Patram, but respect its own abstention (null / unclear / crossed out)
  rules - raw + medicine dictionary, allowed strengths, dose-pattern grammar, duration and food-timing parsing
  full  - rules + a second Patram pass that re-asks each field on its own; both passes must agree,
          and the second pass must be confident

A line is "accept", "review" (a pharmacist looks) or "drop" (crossed out; raw level only).
Every review carries reasons a pharmacist can read.
"""
from __future__ import annotations

import difflib
import json
from dataclasses import asdict, dataclass
from pathlib import Path

from mandu_check import normalize as N
from mandu_check.parse import pass2_answer

ROOT = Path(__file__).resolve().parent.parent
MEDS = json.loads((ROOT / "config" / "medicines.json").read_text())["medicines"]
MED_KEYS = {N.name_key(k): k for k in MEDS}


@dataclass
class Thresholds:
    name_min_ratio: float = 0.88   # how close the read name must be to a known medicine
    name_min_margin: float = 0.06  # how much better than the next-closest known medicine
    pass2_min_prob: float = 0.80   # mean token probability required on each pass-2 answer

    @classmethod
    def load(cls, path: Path):
        if path.exists():
            d = json.loads(path.read_text())
            return cls(**{k: d[k] for k in ("name_min_ratio", "name_min_margin", "pass2_min_prob") if k in d})
        return cls()

    def to_dict(self):
        return asdict(self)


def resolve_name(raw):
    """Return (canonical name or None, best ratio, margin over second best)."""
    key = N.name_key(raw)
    if not key:
        return None, 0.0, 0.0
    scored = sorted(((difflib.SequenceMatcher(None, key, k).ratio(), v) for k, v in MED_KEYS.items()),
                    reverse=True)
    best_r, best = scored[0]
    second_r = scored[1][0] if len(scored) > 1 else 0.0
    return best, best_r, best_r - second_r


def canonical(line: dict) -> dict:
    """Normalised values of a pass-1 line, used both to check and to score."""
    name, ratio, margin = resolve_name(line.get("name"))
    st = N.strength(line.get("strength"), line.get("unit"))
    return {
        "name": name if ratio >= 0.6 else None,
        "name_ratio": round(ratio, 3),
        "name_margin": round(margin, 3),
        "strength": st[0] if st else None,
        "unit": st[1] if st else None,
        "frequency": N.frequency(line.get("frequency")),
        "duration_days": N.duration_days(line.get("duration")),
        "timing": N.timing(line.get("timing")),
    }


def check_line(line: dict, pass2: dict | None, tier: str, thr: Thresholds) -> dict:
    vals = canonical(line)
    reasons = []
    if line.get("crossed_out"):
        # Patram can mistake a smudge for a strike-through, so only the raw level drops on its word alone.
        if tier == "raw":
            return {"decision": "drop", "reasons": ["crossed out on the page"], "values": vals}
        return {"decision": "review", "values": vals,
                "reasons": ["the reader says this line is crossed out: confirm before leaving it out"]}

    # Level 1: Patram's own abstention
    if line.get("unclear_fields"):
        reasons.append("the reader marked unclear: " + ", ".join(line["unclear_fields"]))
    for f in ("name", "strength", "frequency"):
        if line.get(f) in (None, "") or N.is_unclear(line.get(f)):
            reasons.append(f"{f} missing")

    if tier in ("rules", "full"):
        if vals["name"] is None or vals["name_ratio"] < thr.name_min_ratio:
            reasons.append(f"name '{line.get('name')}' is not a known medicine")
        elif vals["name_margin"] < thr.name_min_margin and vals["name_ratio"] < 0.999:
            reasons.append(f"name '{line.get('name')}' is close to more than one medicine")
        if vals["name"] and vals["strength"]:
            info = MEDS[vals["name"]]
            if vals["unit"] != info["unit"] or vals["strength"] not in info["strengths"]:
                reasons.append(f"{vals['strength']} {vals['unit']} is not a usual strength of {vals['name']}")
        elif line.get("strength") not in (None, ""):
            reasons.append("strength could not be parsed")
        if line.get("frequency") not in (None, "") and vals["frequency"] is None:
            reasons.append(f"dose pattern '{line.get('frequency')}' not understood")
        if vals["duration_days"] is None:
            reasons.append("duration missing or not understood")
        if vals["timing"] is None:
            reasons.append(f"food instruction '{line.get('timing')}' not understood")

    if tier == "full":
        if not pass2:
            reasons.append("no second reading")
        else:
            low = []
            for field in ("strength", "frequency", "duration"):
                a = pass2.get(field)
                if a is None:
                    reasons.append(f"no second reading of {field}")
                    continue
                ans = pass2_answer(a["text"])
                if ans.upper() in {"UNCLEAR", "BLANK"}:
                    reasons.append(f"second reading says {field} is {ans.lower()}")
                    continue
                if a["mean_prob"] < thr.pass2_min_prob:
                    low.append(f"{field} {a['mean_prob']:.2f}")
                if field == "strength":
                    st = N.strength(ans)
                    if not st or st[0] != vals["strength"] or st[1] != vals["unit"]:
                        reasons.append(f"strength read differently twice ('{line.get('strength')} {line.get('unit')}' vs '{ans}')")
                elif field == "frequency":
                    if N.frequency(ans) != vals["frequency"]:
                        reasons.append(f"dose pattern read differently twice ('{line.get('frequency')}' vs '{ans}')")
                else:
                    if N.duration_days(ans) != vals["duration_days"]:
                        reasons.append(f"duration read differently twice ('{line.get('duration')}' vs '{ans}')")
            if low:
                reasons.append("second reading has low confidence: " + ", ".join(low))
            co = pass2.get("crossed_out")
            if co and pass2_answer(co["text"]).lower().startswith("y"):
                reasons.append("second reading says the line is crossed out")

    return {"decision": "review" if reasons else "accept", "reasons": reasons, "values": vals}
