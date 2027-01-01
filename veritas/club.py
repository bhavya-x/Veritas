"""Club, people, posts, terms and connections."""
from __future__ import annotations

import re
import secrets as pysecrets
from datetime import date, timedelta

from . import db
from .entities import Index, unique_slug
from .ingest import db_json
from .textutil import norm, slugify

CORE_POSTS = re.compile(r"(?i)\b(president|vice[- ]president|secretary|general secretary|treasurer|joint treasurer|chair(?:person)?|convenor|core)\b")
LEAD_POSTS = re.compile(r"(?i)\b(lead|head|captain|coordinator)\b")
JUNIOR_POSTS = re.compile(r"(?i)\b(volunteer|junior|trainee|first[- ]year|fy|intern)\b")
ALUMNI_POSTS = re.compile(r"(?i)\b(alumn\w*|former|ex[- ])\b")
ADVISOR_POSTS = re.compile(r"(?i)\b(faculty|advisor|adviser|mentor|professor|prof\.?)\b")

CONNECTIONS = [
    ("club_mail", "Club mail address", "club",
     "Reads mail sent, CC'd or forwarded to the club address, with attachments. Nothing in anyone's personal inbox."),
    ("drive", "Google Drive and Sheets", "club", "Reads files in the folders you choose, and later edits to them. Sheets are read row by row."),
    ("calendar", "Google Calendar", "club", "Reads events, attendees and dates on the club calendar."),
    ("meetings", "Meetings and voice notes", "team", "Takes Meet transcripts, or recordings you upload, and writes minutes, decisions and tasks."),
    ("telegram", "Telegram bot", "club", "Reads groups the bot is added to. Answers questions and sends reminders."),
    ("whatsapp", "WhatsApp exports", "team", "Reads chat exports you drop in. Only new messages are added each time."),
    ("slack", "Slack", "club", "Reads only channels the app is invited to."),
    ("discord", "Discord", "club", "Reads only channels the bot is invited to."),
    ("bulk", "Bulk import", "club", "Reads a zip or folder of old material once."),
    ("capture", "Quick capture", "club", "A line, a forwarded message or a photo of a bill sent to the bot or typed here."),
]


def role_for(title: str) -> str:
    if ALUMNI_POSTS.search(title):
        return "alumni"
    if ADVISOR_POSTS.search(title):
        return "advisor"
    if CORE_POSTS.search(title):
        return "core"
    if JUNIOR_POSTS.search(title):
        return "junior"
    if LEAD_POSTS.search(title):
        return "lead"
    return "member"


def term_start(on: date | None = None) -> date:
    on = on or date.today()
    return date(on.year if on.month >= 7 else on.year - 1, 7, 1)


def create_club(name: str, short: str | None, address: str | None, conn, demo=False) -> None:
    db.run("""insert into club (id, name, short_name, address, is_demo, settings) values (1, %s, %s, %s, %s, %s)
              on conflict (id) do update set name = excluded.name, short_name = excluded.short_name, address = excluded.address""",
           (name, short or name, address, demo, db_json({"tier": "free", "cap_usd": 5, "trusted_senders": []})), conn=conn)
    for kind, label, level, _ in CONNECTIONS:
        if not db.one("select 1 from connections where kind = %s", (kind,), conn=conn):
            db.run("insert into connections (kind, label, default_level, enabled, secret) values (%s, %s, %s, %s, %s)",
                   (kind, label, level, kind in ("bulk", "capture", "whatsapp"), pysecrets.token_urlsafe(24)), conn=conn)


def team_id(name: str, conn) -> int:
    name = name.strip()
    row = db.one("select id from teams where lower(name) = lower(%s)", (name,), conn=conn)
    if row:
        return row["id"]
    tid = db.one("insert into teams (name, slug) values (%s, %s) returning id", (name, slugify(name)), conn=conn)["id"]
    slug = unique_slug(name + " team", conn)
    eid = db.one("insert into entities (kind, name, slug, team_id) values ('team', %s, %s, %s) returning id",
                 (f"{name} team", slug, tid), conn=conn)["id"]
    for a in (f"{name} team", name):
        db.run("insert into aliases (entity_id, alias, norm, origin) values (%s,%s,%s,'member-list') on conflict do nothing",
               (eid, a, norm(a)), conn=conn)
    return tid


def add_person(name: str, email: str | None, conn, nicknames=(), phone=None, is_admin=False) -> int:
    row = db.one("select id from people where lower(email) = lower(%s)", (email,), conn=conn) if email else None
    if not row:
        row = db.one("select id from people where lower(name) = lower(%s)", (name,), conn=conn)
    if row:
        pid = row["id"]
        db.run("update people set email = coalesce(%s, email), phone = coalesce(%s, phone), is_admin = is_admin or %s, invited = true where id = %s",
               (email, phone, is_admin, pid), conn=conn)
    else:
        pid = db.one("insert into people (name, email, phone, is_admin) values (%s, %s, %s, %s) returning id",
                     (name, email.lower() if email else None, phone, is_admin), conn=conn)["id"]
    ent = db.one("select id from entities where person_id = %s", (pid,), conn=conn)
    if not ent:
        ent = db.one("insert into entities (kind, name, slug, person_id) values ('person', %s, %s, %s) returning id",
                     (name, unique_slug(name, conn), pid), conn=conn)
    aliases = {name, *nicknames}
    plain = re.sub(r"^(?:prof|dr|mr|ms|mrs)\.?\s+", "", name, flags=re.I)
    if plain != name:
        aliases |= {plain, f"{name.split()[0]} {plain.split()[-1]}", plain.split()[-1]}
    first = plain.split()[0]
    if plain == name and not db.one("select 1 from people where id <> %s and split_part(name, ' ', 1) ilike %s", (pid, first), conn=conn):
        aliases.add(first)
    for a in aliases:
        if a and len(a) >= 2:
            db.run("insert into aliases (entity_id, alias, norm, origin) values (%s, %s, %s, 'member-list') on conflict do nothing",
                   (ent["id"], a, norm(a)), conn=conn)
    return pid


def assign(person_id: int, title: str, conn, team: str | None = None, role: str | None = None,
           starts_on: date | None = None, ends_on: date | None = None) -> int:
    role = role or role_for(title)
    if team is None:
        m = re.match(r"(?i)^(.+?)\s+(lead|head|member|volunteer|junior|coordinator|captain|team)$", title.strip())
        if m and role in ("lead", "member", "junior"):
            team = m.group(1)
    tid = team_id(team, conn) if team else None
    post = db.one("select id from posts where title = %s and team_id is not distinct from %s", (title, tid), conn=conn)
    if not post:
        post = db.one("insert into posts (title, role, team_id) values (%s, %s, %s) returning id", (title, role, tid), conn=conn)
    db.run("insert into terms (post_id, person_id, starts_on, ends_on) values (%s, %s, %s, %s)",
           (post["id"], person_id, starts_on or term_start(), ends_on), conn=conn)
    db.bump(conn)
    return post["id"]


MEMBER_LINE = re.compile(r"^\s*(?P<name>[^(<—–\-,|]+?)\s*(?:\((?P<nick>[^)]*)\))?\s*(?:<(?P<email>[^>]+)>|(?P<email2>[\w.+-]+@[\w.-]+))?\s*(?:[—–\-,|:]\s*(?P<post>.+))?$")


def parse_member_list(text: str) -> list[dict]:
    """'Aditi Kulkarni (Adu) <aditi@x.edu> — Treasurer'. One per line; post and email are optional."""
    out = []
    for line in text.splitlines():
        if not line.strip() or line.strip().startswith("#"):
            continue
        m = MEMBER_LINE.match(line)
        if not m:
            continue
        post = (m.group("post") or "Member").strip()
        team = None
        tm = re.search(r"(?i)[,;]\s*(?:team\s*:?\s*)?([A-Z][\w &]+?)\s*team\s*$", post)
        if tm:
            team = tm.group(1)
            post = post[:tm.start()].strip()
        out.append({"name": m.group("name").strip(), "nicknames": [n.strip() for n in (m.group("nick") or "").split(",") if n.strip()],
                    "email": (m.group("email") or m.group("email2") or "").strip().lower() or None, "post": post, "team": team,
                    "role": role_for(post)})
    return out


def handover(post_id: int, new_person_id: int, conn, on: date | None = None, old_becomes: str | None = "Alumni") -> dict:
    """Move a post to its next holder. Access follows the post, so it moves the same moment."""
    on = on or date.today()
    current = db.all("""select tm.*, p.title from terms tm join posts p on p.id = tm.post_id
                        where tm.post_id = %s and (tm.ends_on is null or tm.ends_on >= %s) and tm.starts_on <= %s""",
                     (post_id, on, on), conn=conn)
    for t in current:
        db.run("update terms set ends_on = %s where id = %s", (on - timedelta(days=1), t["id"]), conn=conn)
        if old_becomes:
            assign(t["person_id"], old_becomes, conn, role=role_for(old_becomes), starts_on=on)
    # The new holder's previous post ends where it would clash (one post per person in the same team)
    db.run("insert into terms (post_id, person_id, starts_on) values (%s, %s, %s)", (post_id, new_person_id, on), conn=conn)
    db.bump(conn)
    return {"previous": [t["person_id"] for t in current], "new": new_person_id}


def connection_by_kind(kind: str, conn=None) -> dict | None:
    return db.one("select * from connections where kind = %s order by id limit 1", (kind,), conn=conn)


def club_row():
    return db.one("select * from club where id = 1")
