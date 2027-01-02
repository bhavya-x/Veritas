"""Screenshots of the main screens as a given demo member. Usage: shots.py NAME [paths...]"""
import sys
from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:8000"
who = sys.argv[1] if len(sys.argv) > 1 else "Rohan Deshmukh"
paths = sys.argv[2:] or ["/", "/wiki/circuit-sprint-2026"]
out = "var/shots"
import os; os.makedirs(out, exist_ok=True)
with sync_playwright() as p:
    b = p.chromium.launch()
    for width, tag in ((1400, "desk"), (390, "phone")):
        ctx = b.new_context(viewport={"width": width, "height": 900}, device_scale_factor=1,
                            color_scheme=os.environ.get("SCHEME", "light"))
        pg = ctx.new_page()
        pg.goto(BASE + "/signin")
        pg.locator("form[action='/signin/demo']", has_text=who).locator("button").click()
        for path in paths:
            pg.goto(BASE + path)
            pg.wait_for_timeout(300)
            name = f"{out}/{tag}-{who.split()[0].lower()}-{path.strip('/').replace('/', '_').replace('?', '_') or 'home'}.png"
            pg.screenshot(path=name, full_page=tag == "desk")
            print(name)
        ctx.close()
    b.close()
