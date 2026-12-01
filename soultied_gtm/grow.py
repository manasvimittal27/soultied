"""Stage 3, keep & grow: once both seats are full, help the couple stay, pay fairly, and bring
another couple in. Same machine, same rules gate as Stage 2 (machine.py):

  trigger (product events)  ->  RULES GATE in code: consent per person and channel, quiet hours
  (deferred, never dropped), once per trigger per person (a UNIQUE row in nudge_log), a 30-day
  cool-down on offers  ->  words (AI with a safe template)  ->  approval inbox  ->  send_due.

Three triggers, each tied to a number in the case:
  grow_refer   both kept the fire going 14 days in a row -> "know another couple apart?" with a
               personal link. Word of mouth has the best seat rate (55%), so happy couples are the
               cheapest, best-converting channel Soultied has.
  grow_plus    the couple hit a free limit (3 Netflix/Prime nights a month) -> one Plus offer to the
               couple: one of you pays, you both get it. At most once per 30 days. Never pushy.
  grow_renew   India, monthly Plus, 5 days before it ends -> "nothing renews by itself": a reminder,
               and the yearly plan (Rs 1,199, about 8 months' price) for those who want to keep it.

  grow_back    the went-quiet model (quiet.py) says a still-warm couple is drifting, or they already went
               quiet -> one gentle bring-back letter each: a small thing to do together, picked from what's
               driving their risk (little awake overlap -> a voice note they'll wake up to; one-sided days ->
               a 3-card letter answerable any time; fewer shared days -> one short game or movie night).
               Once per 14 days. It never mentions a prediction, never says who has been less active.

Never: discounts or rewards we don't offer, fake urgency, or messages to anyone without consent.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from . import inbox, machine, quiet
from .ai import Writer

FIRE_DAYS = 14                     # both showed up 14 days in a row
OFFER_COOLDOWN_DAYS = 30
RENEW_NOTICE_DAYS = 5              # a monthly plan lasts 30 days; remind on day 25
SHOW_UP = ("letter_opened", "movie_night")
REFER_BASE = "soultied.app/r/"
BACK_COOLDOWN_DAYS = 14
MIN_DAYS_TOGETHER = 10              # enough history for the model to mean something
IDEAS = {
    "async": "Leave a voice note on your wall tonight; it'll be there when they wake up.",
    "letter": "Today's letter is just 3 quick cards you can each answer whenever you have a minute.",
    "together": "A short game or one movie night this week could be a nice reset.",
}
DRIVER_IDEA = {"overlap": "async", "balance": "letter", "days_since_both": "together", "both_7": "together",
               "streak": "together", "both_prev7": "together", "movies_14": "together"}

BRIEFS = {
    "grow_refer": ("{name} and {partner} have kept their fire going {days} days in a row. Celebrate that warmly in one "
                   "line, then ask lightly whether they know another couple who just went long-distance, and share "
                   "their personal link {link}. No rewards or discounts (we don't offer any). Max 45 words."),
    "grow_plus": ("{name} and {partner} used all {limit} of this month's free movie nights. Offer Soultied Plus once, "
                  "kindly: unlimited nights, one of you pays and you both get it, {price}. {renew_note} No urgency, "
                  "no discount. Say the free nights come back next month. Max 45 words."),
    "grow_back": ("Write a gentle note to {self} from Soultied. Offer exactly this one small idea: {idea} Never say "
                  "anyone has been less active, never compare the two of them, never mention data, tracking or "
                  "predictions. No guilt, no urgency, no product pitch. Max 35 words."),
    "grow_quiet": ("Write a gentle note to {self}: their little room on Soultied is still there whenever they're ready. "
                   "Offer exactly this one small idea: {idea} Never say anyone has been inactive, never compare them, "
                   "never mention data or tracking. No guilt, no urgency. Max 35 words."),
    "grow_renew": ("{name}'s Soultied Plus month ends on {end}. Say plainly that nothing renews by itself and nothing "
                   "will be charged. If they want to keep it, the yearly plan is Rs 1,199, about 8 months' price. "
                   "No pressure. Max 45 words."),
}
TEMPLATES = {
    "grow_refer": ("{days} days of fire, {name} and {partner} 🔥 Know another couple who just went long-distance? "
                   "Your link gives them their own little place, free to start: {link}"),
    "grow_plus": ("That's all {limit} free movie nights this month. Plus gives you both unlimited nights: one of you "
                  "pays, you both get it, {price}. {renew_note}Free nights come back next month either way."),
    "grow_back": "Busy stretch, {self}? Your fire is still warm 🔥 {idea}",
    "grow_quiet": "Your little room is still here whenever you're ready, {self}. {idea}",
    "grow_renew": ("Your Soultied Plus month ends on {end}. Nothing renews by itself, so nothing will be charged. "
                   "If you'd like to keep it, the yearly plan is Rs 1,199, about 8 months' price."),
}


def referral_code(place_id: str) -> str:
    return hashlib.sha256(f"ref:{place_id}".encode()).hexdigest()[:8]


def price_for(country: str) -> tuple[str, str]:
    """(price line, renewal note) from the facts sheet: never invent a price."""
    if country == "IN":
        return "Rs 149 a month or Rs 1,199 a year", "Nothing renews by itself. "
    return "$3.99 a month or $29.99 a year", ""


def fire_streak(conn: sqlite3.Connection, st: machine.PlaceState, at: datetime) -> int:
    """Consecutive days, ending today or yesterday (owner's zone), on which BOTH people showed up."""
    if not st.partner:
        return 0
    tz = ZoneInfo(st.owner["timezone"])
    days: dict[str, set] = {}
    for e in conn.execute(f"SELECT user_id, at FROM events WHERE place_id=? AND event IN ({','.join('?' * len(SHOW_UP))})",
                          (st.place["place_id"], *SHOW_UP)):
        d = datetime.fromisoformat(e["at"]).astimezone(tz).date().isoformat()
        days.setdefault(d, set()).add(e["user_id"])
    both = {d for d, who in days.items() if {st.owner["user_id"], st.partner["user_id"]} <= who}
    today = at.astimezone(tz).date()
    start = today if today.isoformat() in both else today - timedelta(days=1)
    n = 0
    while (start - timedelta(days=n)).isoformat() in both:
        n += 1
    return n


def _events(conn, pid: str, kind: str) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM events WHERE place_id=? AND event=? ORDER BY at", (pid, kind)).fetchall()


def _gate_and_draft(conn, st, writer: Writer, at: datetime, trig: str, key: str, user: sqlite3.Row,
                    ctx: dict, why: str) -> machine.Action | None:
    """The same rules gate as Stage 2, for one person. `key` makes the trigger unique (e.g. per month)."""
    pid = st.place["place_id"]
    if machine._logged(conn, pid, key, user["user_id"]):
        return None
    ch = machine.channel_for(user)
    if ch is None:
        machine._event(conn, "nudge_blocked", user, pid, at, {"trigger": trig, "reason": "no_consent"})
        return machine._log(conn, machine.Action(pid, key, user["user_id"], "blocked",
                                                 f"no_consent: {ctx['self']} didn't allow email or notifications"), at)
    send_at, outcome, reason = at, "drafted", why
    q = machine.quiet_until(at, user["timezone"])
    if q:
        send_at, outcome = q, "deferred"
        reason = (f"quiet_hours: it's {machine._clock(at.astimezone(ZoneInfo(user['timezone'])))} for {ctx['self']}, "
                  f"held until {machine._clock(q.astimezone(ZoneInfo(user['timezone'])))}; {why}")
    text, d = machine._write(writer, BRIEFS[trig], TEMPLATES[trig], ctx)
    oid = inbox.submit(conn, d, target=f"{user['user_id']} ({ch}, consented)", why=f"{trig}: {reason}",
                       meta={"source": "machine", "stage": 3, "place_id": pid, "trigger": trig, "recipient": user["user_id"],
                             "channel": ch, "send_at": send_at.isoformat(timespec="seconds"),
                             "send_at_local": f"{machine._clock(send_at.astimezone(ZoneInfo(user['timezone'])))} for {ctx['self']}"})
    return machine._log(conn, machine.Action(pid, key, user["user_id"], outcome, reason, oid), at)


def grow_actions(conn: sqlite3.Connection, st: machine.PlaceState, writer: Writer, at: datetime,
                 a_name: str, b_name: str) -> list[machine.Action]:
    """Stage 3 for one seated couple. Called from machine.tick once both seats are full."""
    out: list[machine.Action] = []
    if not st.partner:
        return out
    pid = st.place["place_id"]
    people = [(st.owner, a_name, b_name), (st.partner, b_name, a_name)]

    # 1. Referral after a 14-day fire. Once per person, ever.
    streak = fire_streak(conn, st, at)
    if streak >= FIRE_DAYS:
        link = REFER_BASE + referral_code(pid)
        for user, me, other in people:
            ctx = {"name": a_name, "partner": b_name, "self": me, "days": streak, "link": link}
            a = _gate_and_draft(conn, st, writer, at, "grow_refer", "grow_refer", user, ctx,
                                f"both showed up {streak} days in a row; word of mouth seats 55% of partners")
            if a:
                out.append(a)

    # 2. A free limit was hit: one Plus offer to the couple, at most once per 30 days.
    for ev in _events(conn, pid, "limit_reached"):
        t = datetime.fromisoformat(ev["at"]).astimezone(timezone.utc)
        if at - t > timedelta(days=2):
            continue                                   # stale: the moment has passed
        if "plus_started" in st.first:
            break                                      # they already have Plus
        recent = conn.execute("SELECT 1 FROM nudge_log WHERE place_id=? AND trigger LIKE 'grow_plus@%' AND at >= ?",
                              (pid, (at - timedelta(days=OFFER_COOLDOWN_DAYS)).isoformat())).fetchone()
        key = f"grow_plus@{t.date().isoformat()}"
        if recent and not conn.execute("SELECT 1 FROM nudge_log WHERE place_id=? AND trigger=?", (pid, key)).fetchone():
            break                                      # cool-down: an offer went out in the last 30 days
        limit = json.loads(ev["payload_json"] or "{}").get("limit", 3)
        for user, me, other in people:
            price, renew = price_for(user["country"])
            ctx = {"name": me, "partner": other, "self": me, "limit": limit, "price": price, "renew_note": renew}
            a = _gate_and_draft(conn, st, writer, at, "grow_plus", key, user, ctx,
                                f"used all {limit} free movie nights this month; one pays, both get Plus")
            if a:
                out.append(a)
        break

    # 3. Drifting (predicted) or already quiet: one gentle bring-back letter each, at most every 14 days.
    joined = st.first.get("partner_joined")
    recent_back = conn.execute("SELECT 1 FROM nudge_log WHERE place_id=? AND trigger LIKE 'grow_back@%' AND at >= ?",
                               (pid, (at - timedelta(days=BACK_COOLDOWN_DAYS)).isoformat())).fetchone()
    ever_both = fire_streak(conn, st, at) > 0 or conn.execute(
        "SELECT 1 FROM events WHERE place_id=? AND event IN ('letter_opened','movie_night') LIMIT 1", (pid,)).fetchone()
    if joined and at - joined >= timedelta(days=MIN_DAYS_TOGETHER) and not recent_back and ever_both:
        a = quiet.assess(conn, pid, st.owner, st.partner, at)
        if a.at_risk or not a.warm:
            idea = IDEAS[DRIVER_IDEA.get(a.drivers[0][0], "letter") if a.drivers else "letter"]
            trig = "grow_back" if a.warm else "grow_quiet"
            why = (f"drift risk {a.risk:.2f} ≥ {quiet.load().threshold:.2f} while the fire is still warm; "
                   f"drivers: {', '.join(n for n, _ in a.drivers) or 'none'}" if a.warm
                   else "went quiet: no shared day in the last 7 days")
            key = f"grow_back@{at.date().isoformat()}"
            for user, me, other in people:
                act = _gate_and_draft(conn, st, writer, at, trig, key, user, {"self": me, "name": me, "idea": idea}, why)
                if act:
                    out.append(act)

    # 4. India, monthly Plus: nothing renews by itself, so remind the payer before it ends.
    for ev in _events(conn, pid, "plus_started"):
        p = json.loads(ev["payload_json"] or "{}")
        payer = conn.execute("SELECT * FROM users WHERE user_id=?", (ev["user_id"],)).fetchone()
        if not payer or payer["country"] != "IN" or p.get("plan") != "monthly":
            continue
        started = datetime.fromisoformat(ev["at"]).astimezone(timezone.utc)
        ends = started + timedelta(days=30)
        if ends - timedelta(days=RENEW_NOTICE_DAYS) <= at < ends:
            me = a_name if payer["user_id"] == st.owner["user_id"] else b_name
            end_local = ends.astimezone(ZoneInfo(payer["timezone"])).strftime("%a %d %b")
            a = _gate_and_draft(conn, st, writer, at, "grow_renew", f"grow_renew@{started.date().isoformat()}", payer,
                                {"name": me, "self": me, "end": end_local},
                                f"monthly Plus ends {end_local}; India plans never renew by themselves")
            if a:
                out.append(a)
    return out


# ------------------------------------------------------- demo helpers (simulated use)
def simulate_use(conn: sqlite3.Connection, place_id: str, at: datetime, who: tuple[str, ...] = ("owner", "partner")) -> int:
    """People open the day's letter, in their own evening. Stands in for real app use in the demo."""
    place = conn.execute("SELECT * FROM places WHERE place_id=?", (place_id,)).fetchone()
    owner = conn.execute("SELECT timezone FROM users WHERE user_id=?", (place["owner_id"],)).fetchone()
    at = machine.own_evening(at.astimezone(ZoneInfo(owner["timezone"])), owner["timezone"])  # that day, 8 pm
    n = 0
    for i, uid in enumerate((place["owner_id"], place["partner_id"])):
        if not uid or ("owner", "partner")[i] not in who:
            continue
        u = conn.execute("SELECT * FROM users WHERE user_id=?", (uid,)).fetchone()
        joined = conn.execute("SELECT at FROM events WHERE place_id=? AND event='partner_joined' ORDER BY at LIMIT 1",
                              (place_id,)).fetchone()
        week = 1 + max(0, (at - datetime.fromisoformat(joined[0])).days) // 7 if joined else 1
        machine._event(conn, "letter_opened", u, place_id, at + timedelta(minutes=7 * i), {"simulated": True, "week": week})
        n += 1
    conn.commit()
    return n


def simulate_event(conn: sqlite3.Connection, place_id: str, kind: str, at: datetime, payload: dict,
                   who: str = "owner") -> None:
    place = conn.execute("SELECT * FROM places WHERE place_id=?", (place_id,)).fetchone()
    uid = place["owner_id"] if who == "owner" else place["partner_id"]
    u = conn.execute("SELECT * FROM users WHERE user_id=?", (uid,)).fetchone()
    machine._event(conn, kind, u, place_id, at, {**payload, "simulated": True})
    conn.commit()


def latest_seated_place(conn: sqlite3.Connection) -> str | None:
    r = conn.execute("SELECT place_id FROM places WHERE partner_id IS NOT NULL AND run_id='live'"
                     " ORDER BY created_at DESC LIMIT 1").fetchone()
    return r[0] if r else None
