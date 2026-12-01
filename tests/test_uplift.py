"""Smarter nudges: the uplift model, the policy, and how it plugs into the machine without loosening any rule."""
from __future__ import annotations

import json
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from soultied_gtm import db, machine, uplift
from tests.test_machine import T0, W, drafts, ev, place, user


@pytest.fixture()
def conn():
    c = db.connect(":memory:")
    db.init_db(c)
    machine.ensure_schema(c)
    yield c
    c.close()


# ------------------------------------------------------------------ the model
def test_qini_on_a_toy_experiment():
    # Top two by score: one nudged joined, one control didn't -> +1. Everyone: 2 nudged joined, 1 control joined.
    scored = [(0.9, 1, 1), (0.8, 0, 0), (0.2, 1, 1), (0.1, 0, 1)]
    curve = uplift.qini(scored, points=2)
    assert curve == [(0.0, 0.0), (0.5, 1.0), (1.0, 1.0)]


def test_model_finds_who_a_nudge_helps_on_every_population_not_just_the_best():
    m1, m2 = uplift.train(8000, seed=4), uplift.train(8000, seed=4)      # uplift needs volume: at 3,000 it's noisier
    assert m1.treated == m2.treated                                       # deterministic
    r = uplift.robustness()                                               # worst case across 5 seeds
    assert r["uplift_corr"][0] > 0.7 and r["qini_area_ratio"][0] > 1.1
    assert r["share_nudged"][1] <= 0.8 and r["incremental_kept_vs_nudge_all"][0] >= 0.85
    assert r["do_not_disturb_nudged_share"][1] <= 0.15                   # nudging everyone: 100%


def test_segments_follow_the_definitions():
    assert uplift.segment(0.5, 0.6, -0.1, 0.05) == "do-not-disturb"
    assert uplift.segment(0.6, 0.4, 0.2, 0.05) == "persuadable"
    assert uplift.segment(0.72, 0.70, 0.02, 0.05) == "sure thing"
    assert uplift.segment(0.12, 0.10, 0.02, 0.05) == "lost cause"


def test_exploration_keeps_about_10_percent_and_is_stable():
    hits = sum(uplift.explore(f"plc_{i}", "seat_1") for i in range(4000))
    assert 0.08 < hits / 4000 < 0.12
    assert uplift.explore("plc_7", "seat_2") == uplift.explore("plc_7", "seat_2")


def test_the_shipped_model_is_present_and_current():
    d = json.loads(uplift.MODEL_PATH.read_text())
    assert d["features"] == uplift.NAMES and d["threshold"] == 0.05 and d["metrics"]["across_seeds"]["uplift_corr"][0] > 0.7


# ----------------------------------------------------------- in the machine
def owner(conn, pid, source="reddit", decorated=False, email=True):
    uid = "usr_" + pid
    user(conn, uid, email=email)
    conn.execute("UPDATE users SET source=? WHERE user_id=?", (source, uid))
    place(conn, pid=pid, owner=uid)
    if decorated:
        ev(conn, "card_decorated", uid, pid, T0 + timedelta(minutes=2))


def not_explored(prefix: str, trig: str = "seat_1") -> str:
    return next(f"{prefix}{i}" for i in range(100) if not uplift.explore(f"{prefix}{i}", trig))


def test_shadow_mode_scores_every_nudge_but_sends_as_before(conn, monkeypatch):
    monkeypatch.setattr(uplift, "POLICY", "shadow")
    owner(conn, "p1", source="direct", decorated=True)                   # a sure thing
    [a] = machine.tick(conn, writer=W, at=T0 + timedelta(minutes=20))
    assert a.outcome == "drafted" and "would skip" in a.reason
    meta = json.loads(drafts(conn)[0]["meta_json"])
    assert meta["uplift"]["would_skip"] and meta["uplift"]["mode"] == "shadow"


def test_on_mode_skips_sure_things_and_nudges_persuadables(conn, monkeypatch):
    monkeypatch.setattr(uplift, "POLICY", "on")
    sure, maybe = not_explored("sure"), not_explored("maybe")
    owner(conn, sure, source="direct", decorated=True)
    owner(conn, maybe, source="search", decorated=False)
    acts = {a.place_id: a for a in machine.tick(conn, writer=W, at=T0 + timedelta(minutes=20))}
    assert acts[sure].outcome == "skipped" and acts[sure].reason.startswith("low_uplift")
    assert acts[maybe].outcome == "drafted" and "persuadable" in acts[maybe].reason
    assert [json.loads(d["meta_json"])["place_id"] for d in drafts(conn)] == [maybe]   # nothing drafted for the skip
    assert machine.tick(conn, writer=W, at=T0 + timedelta(minutes=40)) == []            # never re-decided


def test_on_mode_keeps_a_random_share_for_learning(conn, monkeypatch):
    monkeypatch.setattr(uplift, "POLICY", "on")
    pid = next(f"x{i}" for i in range(300) if uplift.explore(f"x{i}", "seat_1"))
    owner(conn, pid, source="direct", decorated=True)
    [a] = machine.tick(conn, writer=W, at=T0 + timedelta(minutes=20))
    assert a.outcome == "drafted" and "kept for learning" in a.reason


def test_the_model_can_only_remove_nudges_never_loosen_a_rule(conn, monkeypatch):
    monkeypatch.setattr(uplift, "POLICY", "on")
    pid = not_explored("nc")
    owner(conn, pid, source="search", email=False)                       # persuadable, but no consent
    [a] = machine.tick(conn, writer=W, at=T0 + timedelta(minutes=20))
    assert a.outcome == "blocked" and "no_consent" in a.reason
    skipped_then = not_explored("s")
    owner(conn, skipped_then, source="direct", decorated=True)
    machine.tick(conn, writer=W, at=T0 + timedelta(minutes=20))
    sent = [r for r in conn.execute("SELECT trigger, outcome FROM nudge_log WHERE place_id=?", (skipped_then,))]
    assert [tuple(r) for r in sent] == [("seat_1", "skipped")]           # a skip never counts as a sent nudge


def test_uplift_page_and_control_room(tmp_path):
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
        page = c.get("/uplift").text
        assert "Model card" in page and "simulated" in page and "Nudge everyone" in page
        assert "Smarter nudges" in c.get("/control").text
    finally:
        webapp.app.dependency_overrides.clear()
