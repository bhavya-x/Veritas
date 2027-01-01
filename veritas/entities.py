"""People, events, sponsors, vendors and places, under every name they go by."""
from __future__ import annotations

import re
from datetime import date

from rapidfuzz import fuzz

from . import db
from .textutil import norm, slugify

EVENT_WORDS = r"(?:Sprint|Fest|Hackathon|Workshop|Bootcamp|Expo|Symposium|Meetup|Competition|Quiz|Seminar|Webinar|Summit|Challenge|Talk Series|Conclave|Carnival|Showcase|Olympiad)"
EVENT_RX = re.compile(rf"\b((?:[A-Z][\w&'-]*[ \t]){{1,3}}{EVENT_WORDS})(?:[ \t]((?:19|20)\d{{2}}))?\b")
ORG_SUFFIX = r"(?:Pvt\.?\s?Ltd\.?|Private Limited|LLP|Ltd\.?|Components|Decorators|Decor|Caterers|Printers|Print Point|Technologies|Electronics|Solutions|Enterprises|Traders|Events|Systems|Labs|Foundation|Industries|Motors|Bank)"
ORG_RX = re.compile(rf"\b((?:[A-Z][\w&.'-]+[ \t]){{1,3}}{ORG_SUFFIX}(?:[ \t](?:Pvt\.?[ \t]?Ltd\.?|Private Limited|LLP))?)")
PLACE_RX = re.compile(r"\b((?:[A-Z][\w'-]+[ \t]){1,3}(?:Auditorium|Hall(?:[ \t]\d+)?|Lab|Ground|Amphitheatre|Lawn|Canteen|Campus|Room[ \t]\d+))\b")
HONORIFIC_RX = re.compile(r"\b(?:Mr|Ms|Mrs|Dr|Prof)\.?[ \t]((?:[A-Z][a-z]+[ \t]?){1,3})")
ORG_TAIL = re.compile(r"\s+(?:Pvt\.?\s?Ltd\.?|Private Limited|LLP|Ltd\.?)$", re.I)


def clean_org(name: str) -> str:
    return ORG_TAIL.sub("", name.strip()).strip()


class Index:
    """In-memory alias index for one ingestion run."""

    def __init__(self, conn):
        self.conn = conn
        self.reload()

    def reload(self):
        rows = db.all("""select a.alias, a.norm, e.id, e.kind, e.name, e.person_id from aliases a
                         join entities e on e.id = a.entity_id where e.merged_into is null""", conn=self.conn)
        self.by_norm: dict[str, list[dict]] = {}
        for r in rows:
            self.by_norm.setdefault(r["norm"], []).append(r)
        self._rx = None

    def _regex(self):
        if self._rx is None:
            names = sorted({r["alias"] for rs in self.by_norm.values() for r in rs}, key=len, reverse=True)
            parts = [r"\s+".join(map(re.escape, n.split())) for n in names if len(n) >= 2]
            self._rx = re.compile(r"(?<![\w@])(" + "|".join(parts) + r")(?![\w])", re.I) if parts else None
        return self._rx

    def mentions(self, text: str, ref: date | None = None) -> list[dict]:
        rx = self._regex()
        if not rx:
            return []
        out = []
        for m in rx.finditer(text):
            alias = m.group(1)
            # Short all-caps aliases (acronyms) must match case exactly.
            cands = self.by_norm.get(norm(alias), [])
            cands = [c for c in cands if not (len(c["alias"]) <= 3 and c["alias"].isupper() and alias != c["alias"])]
            if not cands:
                continue
            ent = pick_event(cands, ref) if len(cands) > 1 else cands[0]
            out.append({"start": m.start(), "end": m.end(), "text": alias, "id": ent["id"], "kind": ent["kind"],
                        "name": ent["name"], "person_id": ent["person_id"], "ambiguous": len({c['id'] for c in cands}) > 1 and ent.get("_guess", False)})
        return out

    def get(self, name: str, kind: str | None = None) -> dict | None:
        cands = self.by_norm.get(norm(name), [])
        if kind:
            cands = [c for c in cands if c["kind"] == kind] or cands
        return cands[0] if cands else None

    def ensure(self, kind: str, name: str, origin: str = "auto", extra_aliases=()) -> tuple[int, bool]:
        """Find or create. Returns (entity id, created)."""
        name = re.sub(r"\s+", " ", name).strip(" .,-")
        if kind in ("vendor", "sponsor"):
            name = clean_org(name)
        hit = self.get(name)
        if hit and (hit["kind"] == kind or {hit["kind"], kind} <= {"vendor", "sponsor"}):
            if kind == "sponsor" and hit["kind"] == "vendor":
                db.run("update entities set kind = 'sponsor' where id = %s", (hit["id"],), conn=self.conn)
                for rows in self.by_norm.values():
                    for r in rows:
                        if r["id"] == hit["id"]:
                            r["kind"] = "sponsor"
            return hit["id"], False
        # Same thing under a shorter or longer name ("Sai Decor" / "Shree Sai Decorators")
        similar = self.similar(kind, name)
        if similar and similar[1] == "sure":
            self.add_alias(similar[0]["id"], name, "auto")
            return similar[0]["id"], False
        slug = unique_slug(name, self.conn)
        row = db.one("insert into entities (kind, name, slug) values (%s, %s, %s) returning id", (kind, name, slug), conn=self.conn)
        eid = row["id"]
        self.add_alias(eid, name, origin)
        for a in extra_aliases:
            self.add_alias(eid, a, origin)
        if kind in ("vendor", "sponsor"):
            words = [w for w in name.split() if w[0].isupper()]
            if len(words) >= 3:
                acronym = "".join(w[0] for w in words)
                if not self.by_norm.get(norm(acronym)):
                    self.add_alias(eid, acronym, "auto")
        if similar and similar[1] == "maybe":
            db.run("""insert into reviews (kind, reason, entity_id, other_entity_id)
                      values ('merge', %s, %s, %s)""",
                   (f"“{name}” and “{similar[0]['name']}” may be the same {kind}.", eid, similar[0]["id"]), conn=self.conn)
        return eid, True

    def add_alias(self, eid: int, alias: str, origin: str):
        n = norm(alias)
        if not n:
            return
        db.run("insert into aliases (entity_id, alias, norm, origin) values (%s, %s, %s, %s) on conflict do nothing",
               (eid, alias.strip(), n, origin), conn=self.conn)
        kind = db.one("select kind, name, person_id from entities where id = %s", (eid,), conn=self.conn)
        self.by_norm.setdefault(n, []).append({"alias": alias.strip(), "norm": n, "id": eid, "kind": kind["kind"],
                                               "name": kind["name"], "person_id": kind["person_id"]})
        self._rx = None

    def similar(self, kind: str, name: str):
        n = norm(name)
        tokens = n.split()
        best = None
        for key, rows in self.by_norm.items():
            for r in rows:
                if r["kind"] != kind and not ({r["kind"], kind} <= {"vendor", "sponsor"}):
                    continue
                other = key.split()
                y1, y2 = re.search(r"(19|20)\d{2}$", n), re.search(r"(19|20)\d{2}$", r["name"])
                if (y1 or y2) and (not y1 or not y2 or y1.group(0) != y2.group(0)):
                    continue            # Circuit Sprint 2026 and 2027 are different events
                # every token of the shorter name starts a token of the longer one, in order
                short, long_ = (tokens, other) if len(tokens) <= len(other) else (other, tokens)
                it = iter(long_)
                prefix_match = len(short) >= 2 and all(any(t2.startswith(t) for t2 in it) for t in short)
                if prefix_match and kind in ("vendor", "sponsor", "place"):
                    return r, "sure"
                score = fuzz.token_set_ratio(n, key)
                if score >= 86 and (best is None or score > best[1]):
                    best = (r, score)
        if best:
            return best[0], "maybe"
        return None


def pick_event(cands: list[dict], ref: date | None):
    """'Circuit Sprint' in a December 2025 message means Circuit Sprint 2026, not 2027."""
    def year(c):
        m = re.search(r"(19|20)\d{2}$", c["name"])
        return int(m.group(0)) if m else None
    dated = [c for c in cands if year(c)]
    if ref and dated:
        best = min(dated, key=lambda c: abs((date(year(c), 2, 15) - ref).days))
        if abs((date(year(best), 2, 15) - ref).days) <= 280:
            return best
    undated = [c for c in cands if not year(c)]
    if undated:
        return undated[0]
    c = dict(max(dated, key=year))
    c["_guess"] = True
    return c


def unique_slug(name: str, conn) -> str:
    base = slugify(name)
    slug, n = base, 2
    while db.one("select 1 from entities where slug = %s", (slug,), conn=conn):
        slug, n = f"{base}-{n}", n + 1
    return slug


def merge(keep: int, drop: int, conn) -> None:
    db.run("update aliases set entity_id = %s where entity_id = %s and norm not in (select norm from aliases where entity_id = %s)", (keep, drop, keep), conn=conn)
    db.run("delete from aliases where entity_id = %s", (drop,), conn=conn)
    db.run("update facts set subject_id = %s where subject_id = %s", (keep, drop), conn=conn)
    db.run("""insert into fact_entities (fact_id, entity_id, role) select fact_id, %s, role from fact_entities where entity_id = %s
              on conflict do nothing""", (keep, drop), conn=conn)
    db.run("delete from fact_entities where entity_id = %s", (drop,), conn=conn)
    db.run("update entities set merged_into = %s where id = %s", (keep, drop), conn=conn)
    rekey(keep, conn)
    db.bump(conn)


def split_alias(entity_id: int, alias: str, conn) -> int:
    """Give an alias its own entity again; facts whose quote uses that alias move with it."""
    ent = db.one("select * from entities where id = %s", (entity_id,), conn=conn)
    slug = unique_slug(alias, conn)
    new = db.one("insert into entities (kind, name, slug) values (%s, %s, %s) returning id", (ent["kind"], alias, slug), conn=conn)["id"]
    db.run("update aliases set entity_id = %s where entity_id = %s and norm = %s", (new, entity_id, norm(alias)), conn=conn)
    db.run("insert into aliases (entity_id, alias, norm, origin) values (%s, %s, %s, 'manual') on conflict do nothing", (new, alias, norm(alias)), conn=conn)
    moved = db.all("select id from facts where subject_id = %s and quote ilike %s", (entity_id, f"%{alias}%"), conn=conn)
    for f in moved:
        db.run("update facts set subject_id = %s where id = %s", (new, f["id"]), conn=conn)
        db.run("update fact_entities set entity_id = %s where fact_id = %s and entity_id = %s", (new, f["id"], entity_id), conn=conn)
    rekey(entity_id, conn)
    rekey(new, conn)
    db.bump(conn)
    return new


def rekey(entity_id: int, conn) -> None:
    ent = db.one("select slug from entities where id = %s", (entity_id,), conn=conn)
    db.run("update facts set fact_key = %s || '|' || attribute where subject_id = %s", (ent["slug"], entity_id), conn=conn)
