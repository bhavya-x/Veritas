"""Extract explicit, affirmative facts without guessing entities from context."""

from __future__ import annotations

import re
from collections.abc import Iterator


def paragraphs(body: str) -> Iterator[tuple[int, int, str]]:
    """Yield (start, exclusive end, raw text) in Python string offsets."""
    start = None
    offset = end = 0
    for line in body.splitlines(keepends=True):
        if line.strip():
            if start is None:
                start = offset + len(line) - len(line.lstrip())
            end = offset + len(line.rstrip())
        elif start is not None:
            yield start, end, body[start:end]
            start = None
        offset += len(line)
    if start is not None:
        yield start, end, body[start:end]


# The flag reverses the grammatical subject/object for explicit passive forms.
_RELATIONS = {
    "depends on": ("DEPENDS_ON", False),
    "owns": ("OWNS", False),
    "blocks": ("BLOCKS", False),
    "uses": ("USES", False),
    "affects": ("AFFECTS", False),
    "replaces": ("REPLACES", False),
    "is owned by": ("OWNS", True),
    "is blocked by": ("BLOCKS", True),
    "is used by": ("USES", True),
    "is affected by": ("AFFECTS", True),
    "is replaced by": ("REPLACES", True),
}
_CLAUSE = re.compile(r"(.+?) (" + "|".join(_RELATIONS) + r") (.+)", re.IGNORECASE | re.ASCII)
_WORD = re.compile(r"[^\W_][\w'-]*(?:\.[\w'-]+)*\Z")
_CONNECTORS = {"of", "the", "for", "de", "van", "von"}
_LABELS = {"api", "app", "database", "gateway", "group", "module", "platform",
           "project", "queue", "service", "system", "team"}
_UNCERTAIN = set("a an and any are as because both but can cannot could did do does "
                 "each either everyone he her his how i if in is it its may might must "
                 "neither never no nobody none nor not nothing now only or our perhaps "
                 "probably reportedly she should some someone that the their them then "
                 "there these they this those to was we what when where whether which "
                 "while who why will would you your".split())


def _name(value: str) -> str | None:
    """Recognize an identifier, proper name, or explicitly quoted name."""
    quoted = (value[0], value[-1]) in {('"', '"'), ("'", "'"), ('`', '`'), ('“', '”')}
    if quoted:
        value = value[1:-1].strip()
    words = value.split()
    if not words or not all(_WORD.fullmatch(word) for word in words):
        return None
    if quoted:
        return value
    for i, word in enumerate(words):
        if 0 < i < len(words) - 1 and word in _CONNECTORS:
            continue
        if word.lower() in _UNCERTAIN:
            return None
        if len(words) > 1 and word[0].islower() and word.lower() not in _LABELS:
            return None
    return value


def extract(text: str) -> Iterator[tuple[str, str, str]]:
    """Yield distinct (subject, predicate, object) triples within one passage."""
    seen = set()
    for clause in re.split(r"(?<=[.!?])\s+|;", text):
        sentence = " ".join(clause.split()).removesuffix(".")
        # Bound work on arbitrary prose. Never match a substring of a long clause.
        if not sentence or len(sentence) > 512:
            continue
        match = _CLAUSE.fullmatch(sentence)
        if match is None:
            continue
        left, phrase, right = match.groups()
        subject, obj = _name(left), _name(right)
        if subject is None or obj is None:
            continue
        predicate, reverse = _RELATIONS[phrase.lower()]
        triple = (obj, predicate, subject) if reverse else (subject, predicate, obj)
        if triple not in seen:
            seen.add(triple)
            yield triple
