"""Turn what is written on a prescription (or what Patram says is written) into
canonical values that can be compared and checked.

Every function returns None when the text cannot be read with confidence.
None never means "guess": a None field sends the line to a pharmacist.
"""
from __future__ import annotations

import re
import unicodedata

UNCLEAR_WORDS = {"", "unclear", "illegible", "unreadable", "not visible", "blank",
                 "none", "null", "n/a", "na", "-", "--", "?", "unknown", "not written"}

# Dose patterns are morning-afternoon-night counts.
FREQ_WORDS = {
    "od": "1-0-0", "once daily": "1-0-0", "once a day": "1-0-0", "qd": "1-0-0",
    "bd": "1-0-1", "bid": "1-0-1", "twice daily": "1-0-1", "twice a day": "1-0-1",
    "tds": "1-1-1", "tid": "1-1-1", "thrice daily": "1-1-1", "three times a day": "1-1-1",
    "hs": "0-0-1", "at bedtime": "0-0-1", "at night": "0-0-1",
}

TIMING_WORDS = {
    "after_food": ["after food", "after meals", "after meal", "after eating", "after having food",
                   "khane ke baad", "khana khane ke baad", "bhojan ke baad", "bhojanam tarvata",
                   "bhojanam taruvatha", "bhojanam tharvatha", "a/f", "af", "pc",
                   "खाने के बाद", "भोजन के बाद", "భోజనం తర్వాత", "తిన్న తర్వాత"],
    "before_food": ["before food", "before meals", "before meal", "before eating",
                    "khane se pehle", "khane se pahle", "bhojan se pehle", "bhojanam mundu",
                    "bhojanam mundhu", "b/f", "bf", "ac",
                    "empty stomach", "खाने से पहले", "भोजन से पहले", "భోజనం ముందు",
                    "తినే ముందు"],
}

WORD_NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
                "eight": 8, "nine": 9, "ten": 10, "fourteen": 14, "fifteen": 15,
                "twenty": 20, "thirty": 30}


def _clean(text) -> str:
    if text is None:
        return ""
    s = unicodedata.normalize("NFC", str(text)).strip().lower()
    s = s.replace("–", "-").replace("—", "-").replace("×", "x")
    return re.sub(r"\s+", " ", s)


def is_unclear(text) -> bool:
    return _clean(text) in UNCLEAR_WORDS


def _strip_note(fn):
    """Retry without a bracketed note: 'BD (twice a day)' -> 'BD'."""
    def wrapped(text, *a):
        v = fn(text, *a)
        if v is None and text and "(" in str(text):
            v = fn(str(text).split("(")[0], *a)
        return v
    wrapped.__doc__ = fn.__doc__
    return wrapped


@_strip_note
def frequency(text):
    """'1-0-1', 'BD', '1 - 0 - 1', 'twice daily' -> '1-0-1'. None if unreadable."""
    s = _clean(text)
    if s in UNCLEAR_WORDS:
        return None
    m = re.fullmatch(r"([0-3])\s*[-–./]?\s*([0-3])\s*[-–./]?\s*([0-3])", s)
    if m:
        pattern = "-".join(m.groups())
        return None if pattern == "0-0-0" else pattern
    s = s.strip(". ")
    return FREQ_WORDS.get(s)


@_strip_note
def duration_days(text):
    """'x 5 days', '5d', '1 week', 'for 10 days' -> int days. None if unreadable or blank."""
    s = _clean(text)
    if s in UNCLEAR_WORDS:
        return None
    s = re.sub(r"^(for|x)\s*", "", s)
    s = re.sub(r"^(for|x)\s*", "", s).strip()
    m = re.fullmatch(r"(\d{1,3}|[a-z]+)\s*(d|day|days|w|wk|week|weeks|m|month|months)?\.?", s)
    if not m:
        return None
    raw, unit = m.group(1), (m.group(2) or "d")
    n = int(raw) if raw.isdigit() else WORD_NUMBERS.get(raw)
    if n is None or n <= 0:
        return None
    if unit.startswith("w"):
        n *= 7
    elif unit.startswith("m"):
        n *= 30
    return n if 1 <= n <= 180 else None


def timing(text):
    """'after food', 'A/F', 'खाने के बाद', 'భోజనం తర్వాత' -> 'after_food'.
    Returns 'none' when nothing is written, None when something is written but unreadable."""
    s = _clean(text)
    if s in {"", "none", "null", "not written", "n/a", "na"}:
        return "none"
    s = s.strip("()[] ")  # pages print the note as "(A/F)"
    for canon, words in TIMING_WORDS.items():
        for w in words:
            if w == s or (len(w) > 3 and w in s):
                return canon
    return None


@_strip_note
def strength(value, unit=None):
    """('650', 'mg') or '650 mg' or '650mg' -> ('650', 'mg'). None if unreadable."""
    s = _clean(value)
    u = _clean(unit)
    if s in UNCLEAR_WORDS:
        return None
    m = re.fullmatch(r"([\d.,]+)\s*(mg|mcg|µg|ug|g|iu|ml)?", s.replace(" ", ""))
    if not m:
        return None
    num = m.group(1).replace(",", "")
    try:
        f = float(num)
    except ValueError:
        return None
    num = str(int(f)) if f == int(f) else str(f)
    unit_found = m.group(2) or (u if u not in UNCLEAR_WORDS else "")
    unit_found = {"µg": "mcg", "ug": "mcg", "iu": "IU"}.get(unit_found, unit_found)
    if unit_found == "":
        return None
    return num, unit_found


def name_key(name) -> str:
    s = _clean(name)
    s = re.sub(r"^(tab|tablet|cap|capsule|t|c)\.?\s+", "", s)
    return re.sub(r"[^a-z ]", "", s).strip()
