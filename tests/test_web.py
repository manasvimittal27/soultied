"""Phase 2: the mock app writes the right events and guards the invite."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from soultied_gtm import db
from soultied_gtm.web import app as webapp

BROWSER = {"user-agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)"}
WHATSAPP_BOT = {"user-agent": "WhatsApp/2.24.1 A"}


@pytest.fixture()
def env(tmp_path):
    path = tmp_path / "t.db"

    def conn_override():
        c = db.connect(path)
        db.init_db(c)
        try:
            yield c
        finally:
            c.close()

    webapp.app.dependency_overrides[webapp.get_conn] = conn_override
    yield path
    webapp.app.dependency_overrides.clear()


def events(path, place_id=None):
    c = db.connect(path)
    q = "SELECT event FROM events" + (" WHERE place_id=?" if place_id else "") + " ORDER BY id"
    out = [r[0] for r in c.execute(q, (place_id,) if place_id else ())]
    c.close()
    return out


def make_place(client: TestClient) -> tuple[str, str]:
    r = client.post("/signup", data={"name": "Aanya", "country": "IN", "timezone": "Asia/Kolkata",
                                     "source": "reddit", "consent_email": "1"}, follow_redirects=False)
    assert r.status_code == 303
    r = client.post("/place/new", data={"partner_name": "Rohan", "partner_timezone": "Europe/London"},
                    follow_redirects=False)
    place_id = r.headers["location"].split("/")[2]
    r = client.post(f"/place/{place_id}/card", data={"frame": "sage", "scene": "room", "title": "Aanya & Rohan",
                                                      "line": "I saved you a spot by the fire."}, follow_redirects=False)
    assert r.headers["location"] == f"/place/{place_id}/share"
    share = client.get(f"/place/{place_id}/share")
    assert share.status_code == 200 and "wa.me" in share.text
    token = share.text.split("/invite/")[1].split("<")[0].split('"')[0].split("/")[0]
    return place_id, token


def test_full_flow_writes_starter_pack_events(env):
    a = TestClient(webapp.app)
    place_id, token = make_place(a)
    assert a.post(f"/api/places/{place_id}/shared", json={"channel": "whatsapp", "remind": True}).json()["ok"]

    b = TestClient(webapp.app)                       # partner, separate browser
    page = b.get(f"/invite/{token}", headers=BROWSER)
    assert page.status_code == 200
    assert 'property="og:image"' in page.text and "noindex" in page.text
    r = b.post(f"/invite/{token}/join", data={"name": "Rohan", "timezone": "Europe/London"}, follow_redirects=False)
    assert r.headers["location"].endswith("/welcome")
    assert "The card's complete" in b.get(r.headers["location"]).text
    assert events(env, place_id) == ["place_created", "card_decorated", "invite_shared", "invite_opened", "partner_joined"]
    assert events(env).count("signed_up") == 2


def test_link_preview_bots_do_not_count_as_opens(env):
    a = TestClient(webapp.app)
    place_id, token = make_place(a)
    TestClient(webapp.app).get(f"/invite/{token}", headers=WHATSAPP_BOT)
    assert "invite_opened" not in events(env, place_id)


def test_only_first_person_gets_the_spot(env):
    a = TestClient(webapp.app)
    _, token = make_place(a)
    TestClient(webapp.app).post(f"/invite/{token}/join", data={"name": "Rohan"})
    r = TestClient(webapp.app).post(f"/invite/{token}/join", data={"name": "Someone"})
    assert r.status_code == 410 and "taken" in r.text


def test_owner_pages_are_private(env):
    a = TestClient(webapp.app)
    place_id, _ = make_place(a)
    assert TestClient(webapp.app).get(f"/place/{place_id}").status_code == 403


def test_expired_invite(env):
    a = TestClient(webapp.app)
    place_id, token = make_place(a)
    c = db.connect(env)
    old = (datetime.now(timezone.utc) - timedelta(days=15)).isoformat()
    c.execute("UPDATE places SET created_at=? WHERE place_id=?", (old, place_id))
    c.commit()
    c.close()
    r = TestClient(webapp.app).get(f"/invite/{token}", headers=BROWSER)
    assert r.status_code == 410 and "expired" in r.text


def test_preview_image(env):
    a = TestClient(webapp.app)
    _, token = make_place(a)
    r = a.get(f"/invite/{token}/preview.png")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    from io import BytesIO
    from PIL import Image
    assert Image.open(BytesIO(r.content)).size == (1200, 630)


def test_bad_timezone_and_long_text_are_cleaned(env):
    a = TestClient(webapp.app)
    a.post("/signup", data={"name": "X" * 50, "timezone": "Mars/Olympus"})
    c = db.connect(env)
    row = c.execute("SELECT name, timezone FROM users").fetchone()
    c.close()
    assert row["timezone"] == "UTC" and len(row["name"]) == 20
