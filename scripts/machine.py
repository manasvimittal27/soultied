"""Run the Stage 2 machine.

    python -m scripts.machine tick              # look at every place once; draft what's due
    python -m scripts.machine ff 24             # fast-forward 24 hours, then tick and send what's due
    python -m scripts.machine send              # "send" approved messages whose time has come
    python -m scripts.machine status            # the clock, recent decisions, what's scheduled
    python -m scripts.machine reset-clock       # back to real time

Stage 3 demo helpers (they simulate product use, since the mock app has no letters or payments):
    python -m scripts.machine use 14            # both open the daily letter 14 days running, then tick
    python -m scripts.machine limit             # the couple uses all 3 free movie nights, then tick
    python -m scripts.machine plus              # the owner starts monthly Plus (India), then tick
    python -m scripts.machine drift 6           # only one of them shows up, day by day, until the
                                                # went-quiet model flags them and a bring-back letter is drafted

Approve drafts at http://127.0.0.1:8000/inbox (or on Telegram). Nothing really leaves.
"""
from __future__ import annotations

import argparse
from zoneinfo import ZoneInfo

from soultied_gtm import db, machine
from soultied_gtm.ai import Writer

ICON = {"drafted": "✎ drafted", "deferred": "⏸ held", "blocked": "⛔ blocked", "stopped": "■ stopped",
        "withdrawn": "↩ withdrawn", "skipped": "⤼ skipped"}


def show_actions(actions) -> None:
    if not actions:
        print("  nothing due right now")
    for a in actions:
        print(f"  {ICON.get(a.outcome, a.outcome):<12} {a.place_id:<11} {a.trigger:<8} {a.reason}"
              + (f"  → inbox #{a.outbox_id}" if a.outbox_id else ""))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["tick", "ff", "send", "status", "reset-clock", "use", "limit", "plus", "drift"])
    ap.add_argument("hours", nargs="?", type=float, default=24.0)
    args = ap.parse_args()
    with db.session() as conn:
        machine.ensure_schema(conn)
        if args.cmd == "reset-clock":
            machine.reset_clock(conn)
            print("Clock back to real time.")
            return
        if args.cmd == "drift":
            from soultied_gtm import grow, quiet
            pid = grow.latest_seated_place(conn)
            if not pid:
                print("No couple with both seats filled yet. Join as the partner first.")
                return
            days = int(args.hours) if args.hours != 24.0 else 6
            m = quiet.load()
            print(f"Simulating up to {days} days where only the place owner opens the letter "
                  f"(went-quiet model: flag at risk ≥ {m.threshold:.2f})...")
            w = Writer()
            for day in range(1, days + 1):
                grow.simulate_use(conn, pid, machine.now(conn), who=("owner",))
                machine.fast_forward(conn, 24)
                st = next(s for s in machine.load_states(conn) if s.place["place_id"] == pid)
                a = quiet.assess(conn, pid, st.owner, st.partner, machine.now(conn), m)
                bar = "█" * int(a.risk * 30)
                print(f"  day {day}: risk {a.risk:.2f} {bar:<30} {'⚑ at risk' if a.at_risk else ('(fire out: no shared day in 7)' if not a.warm else '')}"
                      f"{'  drivers: ' + ', '.join(n for n, _ in a.drivers) if a.at_risk else ''}")
                acts = machine.tick(conn, writer=w)
                back = [x for x in acts if x.trigger.startswith("grow_back")]
                if back:
                    show_actions(back)
                    break
            return
        if args.cmd in ("use", "limit", "plus"):
            from soultied_gtm import grow
            pid = grow.latest_seated_place(conn)
            if not pid:
                print("No couple with both seats filled yet. Join as the partner first.")
                return
            if args.cmd == "use":
                days = int(args.hours) if args.hours != 24.0 else 14
                print(f"Simulating {days} days of both of you opening the daily letter (stands in for real app use)...")
                for _ in range(days):
                    grow.simulate_use(conn, pid, machine.now(conn))
                    machine.fast_forward(conn, 24)
                st = next(s for s in machine.load_states(conn) if s.place["place_id"] == pid)
                print(f"🔥 Fire streak: {grow.fire_streak(conn, st, machine.now(conn))} days")
            elif args.cmd == "limit":
                grow.simulate_event(conn, pid, "limit_reached", machine.now(conn), {"limit": 3, "what": "movie_nights"})
                print("🎬 The couple used all 3 free movie nights this month (simulated limit_reached event).")
            else:
                grow.simulate_event(conn, pid, "plus_started", machine.now(conn), {"plan": "monthly"})
                print("✨ Plus started, monthly, paid by the place owner (simulated plus_started event).")
            args.cmd = "tick"
        if args.cmd == "ff":
            t = machine.fast_forward(conn, args.hours)
            print(f"⏩ Fast-forwarded {args.hours:g} h. Machine time is now {t:%a %d %b %H:%M} UTC.")
        t = machine.now(conn)
        if args.cmd in ("tick", "ff"):
            w = Writer()
            print(f"Tick at {t:%a %d %b %H:%M} UTC · writer: {'dry-run' if w.dry_run else w.provider}")
            show_actions(machine.tick(conn, writer=w))
            if w.api_error:
                print(f"⚠  API failed, used safe templates instead: {w.api_error}")
        if args.cmd in ("send", "ff"):
            sent = machine.send_due(conn)
            print(f"Sent (simulated): {len(sent)}")
            for s in sent:
                u = conn.execute("SELECT name, timezone FROM users WHERE user_id=?", (s["recipient"],)).fetchone()
                print(f"  ✉ {s['trigger']:<13} to {u['name']} by {s['channel']}: {s['text'][:70]}")
        if args.cmd == "status":
            print(f"Machine time: {t:%a %d %b %H:%M} UTC")
            print("\nRecent decisions:")
            for r in conn.execute("SELECT * FROM nudge_log ORDER BY id DESC LIMIT 12"):
                print(f"  {ICON.get(r['outcome'], r['outcome']):<12} {r['place_id']:<11} {r['trigger']:<8} {r['reason'][:80]}")
            print("\nScheduled:")
            for s in conn.execute("SELECT s.*, u.name, u.timezone FROM scheduled_sends s JOIN users u ON u.user_id=s.recipient"
                                  " ORDER BY send_at LIMIT 20"):
                from datetime import datetime
                local = datetime.fromisoformat(s["send_at"]).astimezone(ZoneInfo(s["timezone"]))
                print(f"  {s['status']:<9} {s['trigger']:<13} {s['name']:<8} {local:%a %H:%M} local  {s['text'][:50]}")


if __name__ == "__main__":
    main()
