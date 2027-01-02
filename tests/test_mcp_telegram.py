"""Stage 4: MCP with per-person OAuth, copy context, Telegram in private and in groups."""
import base64
import hashlib
from urllib.parse import parse_qs, urlparse

from conftest import pid, sign_in

from veritas import db, features, memory
from veritas.access import viewer_for

FIGS = ("52,000", "48k", "48,000", "45,000", "1,41,500")


def oauth_token(client, name):
    reg = client.post("/oauth/register", json={"client_name": "Test AI", "redirect_uris": ["https://ai.example/callback"]}).json()
    verifier = "v" * 50
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    sign_in(client, name)
    q = {"client_id": reg["client_id"], "redirect_uri": "https://ai.example/callback", "code_challenge": challenge,
         "code_challenge_method": "S256", "state": "xyz", "response_type": "code"}
    assert "Allow" in client.get("/oauth/authorize", params=q).text
    r = client.post("/oauth/authorize", data={**q, "decision": "allow"}, follow_redirects=False)
    code = parse_qs(urlparse(r.headers["location"]).query)["code"][0]
    bad = client.post("/oauth/token", data={"grant_type": "authorization_code", "code": code, "client_id": reg["client_id"],
                                            "redirect_uri": "https://ai.example/callback", "code_verifier": "wrong"})
    assert bad.status_code == 400          # the code is spent even on a failed PKCE check
    r = client.post("/oauth/authorize", data={**q, "decision": "allow"}, follow_redirects=False)
    code = parse_qs(urlparse(r.headers["location"]).query)["code"][0]
    tok = client.post("/oauth/token", data={"grant_type": "authorization_code", "code": code, "client_id": reg["client_id"],
                                            "redirect_uri": "https://ai.example/callback", "code_verifier": verifier}).json()
    return tok["access_token"]


def rpc(client, token, method, params=None, i=1):
    return client.post("/mcp", json={"jsonrpc": "2.0", "id": i, "method": method, "params": params or {}},
                       headers={"Authorization": f"Bearer {token}"}).json()


def test_mcp_requires_sign_in_and_points_to_oauth_metadata(client):
    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
    assert r.status_code == 401 and "resource_metadata" in r.headers["www-authenticate"]
    assert client.get("/.well-known/oauth-authorization-server").json()["code_challenge_methods_supported"] == ["S256"]


def test_mcp_answers_as_the_signed_in_person(client):
    core = oauth_token(client, "Aditi Kulkarni")
    init = rpc(client, core, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t"}})
    assert init["result"]["protocolVersion"] == "2025-06-18"
    names = {t["name"] for t in rpc(client, core, "tools/list")["result"]["tools"]}
    assert {"ask", "search", "open_page", "my_tasks", "add_note"} <= names
    text = rpc(client, core, "tools/call", {"name": "ask", "arguments": {"question": "venue cost for Circuit Sprint 2026"}})["result"]["content"][0]["text"]
    assert "52,000" in text and "disagree" in text
    junior = oauth_token(client, "Sneha Pawar")
    for tool, args in (("ask", {"question": "venue cost for Circuit Sprint 2026"}), ("search", {"query": "venue 48k quotation bill"}),
                       ("open_page", {"name": "Circuit Sprint 2026"}), ("open_page", {"name": "Shree Sai Decorators"})):
        t = rpc(client, junior, "tools/call", {"name": tool, "arguments": args})["result"]["content"][0]["text"]
        assert not any(f in t for f in FIGS), (tool, t[:300])


def test_copy_context_leaves_core_out_unless_deliberately_included(club):
    aditi = viewer_for(pid("Aditi Kulkarni"))
    plain = features.brief(aditi, "circuit-sprint-2026")
    assert "1,41,500" not in plain["text"] and plain["left_out"] > 0 and not plain["includes_core"]
    full = features.brief(aditi, "circuit-sprint-2026", include_core=True)
    assert "1,41,500" in full["text"] and full["includes_core"]
    tanvi = viewer_for(pid("Tanvi Joshi"))
    assert not features.brief(tanvi, "circuit-sprint-2026", include_core=True)["includes_core"]


def test_telegram_private_answers_follow_the_linked_member(client):
    sign_in(client, "Sneha Pawar")
    client.post("/connect/telegram/simulate", data={"text": "What was the venue cost for Circuit Sprint 2026?", "chat": "private"})
    out = db.one("select text from outbox where chat_id = %s order by id desc limit 1", (f"sim-{pid('Sneha Pawar')}",))["text"]
    assert not any(f in out for f in FIGS)
    sign_in(client, "Aditi Kulkarni")
    client.post("/connect/telegram/simulate", data={"text": "What was the venue cost for Circuit Sprint 2026?", "chat": "private"})
    out = db.one("select text from outbox where chat_id = %s order by id desc limit 1", (f"sim-{pid('Aditi Kulkarni')}",))["text"]
    assert "52,000" in out


def test_telegram_group_answers_only_what_everyone_may_see_and_sends_the_rest_privately(client):
    sign_in(client, "Aditi Kulkarni")
    client.post("/connect/telegram/simulate", data={"text": "/ask What was the venue cost for Circuit Sprint 2026?", "chat": "group"})
    group = db.one("select text from outbox where chat_id = 'sim-group-members' order by id desc limit 1")["text"]
    private = db.one("select text from outbox where chat_id = %s order by id desc limit 1", (f"sim-{pid('Aditi Kulkarni')}",))["text"]
    assert not any(f in group for f in FIGS)
    assert "52,000" in private and "only you may see" in private


def test_unlinked_telegram_users_get_nothing(client):
    from veritas.telegram import handle
    handle({"message": {"message_id": 1, "date": 1767225600, "chat": {"id": 999, "type": "private"}, "from": {"id": 999, "first_name": "X"},
                        "text": "What was the venue cost?"}}, "http://x")
    out = db.one("select text from outbox where chat_id = '999' order by id desc limit 1")["text"]
    assert "only talk to club members" in out
