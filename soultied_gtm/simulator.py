"""Mock couples -> starter-pack events.

Design choices worth defending to judges:

* Common random numbers. Couple #i gets the SAME random draws in the baseline
  and the 'machine' scenario. So the population is identical and the machine
  only flips couples who were on the edge. The difference between runs is
  the effect of the assumptions, not noise.
* The baseline reproduces the case's illustrative funnel (74% build, ~43%
  second seat, ~44% back in week 2, ~7% Plus) before we change anything.
* Messy data is injected on purpose (duplicates, no-consent owners, invites
  that land at 3 AM for the partner) so later phases can show the rules firing.
"""
from __future__ import annotations

import hashlib
import random
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from . import config
from .events import Event, write_event

FIRST_NAMES = [
    "Aanya", "Rohan", "Meera", "Kabir", "Isha", "Arjun", "Zara", "Vikram", "Diya", "Neel",
    "Emma", "Liam", "Olivia", "Noah", "Ava", "Ethan", "Mia", "Lucas", "Chloe", "Leo",
    "Hannah", "Jonas", "Lena", "Felix", "Grace", "Oscar", "Ruby", "Jack", "Maya", "Sam",
]
CARD_FRAMES = ["terracotta", "sage", "night", "butter"]
CARD_SCENES = ["night", "meadow", "room"]
CARD_LINES = [
    "Same couch, different cities. Come sit with me.",
    "I made us a little place. There's a spot with your name on it.",
    "I saved you a spot by the fire.",
]
CHANNELS = ["whatsapp", "whatsapp", "whatsapp", "imessage", "copy_link"]
SCENARIOS = ("baseline", "machine")


@dataclass
class Person:
    user_id: str
    name: str
    country: str
    tz: str
    consent: dict[str, bool]


def _clamp(p: float) -> float:
    return max(0.0, min(0.98, p))


def _local(ts_utc: datetime, tz: str) -> str:
    """Render a UTC instant in the actor's local time, as the starter pack does."""
    return ts_utc.astimezone(ZoneInfo(tz)).isoformat(timespec="seconds")


def _pick_weighted(rng: random.Random, weights: dict[str, float]) -> str:
    keys = list(weights)
    return rng.choices(keys, weights=[weights[k] for k in keys], k=1)[0]


def _pick_tz(rng: random.Random, country: str) -> str:
    return rng.choice(config.COUNTRY_TIMEZONES[country])


def _evening_signup(rng: random.Random, start: datetime, weeks: int, tz: str) -> datetime:
    """Most sign-ups happen in the evening, local time."""
    day = rng.randrange(weeks * 7)
    hour = rng.choices(range(24), weights=[1] * 7 + [2] * 10 + [5] * 6 + [2], k=1)[0]
    local_day = (start + timedelta(days=day)).astimezone(ZoneInfo(tz)).replace(
        hour=hour, minute=rng.randrange(60), second=rng.randrange(60), microsecond=0
    )
    return local_day.astimezone(timezone.utc)


def _at_local_hour(ts_utc: datetime, tz: str, hour: int) -> datetime:
    """Move an instant to the given local hour of the same local day in tz."""
    local = ts_utc.astimezone(ZoneInfo(tz)).replace(hour=hour, minute=7, second=0, microsecond=0)
    out = local.astimezone(timezone.utc)
    return out if out >= ts_utc else out + timedelta(days=1)


class Simulator:
    def __init__(self, conn: sqlite3.Connection, cfg: config.SimConfig | None = None):
        self.conn = conn
        self.cfg = cfg or config.SimConfig()
        self.start = datetime.fromisoformat(self.cfg.start)

    # -- public ---------------------------------------------------------------
    def run(self, scenario: str, run_id: str | None = None) -> dict[str, int | str]:
        if scenario not in SCENARIOS:
            raise ValueError(f"scenario must be one of {SCENARIOS}")
        run_id = run_id or f"{scenario}-{uuid.uuid4().hex[:6]}"
        stats = {"run_id": run_id, "written": 0, "duplicate": 0, "invalid": 0}
        forced_night_left = self.cfg.edge.force_night_invites
        for i in range(self.cfg.couples):
            forced = self._couple(i, scenario, run_id, stats, force_night=forced_night_left > 0)
            if forced:
                forced_night_left -= 1
        self.conn.commit()
        return stats

    # -- internals ------------------------------------------------------------
    def _emit(self, ev: Event, scenario: str, run_id: str, stats: dict, dup_roll: float) -> None:
        stats[write_event(self.conn, ev, scenario=scenario, run_id=run_id, commit=False)] += 1
        if dup_roll < self.cfg.edge.duplicate_rate:
            # Same payload delivered twice, like a retried webhook.
            stats[write_event(self.conn, ev, scenario=scenario, run_id=run_id, commit=False)] += 1

    def _person(self, rng: random.Random, uid: str, country: str, consent_rates, no_consent: bool) -> Person:
        consent = {"email": rng.random() < consent_rates.email, "push": rng.random() < consent_rates.push}
        if no_consent:
            consent = {"email": False, "push": False}
        return Person(uid, rng.choice(FIRST_NAMES), country, _pick_tz(rng, country), consent)

    def _couple(self, i: int, scenario: str, run_id: str, stats: dict, force_night: bool) -> bool:
        cfg, up = self.cfg, self.cfg.uplift
        rng = random.Random(f"{cfg.seed}-{i}")
        # Draw every random number up front, in a fixed order, so both scenarios
        # see identical draws (common random numbers).
        u = {k: rng.random() for k in (
            "place", "share", "open", "join", "j72", "week2", "limit", "plus", "decorate", "nocon")}
        delays = {
            "place": rng.uniform(2, 40),            # minutes after sign-up
            "share": rng.lognormvariate(3.0, 1.2),  # minutes after place
            "open": rng.lognormvariate(1.5, 1.0),   # hours after share
            "join72": rng.uniform(0.2, 72),         # hours after open
            "join7d": rng.uniform(72, 168),
            "quiet": rng.uniform(7, 10),            # days
        }
        dup = [rng.random() for _ in range(20)]
        source = _pick_weighted(rng, {k: v["share"] for k, v in config.SOURCES.items()})
        a_country = _pick_weighted(rng, config.COUNTRY_WEIGHTS)
        b_country = _pick_weighted(rng, config.COUNTRY_WEIGHTS) if rng.random() < config.CROSS_BORDER_RATE else a_country
        tag = hashlib.md5(run_id.encode()).hexdigest()[:4]
        a = self._person(rng, f"usr_{tag}{i:04d}a", a_country, cfg.consent, u["nocon"] < cfg.edge.no_consent_rate)
        b = self._person(rng, f"usr_{tag}{i:04d}b", b_country, cfg.consent, False)
        while b.name == a.name:
            b.name = rng.choice(FIRST_NAMES)
        frame, scene, line = rng.choice(CARD_FRAMES), rng.choice(CARD_SCENES), rng.choice(CARD_LINES)
        place_id = f"plc_{tag}{i:04d}"
        token = tag + uuid.UUID(int=rng.getrandbits(128)).hex[:12]

        m = scenario == "machine"
        p_place = config.SIGNUP_TO_PLACE
        p_share = _clamp(config.ASSUMED_PLACE_TO_SHARE * (up.share if m else 1))
        p_open = _clamp(config.ASSUMED_SHARE_TO_OPEN * (up.open if m else 1))
        source_mult = config.SOURCES[source]["seat_rate"] / config.CASE_SECOND_SEAT
        p_join = _clamp(config.DERIVED_OPEN_TO_JOIN * source_mult * (up.join if m else 1))
        p_week2 = _clamp(config.SEATED_TO_WEEK2 * (up.week2 if m else 1))
        p_limit = config.ASSUMED_WEEK2_HITS_LIMIT
        # Keep Plus at ~7.3% of week-2 couples overall, but far likelier after a shared limit.
        p_plus_limit = _clamp(config.WEEK2_TO_PLUS * 0.8 / p_limit * (up.plus if m else 1))
        p_plus_nolimit = _clamp(config.WEEK2_TO_PLUS * 0.2 / (1 - p_limit) * (up.plus if m else 1))

        base = {"country": a.country, "timezone": a.tz, "source": source, "consent": a.consent}
        signup = _evening_signup(rng, self.start, cfg.weeks, a.tz)
        self._save_user(a, "A", source, signup, scenario, run_id)
        self._emit(Event("signed_up", _local(signup, a.tz), a.user_id, None, **base, payload={"role": "A"}),
                   scenario, run_id, stats, dup[0])
        if u["place"] >= p_place:
            return False

        t_place = signup + timedelta(minutes=delays["place"])
        self._save_place(place_id, a.user_id, token, frame, scene, f"{a.name} & {b.name}", line, t_place, scenario, run_id)
        self._emit(Event("place_created", _local(t_place, a.tz), a.user_id, place_id, **base,
                         payload={"partner_timezone_hint": b.tz}), scenario, run_id, stats, dup[1])
        if m and u["decorate"] < 0.7:
            t_dec = t_place + timedelta(minutes=1)
            self._emit(Event("card_decorated", _local(t_dec, a.tz), a.user_id, place_id, **base,
                             payload={"frame": frame, "scene": scene, "line": line}), scenario, run_id, stats, dup[2])

        forced = False
        if u["share"] >= p_share:
            self._quiet(a, place_id, t_place + timedelta(days=delays["quiet"]), base, scenario, run_id, stats, dup[3])
            return False
        t_share = t_place + timedelta(minutes=delays["share"])
        if force_night:
            t_share = _at_local_hour(t_share, b.tz, 3)   # lands at ~3 AM for the partner
            forced = True
        self._emit(Event("invite_shared", _local(t_share, a.tz), a.user_id, place_id, **base,
                         channel=rng.choice(CHANNELS), payload={"forced_night": forced} if forced else {}),
                   scenario, run_id, stats, dup[4])
        if u["open"] >= p_open:
            self._quiet(a, place_id, t_share + timedelta(days=delays["quiet"]), base, scenario, run_id, stats, dup[5])
            return forced
        t_open = t_share + timedelta(hours=delays["open"])
        # The partner is anonymous until they join, so the event belongs to the owner.
        self._emit(Event("invite_opened", _local(t_open, b.tz), a.user_id, place_id, **{**base, "timezone": b.tz},
                         payload={"viewer": "partner"}), scenario, run_id, stats, dup[6])
        if u["join"] >= p_join:
            self._quiet(a, place_id, t_open + timedelta(days=delays["quiet"]), base, scenario, run_id, stats, dup[7])
            return forced

        t_join = t_open + timedelta(hours=delays["join72"] if u["j72"] < config.ASSUMED_JOIN_WITHIN_72H else delays["join7d"])
        b_base = {"country": b.country, "timezone": b.tz, "source": source, "consent": b.consent}
        self._save_user(b, "B", source, t_join, scenario, run_id)
        self.conn.execute("UPDATE places SET partner_id=? WHERE place_id=?", (b.user_id, place_id))
        self._emit(Event("signed_up", _local(t_join, b.tz), b.user_id, None, **b_base, payload={"role": "B", "place_id": place_id}),
                   scenario, run_id, stats, dup[8])
        self._emit(Event("partner_joined", _local(t_join + timedelta(seconds=30), b.tz), b.user_id, place_id, **b_base),
                   scenario, run_id, stats, dup[9])
        self._emit(Event("letter_opened", _local(t_join + timedelta(hours=20), a.tz), a.user_id, place_id, **base,
                         payload={"week": 1, "both": True}), scenario, run_id, stats, dup[10])

        if u["week2"] >= p_week2:
            self._quiet(a, place_id, t_join + timedelta(days=delays["quiet"]), base, scenario, run_id, stats, dup[11])
            return forced
        for k, day in enumerate((8, 10, 12)):
            self._emit(Event("letter_opened", _local(t_join + timedelta(days=day, hours=1), a.tz), a.user_id, place_id,
                             **base, payload={"week": 2, "both": True}), scenario, run_id, stats, dup[12 + k])
        self._emit(Event("movie_night", _local(t_join + timedelta(days=5, hours=3), a.tz), a.user_id, place_id,
                         **base, payload={"minutes": rng.randint(25, 140)}), scenario, run_id, stats, dup[15])
        hit_limit = u["limit"] < p_limit
        if hit_limit:
            self._emit(Event("limit_reached", _local(t_join + timedelta(days=18), a.tz), a.user_id, place_id,
                             **base, payload={"limit": "movie_nights_per_month"}), scenario, run_id, stats, dup[16])
        if u["plus"] < (p_plus_limit if hit_limit else p_plus_nolimit):
            plan = "yearly" if rng.random() < 0.3 else "monthly"
            self._emit(Event("plus_started", _local(t_join + timedelta(days=19), a.tz), a.user_id, place_id,
                             **base, payload={"plan": plan}), scenario, run_id, stats, dup[17])
        return forced

    def _quiet(self, a: Person, place_id: str, when: datetime, base: dict, scenario: str, run_id: str, stats: dict, roll: float) -> None:
        self._emit(Event("went_quiet", _local(when, a.tz), a.user_id, place_id, **base), scenario, run_id, stats, roll)

    def _save_user(self, p: Person, role: str, source: str, at: datetime, scenario: str, run_id: str) -> None:
        self.conn.execute(
            "INSERT OR IGNORE INTO users VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (p.user_id, p.name, role, p.country, p.tz, source, int(p.consent["email"]),
             int(p.consent["push"]), _local(at, p.tz), scenario, run_id),
        )

    def _save_place(self, place_id, owner, token, frame, scene, title, line, at, scenario, run_id) -> None:
        self.conn.execute(
            "INSERT OR IGNORE INTO places (place_id, owner_id, invite_token, card_frame, card_scene,"
            " card_title, card_line, created_at, scenario, run_id) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (place_id, owner, token, frame, scene, title, line, at.isoformat(timespec="seconds"), scenario, run_id),
        )
