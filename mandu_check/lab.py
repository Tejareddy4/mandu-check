"""Lab reports: made-up test pages, the Patram reading, the checks and the score.

    python -m mandu_check.lab make     # write data/lab (synthetic pages and ground truth)
    python -m mandu_check.lab run      # read them with Patram (GPU), cached in outputs/lab.jsonl
    python -m mandu_check.lab score    # score the cached answers, no GPU

A row is accepted only when every check below passes. Otherwise it goes to a person.

This module holds no medical opinion. "Above" or "below" is worked out only from the range
printed on the same row of the report, which the lab already chose for that patient's age and
sex. The ranges in TESTS only make sample pages; the checks never use them.

No threshold is tuned here: the second reading uses the limit already frozen for prescriptions,
applied to its least certain token, because one doubtful digit hides in the average of a long answer.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
from functools import lru_cache
from pathlib import Path

from mandu_check.parse import _first_json_object, pass2_answer

ROOT = Path(__file__).resolve().parent.parent
DATA, OUT = ROOT / "data" / "lab", ROOT / "outputs" / "lab.jsonl"

# name: (other names, units, sample range as printed, sample low, sample high, decimals)
TESTS = {
    "Haemoglobin": (["Hemoglobin", "Hb"], ["g/dL"], "12.0 - 16.0", 12, 16, 1),
    "Total WBC Count": (["WBC Count", "Total Leucocyte Count"], ["/cumm", "cells/cumm"], "4000 - 11000", 4000, 11000, 0),
    "Platelet Count": (["Platelets"], ["lakh/cumm"], "1.50 - 4.50", 1.5, 4.5, 2),
    "Fasting Blood Sugar": (["FBS", "Fasting Glucose"], ["mg/dL"], "70 - 100", 70, 100, 0),
    "Post Prandial Blood Sugar": (["PPBS"], ["mg/dL"], "< 140", 90, 140, 0),
    "HbA1c": (["Glycated Haemoglobin"], ["%"], "4.0 - 5.6", 4, 5.6, 1),
    "Serum Creatinine": (["Creatinine"], ["mg/dL"], "0.6 - 1.2", 0.6, 1.2, 1),
    "Blood Urea": (["Urea"], ["mg/dL"], "15 - 40", 15, 40, 0),
    "Serum Sodium": (["Sodium"], ["mEq/L", "mmol/L"], "135 - 145", 135, 145, 0),
    "Serum Potassium": (["Potassium"], ["mEq/L", "mmol/L"], "3.5 - 5.1", 3.5, 5.1, 1),
    "Serum Calcium": (["Calcium"], ["mg/dL"], "8.5 - 10.5", 8.5, 10.5, 1),
    "Uric Acid": (["Serum Uric Acid"], ["mg/dL"], "3.5 - 7.2", 3.5, 7.2, 1),
    "Total Cholesterol": ([], ["mg/dL"], "< 200", 120, 200, 0),
    "Triglycerides": ([], ["mg/dL"], "< 150", 60, 150, 0),
    "HDL Cholesterol": (["HDL"], ["mg/dL"], "> 40", 40, 70, 0),
    "LDL Cholesterol": (["LDL"], ["mg/dL"], "< 100", 50, 100, 0),
    "TSH": ([], ["µIU/mL"], "0.40 - 4.00", 0.4, 4, 2),
    "SGPT (ALT)": (["SGPT", "ALT"], ["U/L"], "up to 40", 8, 40, 0),
    "SGOT (AST)": (["SGOT", "AST"], ["U/L"], "up to 40", 8, 40, 0),
    "Total Bilirubin": (["Bilirubin Total"], ["mg/dL"], "0.3 - 1.2", 0.3, 1.2, 1),
    "Direct Bilirubin": (["Bilirubin Direct"], ["mg/dL"], "0.1 - 0.3", 0.1, 0.3, 1),
    "Vitamin D": (["Vitamin D (25-OH)"], ["ng/mL"], "30.0 - 100.0", 30, 100, 1),
}

PROMPT = """You are reading a lab report from India. Extract every test row as JSON.
Return only JSON in exactly this shape:
{"tests": [{"test": "test name as written", "result": "exactly as written", "unit": "exactly as written", "range": "reference range exactly as written", "flag": "H, L or empty, exactly as written", "unclear_fields": []}]}
Rules:
- Copy values exactly as written, with every decimal point. Do not correct or guess.
- If a field is blank, write null.
- If a field is written but you cannot read it with certainty, write null and add the field name to unclear_fields."""
RETRY = PROMPT + "\nYour last answer was not valid JSON. Reply with the JSON object only, nothing else."
SECOND = ("Look only at the row for {name} in this lab report. What result, unit and reference range are written in that row? "
          "Answer in one line as: result | unit | reference range. If you cannot read one with certainty, write UNCLEAR for it.")


# --- reading text: None means a person must look, never a guess ---

def _key(s) -> str:
    return re.sub(r"[^a-z0-9]", "", str(s or "").lower())


NAMES = {_key(n): name for name, t in TESTS.items() for n in [name, *t[0]]}


def test_name(s) -> str | None:
    return NAMES.get(_key(s))


def number(s) -> float | None:
    s = str(s if s is not None else "").strip()
    if not re.fullmatch(r"\d+(\.\d+)?|\d{1,3}(,\d{2,3})*,\d{3}(\.\d+)?", s, re.ASCII):
        return None
    return float(s.replace(",", ""))


def unit(s, name: str | None) -> str | None:
    k = re.sub(r"\s", "", str(s or "")).replace("μ", "µ").lower()
    return next((u for u in (TESTS[name][1] if name else []) if u.lower() == k), None)


def limits(s) -> tuple | None:
    """(low, high, limit itself is normal) from the printed range."""
    s = str(s or "").strip().strip("()[]").strip().lower()
    n = r"(\d[\d,]*(?:\.\d+)?)"
    if m := re.fullmatch(n + r"\s*(?:-|–|—|to)\s*" + n, s, re.ASCII):
        lo, hi = number(m[1]), number(m[2])
        return (lo, hi, True) if lo is not None and hi is not None and lo < hi else None
    if m := re.fullmatch(r"(<=|≤|<|up\s?to|>=|≥|>)\s*" + n, s, re.ASCII):
        v = number(m[2])
        if v is None:
            return None
        return (v, None, m[1] in (">=", "≥")) if m[1] in (">", ">=", "≥") else (None, v, m[1] != "<")
    return None


def status(value: float, lim: tuple) -> str:
    lo, hi, edge = lim
    if hi is not None and (value > hi or value == hi and not edge):
        return "above"
    if lo is not None and (value < lo or value == lo and not edge):
        return "below"
    return "within"


FLAGS = {"": "within", "n": "within", "normal": "within", "h": "above", "high": "above", "l": "below", "low": "below"}


def flag(s) -> str | None:
    return FLAGS.get(str(s or "").strip().strip("*").strip().lower())


# --- the checks ---

def parse(text: str) -> list[dict]:
    obj = _first_json_object(text)
    rows = obj.get("tests") if isinstance(obj, dict) else None
    out = []
    for r in rows if isinstance(rows, list) else []:
        if isinstance(r, dict):
            unclear = r.get("unclear_fields") or []
            out.append({**{k: r.get(k) for k in ("test", "result", "unit", "range", "flag")},
                        "unclear": [str(u).lower() for u in (unclear if isinstance(unclear, list) else [unclear])]})
    return out


def check_row(row: dict, second: dict | None, level: str, min_prob: float) -> dict:
    """level: raw (Patram as it is), rules (the checks), full (the checks and the second reading)."""
    name = test_name(row["test"])
    v = {"test": name, "value": number(row["result"]), "unit": unit(row["unit"], name), "limits": limits(row["range"])}
    why = []
    if row["unclear"]:
        why.append("Patram could not read: " + ", ".join(row["unclear"]))
    if row["result"] in (None, "") or "illegible" in str(row["result"]).lower():  # Patram's own "cannot read" tag
        why.append("no result was read")
    if level != "raw":
        if not name:
            why.append("the test name is not on the known list")
        if v["value"] is None and row["result"] not in (None, ""):
            why.append("the result is not a plain number")
        if name and not v["unit"]:
            why.append("the unit does not fit this test")
        if not v["limits"]:
            why.append("the printed range could not be read")
        if v["value"] is not None and v["limits"]:
            lo, hi, _ = v["limits"]
            if flag(row["flag"]) != status(v["value"], v["limits"]):
                why.append("the printed H or L mark does not agree with the result and range")
            if (hi and v["value"] > hi * 5) or (lo and v["value"] < lo / 5):
                why.append("the result is very far from the printed range: check the decimal point")
    if level == "full" and not why:
        parts = [p.strip() for p in pass2_answer((second or {}).get("text", "")).split("|")]
        if len(parts) != 3 or number(parts[0]) != v["value"] or unit(parts[1], name) != v["unit"] or limits(parts[2]) != v["limits"]:
            why.append("the second reading does not agree")
        elif second["min_prob"] < min_prob:
            why.append("the second reading was not confident")
    ok = v["value"] is not None and v["limits"]
    return {"decision": "review" if why else "accept", "reasons": why, "values": v,
            "status": status(v["value"], v["limits"]) if ok else None}


def check_page(record: dict, level: str, min_prob: float) -> list[dict]:
    rows = parse(record["read"]["text"])
    out = [check_row(r, record["second"].get(str(k)), level, min_prob) for k, r in enumerate(rows)]
    if level != "raw":  # one test on two rows: a row may have been read from its neighbour
        names = [d["values"]["test"] for d in out]
        for d in out:
            if d["values"]["test"] and names.count(d["values"]["test"]) > 1:
                d["decision"] = "review"
                d["reasons"].append("this test was read on more than one row")
    return out


def frozen_limit() -> float:
    return json.loads((ROOT / "config" / "thresholds.json").read_text(encoding="utf-8"))["pass2_min_prob"]


# --- made-up pages ---

def make_case(i: int, rng: random.Random) -> dict:
    from mandu_check.generate import CLINICS, FIRST, LAST, TOWNS
    rows = []
    for name in rng.sample(list(TESTS), rng.randint(5, 9)):
        _, units, printed, lo, hi, dec = TESTS[name]
        while True:
            x = rng.uniform(lo, hi) if rng.random() < 0.6 else rng.uniform(lo * 0.6, lo) if rng.random() < 0.4 else rng.uniform(hi, hi * 1.8)
            text = f"{x:.{dec}f}"
            if float(text) > 0 and float(text) not in (lo, hi):
                break
        rows.append({"test": name, "result": text, "unit": rng.choice(units), "range": printed,
                     "status": status(float(text), limits(printed)), "unreadable": False})
    tags = []
    if rng.random() < 0.3:
        rng.choice(rows)["unreadable"] = "smudged"
        tags.append("smudged")
    if rng.random() < 0.15:
        r = rng.choice(rows)
        if not r["unreadable"]:
            r["unreadable"] = "blank"
            tags.append("blank_field")
    spec = {"rotate": rng.uniform(-5, 5) if rng.random() < 0.4 else 0.0, "blur": rng.choice([0, 0, 0, 0.8, 1.4]),
            "noise": rng.choice([0, 0, 0, 8, 14]), "jpeg": rng.choice([95, 85, 55]), "stamp": rng.random() < 0.3}
    tags += ["tilted"] * (abs(spec["rotate"]) > 2) + ["low_quality"] * bool(spec["blur"] or spec["noise"] or spec["jpeg"] < 70) + ["stamp"] * spec["stamp"]
    return {"id": f"lab_{i:03d}", "lab": f"{rng.choice(CLINICS)} Laboratory, {rng.choice(TOWNS)}",
            "patient": f"{rng.choice(FIRST)} {rng.choice(LAST)}", "age": rng.randint(18, 82), "sex": rng.choice("MF"),
            "date": f"{rng.randint(1, 28):02d}/{rng.randint(1, 12):02d}/2026", "layout": rng.choice(["flag_column", "mark_after_result"]),
            "grid": rng.random() < 0.5, "degrade": spec, "tags": tags or ["clean"], "rows": rows,
            "split": "dev" if i < 4 else "test"}


def render(case: dict, rng: random.Random):
    from PIL import Image, ImageDraw
    from mandu_check.generate import H, W, font
    img = Image.new("RGB", (W, H), (253, 253, 251))
    d = ImageDraw.Draw(img)
    body, bold, ink = font("DejaVuSans.ttf", 28), font("DejaVuSans-Bold.ttf", 28), (25, 25, 25)
    d.text((70, 60), case["lab"], font=font("DejaVuSans-Bold.ttf", 34), fill=(20, 90, 80))
    d.line((60, 120, W - 60, 120), fill=(20, 90, 80), width=4)
    d.text((70, 150), f"Patient: {case['patient']}    Age/Sex: {case['age']} / {case['sex']}    Date: {case['date']}", font=body, fill=ink)
    d.text((70, 230), "LABORATORY REPORT", font=bold, fill=ink)
    cols = [70, 500, 690, 780, 960] if case["layout"] == "flag_column" else [70, 520, 520, 720, 920]
    heads = ["Test", "Result", "Flag" if case["layout"] == "flag_column" else "", "Unit", "Reference range"]
    y = 310
    for x, h in zip(cols, heads):
        d.text((x, y), h, font=bold, fill=ink)
    for r in case["rows"]:
        y += 90
        d.line((60, y - 24, W - 60, y - 24), fill=(150, 150, 150) if case["grid"] else (232, 232, 232), width=2)
        mark = {"above": "H", "below": "L", "within": ""}[r["status"]]
        out = bold if mark else body
        result = "" if r["unreadable"] == "blank" else r["result"]
        d.text((cols[0], y), r["test"], font=body, fill=ink)
        d.text((cols[1], y), result, font=out, fill=ink)
        width = d.textlength(result, font=out)
        if result and mark:
            d.text((cols[2] if case["layout"] == "flag_column" else cols[1] + width + 18, y), mark, font=bold, fill=ink)
        d.text((cols[3], y), r["unit"], font=body, fill=ink)
        d.text((cols[4], y), r["range"], font=body, fill=ink)
        if r["unreadable"] == "smudged":
            for _ in range(60):
                cx, cy, q = rng.uniform(cols[1], cols[1] + width), rng.uniform(y + 4, y + 30), rng.uniform(8, 13)
                d.ellipse((cx - q, cy - q, cx + q, cy + q), fill=(45, 45, 60))
    d.text((70, H - 70), "SYNTHETIC SAMPLE - NOT A REAL LAB REPORT", font=font("DejaVuSans.ttf", 20), fill=(150, 150, 150))
    if case["degrade"]["stamp"]:
        s = Image.new("RGBA", (320, 320), (0, 0, 0, 0))
        sd = ImageDraw.Draw(s)
        sd.ellipse((10, 10, 310, 310), outline=(170, 40, 60, 140), width=9)
        sd.text((85, 145), "LAB SEAL", font=font("DejaVuSans-Bold.ttf", 30), fill=(170, 40, 60, 140))
        s = s.rotate(rng.uniform(-30, 30))
        img.paste(s, (rng.randint(250, 800), rng.randint(350, 1000)), s)
    return img


def make(n: int, seed: int):
    from mandu_check.generate import degrade
    (DATA / "images").mkdir(parents=True, exist_ok=True)
    rng, cases = random.Random(seed), []
    for i in range(n):
        c = make_case(i, rng)
        c["image"] = f"images/{c['id']}.jpg"
        degrade(render(c, rng), c["degrade"], rng).save(DATA / c["image"], "JPEG", quality=90)
        cases.append(c)
    (DATA / "ground_truth.jsonl").write_text("".join(json.dumps(c, ensure_ascii=False) + "\n" for c in cases), encoding="utf-8")
    print(f"wrote {n} lab reports, {sum(len(c['rows']) for c in cases)} rows, to {DATA}")


# --- reading and scoring ---

def _jsonl(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def read_page(model, image) -> dict:
    """Both readings of one page. Only rows that pass every check are asked about again."""
    first = model.ask(image, PROMPT, max_new_tokens=1200)
    if not parse(first["text"]):
        first = model.ask(image, RETRY, max_new_tokens=1200)
    second = {}
    for k, row in enumerate(parse(first["text"])):
        if check_row(row, None, "rules", 0)["decision"] == "accept":
            second[str(k)] = model.ask(image, SECOND.format(name=row["test"]), max_new_tokens=48)
    return {"read": first, "second": second}


@lru_cache(maxsize=1)
def _cache() -> dict:
    reads = {r["id"]: r for r in _jsonl(OUT)} if OUT.exists() else {}
    return {hashlib.sha256(p.read_bytes()).hexdigest(): reads[p.stem]
            for p in (DATA / "images").glob("*.jpg") if p.stem in reads}


def cached_page(sha256: str) -> dict | None:
    """The saved Patram answers for a bundled sample page, found by its bytes."""
    return _cache().get(sha256)


def sample_pages() -> list[dict]:
    """Test pages that have saved answers, in file order, not picked for how well they were read."""
    known = {r["id"] for r in _cache().values()}
    return [c for c in _jsonl(DATA / "ground_truth.jsonl") if c["split"] == "test" and c["id"] in known]


def run(split: str):
    from PIL import Image
    from mandu_check.patram_run import Patram, load_done
    done, model = load_done(OUT, lambda r: r["id"]), Patram()
    with open(OUT, "a", encoding="utf-8") as f:
        for c in _jsonl(DATA / "ground_truth.jsonl"):
            if c["id"] not in done and split in (c["split"], "all"):
                rec = {"id": c["id"], **read_page(model, Image.open(DATA / c["image"]).convert("RGB"))}
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                f.flush()
                print(c["id"], rec["read"]["seconds"], "s,", len(rec["second"]), "rows asked again", flush=True)


def is_true(d: dict, row: dict, truth: dict) -> bool:
    """An accepted row is right only if the test, number, unit and range all match the page.

    Patram often answers "232 H" for a result printed as "232 H". That is a true reading, so the raw
    level gets credit for it here. The checks still refuse it: they accept only a plain number."""
    t = truth.get(test_name(row["test"]))
    return bool(t and not t["unreadable"] and number(re.sub(r"\s*[HL]$", "", str(row["result"]))) == float(t["result"])
                and unit(row["unit"], t["test"]) == t["unit"] and limits(row["range"]) == limits(t["range"])
                and d["status"] in (None, t["status"]))


def score(split: str) -> dict:
    cases, reads = [c for c in _jsonl(DATA / "ground_truth.jsonl") if c["split"] == split], {r["id"]: r for r in _jsonl(OUT)}
    missing = [c["id"] for c in cases if c["id"] not in reads]
    if missing:
        raise SystemExit(f"{len(missing)} pages were not read yet, first: {missing[0]}")
    limit, res = frozen_limit(), {}
    readable = sum(not r["unreadable"] for c in cases for r in c["rows"])
    print(f"{split}: {len(cases)} pages, {readable} readable rows, {sum(len(c['rows']) for c in cases) - readable} unreadable on purpose")
    for level in ("raw", "rules", "full"):
        accepted, wrong = 0, []
        for c in cases:
            truth, rows = {r["test"]: r for r in c["rows"]}, parse(reads[c["id"]]["read"]["text"])
            for d, row in zip(check_page(reads[c["id"]], level, limit), rows):
                if d["decision"] == "accept":
                    accepted += 1
                    if not is_true(d, row, truth):
                        wrong.append((c["id"], row["test"], row["result"], row["unit"], row["range"]))
        # With no error seen, the true rate can still be this high (95%, rows taken as independent).
        upper = f", true rate could still be up to {1 - 0.05 ** (1 / accepted):.1%}" if accepted and not wrong else ""
        print(f"{level:5}: {len(wrong)} silent errors in {accepted} accepted rows, coverage {(accepted - len(wrong)) / readable:.1%}{upper}")
        res[level] = {"accepted": accepted, "wrong": wrong}
    for w in res["full"]["wrong"]:
        print("  WRONG", *w)
    return res


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["make", "run", "score"])
    ap.add_argument("--n", type=int, default=44, help="4 dev pages, the rest are test pages")
    ap.add_argument("--seed", type=int, default=11)
    ap.add_argument("--split", default="test", choices=["dev", "test", "all"])
    a = ap.parse_args()
    make(a.n, a.seed) if a.what == "make" else run(a.split) if a.what == "run" else score(a.split)
