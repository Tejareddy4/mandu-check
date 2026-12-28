"""The checks behind the API, independent of which backend reads the page.

Profiles keep the service generic: a profile is a set of prompts plus a checker for one kind of
document. `prescription` is the first. `read` is plain promptable OCR for any document
(handwritten notes, forms, bills) with no checker.
"""
from __future__ import annotations

import hashlib
import time
from dataclasses import replace
from pathlib import Path

from mandu_check.backends import Backend
from mandu_check.checker import Thresholds, check_line
from mandu_check.parse import parse_pass1
from mandu_check.patram_run import PASS1_PROMPT, PASS2_QUESTIONS, RETRY_PROMPT, needs_second_reading

ROOT = Path(__file__).resolve().parent.parent

PROFILES = {
    "prescription": {
        "title": "Medicine prescription",
        "description": "Reads each medicine line and auto-accepts it only when two readings agree and the "
                       "name, strength, dose pattern, duration and food note all check out.",
    },
    "lab_report": {
        "title": "Lab report",
        "description": "Reads each test row and auto-accepts it only when the test is known, the number, unit and "
                       "printed range can be read, the printed H or L mark agrees, and two readings match.",
    },
}

READ_DEFAULT_PROMPT = ("Read this document and return its content as Markdown. Copy text exactly as written. "
                       "If a part cannot be read with certainty, write [unclear] there instead of guessing.")


def _context(backend: Backend, image_bytes: bytes) -> dict:
    ctx = {}
    if backend.name == "cached":
        pid = backend.page_id(image_bytes)
        if pid:
            ctx["page_id"] = pid
    return ctx


def check_prescription(backend: Backend, image, image_bytes: bytes, thr: Thresholds) -> dict:
    t0 = time.time()
    ctx = _context(backend, image_bytes)
    p1 = backend.ask(image, PASS1_PROMPT, context=ctx)
    lines = parse_pass1(p1["text"])
    retried = False
    if not lines and backend.name != "cached":
        p1 = backend.ask(image, RETRY_PROMPT, context=ctx)
        lines = parse_pass1(p1["text"])
        retried = True
    effective = thr if backend.confidence_available else replace(thr, pass2_min_prob=0.0)
    results = []
    for k, line in enumerate(lines):
        name = (line.get("name") or "").strip()
        pass2 = None
        if name and needs_second_reading(line):
            pass2 = {f: backend.ask(image, q.format(name=name), max_new_tokens=24,
                                    context={**ctx, "line": k, "name": name, "field": f})
                     for f, q in PASS2_QUESTIONS.items()}
        d = check_line(line, pass2, "full", effective)
        v = d["values"]
        results.append({
            "line": k + 1,
            "decision": d["decision"],
            "raw_decision": check_line(line, None, "raw", effective)["decision"],
            "reasons": d["reasons"],
            "medicine": {"name": v["name"], "strength": v["strength"], "unit": v["unit"],
                         "frequency": v["frequency"], "duration_days": v["duration_days"],
                         "food_timing": v["timing"]},
            "as_read": {k2: line.get(k2) for k2 in ("form", "name", "strength", "unit", "frequency",
                                                     "duration", "timing", "crossed_out", "unclear_fields")},
            "second_reading": {f: a["text"] for f, a in (pass2 or {}).items()},
        })
    counts = {d: sum(r["decision"] == d for r in results) for d in ("accept", "review", "drop")}
    return {
        "profile": "prescription",
        "document_sha256": hashlib.sha256(image_bytes).hexdigest(),
        "page_id": ctx.get("page_id"),
        "summary": {**counts, "lines": len(results),
                    "status": ("no_lines_read" if not results else
                               "all_accepted" if counts["accept"] == len(results) - counts["drop"] else
                               "needs_review")},
        "lines": results,
        "thresholds": effective.to_dict(),
        "confidence_checks": backend.confidence_available,
        "retried_pass1": retried,
        "backend": backend.describe(),
        "seconds": round(time.time() - t0, 2),
        "disclaimer": "Decision support only. A pharmacist checks every line that is not auto-accepted.",
    }


def check_lab(backend: Backend, image, image_bytes: bytes) -> dict:
    """Each test row of a lab report. High or low comes only from the range printed on the page."""
    from mandu_check import lab
    t0, sha = time.time(), hashlib.sha256(image_bytes).hexdigest()
    rec = lab.cached_page(sha) if backend.name == "cached" else lab.read_page(backend, image)
    if rec is None:
        raise LookupError("The cached backend only knows the bundled sample lab reports. "
                          "Set MANDU_BACKEND=patram or openai to read new documents.")
    limit = lab.frozen_limit() if backend.confidence_available else 0.0
    rows = lab.parse(rec["read"]["text"])
    results = [{"line": k + 1, "decision": d["decision"], "reasons": d["reasons"], "status": d["status"],
                "test": d["values"]["test"], "as_read": {f: None if row[f] is None else str(row[f])[:100] for f in ("test", "result", "unit", "range", "flag")}}
               for k, (d, row) in enumerate(zip(lab.check_page(rec, "full", limit), rows))]
    accepted = sum(r["decision"] == "accept" for r in results)
    return {"profile": "lab_report", "document_sha256": sha, "page_id": rec.get("id"),
            "summary": {"accept": accepted, "review": len(results) - accepted, "lines": len(results),
                        "status": "no_lines_read" if not results else "all_accepted" if accepted == len(results) else "needs_review"},
            "lines": results, "confidence_checks": backend.confidence_available, "backend": backend.describe(),
            "seconds": round(time.time() - t0, 2),
            "disclaimer": "Decision support only. High or low is worked out from the printed range, not a medical opinion."}


def read_document(backend: Backend, image, image_bytes: bytes, prompt: str | None) -> dict:
    t0 = time.time()
    if backend.name == "cached":
        raise LookupError("Free-form reading needs a model. Set MANDU_BACKEND=patram or openai.")
    res = backend.ask(image, prompt or READ_DEFAULT_PROMPT, max_new_tokens=1500)
    return {"profile": "read", "document_sha256": hashlib.sha256(image_bytes).hexdigest(),
            "text": res["text"], "mean_token_prob": res["mean_prob"], "backend": backend.describe(),
            "seconds": round(time.time() - t0, 2)}
