"""The demo club: Resonance, a college electronics club, with a year of realistic material."""
from __future__ import annotations

import io
import zipfile
from datetime import date
from pathlib import Path

from . import db
from .club import add_person, assign, create_club, parse_member_list, term_start

ROOT = Path(__file__).resolve().parent.parent / "demo"
LAST = date(2025, 7, 1)
LAST_END = date(2026, 6, 30)

# Last year's posts, so handovers, "how last year went" and time travel have history.
LAST_YEAR = [
    ("Ishaan Verma", "President", None), ("Nikhil Rao", "Treasurer", None), ("Meera Iyer", "General Secretary", None),
    ("Rohan Deshmukh", "Events Lead", "Events"), ("Kabir Shah", "Tech Lead", "Tech"), ("Arjun Patil", "Design Lead", "Design"),
    ("Tanvi Joshi", "Events Member", "Events"), ("Priya Nair", "Outreach Member", "Outreach"), ("Aditi Kulkarni", "Tech Member", "Tech"),
]


def budget_xlsx() -> bytes:
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Expenses"
    ws.append(["Item", "Vendor", "Amount (₹)", "Paid by", "Status"])
    rows = [("Venue & stage", "Shree Sai Decorators", 52000, "Club account", "Paid"),
            ("Food (250 plates)", "Annapurna Caterers", 45000, "Club account", "Paid"),
            ("Printing (banners, posters)", "Print Point", 8500, "Arjun (reimbursed)", "Paid"),
            ("Prizes", "—", 30000, "Club account", "Paid"),
            ("Sound & lights", "Shree Sai Decorators", 6000, "Club account", "Paid"),
            ("Total", "", 141500, "", "")]
    for r in rows:
        ws.append(list(r))
    for row in ws.iter_rows(min_row=2, min_col=3, max_col=3):
        for c in row:
            c.number_format = "#,##,##0"
    return _save(wb)


def _save(wb) -> bytes:
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def archive_zip() -> bytes:
    """Everything a club would have lying around, as one zip."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted((ROOT / "archive").rglob("*")):
            if p.is_file():
                z.write(p, p.relative_to(ROOT / "archive").as_posix())
        z.writestr("drive/Circuit Sprint 2026 budget 2026-02-20.xlsx", budget_xlsx())
    return buf.getvalue()


def load(conn) -> None:
    db.wipe(conn)
    create_club("Resonance — the Electronics & Telecommunication club", "Resonance", "resonance.club@example.org", conn, demo=True)
    db.run("update club set setup_step = 9 where id = 1", conn=conn)
    people = {}
    for m in parse_member_list((ROOT / "members.txt").read_text()):
        pid = add_person(m["name"], m["email"], conn, nicknames=m["nicknames"], is_admin=m["name"] == "Omkar Jadhav")
        people[m["name"]] = pid
        if m["post"] != "Alumni":
            assign(pid, m["post"], conn, team=m["team"], starts_on=term_start())
    for name, title, team in LAST_YEAR:
        assign(people[name], title, conn, team=team, starts_on=LAST, ends_on=LAST_END)
    for name in ("Nikhil Rao", "Ishaan Verma"):
        assign(people[name], "Alumni", conn, starts_on=term_start())
    # Demo connections are labelled simulated on every screen until real credentials are added.
    db.run("""update connections set simulated = true, enabled = true, status = 'simulated', last_sync_at = now()
              where kind in ('club_mail', 'drive', 'calendar', 'telegram', 'meetings')""", conn=conn)
    db.run("update connections set default_team_id = (select id from teams where name = 'Events') where kind = 'whatsapp'", conn=conn)
