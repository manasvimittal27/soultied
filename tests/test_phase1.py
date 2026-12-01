"""Phase 1 guarantees: idempotent events, validation, a faithful baseline."""
from __future__ import annotations

from dataclasses import replace

import pytest

from soultied_gtm import config, db
from soultied_gtm.events import Event, write_event
from soultied_gtm.funnel import compute
from soultied_gtm.simulator import Simulator


@pytest.fixture()
def conn():
    c = db.connect(":memory:")
    db.init_db(c)
    yield c
    c.close()


def _ev(**kw) -> Event:
    base = dict(event="invite_shared", at="2026-11-27T21:14:05+05:30", user_id="usr_1",
                place_id="plc_1", country="IN", timezone="Asia/Kolkata", source="reddit",
                channel="whatsapp", consent={"email": True, "push": False})
    base.update(kw)
    return Event(**base)


def test_duplicate_event_is_ignored_and_logged(conn):
    assert write_event(conn, _ev()) == "written"
    assert write_event(conn, _ev()) == "duplicate"
    assert conn.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 1
    reason = conn.execute("SELECT reason FROM event_rejections").fetchone()[0]
    assert reason.startswith("duplicate")


def test_same_event_different_time_is_not_a_duplicate(conn):
    write_event(conn, _ev())
    assert write_event(conn, _ev(at="2026-11-28T09:00:00+05:30")) == "written"


@pytest.mark.parametrize("bad, why", [
    (dict(event="made_up"), "unknown event"),
    (dict(at="2026-11-27T21:14:05"), "no UTC offset"),
    (dict(at="yesterday"), "not ISO"),
    (dict(place_id=None), "needs a place_id"),
])
def test_invalid_events_are_logged_not_raised(conn, bad, why):
    assert write_event(conn, _ev(**bad)) == "invalid"
    assert why in conn.execute("SELECT reason FROM event_rejections").fetchone()[0]


def test_signed_up_needs_no_place(conn):
    assert write_event(conn, _ev(event="signed_up", place_id=None)) == "written"


def test_starter_pack_shape():
    keys = set(_ev().to_starter_pack_json())
    assert keys == {"event", "at", "place_id", "user_id", "country", "timezone", "source", "channel", "consent"}


def test_baseline_reproduces_case_funnel(conn):
    cfg = replace(config.SimConfig(), couples=3000, seed=1)
    Simulator(conn, cfg).run("baseline", "b")
    f = compute(conn, "b")
    assert f.places / f.signups == pytest.approx(config.SIGNUP_TO_PLACE, abs=0.03)
    assert f.second_seat_rate == pytest.approx(config.CASE_SECOND_SEAT, abs=0.03)
    assert f.week2 / f.joined == pytest.approx(config.SEATED_TO_WEEK2, abs=0.04)


def test_runs_are_deterministic_and_machine_never_hurts(conn):
    cfg = replace(config.SimConfig(), couples=500, seed=3)
    Simulator(conn, cfg).run("baseline", "b1")
    Simulator(conn, cfg).run("baseline", "b2")
    Simulator(conn, cfg).run("machine", "m1")
    b1, b2, m1 = compute(conn, "b1"), compute(conn, "b2"), compute(conn, "m1")
    assert (b1.places, b1.joined, b1.week2) == (b2.places, b2.joined, b2.week2)
    # Common random numbers: uplifts >= 1 can only add couples, never remove them.
    assert m1.places == b1.places
    assert m1.joined >= b1.joined and m1.week2 >= b1.week2


def test_edge_cases_present(conn):
    Simulator(conn, config.SimConfig()).run("baseline", "e")
    assert compute(conn, "e").duplicates_ignored > 0
    forced = conn.execute("SELECT COUNT(*) FROM events WHERE run_id='e' AND event='invite_shared'"
                          " AND json_extract(payload_json,'$.forced_night')=1").fetchone()[0]
    assert forced == config.EdgeCases().force_night_invites
    no_consent = conn.execute("SELECT COUNT(*) FROM users WHERE run_id='e' AND role='A'"
                              " AND consent_email=0 AND consent_push=0").fetchone()[0]
    assert no_consent > 0
