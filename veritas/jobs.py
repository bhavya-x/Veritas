"""Queue for imports and model work. Survives restarts and waits when the model limit is hit."""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
import traceback
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import db, llm
from .entities import Index
from .ingest import Item, db_json, ingest
from .parsers import parse_file

VAR = Path(os.environ.get("VERITAS_VAR", Path(__file__).resolve().parent.parent / "var"))


def save_file(name: str, data: bytes, mime: str | None = None) -> str:
    """Files live in PostgreSQL, not on disk: free hosts wipe their disk whenever they sleep or redeploy."""
    key = hashlib.sha256(data).hexdigest()
    db.run("insert into files (key, name, mime, size, data) values (%s, %s, %s, %s, %s) on conflict (key) do nothing",
           (key, name[:200], mime, len(data), data))
    return key


def load_file(key: str) -> bytes | None:
    row = db.one("select data from files where key = %s", (key,))
    return bytes(row["data"]) if row else None


def create_import(files: list[tuple[str, bytes]], person_id: int | None, connection_kind="bulk", live=False, team_id=None) -> int:
    job = db.one("insert into jobs (kind, payload, created_by, status) values ('import', '{}', %s, 'preparing') returning id", (person_id,))
    paths = [save_file(n, d) for n, d in files]
    db.run("update jobs set payload = %s, status = 'queued' where id = %s",
           (db_json({"files": paths, "names": [n for n, _ in files], "connection": connection_kind, "live": live, "team_id": team_id}), job["id"]))
    wake()
    return job["id"]


def _blob(data: bytes, mime: str | None) -> str:
    return save_file("media", data, mime)


def _read_media(item: Item) -> Item:
    """Photos and recordings need the model. Without one they wait in the queue, labelled as such."""
    if item.blob is None:
        return item
    key = _blob(item.blob, item.mime)
    item.meta = {**item.meta, "blob": key, "mime": item.mime}
    if llm.available() and llm.may_send([item.level or "club"]):
        try:
            if item.kind == "image":
                item.body = llm.read_image("read photo", item.blob, item.mime or "image/jpeg")
                item.kind = "image"
            else:
                text = normalise_transcript(llm.transcribe(item.blob, item.mime or "audio/mp4"))
                from .parsers import looks_like_transcript, parse_transcript
                if looks_like_transcript(text, "transcript"):
                    t = parse_transcript(text, item.title, item.occurred_at)
                    t.meta.update(item.meta)
                    t.external_id = item.external_id
                    return t
                item.body = text
                item.kind = "transcript"
            item.blob = None
            return item
        except llm.QuotaHit:
            raise                      # the whole import waits and resumes where it stopped
        except llm.ModelUnavailable as e:
            item.meta["model_error"] = str(e)
    item.body = ""
    item.meta["awaiting_model"] = True
    item.blob = None
    return item


import re as _re


def normalise_transcript(text: str) -> str:
    """Gemini labels speakers spk:0, spk:1 ...; make them 'Speaker 1:' lines the minutes reader understands."""
    text = _re.sub(r"(?m)^\s*\[?spk:(\d+)\]?\s*[:\-]?\s*", lambda m: f"\nSpeaker {int(m.group(1)) + 1}: ", text)
    text = _re.sub(r"(?m)^\s*\(?(\d{1,2}:\d{2}(?::\d{2})?)\)?\s+(?=Speaker)", "", text)
    return "\n".join(l.strip() for l in text.splitlines() if l.strip())


def run_import(job: dict) -> dict:
    payload = job["payload"]
    conn_row = db.one("select id, enabled from connections where kind = %s order by id limit 1", (payload.get("connection", "bulk"),))
    items: list[Item] = []
    for path, name in zip(payload["files"], payload["names"]):
        try:
            items.extend(parse_file(name, load_file(path) or b""))
        except Exception as e:  # a broken file must not stop the rest
            items.append(Item(kind="note", title=name, origin="Bulk import", occurred_at=datetime.now(timezone.utc),
                              body="", meta={"error": f"Could not read: {e.__class__.__name__}"}))
    items.sort(key=lambda i: i.occurred_at)
    start = job["progress"] or 0
    db.run("update jobs set total = %s where id = %s", (len(items), job["id"]))
    summary = Counter(job["summary"] or {})
    kinds = Counter((job["summary"] or {}).get("kinds", {}))
    for i, item in enumerate(items[start:], start=start):
        item.live = payload.get("live", False)
        item.team_id = item.team_id or payload.get("team_id")
        item = _read_media(item)
        if item.meta.get("error"):
            summary["unreadable"] += 1
        else:
            with db.tx() as c:
                res = ingest(item, conn_row["id"], c, Index(c))
                if item.meta.get("awaiting_model") and res.get("source_id"):
                    c.execute("update sources set flags = flags || '{\"awaiting_model\": true}'::jsonb where id = %s", (res["source_id"],))
            summary[res["status"]] += 1
            summary["facts"] += res.get("facts", 0) + sum(a.get("facts", 0) for a in res.get("attachments", []))
            summary["passages"] += res.get("passages", 0)
            if res.get("masked"):
                summary["masked"] += 1
            if res.get("instructions"):
                summary["instructions"] += 1
            if item.meta.get("awaiting_model"):
                summary["awaiting_model"] += 1
            kinds[item.kind] += 1
        out = dict(summary)
        out["kinds"] = dict(kinds)
        db.run("update jobs set progress = %s, summary = %s where id = %s", (i + 1, db_json(out), job["id"]))
    from .memory import infer_event_teams
    with db.tx() as c:
        infer_event_teams(c)
    final = dict(summary)
    final["kinds"] = dict(kinds)
    final.update(_findings())
    return final


def _findings() -> dict:
    r = db.one("""select (select count(*) from entities where merged_into is null and kind = 'event') as events,
                         (select count(*) from entities where merged_into is null and kind in ('sponsor', 'vendor')) as organisations,
                         (select count(*) from entities where merged_into is null and kind = 'person') as people,
                         (select count(*) from facts where status = 'disputed') as disputed,
                         (select count(*) from reviews where status = 'open') as to_review""")
    return dict(r)


_event = threading.Event()


def wake():
    _event.set()


def work_once() -> bool:
    with db.tx() as c:
        job = c.execute("""select * from jobs where status in ('queued', 'waiting') and run_after <= now()
                           order by id limit 1 for update skip locked""").fetchone()
        if not job:
            return False
        c.execute("update jobs set status = 'running', attempts = attempts + 1 where id = %s", (job["id"],))
    try:
        if job["kind"] == "import":
            summary = run_import(job)
        else:
            summary = {}
        db.run("update jobs set status = 'done', summary = %s, finished_at = now() where id = %s", (db_json(summary), job["id"]))
    except llm.QuotaHit as e:
        db.run("update jobs set status = 'waiting', error = %s, run_after = now() + interval '15 minutes' where id = %s", (str(e), job["id"]))
    except Exception as e:
        traceback.print_exc()
        db.run("update jobs set status = 'failed', error = %s where id = %s", (f"{e.__class__.__name__}: {e}"[:500], job["id"]))
    return True


def embed_pending(batch=50) -> int:
    """Give passages a vector when a key exists. Only what the tier allows to leave is ever sent."""
    if not llm.available():
        return 0
    allowed = ["club", "team"] if llm.settings()["tier"] == "free" else ["club", "team", "core"]
    rows = db.all("""select pa.id, pa.text, pa.level from passages pa join sources s on s.id = pa.source_id
                     where pa.embedding is null and pa.is_current and s.status = 'active' and pa.level::text = any(%s)
                     order by pa.id limit %s""", (allowed, batch))
    if not rows:
        return 0
    try:
        vecs = llm.embed([r["text"] for r in rows], levels=[r["level"] for r in rows])
    except llm.ModelUnavailable:
        return 0
    with db.tx() as c:
        for r, vec in zip(rows, vecs):
            c.execute("update passages set embedding = %s::vector where id = %s", ("[" + ",".join(f"{x:.6f}" for x in vec) + "]", r["id"]))
    return len(rows)


def start_worker():
    def loop():
        while True:
            try:
                while work_once():
                    pass
                while embed_pending():
                    pass
            except Exception:
                traceback.print_exc()
            # Sleep until woken by new work. The long fallback lets a free database scale to zero while idle.
            _event.wait(int(os.environ.get("VERITAS_POLL_SECONDS", "1800")))
            _event.clear()
    threading.Thread(target=loop, daemon=True, name="veritas-worker").start()
