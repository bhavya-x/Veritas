"""Full export: the wiki as Markdown files, every source as received, facts as CSV, and the raw tables as JSON.

The web export is for the core committee. The same archive is pulled weekly by the Apps Script bridge into the
club's own Google Drive ("Veritas backups"), which is the automatic backup on free hosting.
"""
from __future__ import annotations

import csv
import io
import json
import zipfile
from datetime import date, datetime

from fastapi import Request
from fastapi.responses import Response

from . import db, memory
from .access import Viewer, viewer_for
from .app import app, base_person, need, not_there
from .textutil import fmt_date, slugify


def _md_page(page: dict) -> str:
    e = page["entity"]
    out = [f"# {e['name']}", ""]
    if page["aliases"]:
        out += [f"*Also called {', '.join(page['aliases'])}*", ""]
    if page["lead"]:
        out += [page["lead"], ""]
    for k, g in page["summary"]:
        out.append(f"- **{k}:** " + " / ".join(f"{x['fact']['value']} [{x['support'][0]['n']}]" for x in g["values"])
                   + (" — disputed" if g["disputed"] else ""))
    for s in page["sections"]:
        out += ["", f"## {s['title']}", ""]
        if s["kind"] == "values":
            for g in s["groups"]:
                vals = "; ".join(f"{x['fact']['value']} [{x['support'][0]['n']}]" + (f" ({x['fact']['attributed_to']} said)" if x['fact']['attributed_to'] else "")
                                 for x in g["values"])
                out.append(f"- **{g['label']}:** {vals}" + (" — **disputed**" if g["disputed"] else ""))
                for h in g["history"]:
                    out.append(f"  - earlier: ~~{h['f']['value']}~~ [{h['n']}], {fmt_date(h['f']['observed_at'])}")
        else:
            for x in s["items"]:
                f = x["f"]
                who = f" — {f['owner_name']}" if f.get("owner_name") else ""
                due = f", due {fmt_date(f['due_date'])}" if f.get("due_date") else ""
                pre = f"{f['attributed_to']} said: " if f.get("attributed_to") else ""
                out.append(f"- {pre}{f['quote']}{who}{due} [{x['n']}]")
    out += ["", "## Sources", ""]
    for r in page["refs"]:
        out.append(f"{r['n']}. {r['title']} — {r['origin']}, {fmt_date(r['at'])} (level {r['level']}) — sources/{r['source_id']}.md#p{r['passage_id']}")
    return "\n".join(out) + "\n"


def build(v: Viewer) -> bytes:
    buf = io.BytesIO()
    club = db.one("select name, short_name from club where id = 1")
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("README.md", f"# {club['name']} — Veritas export\n\nExported {datetime.now():%d %b %Y %H:%M} from the view of "
                                f"{v.name} ({v.role_label}). Personal items of other members are not included.\n\n"
                                "- `wiki/` pages as Markdown, citations point into `sources/`\n- `sources/` every source as received\n"
                                "- `facts.csv` every fact with its exact quote\n- `data/` tables as JSON, for re-import\n")
        for e in memory.visible_entities(v):
            page = memory.entity_page(v, e["slug"], via="export")
            if page:
                z.writestr(f"wiki/{e['kind']}/{e['slug']}.md", _md_page(page))
        for s in db.all("select * from sources where status = 'active' and duplicate_of is null order by id"):
            rows = memory.passages(v, "pa.source_id = %s and pa.is_current", (s["id"],), order="pa.ordinal", via="export")
            if not rows:
                continue
            head = [f"# {s['title']}", "", f"- From: {s['author_name'] or '—'}" + (f" ({s['organisation']}, outside the club)" if s["author_is_outsider"] else ""),
                    f"- When: {s['occurred_at']:%Y-%m-%d %H:%M}", f"- Where from: {s['origin']}", ""]
            body = [(f'<a id="p{p["id"]}"></a>' + (f"**{p['speaker']}** " if p["speaker"] else "") + p["text"]) for p in rows]
            z.writestr(f"sources/{s['id']}.md", "\n".join(head) + "\n\n".join(body) + "\n")
        facts = memory.facts(v, "true", order="f.id", limit=1000000, via="export")
        out = io.StringIO()
        w = csv.writer(out)
        w.writerow(["id", "kind", "attribute", "subject", "value", "status", "level", "said", "owner", "due", "date", "source_id", "quote"])
        for f in facts:
            w.writerow([f["id"], f["kind"], f["attribute"], f["subject_name"], f["value"], f["status"], f["level"], f["attributed_to"],
                        f["owner_name"], f["due_date"], f["observed_at"].date(), f["source_id"], f["quote"]])
        z.writestr("facts.csv", out.getvalue())
        tables = {"club": "select name, short_name, address from club", "teams": "select * from teams",
                  "people": "select id, name, email, telegram_username, is_admin from people", "posts": "select * from posts",
                  "terms": "select * from terms", "entities": "select * from entities", "aliases": "select * from aliases",
                  "connections": "select id, kind, label, enabled, default_level from connections"}
        for name, sql in tables.items():
            z.writestr(f"data/{name}.json", json.dumps(db.all(sql), default=str, ensure_ascii=False, indent=1))
    return buf.getvalue()


@app.get("/export.zip")
def export_zip(request: Request):
    v, r = need(request)
    if r:
        return r
    real = base_person(request)
    if not real.core:
        return not_there(request)
    data = build(v)
    return Response(data, media_type="application/zip",
                    headers={"Content-Disposition": f"attachment; filename=veritas-export-{date.today()}.zip"})


@app.get("/hooks/backup")
def backup_for_bridge(request: Request):
    """The Apps Script pulls this weekly into the club's Drive. Built from the club president's view."""
    import hmac
    token = (request.headers.get("authorization") or "").removeprefix("Bearer ").strip()
    c = db.one("select secret from connections where kind = 'club_mail'")
    if not c or not token or not hmac.compare_digest(c["secret"], token):
        return Response(status_code=401)
    holder = db.one("""select tm.person_id from terms tm join posts p on p.id = tm.post_id where p.role = 'core'
                       and tm.starts_on <= current_date and (tm.ends_on is null or tm.ends_on >= current_date)
                       order by (p.title = 'President') desc, p.id limit 1""")
    if not holder:
        return Response(status_code=404)
    return Response(build(viewer_for(holder["person_id"])), media_type="application/zip")
