"""The went-quiet model: train it, check it, and score live couples.

    python -m scripts.quiet train                      # simulate couples, fit, evaluate, save data/quiet_model.json
    python -m scripts.quiet train --couples 4000 --seed 11
    python -m scripts.quiet score                      # risk for every seated couple right now (machine time)
"""
from __future__ import annotations

import argparse

from soultied_gtm import db, machine, quiet


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["train", "score"])
    ap.add_argument("--couples", type=int, default=2000)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--precision", type=float, default=0.5, help="the threshold keeps at least this precision")
    args = ap.parse_args()
    if args.cmd == "train":
        m = quiet.train(args.couples, args.seed, args.precision)
        quiet.save(m)
        x = m.metrics
        print(f"Trained on {m.trained_on['train_couples']} simulated couples, tested on {m.trained_on['test_couples']} "
              f"({x['test_snapshots']} daily snapshots, {x['positive_rate']:.0%} went quiet within 7 days).\n")
        print(f"                      AUC    precision  recall")
        print(f"  model (risk ≥ {m.threshold:.2f})   {x['auc']:.3f}  {x['precision']:.0%}        {x['recall']:.0%}")
        print(f"  rule ({x['baseline_rule']})  {x['baseline_auc']:.3f}  {x['baseline_precision']:.0%}        {x['baseline_recall']:.0%}")
        print(f"\nOf {x['went_quiet_couples']} test couples that went quiet, {x['caught_before_quiet']:.0%} were flagged while "
              f"their fire was still warm, a median {x['median_days_warning']} days before their last shared day.")
        print("\nWeights (on standardised features; + raises risk):")
        for (name, label), w in sorted(zip(quiet.FEATURES, m.w[1:]), key=lambda t: -abs(t[1])):
            print(f"  {w:+.2f}  {label}")
        print(f"\nSaved {quiet.MODEL_PATH}")
        return
    with db.session() as conn:
        machine.ensure_schema(conn)
        at = machine.now(conn)
        m = quiet.load()
        rows = [s for s in machine.load_states(conn) if s.partner]
        if not rows:
            print("No seated couples yet.")
        for st in rows:
            a = quiet.assess(conn, st.place["place_id"], st.owner, st.partner, at, m)
            state = "AT RISK" if a.at_risk else ("fire out" if not a.warm else "ok")
            print(f"  {st.place['card_title']:<22} risk {a.risk:.2f}  {state:<8} {', '.join(n for n, _ in a.drivers)}")


if __name__ == "__main__":
    main()
