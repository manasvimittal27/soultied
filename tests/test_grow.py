"""Stage 3 (keep & grow) and the control room: each rule as a test, on a controlled clock."""
from __future__ import annotations

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from soultied_gtm import brand, control, db, grow, inbox, machine
from tests.test_machine import T0, W, drafts, ev, join, place, user


@pytest.fixture()
def conn():
    c = db.connect(":memory:")
    db.init_db(c)
    machine.ensure_schema(c)
    yield c
    c.close()


def seated(conn, *, b_email=True, a_country="IN"):
    user(conn, "usr_a")
    conn.execute("UPDATE users SET country=? WHERE user_id='usr_a'", (a_country,))
    place(conn)
    join(conn, at=T0 + timedelta(hours=1), email=b_email)
    machine.tick(conn, writer=W, at=T0 + timedelta(hours=2))               # week-1 plan, not Stage 3
    return T0 + timedelta(hours=2)


def show_up(conn, days: int, start):
    """Both open the letter on `days` consecutive days, ending the day before `start + days`."""
    for d in range(days):
        day = start + timedelta(days=d)
        ev(conn, "letter_opened", "usr_a", "plc_1", day.replace(hour=14, minute=0))
        ev(conn, "letter_opened", "usr_b", "plc_1", day.replace(hour=14, minute=7))


def grow_rows(conn, prefix="grow"):
    return conn.execute("SELECT * FROM nudge_log WHERE trigger LIKE ? ORDER BY id", (prefix + "%",)).fetchall()


# ------------------------------------------------------------------ referral
def test_referral_needs_a_14_day_fire_from_both(conn):
    t = seated(conn)
    show_up(conn, 13, t)
    machine.tick(conn, writer=W, at=t + timedelta(days=13, hours=1))
    assert grow_rows(conn) == []                                              # 13 days isn't enough
    show_up(conn, 1, t + timedelta(days=13))
    machine.tick(conn, writer=W, at=t + timedelta(days=14, hours=1))
    rows = grow_rows(conn)
    assert {r["recipient"] for r in rows} == {"usr_a", "usr_b"} and all(r["trigger"] == "grow_refer" for r in rows)
    machine.tick(conn, writer=W, at=t + timedelta(days=15))
    assert len(grow_rows(conn)) == 2                                          # never twice
    text = inbox.get(conn, rows[0]["outbox_id"])["draft"]
    assert grow.REFER_BASE + grow.referral_code("plc_1") in text and brand.rules_check(text, "nudge").passed


def test_one_sided_days_dont_count_toward_the_fire(conn):
    t = seated(conn)
    for d in range(14):
        ev(conn, "letter_opened", "usr_a", "plc_1", (t + timedelta(days=d)).replace(hour=14))
    st = machine.load_states(conn)[0]
    assert grow.fire_streak(conn, st, t + timedelta(days=14, hours=1)) == 0


def test_referral_respects_consent_per_person(conn):
    t = seated(conn, b_email=False)
    show_up(conn, 14, t)
    machine.tick(conn, writer=W, at=t + timedelta(days=14, hours=1))
    by = {r["recipient"]: r["outcome"] for r in grow_rows(conn)}
    assert by == {"usr_a": "drafted", "usr_b": "blocked"}


# ---------------------------------------------------------------- Plus offer
def test_plus_offer_once_then_a_30_day_cooldown(conn):
    t = seated(conn)
    ev(conn, "limit_reached", "usr_a", "plc_1", t + timedelta(days=3), {"limit": 3})
    machine.tick(conn, writer=W, at=t + timedelta(days=3, hours=1))
    first = grow_rows(conn, "grow_plus")
    assert len(first) == 2
    ev(conn, "limit_reached", "usr_a", "plc_1", t + timedelta(days=10), {"limit": 3})
    machine.tick(conn, writer=W, at=t + timedelta(days=10, hours=1))
    assert len(grow_rows(conn, "grow_plus")) == 2                            # inside the cool-down
    ev(conn, "limit_reached", "usr_a", "plc_1", t + timedelta(days=40), {"limit": 3})
    machine.tick(conn, writer=W, at=t + timedelta(days=40, hours=1))
    assert len(grow_rows(conn, "grow_plus")) == 4                            # a month later, once more


@pytest.mark.parametrize("country, price", [("IN", "Rs 149 a month"), ("US", "$3.99 a month")])
def test_plus_offer_uses_the_right_price_and_never_invents_one(conn, country, price):
    t = seated(conn, a_country=country)
    ev(conn, "limit_reached", "usr_a", "plc_1", t + timedelta(days=3), {"limit": 3})
    machine.tick(conn, writer=W, at=t + timedelta(days=3, hours=1))
    a_row = next(r for r in grow_rows(conn, "grow_plus") if r["recipient"] == "usr_a")
    text = inbox.get(conn, a_row["outbox_id"])["draft"]
    assert price in text and "one of you pays" in text and "%" not in text and brand.rules_check(text, "nudge").passed


def test_no_plus_offer_once_they_have_plus_or_when_the_moment_is_stale(conn):
    t = seated(conn)
    ev(conn, "limit_reached", "usr_a", "plc_1", t + timedelta(days=3), {"limit": 3})
    machine.tick(conn, writer=W, at=t + timedelta(days=6))                    # 3 days later: stale
    assert grow_rows(conn, "grow_plus") == []
    ev(conn, "plus_started", "usr_a", "plc_1", t + timedelta(days=7), {"plan": "monthly"})
    ev(conn, "limit_reached", "usr_b", "plc_1", t + timedelta(days=8), {"limit": 3})
    machine.tick(conn, writer=W, at=t + timedelta(days=8, hours=1))
    assert grow_rows(conn, "grow_plus") == []


# ---------------------------------------------------------- India renewals
def test_india_monthly_plus_gets_one_honest_reminder_before_it_ends(conn):
    t = seated(conn)
    started = t + timedelta(days=1)
    ev(conn, "plus_started", "usr_a", "plc_1", started, {"plan": "monthly"})
    machine.tick(conn, writer=W, at=started + timedelta(days=20))
    assert grow_rows(conn, "grow_renew") == []                               # too early
    machine.tick(conn, writer=W, at=started + timedelta(days=26))
    [r] = grow_rows(conn, "grow_renew")
    text = inbox.get(conn, r["outbox_id"])["draft"]
    assert r["recipient"] == "usr_a" and "Nothing renews by itself" in text and "1,199" in text
    machine.tick(conn, writer=W, at=started + timedelta(days=27))
    assert len(grow_rows(conn, "grow_renew")) == 1


@pytest.mark.parametrize("country, plan", [("US", "monthly"), ("IN", "yearly")])
def test_no_renewal_reminder_outside_india_monthly(conn, country, plan):
    t = seated(conn, a_country=country)
    ev(conn, "plus_started", "usr_a", "plc_1", t, {"plan": plan})
    machine.tick(conn, writer=W, at=t + timedelta(days=26))
    assert grow_rows(conn, "grow_renew") == []


def test_stage_3_messages_wait_for_approval_and_quiet_hours_like_stage_2(conn):
    t = seated(conn)
    show_up(conn, 14, t)
    late = (t + timedelta(days=14)).replace(hour=18, minute=0)             # 11:30 pm in Pune
    machine.tick(conn, writer=W, at=late)
    a = next(r for r in grow_rows(conn) if r["recipient"] == "usr_a")
    assert a["outcome"] == "deferred" and "quiet_hours" in a["reason"]
    assert machine.send_due(conn, at=late + timedelta(hours=12)) == []      # nothing sent before approval
    inbox.approve(conn, a["outbox_id"])
    sent = machine.send_due(conn, at=late + timedelta(hours=12))
    assert [s["trigger"] for s in sent] == ["grow_refer"]


# ------------------------------------------------------------ control room
def test_control_room_counts_and_safety_zeros(conn):
    t = seated(conn)
    for row in drafts(conn):
        if row["status"] == "pending":
            inbox.approve(conn, row["id"])
    machine.send_due(conn, at=t + timedelta(days=8))
    s = control.snapshot(conn)
    assert dict(s["steps"])["Partner joined"] == 1
    assert all(v == 0 for v in s["safety"].values())
    assert s["sends"]["sent"] >= 1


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
    yield TestClient(webapp.app), path
    webapp.app.dependency_overrides.clear()


def test_referral_link_and_control_page(client):
    c, path = client
    assert "Control room" in c.get("/control").text and c.get("/api/control").json()["budget"] == 4000
    c.post("/signup", data={"name": "Aanya", "country": "IN", "timezone": "Asia/Kolkata", "consent_email": "on"})
    pid = c.post("/place/new", data={"partner_name": "Rohan", "partner_timezone": "America/Toronto"},
                 follow_redirects=False).headers["location"].split("/")[2]
    code = grow.referral_code(pid)
    friend = TestClient(c.app)
    r = friend.get(f"/r/{code}", follow_redirects=False)
    assert r.headers["location"] == "/?utm_source=referral"
    friend.post("/signup", data={"name": "Zoya", "country": "IN", "timezone": "Asia/Kolkata", "source": "referral"})
    conn = db.connect(path)
    assert conn.execute("SELECT source FROM users WHERE name='Zoya'").fetchone()[0] == "referral"
    assert code in conn.execute("SELECT payload_json FROM events WHERE event='signed_up' ORDER BY id DESC").fetchone()[0]
    assert TestClient(c.app).get("/r/nope1234", follow_redirects=False).headers["location"] == "/"
