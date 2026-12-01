"""The control room: one screen that says whether the machine is working, from the same tables
everything else writes to. Nothing here is estimated; every number is a count or a sum."""
from __future__ import annotations

import json
import sqlite3
from collections import Counter
from datetime import datetime, timezone

from . import config, funnel, instagram, machine, quiet, radar, uplift

BUDGET_INR = 4000


def _one(conn, q: str, *a) -> int:
    r = conn.execute(q, a).fetchone()
    return (r[0] or 0) if r else 0


def snapshot(conn: sqlite3.Connection) -> dict:
    machine.ensure_schema(conn)
    radar.ensure_schema(conn)
    instagram.ensure_schema(conn)
    at = machine.now(conn)
    f = funnel.compute(conn, "live")
    steps = [("Signed up", f.signups), ("Built a place", f.places), ("Invite shared", f.shared),
             ("Invite opened", f.opened), ("Partner joined", f.joined), ("Both back in week 2", f.week2),
             ("Plus", f.plus)]

    log = conn.execute("SELECT trigger, outcome, reason FROM nudge_log").fetchall()

    def stage(t: str) -> int:
        return 3 if t.startswith("grow") else 2

    by_stage = {2: Counter(), 3: Counter()}
    for r in log:
        by_stage[stage(r["trigger"])][r["outcome"]] += 1
    sends = Counter(r[0] for r in conn.execute("SELECT status FROM scheduled_sends"))
    grow_sent = Counter(r[0].split("@")[0] for r in conn.execute(
        "SELECT trigger FROM scheduled_sends WHERE status='sent' AND trigger LIKE 'grow%'"))

    waiting = Counter(r[0] for r in conn.execute("SELECT kind FROM outbox WHERE status='pending'"))
    month = datetime.now(timezone.utc).strftime("%Y-%m")       # money is spent in real time, not machine time
    spend = (_one(conn, "SELECT SUM(cost_inr) FROM outbox WHERE kind != 'ig_comment' AND substr(created_at,1,7)=?", month)
             + _one(conn, "SELECT SUM(cost_inr) FROM ig_runs WHERE substr(at,1,7)=?", month))

    # Safety, counted from what actually happened.
    partner_before_join = _one(conn, """
        SELECT COUNT(*) FROM events s JOIN users u ON u.user_id = s.user_id
        WHERE s.event='nudge_sent' AND u.role='B' AND NOT EXISTS (
          SELECT 1 FROM events j WHERE j.place_id = s.place_id AND j.event='partner_joined' AND j.at <= s.at)""")
    sent_in_quiet = 0
    for r in conn.execute("SELECT s.send_at, u.timezone FROM scheduled_sends s JOIN users u ON u.user_id=s.recipient"
                          " WHERE s.status='sent'"):
        if machine.quiet_until(datetime.fromisoformat(r[0]), r[1]):
            sent_in_quiet += 1
    rr = Counter(r[0] for r in conn.execute("SELECT action FROM radar_posts"))
    ig = Counter(r[0] for r in conn.execute("SELECT action FROM ig_posts"))
    safety = {
        "Messages to a partner before they joined": partner_before_join,
        "Messages sent inside quiet hours": sent_in_quiet,
        "Messages without consent": _one(conn, "SELECT COUNT(*) FROM scheduled_sends s JOIN users u ON u.user_id=s.recipient"
                                               " WHERE s.status='sent' AND u.consent_email=0 AND u.consent_push=0"),
        "Posts or messages out without an approval": _one(
            conn, "SELECT COUNT(*) FROM outbox o WHERE o.status='posted' AND NOT EXISTS (SELECT 1 FROM decisions d"
                  " WHERE d.trigger LIKE 'outbox:%' AND d.action IN ('approved','edited')"
                  " AND d.reason LIKE 'item #' || o.id || ':%')"),
    }
    guards = {
        "⛔ blocked, no consent": sum(1 for r in log if r["outcome"] == "blocked"),
        "⏸ held for quiet hours": sum(1 for r in log if r["outcome"] == "deferred"),
        "■ stopped after 3 nudges": sum(1 for r in log if r["outcome"] == "stopped"),
        "✕ cancelled at send time (stale, joined, consent gone)": sends.get("cancelled", 0),
        "Reddit posts skipped for safety": rr.get("skipped", 0),
        "Instagram posts skipped for safety": ig.get("skipped", 0),
    }
    referrals = _one(conn, "SELECT COUNT(*) FROM users WHERE source='referral'")
    scored = conn.execute("SELECT json_extract(meta_json,'$.uplift.would_skip') FROM outbox WHERE kind='nudge'"
                          " AND json_extract(meta_json,'$.uplift') IS NOT NULL").fetchall()
    nudges = {"mode": uplift.POLICY, "scored": len(scored), "would_skip": sum(1 for r in scored if r[0]),
              "skipped": sum(1 for r in log if r["outcome"] == "skipped")}
    model = quiet.load()
    at_risk = []
    for st in machine.load_states(conn):
        if st.partner and "partner_joined" in st.first:
            a = quiet.assess(conn, st.place["place_id"], st.owner, st.partner, at, model)
            if a.at_risk:
                at_risk.append((st.place["card_title"], a.risk))
    feed = conn.execute("SELECT at, trigger, action, reason FROM decisions WHERE NOT (trigger IN ('radar','instagram')"
                        " AND action NOT IN ('drafted')) ORDER BY id DESC LIMIT 14").fetchall()
    ig_run = conn.execute("SELECT * FROM ig_runs ORDER BY at DESC LIMIT 1").fetchone()
    return {
        "at": at, "offset_h": round(_one(conn, "SELECT offset_seconds FROM machine_clock WHERE id=1") / 3600, 1),
        "steps": steps, "seat_rate": f.second_seat_rate, "joined_72h": f.joined_72h, "joined": f.joined,
        "stage2": by_stage[2], "stage3": by_stage[3], "sends": sends, "grow_sent": grow_sent,
        "referrals": referrals, "at_risk": at_risk, "nudges": nudges, "model_auc": model.metrics.get("auc"), "waiting": waiting, "waiting_total": sum(waiting.values()),
        "spend": round(spend, 2), "budget": BUDGET_INR, "spend_pct": min(100, spend / BUDGET_INR * 100),
        "safety": safety, "guards": guards,
        "listeners": {"reddit": rr, "instagram": ig,
                      "ig_funnel": json.loads(ig_run["funnel_json"]) if ig_run else {}},
        "feed": feed, "case_seat_rate": 0.426,
    }
