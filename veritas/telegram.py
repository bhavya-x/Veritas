"""Telegram: the club's main live chat connection.

- Reads the groups it is added to (privacy mode must be off in @BotFather to see every message).
- In a private chat it answers as the linked member, files quick captures, takes voice notes and photos.
- In a group it answers only what everyone there may see; anything more goes to the asker privately.
- Sends gentle reminders for confirmed tasks.
Without a bot token every outgoing message goes to the outbox, shown in the simulator on /connect/telegram.
"""
from __future__ import annotations

import os
import re
import secrets as pysecrets
import threading
import time
from datetime import date, datetime, timedelta, timezone

import httpx
from fastapi import Form, Request
from fastapi.responses import JSONResponse, RedirectResponse

from . import db, llm, memory
from .access import Viewer, viewer_for
from .app import app, base_person, need
from .entities import Index
from .ingest import Item, db_json, ingest
from .textutil import fmt_date

TOKEN = lambda: os.environ.get("TELEGRAM_BOT_TOKEN")
WEBHOOK_SECRET = lambda: os.environ.get("TELEGRAM_WEBHOOK_SECRET") or (db.one("select secret from connections where kind = 'telegram'") or {}).get("secret")


def send(chat_id, text: str, channel="telegram") -> None:
    row = db.one("insert into outbox (channel, chat_id, text) values (%s, %s, %s) returning id", (channel, str(chat_id), text[:4000]))
    if channel == "telegram" and TOKEN():
        try:
            r = httpx.post(f"https://api.telegram.org/bot{TOKEN()}/sendMessage",
                           json={"chat_id": chat_id, "text": text[:4000], "disable_web_page_preview": True}, timeout=20)
            db.run("update outbox set sent = %s, error = %s where id = %s", (r.status_code == 200, None if r.status_code == 200 else r.text[:200], row["id"]))
        except httpx.HTTPError as e:
            db.run("update outbox set error = %s where id = %s", (str(e)[:200], row["id"]))


def person_for(channel: str, user_id: str) -> int | None:
    row = db.one("select person_id from chat_links where channel = %s and user_id = %s", (channel, str(user_id)))
    return row["person_id"] if row else None


def group_viewer(channel: str, chat_id: str, asker: Viewer) -> Viewer | None:
    """What everyone in the group may see. Anyone unknown in the group means nothing restricted is said there."""
    rows = db.all("select person_id from chat_members where channel = %s and chat_id = %s", (channel, str(chat_id)))
    if any(r["person_id"] is None for r in rows):
        return None
    v = asker
    for r in rows:
        if r["person_id"] != asker.person_id:
            other = viewer_for(r["person_id"])
            if not other or not other.active:
                return None
            v = v.narrowed(other)
    return v


def format_answer(a: dict, base: str) -> str:
    lines = [a.get("composed", {}).get("text") if a.get("composed") else a["text"]]
    if a["mode"] == "fact":
        g = a["groups"][0]
        for val in g["values"]:
            f = val["fact"]
            lines.append(f"• {f['value'] or ''} — “{f['quote'][:180]}”\n  {f['source_title']}, {fmt_date(f['observed_at'])}"
                         + (f", {f['attributed_to']} said" if f["attributed_to"] else "") + f"\n  {base}/source/{f['source_id']}?p={f['passage_id']}")
        if g["disputed"]:
            lines.append("The sources disagree — both are shown.")
    elif a["mode"] == "passages":
        for x in a["passages"][:3]:
            p = x["p"]
            lines.append(f"• “{p['text'][:200]}”\n  {p['source_title']}, {fmt_date(p['source_at'])}")
    else:
        if a["ask"]:
            lines.append("People who probably know: " + ", ".join(p["name"] for p in a["ask"]) + ". Reply /askcommittee to pass it on.")
    return "\n".join(l for l in lines if l)


def _signature(a: dict) -> str:
    return repr([(g["key"], [v["fact"]["id"] for v in g["values"]]) for g in a.get("groups", [])]) + repr([x["p"]["id"] for x in a.get("passages", [])])


QUESTION = re.compile(r"(?i)^(/ask\b|\?)|\?\s*$|^(what|when|who|how|where|which|did|do|does|is|kitna|kitni|kab|kaun|kya)\b")


def handle(update: dict, base: str) -> dict:
    msg = update.get("message") or update.get("edited_message") or {}
    if not msg:
        return {"ok": True}
    chat = msg.get("chat", {})
    chat_id, ctype = str(chat.get("id")), chat.get("type")
    user = msg.get("from", {})
    uid = str(user.get("id"))
    display = " ".join(x for x in (user.get("first_name"), user.get("last_name")) if x) or user.get("username") or uid
    text = (msg.get("text") or msg.get("caption") or "").strip()
    pid = person_for("telegram", uid)
    conn_row = db.one("select * from connections where kind = 'telegram'")
    if not conn_row or not conn_row["enabled"]:
        return {"ok": True, "ignored": "telegram is switched off"}

    # Linking: /start CODE from the link on /connect/telegram
    m = re.match(r"^/start\s+(\S+)", text)
    if m:
        row = db.one("delete from api_tokens where kind = 'tglink' and token_hash = %s returning person_id", (m.group(1),))
        if row:
            db.run("""insert into chat_links (channel, user_id, person_id) values ('telegram', %s, %s)
                      on conflict (channel, user_id) do update set person_id = excluded.person_id""", (uid, row["person_id"]))
            db.run("update people set telegram_id = %s where id = %s", (int(uid) if uid.isdigit() else None, row["person_id"]))
            name = db.one("select name from people where id = %s", (row["person_id"],))["name"]
            send(chat_id, f"Linked to {name}. Ask me anything the club knows, forward messages or send a voice note to file it.")
        else:
            send(chat_id, "That link has expired. Open Veritas → Sources → Telegram bot and use a fresh link.")
        return {"ok": True}

    if ctype in ("group", "supergroup"):
        db.run("""insert into chat_groups (channel, chat_id, title) values ('telegram', %s, %s)
                  on conflict (channel, chat_id) do update set title = excluded.title""", (chat_id, chat.get("title")))
        db.run("""insert into chat_members (channel, chat_id, user_id, person_id, display) values ('telegram', %s, %s, %s, %s)
                  on conflict (channel, chat_id, user_id) do update set person_id = excluded.person_id, display = excluded.display""",
               (chat_id, uid, pid, display))
        bot_name = os.environ.get("TELEGRAM_BOT_USERNAME", "")
        addressed = text.startswith("/ask") or (bot_name and f"@{bot_name}".lower() in text.lower())
        if addressed and pid:
            q = re.sub(r"^/ask(@\w+)?\s*|@\w+", "", text).strip()
            asker = viewer_for(pid)
            gv = group_viewer("telegram", chat_id, asker)
            full = memory.answer(asker, q, via="telegram")
            if gv is not None:
                shared = memory.answer(gv, q, via="telegram")
                send(chat_id, format_answer(shared, base))
                if _signature(full) != _signature(shared):
                    send(uid, "More that only you may see:\n" + format_answer(full, base))
            else:
                send(chat_id, f"{display}, I've sent you the answer privately — not everyone here is a club member I know.")
                send(uid, format_answer(full, base))
            return {"ok": True}
        if text and not text.startswith("/"):
            group = db.one("select * from chat_groups where channel = 'telegram' and chat_id = %s", (chat_id,))
            with db.tx() as c:
                ingest(Item(kind="chat", title=f"Telegram: {chat.get('title') or chat_id}", origin=f"Telegram: {chat.get('title') or 'group'}",
                            occurred_at=datetime.fromtimestamp(msg.get("date", time.time()), timezone.utc),
                            messages=[{"text": text, "speaker": display if not pid else db.one("select name from people where id = %s", (pid,), conn=c)["name"],
                                       "at": datetime.fromtimestamp(msg.get("date", time.time()), timezone.utc), "key": f"tg:{chat_id}:{msg.get('message_id')}"}],
                            external_id=f"telegram:{chat_id}", level=group["level"], team_id=group["team_id"]), conn_row["id"], c, Index(c))
        return {"ok": True}

    # Private chat
    if not pid:
        send(chat_id, "I only talk to club members. Open Veritas → Sources → Telegram bot to link your account.")
        return {"ok": True}
    v = viewer_for(pid)
    if not v or not v.active:
        send(chat_id, "Your club membership is not active any more.")
        return {"ok": True}
    name = db.one("select name, email from people where id = %s", (pid,))
    when = datetime.fromtimestamp(msg.get("date", time.time()), timezone.utc)
    if msg.get("voice") or msg.get("audio") or msg.get("photo") or msg.get("document"):
        return _media(msg, chat_id, v, name, conn_row, when)
    if text in ("/tasks", "/mytasks"):
        rows = memory.facts(v, "f.kind in ('task', 'promise') and f.owner_person_id = %s and not f.task_done and f.status <> 'replaced'",
                            (pid,), order="f.due_date nulls last", via="telegram", limit=10)
        send(chat_id, "\n".join(f"• {f['quote'][:140]}" + (f" — due {fmt_date(f['due_date'])}" if f["due_date"] else "") for f in rows) or "No open tasks for you.")
        return {"ok": True}
    if text == "/askcommittee":
        last = db.one("select text from outbox where channel = 'telegram' and chat_id = %s order by id desc offset 1 limit 1", (chat_id,))
        db.run("insert into questions (asked_by, text, via) values (%s, %s, 'telegram')", (pid, (last or {}).get("text", "Question from Telegram")[:300]))
        send(chat_id, "Passed to the committee. Their answer will be remembered.")
        return {"ok": True}
    if text.startswith("/"):
        send(chat_id, "Ask me a question, or send a line, a forwarded message, a photo of a bill or a voice note to file it. /tasks lists yours.")
        return {"ok": True}
    if QUESTION.search(text) and not msg.get("forward_origin") and not msg.get("forward_from"):
        a = memory.answer(v, re.sub(r"^/ask\s*", "", text), via="telegram")
        send(chat_id, format_answer(a, base))
        return {"ok": True}
    # Quick capture: a line or a forwarded message
    fwd = msg.get("forward_origin", {}) or {}
    who = (fwd.get("sender_user") or {}).get("first_name") or fwd.get("sender_user_name") or name["name"]
    with db.tx() as c:
        cid = db.one("select id from connections where kind = 'capture'", conn=c)["id"]
        res = ingest(Item(kind="note", title=text[:70], origin="Quick capture (Telegram)", occurred_at=when, body=text,
                          author_name=who if fwd else name["name"], author_email=None if fwd else name["email"],
                          meta={"forwarded_by": name["email"]} if fwd else {}), cid, c)
    send(chat_id, f"Filed. {res.get('facts', 0)} fact{'s' if res.get('facts', 0) != 1 else ''} read from it.")
    return {"ok": True}


def _media(msg, chat_id, v, name, conn_row, when) -> dict:
    kind = "audio" if (msg.get("voice") or msg.get("audio")) else "image"
    f = msg.get("voice") or msg.get("audio") or (msg.get("photo") or [{}])[-1] or msg.get("document")
    data, mime = b"", "audio/ogg" if kind == "audio" else "image/jpeg"
    if TOKEN() and f.get("file_id"):
        info = httpx.get(f"https://api.telegram.org/bot{TOKEN()}/getFile", params={"file_id": f["file_id"]}, timeout=20).json()
        path = info.get("result", {}).get("file_path")
        if path:
            data = httpx.get(f"https://api.telegram.org/file/bot{TOKEN()}/{path}", timeout=60).content
    from .jobs import create_import
    ext = ".ogg" if kind == "audio" else ".jpg"
    title = f"{'Voice note' if kind == 'audio' else 'Photo'} from {name['name']} {when:%Y-%m-%d %H%M}{ext}"
    if data:
        create_import([(title, data)], v.person_id, connection_kind="capture")
    if not llm.available():
        send(chat_id, f"Saved your {'voice note' if kind == 'audio' else 'photo'}. It will be read as soon as the club's model key is added.")
    else:
        send(chat_id, f"Got it. Reading your {'voice note' if kind == 'audio' else 'photo'} now; I'll file what it says.")
    return {"ok": True}


@app.post("/hooks/telegram")
async def telegram_webhook(request: Request):
    if request.headers.get("x-telegram-bot-api-secret-token") != WEBHOOK_SECRET():
        return JSONResponse({"error": "unauthorised"}, 401)
    from .api import public_url
    update = await request.json()
    return handle(update, public_url(request))


# ------------------------------------------------------------------ linking and the simulator
@app.post("/connect/telegram/link")
def telegram_link(request: Request):
    v, r = need(request)
    if r:
        return r
    code = pysecrets.token_urlsafe(12)
    db.run("insert into api_tokens (person_id, kind, label, token_hash) values (%s, 'tglink', 'Telegram link', %s)", (base_person(request).person_id, code))
    request.session["tg_code"] = code
    return RedirectResponse("/connect/telegram", 303)


@app.post("/connect/telegram/simulate")
def telegram_simulate(request: Request, text: str = Form(...), chat: str = Form("private")):
    """Send a message to the bot as if from your linked Telegram account. Labelled simulated."""
    v, r = need(request)
    if r:
        return r
    real = base_person(request)
    uid = f"sim-{real.person_id}"
    db.run("""insert into chat_links (channel, user_id, person_id) values ('telegram', %s, %s)
              on conflict (channel, user_id) do update set person_id = excluded.person_id""", (uid, real.person_id))
    first = real.name.split()[0]
    if chat == "private":
        c = {"id": uid, "type": "private"}
    else:
        c = {"id": "sim-group-members", "type": "supergroup", "title": "Resonance members (simulated)"}
        # Everyone in the simulated group: all active club members, including juniors.
        for p in db.all("select id, name from people where invited"):
            db.run("""insert into chat_members (channel, chat_id, user_id, person_id, display) values ('telegram', 'sim-group-members', %s, %s, %s)
                      on conflict do nothing""", (f"sim-{p['id']}", p["id"], p["name"]))
        db.run("""insert into chat_links (channel, user_id, person_id) select 'telegram', 'sim-' || id, id from people on conflict do nothing""")
        db.run("insert into chat_groups (channel, chat_id, title) values ('telegram', 'sim-group-members', 'Resonance members (simulated)') on conflict do nothing")
    from .api import public_url
    handle({"message": {"message_id": int(time.time() * 1000) % 10**9, "date": int(time.time()), "chat": c,
                        "from": {"id": uid, "first_name": first}, "text": text}}, public_url(request))
    return RedirectResponse(f"/connect/telegram?chat={chat}#sim", 303)


# ------------------------------------------------------------------ reminders
def remind_once() -> int:
    """Confirmed tasks due today or tomorrow: one gentle reminder each day to the linked owner."""
    rows = db.all("""select f.id, f.quote, f.due_date, f.owner_person_id, l.user_id from facts f
                     join chat_links l on l.person_id = f.owner_person_id and l.channel = 'telegram'
                     where f.kind in ('task', 'promise') and f.task_confirmed and not f.task_done and f.status <> 'replaced'
                       and f.due_date between current_date and current_date + 1
                       and not exists (select 1 from reminders_sent r where r.fact_id = f.id and r.sent_on = current_date)""")
    for f in rows:
        when = "today" if f["due_date"] == date.today() else "tomorrow"
        send(f["user_id"], f"Gentle reminder: “{f['quote'][:160]}” is due {when}. Reply /tasks to see all of yours.")
        db.run("insert into reminders_sent (fact_id, kind, sent_on) values (%s, 'due', current_date) on conflict do nothing", (f["id"],))
    return len(rows)


def start_reminders():
    def loop():
        while True:
            try:
                remind_once()
                today = date.today()
                if today.weekday() == 0 and not db.one("select 1 from reminders_sent where kind = 'digest' and sent_on = %s", (today,)):
                    from .features import send_weekly_digests
                    send_weekly_digests()
                    f = db.one("select id from facts limit 1")
                    if f:
                        db.run("insert into reminders_sent (fact_id, kind, sent_on) values (%s, 'digest', %s) on conflict do nothing", (f["id"], today))
            except Exception:
                pass
            time.sleep(3600)
    threading.Thread(target=loop, daemon=True, name="veritas-reminders").start()
