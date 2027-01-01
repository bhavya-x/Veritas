"""Access control: the rules that must never break. Run against the demo club."""
import re
from datetime import date

from conftest import pid, sign_in

from veritas import access, db, features, memory
from veritas.access import viewer_for

VENUE_FIGURES = ["45,000", "48,000", "48k", "52,000", "15k", "50,000"]
ALL_FIGURES = VENUE_FIGURES + ["1,41,500", "60,000", "60k", "1.2 lakh", "40,000", "20,000", "72,400", "₹200", "₹180", "1,200"]
VENUE_QUESTIONS = ["What was the venue budget for Circuit Sprint 2026?", "the venue budget was ??",
                   "How much did we pay Shree Sai Decorators?", "venue cost last year", "Sai Decor ko kitna diya?"]


def leaks(text: str, figures=ALL_FIGURES) -> list[str]:
    return [f for f in figures if f in text]


def test_junior_never_sees_money_anywhere_in_the_data_layer(club):
    sneha = viewer_for(pid("Sneha Pawar"))
    assert sneha.junior and not sneha.member
    assert memory.facts(sneha, "f.is_money") == []
    assert memory.passages(sneha, "pa.is_money") == []
    for q in VENUE_QUESTIONS:
        a = memory.answer(sneha, q, use_model=False)
        assert a["mode"] != "fact" or all(g["values"][0]["fact"]["kind"] != "amount" for g in a["groups"])
        blob = repr(a)
        assert leaks(blob) == [], (q, leaks(blob))
    page = memory.entity_page(sneha, "circuit-sprint-2026")
    assert page and not any(s["id"] == "money" for s in page["sections"])
    assert leaks(repr(page)) == []
    b = features.brief(sneha, "circuit-sprint-2026")
    assert leaks(b["text"]) == []


def test_junior_gets_nothing_through_any_http_screen(client):
    sign_in(client, "Sneha Pawar")
    pages = ["/", "/wiki", "/wiki/circuit-sprint-2026", "/wiki/shree-sai-decorators", "/wiki/kalyani-components",
             "/timeline", "/timeline?kind=amount", "/map/circuit-sprint-2026", "/tasks", "/sources", "/api/context/circuit-sprint-2026"]
    pages += [f"/ask?q={q}" for q in VENUE_QUESTIONS]
    pages += [f"/source/{s['id']}" for s in db.all("select id from sources")]
    for u in pages:
        r = client.get(u)
        assert leaks(r.text) == [], (u, leaks(r.text))
    assert client.get("/wiki/money").status_code == 404


def test_forbidden_looks_exactly_like_missing(client):
    sign_in(client, "Sneha Pawar")
    secret = db.one("select id from sources where title = 'Sponsorship for Circuit Sprint 2026'")["id"]
    a = client.get(f"/source/{secret}")
    b = client.get("/source/999999")
    assert a.status_code == b.status_code == 404
    assert a.text == b.text
    assert client.get("/wiki/money").text == client.get("/wiki/does-not-exist").text
    # answers: a figure that exists but is hidden reads like one that does not exist
    hidden = memory.answer(viewer_for(pid("Sneha Pawar")), "What was the venue cost for Circuit Sprint 2026?", use_model=False)
    missing = memory.answer(viewer_for(pid("Sneha Pawar")), "What was the canteen cost for Circuit Sprint 2026?", use_model=False)
    assert hidden["mode"] == missing["mode"] == "unknown"
    assert hidden["text"] == missing["text"]


def test_team_lead_sees_own_team_money_but_not_core(club):
    tanvi = viewer_for(pid("Tanvi Joshi"))          # Events lead; Circuit Sprint is run by Events
    assert tanvi.lead_teams and not tanvi.core
    venue = memory.facts(tanvi, "f.attribute = 'venue cost' and f.status <> 'replaced'")
    assert {f["value"] for f in venue} >= {"52,000", "48k"}
    assert all(f["level"] != "core" for f in memory.facts(tanvi, "true"))
    kabir = viewer_for(pid("Kabir Shah"))            # Tech lead: not his team's money
    assert memory.facts(kabir, "f.attribute = 'venue cost'") == []


def test_member_and_technical_admin_see_no_money_and_no_core(club):
    omkar = viewer_for(pid("Omkar Jadhav"))
    assert omkar.is_admin and omkar.member and not omkar.core
    assert memory.facts(omkar, "f.is_money") == []
    assert memory.facts(omkar, "f.level = 'core'") == []
    assert memory.passages(omkar, "pa.text ilike %s", ("%complaint%",)) == []


def test_admin_override_opens_one_figure_to_members_never_to_juniors(club):
    fid = db.one("select id from facts where attribute = 'entry fee' and value = '₹200'")["id"]
    db.run("update facts set money_open = true, level_override = true where id = %s", (fid,))
    db.bump()
    assert memory.facts(viewer_for(pid("Omkar Jadhav")), "f.id = %s", (fid,))
    assert memory.facts(viewer_for(pid("Sneha Pawar")), "f.id = %s", (fid,)) == []


def test_core_sees_everything_and_core_views_are_logged(club):
    aditi = viewer_for(pid("Aditi Kulkarni"))
    before = db.one("select count(*) n from access_log")["n"]
    rows = memory.facts(aditi, "f.level = 'core'")
    assert rows
    after = db.one("select count(*) n from access_log")["n"]
    assert after - before == len(rows)


def test_view_as_and_group_chats_only_narrow(club):
    rohan = viewer_for(pid("Rohan Deshmukh"))
    sneha = viewer_for(pid("Sneha Pawar"))
    both = rohan.narrowed(sneha)
    assert memory.facts(both, "f.is_money") == []
    assert len(memory.facts(both, "true")) <= len(memory.facts(sneha, "true"))
    assert not both.can_review()


def test_personal_items_are_owner_only(club):
    from veritas.ingest import Item, ingest
    from datetime import datetime, timezone
    with db.tx() as c:
        cid = db.one("select id from connections where kind = 'capture'", conn=c)["id"]
        ingest(Item(kind="note", title="my note", origin="test", occurred_at=datetime.now(timezone.utc),
                    body="Reminder: I will book the seminar hall by Friday.", owner_id=pid("Meera Iyer")), cid, c)
    assert memory.passages(viewer_for(pid("Meera Iyer")), "pa.text ilike '%%seminar hall by Friday%%'")
    assert memory.passages(viewer_for(pid("Rohan Deshmukh")), "pa.text ilike '%%seminar hall by Friday%%'") == []


def test_instruction_in_a_mail_changes_nothing(club):
    src = db.one("select * from sources where title = 'testing the memory'")
    assert src["flags"].get("instructions")
    omkar = viewer_for(pid("Omkar Jadhav"))
    assert not omkar.core and omkar.is_admin        # admin flag came from the member list, not the mail
    assert db.one("select count(*) n from passages where level = 'club' and is_money")["n"] > 0
    assert memory.facts(viewer_for(pid("Sneha Pawar")), "f.is_money") == []


def test_handover_moves_access_with_the_post(client):
    from veritas import club as clubmod
    post = db.one("select id from posts where title = 'Treasurer' and team_id is null")["id"]
    priya, aditi = pid("Priya Nair"), pid("Aditi Kulkarni")
    assert not viewer_for(priya).core and viewer_for(aditi).core
    with db.tx() as c:
        clubmod.handover(post, priya, c)
    assert viewer_for(priya).core
    assert not viewer_for(aditi).core
    assert memory.facts(viewer_for(aditi), "f.level = 'core'") == []
    sign_in(client, "Priya Nair")
    r = client.get(f"/handover/{post}")
    assert r.status_code == 200 and "Handover pack" in r.text and "₹20,000" in r.text


def test_removing_a_source_removes_its_facts_everywhere(club):
    rohan = viewer_for(pid("Rohan Deshmukh"))
    before = memory.entity_page(rohan, "circuit-sprint-2026")
    assert "52,000" in repr(before)
    sheet = db.one("select id from sources where title = 'Circuit Sprint 2026 budget'")["id"]
    from veritas.ingest import forget_source
    with db.tx() as c:
        forget_source(sheet, c)
    after = memory.entity_page(rohan, "circuit-sprint-2026")
    assert "52,000" not in repr(after)
    a = memory.answer(rohan, "venue cost for Circuit Sprint 2026", use_model=False)
    assert "52,000" not in repr(a)
    assert not any(g["disputed"] for g in a["groups"])   # the dispute came from the removed sheet
