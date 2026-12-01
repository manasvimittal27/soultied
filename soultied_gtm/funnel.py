"""Funnel metrics, computed only from events.

Computing from the event log (not from simulator internals) means the same
code will measure the real product the day Soultied sends real events.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime

from . import config


@dataclass
class Funnel:
    run_id: str
    signups: int
    places: int
    shared: int
    opened: int
    joined: int
    joined_72h: int
    week2: int
    plus: int
    duplicates_ignored: int
    seat_by_source: dict[str, float]

    @property
    def second_seat_rate(self) -> float:
        return self.joined / self.places if self.places else 0.0

    def steps(self) -> list[tuple[str, int, float | None]]:
        """(label, count, conversion from the previous step)."""
        rows = [
            ("Signed up (A)", self.signups),
            ("Built a place", self.places),
            ("Invite shared", self.shared),
            ("Invite opened", self.opened),
            ("Partner joined (7d)", self.joined),
            ("  of which within 72h", self.joined_72h),
            ("Both back in week 2", self.week2),
            ("Plus within 30 days", self.plus),
        ]
        out: list[tuple[str, int, float | None]] = []
        prev = None
        for label, n in rows:
            if label.startswith("  "):
                out.append((label, n, n / self.joined if self.joined else None))
                continue
            out.append((label, n, (n / prev) if prev else None))
            prev = n
        return out


def _distinct_places(conn: sqlite3.Connection, run_id: str, event: str, extra: str = "") -> int:
    q = f"SELECT COUNT(DISTINCT place_id) FROM events WHERE run_id=? AND event=? {extra}"
    return conn.execute(q, (run_id, event)).fetchone()[0]


def compute(conn: sqlite3.Connection, run_id: str) -> Funnel:
    signups = conn.execute(
        "SELECT COUNT(*) FROM events WHERE run_id=? AND event='signed_up'"
        " AND json_extract(payload_json,'$.role')='A'", (run_id,)).fetchone()[0]
    joined_72h = 0
    for row in conn.execute(
        "SELECT p.at AS placed, j.at AS joined FROM events p JOIN events j"
        " ON p.place_id=j.place_id AND p.run_id=j.run_id"
        " WHERE p.run_id=? AND p.event='place_created' AND j.event='partner_joined'", (run_id,)):
        hours = (datetime.fromisoformat(row["joined"]) - datetime.fromisoformat(row["placed"])).total_seconds() / 3600
        joined_72h += hours <= 72

    seat_by_source: dict[str, float] = {}
    for src in config.SOURCES:
        built = conn.execute(
            "SELECT COUNT(DISTINCT place_id) FROM events WHERE run_id=? AND event='place_created' AND source=?",
            (run_id, src)).fetchone()[0]
        got = conn.execute(
            "SELECT COUNT(DISTINCT p.place_id) FROM events p JOIN events j ON p.place_id=j.place_id"
            " AND p.run_id=j.run_id WHERE p.run_id=? AND p.event='place_created' AND p.source=?"
            " AND j.event='partner_joined'", (run_id, src)).fetchone()[0]
        seat_by_source[src] = got / built if built else 0.0

    return Funnel(
        run_id=run_id,
        signups=signups,
        places=_distinct_places(conn, run_id, "place_created"),
        shared=_distinct_places(conn, run_id, "invite_shared"),
        opened=_distinct_places(conn, run_id, "invite_opened"),
        joined=_distinct_places(conn, run_id, "partner_joined"),
        joined_72h=joined_72h,
        week2=_distinct_places(conn, run_id, "letter_opened", "AND json_extract(payload_json,'$.week')=2"),
        plus=_distinct_places(conn, run_id, "plus_started"),
        duplicates_ignored=conn.execute(
            "SELECT COUNT(*) FROM event_rejections WHERE run_id=? AND reason LIKE 'duplicate%'",
            (run_id,)).fetchone()[0],
        seat_by_source=seat_by_source,
    )
