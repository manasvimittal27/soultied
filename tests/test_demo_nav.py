"""The judges' start page and the console nav: one story, one nav, and the product kept clean of both."""
from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from soultied_gtm import db

CONSOLE = ["/demo", "/control", "/radar", "/instagram", "/gtm-agent", "/uplift", "/quiet", "/inbox", "/admin/events"]


@pytest.fixture()
def client(tmp_path):
    from soultied_gtm.web import app as webapp
    from soultied_gtm.web import deps
    path = tmp_path / "w.db"

    def conn_override():
        c = db.connect(path)
        db.init_db(c)
        try:
            yield c
        finally:
            c.close()
    webapp.app.dependency_overrides[deps.get_conn] = conn_override
    yield TestClient(webapp.app)
    webapp.app.dependency_overrides.clear()


@pytest.mark.parametrize("url", CONSOLE)
def test_every_console_page_has_the_one_nav_with_its_tab_highlighted(client, url):
    html = client.get(url).text
    assert html.count('class="console-nav"') == 1
    for link in ("/demo", "/control", "/radar", "/instagram", "/uplift", "/quiet", "/inbox", "/admin/events"):
        assert f'href="{link}"' in html
    assert re.search(r'class="[^"]*\bon\b', html)                       # this page's tab is highlighted


def test_product_pages_never_show_the_machine(client):
    assert "console-nav" not in client.get("/").text
    assert "console-nav" not in client.get("/awake").text
    client.post("/signup", data={"name": "Aanya", "country": "IN", "timezone": "Asia/Kolkata", "consent_email": "on"})
    pid = client.post("/place/new", data={"partner_name": "Rohan", "partner_timezone": "America/Toronto"},
                      follow_redirects=False).headers["location"].split("/")[2]
    share = client.get(f"/place/{pid}/share").text
    token = share.split("/invite/")[1].split('"')[0].split("<")[0].strip()
    partner = TestClient(client.app)
    invite = partner.get(f"/invite/{token}").text
    assert "Take your spot" in invite or "your spot" in invite
    assert "console-nav" not in invite and "/control" not in invite and "Judges" not in invite


def test_demo_page_tells_the_story_and_maps_the_criteria(client):
    html = client.get("/demo").text
    for text in ("Win couples, not users", "① Find", "② Seat", "③ Keep", "It actually works", "Funnel thinking",
                 "Sounds and looks like Soultied", "Cost, effort and scale", "Responsible by design", "fictional"):
        assert text in html
    assert client.get("/api/nav").json() == {"pending": 0}


def test_a_connection_can_be_closed_from_another_thread(tmp_path):
    """FastAPI may open a request's connection on one thread and close it on another (a real crash we hit)."""
    import threading
    conn = db.connect(tmp_path / "t.db")
    db.init_db(conn)
    errors = []

    def close():
        try:
            conn.close()
        except Exception as exc:                      # pragma: no cover - the bug this guards against
            errors.append(exc)
    t = threading.Thread(target=close)
    t.start(); t.join()
    assert errors == []


def test_inbox_kind_tabs_filter_server_side(client, tmp_path):
    from soultied_gtm import inbox
    from soultied_gtm.ai import Writer
    c = db.connect(tmp_path / "w.db")
    db.init_db(c)
    w = Writer(dry_run=True)
    inbox.submit(c, w.write("reply", {}), target="https://example.org/r/1", why="reddit test")
    inbox.submit(c, w.write("email", {}), target="list", why="email test")
    c.close()
    everything = client.get("/inbox").text
    assert "2 waiting for you" in everything and re.search(r"Reddit <span class=\"n\">1</span>", everything)
    reddit = client.get("/inbox?kind=reddit").text
    assert "1 waiting for you" in reddit and '<span class="tag kind">Email</span>' not in reddit
    assert '<span class="tag kind">Reddit reply</span>' in reddit
    assert "Approve as is" in reddit and "Save my edit + approve" in reddit and ">Reject<" in reddit
    assert "0 waiting for you" in client.get("/inbox?kind=carousels").text
    assert "2 waiting for you" in client.get("/inbox?kind=nonsense").text
