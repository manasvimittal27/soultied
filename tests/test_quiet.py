"""The went-quiet model and the bring-back letter: maths, model quality, and the rules around it."""
from __future__ import annotations

import json
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from soultied_gtm import brand, db, inbox, machine, quiet
from tests.test_grow import grow_rows, seated, show_up
from tests.test_machine import W, ev

BANNED = ("drift", "predict", "noticed", "hasn't", "less active", "inactive", "data")
OTHER = {"usr_a": "Rohan", "usr_b": "Aanya"}          # a letter never names (or compares) the other partner


@pytest.fixture()
def conn():
    c = db.connect(":memory:")
    db.init_db(c)
    machine.ensure_schema(c)
    yield c
    c.close()


# ---------------------------------------------------------------------- maths
def test_features_by_hand():
    D = quiet.Day
    days = [D(True, True)] * 7 + [D(True, True, True), D(True, False), D(False, True), D(True, False),
                                  D(False, False), D(True, False), D(True, False)]
    x = dict(zip(quiet.NAMES, quiet.features(days, overlap_hours=3)))
    assert x["days_since_both"] == 6 / 7 and x["both_7"] == 1 / 7 and x["both_prev7"] == 1.0
    assert x["balance"] == 2 / 5 and x["streak"] == 0 and x["movies_14"] == 1 / 4 and x["overlap"] == 0.5


def test_auc_matches_a_hand_count():
    assert quiet.auc([0.9, 0.8, 0.3, 0.1], [1, 1, 0, 0]) == 1.0
    assert quiet.auc([0.1, 0.3, 0.8, 0.9], [1, 1, 0, 0]) == 0.0
    assert quiet.auc([0.5, 0.5, 0.5, 0.5], [1, 0, 1, 0]) == 0.5


def test_model_beats_the_hand_rule_on_held_out_couples_and_is_deterministic():
    m1, m2 = quiet.train(600, seed=3), quiet.train(600, seed=3)
    assert m1.w == m2.w                                                       # same seed, same model
    assert m1.metrics["auc"] > m1.metrics["baseline_auc"] + 0.05
    assert m1.metrics["precision"] >= 0.45 and m1.metrics["precision"] > m1.metrics["baseline_precision"]
    w = dict(zip(quiet.NAMES, m1.w[1:]))
    assert w["both_7"] < 0 and w["days_since_both"] > 0 and w["overlap"] < 0   # signs make sense


def test_saved_model_round_trips_and_a_stale_one_is_retrained(tmp_path):
    m = quiet.train(400, seed=5)
    path = tmp_path / "m.json"
    quiet.save(m, path)
    assert quiet.load(path).w == m.w
    bad = json.loads(path.read_text())
    bad["features"] = ["something_else"]
    path.write_text(json.dumps(bad))
    quiet._cache.clear()
    assert quiet.load(path).to_json()["features"] == quiet.NAMES                # retrained, not crashed


def test_the_shipped_model_is_present_and_current():
    d = json.loads(quiet.MODEL_PATH.read_text())
    assert d["features"] == quiet.NAMES and 0 < d["threshold"] < 1 and d["metrics"]["auc"] > 0.8


# ------------------------------------------------------- bring-back letters
def one_sided(conn, days: int, start):
    for d in range(days):
        ev(conn, "letter_opened", "usr_a", "plc_1", (start + timedelta(days=d)).replace(hour=14, minute=0))


def tick_days(conn, start, days):
    for d in range(days):
        machine.tick(conn, writer=W, at=(start + timedelta(days=d)).replace(hour=15, minute=0))


def test_a_drifting_couple_gets_one_gentle_letter_each_while_the_fire_is_warm(conn):
    t = seated(conn)
    show_up(conn, 14, t)
    drift_start = t + timedelta(days=14)
    one_sided(conn, 6, drift_start)
    tick_days(conn, drift_start, 6)
    rows = grow_rows(conn, "grow_back")
    assert {r["recipient"] for r in rows} == {"usr_a", "usr_b"}
    assert all("drift risk" in r["reason"] for r in rows)
    for r in rows:
        text = inbox.get(conn, r["outbox_id"])["draft"]
        assert brand.rules_check(text, "nudge").passed
        assert not any(b.lower() in text.lower() for b in BANNED + (OTHER[r["recipient"]],)), text
    tick_days(conn, drift_start + timedelta(days=6), 7)
    assert len(grow_rows(conn, "grow_back")) == 2                             # once per 14 days


def test_a_healthy_couple_gets_nothing(conn):
    t = seated(conn)
    show_up(conn, 30, t)
    tick_days(conn, t + timedelta(days=10), 20)
    assert grow_rows(conn, "grow_back") == []


def test_a_couple_that_already_went_quiet_gets_a_room_is_still_here_letter(conn):
    t = seated(conn)
    show_up(conn, 12, t)
    machine.tick(conn, writer=W, at=t + timedelta(days=21))                    # 9 days with no shared day
    rows = grow_rows(conn, "grow_back")
    assert rows and all("went quiet" in r["reason"] for r in rows)
    assert "still here" in inbox.get(conn, rows[0]["outbox_id"])["draft"]


def test_no_letter_in_the_first_10_days_or_without_consent(conn):
    t = seated(conn, b_email=False)
    show_up(conn, 4, t)
    machine.tick(conn, writer=W, at=t + timedelta(days=9))                     # quiet, but too early
    assert grow_rows(conn, "grow_back") == []
    machine.tick(conn, writer=W, at=t + timedelta(days=12))
    by = {r["recipient"]: r["outcome"] for r in grow_rows(conn, "grow_back")}
    assert by == {"usr_a": "drafted", "usr_b": "blocked"}


# -------------------------------------------------------------------- web
def test_quiet_page_and_control_room_show_the_model(tmp_path):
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
    try:
        c = TestClient(webapp.app)
        page = c.get("/quiet").text
        assert "Model card" in page and "simulated" in page and "Hand rule" in page
        assert "Couples drifting now" in c.get("/control").text
    finally:
        webapp.app.dependency_overrides.clear()
