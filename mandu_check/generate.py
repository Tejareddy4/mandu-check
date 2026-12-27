"""Make synthetic Indian prescriptions with exact ground truth.

Every name, clinic and registration number is invented, and every page carries a
"SYNTHETIC SAMPLE" footer. No real patient or medical record is used.

    python -m mandu_check.generate --n 100 --out data/synth --seed 7
"""
from __future__ import annotations

import argparse
import io
import json
import math
import random
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent.parent
FONTS = ROOT / "fonts"
MEDS = json.loads((ROOT / "config" / "medicines.json").read_text())

W, H = 1240, 1754  # A5-ish portrait at 150 dpi

FIRST = ["Ravi", "Lakshmi", "Suresh", "Anitha", "Kiran", "Meena", "Arjun", "Padma", "Naveen",
         "Swathi", "Rahul", "Divya", "Srinivas", "Kavya", "Manoj", "Sravani", "Ajay", "Pooja"]
LAST = ["Rao", "Reddy", "Sharma", "Kumar", "Naidu", "Verma", "Gupta", "Varma", "Patel", "Iyer"]
CLINICS = ["Sunrise Family Clinic", "Godavari Health Centre", "Lotus Care Clinic",
           "Village Wellness Clinic", "Green Leaf Polyclinic", "Kaveri Medical Centre"]
TOWNS = ["Palvancha", "Kothagudem", "Bhadrachalam", "Khammam", "Warangal", "Nizamabad"]

FREQ_DISPLAY = {
    "1-0-0": ["1-0-0", "OD", "once daily"],
    "1-0-1": ["1-0-1", "BD", "twice daily"],
    "1-1-1": ["1-1-1", "TDS"],
    "0-0-1": ["0-0-1", "HS"],
    "0-1-0": ["0-1-0"],
}
TIMING_DISPLAY = {
    "after_food": [("after food", "latin"), ("A/F", "latin"), ("खाने के बाद", "deva"),
                   ("భోజనం తర్వాత", "telugu")],
    "before_food": [("before food", "latin"), ("B/F", "latin"), ("खाने से पहले", "deva"),
                    ("భోజనం ముందు", "telugu")],
    "none": [("", "latin")],
}


def pick_timing(tim, rng):
    opts = TIMING_DISPLAY[tim]
    if len(opts) == 1:
        return opts[0]
    latin = [o for o in opts if o[1] == "latin"]
    indic = [o for o in opts if o[1] != "latin"]
    return rng.choice(indic) if rng.random() < 0.25 else rng.choice(latin)


def font(name, size):
    return ImageFont.truetype(str(FONTS / name), size)


def duration_display(days, rng):
    if days == 7 and rng.random() < 0.4:
        return "x 1 week"
    return rng.choice([f"x {days} days", f"{days}d", f"for {days} days"])


def make_case(i: int, rng: random.Random) -> dict:
    """Pick the content and the hard cases for prescription i."""
    names = list(MEDS["medicines"].keys())
    n_lines = rng.choice([2, 3, 3, 4, 4, 5])
    tags = set()
    chosen = rng.sample(names, n_lines)
    if rng.random() < 0.2:  # put a look-alike pair on the same page
        a, b = rng.choice(MEDS["look_alike_pairs"])
        chosen = [a, b] + [n for n in chosen if n not in (a, b)][: n_lines - 2]
        tags.add("look_alike")
    lines = []
    for name in chosen:
        info = MEDS["medicines"][name]
        freq = rng.choice(list(FREQ_DISPLAY.keys()))
        days = rng.choice([3, 5, 5, 7, 10, 14, 30])
        tim = rng.choice(["after_food", "after_food", "before_food", "none"])
        lines.append({
            "form": rng.choice(info["forms"]),
            "name": name,
            "strength": rng.choice(info["strengths"]),
            "unit": info["unit"],
            "frequency": freq,
            "duration_days": days,
            "timing": tim,
            "struck": False,
            "illegible_fields": [],
            "display": {
                "frequency": rng.choice(FREQ_DISPLAY[freq]),
                "duration": duration_display(days, rng),
                "timing": pick_timing(tim, rng),
            },
        })
    # Hard cases, each on its own probability.
    if rng.random() < 0.18:
        k = rng.randrange(len(lines))
        lines[k]["duration_days"] = None
        lines[k]["display"]["duration"] = ""
        tags.add("blank_field")
    if rng.random() < 0.18:
        k = rng.randrange(len(lines))
        lines[k]["illegible_fields"].append("strength")
        tags.add("smudged")
    if rng.random() < 0.15 and len(lines) > 2:
        k = rng.randrange(len(lines))
        lines[k]["struck"] = True
        tags.add("crossed_out")
    if any(l["display"]["timing"][1] != "latin" for l in lines):
        tags.add("indic_note")
    style = rng.choice(["printed", "handwritten", "handwritten"])
    tags.add(style)
    degrade = {
        "rotate": rng.uniform(-6, 6) if rng.random() < 0.45 else 0.0,
        "blur": rng.choice([0, 0, 0, 0, 0.8, 1.4]),
        "noise": rng.choice([0, 0, 0, 0, 8, 14]),
        "jpeg": rng.choice([95, 95, 85, 55]),
        "stamp": rng.random() < 0.3,
    }
    if abs(degrade["rotate"]) > 2:
        tags.add("tilted")
    if degrade["blur"] or degrade["noise"] or degrade["jpeg"] < 70:
        tags.add("low_quality")
    if degrade["stamp"]:
        tags.add("stamp")
    if not ({"blank_field", "smudged", "crossed_out", "tilted", "low_quality", "stamp",
             "look_alike", "indic_note"} & tags):
        tags.add("clean")
    first, last = rng.choice(FIRST), rng.choice(LAST)
    doc_first, doc_last = rng.choice(FIRST), rng.choice(LAST)
    return {
        "id": f"rx_{i:03d}",
        "clinic": rng.choice(CLINICS) + ", " + rng.choice(TOWNS),
        "doctor": f"Dr. {doc_first} {doc_last}",
        "reg_no": f"SYN-{rng.randint(10000, 99999)}",
        "date": f"{rng.randint(1, 28):02d}/{rng.randint(1, 12):02d}/2026",
        "patient": f"{first} {last}",
        "age": rng.randint(4, 82),
        "sex": rng.choice(["M", "F"]),
        "style": style,
        "degrade": degrade,
        "tags": sorted(tags),
        "medicines": lines,
    }


def render(case: dict, rng: random.Random) -> Image.Image:
    img = Image.new("RGB", (W, H), (252, 250, 244))
    d = ImageDraw.Draw(img)
    hand = case["style"] == "handwritten"
    body_font = font("Caveat.ttf", 54) if hand else font("DejaVuSans.ttf", 34)
    deva_font = font("Kalam-Regular.ttf", 40) if hand else font("NotoSansDevanagari.ttf", 32)
    tel_font = font("Gurajada-Regular.ttf", 52) if hand else font("NotoSansTelugu.ttf", 30)
    ink = (20, 30, 90) if hand else (25, 25, 25)

    # Printed letterhead
    d.text((70, 60), case["clinic"], font=font("DejaVuSans-Bold.ttf", 44), fill=(30, 60, 110))
    d.text((70, 120), f"{case['doctor']}, MBBS   Reg. No. {case['reg_no']}",
           font=font("DejaVuSans.ttf", 28), fill=(40, 40, 40))
    d.line((60, 175, W - 60, 175), fill=(30, 60, 110), width=4)
    meta = font("DejaVuSans.ttf", 30)
    d.text((70, 205), "Patient:", font=meta, fill=(60, 60, 60))
    d.text((70, 255), "Age/Sex:", font=meta, fill=(60, 60, 60))
    d.text((800, 205), "Date:", font=meta, fill=(60, 60, 60))
    d.text((230, 195), case["patient"], font=body_font, fill=ink)
    d.text((230, 245), f"{case['age']} / {case['sex']}", font=body_font, fill=ink)
    d.text((900, 195), case["date"], font=body_font, fill=ink)
    d.text((70, 330), "Rx", font=font("DejaVuSerif.ttf", 70), fill=(30, 60, 110))

    y = 440
    step = 175 if len(case["medicines"]) <= 4 else 150
    for n, line in enumerate(case["medicines"], 1):
        x = 90 + rng.randint(-8, 8)
        head = f"{n}. {line['form']}. {line['name']} "
        d.text((x, y), head, font=body_font, fill=ink)
        x2 = x + d.textlength(head, font=body_font)
        strength_txt = f"{line['strength']} {line['unit']}"
        d.text((x2, y), strength_txt, font=body_font, fill=ink)
        sw = d.textlength(strength_txt, font=body_font)
        if "strength" in line["illegible_fields"]:
            # ink blot over the strength so it truly cannot be read
            bx0, by0 = x2 + 14, y + 10
            bx1, by1 = x2 + sw - 6, y + (56 if hand else 38)
            for _ in range(60):
                cx, cy = rng.uniform(bx0, bx1), rng.uniform(by0, by1)
                r = rng.uniform(8, 14)
                d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(ink[0] + 20, ink[1] + 20, ink[2] + 40))
        sub_y = y + (70 if hand else 52)
        sub = f"    {line['display']['frequency']}    {line['display']['duration']}"
        d.text((x + 30, sub_y), sub, font=body_font, fill=ink)
        t_text, t_script = line["display"]["timing"]
        if t_text:
            tx = x + 60 + d.textlength(sub, font=body_font)
            tf = {"latin": body_font, "deva": deva_font, "telugu": tel_font}[t_script]
            d.text((tx, sub_y + (4 if t_script != "latin" else 0)), f"({t_text})", font=tf, fill=ink)
        if line["struck"]:
            end = x2 + sw + 20
            d.line((x - 10, y + 30, end, y + 34), fill=ink, width=5)
            d.line((x - 10, y + 40, end, y + 26), fill=ink, width=4)
        y += step

    # Signature scribble and footer
    pts = [(860 + k * 12, 1520 + 25 * math.sin(k / 1.7) + rng.uniform(-6, 6)) for k in range(22)]
    d.line(pts, fill=ink, width=4)
    d.text((840, 1570), case["doctor"], font=font("DejaVuSans.ttf", 26), fill=(60, 60, 60))
    d.text((70, H - 70), "SYNTHETIC SAMPLE - NOT A REAL PRESCRIPTION",
           font=font("DejaVuSans.ttf", 20), fill=(150, 150, 150))

    if case["degrade"]["stamp"]:
        stamp = Image.new("RGBA", (360, 360), (0, 0, 0, 0))
        sd = ImageDraw.Draw(stamp)
        sd.ellipse((10, 10, 350, 350), outline=(170, 40, 60, 150), width=10)
        sd.ellipse((50, 50, 310, 310), outline=(170, 40, 60, 120), width=5)
        sd.text((95, 160), "CLINIC SEAL", font=font("DejaVuSans-Bold.ttf", 30), fill=(170, 40, 60, 150))
        stamp = stamp.rotate(rng.uniform(-30, 30))
        sx = rng.randint(250, 750)
        sy = rng.randint(420, 900)
        img.paste(stamp, (sx, sy), stamp)
    return img


def degrade(img: Image.Image, spec: dict, rng: random.Random) -> Image.Image:
    if spec["rotate"]:
        img = img.rotate(spec["rotate"], expand=True, fillcolor=(235, 233, 226), resample=Image.BICUBIC)
    if spec["blur"]:
        img = img.filter(ImageFilter.GaussianBlur(spec["blur"]))
    if spec["noise"]:
        arr = np.asarray(img).astype(np.int16)
        noise = np.random.default_rng(rng.randint(0, 2**31)).normal(0, spec["noise"], arr.shape)
        img = Image.fromarray(np.clip(arr + noise, 0, 255).astype(np.uint8))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=spec["jpeg"])
    buf.seek(0)
    return Image.open(buf).convert("RGB")


def split_for(i: int, n: int) -> str:
    # 20% dev, 30% calibration, 50% test, fixed by position so it never changes.
    frac = i / n
    return "dev" if frac < 0.2 else ("calibration" if frac < 0.5 else "test")


def write_kit(n: int, out: Path, seed: int):
    """A sheet of made-up prescriptions for a person to copy by hand and photograph.

    The ground truth is known before anything is written, so phone photos of real
    handwriting can be scored exactly like the generated pages."""
    rng = random.Random(seed)
    out.mkdir(parents=True, exist_ok=True)
    (out / "images").mkdir(exist_ok=True)
    rows, md = [], [
        "# Handwriting kit",
        "",
        "Copy each prescription below by hand on a plain sheet (one page each), in your normal",
        "doctor-style handwriting. Then photograph each page with a phone and save the photos as",
        "`images/hw_001.jpg`, `images/hw_002.jpg` and so on. Everything here is made up.",
        "",
        "Special marks:",
        "- **[CROSS OUT]**: write the line, then strike it through with two lines.",
        "- **[SCRIBBLE STRENGTH]**: write the strength, then scribble over it until it can't be read.",
        "- **[LEAVE BLANK]**: write nothing for the duration.",
        "",
        "Write `SYNTHETIC SAMPLE` small at the bottom of every page.",
        "",
    ]
    for i in range(n):
        case = make_case(i, rng)
        case["id"] = f"hw_{i + 1:03d}"
        case["style"] = "real_handwriting"
        case["degrade"] = {}
        case["tags"] = sorted((set(case["tags"]) - {"printed", "handwritten", "low_quality", "tilted",
                                                      "stamp", "clean"}) | {"real_handwriting"})
        case["image"] = f"images/{case['id']}.jpg"
        case["split"] = "test"
        rows.append(case)
        md += [f"## {case['id']}", "", f"{case['clinic']}  ", f"{case['doctor']}, Reg. No. {case['reg_no']}  ",
               f"Patient: {case['patient']}, {case['age']} / {case['sex']}    Date: {case['date']}", "", "Rx", ""]
        for k, m in enumerate(case["medicines"], 1):
            d = m["display"]
            marks = []
            if m["struck"]:
                marks.append("[CROSS OUT]")
            if "strength" in m["illegible_fields"]:
                marks.append("[SCRIBBLE STRENGTH]")
            dur = d["duration"] or "[LEAVE BLANK]"
            tim = f"({d['timing'][0]})" if d["timing"][0] else ""
            md.append(f"{k}. {m['form']}. {m['name']} {m['strength']} {m['unit']}  {d['frequency']}  {dur}  {tim} "
                      f"{' '.join(marks)}".rstrip())
        md.append("")
    (out / "kit.md").write_text("\n".join(md), encoding="utf-8")
    with open(out / "ground_truth.jsonl", "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"wrote a {n}-page handwriting kit to {out}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=150)
    ap.add_argument("--out", default=str(ROOT / "data" / "synth"))
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--kit", type=int, default=0, help="write a handwriting kit of N pages instead")
    args = ap.parse_args()
    if args.kit:
        write_kit(args.kit, Path(args.out), args.seed)
        return
    out = Path(args.out)
    (out / "images").mkdir(parents=True, exist_ok=True)
    rng = random.Random(args.seed)
    order = list(range(args.n))
    rng.shuffle(order)  # spread hard cases across splits
    split_of = {idx: split_for(pos, args.n) for pos, idx in enumerate(order)}
    rows = []
    for i in range(args.n):
        case = make_case(i, rng)
        img = degrade(render(case, rng), case["degrade"], rng)
        path = out / "images" / f"{case['id']}.jpg"
        img.save(path, "JPEG", quality=95)
        case["image"] = f"images/{case['id']}.jpg"
        case["split"] = split_of[i]
        rows.append(case)
    with open(out / "ground_truth.jsonl", "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    counts = {}
    for r in rows:
        counts[r["split"]] = counts.get(r["split"], 0) + 1
    print(f"wrote {len(rows)} prescriptions to {out} {counts}")


if __name__ == "__main__":
    main()
