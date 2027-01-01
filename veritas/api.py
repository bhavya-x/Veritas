"""JSON API for the browser panel (and shared helpers for the MCP server and bots).

Every call runs as one signed-in person, with their role, through the same filters as the web app.
"""
from __future__ import annotations

import hashlib
import re
import secrets as pysecrets
from datetime import datetime

from fastapi import Request
from fastapi.responses import JSONResponse, Response

from . import db, memory
from .access import Viewer, viewer_for
from .app import app, base_person, need
from .textutil import AMOUNT, amount_value, find_dates, fmt_date, keywords

PUBLIC = None


def public_url(request: Request | None = None) -> str:
    import os
    if os.environ.get("VERITAS_PUBLIC_URL"):
        return os.environ["VERITAS_PUBLIC_URL"].rstrip("/")
    return str(request.base_url).rstrip("/") if request else "http://127.0.0.1:8000"


def new_token(person_id: int, kind: str, label: str) -> str:
    raw = f"vt_{kind}_" + pysecrets.token_urlsafe(32)
    db.run("insert into api_tokens (person_id, kind, label, token_hash) values (%s, %s, %s, %s)",
           (person_id, kind, label, hashlib.sha256(raw.encode()).hexdigest()))
    return raw


def viewer_from_token(raw: str, kinds=("panel", "mcp")) -> Viewer | None:
    if not raw:
        return None
    row = db.one("select * from api_tokens where token_hash = %s and kind = any(%s)",
                 (hashlib.sha256(raw.encode()).hexdigest(), list(kinds)))
    if not row:
        return None
    db.run("update api_tokens set last_used_at = now() where id = %s", (row["id"],))
    v = viewer_for(row["person_id"])
    return v if v and v.active else None


def _bearer(request: Request, kinds=("panel",)) -> Viewer | None:
    return viewer_from_token((request.headers.get("authorization") or "").removeprefix("Bearer ").strip(), kinds)


def _cors(resp: Response, request: Request) -> Response:
    origin = request.headers.get("origin", "")
    if origin.startswith("chrome-extension://") or origin.startswith("moz-extension://"):
        resp.headers["Access-Control-Allow-Origin"] = origin
        resp.headers["Access-Control-Allow-Headers"] = "authorization, content-type"
        resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
        resp.headers["Vary"] = "Origin"
    return resp


@app.options("/api/ext/{rest:path}")
def ext_preflight(request: Request, rest: str):
    return _cors(Response(status_code=204), request)


def src_url(request, f) -> str:
    return f"{public_url(request)}/source/{f['source_id']}?p={f['passage_id']}#p{f['passage_id']}"


def fact_json(request, f) -> dict:
    return {"label": memory.fact_label(f), "value": f["value"], "quote": f["quote"], "subject": f["subject_name"],
            "status": f["status"], "level": f["level"], "date": fmt_date(f["observed_at"]), "said": f["attributed_to"],
            "source": f["source_title"], "url": src_url(request, f), "confirmed": fmt_date(f["confirmed_at"]) if f["confirmed_at"] else None}


def answer_json(request, v: Viewer, q: str, via: str) -> dict:
    a = memory.answer(v, q, via=via)
    out = {"question": q, "mode": a["mode"], "text": a.get("composed", {}).get("text") if a.get("composed") else a["text"],
           "model": bool(a.get("composed")), "values": [], "disputed": False, "passages": [], "related": [],
           "ask": [{"id": p["id"], "name": p["name"]} for p in a["ask"]]}
    if a["mode"] == "fact":
        g = a["groups"][0]
        out["disputed"] = g["disputed"]
        out["label"] = g["label"]
        out["values"] = [{**fact_json(request, x["fact"]), "support": len(x["support"])} for x in g["values"]]
        out["history"] = [{"value": h["f"]["value"], "date": fmt_date(h["f"]["observed_at"]), "url": src_url(request, h["f"])} for h in g["history"]]
        out["related"] = [{"label": r["label"], "value": r["values"][0]["fact"]["value"], "disputed": r["disputed"],
                           "url": src_url(request, r["values"][0]["fact"])} for r in a.get("related", [])]
    for x in a["passages"]:
        p = x["p"]
        out["passages"].append({"text": p["text"][:500], "source": p["source_title"], "date": fmt_date(p["source_at"]), "level": p["level"],
                                "url": f"{public_url(request)}/source/{p['source_id']}?p={p['id']}#p{p['id']}"})
    return out


@app.get("/api/ext/me")
def ext_me(request: Request):
    v = _bearer(request)
    if not v:
        return _cors(JSONResponse({"error": "Sign in again: the panel token is missing or was revoked."}, 401), request)
    club = db.one("select short_name, name from club where id = 1")
    return _cors(JSONResponse({"name": v.name, "role": v.role_label, "club": club["short_name"],
                               "posts": [f"{t}{', ' + team if team else ''}" for t, team in v.posts]}), request)


@app.post("/api/ext/ask")
async def ext_ask(request: Request):
    v = _bearer(request)
    if not v:
        return _cors(JSONResponse({"error": "unauthorised"}, 401), request)
    body = await request.json()
    q = (body.get("q") or "").strip()[:500]
    sel = (body.get("selection") or "").strip()[:1500]
    if sel and q:
        q = f"{q} {sel}"[:600]
    elif sel:
        q = sel[:300]
    return _cors(JSONResponse(answer_json(request, v, q, "panel")), request)


def recall_query(text: str) -> str:
    """'...the venue budget was ??' -> 'the venue budget was'. Uses the sentence before the blank, plus the subject line."""
    before = text.split("??")[0]
    sent = re.split(r"(?<=[.!?\n])\s+", before.strip())[-1] if before.strip() else ""
    return sent.strip()


@app.post("/api/ext/recall")
async def ext_recall(request: Request):
    v = _bearer(request)
    if not v:
        return _cors(JSONResponse({"error": "unauthorised"}, 401), request)
    body = await request.json()
    text = (body.get("text") or "")[-2000:]
    subject = (body.get("subject") or "")[:200]
    q = recall_query(text)
    context = f"{q} {subject}".strip()
    a = memory.answer(v, context, via="panel", use_model=False)
    options = []
    if a["mode"] == "fact":
        for g in a["groups"] + a.get("related", []):
            for val in g["values"]:
                f = val["fact"]
                options.append({**fact_json(request, f), "insert": f["value"] or "", "disputed": g["disputed"], "attribute": g["label"]})
    # Dates asked for: "the event is on ??"
    return _cors(JSONResponse({"query": q, "options": options[:6], "found": bool(options)}), request)


CAT_HINT = re.compile(r"(?i)\b(venue|hall|auditorium|food|catering|plate|printing|poster|banner|prize|sound|sponsor\w*|fee|kit|total|budget|advance)\b")


@app.post("/api/ext/check")
async def ext_check(request: Request):
    """Before sending: figures that disagree with the record, and restricted figures going to people not cleared for them."""
    v = _bearer(request)
    if not v:
        return _cors(JSONResponse({"error": "unauthorised"}, 401), request)
    body = await request.json()
    text = (body.get("body") or "")[:20000]
    subject = body.get("subject") or ""
    recipients = [r.strip().lower() for r in body.get("recipients", []) if r and "@" in r][:50]
    warnings = []
    money = memory.facts(v, "f.kind = 'amount' and f.status <> 'replaced'", via="panel", limit=600)
    dates = memory.facts(v, "f.kind = 'date' and f.status <> 'replaced'", via="panel", limit=300)
    ents = memory.find_entities(v, subject + " " + text[:3000])
    subject_ids = {e["id"] for e in ents}
    bare = re.compile(r"(?<![\d₹.,])\d{1,3}(?:,\d{2,3})+(?![\d,])")
    found = list(AMOUNT.finditer(text))
    found += [b for b in bare.finditer(text) if not any(a.start() <= b.start() < a.end() for a in found)]
    for m in sorted(found, key=lambda x: x.start()):
        val, _ = amount_value(m.group(0))
        cut = max(text.rfind(ch, 0, m.start()) for ch in ".;\n")
        left = text[cut + 1:m.start()]
        nxt = re.search(r"[.;,\n]", text[m.end():])
        right = text[m.end():m.end() + (nxt.start() if nxt else 30)]
        before_hits = [h.group(1).lower() for h in CAT_HINT.finditer(left)]
        after_hits = [h.group(1).lower() for h in CAT_HINT.finditer(right)]
        spec = [c for c in before_hits if c not in ("budget", "advance")]
        pick = (spec or before_hits or after_hits)
        cats = {pick[-1] if (spec or before_hits) else pick[0]} if pick else set()
        cat_map = {"hall": "venue", "auditorium": "venue", "catering": "food", "plate": "food", "poster": "printing",
                   "banner": "printing", "budget": "total", "fee": "entry fee"}
        cats = {cat_map.get(c, c)[:5] for c in cats}
        cands = [f for f in money if any(f["attribute"].startswith(c) for c in cats)
                 and (not subject_ids or f["subject_id"] in subject_ids)] if cats else []
        pool = cands or money
        same_value = [f for f in pool if f["value_num"] is not None and val is not None and f["value_num"] == val]
        # 1. Disagrees with the record
        if cats and not [f for f in cands if f["value_num"] == val]:
            if cands:
                cands.sort(key=lambda f: f["observed_at"], reverse=True)
                f = cands[0]
                warnings.append({"kind": "disagrees", "text": m.group(0),
                                 "message": f"You wrote {m.group(0)}. The record has {memory.fact_label(f).lower()} {f['value']}"
                                            f"{' for ' + f['subject_name'] if f['subject_name'] else ''}"
                                            f" ({f['source_title']}, {fmt_date(f['observed_at'])}"
                                            f"{', disputed' if f['status'] == 'disputed' else ''}).",
                                 "url": src_url(request, f)})
        # 2. A restricted figure going to someone not cleared for it
        for f in same_value[:1]:
            for rcpt in recipients:
                person = db.one("select id, name from people where lower(email) = %s and invited", (rcpt,))
                if person:
                    rv = viewer_for(person["id"])
                    if rv and not memory.facts(rv, "f.id = %s", (f["id"],), via="check"):
                        warnings.append({"kind": "restricted", "text": m.group(0),
                                         "message": f"{person['name']} ({rv.role_label.lower()}) is not cleared to see {m.group(0)} "
                                                    f"— it is {memory.fact_label(f).lower()}, "
                                                    + (f"{f['level'].title()} material." if f["level"] != "club" else "and money is not shown to their post."),
                                         "url": src_url(request, f)})
                elif f["level"] in ("core", "team", "personal"):
                    warnings.append({"kind": "restricted", "text": m.group(0),
                                     "message": f"{rcpt} is outside the club. {m.group(0)} is {f['level'].title()} material "
                                                f"({memory.fact_label(f).lower()}).", "url": src_url(request, f)})
    today = datetime.now().date()
    for d in find_dates(text, today):
        if d.get("relative"):
            continue
        window = text[max(0, d["start"] - 80):d["end"] + 20].lower()
        for f in dates:
            if f["subject_id"] in subject_ids and f["date_value"] and f["date_value"] != d["date"] and \
                    any(w in window for w in keywords(f["attribute"])) and abs((f["date_value"] - d["date"]).days) < 60:
                warnings.append({"kind": "disagrees", "text": d["text"],
                                 "message": f"You wrote {d['text']}. The record has {memory.fact_label(f).lower()} {f['value']}"
                                            f" for {f['subject_name']} ({f['source_title']}, {fmt_date(f['observed_at'])}).",
                                 "url": src_url(request, f)})
                break
    seen, unique = set(), []
    for w in warnings:
        if w["message"] not in seen:
            seen.add(w["message"])
            unique.append(w)
    return _cors(JSONResponse({"ok": not unique, "warnings": unique[:8]}), request)


@app.get("/api/ext/context")
def ext_context(request: Request, topic: str = "", core: int = 0):
    v = _bearer(request)
    if not v:
        return _cors(JSONResponse({"error": "unauthorised"}, 401), request)
    from .features import brief
    ents = memory.find_entities(v, topic)
    if not ents:
        return _cors(JSONResponse({"found": False, "text": ""}), request)
    e = db.one("select slug from entities where id = %s", (ents[0]["id"],))
    b = brief(v, e["slug"], include_core=bool(core), via="panel")
    return _cors(JSONResponse({"found": bool(b), **(b or {})}), request)


@app.post("/connect/extension/token")
def make_panel_token(request: Request):
    v, r = need(request)
    if r:
        return r
    real = base_person(request)
    raw = new_token(real.person_id, "panel", "Browser panel")
    request.session["new_token"] = raw
    from fastapi.responses import RedirectResponse
    return RedirectResponse("/connect/extension", 303)


@app.post("/connect/tokens/{tid}/revoke")
def revoke_token(request: Request, tid: int):
    v, r = need(request)
    if r:
        return r
    db.run("delete from api_tokens where id = %s and person_id = %s", (tid, base_person(request).person_id))
    from fastapi.responses import RedirectResponse
    return RedirectResponse(request.headers.get("referer") or "/connect/extension", 303)


@app.get("/connect/extension.zip")
def extension_zip(request: Request):
    v, r = need(request)
    if r:
        return r
    import io
    import zipfile
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent / "extension"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for p in root.rglob("*"):
            if p.is_file():
                z.write(p, "veritas-panel/" + p.relative_to(root).as_posix())
    return Response(buf.getvalue(), media_type="application/zip", headers={"Content-Disposition": "attachment; filename=veritas-panel.zip"})
