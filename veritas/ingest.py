"""Sources in, facts out. One function files anything: mail, chat export, sheet, transcript, note."""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timezone

from . import db
from .access import strictest
from .entities import ORG_RX, Index, clean_org
from .extract_rules import extract, extract_row
from .policy import classify
from .safety import find_instructions, fingerprint, mask_secrets
from .textutil import as_date

SINGLE_VALUED = {"amount", "date", "turnout"}


@dataclass
class Item:
    kind: str
    title: str
    origin: str
    occurred_at: datetime
    body: str = ""
    messages: list[dict] | None = None      # {text, speaker, at, key}
    external_id: str | None = None
    author_name: str | None = None
    author_email: str | None = None
    organisation: str | None = None
    recipients: list[str] = field(default_factory=list)
    meta: dict = field(default_factory=dict)
    attachments: list["Item"] = field(default_factory=list)
    live: bool = False                       # arrived through automatic intake
    level: str | None = None
    team_id: int | None = None
    owner_id: int | None = None
    blob: bytes | None = None                # image or audio waiting for the model
    mime: str | None = None


def _members(conn):
    people = db.all("select id, name, email, phone from people", conn=conn)
    return ({(p["email"] or "").lower(): p for p in people if p["email"]},
            {re.sub(r"\D", "", p["phone"] or "")[-10:] for p in people if p["phone"]})


def _paragraphs(body: str) -> list[tuple[int, int]]:
    spans = []
    for m in re.finditer(r"[^\n](?:.|\n(?!\s*\n))*", body):
        a, b = m.start(), m.end()
        while b > a and body[b - 1].isspace():
            b -= 1
        if b > a:
            spans.append((a, b))
    return spans


FWD_BLOCK = re.compile(r"(?is)-{2,}\s*forwarded message\s*-{2,}\s*\n(.*?)\n\s*\n(.*)$|begin forwarded message:\s*\n(.*?)\n\s*\n(.*)$")


def _unwrap_forward(item: Item, emails: dict) -> None:
    """A member forwarding a vendor's mail: accept it because of the member, attribute it to the vendor."""
    if item.kind != "email" or not item.body:
        return
    m = FWD_BLOCK.search(item.body)
    if not m:
        return
    head, inner = (m.group(1), m.group(2)) if m.group(1) is not None else (m.group(3), m.group(4))
    fm = re.search(r"(?im)^from:\s*(.+)$", head)
    if not fm:
        return
    from email.utils import parseaddr, parsedate_to_datetime
    name, addr = parseaddr(fm.group(1))
    item.meta = {**item.meta, "forwarded_by": item.author_email, "forwarded_by_name": item.author_name}
    if addr and addr.lower() not in emails:
        item.author_name, item.author_email = name or addr, addr.lower()
    dm = re.search(r"(?im)^date:\s*(.+)$", head)
    if dm:
        try:
            d = parsedate_to_datetime(dm.group(1).strip())
            item.occurred_at = d if d.tzinfo else d.replace(tzinfo=timezone.utc)
        except (TypeError, ValueError):
            pass
    item.body = inner.strip()


def ingest(item: Item, connection_id: int, conn, index: Index | None = None) -> dict:
    connection = db.one("select * from connections where id = %s", (connection_id,), conn=conn)
    if not connection or not connection["enabled"]:
        return {"status": "skipped", "reason": "connection is switched off"}
    index = index or Index(conn)
    club = db.one("select address, settings from club where id = 1", conn=conn) or {"address": None, "settings": {}}
    emails, phones = _members(conn)
    trusted = {s.lower() for s in (club["settings"] or {}).get("trusted_senders", [])}
    _unwrap_forward(item, emails)
    forwarder = emails.get((item.meta.get("forwarded_by") or "").lower())

    # Who wrote it
    author = emails.get((item.author_email or "").lower())
    if not author and item.author_name:
        hit = index.get(item.author_name, "person")
        if hit and hit["person_id"]:
            author = db.one("select id, name, email from people where id = %s", (hit["person_id"],), conn=conn)
    outsider = bool(item.author_email) and not author and (item.author_email or "").lower() != (club["address"] or "").lower()
    full_text = item.body if item.messages is None else "\n".join(m["text"] for m in item.messages)

    # Secrets never become facts: mask before anything is stored or read
    masked_all: list[str] = []
    body, found = mask_secrets(item.body or "")
    masked_all += found
    messages = None
    if item.messages is not None:
        messages = []
        for m in item.messages:
            t, f = mask_secrets(m["text"])
            masked_all += f
            messages.append({**m, "text": t})
    title, f = mask_secrets(item.title)
    masked_all += f
    instructions = find_instructions(full_text + "\n" + item.title)

    fp = fingerprint(body if messages is None else "\n".join(f"{m.get('speaker') or ''}: {m['text']}" for m in messages))
    existing = None
    if item.external_id:
        existing = db.one("select * from sources where connection_id = %s and external_id = %s", (connection_id, item.external_id), conn=conn)

    # A chat export dropped in again: add only what is new
    if existing and messages is not None and item.kind == "chat":
        return _append_messages(existing, messages, item, conn, index, masked_all)
    if existing and existing["body_hash"] == fp:
        return {"status": "unchanged", "source_id": existing["id"]}

    # Forwarded or re-sent copy of something already filed
    if not existing and (body.strip() or messages):
        dup = db.one("select id, title from sources where body_hash = %s and duplicate_of is null and status = 'active' limit 1", (fp,), conn=conn)
        if dup:
            row = db.one("""insert into sources (connection_id, kind, external_id, title, author_name, author_email, author_person_id,
                              origin, occurred_at, body, body_hash, duplicate_of, level, flags)
                            values (%s,%s,%s,%s,%s,%s,%s,%s,%s,'',%s,%s,'core',%s) returning id""",
                         (connection_id, item.kind, item.external_id, title, item.author_name, item.author_email,
                          author["id"] if author else None, item.origin, item.occurred_at, fp, dup["id"],
                          db_json({"copy_of": dup["title"]})), conn=conn)
            return {"status": "duplicate", "source_id": row["id"], "duplicate_of": dup["id"], "title": dup["title"]}

    # Unknown senders wait in quarantine when they arrive on their own
    known_sender = bool(item.author_email) and bool(db.one(
        "select 1 from sources where lower(author_email) = %s and status = 'active' limit 1", ((item.author_email or "").lower(),), conn=conn))
    quarantined = item.live and outsider and not forwarder and not known_sender \
        and (item.author_email or "").lower() not in trusted and (item.author_email or "").split("@")[-1].lower() not in trusted

    org_name = item.organisation
    if outsider and not org_name:
        tail = "\n".join(body.strip().splitlines()[-6:])
        m = ORG_RX.search(tail) or ORG_RX.search(body)
        org_name = clean_org(m.group(1)) if m else None
    org_kind = ("sponsor" if re.search(r"(?i)sponsor", full_text) else "vendor") if org_name else None

    default_level = item.level or connection["default_level"]
    if re.search(r"(?i)\bcore (meeting|team only|only|committee)\b", item.title + " " + (body or "")[:300]):
        default_level = strictest(default_level, "core")
    team_id = item.team_id or connection["default_team_id"]
    owner_id = item.owner_id or connection["owner_id"]

    flags = {}
    if masked_all:
        flags["masked"] = sorted(set(masked_all))
    if instructions:
        flags["instructions"] = instructions
    if item.blob is not None:
        flags["awaiting_model"] = True

    version = 1
    if existing:
        version = existing["version"] + 1
        db.run("update passages set is_current = false where source_id = %s", (existing["id"],), conn=conn)
        db.run("""update facts set status = 'replaced', replaced_note = 'edited out'
                  where source_id = %s and status <> 'replaced'""", (existing["id"],), conn=conn)
        db.run("""update sources set body = %s, body_hash = %s, version = %s, title = %s, flags = %s, received_at = now(),
                  occurred_at = %s where id = %s""",
               (body, fp, version, title, db_json(flags), item.occurred_at, existing["id"]), conn=conn)
        source_id = existing["id"]
    else:
        row = db.one("""insert into sources (connection_id, kind, external_id, title, author_name, author_email, author_person_id,
                          author_is_outsider, organisation, origin, occurred_at, body, body_hash, level, team_id, owner_id,
                          status, flags, meta)
                        values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) returning id""",
                     (connection_id, item.kind, item.external_id, title, item.author_name, item.author_email,
                      author["id"] if author else None, outsider, org_name, item.origin, item.occurred_at, body, fp,
                      default_level, team_id, owner_id, "quarantined" if quarantined else "active", db_json(flags),
                      db_json({**item.meta, "recipients": item.recipients})), conn=conn)
        source_id = row["id"]

    if quarantined:
        db.run("insert into reviews (kind, reason, source_id) values ('quarantine', %s, %s)",
               (f"Mail from an unknown sender, {item.author_name or ''} <{item.author_email}>: “{title}”", source_id), conn=conn)
        db.bump(conn)
        return {"status": "quarantined", "source_id": source_id}

    result = _file_passages(source_id, version, body, messages, item, conn, index,
                            author=author, org_name=org_name, org_kind=org_kind, default_level=default_level,
                            team_id=team_id, owner_id=owner_id, emails=emails, phones=phones)
    if existing:
        _link_versions(source_id, conn)
    db.run("""update sources s set level = coalesce((select p.level from passages p where p.source_id = s.id and p.is_current
              order by array_position(array['club','team','core','personal']::access_level[], p.level) desc limit 1), s.level)
              where s.id = %s""", (source_id,), conn=conn)
    if instructions:
        db.run("insert into reviews (kind, reason, source_id) values ('instruction', %s, %s)",
               (f"“{title}” contains text that reads like an order to the system (“{instructions[0][:80]}”). "
                "It was filed as ordinary data and changed nothing.", source_id), conn=conn)
    for att in item.attachments:
        att.live = item.live
        att.author_email = att.author_email or item.author_email
        att.author_name = att.author_name or item.author_name
        att.organisation = att.organisation or org_name
        sub = ingest(att, connection_id, conn, index)
        if sub.get("source_id"):
            db.run("update sources set parent_id = %s where id = %s and id <> %s", (source_id, sub["source_id"], source_id), conn=conn)
        result.setdefault("attachments", []).append(sub)
    db.run("update connections set last_sync_at = now(), status = case when simulated then 'simulated' else 'connected' end where id = %s", (connection_id,), conn=conn)
    db.bump(conn)
    return {"status": "updated" if existing else "filed", "source_id": source_id, **result,
            "masked": sorted(set(masked_all)), "instructions": bool(instructions)}


def db_json(d):
    from psycopg.types.json import Jsonb
    return Jsonb(d)


def _context_event(title: str, body: str, index: Index, ref: date) -> int | None:
    from .extract_rules import discover
    discover(title, index, ref)
    ms = [m for m in index.mentions(title, ref) if m["kind"] == "event"]
    if ms:
        return ms[0]["id"]
    ms = [m for m in index.mentions(body[:4000], ref) if m["kind"] == "event"]
    if ms:
        counts = {}
        for m in ms:
            counts[m["id"]] = counts.get(m["id"], 0) + 1
        return max(counts, key=counts.get)
    # Nothing named: a planning chat or meeting is usually about the next event coming up
    best = None
    for rows in index.by_norm.values():
        for r in rows:
            y = re.search(r"((?:19|20)\d{2})$", r["name"])
            if r["kind"] == "event" and y:
                days = (date(int(y.group(1)), 2, 15) - ref).days
                if 0 <= days <= 120 and (best is None or days < best[0]):
                    best = (days, r["id"])
    return best[1] if best else None


def _file_passages(source_id, version, body, messages, item: Item, conn, index: Index, *, author, org_name, org_kind,
                   default_level, team_id, owner_id, emails, phones, start_ordinal=1) -> dict:
    ref = as_date(item.occurred_at)
    from .extract_rules import discover
    if body:
        discover(body, index, ref)
    if messages:
        for m in messages:
            discover(m["text"], index, as_date(m.get("at") or item.occurred_at))
    outsider = None
    if org_name:
        eid, _ = index.ensure(org_kind or "vendor", org_name)
        outsider = {"entity_id": eid, "name": org_name, "kind": org_kind}
    context_event = _context_event(item.title, body or "\n".join(m["text"] for m in messages or []), index, ref)

    if messages is not None:
        units = []
        for m in messages:
            units.append((m["text"], m.get("speaker"), m.get("at") or item.occurred_at, m.get("key"), m))
    else:
        units = [(body[a:b], None, item.occurred_at, None, None) for a, b in _paragraphs(body)]

    n_passages = n_facts = 0
    money_facts, deadline_facts = [], []
    offset = 0
    ordinal = start_ordinal
    prev = ""
    for text, speaker, at, key, msg in units:
        if not text.strip():
            continue
        start = body.find(text, offset) if messages is None else 0
        if messages is None:
            offset = start + len(text)
        spk_person = None
        if speaker:
            hit = index.get(speaker, "person")
            if hit and hit["person_id"]:
                spk_person = {"person_id": hit["person_id"], "name": hit["name"]}
        elif author:
            spk_person = {"person_id": author["id"], "name": author["name"]}
        if msg and msg.get("cells") is not None:
            drafts = extract_row(text, msg["cells"], msg.get("money_columns", []), index=index, ref=as_date(at),
                                 speaker=spk_person, context_event=context_event, title=item.title)
        else:
            drafts = extract(text, index=index, ref=as_date(at), speaker=spk_person,
                             outsider=outsider if (not speaker or not spk_person) else None,
                             context_event=context_event, title=item.title, prev=prev)
        prev = text
        sponsor_named = any(m["kind"] == "sponsor" for m in index.mentions(text, as_date(at)))
        cls = classify(text, default_level=default_level, default_team=team_id, owner_id=owner_id,
                       outsider_org_kind=org_kind, mentions_sponsor=sponsor_named, member_emails=set(emails), member_phones=phones,
                       has_money_facts=any(d.get("is_money") for d in drafts))
        msg_hash = hashlib.sha256(f"{key}|{speaker}|{text}".encode()).hexdigest() if key else None
        row = db.one("""insert into passages (source_id, version, ordinal, start_at, end_at, text, speaker, speaker_person_id,
                           said_at, msg_hash, level, team_id, owner_id, is_money)
                        values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                        on conflict do nothing returning *""",
                     (source_id, version, ordinal, start, start + len(text), text, speaker,
                      spk_person["person_id"] if spk_person else None, at, msg_hash, cls["level"], cls["team_id"],
                      cls["owner_id"], cls["is_money"]), conn=conn)
        if not row:
            continue
        ordinal += 1
        n_passages += 1
        for d in drafts:
            fid = add_fact(d, row, at, conn, index)
            if fid:
                n_facts += 1
                if d["kind"] == "amount":
                    money_facts.append(fid)
                if d.get("due_date") or d["kind"] == "date" and d["attribute"].startswith("deadline"):
                    deadline_facts.append(fid)
    if item.kind in ("email", "note", "image", "calendar") and n_passages:
        # A message is read as a whole: its strictest part sets the level for all of it, money included.
        agg = db.one("""select array_agg(level::text) as levels, bool_or(is_money) as money from passages
                        where source_id = %s and version = %s""", (source_id, version), conn=conn)
        lvl = strictest(*agg["levels"])
        db.run("update passages set level = %s, is_money = %s where source_id = %s and version = %s",
               (lvl, agg["money"], source_id, version), conn=conn)
        db.run("""update facts set level = %s, is_money = case when kind = 'contact' then false else %s end
                  where source_id = %s and not level_override and level <> 'personal'""", (lvl, agg["money"], source_id), conn=conn)
    title = item.title
    # Old history does not need checking line by line; only recent money and future deadlines come to review.
    recent = (datetime.now(timezone.utc) - item.occurred_at).days <= 90
    if deadline_facts:
        deadline_facts = [r["id"] for r in db.all("""select id from facts where id = any(%s)
                          and coalesce(due_date, date_value) >= current_date - 7""", (deadline_facts,), conn=conn)]
    if not recent:
        money_facts = []
    if money_facts:
        db.run("insert into reviews (kind, reason, source_id, fact_id) values ('money', %s, %s, %s)",
               (f"Check {len(money_facts)} amount{'s' if len(money_facts) > 1 else ''} read from “{title}”.", source_id, money_facts[0]), conn=conn)
    if deadline_facts:
        db.run("insert into reviews (kind, reason, source_id, fact_id) values ('deadline', %s, %s, %s)",
               (f"Check {len(deadline_facts)} deadline{'s' if len(deadline_facts) > 1 else ''} read from “{title}”.", source_id, deadline_facts[0]), conn=conn)
    return {"passages": n_passages, "facts": n_facts}


def _append_messages(existing, messages, item, conn, index, masked) -> dict:
    max_ord = db.one("select coalesce(max(ordinal), 0) as n from passages where source_id = %s", (existing["id"],), conn=conn)["n"]
    known = {r["msg_hash"] for r in db.all("select msg_hash from passages where source_id = %s", (existing["id"],), conn=conn)}
    fresh = [m for m in messages if hashlib.sha256(f"{m.get('key')}|{m.get('speaker')}|{m['text']}".encode()).hexdigest() not in known]
    if not fresh:
        return {"status": "unchanged", "source_id": existing["id"], "passages": 0, "facts": 0, "skipped_messages": len(messages)}
    emails, phones = _members(conn)
    conn_row = db.one("select * from connections where id = %s", (existing["connection_id"],), conn=conn)
    res = _file_passages(existing["id"], existing["version"], "", fresh, item, conn, index, author=None, org_name=None,
                         org_kind=None, default_level=existing["level"], team_id=existing["team_id"] or conn_row["default_team_id"],
                         owner_id=existing["owner_id"], emails=emails, phones=phones, start_ordinal=max_ord + 1)
    db.run("update sources set body_hash = %s, received_at = now() where id = %s",
           (fingerprint("\n".join(f"{m.get('speaker') or ''}: {m['text']}" for m in messages)), existing["id"]), conn=conn)
    db.bump(conn)
    return {"status": "appended", "source_id": existing["id"], **res, "skipped_messages": len(messages) - len(fresh)}


def add_fact(d: dict, passage: dict, at, conn, index: Index) -> int | None:
    text = passage["text"]
    quote = text[d["quote_start"]:d["quote_end"]].strip()
    if not quote:
        return None
    if d.get("value") and d["value"] not in quote:
        return None           # a figure must be in the quoted words, exactly
    subj = d.get("subject_id")
    ent = db.one("select slug, owner_team_id from entities where id = %s", (subj,), conn=conn) if subj else None
    slug = ent["slug"] if ent else "club"
    if d["kind"] in SINGLE_VALUED:
        key = f"{slug}|{d['attribute']}"
    else:
        key = f"{slug}|{d['kind']}|{passage['id']}:{d['quote_start']}"
    if db.one("select 1 from facts where passage_id = %s and fact_key = %s and coalesce(value, '') = coalesce(%s, '')",
              (passage["id"], key, d.get("value")), conn=conn):
        return None
    level = strictest(passage["level"], d.get("force_level"))
    team_id = passage["team_id"] or (ent["owner_team_id"] if ent else None)
    is_money = passage["is_money"] or d.get("is_money", False)
    if d["kind"] == "contact":
        is_money = False
    row = db.one("""insert into facts (kind, attribute, fact_key, subject_id, statement, quote, value, value_num, currency,
                      date_value, until_date, due_date, owner_person_id, attributed_to, said_by_person_id, passage_id, source_id,
                      quote_start, quote_end, confidence, extractor, level, team_id, owner_id, is_money, observed_at, is_update)
                    values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) returning id""",
                 (d["kind"], d["attribute"], key, subj, quote[:400], quote, d.get("value"), d.get("value_num"), d.get("currency"),
                  d.get("date_value"), d.get("until"), d.get("due_date"), d.get("owner_person_id"), d.get("attributed_to"),
                  d.get("said_by"), passage["id"], passage["source_id"], d["quote_start"], d["quote_end"], d.get("confidence", 0.7),
                  d.get("extractor", "rules"), level, team_id, passage["owner_id"], is_money, at, d.get("is_update", False)), conn=conn)
    fid = row["id"]
    for eid, role in set(d.get("mentions", [])):
        db.run("insert into fact_entities (fact_id, entity_id, role) values (%s,%s,%s) on conflict do nothing", (fid, eid, role), conn=conn)
    if subj:
        db.run("insert into fact_entities (fact_id, entity_id, role) values (%s,%s,'subject') on conflict do nothing", (fid, subj), conn=conn)
    if d.get("owner_person_id"):
        pe = db.one("select id from entities where person_id = %s", (d["owner_person_id"],), conn=conn)
        if pe:
            db.run("insert into fact_entities (fact_id, entity_id, role) values (%s,%s,'owner') on conflict do nothing", (fid, pe["id"]), conn=conn)
    if d.get("confidence", 1) < 0.6:
        db.run("insert into reviews (kind, reason, fact_id) values ('unsure', %s, %s)",
               (f"Not sure what this figure is for: “{quote[:120]}”", fid), conn=conn)
    if d["kind"] in SINGLE_VALUED:
        apply_updates(key, conn)
    return fid


def _differs(a, b) -> bool:
    if a["value_num"] is not None and b["value_num"] is not None:
        return a["value_num"] != b["value_num"]
    if a["date_value"] and b["date_value"]:
        return a["date_value"] != b["date_value"]
    return (a["value"] or "").strip().lower() != (b["value"] or "").strip().lower()


def apply_updates(key: str, conn) -> None:
    """Clear updates replace older values, history kept. Real contradictions are flagged, never silently won."""
    facts = db.all("""select * from facts where fact_key = %s and (status <> 'replaced' or replaced_note = 'superseded')
                      order by observed_at, id""", (key,), conn=conn)
    live = [f for f in facts if f["status"] != "replaced"]
    for newer in live:
        if not newer["is_update"] and not newer["attributed_to"]:
            continue
        for older in live:
            if older["id"] == newer["id"] or older["observed_at"] > newer["observed_at"] or older["status"] == "replaced":
                continue
            same_party = newer["attributed_to"] and newer["attributed_to"] == older["attributed_to"]
            if newer["is_update"] or same_party:
                if _differs(older, newer):
                    db.run("update facts set status = 'replaced', replaced_by = %s, replaced_note = 'superseded' where id = %s",
                           (newer["id"], older["id"]), conn=conn)
                    older["status"] = "replaced"
    recompute_disputes(key, conn)


def recompute_disputes(key: str, conn) -> None:
    live = db.all("select * from facts where fact_key = %s and status <> 'replaced' order by observed_at desc, id desc", (key,), conn=conn)
    values = []
    for f in live:
        if not any(not _differs(f, v) for v in values):
            values.append(f)
    if len(values) > 1:
        for f in live:
            db.run("update facts set status = 'disputed' where id = %s", (f["id"],), conn=conn)
        a, b = values[0], values[1]
        if not db.one("select 1 from reviews where kind = 'conflict' and status = 'open' and (fact_id in (%s, %s) or other_fact_id in (%s, %s))",
                      (a["id"], b["id"], a["id"], b["id"]), conn=conn):
            db.run("insert into reviews (kind, reason, fact_id, other_fact_id) values ('conflict', %s, %s, %s)",
                   (f"Two sources disagree on the {a['attribute']}: {a['value']} and {b['value']}.", a["id"], b["id"]), conn=conn)
    else:
        for f in live:
            if f["status"] == "disputed":
                db.run("update facts set status = case when confirmed_by is not null then 'confirmed'::fact_status else 'new'::fact_status end where id = %s",
                       (f["id"],), conn=conn)
        ids = [f["id"] for f in live]
        if ids:
            db.run("update reviews set status = 'resolved', resolution = 'no longer disputed', resolved_at = now() where kind = 'conflict' and status = 'open' and (fact_id = any(%s) or other_fact_id = any(%s))",
                   (ids, ids), conn=conn)


def _link_versions(source_id: int, conn) -> None:
    olds = db.all("select id, fact_key from facts where source_id = %s and replaced_note = 'edited out' and replaced_by is null", (source_id,), conn=conn)
    for o in olds:
        new = db.one("select id from facts where source_id = %s and fact_key = %s and status <> 'replaced' order by id desc limit 1",
                     (source_id, o["fact_key"]), conn=conn)
        if new:
            db.run("update facts set replaced_by = %s where id = %s", (new["id"], o["id"]), conn=conn)
    for k in {o["fact_key"] for o in olds}:
        recompute_disputes(k, conn)


def forget_source(source_id: int, conn) -> dict:
    """Remove a source and everything derived from it: passages, facts, reviews, page content, caches."""
    ids = [r["id"] for r in db.all("""with recursive tree as (select id from sources where id = %s
                                        union select s.id from sources s join tree t on s.parent_id = t.id or s.duplicate_of = t.id)
                                      select id from tree""", (source_id,), conn=conn)]
    keys = {r["fact_key"] for r in db.all("select fact_key from facts where source_id = any(%s)", (ids,), conn=conn)}
    restored = [r["id"] for r in db.all("""select f.id from facts f join facts n on n.id = f.replaced_by
                                           where n.source_id = any(%s) and f.source_id <> all(%s)""", (ids, ids), conn=conn)]
    n_facts = db.one("select count(*) as n from facts where source_id = any(%s)", (ids,), conn=conn)["n"]
    blobs = [r["k"] for r in db.all("select meta->>'blob' as k from sources where id = any(%s) and meta ? 'blob'", (ids,), conn=conn)]
    db.run("delete from sources where id = any(%s)", (ids,), conn=conn)
    for k in blobs:     # the original recording or photo goes too, unless another source still uses it
        db.run("delete from files where key = %s and not exists (select 1 from sources where meta->>'blob' = %s)", (k, k), conn=conn)
    if restored:
        db.run("update facts set status = 'new', replaced_by = null, replaced_note = null where id = any(%s)", (restored,), conn=conn)
    for k in keys:
        recompute_disputes(k, conn)
    # names known only from the forgotten material disappear too
    db.run("""delete from entities e where e.person_id is null and e.team_id is null
              and not exists (select 1 from facts f where f.subject_id = e.id)
              and not exists (select 1 from fact_entities fe where fe.entity_id = e.id)
              and not exists (select 1 from aliases a where a.entity_id = e.id and a.origin = 'manual')""", conn=conn)
    db.bump(conn)
    return {"sources": len(ids), "facts": n_facts}


def release(source_id: int, conn, trust_sender: bool = False) -> dict:
    """Let a quarantined item in."""
    s = db.one("select * from sources where id = %s and status = 'quarantined'", (source_id,), conn=conn)
    if not s:
        return {"status": "missing"}
    if trust_sender and s["author_email"]:
        club = db.one("select settings from club where id = 1", conn=conn)
        st = dict(club["settings"])
        st["trusted_senders"] = sorted(set(st.get("trusted_senders", [])) | {s["author_email"].lower()})
        db.run("update club set settings = %s where id = 1", (db_json(st),), conn=conn)
    db.run("delete from sources where id = %s", (source_id,), conn=conn)
    meta = s["meta"] or {}
    item = Item(kind=s["kind"], title=s["title"], origin=s["origin"], occurred_at=s["occurred_at"], body=s["body"],
                external_id=s["external_id"], author_name=s["author_name"], author_email=s["author_email"],
                organisation=s["organisation"], recipients=meta.get("recipients", []), meta=meta, live=False)
    return ingest(item, s["connection_id"], conn)


def utcnow():
    return datetime.now(timezone.utc)
