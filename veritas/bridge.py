"""Automatic intake. The Apps Script inside the club's Google account pushes new mail, Drive files,
Sheets, Calendar events and Meet transcripts here. Each push is authenticated with that connection's secret.
"""
from __future__ import annotations

import base64
import hmac
import re
from datetime import datetime, timezone

from fastapi import Request
from fastapi.responses import JSONResponse

from . import db, jobs, memory
from .access import viewer_for
from .app import app
from .entities import Index
from .ingest import Item, ingest
from .parsers import parse_file, sheet_rows
from .textutil import fmt_date

MAX_ITEMS = 50


def _dt(v) -> datetime:
    if not v:
        return datetime.now(timezone.utc)
    if isinstance(v, (int, float)):
        return datetime.fromtimestamp(v / 1000 if v > 1e11 else v, timezone.utc)
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except ValueError:
        return datetime.now(timezone.utc)


def _auth(request: Request, kinds: tuple[str, ...]) -> dict | None:
    token = (request.headers.get("authorization") or "").removeprefix("Bearer ").strip()
    if not token:
        return None
    for c in db.all("select * from connections where kind = any(%s)", (list(kinds),)):
        if c["secret"] and hmac.compare_digest(c["secret"], token):
            return c
    return None


def _addr(s: str) -> tuple[str, str]:
    m = re.match(r'\s*"?([^"<]*?)"?\s*<([^>]+)>', s or "")
    if m:
        return m.group(1).strip(), m.group(2).strip().lower()
    return (s or "").strip(), (s or "").strip().lower()


QUESTION = re.compile(r"(?i)^\s*(\?|ask\s*:|question\s*:|q\s*:)")


def _question_reply(it: dict, sender_email: str, club_address: str | None) -> dict | None:
    """A member writes a question to the club address: answer it as that member."""
    subject = it.get("subject") or ""
    body = (it.get("body") or "").strip()
    recipients = [_addr(x)[1] for x in re.split(r",(?![^<]*>)", (it.get("to") or "") + "," + (it.get("cc") or "")) if x.strip()]
    only_club = club_address and recipients and all(r == club_address for r in recipients)
    first = body.splitlines()[0] if body else ""
    if not (QUESTION.match(subject) or (only_club and first.rstrip().endswith("?") and len(body) < 400)):
        return None
    person = db.one("select id from people where lower(email) = %s and invited", (sender_email,))
    if not person:
        return None            # unknown senders get no answer at all
    v = viewer_for(person["id"])
    if not v or not v.active:
        return None
    q = QUESTION.sub("", subject).strip() if QUESTION.match(subject) else first
    if len(q) < 4:
        q = first
    a = memory.answer(v, q, via="mail", use_model=True)
    lines = [memory._plain_answer(a) if not a.get("composed") else a["composed"]["text"], ""]
    if a["mode"] == "fact":
        for g in a["groups"][:1]:
            for val in g["values"]:
                f = val["fact"]
                lines.append(f"• {f['value']} — “{f['quote'][:160]}” ({f['source_title']}, {fmt_date(f['observed_at'])})"
                             + (f", {f['attributed_to']} said" if f["attributed_to"] else ""))
            if g["disputed"]:
                lines.append("The sources disagree; this is flagged for the committee.")
    elif a["mode"] == "passages":
        for x in a["passages"][:3]:
            lines.append(f"• “{x['p']['text'][:200]}” ({x['p']['source_title']}, {fmt_date(x['p']['source_at'])})")
    else:
        lines.append("Reply to this mail with “ask the committee” and your question will be passed on.")
    lines += ["", "— Veritas, the club's memory. Answered from records you have access to."]
    return {"messageId": it.get("id"), "threadId": it.get("threadId"), "to": sender_email, "body": "\n".join(lines)}


@app.post("/hooks/apps-script")
async def apps_script(request: Request):
    conn_row = _auth(request, ("club_mail", "drive", "calendar", "meetings"))
    if not conn_row:
        return JSONResponse({"error": "unauthorised"}, 401)
    payload = await request.json()
    items = payload.get("items", [])[:MAX_ITEMS]
    club = db.one("select address from club where id = 1")
    club_address = (club["address"] or "").lower() if club else None
    results, replies = [], []
    conns = {c["kind"]: c for c in db.all("select * from connections where kind in ('club_mail', 'drive', 'calendar', 'meetings')")}
    for it in items:
        kind = it.get("kind")
        target = {"mail": "club_mail", "file": "drive", "sheet": "drive", "event": "calendar", "transcript": "meetings"}.get(kind)
        c = conns.get(target)
        if not c or not c["enabled"]:
            results.append({"id": it.get("id"), "status": "off"})
            continue
        try:
            built = _build(it, kind)
        except Exception as e:  # one broken item must not block the rest
            results.append({"id": it.get("id"), "status": "error", "error": e.__class__.__name__})
            continue
        if kind == "mail":
            name, email = _addr(it.get("from", ""))
            rep = _question_reply(it, email, club_address)
            if rep:
                replies.append(rep)
                results.append({"id": it.get("id"), "status": "answered"})
                continue
        statuses = []
        with db.tx() as tx:
            idx = Index(tx)
            for item in built:
                res = ingest(item, c["id"], tx, idx)
                statuses.append(res["status"])
            from .memory import infer_event_teams
            infer_event_teams(tx)
        results.append({"id": it.get("id"), "status": ",".join(statuses) or "empty"})
    if not payload.get("simulated"):
        db.run("""update connections set last_sync_at = now(), status = 'connected', simulated = false, last_error = null
                  where id = any(%s) and enabled""", ([c["id"] for c in conns.values()],))
    jobs.wake()
    return {"ok": True, "results": results, "replies": replies, "version": db.version()}


def _build(it: dict, kind: str) -> list[Item]:
    when = _dt(it.get("date") or it.get("modified") or it.get("start"))
    if kind == "mail":
        name, email = _addr(it.get("from", ""))
        atts = []
        for a in it.get("attachments", [])[:10]:
            data = base64.b64decode(a.get("base64") or "")
            for sub in parse_file(a.get("name", "attachment"), data, origin="Club mail attachment", when=when):
                sub.external_id = f"mail-att:{it.get('id')}:{a.get('name')}:{sub.external_id}"
                atts.append(sub)
        return [Item(kind="email", title=it.get("subject") or "(no subject)", origin="Club mail", occurred_at=when,
                     body=(it.get("body") or "").strip(), external_id=f"gmail:{it.get('id')}", author_name=name or email,
                     author_email=email, recipients=[_addr(x)[1] for x in re.split(r",(?![^<]*>)", (it.get("to") or "") + "," + (it.get("cc") or "")) if x.strip()],
                     attachments=atts, live=True, meta={"from": it.get("from"), "to": it.get("to"), "cc": it.get("cc"), "thread": it.get("threadId")})]
    if kind == "sheet":
        out = []
        for sh in it.get("sheets", []):
            title = it.get("name", "Sheet") + (f" — {sh.get('name')}" if len(it.get("sheets", [])) > 1 else "")
            msgs = sheet_rows(sh.get("rows", []), title)
            out.append(Item(kind="sheet", title=title, origin="Google Sheets", occurred_at=when,
                            messages=[{**m, "at": when} for m in msgs], external_id=f"gsheet:{it.get('id')}:{sh.get('name')}",
                            author_name=it.get("owner"), author_email=(it.get("ownerEmail") or "").lower() or None,
                            meta={"url": it.get("url"), "rows": len(msgs)}))
        return out
    if kind == "file":
        if it.get("text") is not None:
            data, name = it["text"].encode(), (it.get("name") or "Document") + ".txt"
        else:
            data, name = base64.b64decode(it.get("base64") or ""), it.get("name") or "file"
        items = parse_file(name, data, origin="Google Drive", when=when)
        for i, x in enumerate(items):
            x.external_id = f"gdrive:{it.get('id')}:{i}"
            x.origin = "Google Drive"
            x.author_email = (it.get("ownerEmail") or "").lower() or x.author_email
            x.author_name = it.get("owner") or x.author_name
            x.occurred_at = when
            if it.get("name"):
                x.title = re.sub(r"\.(txt|md|docx|pdf)$", "", it["name"])
            x.meta = {**x.meta, "url": it.get("url")}
        return items
    if kind == "transcript":
        from .parsers import looks_like_transcript, parse_transcript
        text = it.get("text") or ""
        if looks_like_transcript(text, "transcript"):
            t = parse_transcript(text, it.get("name") or "Meeting transcript", when)
        else:
            t = Item(kind="transcript", title=it.get("name") or "Meeting transcript", origin="Google Meet", occurred_at=when, body=text)
        t.origin = "Google Meet transcript"
        t.external_id = f"meet:{it.get('id')}"
        return [t]
    if kind == "event":
        start, end = _dt(it.get("start")), _dt(it.get("end")) if it.get("end") else None
        span = f"{start.day} {start.strftime('%B %Y')}"
        if end and end.date() > start.date() and end.month == start.month and it.get("allDay"):
            from datetime import timedelta
            last = end - timedelta(days=1)
            if last.date() > start.date():
                span = f"{start.day}-{last.day} {start.strftime('%B %Y')}"
        body = f"{it.get('title', 'Event')} is on {span}" + (f" at {it['location']}" if it.get("location") else "") + "."
        if it.get("attendees"):
            body += "\nAttendees: " + ", ".join(it["attendees"])
        if it.get("description"):
            body += "\n\n" + it["description"]
        return [Item(kind="calendar", title=it.get("title", "Event"), origin="Google Calendar", occurred_at=start, body=body,
                     external_id=f"gcal:{it.get('id')}", meta={"start": str(start), "end": str(end), "location": it.get("location")})]
    return []


@app.get("/hooks/ping")
def ping():
    """The Apps Script calls this to wake a sleeping free host before pushing."""
    return {"ok": True}
