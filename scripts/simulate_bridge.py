"""Send mail files to Veritas exactly as the Apps Script bridge would, marked as simulated.

    .venv/bin/python scripts/simulate_bridge.py demo/live/vendor-quote-2027.eml [--url http://127.0.0.1:8000]
"""
import argparse
import base64
import email
import json
import sys
from email import policy
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from veritas import db  # noqa: E402


def mail_item(path: Path) -> dict:
    msg = email.message_from_bytes(path.read_bytes(), policy=policy.default)
    body = msg.get_body(preferencelist=("plain",))
    atts = [{"name": p.get_filename(), "type": p.get_content_type(), "base64": base64.b64encode(p.get_payload(decode=True) or b"").decode()}
            for p in msg.iter_attachments()]
    d = email.utils.parsedate_to_datetime(msg["Date"]) if msg["Date"] else None
    return {"kind": "mail", "id": (msg["Message-ID"] or path.name).strip("<>"), "threadId": path.stem, "date": d.isoformat() if d else None,
            "from": str(msg["From"]), "to": str(msg["To"] or ""), "cc": str(msg["Cc"] or ""), "subject": str(msg["Subject"] or ""),
            "body": body.get_content() if body else "", "attachments": atts}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="+")
    ap.add_argument("--url", default="http://127.0.0.1:8000")
    a = ap.parse_args()
    token = db.one("select secret from connections where kind = 'club_mail'")["secret"]
    items = [mail_item(Path(f)) for f in a.files]
    r = httpx.post(a.url + "/hooks/apps-script", json={"items": items, "simulated": True},
                   headers={"Authorization": f"Bearer {token}"}, timeout=60)
    print(r.status_code, json.dumps(r.json(), indent=1)[:2000])
