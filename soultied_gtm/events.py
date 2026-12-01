"""Event model and the one place events enter the system.

Everything (the mock web app, the simulator, later a real webhook) calls
`write_event`. Centralising it is what makes idempotency and validation
guarantees hold everywhere instead of being re-implemented per caller.
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal

# Starter-pack events + the ones our machine adds.
CASE_EVENTS = {
    "signed_up", "place_created", "invite_shared", "partner_joined",
    "letter_opened", "movie_night", "limit_reached", "plus_started", "went_quiet",
}
OUR_EVENTS = {"card_decorated", "invite_opened", "nudge_sent", "nudge_blocked",
              # Stage 1: the free "When are we both awake?" tool
              "tool_used", "card_shared", "optin_given"}
# Machine messages are per person: two people can get one at the same moment.
PER_PERSON_EVENTS = {"nudge_sent", "nudge_blocked"}
# Events that are not about a place (the tool is used before anyone has one).
PLACELESS_EVENTS = {"signed_up", "tool_used", "card_shared", "optin_given"}
VALID_EVENTS = CASE_EVENTS | OUR_EVENTS

WriteResult = Literal["written", "duplicate", "invalid"]


@dataclass
class Event:
    event: str
    at: str                       # ISO 8601 with offset, actor's local time
    user_id: str
    place_id: str | None = None
    country: str | None = None
    timezone: str | None = None
    source: str | None = None
    channel: str | None = None
    consent: dict[str, bool] = field(default_factory=lambda: {"email": False, "push": False})
    payload: dict[str, Any] = field(default_factory=dict)

    @property
    def dedupe_key(self) -> str:
        """Rule 5: same event + place + timestamp = the same event.

        Place-less events (sign-up, the free tool) fall back to user_id.
        """
        scope = self.place_id or f"user:{self.user_id}"
        if self.event in PER_PERSON_EVENTS:
            # The machine can message both partners of one place at the same second.
            scope += f"|{self.user_id}"
        return f"{self.event}|{scope}|{self.at}"

    def to_starter_pack_json(self) -> dict[str, Any]:
        """The exact shape from the case's starter pack (plus payload if any)."""
        d = {
            "event": self.event, "at": self.at, "place_id": self.place_id,
            "user_id": self.user_id, "country": self.country, "timezone": self.timezone,
            "source": self.source, "channel": self.channel, "consent": self.consent,
        }
        if self.payload:
            d["payload"] = self.payload
        return d


def validate(ev: Event) -> str | None:
    """Return a human-readable problem, or None if the event is usable."""
    if ev.event not in VALID_EVENTS:
        return f"unknown event type '{ev.event}'"
    try:
        parsed = datetime.fromisoformat(ev.at)
    except ValueError:
        return f"timestamp '{ev.at}' is not ISO 8601"
    if parsed.tzinfo is None:
        return "timestamp has no UTC offset; time-zone rules need it"
    if not ev.user_id:
        return "missing user_id"
    if ev.event not in PLACELESS_EVENTS and not ev.place_id:
        return f"'{ev.event}' needs a place_id"
    return None


def write_event(
    conn: sqlite3.Connection,
    ev: Event,
    *,
    scenario: str = "live",
    run_id: str = "live",
    commit: bool = True,
) -> WriteResult:
    """Insert an event once. Duplicates and invalid events are logged, never raised.

    Never raising matters: one bad webhook must not stop the machine.
    """
    raw = json.dumps(asdict(ev), sort_keys=True)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    problem = validate(ev)
    if problem:
        conn.execute(
            "INSERT INTO event_rejections (dedupe_key, event, reason, raw_json, logged_at, run_id)"
            " VALUES (?,?,?,?,?,?)",
            (None, ev.event, f"invalid: {problem}", raw, now, run_id),
        )
        if commit:
            conn.commit()
        return "invalid"
    try:
        conn.execute(
            "INSERT INTO events (event, at, place_id, user_id, country, timezone, source, channel,"
            " consent_json, payload_json, scenario, run_id, dedupe_key)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                ev.event, ev.at, ev.place_id, ev.user_id, ev.country, ev.timezone,
                ev.source, ev.channel, json.dumps(ev.consent), json.dumps(ev.payload),
                scenario, run_id, ev.dedupe_key,
            ),
        )
        result: WriteResult = "written"
    except sqlite3.IntegrityError:
        conn.execute(
            "INSERT INTO event_rejections (dedupe_key, event, reason, raw_json, logged_at, run_id)"
            " VALUES (?,?,?,?,?,?)",
            (ev.dedupe_key, ev.event, "duplicate: same event, place and timestamp already stored",
             raw, now, run_id),
        )
        result = "duplicate"
    if commit:
        conn.commit()
    return result
