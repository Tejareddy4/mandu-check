"""Score raw Patram, Patram + rules, and full Mandu Check on cached Patram outputs.

    python eval.py                      # test split, thresholds from config/thresholds.json
    python eval.py --calibrate          # pick thresholds on the calibration split and save them
    python eval.py --split all          # every split
    python eval.py --mock               # pipeline check on simulated outputs (NOT Patram accuracy)

Needs only the Python standard library.
"""
from __future__ import annotations

import argparse
import difflib
import itertools
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from mandu_check import normalize as N  # noqa: E402
from mandu_check.checker import Thresholds, check_line  # noqa: E402
from mandu_check.parse import parse_pass1  # noqa: E402

TIERS = ["raw", "rules", "full"]
FIELDS = ["name", "strength", "unit", "frequency", "duration_days", "timing"]


def load_jsonl(path: Path):
    if not path.exists():
        sys.exit(f"missing {path}. Run the Patram passes first, or use --mock.")
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def gt_values(m: dict) -> dict:
    return {"name": m["name"], "strength": m["strength"], "unit": m["unit"], "frequency": m["frequency"],
            "duration_days": m["duration_days"], "timing": m["timing"]}


def acceptable(m: dict) -> bool:
    """Lines a perfect system would auto-accept: readable, not crossed out, nothing blank."""
    return not m["struck"] and not m["illegible_fields"] and m["duration_days"] is not None


def line_error(g: dict | None, v: dict) -> str:
    """Why accepting values `v` for ground-truth line `g` would be a silent error. Empty if it is right."""
    if g is None:
        return "line not on the page"
    if not acceptable(g):
        return "crossed out" if g["struck"] else ("smudged field" if g["illegible_fields"] else "blank field")
    gv = gt_values(g)
    return ",".join(f for f in FIELDS if v.get(f) != gv[f])


def note_language(g: dict | None) -> str:
    """Language a line's food note is written in on the page: english, hindi, telugu, none or unknown."""
    note = ((g or {}).get("display") or {}).get("timing")
    if not note:
        return "unknown"
    return {"latin": "english", "deva": "hindi"}.get(note[1], note[1]) if note[0] else "none"


def match(gt_lines, pred_lines):
    """Pair predicted lines with ground-truth lines by name similarity (greedy, best first)."""
    pairs = []
    for gi, g in enumerate(gt_lines):
        for pi, p in enumerate(pred_lines):
            r = difflib.SequenceMatcher(None, N.name_key(g["name"]), N.name_key(p.get("name"))).ratio()
            if r >= 0.6:
                pairs.append((r, gi, pi))
    pairs.sort(reverse=True)
    used_g, used_p, out = set(), set(), {}
    for r, gi, pi in pairs:
        if gi in used_g or pi in used_p:
            continue
        used_g.add(gi)
        used_p.add(pi)
        out[pi] = gi
    return out  # pred index -> gt index


def score(cases, p1, p2, thr: Thresholds):
    res = {t: Counter() for t in TIERS}
    by_tag = {t: defaultdict(Counter) for t in TIERS}
    by_lang = {t: defaultdict(Counter) for t in TIERS}  # script of the food note, per matched line
    field_ok, field_n = Counter(), Counter()
    abst = Counter()
    examples = []
    per_page = {t: [] for t in TIERS}
    for c in cases:
        before = {t: Counter(res[t]) for t in TIERS}
        pred = parse_pass1(p1.get(c["id"], {}).get("text", ""))
        pairs = match(c["medicines"], pred)
        n_ok = sum(acceptable(m) for m in c["medicines"])
        for t in TIERS:
            res[t]["gt_lines"] += len(c["medicines"])
            res[t]["acceptable"] += n_ok
            for tag in c["tags"]:
                by_tag[t][tag]["acceptable"] += n_ok
        if c["id"] not in p1 or not pred:
            for t in TIERS:
                res[t]["unparsed_pages"] += 1
        for pi, line in enumerate(pred):
            gi = pairs.get(pi)
            g = c["medicines"][gi] if gi is not None else None
            lang = note_language(g)
            for t in TIERS:
                d = check_line(line, p2.get((c["id"], pi)), t, thr)
                res[t][d["decision"]] += 1
                by_lang[t][lang]["lines"] += 1
                by_lang[t][lang][d["decision"]] += 1
                if d["decision"] == "drop" and g is not None and not g["struck"]:
                    res[t]["wrongly_dropped"] += 1  # a real medicine nobody would see
                if d["decision"] != "accept":
                    continue
                v = d["values"]
                why = line_error(g, v)
                if why:
                    res[t]["silent_errors"] += 1
                    by_lang[t][lang]["silent_errors"] += 1
                    for tag in c["tags"]:
                        by_tag[t][tag]["silent_errors"] += 1
                    if t == "full" and len(examples) < 10:
                        examples.append((c["id"], line.get("name"), why))
                else:
                    res[t]["accepted_correct"] += 1
                    for tag in c["tags"]:
                        by_tag[t][tag]["accepted_correct"] += 1
            # Patram reading quality (tier independent)
            if g is not None and not g["struck"]:
                from mandu_check.checker import canonical
                v = canonical(line)
                gv = gt_values(g)
                for f in FIELDS:
                    if f == "strength" and g["illegible_fields"]:
                        continue
                    field_n[f] += 1
                    field_ok[f] += int(v.get(f) == gv[f])
                if "strength" in g["illegible_fields"]:
                    abst["smudged_total"] += 1
                    abst["smudged_abstained"] += int(v["strength"] is None or "strength" in line["unclear_fields"])
                if g["duration_days"] is None:
                    abst["blank_total"] += 1
                    abst["blank_null"] += int(line.get("duration") in (None, "") or v["duration_days"] is None)
            if g is not None and g["struck"]:
                abst["struck_total"] += 1
                abst["struck_flagged"] += int(bool(line.get("crossed_out")))
        for t in TIERS:
            per_page[t].append(res[t] - before[t])
    score.per_page = per_page
    score.by_language = by_lang
    return res, by_tag, field_ok, field_n, abst, examples


def summary(r):
    acc = r["accept"]
    return {
        "accepted": acc,
        "silent_errors": r["silent_errors"],
        "silent_error_rate": r["silent_errors"] / acc if acc else 0.0,
        "coverage": r["accepted_correct"] / r["acceptable"] if r["acceptable"] else 0.0,
        "sent_to_review": r["review"],
        "dropped_crossed_out": r["drop"],
        "wrongly_dropped": r["wrongly_dropped"],
    }


def calibrate(cases, p1, p2):
    grid = itertools.product([0.80, 0.85, 0.88, 0.92, 0.96], [0.0, 0.04, 0.08, 0.12],
                             [0.0, 0.5, 0.7, 0.8, 0.9, 0.95])
    best = None
    for a, b, c in grid:
        thr = Thresholds(a, b, c)
        res, *_ = score(cases, p1, p2, thr)
        s = summary(res["full"])
        key = (s["silent_errors"], -s["coverage"], -a, -b, -c)  # fewest errors, then most coverage, then strictest
        if best is None or key < best[0]:
            best = (key, thr, s)
    return best[1], best[2]


def bootstrap(pages, n=2000, seed=0):
    """95% intervals for silent error rate and coverage, resampling whole pages."""
    import random
    rng = random.Random(seed)
    ser, cov = [], []
    for _ in range(n):
        tot = Counter()
        for _ in range(len(pages)):
            tot.update(pages[rng.randrange(len(pages))])
        ser.append(tot["silent_errors"] / tot["accept"] if tot["accept"] else 0.0)
        cov.append(tot["accepted_correct"] / tot["acceptable"] if tot["acceptable"] else 0.0)
    ser.sort()
    cov.sort()
    lo, hi = int(0.025 * n), int(0.975 * n) - 1
    return (ser[lo], ser[hi]), (cov[lo], cov[hi])


def pct(x):
    return f"{100 * x:5.1f}%"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=str(ROOT / "data" / "synth"))
    ap.add_argument("--outputs", default=str(ROOT / "outputs"))
    ap.add_argument("--split", default="test", choices=["dev", "calibration", "test", "all"])
    ap.add_argument("--calibrate", action="store_true")
    ap.add_argument("--mock", action="store_true", help="use outputs/mock (simulated, pipeline test only)")
    ap.add_argument("--json", help="also write results to this file")
    ap.add_argument("--md", help="also write a markdown results table to this file")
    args = ap.parse_args()

    out_dir = Path(args.outputs) / ("mock" if args.mock else "")
    cases_all = load_jsonl(Path(args.data) / "ground_truth.jsonl")
    p1 = {r["id"]: r for r in load_jsonl(out_dir / "pass1.jsonl")}
    p2 = defaultdict(dict)
    p2_path = out_dir / "pass2.jsonl"
    if p2_path.exists():
        for r in load_jsonl(p2_path):
            p2[(r["id"], r["line"])][r["field"]] = r
    thr_path = ROOT / "config" / ("thresholds_mock.json" if args.mock else "thresholds.json")

    if args.mock:
        print("MOCK MODE: simulated Patram outputs. These numbers test the pipeline, not Patram's accuracy.\n")

    if args.calibrate:
        cal = [c for c in cases_all if c["split"] == "calibration"]
        thr, s = calibrate(cal, p1, p2)
        thr_path.write_text(json.dumps({**thr.to_dict(), "chosen_on": "calibration split",
                                        "calibration_result": s}, indent=2))
        print(f"thresholds saved to {thr_path.relative_to(ROOT)}: {thr.to_dict()}")
        print(f"calibration split: {s['silent_errors']} silent errors, coverage {pct(s['coverage'])}\n")

    thr = Thresholds.load(thr_path)
    cases = cases_all if args.split == "all" else [c for c in cases_all if c["split"] == args.split]
    res, by_tag, field_ok, field_n, abst, examples = score(cases, p1, p2, thr)
    by_lang = score.by_language

    n_lines = res["raw"]["gt_lines"]
    print(f"Split: {args.split}  pages: {len(cases)}  medicine lines: {n_lines}  "
          f"auto-acceptable lines: {res['raw']['acceptable']}")
    print(f"Thresholds: {thr.to_dict()}\n")
    print(f"{'level':<8}{'accepted':>9}{'silent errors':>15}{'error rate':>12}{'coverage':>10}{'review':>8}{'dropped':>9}{'wrongly dropped':>17}")
    table = {}
    for t in TIERS:
        s = summary(res[t])
        table[t] = s
        print(f"{t:<8}{s['accepted']:>9}{s['silent_errors']:>15}{pct(s['silent_error_rate']):>12}"
              f"{pct(s['coverage']):>10}{s['sent_to_review']:>8}{s['dropped_crossed_out']:>9}{s['wrongly_dropped']:>17}")

    print("\n95% intervals (2,000 page-level bootstrap resamples):")
    intervals = {}
    for t in TIERS:
        (a, b), (c2, d2) = bootstrap(score.per_page[t])
        intervals[t] = {"silent_error_rate": [a, b], "coverage": [c2, d2]}
        print(f"  {t:<6} error rate {pct(a)} to {pct(b)}   coverage {pct(c2)} to {pct(d2)}")

    print("\nPatram pass-1 field accuracy on matched lines:")
    print("  " + "  ".join(f"{f}: {pct(field_ok[f] / field_n[f]) if field_n[f] else '  n/a'}" for f in FIELDS))
    print("\nAbstention and crossed-out handling by Patram:")
    if abst["smudged_total"]:
        print(f"  smudged strength left blank or marked unclear: {abst['smudged_abstained']}/{abst['smudged_total']}")
    if abst["blank_total"]:
        print(f"  blank duration returned as null: {abst['blank_null']}/{abst['blank_total']}")
    if abst["struck_total"]:
        print(f"  crossed-out lines flagged: {abst['struck_flagged']}/{abst['struck_total']}")

    print("\nSilent errors by page type (raw -> full):")
    tags = sorted({tag for c in cases for tag in c["tags"]})
    for tag in tags:
        r0, r2 = by_tag["raw"][tag], by_tag["full"][tag]
        print(f"  {tag:<12} {r0['silent_errors']:>3} -> {r2['silent_errors']:<3}  "
              f"coverage {pct(r2['accepted_correct'] / r2['acceptable']) if r2['acceptable'] else '  n/a'}")
    print("\nBy language of the food note (raw -> full):")
    langs = sorted(by_lang["raw"])
    for lang in langs:
        r0, r2 = by_lang["raw"][lang], by_lang["full"][lang]
        print(f"  {lang:<12} {r0['lines']:>3} lines  silent errors {r0['silent_errors']:>3} of {r0['accept']:<3} accepted"
              f" -> {r2['silent_errors']} of {r2['accept']} accepted")
    if examples:
        print("\nRemaining silent errors in full Mandu Check (page, line, wrong field):")
        for e in examples:
            print("  ", *e)
    if res["raw"]["unparsed_pages"]:
        print(f"\nPages with no usable JSON from Patram: {res['raw']['unparsed_pages']}")

    if args.md:
        rows = ["| level | auto-accepted | silent errors | silent error rate (95% CI) | coverage (95% CI) | to review | medicines wrongly dropped |",
                "|---|---|---|---|---|---|---|"]
        for t in TIERS:
            s_, iv = table[t], intervals[t]
            rows.append(f"| {t} | {s_['accepted']} | {s_['silent_errors']} | {pct(s_['silent_error_rate']).strip()} "
                        f"({pct(iv['silent_error_rate'][0]).strip()} to {pct(iv['silent_error_rate'][1]).strip()}) | "
                        f"{pct(s_['coverage']).strip()} ({pct(iv['coverage'][0]).strip()} to {pct(iv['coverage'][1]).strip()}) | "
                        f"{s_['sent_to_review']} | {s_['wrongly_dropped']} |")
        head = (f"{'MOCK, simulated outputs. ' if args.mock else ''}Split: {args.split}, {len(cases)} pages, "
                f"{n_lines} medicine lines, thresholds {thr.to_dict()}\n\n")
        Path(args.md).write_text(head + "\n".join(rows) + "\n")

    if args.json:
        Path(args.json).write_text(json.dumps({"split": args.split, "mock": args.mock,
                                               "thresholds": thr.to_dict(), "levels": table,
                                               "intervals_95": intervals,
                                               "field_accuracy": {f: field_ok[f] / field_n[f] for f in FIELDS if field_n[f]},
                                               "abstention": dict(abst),
                                               "by_page_type": {tag: {"pages": sum(tag in c["tags"] for c in cases), **{t: {
                                                   "silent_errors": by_tag[t][tag]["silent_errors"],
                                                   "coverage": by_tag[t][tag]["accepted_correct"] / by_tag[t][tag]["acceptable"]
                                                   if by_tag[t][tag]["acceptable"] else None} for t in TIERS}} for tag in tags},
                                               "by_note_language": {lang: {"lines": by_lang["raw"][lang]["lines"], **{t: {
                                                   "accepted": by_lang[t][lang]["accept"],
                                                   "silent_errors": by_lang[t][lang]["silent_errors"],
                                                   "sent_to_review": by_lang[t][lang]["review"]} for t in TIERS}} for lang in langs}}, indent=2))


if __name__ == "__main__":
    main()
