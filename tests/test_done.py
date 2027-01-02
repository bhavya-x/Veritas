"""The ten "done means these work" scenarios, end to end where a machine can check them."""
import io
import zipfile

from conftest import ROOT, pid, sign_in
from test_intake import push
from test_panel import tok

import sys
sys.path.insert(0, str(ROOT / "scripts"))
from simulate_bridge import mail_item  # noqa: E402

from veritas import db, memory  # noqa: E402
from veritas.access import viewer_for  # noqa: E402

VENUE = ("52,000", "48k", "48,000", "45,000")


def test_1_cc_quotation_appears_on_the_event_page_with_its_source(client):
    push(client, [mail_item(ROOT / "demo/live/vendor-quote-2027.eml")])
    sign_in(client, "Rohan Deshmukh")
    html = client.get("/wiki/circuit-sprint-2027").text
    assert "₹52,500" in html and "Quotation - Circuit Sprint 2027 venue setup" in html


def test_3_junior_cannot_get_the_figure_anywhere(client):
    q = "What was the venue budget for Circuit Sprint 2026?"
    sign_in(client, "Sneha Pawar")
    seen = [client.get("/ask", params={"q": q}).text, client.get("/wiki/circuit-sprint-2026").text,
            client.get("/api/context/circuit-sprint-2026").text]
    h = tok("Sneha Pawar")
    seen += [client.post("/api/ext/ask", json={"q": q}, headers=h).text,
             client.post("/api/ext/recall", json={"text": "the venue budget for Circuit Sprint 2026 was ??"}, headers=h).text]
    client.post("/connect/telegram/simulate", data={"text": q, "chat": "private"})
    seen.append(db.one("select text from outbox where chat_id = %s order by id desc limit 1", (f"sim-{pid('Sneha Pawar')}",))["text"])
    seen.append(str(push(client, [{"kind": "mail", "id": "q-sneha", "date": "2027-01-02T10:00:00+05:30", "from": "Sneha <sneha.pawar@students.example.edu>",
                                   "to": "resonance.club@example.org", "cc": "", "subject": "? " + q, "body": "", "attachments": []}])["replies"]))
    from test_mcp_telegram import oauth_token, rpc
    t = oauth_token(client, "Sneha Pawar")
    seen.append(str(rpc(client, t, "tools/call", {"name": "ask", "arguments": {"question": q}})))
    for text in seen:
        assert not any(f in text for f in VENUE), text[:300]


def test_4_two_venue_costs_are_both_shown_and_flagged(club):
    a = memory.answer(viewer_for(pid("Aditi Kulkarni")), "What was the venue cost for Circuit Sprint 2026?", use_model=False)
    g = a["groups"][0]
    assert g["disputed"] and {"52,000", "48k"} <= {x["fact"]["value"] for x in g["values"]}
    assert db.one("select 1 from reviews where kind = 'conflict' and status = 'open' and reason like '%%venue cost%%'")


def test_10_a_newcomer_finds_last_years_cost_from_the_home_page(client):
    sign_in(client, "Aditi Kulkarni")
    home = client.get("/").text
    assert "last year&#39;s Circuit Sprint cost" in home or "last year's Circuit Sprint cost" in home
    ans = client.get("/ask", params={"q": "What did last year's Circuit Sprint cost?"}).text
    assert "1,41,500" in ans
    sign_in(client, "Sneha Pawar")
    ans = client.get("/ask", params={"q": "What did last year's Circuit Sprint cost?"}).text
    assert "1,41,500" not in ans and "Ask the committee" in ans


def test_export_has_the_wiki_as_markdown_and_is_core_only(client):
    sign_in(client, "Aditi Kulkarni")
    r = client.get("/export.zip")
    z = zipfile.ZipFile(io.BytesIO(r.content))
    names = z.namelist()
    assert "wiki/event/circuit-sprint-2026.md" in names and "facts.csv" in names
    assert "1,41,500" in z.read("wiki/event/circuit-sprint-2026.md").decode()
    sign_in(client, "Omkar Jadhav")          # technical admin, not core
    assert client.get("/export.zip").status_code == 404
