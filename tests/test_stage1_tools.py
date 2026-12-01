"""Stage 1, step 3: the awake tool, opt-in/unsubscribe, and the post maker."""
from __future__ import annotations

from datetime import date
from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from soultied_gtm import awake, content, db, inbox
from soultied_gtm.ai import Writer
from soultied_gtm.web.cards import allowed_colours, slide

D = date(2026, 11, 29)


# ----------------------------------------------------------- overlap maths
def test_ist_pst_has_two_windows_across_13_5_hours():
    o = awake.overlap("Asia/Kolkata", "America/Los_Angeles", day=D)
    assert o.gap_hours == -13.5 and len(o.windows) == 2 and o.total_minutes == 360


def test_ist_aest_half_hour_zone():
    o = awake.overlap("Asia/Kolkata", "Australia/Sydney", day=D)       # Sydney on daylight time in Nov
    assert o.gap_hours == 5.5 and o.total_minutes == 570
    a0, _ = o.best.local("Asia/Kolkata")
    assert (a0.hour, a0.minute) == (8, 0)


def test_daylight_saving_week_changes_the_answer():
    before = awake.overlap("Europe/London", "America/New_York", day=date(2026, 3, 9))   # US moved, UK not yet
    after = awake.overlap("Europe/London", "America/New_York", day=date(2026, 4, 6))
    assert before.gap_hours == -4 and after.gap_hours == -5


def test_no_overlap_is_handled_kindly():
    o = awake.overlap("Asia/Kolkata", "America/Los_Angeles", day=D, awake_a=(600, 1200), awake_b=(540, 1080))
    t = awake.describe(o, "Aanya", "Rohan")
    assert o.best is None and "don't overlap" in t["headline"] and "voice notes" in t["detail"]


def test_window_past_midnight_and_same_city():
    night_owl = awake.overlap("Asia/Kolkata", "Asia/Kolkata", day=D, awake_a=(1200, 120), awake_b=(1320, 60))
    assert night_owl.total_minutes == 180          # 22:00 to 01:00, merged across midnight
    t = awake.describe(awake.overlap("Asia/Kolkata", "Asia/Kolkata", day=D))
    assert "same time zone" in t["detail"]


def test_awake_card_size_and_palette():
    o = awake.overlap("Asia/Kolkata", "America/Toronto", day=D)
    t = awake.describe(o, "Aanya", "Rohan")
    from soultied_gtm.web.cards import awake_card
    img = awake_card(name_a="Aanya", name_b="Rohan", city_a="Pune", city_b="Toronto", short=t["short"],
                     headline=t["headline"], bars=awake.bars(o), no_overlap=False)
    assert img.size == (1080, 1350)
    assert {c for _, c in img.getcolors(10**6)} <= allowed_colours()


# ------------------------------------------------------------- web: awake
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

    webapp.app.dependency_overrides[webapp.get_conn] = conn_override
    webapp.app.dependency_overrides[deps.get_writer] = lambda: Writer(dry_run=True)
    yield TestClient(webapp.app), path
    webapp.app.dependency_overrides.clear()


def _q(path, sql, *a):
    c = db.connect(path)
    try:
        return c.execute(sql, a).fetchall()
    finally:
        c.close()


def test_awake_page_logs_use_without_personal_data(client):
    cl, path = client
    r = cl.get("/awake?a=Pune&b=Toronto&na=Aanya&nb=Rohan&go=1")
    assert r.status_code == 200 and "best time to talk" in r.text and 'property="og:image"' in r.text
    ev = _q(path, "SELECT event, user_id, payload_json FROM events")
    assert [e[0] for e in ev] == ["tool_used"]
    assert "Aanya" not in ev[0][2] and ev[0][1].startswith("vis_")         # no names stored
    card = cl.get("/awake/card.png?a=Pune&b=Toronto&na=Aanya&nb=Rohan")
    assert Image.open(BytesIO(card.content)).size == (1080, 1350)


def test_no_optin_means_no_email_stored(client):
    cl, path = client
    cl.post("/awake/optin", data={"email": "meera@example.com", "back": "/awake?go=1"})   # box not ticked
    assert _q(path, "SELECT COUNT(*) FROM optins")[0][0] == 0
    assert _q(path, "SELECT COUNT(*) FROM outbox")[0][0] == 0


def test_optin_stores_consent_and_drafts_email_for_approval_then_unsubscribe(client):
    cl, path = client
    r = cl.post("/awake/optin", data={"email": "Meera@Example.com", "agree": "1", "back": "/awake?go=1"},
                follow_redirects=False)
    assert "optin=thanks" in r.headers["location"]
    row = _q(path, "SELECT email, consent_text, unsubscribe_token FROM optins")[0]
    assert row[0] == "meera@example.com" and "unsubscribe" in row[1].lower()
    item = _q(path, "SELECT kind, status, draft FROM outbox")[0]
    assert item[0] == "email" and item[1] == "pending" and f"/unsubscribe/{row[2]}" in item[2]
    assert cl.get(f"/unsubscribe/{row[2]}").status_code == 200
    assert _q(path, "SELECT unsubscribed_at FROM optins")[0][0] is not None
    assert _q(path, "SELECT status FROM outbox")[0][0] == "skipped"        # pending email withdrawn
    assert cl.get("/unsubscribe/not-a-token").status_code == 404


def test_bad_email_is_refused(client):
    cl, path = client
    cl.post("/awake/optin", data={"email": "not-an-email", "agree": "1"})
    assert _q(path, "SELECT COUNT(*) FROM optins")[0][0] == 0


# ------------------------------------------------------------- post maker
def test_moment_calendar():
    assert content.pick_moments(date(2027, 1, 3))[0]["id"] in ("winter_goodbyes", "semester_abroad")
    assert content.pick_moments(date(2026, 7, 20))[0]["id"] == "india_fall_intake"
    assert content.pick_moments(date(2026, 6, 25))[0]["id"] == "evergreen"


def test_posts_render_three_palette_only_slides_with_ai_label(tmp_path):
    conn = db.connect(":memory:")
    db.init_db(conn)
    ids = content.make_posts(conn, count=2, day=D, writer=Writer(dry_run=True), out_dir=tmp_path)
    assert len(ids) == 2
    for i in ids:
        row = inbox.get(conn, i)
        assert row["kind"] == "post" and row["status"] == "pending" and row["brand_pass"] == 1
    files = sorted(tmp_path.glob("*.png"))
    assert len(files) == 6
    for f in files:
        img = Image.open(f).convert("RGB")
        assert img.size == (1080, 1350) and {c for _, c in img.getcolors(10**6)} <= allowed_colours()
    assert content.parse_post(inbox.get(conn, ids[0])["draft"])["slides"][0]["headline"] != \
           content.parse_post(inbox.get(conn, ids[1])["draft"])["slides"][0]["headline"]


def test_broken_ai_post_json_falls_back_to_template(tmp_path):
    class Junk:
        def complete(self, **kw):
            if "brand and honesty reviewer" in kw["system"]:
                return '{"pass": true, "reasons": []}', 1, 1
            return "Here are some ideas: slide one is about love.", 1, 1
    conn = db.connect(":memory:")
    db.init_db(conn)
    [i] = content.make_posts(conn, count=1, day=D, writer=Writer(client=Junk()), out_dir=tmp_path)
    assert inbox.get(conn, i)["mode"] == "template" and len(list(tmp_path.glob("*.png"))) == 3


def test_ai_label_is_drawn_on_every_slide():
    plain = slide(headline="A", line="b", index=1, total=3)
    # the label box sits bottom-left in paper colour; check that region isn't empty panel colour
    region = plain.crop((120, 1188, 290, 1224))
    assert len(region.getcolors(10**4)) >= 2



def test_tour_page_plays_the_video(client):
    cl, _ = client
    r = cl.get("/tour")
    assert r.status_code == 200 and "soultied_invite_story_4x5_music.mp4" in r.text and "made-up demo couple" in r.text
