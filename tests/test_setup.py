"""First run for a real club: no demo sign-in, members and posts from a pasted list."""
from fastapi.testclient import TestClient

from veritas import db


def test_first_run_for_a_real_club():
    db.migrate()
    db.wipe()
    from veritas.app import app
    with TestClient(app) as c:
        assert c.get("/", follow_redirects=False).headers["location"] == "/setup"
        r = c.post("/setup/club", data={"name": "Photography Club", "short": "Lens", "address": "lens@example.org",
                                        "you_name": "Asha Rao", "you_email": "asha@example.edu"}, follow_redirects=False)
        assert r.status_code == 303
        c.post("/setup/members", data={"lines": "Dev Mehta (Dev) <dev@example.edu> — Treasurer\nIra Sen <ira@example.edu> — Shoots Lead\nKiran P <kiran@example.edu> — Shoots Volunteer"})
        roles = {r["name"]: r["role"] for r in db.all("select pe.name, p.role::text as role from terms tm join posts p on p.id = tm.post_id join people pe on pe.id = tm.person_id")}
        assert roles == {"Asha Rao": "core", "Dev Mehta": "core", "Ira Sen": "lead", "Kiran P": "junior"}
        assert db.one("select t.name from posts p join teams t on t.id = p.team_id where p.title = 'Shoots Lead'")["name"] == "Shoots"
        c.post("/setup/finish")
        c.cookies.clear()
        page = c.get("/signin").text
        assert "Demo sign-in" not in page                       # a real club never offers the demo picker
        kiran = db.one("select id from people where name = 'Kiran P'")["id"]
        assert c.post("/signin/demo", data={"person_id": kiran}).status_code == 403
