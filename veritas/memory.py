"""Reading the memory: pages, answers, feeds. Everything is composed per viewer from what they may see."""
from __future__ import annotations

import re
from collections import OrderedDict, defaultdict
from datetime import date, datetime, timedelta, timezone

from . import db
from .access import LEVEL_RANK, Viewer, entity_visible, fact_clause, log_core, passage_clause, strictest
from .entities import Index, pick_event
from .textutil import fmt_date, keywords, norm

# ---------------------------------------------------------------- caches (keyed by viewer and memory version)
_cache: OrderedDict = OrderedDict()


def cached(key, fn):
    k = (key, db.version())
    if k in _cache:
        _cache.move_to_end(k)
        return _cache[k]
    v = fn()
    _cache[k] = v
    while len(_cache) > 400:
        _cache.popitem(last=False)
    return v


def cache_size() -> int:
    return len(_cache)


FACT_SELECT = """select f.*, s.title as source_title, s.origin, s.kind as source_kind, s.occurred_at as source_at,
       s.author_name, s.author_is_outsider, e.name as subject_name, e.slug as subject_slug, e.kind as subject_kind,
       op.name as owner_name, sp.name as said_by_name, pa.ordinal as passage_ordinal
  from facts f join sources s on s.id = f.source_id join passages pa on pa.id = f.passage_id
  left join entities e on e.id = f.subject_id left join people op on op.id = f.owner_person_id
  left join people sp on sp.id = f.said_by_person_id"""


def facts(v: Viewer, where="true", params=(), order="f.observed_at desc, f.id desc", limit=400, via="web", conn=None) -> list[dict]:
    rows = db.all(f"{FACT_SELECT} where {fact_clause(v)} and ({where}) order by {order} limit {int(limit)}", params, conn=conn)
    log_core(v, via, "fact", rows, conn=conn)
    return rows


def fact_clause_ids(v: Viewer) -> str:
    return f"select f.id from facts f where {fact_clause(v)}"


def passages(v: Viewer, where="true", params=(), order="pa.id", limit=200, via="web") -> list[dict]:
    rows = db.all(f"""select pa.*, s.title as source_title, s.origin, s.kind as source_kind, s.occurred_at as source_at, s.author_name
                      from passages pa join sources s on s.id = pa.source_id
                      where {passage_clause(v)} and ({where}) order by {order} limit {int(limit)}""", params)
    log_core(v, via, "passage", rows)
    return rows


# ---------------------------------------------------------------- labels
KIND_LABEL = {"amount": "Amount", "date": "Date", "decision": "Decision", "task": "Task", "promise": "Promise",
              "ask": "Asked for", "contact": "Contact", "responsibility": "Responsibility", "turnout": "Turnout",
              "lesson": "Lesson", "note": "Note"}


def fact_label(f: dict) -> str:
    attr = f["attribute"]
    if f["kind"] in ("amount", "turnout", "date", "contact"):
        return attr[0].upper() + attr[1:]
    return KIND_LABEL.get(f["kind"], f["kind"].title())


def said(f: dict) -> str | None:
    if f.get("attributed_to"):
        return f"{f['attributed_to']} said"
    return None


# ---------------------------------------------------------------- entities
def entity_by_slug(slug: str) -> dict | None:
    e = db.one("select * from entities where slug = %s", (slug,))
    while e and e["merged_into"]:
        e = db.one("select * from entities where id = %s", (e["merged_into"],))
    return e


def visible_entities(v: Viewer, kind: str | None = None) -> list[dict]:
    rows = db.all(f"""select e.id, e.kind, e.name, e.slug, count(distinct f.id) as n, max(f.observed_at) as last_at
                      from entities e
                      join (select f.id, f.subject_id as eid, f.observed_at from facts f where {fact_clause(v)}
                            union select f.id, fe.entity_id, f.observed_at from facts f join fact_entities fe on fe.fact_id = f.id
                            where {fact_clause(v)}) f on f.eid = e.id
                      where e.merged_into is null {"and e.kind = %s" if kind else ""}
                      group by e.id order by max(f.observed_at) desc""", (kind,) if kind else ())
    if kind in (None, "person", "team"):
        have = {r["id"] for r in rows}
        extra = db.all(f"""select e.id, e.kind, e.name, e.slug, 0 as n, null::timestamptz as last_at from entities e
                           where e.merged_into is null and (e.person_id is not null or e.team_id is not null)
                           {"and e.kind = %s" if kind else ""}""", (kind,) if kind else ())
        if v.active:
            rows += [r for r in extra if r["id"] not in have]
    return rows


def sidebar(v: Viewer) -> dict:
    def build():
        ents = visible_entities(v)
        groups = {"Events": [], "Teams": [], "Sponsors and vendors": [], "People": [], "Places": []}
        for e in ents:
            k = {"event": "Events", "team": "Teams", "sponsor": "Sponsors and vendors", "vendor": "Sponsors and vendors",
                 "person": "People", "place": "Places"}.get(e["kind"])
            if k:
                groups[k].append(e)
        for k in groups:
            groups[k].sort(key=lambda e: (-(int(re.search(r"(\d{4})$", e["name"]).group(1)) if re.search(r"(\d{4})$", e["name"]) else 0), e["name"]))
        has_money = bool(facts(v, "f.kind = 'amount' and f.status <> 'replaced'", limit=1))
        return {"groups": groups, "has_money": has_money}
    return cached(("sidebar", v.signature()), build)


def _marker_list():
    refs: list[dict] = []
    index: dict[int, int] = {}

    def mark(f: dict) -> int:
        pid = f["passage_id"]
        if pid not in index:
            refs.append({"n": len(refs) + 1, "passage_id": pid, "source_id": f["source_id"], "title": f["source_title"],
                         "origin": f["origin"], "at": f["source_at"], "level": f["level"]})
            index[pid] = len(refs)
        return index[pid]
    return refs, mark


def group_values(rows: list[dict], mark) -> list[dict]:
    """One line per attribute: the current value, or every disputed value side by side, plus history."""
    by_key: dict[str, list[dict]] = defaultdict(list)
    for f in rows:
        by_key[f["fact_key"]].append(f)
    out = []
    for key, fs in by_key.items():
        live = [f for f in fs if f["status"] != "replaced"]
        old = [f for f in fs if f["status"] == "replaced"]
        values = []
        for f in sorted(live, key=lambda x: x["observed_at"], reverse=True):
            same = next((x for x in values if _same(x["fact"], f)), None)
            if same:
                same["support"].append({"n": mark(f), "f": f})
            else:
                values.append({"fact": f, "support": [{"n": mark(f), "f": f}]})
        if not values:
            continue
        head = values[0]["fact"]
        out.append({"key": key, "label": fact_label(head), "values": values, "disputed": len(values) > 1,
                    "status": "disputed" if len(values) > 1 else head["status"],
                    "history": [{"f": f, "n": mark(f)} for f in sorted(old, key=lambda x: x["observed_at"])],
                    "last_confirmed": max((f["confirmed_at"] for f in live if f["confirmed_at"]), default=None),
                    "latest": max(f["observed_at"] for f in fs), "level": strictest(*[f["level"] for f in fs])})
    return sorted(out, key=lambda g: (_money_order(g["label"]), g["label"]))


def _money_order(label: str) -> int:
    l = label.lower()
    if l.startswith("total"):
        return 9
    if l.startswith("sponsor"):
        return 8
    return 0


def _same(a, b) -> bool:
    if a["value_num"] is not None and b["value_num"] is not None:
        return a["value_num"] == b["value_num"]
    if a["date_value"] and b["date_value"]:
        return a["date_value"] == b["date_value"]
    return norm(a["value"] or "") == norm(b["value"] or "")


def as_of(rows: list[dict], when) -> list[dict]:
    """What the club knew on a past date: only facts recorded by then, with the statuses they had then."""
    from datetime import datetime as _dt, time as _time, timezone as _tz
    cutoff = _dt.combine(when, _time.max, tzinfo=_tz.utc)
    kept = [dict(f) for f in rows if f["observed_at"] <= cutoff and f["created_at"] <= max(cutoff, f["created_at"])]
    ids = {f["id"] for f in kept}
    for f in kept:
        if f["status"] == "replaced" and (f["replaced_by"] not in ids):
            f["status"] = "new"
        if f["confirmed_at"] and f["confirmed_at"] > cutoff:
            f["confirmed_at"], f["confirmed_by"] = None, None
    groups: dict[str, list[dict]] = defaultdict(list)
    for f in kept:
        if f["status"] != "replaced":
            groups[f["fact_key"]].append(f)
    for key, fs in groups.items():
        distinct = []
        for f in fs:
            if not any(_same(f, d) for d in distinct):
                distinct.append(f)
        for f in fs:
            f["status"] = "disputed" if len(distinct) > 1 else ("confirmed" if f["confirmed_at"] else "new")
    return kept


def entity_page(v: Viewer, slug: str, via="web", when=None) -> dict | None:
    e = entity_by_slug(slug)
    if not e or not entity_visible(v, e["id"]):
        return None

    def build():
        rows = facts(v, """(f.subject_id = %s or exists (select 1 from fact_entities fe where fe.fact_id = f.id and fe.entity_id = %s)
                            or (%s::int is not null and (f.owner_person_id = %s or f.said_by_person_id = %s)))""",
                     (e["id"], e["id"], e["person_id"], e["person_id"], e["person_id"]), order="f.observed_at, f.id", via=via)
        if when:
            rows = as_of(rows, when)
        refs, mark = _marker_list()
        own = [f for f in rows if f["subject_id"] == e["id"]] if e["kind"] == "event" else rows
        sections = []
        money = group_values([f for f in own if f["kind"] == "amount"], mark)
        dates = group_values([f for f in own if f["kind"] == "date"], mark)
        turnout = group_values([f for f in own if f["kind"] == "turnout"], mark)
        summary = []
        for g in dates:
            if g["label"].lower() == "event date":
                summary.append(("When", g))
        for g in turnout:
            noun = re.search(r"\((\w+)\)", g["label"])
            summary.append((noun.group(1).capitalize() if noun else "Turnout", g))
        totals = [g for g in money if g["label"].lower().startswith("total")]
        for g in totals:
            summary.append((g["label"], g))

        def items(kinds):
            return [{"f": f, "n": mark(f)} for f in rows if f["kind"] in kinds and f["status"] != "replaced"
                    and (e["kind"] != "event" or f["subject_id"] == e["id"] or f["kind"] in ("task", "promise"))]
        if e["kind"] in ("sponsor", "vendor"):
            said_rows = [{"f": f, "n": mark(f)} for f in rows if f.get("attributed_to") and f["kind"] in ("ask", "promise", "note", "decision", "date")]
            if said_rows:
                sections.append({"id": "what-they-said", "title": "What they said", "kind": "list", "items": said_rows})
        if money:
            sections.append({"id": "money", "title": "Money", "kind": "values", "groups": [g for g in money if g not in totals] + totals})
        other_dates = [g for g in dates if g["label"].lower() != "event date"]
        if other_dates:
            sections.append({"id": "dates", "title": "Dates and deadlines", "kind": "values", "groups": other_dates})
        dec = items(("decision",))
        if dec:
            sections.append({"id": "decisions", "title": "Decisions", "kind": "list", "items": dec})
        tasks = [x for x in items(("task", "promise", "ask", "responsibility")) if not (e["kind"] in ("sponsor", "vendor") and x["f"].get("attributed_to"))]
        if tasks:
            sections.append({"id": "tasks", "title": "Tasks and promises", "kind": "tasks", "items": tasks})
        lessons = items(("lesson",))
        if lessons:
            sections.append({"id": "lessons", "title": "Lessons", "kind": "list", "items": lessons})
        contacts = group_values([f for f in rows if f["kind"] == "contact" and f["subject_id"] == e["id"]], mark)
        if contacts:
            sections.append({"id": "contacts", "title": "Contacts", "kind": "values", "groups": contacts})
        people = _related(v, e, rows, "person")
        orgs = _related(v, e, rows, ("sponsor", "vendor", "place"))
        events = _related(v, e, rows, "event")
        posts = []
        members = []
        if e["kind"] == "person" and e["person_id"]:
            posts = db.all("""select p.title, p.role::text as role, t.name as team, tm.starts_on, tm.ends_on from terms tm
                              join posts p on p.id = tm.post_id left join teams t on t.id = p.team_id
                              where tm.person_id = %s order by tm.starts_on desc""", (e["person_id"],))
        if e["kind"] == "team" and e["team_id"]:
            members = db.all("""select pe.name, en.slug, p.title, tm.starts_on, tm.ends_on from terms tm join posts p on p.id = tm.post_id
                                join people pe on pe.id = tm.person_id left join entities en on en.person_id = pe.id
                                where p.team_id = %s and (tm.ends_on is null or tm.ends_on >= current_date)
                                order by p.role, pe.name""", (e["team_id"],))
            events = [x for x in visible_entities(v, "event")
                      if db.one("select 1 from entities where id = %s and owner_team_id = %s", (x["id"], e["team_id"]))]
        sources = OrderedDict()
        for f in sorted(rows, key=lambda x: x["source_at"]):
            sources.setdefault(f["source_id"], {"id": f["source_id"], "title": f["source_title"], "origin": f["origin"],
                                                "at": f["source_at"], "kind": f["source_kind"]})
        history = [x for g in money + dates for x in g["history"]]
        disputes = sum(1 for g in money + dates + turnout if g["disputed"])
        aliases = [a["alias"] for a in db.all("select alias from aliases where entity_id = %s and norm <> %s order by length(alias)",
                                              (e["id"], norm(e["name"])))]
        owner_team = db.one("select t.name, en.slug from teams t left join entities en on en.team_id = t.id where t.id = %s",
                            (e["owner_team_id"],)) if e["owner_team_id"] else None
        level = strictest(*[f["level"] for f in rows]) if rows else "club"
        lead = _lead_sentence(e, summary, owner_team, orgs)
        last = max((f["observed_at"] for f in rows), default=None)
        confirmed = max((f["confirmed_at"] for f in rows if f["confirmed_at"]), default=None)
        return {"entity": e, "sections": sections, "summary": summary, "people": people, "orgs": orgs, "events": events,
                "refs": refs, "sources": list(sources.values()), "history": history, "disputes": disputes, "aliases": aliases,
                "posts": posts, "members": members, "owner_team": owner_team, "level": level, "lead": lead,
                "last_at": last, "confirmed_at": confirmed, "fact_count": len(rows)}
    page = cached(("page", slug, v.signature(), str(when)), build)
    if page and not when and e["kind"] in ("sponsor", "vendor"):
        page = {**page, "dealings": dealings(v, e)}
    if page and e["kind"] == "person" and e["person_id"]:
        page = {**page, "knows": knows_about(v, e["person_id"])}
    return page


def dealings(v: Viewer, e: dict) -> dict:
    """Sponsor and vendor memory: who spoke to whom, what was asked and promised, what is still owed."""
    rows = facts(v, "(f.subject_id = %s or exists (select 1 from fact_entities fe where fe.fact_id = f.id and fe.entity_id = %s))",
                 (e["id"], e["id"]), order="f.observed_at", via="sponsor")
    src_ids = list({f["source_id"] for f in rows})
    people = db.all("""select distinct on (pe.id) pe.id, pe.name, en.slug, s.title, s.occurred_at from sources s
                       join people pe on lower(s.meta->>'to') like '%%' || lower(pe.email) || '%%'
                                      or lower(s.meta->>'cc') like '%%' || lower(pe.email) || '%%' or pe.id = s.author_person_id
                       left join entities en on en.person_id = pe.id
                       where s.id = any(%s) and pe.email is not null
                       order by pe.id, s.occurred_at desc""", (src_ids,)) if src_ids else []
    refs, mark = _marker_list()
    owed = [{"f": f, "n": mark(f)} for f in rows if f["status"] != "replaced" and (
        ("pending" in f["attribute"]) or (f["kind"] == "promise" and f["attributed_to"] and not f["task_done"]))]
    asked = [{"f": f, "n": mark(f)} for f in rows if f["kind"] == "ask" and f["status"] != "replaced"]
    return {"people": people, "owed": owed, "asked": asked, "refs": refs}


def knows_about(v: Viewer, person_id: int, limit=8) -> list[dict]:
    """Who knows what: the subjects this person wrote or spoke about most, in material the viewer may see."""
    return db.all(f"""select en.name, en.slug, en.kind, count(*) as n, max(f.observed_at) as last_at
                      from facts f join entities en on en.id = f.subject_id
                      where {fact_clause(v)} and (f.said_by_person_id = %s or f.owner_person_id = %s
                             or exists (select 1 from sources s where s.id = f.source_id and s.author_person_id = %s))
                        and en.person_id is distinct from %s
                      group by en.id order by count(*) desc limit {int(limit)}""", (person_id, person_id, person_id, person_id))


def _lead_sentence(e, summary, owner_team, orgs) -> str:
    if e["kind"] != "event":
        return ""
    parts = [e["name"]]
    when = next((g for k, g in summary if k == "When"), None)
    place = next((o for o in orgs if o["kind"] == "place"), None)
    s = f"{e['name']} is an event"
    if owner_team:
        s += f" run by the {owner_team['name']} team"
    if when:
        s += f", on {when['values'][0]['fact']['value']}"
    if place:
        s += f", at {place['name']}"
    del parts
    return s + "."


def _related(v, e, rows, kinds) -> list[dict]:
    kinds = (kinds,) if isinstance(kinds, str) else kinds
    ids = [f["id"] for f in rows]
    if not ids:
        return []
    return db.all("""select en.id, en.name, en.slug, en.kind, count(*) as n from fact_entities fe join entities en on en.id = fe.entity_id
                     where fe.fact_id = any(%s) and en.kind = any(%s) and en.id <> %s and en.merged_into is null
                     group by en.id order by count(*) desc, en.name limit 12""", (ids, list(kinds), e["id"]))


def infer_event_teams(conn) -> None:
    """Which team runs each event: an explicit 'run by the X team', otherwise whoever talks about it most."""
    events = db.all("select id, name from entities where kind = 'event' and owner_team_id is null and merged_into is null", conn=conn)
    teams = db.all("select id, name from teams", conn=conn)
    for ev in events:
        best = None
        for t in teams:
            pat = f"%run by the {t['name']}%"
            if db.one("""select 1 from passages pa join facts f on f.passage_id = pa.id where f.subject_id = %s and pa.text ilike %s limit 1""",
                      (ev["id"], pat), conn=conn) or db.one("""select 1 from passages pa where pa.text ilike %s and pa.text ilike %s limit 1""",
                                                             (f"%{ev['name'].rsplit(' ', 1)[0]}%", pat), conn=conn):
                best = t["id"]
                break
        if best is None:
            row = db.one("""select p.team_id, count(*) n from facts f
                            join terms tm on tm.person_id = f.said_by_person_id and tm.starts_on <= f.observed_at::date
                                 and (tm.ends_on is null or tm.ends_on >= f.observed_at::date)
                            join posts p on p.id = tm.post_id and p.team_id is not null
                            where f.subject_id = %s group by p.team_id order by n desc limit 1""", (ev["id"],), conn=conn)
            best = row["team_id"] if row else None
        if best:
            db.run("update entities set owner_team_id = %s where id = %s", (best, ev["id"]), conn=conn)
            db.run("update facts set team_id = %s where subject_id = %s and team_id is null", (best, ev["id"]), conn=conn)
            db.run("""update passages set team_id = %s where team_id is null and id in (select passage_id from facts where subject_id = %s)""",
                       (best, ev["id"]), conn=conn)
    db.bump(conn)


# ---------------------------------------------------------------- search and answers
CAT_WORDS = {"venue": ["venue", "hall", "auditorium", "decor", "stage"], "food": ["food", "catering", "lunch", "plate", "khana"],
             "printing": ["printing", "poster", "banner", "print"], "prize": ["prize", "prizes"], "sound": ["sound", "lights"],
             "sponsorship": ["sponsor", "sponsorship", "sponsored"], "entry fee": ["fee", "entry", "registration fee"],
             "kit": ["kit", "kits"], "total": ["total", "overall", "spend", "spent", "whole"]}
MONEY_Q = re.compile(r"(?i)\b(cost|budget|price|spend|spent|amount|paid|pay|fee|fees|how much|kitna|kiti|rupees|₹|money|quote|quotation|bill|owed|pending|advance|kharcha)\b")
WHEN_Q = re.compile(r"(?i)\b(when|date|dates|kab|kadhi|deadline|schedule)\b")
WHO_Q = re.compile(r"(?i)\b(who|kaun|kon|whom|responsible|in charge|owner|handles?)\b")
COUNT_Q = re.compile(r"(?i)\b(how many|turnout|participants|attendance|teams came|kitne|kiti lok)\b")
LAST_YEAR = re.compile(r"(?i)\b(last year|previous year|pichle saal|magchya varshi|last time)\b")
THIS_YEAR = re.compile(r"(?i)\b(this year|is saal|ya varshi|upcoming|next)\b")


def season_ref(q: str, today: date | None = None) -> date:
    today = today or date.today()
    if LAST_YEAR.search(q):
        return today - timedelta(days=365)
    return today


def find_entities(v: Viewer, q: str) -> list[dict]:
    with db.tx() as c:
        idx = Index(c)
        ms = idx.mentions(q, season_ref(q))
    out, seen = [], set()
    for m in ms:
        if m["id"] in seen:
            continue
        seen.add(m["id"])
        if entity_visible(v, m["id"]):
            out.append(m)
    # A base name like "Circuit Sprint" with "last year": choose the right year
    return out


def _tsquery(q: str) -> str | None:
    words = [re.sub(r"[^\w]", "", w) for w in keywords(q)]
    words = [w for w in words if w]
    if not words:
        return None
    return " | ".join(f"{w}:*" for w in words)


def search_passages(v: Viewer, q: str, limit=8, via="web", entity_ids=()) -> list[dict]:
    tq = _tsquery(q)
    if not tq:
        return []
    rows = db.all(f"""select pa.*, s.title as source_title, s.origin, s.occurred_at as source_at, s.author_name, s.kind as source_kind,
                             ts_rank(pa.tsv, to_tsquery('simple', %s)) as rank
                      from passages pa join sources s on s.id = pa.source_id
                      where {passage_clause(v)} and pa.tsv @@ to_tsquery('simple', %s)
                      order by rank desc, s.occurred_at desc limit {int(limit) * 3}""", (tq, tq))
    rows = sorted(rows, key=lambda r: -r["rank"])[:limit]
    rows = _with_vectors(v, q, rows, limit)
    log_core(v, via, "passage", rows)
    return rows


def _with_vectors(v: Viewer, q: str, rows: list[dict], limit: int) -> list[dict]:
    """Hybrid search: add passages that mean the same thing in other words. Filtered by access exactly like text search."""
    from . import llm
    if not llm.available():
        return rows
    try:
        vec = llm.embed([q], task="RETRIEVAL_QUERY", levels=("club",))[0]
    except llm.ModelUnavailable:
        return rows
    lit = "[" + ",".join(f"{x:.6f}" for x in vec) + "]"
    near = db.all(f"""select pa.*, s.title as source_title, s.origin, s.occurred_at as source_at, s.author_name, s.kind as source_kind,
                             1 - (pa.embedding <=> %s::vector) as rank
                      from passages pa join sources s on s.id = pa.source_id
                      where {passage_clause(v)} and pa.embedding is not null
                      order by pa.embedding <=> %s::vector limit {int(limit)}""", (lit, lit))
    have = {r["id"] for r in rows}
    merged = rows + [dict(n, rank=n["rank"] * 0.1) for n in near if n["id"] not in have and n["rank"] > 0.55]
    return merged[:limit + 3]


def answer(v: Viewer, q: str, via="web", use_model=True) -> dict:
    """Answer from facts when one fits, else from passages. Sources, dates and disputes always travel with it."""
    q = q.strip()
    ents = find_entities(v, q)
    subject = next((e for e in ents if e["kind"] == "event"), None) or (ents[0] if ents else None)
    ref = season_ref(q)
    if subject and subject["kind"] == "event" and (LAST_YEAR.search(q) or THIS_YEAR.search(q)):
        base = re.sub(r"\s(19|20)\d{2}$", "", subject["name"])
        cands = [e for e in visible_entities(v, "event") if e["name"].startswith(base)]
        if cands:
            picked = pick_event([{**c, "person_id": None} for c in cands], ref)
            subject = {**subject, "id": picked["id"], "name": picked["name"]}
    words = set(keywords(q))
    cats = [c for c, ws in CAT_WORDS.items() if any(w in words or any(x.startswith(w) for x in words) for w in ws)]
    want = "amount" if MONEY_Q.search(q) else "date" if WHEN_Q.search(q) else "turnout" if COUNT_Q.search(q) else \
        "who" if WHO_Q.search(q) else None

    year = re.search(r"\b((?:19|20)\d{2})\b", q)
    candidates = []
    if want or cats:
        where = ["f.status <> 'replaced'"]
        params: list = []
        if subject:
            where.append("(f.subject_id = %s or exists (select 1 from fact_entities fe where fe.fact_id = f.id and fe.entity_id = %s))")
            params += [subject["id"], subject["id"]]
        if want == "amount" or (cats and want is None):
            where.append("f.kind = 'amount'")
        elif want == "date":
            where.append("f.kind = 'date'")
        elif want == "turnout":
            where.append("f.kind = 'turnout'")
        elif want == "who":
            where.append("f.kind in ('responsibility', 'task', 'contact')")
        rows = facts(v, " and ".join(where), tuple(params), via=via, limit=200)
        for f in rows:
            score = 0.0
            attr = f["attribute"].lower()
            for c in cats:
                if attr.startswith(c) or c in attr:
                    score += 3
            if cats and not any(c in attr for c in cats):
                score -= 2
            if "budget" in words and "budget" in attr:
                score += 1
            if ("cost" in words or "spent" in words or "bill" in words) and "cost" in attr:
                score += 1
            for w in words:
                if w in attr:
                    score += 0.5
            if subject and f["subject_id"] == subject["id"]:
                score += 2
            if year and f["subject_name"]:
                fy = re.search(r"((?:19|20)\d{2})$", f["subject_name"])
                if fy:
                    score += 3 if fy.group(1) == year.group(1) else -3
            if "advance" in attr and "advance" not in words:
                score -= 1.5
            if ("pending" in attr or "per " in attr) and not ({"pending", "owed", "per", "plate"} & words):
                score -= 1
            candidates.append((score, f))
    candidates.sort(key=lambda x: (-x[0], -x[1]["observed_at"].timestamp()))
    refs, mark = _marker_list()
    result = {"question": q, "subject": subject, "mode": "unknown", "groups": [], "passages": [], "refs": refs}
    if candidates and candidates[0][0] >= 1.5:
        best_key = candidates[0][1]["fact_key"]
        top = [f for s, f in candidates if f["fact_key"] == best_key]
        history = facts(v, "f.fact_key = %s and f.status = 'replaced'", (best_key,), via=via)
        groups = group_values(top + history, mark)
        also = []
        for s, f in candidates[1:]:
            if f["fact_key"] != best_key and s >= candidates[0][0] - 2 and f["fact_key"] not in also and len(also) < 3:
                also.append(f["fact_key"])
        extra = group_values([f for s, f in candidates if f["fact_key"] in also], mark)
        result.update(mode="fact", groups=groups, related=extra)
    related_passages = search_passages(v, q, limit=5, via=via)
    if result["mode"] != "fact":
        strong = [p for p in related_passages if p["rank"] > 0.01]
        asks_for_value = want in ("amount", "date", "turnout")
        if strong and not asks_for_value:
            result["mode"] = "passages"
        result["passages"] = [{"p": p, "n": _mark_passage(refs, p)} for p in related_passages]
    else:
        result["passages"] = []
    result["text"] = _plain_answer(result)
    result["ask"] = who_knows(v, q, exclude=v.person_id)
    if use_model and result["mode"] in ("fact", "passages"):
        from .compose import compose
        composed = compose(v, q, result)
        if composed:
            result["composed"] = composed
    return result


def _mark_passage(refs, p) -> int:
    for r in refs:
        if r["passage_id"] == p["id"]:
            return r["n"]
    refs.append({"n": len(refs) + 1, "passage_id": p["id"], "source_id": p["source_id"], "title": p["source_title"],
                 "origin": p["origin"], "at": p["source_at"], "level": p["level"]})
    return len(refs)


def _plain_answer(r: dict) -> str:
    if r["mode"] == "fact":
        g = r["groups"][0]
        subj = g["values"][0]["fact"]["subject_name"]
        head = f"{g['label']}" + (f" for {subj}" if subj else "")
        if g["disputed"]:
            vals = "; ".join(f"{x['fact']['value']} ({_who(x['fact'])}, {fmt_date(x['fact']['observed_at'])})" for x in g["values"])
            return f"{head} is disputed. The sources give: {vals}."
        f = g["values"][0]["fact"]
        w = f" — {said(f)}" if said(f) else ""
        return f"{head}: {f['value'] or f['quote']}{w} ({fmt_date(f['observed_at'])})."
    if r["mode"] == "passages":
        return "No single recorded fact answers this. These passages are the closest matches."
    return "I couldn't find this in the club's memory."


def _who(f):
    return f["attributed_to"] or f["said_by_name"] or f["source_title"]


def who_knows(v: Viewer, q: str, exclude=None, limit=3) -> list[dict]:
    """People who wrote or said the most about this, among material the asker may see."""
    tq = _tsquery(q)
    if not tq:
        return []
    rows = db.all(f"""select pe.id, pe.name, count(*) as n from passages pa join sources s on s.id = pa.source_id
                      join people pe on pe.id = coalesce(pa.speaker_person_id, s.author_person_id)
                      where {passage_clause(v)} and pa.tsv @@ to_tsquery('simple', %s) and pe.id <> %s
                        and exists (select 1 from terms tm where tm.person_id = pe.id and (tm.ends_on is null or tm.ends_on >= current_date))
                      group by pe.id order by n desc limit {int(limit)}""", (tq, exclude or 0))
    return rows


# ---------------------------------------------------------------- home
def home(v: Viewer) -> dict:
    person = db.one("select last_seen_at, prev_seen_at from people where id = %s", (v.person_id,))
    since = (person or {}).get("prev_seen_at") or datetime.now(timezone.utc) - timedelta(days=30)
    changed = facts(v, "f.created_at > %s and f.kind in ('amount', 'decision', 'date', 'task', 'promise', 'turnout')", (since,), limit=12)
    if not changed:
        changed = facts(v, "f.kind in ('decision', 'amount', 'date', 'promise')", limit=8)
        changed_label = "Recently recorded"
    else:
        changed_label = "Since your last visit"
    tasks = facts(v, """f.kind in ('task', 'promise') and f.owner_person_id = %s and not f.task_done and f.status <> 'replaced'
                        and (f.due_date >= current_date - 21 or (f.due_date is null and f.observed_at > now() - interval '60 days'))""",
                  (v.person_id,), order="f.due_date nulls last, f.observed_at desc", limit=10)
    reviews = review_queue(v, limit=50) if v.can_review() else []
    questions = db.all("""select q.*, pe.name as asker from questions q join people pe on pe.id = q.asked_by
                          where q.routed_to = %s and q.status = 'open' order by q.created_at desc""", (v.person_id,))
    upcoming = facts(v, """((f.kind = 'date' and f.date_value between current_date and current_date + 45)
                          or (f.due_date between current_date - 3 and current_date + 45)) and f.status <> 'replaced'""",
                     order="coalesce(f.date_value, f.due_date)", limit=8)
    return {"changed": changed, "changed_label": changed_label, "tasks": tasks, "reviews": reviews,
            "questions": questions, "upcoming": upcoming, "since": since}


# ---------------------------------------------------------------- timeline
def timeline(v: Viewer, season: int | None = None, kind: str | None = None, team: int | None = None) -> dict:
    today = date.today()
    season = season or (today.year + 1 if today.month >= 7 else today.year)
    start, end = date(season - 1, 7, 1), date(season, 6, 30)
    where = ["f.status <> 'replaced'", "coalesce(f.date_value, f.due_date, f.observed_at::date) between %s and %s"]
    params: list = [start, end]
    if kind:
        where.append("f.kind = %s")
        params.append(kind)
    if team:
        where.append("f.team_id = %s")
        params.append(team)
    rows = facts(v, " and ".join(where), tuple(params), order="coalesce(f.date_value, f.due_date, f.observed_at::date), f.id", limit=600)
    months = OrderedDict()
    d = start
    while d <= end:
        months[(d.year, d.month)] = {"label": d.strftime("%B %Y"), "items": []}
        d = date(d.year + (d.month == 12), d.month % 12 + 1, 1)
    for f in rows:
        when = f["date_value"] or f["due_date"] or f["observed_at"].date()
        key = (when.year, when.month)
        if key in months:
            months[key]["items"].append({"f": f, "when": when})
    seasons = [r["y"] for r in db.all("""select distinct case when extract(month from observed_at) >= 7 then extract(year from observed_at) + 1
                                          else extract(year from observed_at) end::int as y from facts order by y""")]
    return {"season": season, "months": months, "seasons": seasons or [season]}


# ---------------------------------------------------------------- connections map
def neighbours(v: Viewer, slug: str) -> dict | None:
    e = entity_by_slug(slug)
    if not e or not entity_visible(v, e["id"]):
        return None
    rows = facts(v, """(f.subject_id = %s or exists (select 1 from fact_entities fe where fe.fact_id = f.id and fe.entity_id = %s)
                        or (%s::int is not null and (f.owner_person_id = %s or f.said_by_person_id = %s)))""",
                 (e["id"], e["id"], e["person_id"], e["person_id"], e["person_id"]), limit=300)
    ids = [f["id"] for f in rows]
    near = db.all("""select en.id, en.name, en.slug, en.kind, count(distinct fe.fact_id) as n from fact_entities fe join entities en on en.id = fe.entity_id
                     where fe.fact_id = any(%s) and en.id <> %s and en.merged_into is null group by en.id order by n desc""", (ids, e["id"])) if ids else []
    if e["kind"] != "person":
        near_people = db.all("""select en.id, en.name, en.slug, 'person' as kind, count(*) as n from facts f join entities en on en.person_id = coalesce(f.owner_person_id, f.said_by_person_id)
                                where f.id = any(%s) and en.id <> %s group by en.id""", (ids, e["id"])) if ids else []
        have = {n["id"] for n in near}
        for p in near_people:
            if p["id"] not in have:
                near.append(p)
    cols = {"People": [], "Events": [], "Organisations and places": [], "Money": [], "Documents": []}
    for n in near:
        col = "People" if n["kind"] == "person" else "Events" if n["kind"] == "event" else "Organisations and places" if n["kind"] in ("sponsor", "vendor", "place") else "People" if n["kind"] == "team" else None
        if col:
            cols[col].append(n)
    seen = set()
    for f in rows:
        if f["kind"] == "amount" and f["status"] != "replaced" and f["fact_key"] not in seen:
            seen.add(f["fact_key"])
            cols["Money"].append({"label": fact_label(f), "value": f["value"], "status": f["status"], "source_id": f["source_id"],
                                  "passage_id": f["passage_id"], "level": f["level"], "attributed_to": f["attributed_to"]})
    docs = OrderedDict()
    for f in rows:
        docs.setdefault(f["source_id"], {"id": f["source_id"], "title": f["source_title"], "at": f["source_at"], "origin": f["origin"]})
    cols["Documents"] = list(docs.values())[:12]
    for k in ("People", "Events", "Organisations and places"):
        cols[k] = sorted(cols[k], key=lambda n: -n["n"])[:10]
    return {"entity": e, "cols": cols}


# ---------------------------------------------------------------- review queue
REVIEW_ORDER = {"conflict": 0, "quarantine": 1, "unsure": 2, "money": 3, "deadline": 4, "merge": 5, "instruction": 6}


def review_queue(v: Viewer, limit=20) -> list[dict]:
    if not v.can_review():
        return []
    rows = db.all("select * from reviews where status = 'open' order by created_at")
    out = []
    for r in rows:
        if r["kind"] in ("quarantine", "instruction") and not all(x.core for x in v.chain()):
            continue
        fs = []
        for fid in (r["fact_id"], r["other_fact_id"]):
            if fid:
                got = facts(v, "f.id = %s", (fid,), via="review")
                if not got:
                    break
                fs.append(got[0])
        else:
            if r["kind"] in ("money", "deadline") and r["source_id"]:
                kind_sql = "f.kind = 'amount'" if r["kind"] == "money" else "(f.due_date is not null or f.attribute like 'deadline%%')"
                group = facts(v, f"f.source_id = %s and {kind_sql} and f.status <> 'replaced'", (r["source_id"],), via="review")
                if not group:
                    continue
                r = {**r, "group": group}
            if r["kind"] == "merge":
                a = db.one("select * from entities where id = %s and merged_into is null", (r["entity_id"],))
                b = db.one("select * from entities where id = %s and merged_into is null", (r["other_entity_id"],))
                if not a or not b or not entity_visible(v, a["id"]) or not entity_visible(v, b["id"]):
                    continue
                r = {**r, "a": a, "b": b}
            if r["kind"] in ("quarantine", "instruction"):
                s = db.one("select id, title, author_name, author_email, body, occurred_at, status, level from sources where id = %s", (r["source_id"],))
                if not s:
                    continue
                r = {**r, "source": s}
            out.append({**r, "facts": fs})
    out.sort(key=lambda r: (REVIEW_ORDER.get(r["kind"], 9), r["created_at"]))
    return out[:limit]


def confirm_fact(fid: int, person_id: int, conn) -> None:
    db.run("""update facts set status = case when status = 'disputed' then status else 'confirmed'::fact_status end,
              confirmed_by = %s, confirmed_at = now() where id = %s""", (person_id, fid), conn=conn)
