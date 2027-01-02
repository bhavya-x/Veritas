import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DATABASE_URL", "postgresql://veritas@127.0.0.1:5544/veritas_test")
os.environ["VERITAS_WORKER"] = "0"
os.environ.pop("GEMINI_API_KEY", None)

import pytest  # noqa: E402

import veritas.app  # noqa: E402,F401  (registers every route; import first to avoid cycles)
from veritas import db, demo, jobs  # noqa: E402


def load_demo():
    db.migrate()
    with db.tx() as c:
        demo.load(c)
    jobs.create_import([("Resonance archive.zip", demo.archive_zip())], None)
    while jobs.work_once():
        pass


@pytest.fixture()
def club():
    load_demo()
    yield
    db.pool().close() if False else None


def pid(name):
    return db.one("select id from people where name = %s", (name,))["id"]


@pytest.fixture()
def client(club):
    from fastapi.testclient import TestClient
    from veritas.app import app
    with TestClient(app, base_url="http://testserver") as c:
        yield c


def sign_in(client, name):
    client.cookies.clear()
    r = client.post("/signin/demo", data={"person_id": pid(name), "next": "/"}, follow_redirects=False)
    assert r.status_code == 303
    return client
