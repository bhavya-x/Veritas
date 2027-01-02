"""Routes for the club features."""
from __future__ import annotations

from datetime import date, datetime, timezone

from fastapi import Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from . import db, features, memory
from .app import app, base_person, need, not_there, render


@app.get("/playbook/{slug}", response_class=HTMLResponse)
def playbook_page(request: Request, slug: str):
    v, r = need(request)
    if r:
        return r
    p = features.playbook(v, slug)
    if not p:
        return not_there(request)
    return render(request, "playbook.html", {"p": p})


@app.get("/exit/{person_id}", response_class=HTMLResponse)
def exit_page(request: Request, person_id: int):
    v, r = need(request)
    if r:
        return r
    real = base_person(request)
    if not (real.core or real.person_id == person_id):
        return not_there(request)
    x = features.exit_interview(v, person_id)
    if not x:
        return not_there(request)
    linked = db.one("select 1 from chat_links where channel = 'telegram' and person_id = %s", (person_id,))
    return render(request, "exit.html", {"x": x, "linked": bool(linked), "is_self": real.person_id == person_id})


@app.post("/exit/{person_id}/answer")
def exit_answer(request: Request, person_id: int, q: str = Form(...), text: str = Form(...), level: str = Form("club")):
    v, r = need(request)
    if r:
        return r
    real = base_person(request)
    if real.person_id != person_id and not real.core:
        return not_there(request)
    from .ingest import Item, ingest
    p = db.one("select name, email from people where id = %s", (person_id,))
    with db.tx() as c:
        cid = db.one("select id from connections where kind = 'capture'", conn=c)["id"]
        ingest(Item(kind="note", title=f"Exit interview: {q[:60]}", origin="Exit interview", occurred_at=datetime.now(timezone.utc),
                    body=f"Q: {q}\n\n{text}", author_name=p["name"], author_email=p["email"],
                    level=level if level in ("club", "team", "core") else "club"), cid, c)
    request.session["flash"] = "Answer filed in the memory, with them as the source."
    return RedirectResponse(f"/exit/{person_id}", 303)


@app.post("/exit/{person_id}/send")
def exit_send(request: Request, person_id: int):
    v, r = need(request)
    if r:
        return r
    if not base_person(request).core:
        return not_there(request)
    link = db.one("select user_id from chat_links where channel = 'telegram' and person_id = %s", (person_id,))
    x = features.exit_interview(v, person_id)
    if link and x:
        from .telegram import send
        send(link["user_id"], "Before you hand over, a few questions only you can answer. Reply to each, or send a voice note:\n\n"
             + "\n".join(f"{i + 1}. {q['q']}" for i, q in enumerate(x["questions"])))
        request.session["flash"] = "Questions sent on Telegram."
    return RedirectResponse(f"/exit/{person_id}", 303)


@app.get("/digest", response_class=HTMLResponse)
def digest_page(request: Request):
    v, r = need(request)
    if r:
        return r
    d = features.digest(v)
    return render(request, "digest.html", {"d": d, "text": features.digest_text(v, d)})


@app.get("/start", response_class=HTMLResponse)
def start_page(request: Request):
    v, r = need(request)
    if r:
        return r
    return render(request, "start.html", {"g": features.start_guide(v)})


@app.get("/time-machine", response_class=HTMLResponse)
def time_machine(request: Request, on: str = "", slug: str = ""):
    v, r = need(request)
    if r:
        return r
    when = None
    try:
        when = date.fromisoformat(on) if on else None
    except ValueError:
        when = None
    events = memory.visible_entities(v, "event")
    slug = slug or (events[0]["slug"] if events else "")
    page = memory.entity_page(v, slug, when=when) if when and slug else None
    now = memory.entity_page(v, slug) if slug else None
    return render(request, "time_machine.html", {"on": on, "when": when, "slug": slug, "page": page, "now": now, "events": events})


@app.get("/knows", response_class=HTMLResponse)
def knows(request: Request, q: str = ""):
    v, r = need(request)
    if r:
        return r
    people = memory.who_knows(v, q, limit=6) if q.strip() else []
    rows = []
    for p in people:
        slug = db.one("select slug from entities where person_id = %s", (p["id"],))
        rows.append({**p, "slug": slug["slug"] if slug else None, "topics": memory.knows_about(v, p["id"], limit=4)})
    return render(request, "knows.html", {"q": q, "rows": rows})
