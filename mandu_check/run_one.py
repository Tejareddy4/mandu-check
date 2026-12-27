"""Check any prescription image end to end: Patram pass 1, pass 2 where needed, then the checker.

    python -m mandu_check.run_one path/to/page.jpg [more.jpg ...] [--json out.json]

Prints, per medicine line, accept / review / drop with the reasons. Needs a GPU and HF_TOKEN,
like patram_run. Use it on your own synthetic or permitted documents only.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from mandu_check.checker import Thresholds, check_line
from mandu_check.parse import parse_pass1
from mandu_check.patram_run import PASS1_PROMPT, PASS2_QUESTIONS, RETRY_PROMPT, Patram, needs_second_reading

ROOT = Path(__file__).resolve().parent.parent


def check_image(model: Patram, path: Path, thr: Thresholds) -> dict:
    from PIL import Image

    img = Image.open(path).convert("RGB")
    p1 = model.ask(img, PASS1_PROMPT)
    lines = parse_pass1(p1["text"])
    if not lines:
        p1 = model.ask(img, RETRY_PROMPT)
        lines = parse_pass1(p1["text"])
    out = []
    for line in lines:
        name = (line.get("name") or "").strip()
        pass2 = None
        if name and needs_second_reading(line):
            pass2 = {f: model.ask(img, q.format(name=name), max_new_tokens=24) for f, q in PASS2_QUESTIONS.items()}
        d = check_line(line, pass2, "full", thr)
        out.append({"read": line, "decision": d["decision"], "reasons": d["reasons"], "values": d["values"]})
    return {"image": str(path), "patram_raw": p1["text"], "lines": out}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("images", nargs="+")
    ap.add_argument("--json")
    args = ap.parse_args()
    thr = Thresholds.load(ROOT / "config" / "thresholds.json")
    model = Patram()
    results = []
    for p in args.images:
        r = check_image(model, Path(p), thr)
        results.append(r)
        print(f"\n{p}")
        if not r["lines"]:
            print("  Patram returned no readable medicine lines. Whole page goes to a pharmacist.")
        for x in r["lines"]:
            v = x["values"]
            label = f"{v['name'] or x['read'].get('name')} {v['strength'] or '?'} {v['unit'] or ''} " \
                    f"{v['frequency'] or '?'} x {v['duration_days'] or '?'}d {v['timing'] or ''}"
            print(f"  {x['decision'].upper():<7} {label}")
            for reason in x["reasons"]:
                print(f"           - {reason}")
    if args.json:
        Path(args.json).write_text(json.dumps(results, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
