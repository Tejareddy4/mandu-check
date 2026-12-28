"""Run Patram 1.5 on the synthetic prescriptions and cache every answer as JSON.

Needs a GPU (Kaggle "GPU T4 x2" works in float16) and a Hugging Face token with
access to the gated bharatgenai/Patram1.5-7B repo in the HF_TOKEN variable.

    python -m mandu_check.patram_run --pass 1      # whole page -> JSON
    python -m mandu_check.patram_run --pass 2      # re-ask single fields of each pass-1 line

Runs are resumable: a page or question already in the output file is skipped.
Pass 2 only re-asks lines that could still be auto-accepted; lines the rules already send to
review are skipped, which cuts GPU time without changing any result.
Everything downstream (checker, eval.py) reads only these cached files, so judges
can re-score without a GPU.
"""
from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODEL_ID = os.getenv("PATRAM_MODEL", "bharatgenai/Patram1.5-7B")

PASS1_PROMPT = """You are reading a doctor's prescription from India. Extract every medicine line as JSON.
Return only JSON in exactly this shape:
{"medicines": [{"form": "Tab or Cap", "name": "medicine name as written", "strength": "number only", "unit": "mg, mcg or IU", "frequency": "exactly as written, e.g. 1-0-1 or BD", "duration": "exactly as written, e.g. 5 days", "timing": "food instruction exactly as written, in any language, or empty", "crossed_out": false, "unclear_fields": []}]}
Rules:
- Copy values exactly as written. Do not correct or guess.
- If a field is blank, write null.
- If a field is written but you cannot read it with certainty, write null and add the field name to unclear_fields.
- If a medicine line is crossed out, still list it and set crossed_out to true.
- Hindi or Telugu food instructions are allowed; copy them as written."""

PASS2_QUESTIONS = {
    "strength": "Look only at the medicine line for {name}. What strength and unit are written for it? "
                "Answer with only the value, like 500 mg. If you cannot read it with certainty, answer UNCLEAR.",
    "frequency": "Look only at the medicine line for {name}. How often should it be taken, exactly as written "
                 "(for example 1-0-1 or BD)? Answer with only that. If you cannot read it with certainty, answer UNCLEAR.",
    "duration": "Look only at the medicine line for {name}. For how long should it be taken, exactly as written? "
                "Answer with only that. If nothing is written, answer BLANK. If you cannot read it, answer UNCLEAR.",
    "crossed_out": "Is the medicine line for {name} crossed out or struck through? Answer only yes or no.",
}


RETRY_PROMPT = PASS1_PROMPT + "\nYour last answer was not valid JSON. Reply with the JSON object only, nothing else."

# Loosest thresholds the calibration grid can pick. A line that fails the rules even here
# can never be auto-accepted, so it does not need a second reading.
LOOSEST = None


def needs_second_reading(line: dict) -> bool:
    from mandu_check.checker import Thresholds, check_line
    global LOOSEST
    LOOSEST = LOOSEST or Thresholds(0.80, 0.0, 0.0)
    return check_line(line, None, "rules", LOOSEST)["decision"] == "accept"


class Patram:
    def __init__(self):
        import torch
        from transformers import AutoModelForImageTextToText, AutoProcessor

        self.torch = torch
        token = os.getenv("HF_TOKEN")
        self.processor = AutoProcessor.from_pretrained(MODEL_ID, trust_remote_code=True, token=token)
        bf16 = torch.cuda.is_available() and torch.cuda.get_device_capability()[0] >= 8
        self.model = AutoModelForImageTextToText.from_pretrained(
            MODEL_ID,
            trust_remote_code=True,
            token=token,
            torch_dtype=torch.bfloat16 if bf16 else torch.float16,
            device_map="auto",
        ).eval()

    def ask(self, image, prompt: str, max_new_tokens: int = 700) -> dict:
        messages = [{"role": "user", "content": [
            {"type": "image", "image": image},
            {"type": "text", "text": prompt},
        ]}]
        inputs = self.processor.apply_chat_template(
            messages, add_generation_prompt=True, tokenize=True,
            return_dict=True, return_tensors="pt",
        ).to(self.model.device)
        t0 = time.time()
        with self.torch.inference_mode():
            out = self.model.generate(
                **inputs, max_new_tokens=max_new_tokens, do_sample=False,
                return_dict_in_generate=True, output_scores=True,
            )
        seconds = time.time() - t0
        gen = out.sequences[0][inputs["input_ids"].shape[1]:]
        text = self.processor.decode(gen, skip_special_tokens=True).strip()
        probs = [self.torch.softmax(s[0].float(), dim=-1).max().item() for s in out.scores] or [1.0]
        return {"text": text, "mean_prob": round(sum(probs) / len(probs), 4),
                "min_prob": round(min(probs), 4), "seconds": round(seconds, 2)}


def load_done(path: Path, key) -> set:
    done = set()
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                done.add(key(json.loads(line)))
    return done


def main():
    from PIL import Image
    from mandu_check.parse import parse_pass1

    ap = argparse.ArgumentParser()
    ap.add_argument("--pass", dest="which", type=int, choices=[1, 2], required=True)
    ap.add_argument("--data", default=str(ROOT / "data" / "synth"))
    ap.add_argument("--out", default=str(ROOT / "outputs"))
    ap.add_argument("--limit", type=int, default=0, help="only the first N pages (smoke test)")
    ap.add_argument("--backend", default=os.getenv("MANDU_BACKEND", "patram"),
                    help="patram (local GPU), playground (BharatGen hosted API, needs PATRAM_API_KEY) or openai")
    args = ap.parse_args()

    data, out = Path(args.data), Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    cases = [json.loads(l) for l in (data / "ground_truth.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    if args.limit:
        cases = cases[: args.limit]
    if args.backend == "patram":
        model = Patram()
    else:
        from mandu_check.backends import make_backend
        model = make_backend(args.backend)

    if args.which == 1:
        path = out / "pass1.jsonl"
        done = load_done(path, lambda r: r["id"])
        with open(path, "a", encoding="utf-8") as f:
            for c in cases:
                if c["id"] in done:
                    continue
                img = Image.open(data / c["image"]).convert("RGB")
                res = model.ask(img, PASS1_PROMPT)
                retried = False
                if not parse_pass1(res["text"]):
                    res = model.ask(img, RETRY_PROMPT)
                    retried = True
                f.write(json.dumps({"id": c["id"], **res, "retried": retried}, ensure_ascii=False) + "\n")
                f.flush()
                print(c["id"], res["seconds"], "s")
    else:
        p1 = {r["id"]: r for r in map(json.loads, (out / "pass1.jsonl").read_text(encoding="utf-8").splitlines()) if r}
        path = out / "pass2.jsonl"
        done = load_done(path, lambda r: (r["id"], r["line"], r["field"]))
        with open(path, "a", encoding="utf-8") as f:
            for c in cases:
                if c["id"] not in p1:
                    continue
                lines = parse_pass1(p1[c["id"]]["text"])
                img = None
                for k, line in enumerate(lines):
                    name = (line.get("name") or "").strip()
                    if not name or not needs_second_reading(line):
                        continue
                    for field, q in PASS2_QUESTIONS.items():
                        if (c["id"], k, field) in done:
                            continue
                        img = img or Image.open(data / c["image"]).convert("RGB")
                        res = model.ask(img, q.format(name=name), max_new_tokens=24)
                        f.write(json.dumps({"id": c["id"], "line": k, "name": name, "field": field, **res},
                                           ensure_ascii=False) + "\n")
                        f.flush()
                print(c["id"], "pass 2 done")


if __name__ == "__main__":
    main()
