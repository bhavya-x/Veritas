"""Stage 3: the browser panel API, `??` recall and the pre-send check."""
from conftest import pid

from veritas import api


def tok(name):
    return {"Authorization": "Bearer " + api.new_token(pid(name), "panel", "test")}


def test_recall_offers_the_figure_with_its_source(client):
    r = client.post("/api/ext/recall", json={"text": "Hi Ganesh,\n\nFor Circuit Sprint 2026 the venue budget was ??", "subject": ""},
                    headers=tok("Aditi Kulkarni")).json()
    assert r["found"]
    values = [o["insert"] for o in r["options"]]
    assert "52,000" in values and "48k" in values            # disputed: both offered
    assert all(o["url"] and o["source"] and o["date"] for o in r["options"])


def test_recall_uses_the_subject_line_for_the_event(client):
    r = client.post("/api/ext/recall", json={"text": "Dear Sir,\nas discussed, the venue cost was ??", "subject": "Circuit Sprint 2027 setup"},
                    headers=tok("Rohan Deshmukh")).json()
    assert r["options"][0]["insert"] in ("₹52,500", "₹50,000") or any(o["subject"] == "Circuit Sprint 2027" for o in r["options"])


def test_junior_recall_and_panel_give_nothing(client):
    h = tok("Sneha Pawar")
    r = client.post("/api/ext/recall", json={"text": "the venue budget for Circuit Sprint 2026 was ??"}, headers=h).json()
    assert not r["found"] and r["options"] == []
    a = client.post("/api/ext/ask", json={"q": "venue budget Circuit Sprint 2026"}, headers=h).json()
    assert not any(x in str(a) for x in ("52,000", "48k", "45,000", "48,000"))
    c = client.get("/api/ext/context?topic=Circuit Sprint 2026", headers=h).json()
    assert not any(x in c.get("text", "") for x in ("52,000", "48k", "1,41,500"))


def test_pre_send_check_flags_a_wrong_figure_and_a_restricted_recipient(client):
    body = "Hi all,\n\nReminder: for Circuit Sprint 2026 the venue cost was ₹45,000 and the total spend was ₹1,41,500.\n"
    r = client.post("/api/ext/check", json={"body": body, "subject": "Circuit Sprint 2026 accounts",
                                            "recipients": ["sneha.pawar@students.example.edu", "ganesh@shreesaidecor.example"]},
                    headers=tok("Aditi Kulkarni")).json()
    kinds = {w["kind"] for w in r["warnings"]}
    text = " ".join(w["message"] for w in r["warnings"])
    assert "disagrees" in kinds and "45,000" in text
    assert "restricted" in kinds and "Sneha Pawar" in text and "outside the club" in text


def test_pre_send_check_is_quiet_when_all_is_well(client):
    r = client.post("/api/ext/check", json={"body": "See you at the planning meeting.", "recipients": ["tanvi.joshi@students.example.edu"]},
                    headers=tok("Rohan Deshmukh")).json()
    assert r["ok"] and r["warnings"] == []


def test_panel_needs_a_valid_token(client):
    assert client.get("/api/ext/me", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert client.get("/api/ext/me", headers=tok("Tanvi Joshi")).json()["name"] == "Tanvi Joshi"
