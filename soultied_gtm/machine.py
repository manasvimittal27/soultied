"""Stage 2, the machine: get the partner into the second seat, then make the first week good.

How it works (one `tick`):
  1. Read each place's events and decide which moment it is in (a trigger).
  2. Run the RULES GATE in plain code: who may receive it, consent per channel,
     quiet hours, at most 3 empty-seat nudges, 24 h apart, never twice.
  3. If allowed, the AI writes the message; the brand check runs (ai.Writer).
  4. The draft lands in the founder's approval inbox with its send time.
  5. `send_due` "sends" approved messages when their time comes: simulated, logged
     as a `nudge_sent` event. Blocks are logged as `nudge_blocked` events.

Why rules are code and words are AI: rules must be predictable and testable
(consent, timing, caps); words should be warm and specific. The partner (B) is
never contacted before joining: they never consented. All empty-seat nudges go
to the person who built the place, who decides whether to pass anything on.
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from . import awake, config, inbox
from .ai import Writer
from .events import Event, write_event
from .web import pixel as px

SCHEMA = """
CREATE TABLE IF NOT EXISTS machine_clock (id INTEGER PRIMARY KEY CHECK (id = 1), offset_seconds REAL NOT NULL DEFAULT 0);
INSERT OR IGNORE INTO machine_clock (id, offset_seconds) VALUES (1, 0);

-- One row per (place, trigger, person). UNIQUE makes "never twice" a database rule.
CREATE TABLE IF NOT EXISTS nudge_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    place_id    TEXT NOT NULL,
    trigger     TEXT NOT NULL,
    recipient   TEXT NOT NULL,
    outcome     TEXT NOT NULL,         -- drafted | blocked | deferred | stopped | withdrawn
    reason      TEXT NOT NULL,
    outbox_id   INTEGER,
    at          TEXT NOT NULL,
    UNIQUE (place_id, trigger, recipient)
);

-- Approved messages wait here until their send time. Sending is simulated.
CREATE TABLE IF NOT EXISTS scheduled_sends (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    outbox_id   INTEGER NOT NULL,
    place_id    TEXT NOT NULL,
    recipient   TEXT NOT NULL,
    channel     TEXT NOT NULL,
    trigger     TEXT NOT NULL,
    text        TEXT NOT NULL,
    send_at     TEXT NOT NULL,         -- UTC ISO
    sent_at     TEXT,
    status      TEXT NOT NULL DEFAULT 'waiting'   -- waiting | sent | cancelled
);
"""
SEAT_TRIGGERS = ("seat_1", "seat_2", "seat_3")
QUIET_START, QUIET_END = config.QUIET_HOURS            # 22, 8
EVENING = (18 * 60, 22 * 60 + 30)                       # "an evening you're both awake"
TOUR_URL = "soultied.app/tour"
STALE_AFTER = timedelta(hours=12)                       # an unsent nudge older than this is out of date


# ---------------------------------------------------------------- clock
def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    conn.commit()


def now(conn: sqlite3.Connection) -> datetime:
    """Real time plus the demo's fast-forward offset."""
    ensure_schema(conn)
    off = conn.execute("SELECT offset_seconds FROM machine_clock WHERE id=1").fetchone()[0]
    return datetime.now(timezone.utc).replace(microsecond=0) + timedelta(seconds=off)


def fast_forward(conn: sqlite3.Connection, hours: float) -> datetime:
    ensure_schema(conn)
    conn.execute("UPDATE machine_clock SET offset_seconds = offset_seconds + ? WHERE id=1", (hours * 3600,))
    conn.commit()
    return now(conn)


def reset_clock(conn: sqlite3.Connection) -> None:
    ensure_schema(conn)
    conn.execute("UPDATE machine_clock SET offset_seconds = 0 WHERE id=1")
    conn.commit()


# ---------------------------------------------------------------- rules
def channel_for(user: sqlite3.Row) -> str | None:
    """Push if they allowed it (gentler, in-app), else email, else nothing."""
    if user["consent_push"]:
        return "push"
    if user["consent_email"]:
        return "email"
    return None


def quiet_until(at: datetime, tz: str) -> datetime | None:
    """If `at` falls in the recipient's quiet hours, return the next 8:00 local (UTC)."""
    local = at.astimezone(ZoneInfo(tz))
    if local.hour >= QUIET_START or local.hour < QUIET_END:
        day = local.date() if local.hour < QUIET_END else local.date() + timedelta(days=1)
        return datetime.combine(day, time(QUIET_END), ZoneInfo(tz)).astimezone(timezone.utc)
    return None


def partner_moment(local: datetime | None) -> str:
    """Honest advice about the partner's local time. Never call 4 am 'a kind time'."""
    if local is None:
        return "send it whenever feels right"
    h = local.hour
    if 18 <= h < 22:
        return "a kind time to send it"
    if h >= 22 or h < 7:
        return "so it'll be waiting when they wake up, or keep the evening reminder on"
    return "they may be busy, so their evening could be a better moment"


def _clock(dt: datetime) -> str:
    return dt.strftime("%I:%M %p").lstrip("0").replace(":00 ", " ").lower()


@dataclass
class PlaceState:
    place: sqlite3.Row
    owner: sqlite3.Row
    partner: sqlite3.Row | None
    first: dict[str, datetime]          # first time each event happened
    last: dict[str, datetime]
    partner_tz: str | None

    @property
    def joined(self) -> bool:
        return "partner_joined" in self.first or bool(self.place["partner_id"])


def load_states(conn: sqlite3.Connection, run_id: str = "live") -> list[PlaceState]:
    states = []
    for place in conn.execute("SELECT * FROM places WHERE run_id=?", (run_id,)).fetchall():
        first: dict[str, datetime] = {}
        last: dict[str, datetime] = {}
        hint = None
        for e in conn.execute("SELECT event, at, payload_json FROM events WHERE place_id=? ORDER BY at", (place["place_id"],)):
            t = datetime.fromisoformat(e["at"]).astimezone(timezone.utc)
            first.setdefault(e["event"], t)
            last[e["event"]] = t
            if e["event"] == "place_created":
                hint = json.loads(e["payload_json"] or "{}").get("partner_timezone_hint")
        owner = conn.execute("SELECT * FROM users WHERE user_id=?", (place["owner_id"],)).fetchone()
        partner = conn.execute("SELECT * FROM users WHERE user_id=?", (place["partner_id"],)).fetchone() if place["partner_id"] else None
        if owner:
            states.append(PlaceState(place, owner, partner, first, last, (partner["timezone"] if partner else hint)))
    return states


def due_trigger(st: PlaceState, at: datetime, sent_seat: list[tuple[str, datetime]]) -> tuple[str, str] | None:
    """Which empty-seat moment is this place in right now? (trigger, why) or None."""
    if st.joined:
        return None
    if len(sent_seat) >= config.MAX_EMPTY_SEAT_NUDGES:
        return ("stop", f"{config.MAX_EMPTY_SEAT_NUDGES} nudges already: stop, never pester")
    if sent_seat and at - max(t for _, t in sent_seat) < timedelta(hours=config.MIN_HOURS_BETWEEN_NUDGES):
        return None                                           # 24 h spacing
    done = {trig for trig, _ in sent_seat}
    created, shared, opened = st.first.get("place_created"), st.first.get("invite_shared"), st.first.get("invite_opened")
    if "seat_1" not in done and created and not shared and at - created >= timedelta(minutes=15):
        return ("seat_1", "place built 15+ min ago, invite not sent yet")
    if "seat_2" not in done and shared and not opened and at - shared >= timedelta(hours=24):
        return ("seat_2", "invite sent 24+ h ago, not opened yet")
    if "seat_3" not in done and opened and at - opened >= timedelta(hours=24):
        return ("seat_3", "invite opened 24+ h ago, partner hasn't taken the spot")
    if "seat_3" not in done and shared and not opened and at - shared >= timedelta(hours=72):
        return ("seat_3", "invite sent 72+ h ago and still unopened")
    return None


# ------------------------------------------------------------- drafting
SEAT_BRIEFS = {
    "seat_1": "Their card for {partner} is ready but not sent. It's {partner_time} for {partner}: {partner_moment}. "
              "Gently suggest the right next step for that time. One sentence of warmth, one clear next step.",
    "seat_2": "They sent the card to {partner} a day ago and it hasn't been opened. Suggest adding a short P.S. "
              "(a new line gives a fresh link preview) or sending it at {partner}'s evening. No guilt.",
    "seat_3": "{partner} opened the card but hasn't taken the spot. Suggest sharing the 18-second look at "
              f"{TOUR_URL} with {{partner}}, or planning one movie night together. Kind, zero pressure.",
    "seat_3_unopened": "{partner} hasn't opened the card in 3 days. Don't claim they've seen it. Suggest sending "
                       f"the 18-second look at {TOUR_URL} in a new message, or just asking how their week is. "
                       "Kind, zero pressure, and say this is the last nudge.",
}
SEAT_TEMPLATES = {
    "seat_1": "Your card for {partner} is ready. It's {partner_time} for them now, {partner_moment}.",
    "seat_2": "Your card is still waiting for {partner}. A short P.S. gives it a fresh preview, or try their evening.",
    "seat_3": "{partner} has seen your card. If it helps, send them the 18-second look: " + TOUR_URL,
    "seat_3_unopened": "Your card hasn't been opened yet, so this is our last nudge: a new message with the "
                       "18-second look might catch {partner} at a better moment. " + TOUR_URL,
}
WEEK1 = [  # (trigger, day offset, brief, template)
    ("week1_letter", 1, "Invite them to answer today's letter (3 quick cards you both answer) tonight.",
     "Your first letter is waiting: 3 quick cards you both answer. See each other's answers tonight."),
    ("week1_game", 3, "Suggest their first game together tonight, short and silly.",
     "Up for a first game tonight? Pick one of the games for two and play a quick round together."),
    ("week1_movie", 5, "Suggest their first movie night this weekend, in sync, in the room.",
     "Movie night this weekend? Pick something cosy and watch it in sync, side by side in your room."),
    ("week1_fire", 7, "Celebrate: their fire is a week old because they both showed up.",
     "Your fire is a week old. It grows on days you both show up. Same time tomorrow?"),
]


def _write(writer: Writer, brief: str, template: str, ctx: dict) -> tuple[str, object]:
    from . import brand
    d = writer.write("nudge", {**ctx, "brief": brief.format(**ctx)})
    if d.mode in ("dry_run", "template"):                 # specific template beats the generic one
        d.text = template.format(**ctx)
        d.verdict = brand.rules_check(d.text, "nudge")
    return d.text, d


def evening_slot(day_local: datetime, tz_a: str, tz_b: str | None) -> datetime | None:
    """A moment on that day that's evening for BOTH (UTC), or None if their evenings never meet."""
    if tz_b:
        o = awake.overlap(tz_a, tz_b, day=day_local.date(), awake_a=EVENING, awake_b=EVENING)
        if o.best:
            return o.best.start_utc
    return None


def own_evening(day_local: datetime, tz: str) -> datetime:
    """8 pm on that calendar day in the person's own zone (UTC)."""
    return datetime.combine(day_local.date(), time(20), ZoneInfo(tz)).astimezone(timezone.utc)


# ---------------------------------------------------------------- tick
@dataclass
class Action:
    place_id: str
    trigger: str
    recipient: str
    outcome: str
    reason: str
    outbox_id: int | None = None


def _logged(conn, place_id, trigger, recipient) -> bool:
    return conn.execute("SELECT 1 FROM nudge_log WHERE place_id=? AND trigger=? AND recipient=?",
                        (place_id, trigger, recipient)).fetchone() is not None


def _log(conn, a: Action, at: datetime) -> Action:
    conn.execute("INSERT OR IGNORE INTO nudge_log (place_id, trigger, recipient, outcome, reason, outbox_id, at)"
                 " VALUES (?,?,?,?,?,?,?)", (a.place_id, a.trigger, a.recipient, a.outcome, a.reason, a.outbox_id,
                                             at.isoformat(timespec="seconds")))
    conn.execute("INSERT INTO decisions (at, place_id, user_id, trigger, action, reason) VALUES (?,?,?,?,?,?)",
                 (at.isoformat(timespec="seconds"), a.place_id, a.recipient, a.trigger, a.outcome, a.reason))
    return a


def _event(conn, kind: str, user: sqlite3.Row, place_id: str, at: datetime, payload: dict, channel: str | None = None):
    write_event(conn, Event(event=kind, at=at.astimezone(ZoneInfo(user["timezone"])).isoformat(timespec="seconds"),
                            user_id=user["user_id"], place_id=place_id, country=user["country"],
                            timezone=user["timezone"], source=user["source"], channel=channel,
                            consent={"email": bool(user["consent_email"]), "push": bool(user["consent_push"])},
                            payload=payload), commit=False)


def tick(conn: sqlite3.Connection, *, writer: Writer | None = None, run_id: str = "live",
         at: datetime | None = None) -> list[Action]:
    """One pass of the machine. Safe to run as often as you like: it never repeats itself."""
    ensure_schema(conn)
    writer = writer or Writer()
    at = at or now(conn)
    actions: list[Action] = []
    for st in load_states(conn, run_id):
        pid = st.place["place_id"]
        a_name, b_name = px.split_names(st.place["card_title"])
        # Partner joined: withdraw any empty-seat nudge still waiting, then plan week one.
        if st.joined:
            for row in conn.execute("SELECT id FROM outbox WHERE status='pending' AND json_extract(meta_json,'$.place_id')=?"
                                    " AND json_extract(meta_json,'$.trigger') LIKE 'seat_%'", (pid,)).fetchall():
                inbox.skip(conn, row["id"], f"{b_name} took their spot: no more nudges needed")
                actions.append(Action(pid, "seat_*", st.owner["user_id"], "withdrawn", "partner joined"))
            conn.execute("UPDATE scheduled_sends SET status='cancelled' WHERE place_id=? AND status='waiting'"
                         " AND trigger LIKE 'seat_%'", (pid,))
            if st.partner and not _logged(conn, pid, "week_1", "both"):
                actions.append(_plan_week_one(conn, st, writer, at, a_name, b_name))
            if st.partner:                                   # Stage 3: keep & grow (grow.py)
                from . import grow
                actions.extend(grow.grow_actions(conn, st, writer, at, a_name, b_name))
            continue

        sent_seat = [(r["trigger"], datetime.fromisoformat(r["at"])) for r in conn.execute(
            "SELECT trigger, at FROM nudge_log WHERE place_id=? AND trigger LIKE 'seat_%' AND outcome IN ('drafted','deferred')",
            (pid,))]
        due = due_trigger(st, at, sent_seat)
        if not due:
            continue
        trig, why = due
        owner = st.owner
        if trig == "stop":
            if not _logged(conn, pid, "stop", owner["user_id"]):
                actions.append(_log(conn, Action(pid, "stop", owner["user_id"], "stopped", why), at))
            continue
        if _logged(conn, pid, trig, owner["user_id"]):
            continue
        ch = channel_for(owner)
        if ch is None:   # rule 2: consent
            _event(conn, "nudge_blocked", owner, pid, at, {"trigger": trig, "reason": "no_consent"})
            actions.append(_log(conn, Action(pid, trig, owner["user_id"], "blocked",
                                             f"no_consent: {a_name} didn't allow email or notifications"), at))
            continue
        # Smarter nudges (uplift.py): will THIS nudge change the outcome? 'shadow' logs, 'on' skips.
        from . import uplift
        dec = uplift.decide(st, trig, at)
        if uplift.acts(dec):
            actions.append(_log(conn, Action(pid, trig, owner["user_id"], "skipped", f"low_uplift: {dec.note}; {why}"), at))
            continue
        if dec:
            why = f"{why} · {dec.note}"
        send_at = at
        outcome, reason = "drafted", why
        q = quiet_until(at, owner["timezone"])
        if q:            # rule 3: quiet hours, defer rather than drop
            send_at, outcome = q, "deferred"
            reason = (f"quiet_hours: it's {_clock(at.astimezone(ZoneInfo(owner['timezone'])))} for {a_name}, "
                      f"held until {_clock(q.astimezone(ZoneInfo(owner['timezone'])))}; {why}")
        p_local = at.astimezone(ZoneInfo(st.partner_tz)) if st.partner_tz else None
        partner_time = _clock(p_local) if p_local else "a different time"
        ctx = {"name": a_name, "partner": b_name, "partner_time": partner_time, "partner_moment": partner_moment(p_local),
               "line": st.place["card_line"]}
        variant = trig + ("_unopened" if trig == "seat_3" and "invite_opened" not in st.first else "")
        text, d = _write(writer, SEAT_BRIEFS[variant], SEAT_TEMPLATES[variant], ctx)
        oid = inbox.submit(conn, d, target=f"{owner['user_id']} ({ch}, consented)", why=f"{trig}: {reason}",
                           meta={"source": "machine", "place_id": pid, "trigger": trig, "recipient": owner["user_id"],
                                 "channel": ch, "send_at": send_at.isoformat(timespec="seconds"),
                                 "send_at_local": f"{_clock(send_at.astimezone(ZoneInfo(owner['timezone'])))} for {a_name}",
                                 **({"uplift": {"uplift": dec.uplift, "p_nudge": dec.p_nudge, "p_none": dec.p_none,
                                                "segment": dec.segment, "would_skip": dec.skip, "mode": dec.mode,
                                                "explored": dec.explored}} if dec else {})})
        actions.append(_log(conn, Action(pid, trig, owner["user_id"], outcome, reason, oid), at))
    conn.commit()
    return actions


def _plan_week_one(conn, st: PlaceState, writer: Writer, at: datetime, a_name: str, b_name: str) -> Action:
    """One approval for the whole first week, to both people, only on channels they allowed."""
    pid = st.place["place_id"]
    people = [(u, n) for u, n in ((st.owner, a_name), (st.partner, b_name)) if u is not None]
    lines, plan, skipped = [], [], []
    joined_at = st.first.get("partner_joined", at)
    for trig, day, brief, template in WEEK1:
        day_local = (joined_at + timedelta(days=day)).astimezone(ZoneInfo(st.owner["timezone"]))
        if trig == "week1_movie":   # movie night belongs on the first Friday at least 2 days in
            first = (joined_at + timedelta(days=2)).astimezone(ZoneInfo(st.owner["timezone"]))
            day_local = first + timedelta(days=(4 - first.weekday()) % 7)
        shared = evening_slot(day_local, st.owner["timezone"], st.partner["timezone"] if st.partner else None)
        ctx = {"name": a_name, "partner": b_name, "partner_time": "evening", "partner_moment": "",
               "line": st.place["card_line"]}
        text, _ = _write(writer, brief, template, ctx)
        for user, name in people:
            ch = channel_for(user)
            if ch is None:
                skipped.append(name)
                continue
            # A shared evening if there is one; otherwise each person's own evening,
            # so "tonight" is true for whoever reads it.
            slot = shared or own_evening(day_local, user["timezone"])
            send_at = quiet_until(slot, user["timezone"]) or slot
            plan.append({"trigger": trig, "recipient": user["user_id"], "channel": ch, "text": text,
                         "send_at": send_at.isoformat(timespec="seconds"),
                         "local": f"{name} {send_at.astimezone(ZoneInfo(user['timezone'])).strftime('%a')} "
                                  f"{_clock(send_at.astimezone(ZoneInfo(user['timezone'])))}"})
        lines.append(f"Day {day}: {text}")
    skipped = sorted(set(skipped))
    if not plan:
        _event(conn, "nudge_blocked", st.owner, pid, at, {"trigger": "week_1", "reason": "no_consent"})
        return _log(conn, Action(pid, "week_1", "both", "blocked", "no_consent: neither allowed messages"), at)
    from .ai import Draft
    from . import brand
    body = "\n".join(lines)
    d = Draft("nudge", body, "template" if writer.dry_run else "live", brand.rules_check(lines[0], "nudge"))
    why = (f"week_1: {b_name} joined. One approval schedules {len(plan)} messages, each in the evening for whoever receives it"
           + (f"; not sending to {', '.join(skipped)} (no consent)" if skipped else ""))
    oid = inbox.submit(conn, d, target=f"{a_name} & {b_name} (first-week plan)", why=why,
                       meta={"source": "machine", "place_id": pid, "trigger": "week_1", "plan": plan})
    return _log(conn, Action(pid, "week_1", "both", "drafted", why, oid), at)


# ----------------------------------------------------------------- send
def schedule_approved(conn: sqlite3.Connection) -> int:
    """Turn newly approved machine drafts into scheduled sends."""
    ensure_schema(conn)
    n = 0
    for row in conn.execute("SELECT * FROM outbox WHERE status IN ('approved','edited')"
                            " AND json_extract(meta_json,'$.source')='machine'"
                            " AND id NOT IN (SELECT outbox_id FROM scheduled_sends)").fetchall():
        meta = json.loads(row["meta_json"])
        items = meta.get("plan") or [{"trigger": meta["trigger"], "recipient": meta["recipient"],
                                      "channel": meta["channel"], "text": row["draft"], "send_at": meta["send_at"]}]
        for it in items:
            conn.execute("INSERT INTO scheduled_sends (outbox_id, place_id, recipient, channel, trigger, text, send_at)"
                         " VALUES (?,?,?,?,?,?,?)", (row["id"], meta["place_id"], it["recipient"], it["channel"],
                                                      it["trigger"], it["text"], it["send_at"]))
            n += 1
    conn.commit()
    return n


def send_due(conn: sqlite3.Connection, at: datetime | None = None) -> list[sqlite3.Row]:
    """'Send' everything whose time has come. Simulated: logged as nudge_sent, nothing leaves."""
    ensure_schema(conn)
    at = at or now(conn)
    schedule_approved(conn)
    sent = []
    for s in conn.execute("SELECT * FROM scheduled_sends WHERE status='waiting' AND send_at <= ? ORDER BY send_at",
                          (at.isoformat(timespec="seconds"),)).fetchall():
        user = conn.execute("SELECT * FROM users WHERE user_id=?", (s["recipient"],)).fetchone()
        place = conn.execute("SELECT * FROM places WHERE place_id=?", (s["place_id"],)).fetchone()
        # Last-moment guards: consent can be withdrawn and partners join while a message waits.
        if user is None or channel_for(user) is None:
            conn.execute("UPDATE scheduled_sends SET status='cancelled' WHERE id=?", (s["id"],))
            continue
        if s["trigger"].startswith("seat_") and place["partner_id"]:
            conn.execute("UPDATE scheduled_sends SET status='cancelled' WHERE id=?", (s["id"],))
            continue
        if s["trigger"].startswith("seat_") and at - datetime.fromisoformat(s["send_at"]) > STALE_AFTER:
            # "It's 4 am for them now" is only true for a few hours. Don't send stale words.
            conn.execute("UPDATE scheduled_sends SET status='cancelled' WHERE id=?", (s["id"],))
            continue
        if user["role"] == "B" and place["partner_id"] != user["user_id"]:
            conn.execute("UPDATE scheduled_sends SET status='cancelled' WHERE id=?", (s["id"],))
            continue
        conn.execute("UPDATE scheduled_sends SET status='sent', sent_at=? WHERE id=?", (at.isoformat(timespec="seconds"), s["id"]))
        # Logged at its scheduled moment: that's when the person would have received it,
        # and it keeps each message a distinct event even when a batch goes out together.
        _event(conn, "nudge_sent", user, s["place_id"], datetime.fromisoformat(s["send_at"]),
               {"trigger": s["trigger"], "outbox_id": s["outbox_id"]}, s["channel"])
        sent.append(s)
    # An item is "posted" once all its scheduled messages are out.
    for row in conn.execute("SELECT DISTINCT outbox_id FROM scheduled_sends").fetchall():
        left, out = conn.execute("SELECT SUM(status='waiting'), SUM(status='sent') FROM scheduled_sends WHERE outbox_id=?",
                                 (row[0],)).fetchone()
        status = conn.execute("SELECT status FROM outbox WHERE id=?", (row[0],)).fetchone()[0]
        if not left and out and status in ("approved", "edited"):
            inbox.mark_posted(conn, row[0])
    conn.commit()
    return sent
