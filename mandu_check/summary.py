"""One clear summary for the doctor from a patient's earlier prescriptions.

The facts come only from lines that were accepted by the checks or confirmed by a person.
Every other line is listed as open and never as a medicine the patient takes.

Gemini is optional and only arranges the medicines into a few readable sentences:

  - it gets medicine names and nothing else: no image, patient, dose, page or doctor
  - it answers with placeholders such as {M1}, and this module fills in the checked text
  - an answer that writes a number, names a medicine itself, or leaves one out is thrown away

So the wording can come from a model, but a dose never can. Standard library only.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.error
import urllib.request

from mandu_check.backends import _OPENER
from mandu_check.checker import MEDS

SETTLED = {"accept", "confirmed"}
SKIPPED = {"left_out", "drop"}
FOOD = {"after_food": "after food", "before_food": "before food", "none": "no food note written"}
FIELDS = ("name", "strength", "unit", "frequency", "duration_days", "food_timing")

PROMPT = """You arrange a doctor's reading list. The input is a JSON list of medicines from a patient's earlier prescriptions, each with an id and a name.
Write 1 to 4 short sentences that group the medicines by what they are commonly used for, for example: "Commonly used for pain or fever: {M2}."
Rules:
- Refer to a medicine only by its id in braces, such as {M1}. Never write a medicine name.
- Use every id exactly once.
- Never write a number, dose, date or duration.
- Never state a diagnosis, never say what the patient has, and never recommend anything.
Return JSON: {"sentences": ["..."]}"""


# Age only ever adds care: it can hold a line back, never let one through.
CHILD_REASON = "the patient is under 18: a person must confirm every dose"
CHILD_LAB = "the patient is under 18: a person must check that the printed range is for this age"
CARE = {
    "unknown": "The patient's age was not given, so nothing here was checked for age.",
    "child": "Under 18. Children's doses depend on age and weight, so no line is accepted without a person.",
    "older": "65 or over. Older people can need different doses. Please review every line with that in mind.",
    "adult": "",
}


def age_group(age: int | None) -> str:
    return "unknown" if age is None else "child" if age < 18 else "older" if age >= 65 else "adult"


def _text(m: dict) -> str:
    n = int(m["duration_days"])
    return f"{m['name']} {m['strength']} {m['unit']}, {m['frequency']}, {n} day{'' if n == 1 else 's'}, {FOOD[m['food_timing']]}"


def lab_facts(labs: list[dict], age: int | None) -> tuple[list[dict], list[dict]]:
    """Accepted lab rows, copied as printed, and the rows that a person must look at."""
    results, still_open, child = [], [], age_group(age) == "child"
    for page in labs:
        for r in page["lines"]:
            a = r["as_read"]
            complete = r["test"] and r["status"] in ("above", "below", "within") and all(a.get(f) for f in ("result", "unit", "range"))
            if r["decision"] == "accept" and complete and not child:
                results.append({"page": page["name"], "line": r["line"], "test": r["test"], "result": a["result"],
                                "unit": a["unit"], "range": a["range"], "status": r["status"]})
            else:
                # Show what was read: an abnormal result must not vanish behind "not a plain number".
                name, got = r["test"] or a.get("test"), a.get("result")
                seen = f", read as {got} {a.get('unit') or ''}".rstrip() if got and "illegible" not in got.lower() else ""
                still_open.append({"page": page["name"], "line": r["line"], "looks_like": f"{name or 'a test'}{seen}" if name or seen else None,
                                   "reasons": (r.get("reasons") or []) + [CHILD_LAB] * (child and r["decision"] == "accept")})
    return sorted(results, key=lambda r: (r["status"] == "within", r["test"].lower())), still_open


def build(pages: list[dict], age: int | None = None, labs: list[dict] = ()) -> dict:
    """The facts, with no model involved. `pages` and `labs` are /v1/check results, each with a `name`."""
    medicines, still_open, group = {}, [], age_group(age)
    for page in pages:
        for line in page["lines"]:
            if line["decision"] in SKIPPED:
                continue
            m = line["medicine"]
            complete = all(m.get(f) not in (None, "") for f in FIELDS) and m["food_timing"] in FOOD
            held = group == "child" and line["decision"] == "accept"
            if line["decision"] in SETTLED and complete and not held:
                med = medicines.setdefault(m["name"].strip().lower(), {"name": m["name"].strip(), "entries": []})
                med["entries"].append({"page": page["name"], "line": line["line"], "text": _text(m),
                                       "by": "a person" if line["decision"] == "confirmed" else "checks",
                                       **{f: m[f] for f in FIELDS[1:]}})
            else:
                still_open.append({"page": page["name"], "line": line["line"],
                                   "looks_like": m.get("name") or None, "reasons": (line.get("reasons") or []) + [CHILD_REASON] * held})
    out = []
    for i, med in enumerate(sorted(medicines.values(), key=lambda x: x["name"].lower()), 1):
        differs = len({tuple(e[f] for f in FIELDS[1:]) for e in med["entries"]}) > 1
        out.append({"id": f"M{i}", **med, "differs": differs})
    lab_results, lab_open = lab_facts(labs, age)
    still_open += lab_open
    empty = [p["name"] for p in [*pages, *labs] if not p["lines"]]
    return {"age": age, "care": group, "care_note": CARE[group], "pages": len(pages) + len(labs), "medicines": out, "lab_results": lab_results, "lab_open": len(lab_open), "open": still_open, "unread_pages": empty,
            "complete": not still_open and not empty}


def _label(med: dict) -> str:
    texts = list(dict.fromkeys(e["text"] for e in med["entries"]))
    return texts[0] if len(texts) == 1 else f"{med['name']} (written differently: " + " / ".join(t[len(med['name']) + 1:] for t in texts) + ")"


def fill(raw: str, medicines: list[dict]) -> list[str]:
    """Check Gemini's answer and put the checked text in. Raises ValueError if any rule is broken."""
    try:
        sentences = json.loads(raw)["sentences"]
    except (ValueError, KeyError, TypeError):
        raise ValueError("the answer was not the JSON that was asked for")
    if not isinstance(sentences, list) or not 1 <= len(sentences) <= 6 or not all(isinstance(s, str) and len(s) <= 600 for s in sentences):
        raise ValueError("the answer had the wrong shape")
    joined = "\n".join(sentences)
    if sorted(re.findall(r"\{(\w+)\}", joined)) != sorted(m["id"] for m in medicines):
        raise ValueError("a medicine was left out, repeated or made up")
    words = re.sub(r"\{\w+\}", " ", joined).lower()
    if re.search(r"\d", words):  # any script's digits
        raise ValueError("the answer wrote a number itself")
    if any(name in words for name in [k.lower() for k in MEDS] + [m["name"].lower() for m in medicines]):
        raise ValueError("the answer named a medicine itself")
    if re.search(r"\b(mg|mcg|ml|iu|(one|two|three|four|five|six|seven|eight|nine|ten|once|twice|daily)\b)", words):
        raise ValueError("the answer wrote a dose itself")
    label = {m["id"]: _label(m) for m in medicines}
    return [re.sub(r"\{(\w+)\}", lambda x: label[x.group(1)], s) for s in sentences]


class Gemini:
    """Set GEMINI_API_KEY to turn it on. The key is sent only to Google, in a header."""
    url = "https://generativelanguage.googleapis.com/v1beta/models/{}:generateContent"

    def __init__(self):
        self.key = os.getenv("GEMINI_API_KEY", "")
        self.model = os.getenv("MANDU_GEMINI_MODEL", "gemini-3.5-flash-lite")
        self.daily = int(os.getenv("MANDU_GEMINI_DAILY", "200"))  # the public demo has no login: cap the bill
        self._day, self._used, self._lock = "", 0, threading.Lock()

    def _take(self) -> bool:
        # ponytail: counted per process, resets on restart. Use a shared store if there are several workers.
        with self._lock:
            today = time.strftime("%Y-%m-%d")
            if self._day != today:
                self._day, self._used = today, 0
            self._used += 1
            return self._used <= self.daily

    def ask(self, medicines: list[dict]) -> str:
        if not self._take():
            raise OSError("today's limit for AI wording is used up")
        body = {"systemInstruction": {"parts": [{"text": PROMPT}]},
                "contents": [{"role": "user", "parts": [{"text": json.dumps([{"id": m["id"], "name": m["name"]} for m in medicines])}]}],
                "generationConfig": {"temperature": 0, "maxOutputTokens": 2048, "responseMimeType": "application/json"}}
        req = urllib.request.Request(self.url.format(self.model), data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json", "x-goog-api-key": self.key})
        try:
            with _OPENER.open(req, timeout=20) as r:
                out = json.loads(r.read().decode())
            parts = out["candidates"][0]["content"]["parts"]
            return "".join(p.get("text", "") for p in parts if not p.get("thought"))
        except urllib.error.HTTPError as e:
            raise OSError(f"Gemini answered HTTP {e.code}")
        except (urllib.error.URLError, TimeoutError):
            raise OSError("Gemini could not be reached")
        except (KeyError, IndexError, TypeError, ValueError):
            raise ValueError("Gemini returned no text")


def summarise(pages: list[dict], gemini: Gemini | None = None, age: int | None = None, labs: list[dict] = ()) -> dict:
    """The facts, plus Gemini's arrangement of them when it is on and its answer passes every check."""
    res = build(pages, age, labs)
    ai = {"used": False, "model": gemini.model if gemini else None, "sentences": [], "why_not": None}
    if not gemini or not gemini.key:
        ai["why_not"] = "AI wording is off"
    elif not res["medicines"]:
        ai["why_not"] = "there is no proven medicine to describe"
    else:
        try:
            ai["sentences"], ai["used"] = fill(gemini.ask(res["medicines"]), res["medicines"]), True
        except (OSError, ValueError) as e:
            ai["why_not"] = str(e)
    return {**res, "ai": ai, "disclaimer": "Decision support only. Open lines are not known. "
                                           "Grouping by use is general AI knowledge, not a diagnosis."}