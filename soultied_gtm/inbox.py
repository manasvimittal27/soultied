"""The approval inbox: nothing public leaves without the founder saying yes.

The state machine is strict on purpose. "posted" is reachable only from
approved or edited, so no code path can publish an unapproved draft, and
every transition writes a human-readable row to `decisions` (the audit trail
the control room and the judges see).

    pending --approve--> approved --mark_posted--> posted
    pending --edit-----> edited   --mark_posted--> posted
    pending --reject---> rejected
    pending --skip-----> skipped        (machine withdrew it, e.g. stale)
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from typing import Any

from . import brand
from .ai import Draft

ALLOWED: dict[str, set[str]] = {
    "pending": {"approved", "edited", "rejected", "skipped"},
    "approved": {"posted"},
    "edited": {"posted"},
    "rejected": set(),
    "posted": set(),
    "skipped": set(),
}


class TransitionError(ValueError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _log(conn: sqlite3.Connection, item_id: int, kind: str, action: str, reason: str, run_id: str = "live") -> None:
    conn.execute("INSERT INTO decisions (at, trigger, action, reason, run_id) VALUES (?,?,?,?,?)",
                 (_now(), f"outbox:{kind}", action, f"item #{item_id}: {reason}", run_id))


def get(conn: sqlite3.Connection, item_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM outbox WHERE id=?", (item_id,)).fetchone()
    if not row:
        raise KeyError(f"no outbox item #{item_id}")
    return row


def submit(conn: sqlite3.Connection, draft: Draft, *, target: str, why: str,
           meta: dict[str, Any] | None = None, run_id: str = "live") -> int:
    """Queue a machine-written draft for the founder. Always lands as 'pending'."""
    cur = conn.execute(
        "INSERT INTO outbox (kind, target, draft, original_draft, why, brand_pass, brand_reasons, status,"
        " mode, cost_usd, cost_inr, meta_json, created_at, run_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (draft.kind, target, draft.text, draft.text, why, int(draft.verdict.passed),
         json.dumps(draft.verdict.reasons), "pending", draft.mode, round(draft.cost_usd, 6), draft.cost_inr,
         json.dumps({**(meta or {}), "attempts": draft.attempts}), _now(), run_id))
    item_id = cur.lastrowid
    _log(conn, item_id, draft.kind, "submit", f"drafted ({draft.mode}); {why}", run_id)
    conn.commit()
    return item_id


def _move(conn: sqlite3.Connection, item_id: int, to: str, reason: str, **fields: Any) -> sqlite3.Row:
    row = get(conn, item_id)
    if to not in ALLOWED[row["status"]]:
        raise TransitionError(f"item #{item_id} is '{row['status']}'; can't move to '{to}'")
    sets = ", ".join(f"{k}=?" for k in ("status", "decided_at", *fields))
    conn.execute(f"UPDATE outbox SET {sets} WHERE id=?", (to, _now(), *fields.values(), item_id))
    _log(conn, item_id, row["kind"], to, reason, row["run_id"])
    conn.commit()
    return get(conn, item_id)


def approve(conn: sqlite3.Connection, item_id: int, by: str = "founder") -> sqlite3.Row:
    return _move(conn, item_id, "approved", f"approved by {by}")


def edit(conn: sqlite3.Connection, item_id: int, new_text: str, by: str = "founder") -> sqlite3.Row:
    """A human edit is final, but we still re-run the free rules check and keep the
    result, so the founder sees if their edit tripped a brand rule."""
    row = get(conn, item_id)
    text = new_text.strip()
    if not text:
        raise TransitionError("an edit can't be empty; reject the item instead")
    verdict = brand.rules_check(text, row["kind"])
    note = "edit passes brand rules" if verdict.passed else "edit kept despite: " + "; ".join(verdict.reasons)
    return _move(conn, item_id, "edited", f"edited and approved by {by} ({note})",
                 draft=text, brand_pass=int(verdict.passed), brand_reasons=json.dumps(verdict.reasons))


def reject(conn: sqlite3.Connection, item_id: int, reason: str = "", by: str = "founder") -> sqlite3.Row:
    return _move(conn, item_id, "rejected", f"rejected by {by}" + (f": {reason}" if reason else ""))


def skip(conn: sqlite3.Connection, item_id: int, reason: str) -> sqlite3.Row:
    return _move(conn, item_id, "skipped", f"withdrawn by the machine: {reason}")


def mark_posted(conn: sqlite3.Connection, item_id: int,
                note: str = "posted (simulated: nothing was really published)") -> sqlite3.Row:
    """Simulated publish by default. In the demo nothing leaves the laptop. Callers that
    record a real, human action (the founder posted a comment by hand) pass their own note."""
    return _move(conn, item_id, "posted", note)


def pending(conn: sqlite3.Connection, kind: str | None = None) -> list[sqlite3.Row]:
    q, args = "SELECT * FROM outbox WHERE status='pending'", []
    if kind:
        q, args = q + " AND kind=?", [kind]
    return conn.execute(q + " ORDER BY id", args).fetchall()


def summary(conn: sqlite3.Connection) -> dict[str, Any]:
    rows = conn.execute("SELECT status, COUNT(*) n, SUM(cost_inr) inr FROM outbox GROUP BY status").fetchall()
    return {"by_status": {r["status"]: r["n"] for r in rows},
            "cost_inr": round(sum((r["inr"] or 0) for r in rows), 2)}
