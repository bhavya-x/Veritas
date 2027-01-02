"""Slack and Discord: same behaviour as Telegram, only in channels the app or bot was invited to.

Slack: Events API (messages arrive only for channels the app is a member of) + app mentions, signed requests.
Discord: an HTTP interactions endpoint for /ask (signed with Ed25519), and a poller that reads new messages in
channels the bot can see. Discord only delivers live messages over a websocket that a sleeping free host can't keep
open, so polling every two minutes is the reliable option; the bot needs the Message Content intent.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import threading
import time
from datetime import datetime, timezone

import httpx
from fastapi import Request
from fastapi.responses import JSONResponse, Response

from . import db, memory
from .access import viewer_for
from .app import app
from .entities import Index
from .ingest import Item, ingest
from .telegram import _signature, format_answer, group_viewer


def _link(channel: str, user_id: str, email: str | None, display: str) -> int | None:
    row = db.one("select person_id from chat_links where channel = %s and user_id = %s", (channel, user_id))
    if row:
        return row["person_id"]
    if email:
        p = db.one("select id from people where lower(email) = lower(%s) and invited", (email,))
        if p:
            db.run("insert into chat_links (channel, user_id, person_id) values (%s, %s, %s) on conflict do nothing", (channel, user_id, p["id"]))
            return p["id"]
    return None


def chat_event(channel: str, chat_id: str, title: str, user_id: str, display: str, email: str | None, text: str,
               at: datetime, key: str, addressed: bool, reply, reply_private) -> None:
    """One message in an invited channel: file it, and answer if the bot was addressed."""
    conn_row = db.one("select * from connections where kind = %s", (channel,))
    if not conn_row or not conn_row["enabled"]:
        return
    pid = _link(channel, user_id, email, display)
    db.run("""insert into chat_groups (channel, chat_id, title) values (%s, %s, %s)
              on conflict (channel, chat_id) do update set title = excluded.title""", (channel, chat_id, title))
    db.run("""insert into chat_members (channel, chat_id, user_id, person_id, display) values (%s, %s, %s, %s, %s)
              on conflict (channel, chat_id, user_id) do update set person_id = excluded.person_id, display = excluded.display""",
           (channel, chat_id, user_id, pid, display))
    base = os.environ.get("VERITAS_PUBLIC_URL", "")
    if addressed:
        q = re.sub(r"<@[\w]+>|^/ask\s*", "", text).strip()
        if not pid:
            reply("I only answer club members. Link your account in Veritas first.")
            return
        asker = viewer_for(pid)
        full = memory.answer(asker, q, via=channel)
        gv = group_viewer(channel, chat_id, asker)
        if gv is None:
            reply("I've sent the answer to you privately — not everyone in this channel is a club member I know.")
            reply_private(format_answer(full, base))
            return
        shared = memory.answer(gv, q, via=channel)
        reply(format_answer(shared, base))
        if _signature(shared) != _signature(full):
            reply_private("More that only you may see:\n" + format_answer(full, base))
        return
    if not text.strip():
        return
    group = db.one("select * from chat_groups where channel = %s and chat_id = %s", (channel, chat_id))
    name = db.one("select name from people where id = %s", (pid,))["name"] if pid else display
    with db.tx() as c:
        ingest(Item(kind="chat", title=f"{channel.capitalize()}: {title}", origin=f"{channel.capitalize()}: #{title}", occurred_at=at,
                    messages=[{"text": text, "speaker": name, "at": at, "key": key}], external_id=f"{channel}:{chat_id}",
                    level=group["level"], team_id=group["team_id"]), conn_row["id"], c, Index(c))


def _outbox(channel, chat_id, text):
    db.run("insert into outbox (channel, chat_id, text, sent) values (%s, %s, %s, %s)", (channel, str(chat_id), text[:4000], False))


# ------------------------------------------------------------------ Slack
def _slack_post(channel_id: str, text: str, user: str | None = None):
    tok = os.environ.get("SLACK_BOT_TOKEN")
    _outbox("slack", user or channel_id, text)
    if not tok:
        return
    if user:
        im = httpx.post("https://slack.com/api/conversations.open", headers={"Authorization": f"Bearer {tok}"}, json={"users": user}, timeout=15).json()
        channel_id = im.get("channel", {}).get("id", channel_id)
    httpx.post("https://slack.com/api/chat.postMessage", headers={"Authorization": f"Bearer {tok}"},
               json={"channel": channel_id, "text": text, "unfurl_links": False}, timeout=15)


def _slack_user(uid: str) -> tuple[str, str | None]:
    tok = os.environ.get("SLACK_BOT_TOKEN")
    if not tok:
        return uid, None
    u = httpx.get("https://slack.com/api/users.info", headers={"Authorization": f"Bearer {tok}"}, params={"user": uid}, timeout=15).json()
    prof = u.get("user", {}).get("profile", {})
    return prof.get("real_name") or uid, prof.get("email")


def _slack_members(chat_id: str):
    tok = os.environ.get("SLACK_BOT_TOKEN")
    if not tok:
        return
    r = httpx.get("https://slack.com/api/conversations.members", headers={"Authorization": f"Bearer {tok}"}, params={"channel": chat_id}, timeout=15).json()
    for uid in r.get("members", []):
        if not db.one("select 1 from chat_members where channel = 'slack' and chat_id = %s and user_id = %s", (chat_id, uid)):
            name, email = _slack_user(uid)
            db.run("insert into chat_members (channel, chat_id, user_id, person_id, display) values ('slack', %s, %s, %s, %s) on conflict do nothing",
                   (chat_id, uid, _link("slack", uid, email, name), name))


@app.post("/hooks/slack")
async def slack_events(request: Request):
    raw = await request.body()
    secret = os.environ.get("SLACK_SIGNING_SECRET", "")
    ts = request.headers.get("x-slack-request-timestamp", "0")
    sig = "v0=" + hmac.new(secret.encode(), f"v0:{ts}:".encode() + raw, hashlib.sha256).hexdigest()
    if not secret or not hmac.compare_digest(sig, request.headers.get("x-slack-signature", "")) or abs(time.time() - int(ts)) > 300:
        return JSONResponse({"error": "bad signature"}, 401)
    body = json.loads(raw)
    if body.get("type") == "url_verification":
        return {"challenge": body.get("challenge")}
    ev = body.get("event", {})
    if ev.get("type") in ("message", "app_mention") and not ev.get("bot_id") and not ev.get("subtype"):
        chat_id = ev.get("channel")
        _slack_members(chat_id)
        name, email = _slack_user(ev.get("user", ""))
        chat_event("slack", chat_id, chat_id, ev.get("user", ""), name, email, ev.get("text", ""),
                   datetime.fromtimestamp(float(ev.get("ts", time.time())), timezone.utc), f"slack:{ev.get('ts')}",
                   ev.get("type") == "app_mention",
                   lambda t: _slack_post(chat_id, t), lambda t: _slack_post(chat_id, t, user=ev.get("user")))
    return {"ok": True}


# ------------------------------------------------------------------ Discord
def _discord(method: str, path: str, **kw):
    tok = os.environ.get("DISCORD_BOT_TOKEN")
    if not tok:
        return None
    r = httpx.request(method, "https://discord.com/api/v10" + path, headers={"Authorization": f"Bot {tok}"}, timeout=20, **kw)
    return r.json() if r.content else None


def _discord_send(channel_id: str, text: str):
    _outbox("discord", channel_id, text)
    _discord("POST", f"/channels/{channel_id}/messages", json={"content": text[:1900]})


def _discord_dm(user_id: str, text: str):
    _outbox("discord", user_id, text)
    dm = _discord("POST", "/users/@me/channels", json={"recipient_id": user_id})
    if dm and dm.get("id"):
        _discord("POST", f"/channels/{dm['id']}/messages", json={"content": text[:1900]})


@app.post("/hooks/discord")
async def discord_interactions(request: Request):
    raw = await request.body()
    key = os.environ.get("DISCORD_PUBLIC_KEY", "")
    try:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(key)).verify(
            bytes.fromhex(request.headers.get("x-signature-ed25519", "")), request.headers.get("x-signature-timestamp", "").encode() + raw)
    except Exception:
        return JSONResponse({"error": "bad signature"}, 401)
    body = json.loads(raw)
    if body.get("type") == 1:
        return {"type": 1}
    if body.get("type") == 2:
        user = (body.get("member") or {}).get("user") or body.get("user") or {}
        q = next((o.get("value") for o in body.get("data", {}).get("options", []) if o.get("name") == "question"), "")
        chat_id = body.get("channel_id")
        out = {}
        chat_event("discord", chat_id, chat_id, user.get("id", ""), user.get("username", ""), None, q, datetime.now(timezone.utc),
                   f"discord:{body.get('id')}", True, lambda t: out.setdefault("text", t), lambda t: _discord_dm(user.get("id"), t))
        return {"type": 4, "data": {"content": out.get("text", "…")[:1900]}}
    return Response(status_code=204)


def poll_discord_once() -> int:
    """Read new messages in every channel the bot can see. Only invited channels are visible to it."""
    if not os.environ.get("DISCORD_BOT_TOKEN"):
        return 0
    n = 0
    for g in _discord("GET", "/users/@me/guilds") or []:
        for ch in _discord("GET", f"/guilds/{g['id']}/channels") or []:
            if ch.get("type") != 0:
                continue
            state = db.one("select settings->'discord_after'->>%s as a from club where id = 1", (ch["id"],))
            params = {"limit": 50}
            if state and state["a"]:
                params["after"] = state["a"]
            msgs = _discord("GET", f"/channels/{ch['id']}/messages", params=params) or []
            if not isinstance(msgs, list):
                continue
            for m in sorted(msgs, key=lambda x: int(x["id"])):
                if m.get("author", {}).get("bot"):
                    continue
                at = datetime.fromisoformat(m["timestamp"])
                chat_event("discord", ch["id"], ch.get("name", ch["id"]), m["author"]["id"], m["author"].get("username", ""), None,
                           m.get("content", ""), at, f"discord:{m['id']}", False, lambda t: None, lambda t: None)
                n += 1
            if msgs:
                newest = max(msgs, key=lambda x: int(x["id"]))["id"]
                db.run("""update club set settings = jsonb_set(settings, '{discord_after}', coalesce(settings->'discord_after', '{}'::jsonb)
                          || jsonb_build_object(%s::text, %s::text)) where id = 1""", (ch["id"], newest))
    return n


def start_discord_poller():
    if not os.environ.get("DISCORD_BOT_TOKEN"):
        return

    def loop():
        while True:
            try:
                poll_discord_once()
            except Exception:
                pass
            time.sleep(120)
    threading.Thread(target=loop, daemon=True, name="veritas-discord").start()
