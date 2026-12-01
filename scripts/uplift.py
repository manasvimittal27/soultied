"""Smarter nudges: train the uplift model and see what it would do.

    python -m scripts.uplift train                    # simulate a randomised nudge experiment, fit, evaluate, save
    python -m scripts.uplift train --min-uplift 0.03  # a looser policy: more nudges, more benefit kept
    python -m scripts.uplift score                    # what the policy says for each empty seat right now

Switch the policy with NUDGE_POLICY in .env: shadow (default, log only) | on (skip low-uplift nudges) | off.
"""
from __future__ import annotations

import argparse

from soultied_gtm import db, machine, uplift


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["train", "score"])
    ap.add_argument("--places", type=int, default=8000)
    ap.add_argument("--seed", type=int, default=11)
    ap.add_argument("--min-uplift", type=float, default=0.05)
    args = ap.parse_args()
    if args.cmd == "train":
        m = uplift.train(args.places, args.seed, args.min_uplift)
        m.metrics["across_seeds"] = uplift.robustness(args.places, args.min_uplift)
        uplift.save(m)
        x = m.metrics
        print(f"Simulated randomised experiment: {m.trained_on['places']} places, half nudged. "
              f"Trained on {m.trained_on['train_places']}, tested on {x['test_places']}.\n")
        print(f"  predicted vs true uplift, correlation   {x['uplift_corr']:.2f}")
        print(f"  Qini area vs random targeting           {x['qini_area_ratio']:.2f}×")
        print(f"\nPolicy: nudge only if predicted uplift ≥ {m.threshold:.0%}")
        print(f"  nudges sent                             {x['share_nudged']:.0%} of places ({x['messages_saved']:.0%} fewer)")
        print(f"  extra joins kept vs nudging everyone    {x['incremental_kept_vs_nudge_all']:.0%}")
        print(f"  'do-not-disturb' owners nudged          {x['do_not_disturb_nudged']} of {x['do_not_disturb_total']} "
              f"(nudging everyone: {x['do_not_disturb_total']})")
        r = x["across_seeds"]
        print(f"\nAcross {len(r['seeds'])} simulated populations (worst – best):")
        print(f"  correlation with true uplift            {r['uplift_corr'][0]:.2f} – {r['uplift_corr'][1]:.2f}")
        print(f"  nudges sent                             {r['share_nudged'][0]:.0%} – {r['share_nudged'][1]:.0%}")
        print(f"  extra joins kept vs nudging everyone    {r['incremental_kept_vs_nudge_all'][0]:.0%} – {r['incremental_kept_vs_nudge_all'][1]:.0%}")
        print(f"  'do-not-disturb' owners still nudged    {r['do_not_disturb_nudged_share'][0]:.0%} – {r['do_not_disturb_nudged_share'][1]:.0%} (everyone: 100%)")
        print("\nIncremental joins when nudging the top X% by predicted uplift (observed, randomised test set):")
        for f, g in x["qini"][1:]:
            print(f"  top {f:>4.0%}  {'█' * max(0, int(g / 4)):<35} {g:+.0f}")
        print(f"\nSaved {uplift.MODEL_PATH}")
        return
    with db.session() as conn:
        machine.ensure_schema(conn)
        at = machine.now(conn)
        print(f"Policy mode: {uplift.POLICY}")
        any_ = False
        for st in machine.load_states(conn):
            if st.joined:
                continue
            any_ = True
            for trig in ("seat_1", "seat_2", "seat_3"):
                d = uplift.decide(st, trig, at, mode=uplift.POLICY if uplift.POLICY != "off" else "shadow")
                print(f"  {st.place['card_title']:<20} {trig}: {d.note}")
        if not any_:
            print("  No empty seats right now.")


if __name__ == "__main__":
    main()
