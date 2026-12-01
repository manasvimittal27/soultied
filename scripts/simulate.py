"""Generate mock couples and print the funnel, baseline vs machine.

Usage:
    python -m scripts.simulate                     # 300 couples, both scenarios
    python -m scripts.simulate --couples 1000 --seed 7
    python -m scripts.simulate --scenario baseline --export data/events.jsonl
"""
from __future__ import annotations

import argparse
import json
from dataclasses import replace

from soultied_gtm import config, db
from soultied_gtm.funnel import Funnel, compute
from soultied_gtm.simulator import Simulator


def _pct(x: float | None) -> str:
    return "" if x is None else f"{x * 100:5.1f}%"


def print_table(funnels: list[Funnel]) -> None:
    labels = [s[0] for s in funnels[0].steps()]
    header = f"{'Step':<24}" + "".join(f"{f.run_id.split('-')[0]:>20}" for f in funnels)
    if len(funnels) == 2:
        header += f"{'change':>10}"
    print(header)
    print("-" * len(header))
    for i, label in enumerate(labels):
        line = f"{label:<24}"
        for f in funnels:
            _, n, conv = f.steps()[i]
            line += f"{n:>10} {_pct(conv):>9}"
        if len(funnels) == 2:
            a, b = funnels[0].steps()[i][1], funnels[1].steps()[i][1]
            line += f"{(f'{(b - a) / a * 100:+.0f}%' if a else ''):>10}"
        print(line)
    print()
    for f in funnels:
        srcs = "  ".join(f"{k} {v * 100:.0f}%" for k, v in f.seat_by_source.items())
        print(f"[{f.run_id}] second seat {f.second_seat_rate * 100:.1f}% | by source: {srcs}"
              f" | duplicates ignored: {f.duplicates_ignored}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--couples", type=int, default=300)
    ap.add_argument("--weeks", type=int, default=4)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--scenario", choices=["baseline", "machine", "both"], default="both")
    ap.add_argument("--db", default=None, help="SQLite path (default data/soultied.db)")
    ap.add_argument("--export", default=None, help="write the run's events as JSON lines")
    args = ap.parse_args()

    cfg = replace(config.SimConfig(), couples=args.couples, weeks=args.weeks, seed=args.seed)
    scenarios = ["baseline", "machine"] if args.scenario == "both" else [args.scenario]
    with db.session(args.db) as conn:
        funnels = []
        for sc in scenarios:
            run_id = f"{sc}-s{args.seed}-n{args.couples}"
            db.reset_run(conn, run_id)          # deterministic: same args -> same data
            stats = Simulator(conn, cfg).run(sc, run_id)
            print(f"{run_id}: {stats['written']} events written, {stats['duplicate']} duplicates ignored")
            funnels.append(compute(conn, run_id))
            if args.export:
                path = args.export if len(scenarios) == 1 else args.export.replace(".jsonl", f".{sc}.jsonl")
                with open(path, "w") as fh:
                    for row in conn.execute("SELECT * FROM events WHERE run_id=? ORDER BY id", (run_id,)):
                        fh.write(json.dumps({
                            "event": row["event"], "at": row["at"], "place_id": row["place_id"],
                            "user_id": row["user_id"], "country": row["country"], "timezone": row["timezone"],
                            "source": row["source"], "channel": row["channel"],
                            "consent": json.loads(row["consent_json"]),
                            **({"payload": json.loads(row["payload_json"])} if row["payload_json"] != "{}" else {}),
                        }) + "\n")
                print(f"  exported -> {path}")
        print()
        print_table(funnels)
        print("\nMachine numbers are projections from the stated assumptions in config.MachineUplift,"
              "\nnot measured results.")


if __name__ == "__main__":
    main()
