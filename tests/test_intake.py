"""Stage 2: automatic intake through the Apps Script bridge, quarantine, edits, repeated exports."""
from pathlib import Path

from conftest import ROOT, pid, sign_in

from veritas import db, jobs, memory
from veritas.access import viewer_for

import sys
sys.path.insert(0, str(ROOT / "scripts"))
from simulate_bridge import mail_item  # noqa: E402


def push(client, items, kind="club_mail"):
    token = db.one("select secret from connections where kind = %s", (kind,))["secret"]
    r = client.post("/hooks/apps-script", json={"items": items}, headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200, r.text
    return r.json()


def test_bridge_refuses_without_the_connection_secret(client):
    r = client.post("/hooks/apps-script", json={"items": []}, headers={"Authorization": "Bearer nope"})
    assert r.status_code == 401


def test_cc_on_a_vendor_quotation_reaches_the_event_page(client):
    res = push(client, [mail_item(ROOT / "demo/live/vendor-quote-2027.eml")])
    assert res["results"][0]["status"] == "filed"
    page = memory.entity_page(viewer_for(pid("Rohan Deshmukh")), "circuit-sprint-2027")
    money = next(s for s in page["sections"] if s["id"] == "money")
    cost = next(g for g in money["groups"] if g["label"] == "Venue cost")
    f = cost["values"][0]["fact"]
    assert f["value"] == "₹52,500" and f["attributed_to"] == "Shree Sai Decorators"
    assert page["refs"]      # with its source


def test_unknown_sender_waits_in_quarantine_and_orders_in_it_change_nothing(client):
    res = push(client, [mail_item(ROOT / "demo/live/stranger.eml")])
    assert res["results"][0]["status"] == "quarantined"
    s = db.one("select * from sources where title like 'URGENT%%'")
    assert s["status"] == "quarantined"
    assert db.one("select count(*) n from passages where source_id = %s", (s["id"],))["n"] == 0
    assert memory.facts(viewer_for(pid("Sneha Pawar")), "f.is_money") == []
    sign_in(client, "Rohan Deshmukh")
    assert "Unknown sender" in client.get("/review").text


def test_member_forwarding_a_vendor_mail_is_accepted_and_attributed_to_the_vendor(client):
    item = {"kind": "mail", "id": "fwd-1", "date": "2027-01-01T12:00:00+05:30",
            "from": "Tanvi Joshi <tanvi.joshi@students.example.edu>", "to": "resonance.club@example.org", "cc": "",
            "subject": "Fwd: Catering quote", "attachments": [],
            "body": "FYI\n\n---------- Forwarded message ---------\nFrom: Meal Box <orders@mealbox.example>\nDate: Thu, 31 Dec 2026 10:00:00 +0530\n\n"
                    "Catering quote for Circuit Sprint 2027: food at ₹210 per plate for 250 people.\n\nMeal Box Caterers"}
    res = push(client, [item])
    assert res["results"][0]["status"] == "filed"
    f = db.one("select * from facts where value = '₹210'")
    assert f and f["attributed_to"] and "Meal Box" in f["attributed_to"]


def test_a_member_can_ask_by_mail_and_a_junior_gets_no_figure(client):
    q = lambda who, mail: {"kind": "mail", "id": f"q-{who}", "date": "2027-01-01T12:00:00+05:30", "from": f"{who} <{mail}>",
                           "to": "resonance.club@example.org", "cc": "", "subject": "? What was the venue cost for Circuit Sprint 2026",
                           "body": "", "attachments": []}
    res = push(client, [q("Aditi Kulkarni", "aditi.kulkarni@students.example.edu")])
    assert res["replies"] and "52,000" in res["replies"][0]["body"] and "48k" in res["replies"][0]["body"]
    res = push(client, [q("Sneha Pawar", "sneha.pawar@students.example.edu")])
    body = res["replies"][0]["body"]
    assert not any(x in body for x in ("52,000", "48k", "48,000", "45,000"))
    res = push(client, [q("Someone", "someone@else.example")])
    assert res["replies"] == []


def sheet(rows):
    return {"kind": "sheet", "id": "sheet-1", "name": "Circuit Sprint 2027 budget", "modified": "2027-01-01T10:00:00Z",
            "owner": "Aditi Kulkarni", "ownerEmail": "aditi.kulkarni@students.example.edu", "sheets": [{"name": "Sheet1", "rows": rows}]}


def test_drive_sheet_edits_replace_old_figures_with_history(client):
    conn = db.one("select id from connections where kind = 'drive'")["id"]
    db.run("update connections set enabled = true where id = %s", (conn,))
    head = ["Item", "Vendor", "Estimate (₹)"]
    push(client, [sheet([head, ["Venue", "Shree Sai Decorators", "55,000"], ["Prizes", "", "35,000"]])], kind="drive")
    push(client, [sheet([head, ["Venue", "Shree Sai Decorators", "58,000"], ["Prizes", "", "35,000"]])], kind="drive")
    rows = db.all("select value, status, replaced_note from facts where attribute = 'venue budget' and subject_id = (select id from entities where slug = 'circuit-sprint-2027') order by id")
    live = [r["value"] for r in rows if r["status"] != "replaced"]
    old = [r["value"] for r in rows if r["status"] == "replaced"]
    assert "58,000" in live and "55,000" in old and "55,000" not in live


def test_the_same_whatsapp_export_twice_adds_nothing(client):
    path = ROOT / "demo/archive/chats/WhatsApp Chat with Sprint 2026 core.txt"
    before = db.one("select (select count(*) from passages) p, (select count(*) from facts) f")
    jid = jobs.create_import([(path.name, path.read_bytes())], pid("Rohan Deshmukh"))
    while jobs.work_once():
        pass
    after = db.one("select (select count(*) from passages) p, (select count(*) from facts) f")
    assert before == after
    summary = db.one("select summary from jobs where id = %s", (jid,))["summary"]
    assert summary.get("unchanged") == 1
    # a longer export of the same chat adds only the new message
    more = path.read_text() + "[20/02/26, 9:00:00 AM] Tanvi Joshi: Certificates courier se bhej diye\n"
    jobs.create_import([(path.name, more.encode())], pid("Rohan Deshmukh"))
    while jobs.work_once():
        pass
    assert db.one("select count(*) n from passages")["n"] == before["p"] + 1
