"""Stage 2: every hard rule of the machine, on a controlled clock."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from soultied_gtm import db, inbox, machine
from soultied_gtm.ai import Writer
from soultied_gtm.events import Event, write_event

T0 = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)      # 5:30 pm in Pune, 7 am in Toronto
W = Writer(dry_run=True)


@pytest.fixture()
def conn():
    c = db.connect(":memory:")
    db.init_db(c)
    machine.ensure_schema(c)
    yield c
    c.close()


def user(conn, uid, role="A", tz="Asia/Kolkata", email=True, push=False, name=None):
    conn.execute("INSERT INTO users VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                 (uid, name or ("Aanya" if role == "A" else "Rohan"), role, "IN", tz, "reddit", int(email), int(push),
                  T0.isoformat(), "live", "live"))


def place(conn, pid="plc_1", owner="usr_a", hint="America/Toronto", at=T0):
    conn.execute("INSERT INTO places (place_id, owner_id, invite_token, card_title, card_line, created_at, scenario, run_id)"
                 " VALUES (?,?,?,?,?,?,?,?)", (pid, owner, "tok" + pid, "Aanya & Rohan", "Come sit with me.", at.isoformat(), "live", "live"))
    ev(conn, "place_created", owner, pid, at, {"partner_timezone_hint": hint})


def ev(conn, kind, uid, pid, at, payload=None):
    write_event(conn, Event(event=kind, at=at.isoformat(), user_id=uid, place_id=pid, timezone="UTC", payload=payload or {}))


def join(conn, pid="plc_1", uid="usr_b", at=T0, **kw):
    user(conn, uid, role="B", tz=kw.pop("tz", "America/Toronto"), **kw)
    conn.execute("UPDATE places SET partner_id=? WHERE place_id=?", (uid, pid))
    ev(conn, "partner_joined", uid, pid, at)


def drafts(conn):
    return conn.execute("SELECT * FROM outbox ORDER BY id").fetchall()


# ------------------------------------------------------------- triggers
def test_seat_1_waits_15_minutes_then_fires_once(conn):
    user(conn, "usr_a"); place(conn)
    assert machine.tick(conn, writer=W, at=T0 + timedelta(minutes=10)) == []
    [a] = machine.tick(conn, writer=W, at=T0 + timedelta(minutes=16))
    assert a.trigger == "seat_1" and a.outcome == "drafted" and a.recipient == "usr_a"
    assert machine.tick(conn, writer=W, at=T0 + timedelta(minutes=30)) == []        # never twice
    d = drafts(conn)[0]
    assert d["kind"] == "nudge" and "Rohan" in d["draft"] and d["status"] == "pending"


def test_no_consent_is_blocked_and_logged(conn):
    user(conn, "usr_a", email=False, push=False); place(conn)
    [a] = machine.tick(conn, writer=W, at=T0 + timedelta(minutes=20))
    assert a.outcome == "blocked" and "no_consent" in a.reason
    assert drafts(conn) == []
    ev_rows = conn.execute("SELECT event, payload_json FROM events WHERE event='nudge_blocked'").fetchall()
    assert len(ev_rows) == 1 and json.loads(ev_rows[0][1])["reason"] == "no_consent"


def test_quiet_hours_defer_to_8am_local(conn):
    user(conn, "usr_a"); place(conn, at=T0 + timedelta(hours=5))   # place built 10:30 pm Pune
    late = T0 + timedelta(hours=5, minutes=30)                        # 11 pm in Pune
    [a] = machine.tick(conn, writer=W, at=late)
    assert a.outcome == "deferred" and "quiet_hours" in a.reason
    meta = json.loads(drafts(conn)[0]["meta_json"])
    send_at = datetime.fromisoformat(meta["send_at"]).astimezone(ZoneInfo("Asia/Kolkata"))
    assert (send_at.hour, send_at.minute) == (8, 0)
    inbox.approve(conn, drafts(conn)[0]["id"])
    assert machine.send_due(conn, at=late + timedelta(hours=1)) == []                 # still night
    assert len(machine.send_due(conn, at=send_at.astimezone(timezone.utc) + timedelta(minutes=1))) == 1


def test_cap_of_three_and_24h_spacing_then_stop(conn):
    user(conn, "usr_a", push=True); place(conn)
    assert machine.tick(conn, writer=W, at=T0 + timedelta(minutes=20))[0].trigger == "seat_1"
    ev(conn, "invite_shared", "usr_a", "plc_1", T0 + timedelta(hours=1))
    assert machine.tick(conn, writer=W, at=T0 + timedelta(hours=20)) == []            # < 24 h since seat_1
    assert machine.tick(conn, writer=W, at=T0 + timedelta(hours=26))[0].trigger == "seat_2"
    assert machine.tick(conn, writer=W, at=T0 + timedelta(hours=40)) == []            # spacing again
    assert machine.tick(conn, writer=W, at=T0 + timedelta(hours=74))[0].trigger == "seat_3"
    [stop] = machine.tick(conn, writer=W, at=T0 + timedelta(hours=120))
    assert stop.outcome == "stopped"
    assert machine.tick(conn, writer=W, at=T0 + timedelta(hours=200)) == []
    assert len(drafts(conn)) == 3
    assert "soultied.app/tour" in drafts(conn)[2]["draft"]                           # seat_3 shares the video
    assert "has seen" not in drafts(conn)[2]["draft"]                                # never opened: don't claim it was


def test_partner_is_never_messaged_before_joining(conn):
    user(conn, "usr_a"); place(conn)
    ev(conn, "invite_shared", "usr_a", "plc_1", T0 + timedelta(minutes=5))
    ev(conn, "invite_opened", "usr_a", "plc_1", T0 + timedelta(hours=2), {"viewer": "partner"})
    for h in (1, 30, 60, 100):
        machine.tick(conn, writer=W, at=T0 + timedelta(hours=h))
    recipients = {json.loads(d["meta_json"])["recipient"] for d in drafts(conn)}
    assert recipients == {"usr_a"}


def test_join_withdraws_pending_nudges_and_plans_week_one_once(conn):
    user(conn, "usr_a", push=True); place(conn)
    machine.tick(conn, writer=W, at=T0 + timedelta(minutes=20))
    join(conn, at=T0 + timedelta(hours=3), email=True)
    actions = machine.tick(conn, writer=W, at=T0 + timedelta(hours=3, minutes=5))
    assert {a.outcome for a in actions} == {"withdrawn", "drafted"}
    assert drafts(conn)[0]["status"] == "skipped"
    plan_item = drafts(conn)[1]
    plan = json.loads(plan_item["meta_json"])["plan"]
    assert len(plan) == 8 and {p["recipient"] for p in plan} == {"usr_a", "usr_b"}
    assert machine.tick(conn, writer=W, at=T0 + timedelta(hours=4)) == []            # planned once


def test_week_one_skips_people_without_consent(conn):
    user(conn, "usr_a", push=True); place(conn)
    join(conn, at=T0, email=False, push=False)
    machine.tick(conn, writer=W, at=T0 + timedelta(minutes=1))
    item = drafts(conn)[0]
    plan = json.loads(item["meta_json"])["plan"]
    assert {p["recipient"] for p in plan} == {"usr_a"} and "Rohan (no consent)" in item["why"]


def test_week_one_lands_in_each_persons_evening(conn):
    user(conn, "usr_a", push=True); place(conn)
    join(conn, at=T0, email=True)
    machine.tick(conn, writer=W, at=T0 + timedelta(minutes=1))
    for p in json.loads(drafts(conn)[0]["meta_json"])["plan"]:
        tz = "Asia/Kolkata" if p["recipient"] == "usr_a" else "America/Toronto"
        h = datetime.fromisoformat(p["send_at"]).astimezone(ZoneInfo(tz)).hour
        assert 18 <= h < 22, (p["recipient"], h)          # "tonight" must be true for the reader


def test_approved_plan_sends_on_schedule_and_posts(conn):
    user(conn, "usr_a", push=True); place(conn)
    join(conn, at=T0, email=True)
    machine.tick(conn, writer=W, at=T0 + timedelta(minutes=1))
    item = drafts(conn)[0]
    inbox.approve(conn, item["id"])
    assert machine.send_due(conn, at=T0 + timedelta(hours=1)) == []
    sent = machine.send_due(conn, at=T0 + timedelta(days=9))
    assert len(sent) == 8 and inbox.get(conn, item["id"])["status"] == "posted"
    n = conn.execute("SELECT COUNT(*) FROM events WHERE event='nudge_sent'").fetchone()[0]
    assert n == 8                                                                    # both people, none lost as duplicates


def test_consent_withdrawn_before_send_cancels(conn):
    user(conn, "usr_a"); place(conn)
    machine.tick(conn, writer=W, at=T0 + timedelta(minutes=20))
    inbox.approve(conn, drafts(conn)[0]["id"])
    conn.execute("UPDATE users SET consent_email=0 WHERE user_id='usr_a'")
    assert machine.send_due(conn, at=T0 + timedelta(hours=1)) == []
    assert conn.execute("SELECT status FROM scheduled_sends").fetchone()[0] == "cancelled"


def test_unapproved_drafts_are_never_sent(conn):
    user(conn, "usr_a"); place(conn)
    machine.tick(conn, writer=W, at=T0 + timedelta(minutes=20))
    assert machine.send_due(conn, at=T0 + timedelta(days=3)) == []


def test_fast_forward_clock(conn):
    before = machine.now(conn)
    after = machine.fast_forward(conn, 24)
    assert timedelta(hours=23, minutes=59) < after - before < timedelta(hours=24, minutes=1)
    machine.reset_clock(conn)
    assert machine.now(conn) - before < timedelta(minutes=1)


def test_bad_api_key_still_drafts_safe_templates(conn):
    class Broken:
        def complete(self, **kw):
            raise RuntimeError("401")
    user(conn, "usr_a"); place(conn)
    [a] = machine.tick(conn, writer=Writer(client=Broken()), at=T0 + timedelta(minutes=20))
    assert a.outcome == "drafted" and "Rohan" in drafts(conn)[0]["draft"]



def test_seat_1_never_calls_the_middle_of_the_night_a_kind_time(conn):
    user(conn, "usr_a"); place(conn, at=T0 - timedelta(hours=3))       # 4 am in Toronto at T0 - 3h + ...
    [a] = machine.tick(conn, writer=W, at=T0 - timedelta(hours=2, minutes=40))   # 4:20 am Toronto, 2:50 pm Pune
    text = drafts(conn)[0]["draft"]
    assert "kind time" not in text and "waiting when they wake" in text
    assert machine.partner_moment(datetime(2026, 1, 1, 19, 0)) == "a kind time to send it"



def test_stale_nudges_are_not_sent(conn):
    user(conn, "usr_a"); place(conn)
    machine.tick(conn, writer=W, at=T0 + timedelta(minutes=20))
    inbox.approve(conn, drafts(conn)[0]["id"])
    assert machine.send_due(conn, at=T0 + timedelta(hours=30)) == []
    assert conn.execute("SELECT status FROM scheduled_sends").fetchone()[0] == "cancelled"



def test_movie_night_is_on_a_friday(conn):
    user(conn, "usr_a", push=True); place(conn)
    join(conn, at=T0, email=True)
    machine.tick(conn, writer=W, at=T0 + timedelta(minutes=1))
    movie = [p for p in json.loads(drafts(conn)[0]["meta_json"])["plan"] if p["trigger"] == "week1_movie" and p["recipient"] == "usr_a"]
    assert datetime.fromisoformat(movie[0]["send_at"]).astimezone(ZoneInfo("Asia/Kolkata")).weekday() == 4
