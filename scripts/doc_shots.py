"""Rebuild the demo club in a realistic state and capture every screen for docs/images.

    ./run.sh &                      # server on 127.0.0.1:8000
    .venv/bin/python scripts/doc_shots.py

Destroys and reloads the demo data in the running server's database.
"""
import json
import os
import sys
import time
from pathlib import Path

import httpx
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
import veritas.app  # noqa: E402,F401
from veritas import api, db  # noqa: E402
from simulate_bridge import mail_item  # noqa: E402

BASE = os.environ.get("BASE", "http://127.0.0.1:8000")
OUT = ROOT / "docs/images"
OUT.mkdir(parents=True, exist_ok=True)
TRANSCRIPT = """Speaker 1: Okay everyone, Circuit Sprint 2027 planning. Tanvi, venue status?
Speaker 2: Venue ka quotation aa gaya hai, Shree Sai Decorators ne ₹52,500 bola hai, truss lighting ke saath.
Speaker 1: Fine. Decided: we go with Shree Sai Decorators again for the venue.
Speaker 2: Main volunteers ki list 15 January tak bana dungi.
Speaker 1: Kabir will update the registration portal by 20 January.
Speaker 2: Aur sponsors ke liye, Priya Kalyani Components se baat karegi is hafte.
Speaker 1: Good. Next meeting on 24 January.
"""


def pid(name):
    return db.one("select id from people where name = %s", (name,))["id"]


def prepare():
    c = httpx.Client(base_url=BASE, follow_redirects=False, timeout=60)
    c.post("/setup/demo")
    for _ in range(60):
        if db.one("select status from jobs order by id desc limit 1")["status"] == "done":
            break
        time.sleep(0.5)
    token = db.one("select secret from connections where kind = 'club_mail'")["secret"]
    c.post("/hooks/apps-script", json={"items": [mail_item(ROOT / "demo/live/vendor-quote-2027.eml"),
                                                 mail_item(ROOT / "demo/live/stranger.eml")], "simulated": True},
           headers={"Authorization": f"Bearer {token}"})
    # A meeting transcript uploaded by the president, then speakers named
    c.post("/signin/demo", data={"person_id": pid("Rohan Deshmukh"), "next": "/"})
    c.post("/meetings/upload", files={"files": ("Sprint 2027 planning call transcript 2027-01-03.txt", TRANSCRIPT.encode())})
    time.sleep(2)
    sid = db.one("select id from sources where title like 'Sprint 2027 planning call%%'")["id"]
    c.post(f"/meetings/{sid}/speakers", data={"spk_Speaker 1": pid("Rohan Deshmukh"), "spk_Speaker 2": pid("Tanvi Joshi")})
    # Telegram simulator, as the treasurer
    c.cookies.clear()
    c.post("/signin/demo", data={"person_id": pid("Aditi Kulkarni"), "next": "/"})
    c.post("/connect/telegram/simulate", data={"text": "What was the venue cost for Circuit Sprint 2026?", "chat": "private"})
    c.post("/connect/telegram/simulate", data={"text": "/ask what was the venue cost for Circuit Sprint 2026?", "chat": "group"})
    c.post("/connect/telegram/simulate", data={"text": "Sai Decor confirmed 13 Feb setup at 7am", "chat": "private"})
    c.post("/questions", data={"q": "Which bank account do sponsors pay into?", "to": str(pid("Rohan Deshmukh"))})
    return sid


SHOTS = [
    # (file, person or None, path, options)
    ("signin", None, "/signin", {}),
    ("setup", None, "/setup?step=1", {"fresh": True}),
    ("home", "Rohan Deshmukh", "/", {}),
    ("answer-core", "Aditi Kulkarni", "/ask?q=What was the venue cost for Circuit Sprint 2026?", {}),
    ("answer-total", "Aditi Kulkarni", "/ask?q=What did last year's Circuit Sprint cost?", {}),
    ("answer-junior", "Sneha Pawar", "/ask?q=What was the venue cost for Circuit Sprint 2026?", {}),
    ("wiki-event-core", "Aditi Kulkarni", "/wiki/circuit-sprint-2026", {"full": True}),
    ("wiki-event-junior", "Sneha Pawar", "/wiki/circuit-sprint-2026", {"full": True}),
    ("wiki-sponsor", "Aditi Kulkarni", "/wiki/kalyani-components", {"full": True}),
    ("wiki-person", "Rohan Deshmukh", "/wiki/kabir-shah", {}),
    ("source-drawer", "Aditi Kulkarni", "/wiki/circuit-sprint-2026", {"drawer": True}),
    ("source-page", "Aditi Kulkarni", "/source/{bank}", {}),
    ("money", "Aditi Kulkarni", "/wiki/money", {}),
    ("timeline", "Rohan Deshmukh", "/timeline?season=2026", {}),
    ("map", "Rohan Deshmukh", "/map/circuit-sprint-2026", {}),
    ("review", "Rohan Deshmukh", "/review", {}),
    ("tasks", "Rohan Deshmukh", "/tasks", {}),
    ("meetings", "Rohan Deshmukh", "/meetings", {}),
    ("minutes", "Rohan Deshmukh", "/meetings/{meeting}", {"full": True}),
    ("sources", "Rohan Deshmukh", "/sources", {}),
    ("import-summary", "Rohan Deshmukh", "/import/1", {}),
    ("people", "Rohan Deshmukh", "/people", {}),
    ("view-as", "Rohan Deshmukh", "/wiki/circuit-sprint-2026", {"view_as": "Sneha Pawar"}),
    ("handover", "Aditi Kulkarni", "/handover/{treasurer}", {"full": True}),
    ("exit-interview", "Rohan Deshmukh", "/exit/{kabir}", {}),
    ("playbook", "Rohan Deshmukh", "/playbook/circuit-sprint-2027", {}),
    ("ideas", "Tanvi Joshi", "/ideas?q=robotics workshop for first years", {}),
    ("time-machine", "Aditi Kulkarni", "/time-machine?on=2025-12-15&slug=circuit-sprint-2026", {}),
    ("digest", "Tanvi Joshi", "/digest", {}),
    ("knows", "Sneha Pawar", "/knows?q=registration portal", {}),
    ("start", "Sneha Pawar", "/start", {}),
    ("settings", "Rohan Deshmukh", "/settings", {}),
    ("connect-google", "Rohan Deshmukh", "/connect/google", {}),
    ("connect-telegram", "Aditi Kulkarni", "/connect/telegram?chat=group#sim", {"scroll": "#sim"}),
    ("connect-ai", "Rohan Deshmukh", "/connect/ai", {}),
    ("not-found", "Sneha Pawar", "/wiki/money", {}),
    ("home-dark", "Aditi Kulkarni", "/", {"dark": True}),
    ("wiki-dark", "Aditi Kulkarni", "/wiki/shree-sai-decorators", {"dark": True}),
    ("phone-home", "Tanvi Joshi", "/", {"phone": True}),
    ("phone-answer", "Tanvi Joshi", "/ask?q=venue cost for Circuit Sprint 2026", {"phone": True}),
    ("phone-wiki", "Tanvi Joshi", "/wiki/circuit-sprint-2027", {"phone": True}),
]


def shoot(browser, subs):
    for name, who, path, opt in SHOTS:
        path = path.format(**subs)
        vp = {"width": 390, "height": 844} if opt.get("phone") else {"width": 1360, "height": 900}
        ctx = browser.new_context(viewport=vp, color_scheme="dark" if opt.get("dark") else "light", device_scale_factor=2 if opt.get("phone") else 1)
        if opt.get("dark"):
            ctx.add_cookies([{"name": "theme", "value": "dark", "url": BASE}])
        pg = ctx.new_page()
        if who:
            pg.goto(BASE + "/signin")
            pg.locator("form[action='/signin/demo']", has_text=who).first.locator("button").click()
            pg.wait_for_load_state()
        if opt.get("view_as"):
            pg.goto(BASE + "/people")
            pg.locator("tr", has_text=opt["view_as"]).locator("form[action='/view-as'] button").click()
        pg.goto(BASE + path)
        pg.wait_for_timeout(400)
        if opt.get("drawer"):
            pg.locator("sup.ref a").nth(8).click()
            pg.wait_for_selector(".drawer.open .passage.hit")
            pg.wait_for_timeout(400)
        if opt.get("scroll"):
            pg.locator(opt["scroll"]).scroll_into_view_if_needed()
        full = opt.get("full")
        if full:
            h = min(pg.evaluate("document.documentElement.scrollHeight"), 3200)
            pg.set_viewport_size({"width": vp["width"], "height": h})
        pg.screenshot(path=str(OUT / f"{name}.png"))
        print(name)
        ctx.close()


def extension_shots(browser):
    """The side panel and Gmail help, run in Chromium with the extension's own files."""
    token = api.new_token(pid("Aditi Kulkarni"), "panel", "docs")
    ctx = browser.new_context(viewport={"width": 400, "height": 760}, device_scale_factor=2)
    pg = ctx.new_page()
    pg.expose_function("veritasCall", lambda path, body: httpx.request("POST" if body else "GET", BASE + path, content=body or None,
                       headers={"Authorization": "Bearer " + token, "content-type": "application/json"}, timeout=30).text)
    stub = """
    window.chrome = { storage: { local: { get: async (d) => ({...d, url: 'https://resonance.example', token: 'x'}), set: async () => {} },
                                 session: { get: async () => ({}), remove: async () => {}, set: async () => {} }, onChanged: { addListener() {} } },
      permissions: { request: async () => true }, tabs: { query: async () => [{id: 1}] }, scripting: { executeScript: async () => [{result: ''}] },
      runtime: { sendMessage: (m, cb) => {
        const map = { me: ['/api/ext/me', null], ask: ['/api/ext/ask', {q: m.q, selection: m.selection}] };
        if (m.type === 'settings') return cb({ok: true, data: {url: 'https://resonance.example', token: 'x', gmail: true, suggest: false}});
        const [p, b] = map[m.type] || [];
        if (!p) return cb({ok: true, data: {}});
        veritasCall(p, b ? JSON.stringify(b) : '').then(t => cb({ok: true, data: JSON.parse(t)}));
      } } };"""
    ext = ROOT / "extension"
    pg.route("https://panel.local/**", lambda r: r.fulfill(path=str(ext / r.request.url.split("/")[-1]),
             content_type={"html": "text/html", "css": "text/css", "js": "application/javascript"}[r.request.url.rsplit(".", 1)[-1]]))
    pg.add_init_script(stub)
    pg.goto("https://panel.local/panel.html")
    pg.wait_for_selector("#main:not([hidden])")
    pg.fill("#q", "What did we pay Shree Sai Decorators for the venue in 2026?")
    pg.click("#ask button")
    pg.wait_for_selector(".value")
    pg.wait_for_timeout(300)
    pg.screenshot(path=str(OUT / "extension-panel.png"))
    print("extension-panel")
    ctx.close()


if __name__ == "__main__":
    meeting = prepare()
    subs = {"meeting": meeting, "treasurer": db.one("select id from posts where title = 'Treasurer'")["id"],
            "kabir": pid("Kabir Shah"), "bank": db.one("select id from sources where title like 'Club bank details%%'")["id"]}
    with sync_playwright() as p:
        b = p.chromium.launch()
        shoot(b, subs)
        extension_shots(b)
        b.close()
    os.system(f"{sys.executable} {ROOT / 'scripts/check_gmail.py'} > /dev/null && cp {ROOT}/var/shots/gmail-recall.png {ROOT}/var/shots/gmail-check.png {OUT}/")
    print(json.dumps(subs))
