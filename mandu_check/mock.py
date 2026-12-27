"""Simulated Patram outputs, so the whole pipeline can be tested on a laptop.

The error rates below are made up. Mock numbers test the code, never Patram's accuracy.

    python -m mandu_check.mock && python eval.py --mock --calibrate
"""
from __future__ import annotations

import json
import random
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MEDS = json.loads((ROOT / "config" / "medicines.json").read_text())
LOOK = {a: b for a, b in MEDS["look_alike_pairs"]} | {b: a for a, b in MEDS["look_alike_pairs"]}


def err_rate(tags):
    r = 0.04
    for t, add in {"handwritten": 0.06, "low_quality": 0.06, "tilted": 0.04, "stamp": 0.03,
                   "look_alike": 0.08}.items():
        if t in tags:
            r += add
    return r


def read_line(m, tags, rng):
    """One simulated Patram reading of a ground-truth line."""
    p = err_rate(tags)
    d = m["display"]
    line = {"form": m["form"], "name": m["name"], "strength": m["strength"], "unit": m["unit"],
            "frequency": d["frequency"], "duration": d["duration"] or None,
            "timing": d["timing"][0] or None, "crossed_out": False, "unclear_fields": []}
    if m["name"] in LOOK and rng.random() < p * 1.5:
        line["name"] = LOOK[m["name"]]
    elif rng.random() < p / 2:
        line["name"] = m["name"][:-2] + rng.choice(["ine", "ol", "an"])
    if "strength" in m["illegible_fields"]:
        if rng.random() < 0.55:
            line["strength"] = None
            line["unclear_fields"].append("strength")
        else:
            line["strength"] = rng.choice(MEDS["medicines"][m["name"]]["strengths"] + ["50", "100"])
    elif rng.random() < p:
        line["strength"] = rng.choice(["5", "50", "500", "250", "10", "100"])
    if rng.random() < p:
        line["frequency"] = rng.choice(["1-0-1", "1-1-1", "1-0-0", "0-1-0", "BD"])
    if m["duration_days"] is None and rng.random() < 0.25:
        line["duration"] = rng.choice(["5 days", "7 days"])
    elif rng.random() < p:
        line["duration"] = rng.choice(["3 days", "8 days", "14 days", "1 day"])
    if d["timing"][1] != "latin" and rng.random() < 0.3:
        line["timing"] = rng.choice(["", "after food", "?"])
    if m["struck"] and rng.random() < 0.6:
        line["crossed_out"] = True
    conf = max(0.3, 0.97 - 2 * p + rng.uniform(-0.05, 0.03))
    return line, conf


def main():
    data = ROOT / "data" / "synth"
    out = ROOT / "outputs" / "mock"
    out.mkdir(parents=True, exist_ok=True)
    rng = random.Random(11)
    cases = [json.loads(l) for l in (data / "ground_truth.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    with open(out / "pass1.jsonl", "w", encoding="utf-8") as f1, open(out / "pass2.jsonl", "w", encoding="utf-8") as f2:
        for c in cases:
            lines = []
            for m in c["medicines"]:
                line, conf = read_line(m, c["tags"], rng)
                lines.append(line)
                k = len(lines) - 1
                # Second pass: an independent reading of the same line, with its own errors.
                again, conf2 = read_line(m, c["tags"], rng)
                answers = {
                    "strength": "UNCLEAR" if again["strength"] is None else f"{again['strength']} {again['unit']}",
                    "frequency": again["frequency"],
                    "duration": again["duration"] or "BLANK",
                    "crossed_out": "yes" if (m["struck"] and rng.random() < 0.8) else "no",
                }
                for field, text in answers.items():
                    f2.write(json.dumps({"id": c["id"], "line": k, "name": line["name"], "field": field,
                                         "text": text, "mean_prob": round(conf2, 3), "min_prob": round(conf2 - 0.2, 3),
                                         "seconds": 0.0}, ensure_ascii=False) + "\n")
            f1.write(json.dumps({"id": c["id"], "text": json.dumps({"medicines": lines}, ensure_ascii=False),
                                 "mean_prob": round(conf, 3), "min_prob": round(conf - 0.3, 3), "seconds": 0.0},
                                ensure_ascii=False) + "\n")
    print(f"wrote simulated outputs for {len(cases)} pages to {out}")


if __name__ == "__main__":
    main()
