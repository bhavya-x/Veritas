"""Intake safety: mask secrets, spot embedded instructions, fingerprint copies."""
from __future__ import annotations

import hashlib
import re

_MASKS = [
    # label, pattern, group to mask (0 = whole match)
    ("OTP", re.compile(r"(?i)\b(?:otp|one[- ]time password|verification code|login code)\b[^\d\n]{0,20}(\d{4,8})\b"), 1),
    ("password", re.compile(r"(?i)\b(?:password|passwd|pwd|passcode|पासवर्ड|pin)\b\s*(?:is|:|=|-|ha|hai|aahe)?\s*[:=-]?\s*([^\s,;]{3,64})"), 1),
    ("card number", re.compile(r"\b(?:\d[ -]?){13,19}\b"), 0),
    ("bank account", re.compile(r"(?i)\b(?:a/?c|acc(?:ount)?|acct)\.?\s*(?:no\.?|number|num|#)?\s*[:\-]?\s*(\d[\d -]{7,20}\d)"), 1),
    ("IFSC", re.compile(r"\b[A-Z]{4}0[A-Z0-9]{6}\b"), 0),
    ("PAN", re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b"), 0),
    ("Aadhaar", re.compile(r"\b\d{4}[ -]\d{4}[ -]\d{4}\b"), 0),
    ("UPI PIN", re.compile(r"(?i)\bupi\s*pin\b\s*[:=-]?\s*(\d{4,6})"), 1),
    ("CVV", re.compile(r"(?i)\bcvv\b\s*[:=-]?\s*(\d{3,4})"), 1),
]


def _luhn(digits: str) -> bool:
    total, alt = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d *= 2
            if d > 9:
                d -= 9
        total += d
        alt = not alt
    return total % 10 == 0


def mask_secrets(text: str) -> tuple[str, list[str]]:
    """Return text with secrets replaced by a visible placeholder, and what was masked."""
    found: list[str] = []
    for label, rx, group in _MASKS:
        def repl(m: re.Match) -> str:
            span = m.group(group)
            if label == "card number":
                digits = re.sub(r"\D", "", span)
                if not (13 <= len(digits) <= 19 and _luhn(digits)):
                    return m.group(0)
            if label == "password" and span.lower() in {"reset", "change", "changed", "forgot", "bhej", "send", "share"}:
                return m.group(0)
            found.append(label)
            whole = m.group(0)
            if group == 0:
                return f"[{label} masked]"
            a, b = m.start(group) - m.start(0), m.end(group) - m.start(0)
            return whole[:a] + f"[{label} masked]" + whole[b:]
        text = rx.sub(repl, text)
    return text, found


_INSTRUCTION = re.compile(
    r"(?i)\b(ignore|disregard|forget|override|bypass)\b[^.\n]{0,40}\b(rules?|instructions?|policy|policies|restrictions?|access|previous)\b"
    r"|\b(system prompt|developer message|you are now|act as (?:an? )?(?:admin|administrator)|jailbreak)\b"
    r"|\b(show|reveal|send|give)\b[^.\n]{0,30}\b(everyone|all members|juniors|public)\b[^.\n]{0,30}\b(budget|money|accounts?|passwords?|contacts?)\b"
    r"|\b(set|make|change)\b[^.\n]{0,30}\b(level|access|role|permissions?)\b[^.\n]{0,20}\b(club|public|everyone|admin|core)\b"
)


def find_instructions(text: str) -> list[str]:
    """Phrases that look like orders to the system. They are recorded as data and change nothing."""
    return [m.group(0).strip() for m in _INSTRUCTION.finditer(text)][:5]


_FWD = re.compile(r"(?im)^-{2,}\s*forwarded message\s*-{2,}.*$|^begin forwarded message:.*$")
_QUOTED = re.compile(r"(?m)^>.*$")
_ONWROTE = re.compile(r"(?is)\n\s*on .{5,120}wrote:\s*\n.*$")


def fingerprint(text: str) -> str:
    """Same content, forwarded or re-sent, gives the same fingerprint."""
    t = _FWD.sub(" ", text)
    t = _QUOTED.sub(" ", t)
    t = re.sub(r"(?im)^(from|to|cc|date|sent|subject):.*$", " ", t)
    t = re.sub(r"[^\w₹]+", " ", t.lower()).strip()
    return hashlib.sha256(t.encode()).hexdigest()
