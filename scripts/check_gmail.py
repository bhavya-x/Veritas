"""Run the extension's Gmail script on a mock compose window in Chromium, against a running server.

    .venv/bin/python scripts/check_gmail.py [--person "Aditi Kulkarni"]
Checks: typing ?? offers the figure with its source and inserts it on click; Send is held with warnings.
"""
import argparse
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import veritas.app  # noqa: E402,F401
from veritas import api, db  # noqa: E402

MOCK = """<!doctype html><html><body style="font:14px Arial;padding:30px;background:#f5f5f5">
<div role="dialog" style="background:#fff;width:640px;padding:12px;border:1px solid #ccc">
 <div>To: <span email="ganesh@shreesaidecor.example">Ganesh Kale</span> <span email="sneha.pawar@students.example.edu">Sneha Pawar</span></div>
 <input name="subjectbox" value="Circuit Sprint 2026 accounts" style="width:100%;margin:8px 0">
 <div><div g_editable="true" contenteditable="true" role="textbox" style="min-height:120px;border:1px solid #eee;padding:8px"></div></div>
 <div role="button" data-tooltip="Send ‪(Ctrl-Enter)‬" id="send" style="display:inline-block;background:#0b57d0;color:#fff;padding:8px 18px;border-radius:16px;margin-top:8px">Send</div>
 <div id="sent" style="margin-top:8px"></div>
</div>
<script>document.getElementById('send').addEventListener('click', () => document.getElementById('sent').textContent = 'SENT');</script>
</body></html>"""

STUB = """
window.chrome = { runtime: { sendMessage: (msg, cb) => {
  const path = {recall: '/api/ext/recall', check: '/api/ext/check', ask: '/api/ext/ask'}[msg.type];
  if (msg.type === 'settings') return cb({ok: true, data: {suggest: false}});
  if (!path) return cb({ok: true});
  // In the real extension the background worker makes this call; here Python stands in for it.
  veritasCall(path, JSON.stringify(msg.type === 'recall' ? {text: msg.text, subject: msg.subject} : {body: msg.body, subject: msg.subject, recipients: msg.recipients}))
    .then(d => cb({ok: true, data: JSON.parse(d)}), e => cb({ok: false, error: String(e)}));
}}};
"""

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8000")
    ap.add_argument("--person", default="Aditi Kulkarni")
    a = ap.parse_args()
    person = db.one("select id from people where name = %s", (a.person,))["id"]
    token = api.new_token(person, "panel", "gmail check")
    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page(viewport={"width": 900, "height": 700})
        import httpx, json as _j
        pg.expose_function("veritasCall", lambda path, body: httpx.post(a.url + path, content=body, headers={
            "Authorization": "Bearer " + token, "content-type": "application/json"}, timeout=30).text)
        pg.route("https://mail.google.com/mock", lambda r: r.fulfill(body=MOCK, content_type="text/html"))
        pg.goto("https://mail.google.com/mock")
        pg.add_script_tag(content=f"const BASE = {a.url!r}; const TOKEN = {token!r};" + STUB)
        pg.add_style_tag(path=str(ROOT / "extension/gmail.css"))
        pg.add_script_tag(path=str(ROOT / "extension/gmail.js"))
        body = pg.locator('[g_editable="true"]')
        body.click()
        pg.keyboard.type("Hi Ganesh, for Circuit Sprint 2026 the venue budget was ??")
        pg.wait_for_selector(".veritas-pop .vp-opt", timeout=8000)
        options = pg.locator(".veritas-pop .vp-v").all_inner_texts()
        print("?? offered:", options)
        pg.screenshot(path=str(ROOT / "var/shots/gmail-recall.png"))
        pg.locator(".veritas-pop .vp-opt").first.dispatch_event("mousedown")
        print("after insert:", body.inner_text())
        pg.keyboard.type(". Total spend ₹1,41,500 and venue ₹45,000 as per the first quote.")
        pg.click("#send")
        pg.wait_for_selector(".veritas-check", timeout=8000)
        print("held before send:", pg.locator(".veritas-check .vc-w").all_inner_texts())
        print("sent yet?", repr(pg.locator("#sent").inner_text()))
        pg.screenshot(path=str(ROOT / "var/shots/gmail-check.png"))
        pg.click(".vc-send")
        pg.wait_for_timeout(300)
        print("after Send anyway:", repr(pg.locator("#sent").inner_text()))
        b.close()
