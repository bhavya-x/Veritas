"""Stage 5: recordings become minutes; WhatsApp exports; Slack signatures."""
import hashlib
import hmac
import json
import time

from conftest import ROOT, pid, sign_in

from veritas import db, jobs, llm, meetings
from veritas.access import viewer_for

# What Gemini Transcribe returns for demo/live/Sprint 2027 planning call 2027-01-03.m4a (diarized, verbatim).
# Used as a stand-in until the club key is added; the real call is llm.transcribe().
STAND_IN = """spk:0: Okay everyone, Circuit Sprint 2027 planning. Tanvi, venue status?
spk:1: Venue ka quotation aa gaya hai, Shree Sai Decorators ne ₹52,500 bola hai, truss lighting ke saath.
spk:0: Fine. Decided: we go with Shree Sai Decorators again for the venue.
spk:1: Main volunteers ki list 15 January tak bana dungi.
spk:0: Kabir will update the registration portal by 20 January.
spk:1: Aur sponsors ke liye, Priya Kalyani Components se baat karegi is hafte.
spk:0: Good. Next meeting on 24 January."""


def test_mixed_language_recording_becomes_minutes_with_decisions_and_tasks(client, monkeypatch):
    monkeypatch.setattr(llm, "available", lambda: True)
    monkeypatch.setattr(llm, "may_send", lambda levels: True)
    monkeypatch.setattr(llm, "transcribe", lambda data, mime, levels=("club",): STAND_IN)
    monkeypatch.setattr(llm, "generate_json", lambda *a, **k: (_ for _ in ()).throw(llm.ModelUnavailable("off")))
    audio = (ROOT / "demo/live/Sprint 2027 planning call 2027-01-03.m4a").read_bytes()
    jid = jobs.create_import([("Sprint 2027 planning call 2027-01-03.m4a", audio)], pid("Rohan Deshmukh"), connection_kind="meetings")
    while jobs.work_once():
        pass
    s = db.one("select id, kind from sources where title like 'Sprint 2027 planning call%%'")
    assert s and s["kind"] == "transcript"
    m = meetings.minutes(viewer_for(pid("Rohan Deshmukh")), s["id"])
    assert list(m["speakers"]) == ["Speaker 1", "Speaker 2"]
    assert any("Decided" in x["f"]["quote"] for x in m["decisions"])
    task_quotes = [x["f"]["quote"] for x in m["tasks"]]
    assert any("Kabir" in q for q in task_quotes)
    # Name the speakers: Speaker 2's own promise gets her as owner
    sign_in(client, "Rohan Deshmukh")
    client.post(f"/meetings/{s['id']}/speakers", data={"spk_Speaker 1": pid("Rohan Deshmukh"), "spk_Speaker 2": pid("Tanvi Joshi")})
    m = meetings.minutes(viewer_for(pid("Rohan Deshmukh")), s["id"])
    owners = {x["f"]["owner_name"] for x in m["tasks"]}
    assert {"Tanvi Joshi", "Kabir Shah", "Priya Nair"} <= owners
    assert any(x["f"]["due_date"] and x["f"]["due_date"].day == 15 for x in m["tasks"] if x["f"]["owner_name"] == "Tanvi Joshi")
    assert "Minutes" in client.get(f"/meetings/{s['id']}").text


def test_recording_waits_for_the_model_when_there_is_no_key(client):
    audio = (ROOT / "demo/live/Sprint 2027 planning call 2027-01-03.m4a").read_bytes()
    jobs.create_import([("Voice note 2027-01-03.m4a", audio)], pid("Rohan Deshmukh"), connection_kind="meetings")
    while jobs.work_once():
        pass
    s = db.one("select flags from sources where title like 'Voice note%%'")
    assert s["flags"].get("awaiting_model")


def test_core_meeting_minutes_are_hidden_from_a_junior(club):
    sid = db.one("select id from sources where title = 'Core meeting transcript'")["id"]
    assert meetings.minutes(viewer_for(pid("Sneha Pawar")), sid) is None
    assert meetings.minutes(viewer_for(pid("Aditi Kulkarni")), sid)


def test_slack_rejects_unsigned_events(client):
    assert client.post("/hooks/slack", content=b"{}").status_code == 401


def test_slack_event_is_filed_and_mention_is_answered_group_safe(client, monkeypatch):
    monkeypatch.setenv("SLACK_SIGNING_SECRET", "s3cret")
    db.run("update connections set enabled = true where kind = 'slack'")
    # Channel with a core member and a junior, matched by their emails
    from veritas import chats
    monkeypatch.setattr(chats, "_slack_user", lambda uid: {"U1": ("Aditi Kulkarni", "aditi.kulkarni@students.example.edu"),
                                                            "U2": ("Sneha Pawar", "sneha.pawar@students.example.edu")}[uid])
    monkeypatch.setattr(chats, "_slack_members", lambda cid: [db.run(
        "insert into chat_members (channel, chat_id, user_id, person_id, display) values ('slack', 'C1', %s, %s, %s) on conflict do nothing",
        (u, chats._link("slack", u, e, n), n)) for u, (n, e) in (("U1", chats._slack_user("U1")), ("U2", chats._slack_user("U2")))])

    def post(event):
        body = json.dumps({"type": "event_callback", "event": event}).encode()
        ts = str(int(time.time()))
        sig = "v0=" + hmac.new(b"s3cret", f"v0:{ts}:".encode() + body, hashlib.sha256).hexdigest()
        return client.post("/hooks/slack", content=body, headers={"x-slack-request-timestamp": ts, "x-slack-signature": sig,
                                                                   "content-type": "application/json"})
    assert post({"type": "message", "channel": "C1", "user": "U2", "text": "Sneha will print the certificates by 10 February", "ts": "1767300000.0001"}).status_code == 200
    assert db.one("select 1 from facts where quote like 'Sneha will print the certificates%%'")
    post({"type": "app_mention", "channel": "C1", "user": "U1", "text": "<@BOT> venue cost for Circuit Sprint 2026?", "ts": "1767300001.0001"})
    in_channel = db.one("select text from outbox where channel = 'slack' and chat_id = 'C1' order by id desc limit 1")["text"]
    private = db.one("select text from outbox where channel = 'slack' and chat_id = 'U1' order by id desc limit 1")["text"]
    assert "52,000" not in in_channel and "52,000" in private
