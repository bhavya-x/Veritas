"""Veritas web app."""
from __future__ import annotations

import os
import secrets as pysecrets
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import urlencode, urlparse

import httpx
from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware

from . import access, club as clubmod, db, jobs, llm, memory
from .access import LEVEL_LABEL, Viewer, viewer_for
from .entities import merge, split_alias
from .ingest import db_json, forget_source, release
from .textutil import fmt_date

HERE = Path(__file__).resolve().parent
VAR = jobs.VAR
VAR.mkdir(parents=True, exist_ok=True)


def _secret() -> str:
    if os.environ.get("VERITAS_SECRET"):
        return os.environ["VERITAS_SECRET"]
    if os.environ.get("VERITAS_PUBLIC_URL", "").startswith("https://"):
        raise RuntimeError("Set VERITAS_SECRET on a public server, or every restart signs everyone out.")
    p = VAR / "session.key"
    if not p.exists():
        p.write_text(pysecrets.token_urlsafe(48))
    return p.read_text().strip()


app = FastAPI(title="Veritas", docs_url=None, redoc_url=None)
app.add_middleware(SessionMiddleware, secret_key=_secret(), same_site="lax", https_only=os.environ.get("VERITAS_HTTPS") == "1",
                   max_age=60 * 60 * 24 * 30, session_cookie="veritas")
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
templates = Jinja2Templates(directory=HERE / "templates")
templates.env.filters["d"] = fmt_date
templates.env.globals["LEVEL_LABEL"] = LEVEL_LABEL
templates.env.globals["fact_label"] = memory.fact_label


def _when(v):
    if not v:
        return ""
    if isinstance(v, datetime):
        return f"{v.day} {v.strftime('%b %Y, %H:%M')}"
    return fmt_date(v)


templates.env.filters["when"] = _when


@app.on_event("startup")
def _startup():
    db.migrate()
    if os.environ.get("VERITAS_WORKER", "1") == "1":
        jobs.start_worker()
        from .telegram import start_reminders
        start_reminders()
        from .chats import start_discord_poller
        start_discord_poller()
    _register_telegram_webhook()


def _register_telegram_webhook():
    tok, base = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("VERITAS_PUBLIC_URL", "")
    if not tok or not base.startswith("https://"):
        return
    secret = db.one("select secret from connections where kind = 'telegram'")
    if not secret:
        return
    try:
        httpx.post(f"https://api.telegram.org/bot{tok}/setWebhook", json={
            "url": base.rstrip("/") + "/hooks/telegram", "secret_token": os.environ.get("TELEGRAM_WEBHOOK_SECRET") or secret["secret"],
            "allowed_updates": ["message", "edited_message"]}, timeout=15)
        db.run("update connections set status = 'connected', simulated = false, last_error = null where kind = 'telegram'")
    except httpx.HTTPError as e:
        db.run("update connections set last_error = %s where kind = 'telegram'", (str(e)[:200],))


# ------------------------------------------------------------------ session and viewer
def me(request: Request) -> Viewer | None:
    pid = request.session.get("pid")
    if not pid:
        return None
    v = viewer_for(pid)
    if not v or not db.one("select 1 from people where id = %s and invited", (pid,)):
        return None
    vid = request.session.get("view_as")
    if vid and vid != pid:
        other = viewer_for(vid)
        if other:
            v = v.narrowed(other)      # never more than the real viewer may see
    return v


def base_person(request: Request) -> Viewer | None:
    pid = request.session.get("pid")
    return viewer_for(pid) if pid else None


def render(request: Request, name: str, ctx: dict, status=200):
    v = me(request)
    real = base_person(request)
    club = clubmod.club_row()
    counts = {}
    if v and v.can_review():
        counts["review"] = len(memory.review_queue(v, limit=99))
    view_as = None
    if request.session.get("view_as") and real:
        view_as = db.one("select id, name from people where id = %s", (request.session["view_as"],))
    sims = db.all("select label from connections where simulated and enabled") if club else []
    return templates.TemplateResponse(request, name, {"v": v, "real": real, "club": club, "counts": counts, "view_as": view_as,
                                                      "path": request.url.path, "model": llm.status() if club else {},
                                                      "simulated": sims, **ctx}, status_code=status)


def need(request: Request):
    v = me(request)
    if not v:
        return None, RedirectResponse("/signin?next=" + request.url.path, 303)
    return v, None


def same_origin(request: Request) -> bool:
    origin = request.headers.get("origin") or request.headers.get("referer")
    if not origin:
        return True
    return urlparse(origin).netloc == request.url.netloc


@app.middleware("http")
async def csrf_and_seen(request: Request, call_next):
    if request.method == "POST" and not request.url.path.startswith(("/hooks/", "/mcp", "/api/ext/", "/oauth/")) and not same_origin(request):
        return Response("Cross-site request refused", status_code=403)
    return await call_next(request)


def not_there(request: Request, what="page"):
    """Identical whether the thing does not exist or the viewer may not see it."""
    return render(request, "nothing.html", {"what": what}, status=404)


# ------------------------------------------------------------------ sign in
def demo_mode() -> bool:
    c = clubmod.club_row()
    return bool(c and c["is_demo"]) or os.environ.get("VERITAS_DEMO") == "1"


@app.get("/signin", response_class=HTMLResponse)
def signin(request: Request, next: str = "/"):
    club = clubmod.club_row()
    if next.startswith("/"):
        request.session["next"] = next
    people = []
    if demo_mode():
        people = db.all("""select pe.id, pe.name, string_agg(p.title, ', ' order by p.role) as posts from people pe
                           left join terms tm on tm.person_id = pe.id and tm.starts_on <= current_date and (tm.ends_on is null or tm.ends_on >= current_date)
                           left join posts p on p.id = tm.post_id where pe.invited group by pe.id order by min(p.role), pe.name""")
    return render(request, "signin.html", {"people": people, "google": bool(os.environ.get("GOOGLE_CLIENT_ID")),
                                           "next": next, "needs_setup": club is None})


@app.post("/signin/demo")
def signin_demo(request: Request, person_id: int = Form(...), next: str = Form("/")):
    if not demo_mode():
        return Response("Demo sign-in is off", status_code=403)
    request.session.clear()
    request.session["pid"] = person_id
    _seen(person_id)
    return RedirectResponse(next if next.startswith("/") else "/", 303)


def _seen(pid: int):
    db.run("update people set prev_seen_at = coalesce(last_seen_at, now() - interval '30 days'), last_seen_at = now() where id = %s", (pid,))


@app.get("/auth/google")
def auth_google(request: Request):
    cid = os.environ.get("GOOGLE_CLIENT_ID")
    if not cid:
        return RedirectResponse("/signin", 303)
    state = pysecrets.token_urlsafe(16)
    request.session["oauth_state"] = state
    q = urlencode({"client_id": cid, "redirect_uri": str(request.url_for("auth_callback")), "response_type": "code",
                   "scope": "openid email profile", "state": state, "prompt": "select_account"})
    return RedirectResponse("https://accounts.google.com/o/oauth2/v2/auth?" + q, 303)


@app.get("/auth/callback", name="auth_callback")
def auth_callback(request: Request, code: str = "", state: str = ""):
    if not code or state != request.session.pop("oauth_state", None):
        return RedirectResponse("/signin?error=state", 303)
    r = httpx.post("https://oauth2.googleapis.com/token", data={
        "code": code, "client_id": os.environ["GOOGLE_CLIENT_ID"], "client_secret": os.environ["GOOGLE_CLIENT_SECRET"],
        "redirect_uri": str(request.url_for("auth_callback")), "grant_type": "authorization_code"}, timeout=20)
    if r.status_code != 200:
        return RedirectResponse("/signin?error=token", 303)
    info = httpx.get("https://oauth2.googleapis.com/tokeninfo", params={"id_token": r.json()["id_token"]}, timeout=20).json()
    if info.get("aud") != os.environ["GOOGLE_CLIENT_ID"] or info.get("email_verified") not in ("true", True):
        return RedirectResponse("/signin?error=verify", 303)
    person = db.one("select id from people where lower(email) = lower(%s) and invited", (info["email"],))
    if not person:
        return render(request, "signin.html", {"people": [], "google": True, "next": "/", "needs_setup": False,
                                               "error": f"{info['email']} has not been invited. Ask your committee to add you."}, status=403)
    nxt = request.session.get("next", "/")
    request.session.clear()
    request.session["pid"] = person["id"]
    _seen(person["id"])
    return RedirectResponse(nxt if nxt.startswith("/") else "/", 303)


@app.post("/signout")
def signout(request: Request):
    request.session.clear()
    return RedirectResponse("/signin", 303)


@app.post("/view-as")
def view_as(request: Request, person_id: int = Form(...)):
    v, r = need(request)
    if r:
        return r
    real = base_person(request)
    if not (real.core or real.is_admin):
        return Response("Only the committee or an admin can check another view", status_code=403)
    request.session["view_as"] = person_id
    return RedirectResponse(request.headers.get("referer") or "/", 303)


@app.post("/view-as/clear")
def view_as_clear(request: Request):
    request.session.pop("view_as", None)
    return RedirectResponse(request.headers.get("referer") or "/", 303)


@app.post("/theme")
def theme(request: Request, theme: str = Form("auto")):
    resp = RedirectResponse(request.headers.get("referer") or "/", 303)
    resp.set_cookie("theme", theme if theme in ("light", "dark", "auto") else "auto", max_age=3600 * 24 * 365, samesite="lax")
    return resp


# ------------------------------------------------------------------ home and ask
@app.get("/", response_class=HTMLResponse)
def home(request: Request):
    if clubmod.club_row() is None:
        return RedirectResponse("/setup", 303)
    v, r = need(request)
    if r:
        return r
    return render(request, "home.html", {"h": memory.home(v)})


@app.get("/ask", response_class=HTMLResponse)
def ask(request: Request, q: str = ""):
    v, r = need(request)
    if r:
        return r
    if not q.strip():
        return RedirectResponse("/", 303)
    import re as _re
    if _re.search(r"(?i)\b(did we (ever )?(try|do|organi[sz]e|hold|run)|tried before|have we (ever )?(done|tried))\b", q):
        from .features import past_attempts
        found = past_attempts(v, q)
        if found:
            return render(request, "ideas.html", {"q": q, "found": found})
    a = memory.answer(v, q)
    return render(request, "answer.html", {"a": a, "q": q})


@app.post("/questions")
def route_question(request: Request, q: str = Form(...), to: int = Form(0)):
    v, r = need(request)
    if r:
        return r
    target = to or (db.one("""select tm.person_id from terms tm join posts p on p.id = tm.post_id where p.role = 'core'
                              and (tm.ends_on is null or tm.ends_on >= current_date) order by p.title = 'General Secretary' desc, p.id limit 1""") or {}).get("person_id")
    db.run("insert into questions (asked_by, text, routed_to) values (%s, %s, %s)", (v.person_id, q, target))
    who = db.one("select name from people where id = %s", (target,)) if target else None
    return render(request, "asked.html", {"q": q, "who": who})


@app.post("/questions/{qid}/answer")
def answer_question(request: Request, qid: int, text: str = Form(...), level: str = Form("club")):
    v, r = need(request)
    if r:
        return r
    qrow = db.one("select * from questions where id = %s and routed_to = %s", (qid, v.person_id))
    if not qrow:
        return not_there(request)
    from .ingest import Item, ingest
    with db.tx() as c:
        conn_id = clubmod.connection_by_kind("capture", c)["id"]
        me_row = db.one("select name, email from people where id = %s", (v.person_id,), conn=c)
        res = ingest(Item(kind="note", title=f"Answer: {qrow['text'][:80]}", origin="Answer to a question",
                          occurred_at=datetime.now(timezone.utc), body=f"Q: {qrow['text']}\n\n{text}",
                          author_name=me_row["name"], author_email=me_row["email"], level=level if level in LEVEL_LABEL else "club"),
                     conn_id, c)
        c.execute("update questions set status = 'answered', answer = %s, answer_source_id = %s, answered_at = now() where id = %s",
                  (text, res.get("source_id"), qid))
    return RedirectResponse("/", 303)


# ------------------------------------------------------------------ wiki
@app.get("/wiki", response_class=HTMLResponse)
def wiki_index(request: Request):
    v, r = need(request)
    if r:
        return r
    return render(request, "wiki_index.html", {"side": memory.sidebar(v)})


@app.get("/wiki/money", response_class=HTMLResponse)
def wiki_money(request: Request):
    v, r = need(request)
    if r:
        return r
    rows = memory.facts(v, "f.kind = 'amount'", order="f.observed_at", limit=800)
    if not rows:
        return not_there(request)
    refs, mark = memory._marker_list()
    by_subject = {}
    for f in rows:
        by_subject.setdefault((f["subject_name"] or "General", f["subject_slug"]), []).append(f)
    groups = [{"name": k[0], "slug": k[1], "groups": memory.group_values(fs, mark)} for k, fs in
              sorted(by_subject.items(), key=lambda kv: max(f["observed_at"] for f in kv[1]), reverse=True)]
    return render(request, "money.html", {"side": memory.sidebar(v), "groups": groups, "refs": refs})


@app.get("/wiki/{slug}", response_class=HTMLResponse)
def wiki_page(request: Request, slug: str):
    v, r = need(request)
    if r:
        return r
    page = memory.entity_page(v, slug)
    if not page:
        return not_there(request)
    return render(request, "wiki_page.html", {"page": page, "side": memory.sidebar(v), "slug": slug})


@app.get("/source/{sid}", response_class=HTMLResponse)
def source(request: Request, sid: int, p: int = 0, frag: int = 0):
    v, r = need(request)
    if r:
        return r
    s = db.one("select s.*, c.label as connection, c.simulated from sources s left join connections c on c.id = s.connection_id where s.id = %s", (sid,))
    if not s:
        return not_there(request, "source")
    version = s["version"]
    if p:
        hit = db.one("select version from passages where id = %s and source_id = %s", (p, sid))
        version = hit["version"] if hit else version
    rows = memory.passages(v, "pa.source_id = %s and (pa.version = %s)", (sid, version), order="pa.ordinal")
    if p and not any(x["id"] == p for x in rows):
        old = db.all(f"""select pa.*, s.title as source_title, s.origin, s.kind as source_kind, s.occurred_at as source_at, s.author_name
                          from passages pa join sources s on s.id = pa.source_id where pa.id = %s and {access.clause(v, 'pa')} and s.status = 'active'""", (p,))
        rows = old
    if not rows:
        return not_there(request, "source")
    facts = memory.facts(v, "f.source_id = %s", (sid,), order="f.passage_id, f.id")
    children = db.all("select id, title, kind from sources where parent_id = %s", (sid,))
    ctx = {"s": s, "rows": rows, "hit": p, "facts": facts, "children": children, "frag": frag,
           "level": access.strictest(*[x["level"] for x in rows]), "old_version": version != s["version"]}
    return render(request, "source_frag.html" if frag else "source.html", ctx)


# ------------------------------------------------------------------ timeline and map
@app.get("/timeline", response_class=HTMLResponse)
def timeline(request: Request, season: int = 0, kind: str = "", team: int = 0):
    v, r = need(request)
    if r:
        return r
    t = memory.timeline(v, season or None, kind or None, team or None)
    teams = db.all("select id, name from teams order by name")
    return render(request, "timeline.html", {"t": t, "kind": kind, "team": team, "teams": teams})


@app.get("/map", response_class=HTMLResponse)
def map_start(request: Request):
    v, r = need(request)
    if r:
        return r
    ev = memory.visible_entities(v, "event")
    if not ev:
        return render(request, "map.html", {"mp": None})
    return RedirectResponse(f"/map/{ev[0]['slug']}", 303)


@app.get("/map/{slug}", response_class=HTMLResponse)
def map_view(request: Request, slug: str):
    v, r = need(request)
    if r:
        return r
    m = memory.neighbours(v, slug)
    if not m:
        return not_there(request)
    return render(request, "map.html", {"mp": m})


# ------------------------------------------------------------------ review
@app.get("/review", response_class=HTMLResponse)
def review(request: Request):
    v, r = need(request)
    if r:
        return r
    if not v.can_review():
        return render(request, "review.html", {"queue": [], "allowed": False})
    return render(request, "review.html", {"queue": memory.review_queue(v, limit=25), "allowed": True})


@app.post("/review/{rid}")
def review_act(request: Request, rid: int, action: str = Form(...)):
    v, r = need(request)
    if r:
        return r
    items = {x["id"]: x for x in memory.review_queue(v, limit=500)}
    item = items.get(rid)
    if not item:
        return not_there(request)
    done = True
    with db.tx() as c:
        k = item["kind"]
        if action == "skip":
            done = False
        elif k == "conflict" and action in ("first", "second"):
            keep, drop = (item["fact_id"], item["other_fact_id"]) if action == "first" else (item["other_fact_id"], item["fact_id"])
            kf = db.one("select fact_key, value_num, value from facts where id = %s", (keep,), conn=c)
            for f in db.all("select * from facts where fact_key = %s and status <> 'replaced' and id <> %s", (kf["fact_key"], keep), conn=c):
                if f["value_num"] != kf["value_num"] or (f["value_num"] is None and f["value"] != kf["value"]):
                    c.execute("update facts set status = 'replaced', replaced_by = %s, replaced_note = 'resolved in review' where id = %s", (keep, f["id"]))
            memory.confirm_fact(keep, v.person_id, c)
            from .ingest import recompute_disputes
            recompute_disputes(kf["fact_key"], c)
            memory.confirm_fact(keep, v.person_id, c)
        elif k == "conflict" and action == "both":
            f = db.one("select fact_key from facts where id = %s", (item["other_fact_id"],), conn=c)
            c.execute("update facts set fact_key = fact_key || '|' || id::text where id = %s", (item["other_fact_id"],))
            from .ingest import recompute_disputes
            recompute_disputes(f["fact_key"], c)
        elif k in ("money", "deadline") and action == "confirm":
            for f in item.get("group", []):
                memory.confirm_fact(f["id"], v.person_id, c)
        elif k == "unsure" and action == "confirm":
            memory.confirm_fact(item["fact_id"], v.person_id, c)
        elif k == "unsure" and action == "discard":
            c.execute("delete from facts where id = %s", (item["fact_id"],))
        elif k == "merge" and action == "merge":
            merge(item["other_entity_id"], item["entity_id"], c)
        elif k == "quarantine" and action in ("accept", "trust"):
            c.execute("update reviews set status = 'resolved', resolution = %s, resolved_by = %s, resolved_at = now() where id = %s", (action, v.person_id, rid))
            release(item["source_id"], c, trust_sender=action == "trust")
            done = False
        elif k == "quarantine" and action == "delete":
            forget_source(item["source_id"], c)
            done = False
        if done:
            c.execute("update reviews set status = 'resolved', resolution = %s, resolved_by = %s, resolved_at = now() where id = %s",
                      (action, v.person_id, rid))
        db.bump(c)
    if request.headers.get("accept", "").startswith("application/json"):
        return JSONResponse({"ok": True})
    return RedirectResponse("/review", 303)


@app.post("/facts/{fid}/done")
def fact_done(request: Request, fid: int):
    v, r = need(request)
    if r:
        return r
    if not memory.facts(v, "f.id = %s and (f.owner_person_id = %s or %s)", (fid, v.person_id, v.core)):
        return not_there(request)
    db.run("update facts set task_done = not task_done where id = %s", (fid,))
    db.bump()
    return RedirectResponse(request.headers.get("referer") or "/", 303)


@app.post("/facts/{fid}/confirm-task")
def fact_confirm_task(request: Request, fid: int):
    v, r = need(request)
    if r:
        return r
    if not memory.facts(v, "f.id = %s and (f.owner_person_id = %s or %s)", (fid, v.person_id, v.core)):
        return not_there(request)
    db.run("update facts set task_confirmed = true, confirmed_by = %s, confirmed_at = now() where id = %s", (v.person_id, fid))
    db.bump()
    return RedirectResponse(request.headers.get("referer") or "/", 303)


@app.post("/facts/{fid}/level")
def fact_level(request: Request, fid: int, level: str = Form(...), money_open: int = Form(0)):
    v, r = need(request)
    if r:
        return r
    real = base_person(request)
    if not (real.core and v.core) or level not in LEVEL_LABEL:
        return Response("Only the core committee can change a level", status_code=403)
    if not memory.facts(v, "f.id = %s", (fid,)):
        return not_there(request)
    db.run("update facts set level = %s, money_open = %s, level_override = true where id = %s", (level, bool(money_open), fid))
    db.bump()
    return RedirectResponse(request.headers.get("referer") or "/", 303)


@app.post("/entities/{eid}/split")
def entity_split(request: Request, eid: int, alias: str = Form(...)):
    v, r = need(request)
    if r:
        return r
    if not v.can_review() or not access.entity_visible(v, eid):
        return not_there(request)
    with db.tx() as c:
        new = split_alias(eid, alias, c)
        slug = db.one("select slug from entities where id = %s", (new,), conn=c)["slug"]
    return RedirectResponse(f"/wiki/{slug}", 303)


@app.post("/entities/{eid}/merge")
def entity_merge(request: Request, eid: int, into: str = Form(...)):
    v, r = need(request)
    if r:
        return r
    target = memory.entity_by_slug(into.strip().rsplit("/", 1)[-1])
    if not v.can_review() or not target or not access.entity_visible(v, eid) or not access.entity_visible(v, target["id"]):
        return not_there(request)
    with db.tx() as c:
        merge(target["id"], eid, c)
    return RedirectResponse(f"/wiki/{target['slug']}", 303)


# ------------------------------------------------------------------ sources and import
@app.get("/sources", response_class=HTMLResponse)
def sources(request: Request):
    v, r = need(request)
    if r:
        return r
    conns = db.all("""select c.*, (select count(*) from sources s where s.connection_id = c.id and s.duplicate_of is null and s.parent_id is null) as items,
                             (select count(*) from sources s where s.connection_id = c.id and s.status = 'quarantined') as quarantined
                      from connections c where c.owner_id is null or c.owner_id = %s order by c.id""", (v.person_id,))
    descr = {k: d for k, _, _, d in clubmod.CONNECTIONS}
    recent = db.all(f"""select s.id, s.title, s.kind, s.origin, s.occurred_at, s.received_at, s.level, s.flags, c.kind as ckind,
                               (select count(*) from facts f where f.source_id = s.id) as nfacts
                        from sources s left join connections c on c.id = s.connection_id
                        where s.status = 'active' and s.duplicate_of is null and exists (select 1 from passages pa where pa.source_id = s.id and {access.passage_clause(v)})
                        order by s.received_at desc, s.occurred_at desc limit 40""")
    imports = db.all("select * from jobs where kind = 'import' order by id desc limit 5")
    return render(request, "sources.html", {"conns": conns, "descr": descr, "recent": recent, "imports": imports,
                                            "can_manage": v.core or base_person(request).is_admin})


def _manager(request: Request):
    v, r = need(request)
    if r:
        return None, r
    real = base_person(request)
    if not (real.core or real.is_admin):
        return None, Response("Only the core committee or an admin can change connections", status_code=403)
    return v, None


@app.post("/connections/{cid}/toggle")
def conn_toggle(request: Request, cid: int):
    v, r = _manager(request)
    if r:
        return r
    db.run("update connections set enabled = not enabled where id = %s", (cid,))
    return RedirectResponse("/sources", 303)


@app.post("/connections/{cid}/forget")
def conn_forget(request: Request, cid: int, confirm: str = Form("")):
    v, r = _manager(request)
    if r:
        return r
    if confirm != "forget":
        return RedirectResponse("/sources?confirm=" + str(cid), 303)
    with db.tx() as c:
        total = {"sources": 0, "facts": 0}
        for s in db.all("select id from sources where connection_id = %s and parent_id is null", (cid,), conn=c):
            got = forget_source(s["id"], c)
            total["sources"] += got["sources"]
            total["facts"] += got["facts"]
        c.execute("update connections set enabled = false, status = 'removed', last_sync_at = null where id = %s", (cid,))
    request.session["flash"] = f"Removed {total['sources']} items and {total['facts']} facts derived from them."
    return RedirectResponse("/sources", 303)


@app.post("/source/{sid}/forget")
def source_forget(request: Request, sid: int):
    v, r = _manager(request)
    if r:
        return r
    with db.tx() as c:
        got = forget_source(sid, c)
    request.session["flash"] = f"Removed the item and {got['facts']} facts derived from it, from every page, answer and cache."
    return RedirectResponse("/sources", 303)


@app.post("/import")
async def do_import(request: Request, files: list[UploadFile] = File(...)):
    v, r = need(request)
    if r:
        return r
    if not (v.core or v.lead_teams or base_person(request).is_admin):
        return Response("Only the committee and team leads can import", status_code=403)
    got = [(f.filename or "file", await f.read()) for f in files]
    jid = jobs.create_import(got, v.person_id)
    return RedirectResponse(f"/import/{jid}", 303)


@app.get("/import/{jid}", response_class=HTMLResponse)
def import_status(request: Request, jid: int):
    v, r = need(request)
    if r:
        return r
    job = db.one("select * from jobs where id = %s", (jid,))
    if not job:
        return not_there(request)
    return render(request, "import.html", {"job": job})


@app.get("/api/jobs/{jid}")
def job_json(request: Request, jid: int):
    v, r = need(request)
    if r:
        return JSONResponse({"error": "sign in"}, 401)
    job = db.one("select id, status, progress, total, summary, error from jobs where id = %s", (jid,))
    return JSONResponse(job or {}, default=str) if False else JSONResponse({k: (str(x) if isinstance(x, datetime) else x) for k, x in (job or {}).items()})


@app.post("/capture")
def capture(request: Request, text: str = Form(...)):
    v, r = need(request)
    if r:
        return r
    from .ingest import Item, ingest
    with db.tx() as c:
        conn_id = clubmod.connection_by_kind("capture", c)["id"]
        me_row = db.one("select name, email from people where id = %s", (v.person_id,), conn=c)
        res = ingest(Item(kind="note", title=text[:70], origin="Quick capture (web)", occurred_at=datetime.now(timezone.utc),
                          body=text, author_name=me_row["name"], author_email=me_row["email"]), conn_id, c)
    request.session["flash"] = f"Filed. {res.get('facts', 0)} fact{'s' if res.get('facts', 0) != 1 else ''} read from it."
    return RedirectResponse(request.headers.get("referer") or "/", 303)


# ------------------------------------------------------------------ people and access
@app.get("/people", response_class=HTMLResponse)
def people(request: Request):
    v, r = need(request)
    if r:
        return r
    rows = db.all("""select pe.id, pe.name, pe.email, pe.is_admin, en.slug,
                            coalesce(json_agg(json_build_object('title', p.title, 'role', p.role, 'team', t.name, 'starts', tm.starts_on, 'ends', tm.ends_on, 'post_id', p.id)
                                     order by tm.starts_on desc) filter (where tm.id is not null), '[]') as terms
                     from people pe left join terms tm on tm.person_id = pe.id left join posts p on p.id = tm.post_id
                     left join teams t on t.id = p.team_id left join entities en on en.person_id = pe.id
                     where pe.invited group by pe.id, en.slug order by pe.name""")
    today = date.today().isoformat()
    for row in rows:
        row["current"] = [t for t in row["terms"] if t["starts"] <= today and (not t["ends"] or t["ends"] >= today)]
        row["past"] = [t for t in row["terms"] if t not in row["current"]]
        vv = viewer_for(row["id"])
        row["role_label"] = vv.role_label if vv else ""
    posts = db.all("""select p.id, p.title, p.role::text as role, t.name as team,
                             (select string_agg(pe.name, ', ') from terms tm join people pe on pe.id = tm.person_id
                              where tm.post_id = p.id and tm.starts_on <= current_date and (tm.ends_on is null or tm.ends_on >= current_date)) as holder
                      from posts p left join teams t on t.id = p.team_id order by p.role, p.title""")
    real = base_person(request)
    return render(request, "people.html", {"rows": rows, "posts": posts, "can_manage": real.core or real.is_admin,
                                           "access_log": db.all("""select a.*, pe.name from access_log a left join people pe on pe.id = a.person_id
                                                                   order by a.id desc limit 12""") if real.core else []})


@app.post("/people/add")
def people_add(request: Request, lines: str = Form(...)):
    v, r = _manager(request)
    if r:
        return r
    with db.tx() as c:
        for m in clubmod.parse_member_list(lines):
            pid = clubmod.add_person(m["name"], m["email"], c, nicknames=m["nicknames"])
            if m["post"]:
                clubmod.assign(pid, m["post"], c, team=m["team"])
    return RedirectResponse("/people", 303)


@app.post("/people/handover")
def people_handover(request: Request, post_id: int = Form(...), person_id: int = Form(...), old_becomes: str = Form("Alumni")):
    v, r = _manager(request)
    if r:
        return r
    with db.tx() as c:
        res = clubmod.handover(post_id, person_id, c, old_becomes=old_becomes or None)
    request.session["flash"] = "Handover done. Access moved with the post."
    return RedirectResponse(f"/handover/{post_id}" if res else "/people", 303)


@app.get("/handover/{post_id}", response_class=HTMLResponse)
def handover_pack(request: Request, post_id: int):
    v, r = need(request)
    if r:
        return r
    from .features import handover_pack as pack
    p = pack(v, post_id)
    if not p:
        return not_there(request)
    return render(request, "handover.html", {"p": p})


@app.get("/tasks", response_class=HTMLResponse)
def tasks(request: Request, show: str = "open"):
    v, r = need(request)
    if r:
        return r
    where = {"open": "f.kind in ('task', 'promise', 'ask') and not f.task_done",
             "mine": "f.kind in ('task', 'promise') and f.owner_person_id = %s" % int(v.person_id),
             "outsiders": "f.kind in ('promise', 'ask') and f.attributed_to is not null and not f.task_done",
             "done": "f.kind in ('task', 'promise', 'ask') and f.task_done"}.get(show, "f.kind in ('task', 'promise') and not f.task_done")
    rows = memory.facts(v, where + " and f.status <> 'replaced'", order="f.due_date nulls last, f.observed_at desc", limit=200)
    return render(request, "tasks.html", {"tasks": rows, "show": show, "today": date.today()})


@app.get("/api/context/{slug}")
def context_brief(request: Request, slug: str, core: int = 0):
    v, r = need(request)
    if r:
        return JSONResponse({"error": "sign in"}, 401)
    from .features import brief
    b = brief(v, slug, include_core=bool(core))
    if not b:
        return JSONResponse({"text": "", "found": False}, 404)
    return JSONResponse({**b, "found": True, "can_include_core": all(x.core for x in v.chain())})


@app.get("/ideas", response_class=HTMLResponse)
def ideas(request: Request, q: str = ""):
    v, r = need(request)
    if r:
        return r
    from .features import past_attempts
    return render(request, "ideas.html", {"q": q, "found": past_attempts(v, q) if q.strip() else []})


@app.get("/connect/{kind}", response_class=HTMLResponse)
def connect_page(request: Request, kind: str):
    v, r = need(request)
    if r:
        return r
    real = base_person(request)
    manage = real.core or real.is_admin
    conns = {c["kind"]: c for c in db.all("select kind, secret, enabled, simulated, status, last_sync_at from connections")}
    base = os.environ.get("VERITAS_PUBLIC_URL") or str(request.base_url).rstrip("/")
    tokens = db.all("select id, kind, label, created_at, last_used_at from api_tokens where person_id = %s order by id desc", (real.person_id,))
    outbox = db.all("""select o.* from outbox o where o.chat_id in (%s, 'sim-group-members') order by o.id desc limit 12""",
                    (f"sim-{real.person_id}",)) if kind == "telegram" else []
    return render(request, "connect.html", {"kind": kind, "manage": manage, "conns": conns, "base": base, "tokens": tokens,
                                            "outbox": outbox[::-1], "tg_code": request.session.pop("tg_code", None),
                                            "has_token": bool(os.environ.get("TELEGRAM_BOT_TOKEN")), "chat": request.query_params.get("chat", "private"),
                                            "new_token": request.session.pop("new_token", None),
                                            "bot": os.environ.get("TELEGRAM_BOT_USERNAME")})


@app.get("/connect/files/{name}")
def connect_file(request: Request, name: str):
    v, r = need(request)
    if r:
        return r
    files = {"Code.gs": HERE.parent / "integrations/apps-script/Code.gs", "appsscript.json": HERE.parent / "integrations/apps-script/appsscript.json"}
    if name not in files:
        return not_there(request)
    return Response(files[name].read_text(), media_type="text/plain; charset=utf-8")


# ------------------------------------------------------------------ settings (admin)
@app.get("/settings", response_class=HTMLResponse)
def settings(request: Request):
    v, r = _manager(request)
    if r:
        return r
    usage = db.all("""select date_trunc('day', at)::date as day, purpose, model, sum(input_tokens) inp, sum(output_tokens) outp,
                             sum(cost_usd) cost, count(*) calls from usage group by 1, 2, 3 order by 1 desc limit 30""")
    waiting = db.all("select id, status, error, run_after from jobs where status in ('waiting', 'queued', 'running') order by id")
    return render(request, "settings.html", {"st": llm.status(), "usage": usage, "waiting": waiting})


@app.post("/settings/model")
def settings_model(request: Request, api_key: str = Form(""), tier: str = Form("free"), cap_usd: float = Form(5),
                   model: str = Form("gemini-helium"), provider: str = Form("gemini"), base_url: str = Form("")):
    v, r = _manager(request)
    if r:
        return r
    row = db.one("select settings from club where id = 1")
    s = dict(row["settings"])
    if api_key.strip():
        s["api_key"] = api_key.strip()
    if api_key.strip() == "-":
        s.pop("api_key", None)
    s.update({"tier": tier if tier in ("free", "paid") else "free", "cap_usd": max(0, cap_usd), "model": model.strip() or "gemini-helium",
              "provider": provider if provider in ("gemini", "openai", "none") else "gemini", "base_url": base_url.strip() or None})
    db.run("update club set settings = %s where id = 1", (db_json(s),))
    jobs.wake()
    return RedirectResponse("/settings", 303)


# ------------------------------------------------------------------ setup / first run
@app.get("/setup", response_class=HTMLResponse)
def setup(request: Request, step: int = 0):
    club = clubmod.club_row()
    if club and club["setup_step"] >= 9 and not step:
        return RedirectResponse("/", 303)
    if club and not me(request) and club["setup_step"] >= 1:
        return RedirectResponse("/signin?next=/setup", 303)
    people = db.all("select id, name, email from people order by name") if club else []
    conns = db.all("select * from connections order by id") if club else []
    descr = {k: d for k, _, _, d in clubmod.CONNECTIONS}
    posts = db.all("""select p.title, p.role::text as role, t.name as team, pe.name from terms tm join posts p on p.id = tm.post_id
                      left join teams t on t.id = p.team_id join people pe on pe.id = tm.person_id order by p.role, pe.name""") if club else []
    step = step or (club["setup_step"] + 1 if club else 1)
    first_ten = []
    v = me(request)
    if step >= 5 and v:
        first_ten = memory.review_queue(v, limit=10)
    return render(request, "setup.html", {"step": step, "people": people, "conns": conns, "descr": descr, "posts": posts,
                                          "first_ten": first_ten})


@app.post("/setup/demo")
def setup_demo(request: Request):
    club = clubmod.club_row()
    if club and not club["is_demo"]:
        v = base_person(request)
        if not v or not v.core:
            return Response("A real club is already set up here", status_code=403)
    from . import demo
    with db.tx() as c:
        demo.load(c)
    jid = jobs.create_import([("Resonance archive.zip", demo.archive_zip())], None)
    request.session.clear()
    rohan = db.one("select id from people where name = 'Rohan Deshmukh'")
    request.session["pid"] = rohan["id"]
    return RedirectResponse(f"/import/{jid}?demo=1", 303)


@app.post("/setup/club")
def setup_club(request: Request, name: str = Form(...), short: str = Form(""), address: str = Form(""),
               you_name: str = Form(...), you_email: str = Form(...)):
    if clubmod.club_row():
        return Response("Already set up", status_code=403)
    with db.tx() as c:
        clubmod.create_club(name.strip(), short.strip() or None, address.strip().lower() or None, c)
        pid = clubmod.add_person(you_name.strip(), you_email.strip().lower(), c, is_admin=True)
        clubmod.assign(pid, "President", c)
        c.execute("update club set setup_step = 1")
    request.session["pid"] = pid
    return RedirectResponse("/setup?step=2", 303)


@app.post("/setup/members")
def setup_members(request: Request, lines: str = Form("")):
    v, r = _manager(request)
    if r:
        return r
    with db.tx() as c:
        for m in clubmod.parse_member_list(lines):
            pid = clubmod.add_person(m["name"], m["email"], c, nicknames=m["nicknames"])
            clubmod.assign(pid, m["post"], c, team=m["team"])
        c.execute("update club set setup_step = greatest(setup_step, 3)")
    return RedirectResponse("/setup?step=4", 303)


@app.post("/setup/sources")
async def setup_sources(request: Request):
    v, r = _manager(request)
    if r:
        return r
    form = await request.form()
    on = {int(x) for x in form.getlist("on")}
    with db.tx() as c:
        for cn in db.all("select id from connections", conn=c):
            c.execute("update connections set enabled = %s where id = %s", (cn["id"] in on, cn["id"]))
        c.execute("update club set setup_step = greatest(setup_step, 4)")
    return RedirectResponse("/setup?step=5", 303)


@app.post("/setup/finish")
def setup_finish(request: Request):
    v, r = _manager(request)
    if r:
        return r
    db.run("update club set setup_step = 9")
    return RedirectResponse("/", 303)


# ------------------------------------------------------------------ PWA
@app.get("/manifest.webmanifest")
def manifest():
    c = clubmod.club_row()
    return JSONResponse({"name": f"{c['short_name'] if c else 'Veritas'} — club memory", "short_name": c["short_name"] if c else "Veritas",
                         "start_url": "/", "display": "standalone", "background_color": "#f6f3ec", "theme_color": "#1d5646",
                         "icons": [{"src": "/static/icon-192.png", "sizes": "192x192", "type": "image/png"},
                                   {"src": "/static/icon-512.png", "sizes": "512x512", "type": "image/png"}]},
                        media_type="application/manifest+json")


@app.get("/sw.js")
def sw():
    return Response((HERE / "static" / "sw.js").read_text(), media_type="application/javascript",
                    headers={"Service-Worker-Allowed": "/"})


@app.get("/healthz")
def healthz():
    db.one("select 1")
    return {"ok": True, "version": db.version()}


from . import api, bridge, chats, club_features, export, mcp, meetings, telegram  # noqa: E402,F401  (intake, API, MCP and bot routes)
