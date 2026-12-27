"""Read Patram's raw text answers safely. A reply that is not valid JSON gives no lines,
so nothing from it can be auto-accepted."""
from __future__ import annotations

import json
import re


def _first_json_object(text: str):
    text = re.sub(r"```(?:json)?", "", text or "")
    start = text.find("{")
    while start != -1:
        depth = 0
        for i in range(start, len(text)):
            if text[i] == "{":
                depth += 1
            elif text[i] == "}":
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(text[start:i + 1])
                    except json.JSONDecodeError:
                        break
        start = text.find("{", start + 1)
    return None


def parse_pass1(text: str) -> list[dict]:
    obj = _first_json_object(text)
    if isinstance(obj, dict):
        meds = obj.get("medicines")
    elif isinstance(obj, list):
        meds = obj
    else:
        return []
    if not isinstance(meds, list):
        return []
    lines = []
    for m in meds:
        if not isinstance(m, dict):
            continue
        unclear = m.get("unclear_fields") or []
        if not isinstance(unclear, list):
            unclear = [str(unclear)]
        crossed = m.get("crossed_out")
        lines.append({
            "form": m.get("form"),
            "name": m.get("name"),
            "strength": m.get("strength"),
            "unit": m.get("unit"),
            "frequency": m.get("frequency"),
            "duration": m.get("duration"),
            "timing": m.get("timing"),
            "crossed_out": crossed is True or str(crossed).lower() in {"true", "yes"},
            "unclear_fields": [str(u).lower() for u in unclear],
        })
    return lines


def pass2_answer(text: str) -> str:
    """First line of a short answer, without quotes or trailing dots."""
    s = (text or "").strip().splitlines()[0] if (text or "").strip() else ""
    return s.strip().strip('"').strip("'").rstrip(".").strip()
