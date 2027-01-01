"""Shared text patterns: amounts, dates, sentences, names. English mixed with Hindi and Marathi."""
from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

MONTHS = {m: i for i, names in enumerate([
    ("jan", "january"), ("feb", "february"), ("mar", "march"), ("apr", "april"), ("may",), ("jun", "june"),
    ("jul", "july"), ("aug", "august"), ("sep", "sept", "september"), ("oct", "october"), ("nov", "november"),
    ("dec", "december")], start=1) for m in names}
_MON = r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"

N = r"\d(?:[\d,]*\d)?(?:\.\d+)?"
AMOUNT = re.compile(
    rf"(?:₹|\bRs\.?|\bINR|\brs\.?)\s?{N}(?:\s?(?:k|K|lakhs?|lacs?|L)\b)?(?:\s?/-)?"
    rf"|\b{N}\s?(?:k|K)\b(?![\w-])"
    rf"|\b{N}\s?(?:rupees|rupaye|रुपये|lakhs?|lacs?)\b"
    rf"|\b\d(?:[\d,]*\d){{2,}}(?:\.\d+)?\s?/-"
)

DATE = re.compile(
    rf"(?i)\b(\d{{1,2}})(?:st|nd|rd|th)?(?:\s?[-–]\s?(\d{{1,2}})(?:st|nd|rd|th)?)?\s+(?:of\s+)?({_MON})\.?,?(?:\s+(\d{{4}}))?\b"
    rf"|\b({_MON})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s+(\d{{4}}))?\b"
    r"|\b(\d{1,2})[/.-](\d{1,2})[/.-](\d{2,4})\b"
)
RELATIVE = re.compile(r"(?i)(?<!\w)(tomorrow|tmrw|udya|उद्या|kal tak|parso|day after tomorrow|next week|(?:by |till |before |on )?(monday|tuesday|wednesday|thursday|friday|saturday|sunday))(?!\w)")
WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]

PHONE = re.compile(r"(?<!\d)(?:\+91[\s-]?)?[6-9]\d{4}[\s-]?\d{5}(?!\d)")
EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKC", s or "").lower()
    s = re.sub(r"[^\w\s&]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def slugify(s: str) -> str:
    s = norm(s).replace("&", "and")
    return re.sub(r"\s+", "-", s)[:80] or "item"


def amount_value(text: str) -> tuple[Decimal | None, str]:
    """Parse the written figure. Multipliers are read from the words themselves, nothing is estimated."""
    t = text.strip()
    cur = "INR"
    num = re.search(r"\d[\d,]*(?:\.\d+)?", t)
    if not num:
        return None, cur
    try:
        value = Decimal(num.group(0).replace(",", ""))
    except InvalidOperation:
        return None, cur
    tail = t[num.end():].strip().lower()
    if tail.startswith("k"):
        value *= 1000
    elif tail.startswith(("lakh", "lac", "l")):
        value *= 100000
    return value, cur


def sentences(text: str) -> list[tuple[int, int]]:
    """Sentence spans (start, end) within text."""
    spans, start = [], 0
    for m in re.finditer(r"(?<=[.!?।])\s+(?=[A-Z0-9₹\"'(\u0900-\u097F@])|\n+|\s+[—–]\s+(?=[A-Z])", text):
        if m.start() > start:
            spans.append((start, m.start()))
        start = m.end()
    if start < len(text):
        spans.append((start, len(text)))
    out = []
    for a, b in spans:
        while a < b and text[a].isspace():
            a += 1
        while b > a and text[b - 1].isspace():
            b -= 1
        if b > a:
            out.append((a, b))
    return out


def _year_for(month: int, day: int, ref: date) -> int:
    """A date written without a year: the nearest one to the message date."""
    cands = []
    for y in (ref.year - 1, ref.year, ref.year + 1):
        try:
            cands.append(date(y, month, day))
        except ValueError:
            pass
    return min(cands, key=lambda d: abs((d - ref).days)).year if cands else ref.year


def find_dates(text: str, ref: date) -> list[dict]:
    out = []
    for m in DATE.finditer(text):
        try:
            if m.group(3):
                w = m.group(3).lower()
                d1, d2, mon, yr = int(m.group(1)), m.group(2), MONTHS.get(w, MONTHS.get(w[:3])), m.group(4)
                y = int(yr) if yr else _year_for(mon, d1, ref)
                start = date(y, mon, d1)
                end = date(y, mon, int(d2)) if d2 else None
            elif m.group(5):
                w = m.group(5).lower()
                mon, d1, yr = MONTHS.get(w, MONTHS.get(w[:3])), int(m.group(6)), m.group(7)
                y = int(yr) if yr else _year_for(mon, d1, ref)
                start, end = date(y, mon, d1), None
            else:
                d1, mon, y = int(m.group(8)), int(m.group(9)), int(m.group(10))
                y = y + 2000 if y < 100 else y
                start, end = date(y, mon, d1), None
        except (ValueError, KeyError):
            continue
        out.append({"start": m.start(), "end": m.end(), "text": m.group(0), "date": start, "until": end})
    for m in RELATIVE.finditer(text):
        word = m.group(1).lower()
        d = None
        if word in ("tomorrow", "tmrw", "udya", "उद्या", "kal tak"):
            d = ref + timedelta(days=1)
        elif word in ("parso", "day after tomorrow"):
            d = ref + timedelta(days=2)
        elif word == "next week":
            d = ref + timedelta(days=7 - ref.weekday())
        elif m.group(2):
            wd = WEEKDAYS.index(m.group(2).lower())
            delta = (wd - ref.weekday()) % 7 or 7
            d = ref + timedelta(days=delta)
        if d and not any(o["start"] <= m.start() < o["end"] for o in out):
            out.append({"start": m.start(), "end": m.end(), "text": m.group(0), "date": d, "until": None, "relative": True})
    return sorted(out, key=lambda o: o["start"])


def as_date(v) -> date:
    if isinstance(v, datetime):
        return v.date()
    return v


def fmt_date(d) -> str:
    if not d:
        return ""
    d = as_date(d)
    return f"{d.day} {d.strftime('%b %Y')}"


STOP = set("""a an the is was were be been are am of to in on at for by with and or what which who whom whose when where how
why did do does much many our we us you your i me my it its this that those these there their from as about into any some
was ka ki ke kya kitna kitni hai hain tha thi the ko se me mein ne aur ya kab kaun kahan kyun hota hua kaise
kay kiti hota hoti kon kuthe ani la chi cha che ne ahe aahe hote please tell know give show me last year this year ??""".split())


def keywords(q: str) -> list[str]:
    return [w for w in norm(q).split() if w not in STOP and len(w) > 1]
