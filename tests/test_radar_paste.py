"""Reddit paste mode: real public posts, read and pasted by a person, through the same safe pipeline."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from soultied_gtm import brand, db, radar
from soultied_gtm.ai import Writer

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
URL = "https://www.reddit.com/r/LongDistance/comments/1abc2de/flying_out_tomorrow/?utm_source=share"


@pytest.fixture()
def conn():
    c = db.connect(":memory:")
    db.init_db(c)
    radar.ensure_schema(c)
    yield c
    c.close()


def _paste(conn, url=URL, title="Flying out for my masters tomorrow, gf stays in Pune",
           body="How do you keep a routine across a 10 hour time difference? Any tips?", **kw):
    src = radar.PasteSource(conn, NOW)
    src.add(url, title, body, **kw)
    return radar.run(conn, src, top=10, writer=Writer(dry_run=True), now=NOW)


@pytest.mark.parametrize("url, canonical, community", [
    (URL, "https://www.reddit.com/r/LongDistance/comments/1abc2de/", "r/LongDistance"),
    ("https://old.reddit.com/r/studyabroad/comments/9xyz12/", "https://www.reddit.com/r/studyabroad/comments/9xyz12/", "r/studyabroad"),
])
def test_links_are_normalised_and_the_community_comes_from_the_link(url, canonical, community):
    assert radar.PasteSource.normalise(url) == (canonical, community)


@pytest.mark.parametrize("bad", ["https://www.reddit.com/user/someone/", "https://redd.it/1abc2de",
                                 "https://reddit.com.evil.example/r/x/comments/abcd/", "http://www.reddit.com/r/x/comments/abcd/",
                                 "not a link"])
def test_only_public_post_links_are_accepted(conn, bad):
    with pytest.raises(ValueError):
        radar.PasteSource(conn, NOW).add(bad, "a title here")


def test_confirmed_rules_get_a_disclosed_reply_with_one_link(conn):
    [r] = _paste(conn, promo_ok=True)
    assert r.action == "drafted" and r.post.community == "r/LongDistance"
    row = conn.execute("SELECT draft, status, target FROM outbox WHERE id=?", (r.outbox_id,)).fetchone()
    assert row["status"] == "pending" and row["target"] == "https://www.reddit.com/r/LongDistance/comments/1abc2de/"
    assert brand.DISCLOSURE.search(row["draft"]) and len(brand.LINK.findall(row["draft"])) <= 1


def test_unconfirmed_rules_mean_no_reply(conn):
    [r] = _paste(conn)
    assert r.action == "content_idea" and r.outbox_id is None


def test_safety_still_applies_to_pasted_posts(conn):
    [r] = _paste(conn, title="I'm 16 and my bf is moving to another city", body="how do we stay close?", promo_ok=True)
    assert r.action == "skipped" and "under 18" in r.action_reason


def test_same_post_is_never_drafted_twice_and_no_usernames_are_kept(conn):
    _paste(conn, promo_ok=True)
    again = _paste(conn, promo_ok=True)
    assert again == []
    cols = {r[1] for r in conn.execute("PRAGMA table_info(radar_pasted)")}
    assert not ({"author", "username", "user"} & cols)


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
    webapp.app.dependency_overrides[deps.get_writer] = lambda: Writer(dry_run=True)
    yield TestClient(webapp.app)
    webapp.app.dependency_overrides.clear()


def test_radar_page_paste_flow(client):
    assert "Paste a public Reddit post" in client.get("/radar").text
    assert "Not saved" in client.post("/radar/paste", data={"url": "https://redd.it/x", "title": "hello there"}).text
    ok = client.post("/radar/paste", data={"url": URL, "title": "Moving to Toronto for my masters, my girlfriend stays home",
                                           "body": "tips for long distance?", "hours_ago": "2", "promo_ok": "on"})
    assert "Drafted a reply for r/LongDistance" in ok.text
    again = client.post("/radar/paste", data={"url": URL, "title": "Moving to Toronto for my masters", "promo_ok": "on"})
    assert "Already handled" in again.text
    assert "1abc2de" in client.get("/inbox").text
