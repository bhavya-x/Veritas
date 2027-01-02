"""Turn files into Items. Each reader keeps who, when and where from."""
from __future__ import annotations

import csv
import email
import io
import json
import re
import zipfile
from datetime import datetime, timezone
from email import policy
from email.utils import getaddresses, parseaddr, parsedate_to_datetime
from pathlib import PurePosixPath

from .ingest import Item

IST = timezone.utc  # timestamps without zone are treated as given; display is local


def _dt(s: str | None) -> datetime:
    if not s:
        return datetime.now(timezone.utc)
    try:
        d = parsedate_to_datetime(s)
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return datetime.now(timezone.utc)


def _html_text(html: str) -> str:
    html = re.sub(r"(?is)<(script|style).*?</\1>", " ", html)
    html = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>|</li>", "\n", html)
    html = re.sub(r"<[^>]+>", " ", html)
    import html as h
    return re.sub(r"[ \t]+", " ", h.unescape(html)).strip()


def parse_email(data: bytes, origin="Club mail", live=False) -> Item:
    msg = email.message_from_bytes(data, policy=policy.default)
    name, addr = parseaddr(str(msg.get("From", "")))
    recipients = [a for _, a in getaddresses([str(msg.get("To", "")), str(msg.get("Cc", ""))]) if a]
    body_part = msg.get_body(preferencelist=("plain", "html"))
    body = ""
    if body_part is not None:
        body = body_part.get_content()
        if body_part.get_content_type() == "text/html":
            body = _html_text(body)
    attachments = []
    for part in msg.iter_attachments():
        fn = part.get_filename() or "attachment"
        payload = part.get_payload(decode=True) or b""
        attachments.extend(parse_file(fn, payload, origin=f"{origin} attachment", when=_dt(msg.get("Date"))))
    return Item(kind="email", title=str(msg.get("Subject", "(no subject)")), origin=origin, occurred_at=_dt(msg.get("Date")),
                body=body.strip(), external_id=str(msg.get("Message-ID", "")).strip() or None, author_name=name or addr,
                author_email=addr.lower() or None, recipients=recipients, attachments=attachments, live=live,
                meta={"from": str(msg.get("From", "")), "to": str(msg.get("To", "")), "cc": str(msg.get("Cc", ""))})


WA_IOS = re.compile(r"^\u200e?\[(\d{1,2})/(\d{1,2})/(\d{2,4}),\s(\d{1,2}):(\d{2})(?::(\d{2}))?\s?([AP]M)?\]\s([^:]+):\s(.*)$")
WA_ANDROID = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{2,4}),\s(\d{1,2}):(\d{2})\s?([ap]m|AM|PM)?\s-\s([^:]+):\s(.*)$")
WA_SKIP = re.compile(r"(?i)(end-to-end encrypted|<media omitted>|image omitted|sticker omitted|this message was deleted|created group|added you|joined using)")


def _wa_time(d, mo, y, h, mi, s, ampm) -> datetime:
    y = int(y)
    y = y + 2000 if y < 100 else y
    h = int(h)
    if ampm:
        ampm = ampm.lower()
        if ampm == "pm" and h != 12:
            h += 12
        if ampm == "am" and h == 12:
            h = 0
    return datetime(y, int(mo), int(d), h, int(mi), int(s or 0), tzinfo=timezone.utc)


def is_whatsapp(text: str) -> bool:
    lines = text.splitlines()[:20]
    return sum(bool(WA_IOS.match(l) or WA_ANDROID.match(l)) for l in lines) >= 2


def parse_whatsapp(text: str, filename: str) -> Item:
    chat = re.sub(r"(?i)^whatsapp chat (with|-)\s*|\.txt$", "", PurePosixPath(filename).name).strip() or "WhatsApp chat"
    messages = []
    for line in text.splitlines():
        m = WA_IOS.match(line)
        if m:
            d, mo, y, h, mi, s, ap, who, body = m.groups()
            messages.append({"at": _wa_time(d, mo, y, h, mi, s, ap), "speaker": who.strip(), "text": body})
            continue
        m = WA_ANDROID.match(line)
        if m:
            d, mo, y, h, mi, ap, who, body = m.groups()
            messages.append({"at": _wa_time(d, mo, y, h, mi, 0, ap), "speaker": who.strip(), "text": body})
            continue
        if messages and line.strip():
            messages[-1]["text"] += "\n" + line
    out = []
    for m in messages:
        if WA_SKIP.search(m["text"]):
            continue
        m["key"] = m["at"].isoformat()
        out.append(m)
    when = out[-1]["at"] if out else datetime.now(timezone.utc)
    return Item(kind="chat", title=f"WhatsApp: {chat}", origin=f"WhatsApp export: {chat}", occurred_at=when,
                messages=out, external_id=f"whatsapp:{chat.lower()}")


def parse_telegram_export(data: dict) -> Item:
    name = data.get("name", "Telegram group")
    messages = []
    for m in data.get("messages", []):
        if m.get("type") != "message":
            continue
        t = m.get("text")
        if isinstance(t, list):
            t = "".join(x if isinstance(x, str) else x.get("text", "") for x in t)
        if not t:
            continue
        at = datetime.fromisoformat(m["date"]).replace(tzinfo=timezone.utc)
        messages.append({"at": at, "speaker": m.get("from") or "", "text": t, "key": f"tg:{m.get('id')}"})
    when = messages[-1]["at"] if messages else datetime.now(timezone.utc)
    return Item(kind="chat", title=f"Telegram: {name}", origin=f"Telegram: {name}", occurred_at=when, messages=messages,
                external_id=f"telegram:{data.get('id', name)}")


MONEY_HEADER = re.compile(r"(?i)amount|cost|price|₹|\brs\b|inr|estimate|actual|paid|budget|total|expense|income|value")


def _fmt_number(v, fmt: str) -> str:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return "" if v is None else str(v).strip()
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    if "#,##,##" in fmt or "##,##," in fmt:
        s = str(abs(int(v)))
        head, tail = s[:-3], s[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        out = ",".join(parts + [tail]) if parts else tail
        return ("-" if v < 0 else "") + out
    if "#,##" in fmt:
        return f"{v:,}"
    return str(v)


def sheet_rows(rows: list[list[str]], title: str) -> list[dict]:
    """Each row becomes one passage: 'Item: Venue · Vendor: Sai · Amount (₹): 52,000'."""
    header_i = next((i for i, r in enumerate(rows) if sum(bool(str(c).strip()) for c in r) >= 2), None)
    if header_i is None:
        return []
    headers = [str(h).strip() or f"Column {j + 1}" for j, h in enumerate(rows[header_i])]
    out = []
    for i, r in enumerate(rows[header_i + 1:], start=header_i + 2):
        cells = [str(c).strip() for c in r]
        if not any(cells):
            continue
        pairs = [(headers[j] if j < len(headers) else f"Column {j + 1}", c) for j, c in enumerate(cells) if c]
        text = " · ".join(f"{h}: {c}" for h, c in pairs)
        out.append({"text": text, "speaker": None, "key": f"row{i}:{text}", "row": i, "cells": pairs,
                    "money_columns": [h for h, _ in pairs if MONEY_HEADER.search(h)]})
    return out


def parse_sheet(filename: str, data: bytes, when: datetime | None = None) -> list[Item]:
    name = clean_title(PurePosixPath(filename).stem)
    items = []
    if filename.lower().endswith(".csv"):
        rows = list(csv.reader(io.StringIO(data.decode("utf-8-sig", "replace"))))
        items.append(("", rows))
    else:
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True)
        for ws in wb.worksheets:
            rows = [[_fmt_number(c.value, c.number_format or "") for c in row] for row in ws.iter_rows()]
            items.append((ws.title if len(wb.worksheets) > 1 else "", rows))
    out = []
    for sheet, rows in items:
        title = f"{name} — {sheet}" if sheet else name
        msgs = sheet_rows(rows, title)
        out.append(Item(kind="sheet", title=title, origin="Spreadsheet", occurred_at=when or datetime.now(timezone.utc),
                        messages=[{**m, "at": when} for m in msgs], external_id=f"sheet:{title.lower()}",
                        meta={"rows": len(msgs)}))
    return out


def parse_ics(text: str) -> list[Item]:
    text = re.sub(r"\r?\n[ \t]", "", text)
    out = []
    for block in re.findall(r"BEGIN:VEVENT(.*?)END:VEVENT", text, re.S):
        f = {}
        for line in block.strip().splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                key = k.split(";")[0].upper()
                f.setdefault(key, []).append(v.strip())

        def when(k):
            v = (f.get(k) or [""])[0]
            try:
                if "T" in v:
                    return datetime.strptime(v.rstrip("Z")[:15], "%Y%m%dT%H%M%S").replace(tzinfo=timezone.utc)
                return datetime.strptime(v[:8], "%Y%m%d").replace(tzinfo=timezone.utc)
            except ValueError:
                return None
        start, end = when("DTSTART"), when("DTEND")
        summary = (f.get("SUMMARY") or ["Calendar event"])[0].replace("\\,", ",")
        loc = (f.get("LOCATION") or [""])[0].replace("\\,", ",")
        attendees = [re.sub(r"(?i)^mailto:", "", a) for a in f.get("ATTENDEE", [])]
        desc = (f.get("DESCRIPTION") or [""])[0].replace("\\n", "\n").replace("\\,", ",")
        if start is None:
            continue
        span = f"{start.day} {start.strftime('%B %Y')}"
        if end:
            from datetime import timedelta
            last = end if "T" in (f.get("DTEND") or [""])[0] else end - timedelta(days=1)   # all-day DTEND is exclusive
            if last.date() > start.date() and last.month == start.month:
                span = f"{start.day}-{last.day} {start.strftime('%B %Y')}"
        body = f"{summary} is on {span}" + (f" at {loc}" if loc else "") + "."
        if attendees:
            body += "\nAttendees: " + ", ".join(attendees)
        if desc:
            body += "\n\n" + desc
        out.append(Item(kind="calendar", title=summary, origin="Google Calendar", occurred_at=start, body=body,
                        external_id=f"ics:{(f.get('UID') or [summary + str(start)])[0]}",
                        meta={"start": start.isoformat(), "end": end.isoformat() if end else None, "location": loc, "attendees": attendees}))
    return out


SPEAKER_LINE = re.compile(r"^(?:\[?\d{1,2}:\d{2}(?::\d{2})?\]?\s*)?([A-Z][\w.' ]{1,40}?):\s+(.+)$")


LABELS = {"author", "date", "subject", "note", "notes", "lesson", "lessons", "what worked", "action", "actions", "venue", "time",
          "agenda", "attendees", "summary", "status", "to", "from", "cc", "re", "item", "total", "decision", "decisions", "todo"}


def looks_like_transcript(text: str, filename: str) -> bool:
    lines = [l for l in text.splitlines() if l.strip()]
    if not lines or re.match(r"\s*#\s", text):
        return False
    speakers = []
    for l in lines:
        m = SPEAKER_LINE.match(l.strip())
        if m and m.group(1).strip().lower() not in LABELS and all(w[:1].isupper() or w.isdigit() for w in m.group(1).split()):
            speakers.append(m.group(1).strip())
    hinted = any(w in filename.lower() for w in ("transcript", "minutes", "meeting", "call"))
    return len(speakers) >= 3 and len(set(speakers)) >= 2 and (len(speakers) / len(lines) >= 0.6 or hinted)


def parse_transcript(text: str, filename: str, when: datetime) -> Item:
    msgs = []
    for i, line in enumerate(text.splitlines()):
        m = SPEAKER_LINE.match(line.strip())
        if m:
            msgs.append({"speaker": m.group(1).strip(), "text": m.group(2).strip(), "at": when, "key": f"l{i}"})
        elif msgs and line.strip() and not line.strip().startswith("#"):
            msgs[-1]["text"] += " " + line.strip()
    name = clean_title(PurePosixPath(filename).stem)
    return Item(kind="transcript", title=name, origin="Meeting transcript", occurred_at=when, messages=msgs,
                external_id=f"transcript:{name.lower()}", meta={"speakers": sorted({m['speaker'] for m in msgs})})


def clean_title(stem: str) -> str:
    return re.sub(r"[\s_-]*\b20\d{2}[-_.]\d{2}[-_.]\d{2}\b[\s_-]*", " ", stem).strip(" -_") or stem


def _date_in_name(name: str) -> datetime | None:
    m = re.search(r"(20\d{2})[-_.](\d{2})[-_.](\d{2})", name)
    if m:
        try:
            return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)), 10, tzinfo=timezone.utc)
        except ValueError:
            return None
    return None


IMAGE = (".jpg", ".jpeg", ".png", ".webp", ".heic")
AUDIO = (".m4a", ".mp3", ".ogg", ".opus", ".wav", ".aac", ".webm")
MIME = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp", ".heic": "image/heic",
        ".m4a": "audio/mp4", ".mp3": "audio/mp3", ".ogg": "audio/ogg", ".opus": "audio/ogg", ".wav": "audio/wav",
        ".aac": "audio/aac", ".webm": "audio/webm"}


def parse_file(filename: str, data: bytes, origin="Bulk import", when: datetime | None = None) -> list[Item]:
    low = filename.lower()
    base = PurePosixPath(filename).name
    if base.startswith((".", "__MACOSX")) or "/__MACOSX/" in filename:
        return []
    when = when or _date_in_name(base)
    if low.endswith(".zip"):
        out = []
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            for info in z.infolist():
                if info.is_dir() or info.file_size > 30 * 1024 * 1024:
                    continue
                out.extend(parse_file(info.filename, z.read(info), origin=origin))
        return out
    if low.endswith(".eml"):
        return [parse_email(data, origin="Club mail (archive)" if origin == "Bulk import" else origin)]
    if low.endswith((".csv", ".xlsx", ".xlsm")):
        return parse_sheet(base, data, when)
    if low.endswith(".ics"):
        return parse_ics(data.decode("utf-8", "replace"))
    if low.endswith(".json"):
        try:
            obj = json.loads(data)
        except ValueError:
            return []
        if isinstance(obj, dict) and "messages" in obj:
            return [parse_telegram_export(obj)]
        return []
    if low.endswith(IMAGE) or low.endswith(AUDIO):
        ext = "." + low.rsplit(".", 1)[-1]
        kind = "image" if low.endswith(IMAGE) else "audio"
        return [Item(kind=kind, title=base, origin=origin, occurred_at=when or datetime.now(timezone.utc), body="",
                     external_id=f"{kind}:{base.lower()}", blob=data, mime=MIME.get(ext))]
    text = None
    if low.endswith(".docx"):
        import docx
        d = docx.Document(io.BytesIO(data))
        parts = [p.text for p in d.paragraphs]
        for t in d.tables:
            for r in t.rows:
                parts.append(" · ".join(c.text.strip() for c in r.cells))
        text = "\n\n".join(p for p in parts if p.strip())
    elif low.endswith(".pdf"):
        from pypdf import PdfReader
        r = PdfReader(io.BytesIO(data))
        text = "\n\n".join((p.extract_text() or "") for p in r.pages[:60])
    elif low.endswith((".txt", ".md", ".vtt", ".srt", ".text")):
        text = data.decode("utf-8-sig", "replace")
    if text is None:
        return []
    if low.endswith(".txt") and is_whatsapp(text):
        return [parse_whatsapp(text, base)]
    if looks_like_transcript(text, base):
        return [parse_transcript(text, base, when or datetime.now(timezone.utc))]
    title = clean_title(PurePosixPath(filename).stem)
    m = re.match(r"#\s+(.+)", text.strip())
    if m:
        title = m.group(1).strip()
    author = None
    am = re.search(r"(?im)^(?:author|by|written by)\s*:\s*(.+)$", text)
    if am:
        author = am.group(1).strip()
    dm = re.search(r"(?im)^date\s*:\s*(\d{4}-\d{2}-\d{2})", text)
    if dm:
        when = datetime.fromisoformat(dm.group(1)).replace(tzinfo=timezone.utc)
    return [Item(kind="file", title=title, origin=origin, occurred_at=when or datetime.now(timezone.utc), body=text.strip(),
                 external_id=f"file:{filename.lower()}", author_name=author)]
