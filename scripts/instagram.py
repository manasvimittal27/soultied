"""Run the Instagram listener.

    python -m scripts.instagram --source sample --top-percent 10 --fresh
    python -m scripts.instagram --source real --top-percent 100 --fresh   # real public posts in data/real_instagram.json
    python -m scripts.instagram --source graph          # needs IG_ACCESS_TOKEN + IG_USER_ID (falls back to sample)
    python -m scripts.instagram --source paste          # posts pasted on /instagram

Every comment lands in the approval inbox (/instagram, also /inbox). Nothing is posted:
the founder copies an approved comment and posts it by hand.
"""
from __future__ import annotations

import argparse
import sys
import time
from collections import Counter

from soultied_gtm import config, db, instagram, radar
from soultied_gtm.ai import Writer


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--source", choices=["sample", "real", "graph", "paste"], default="sample")
    ap.add_argument("--top-percent", type=float, default=config.IG_TOP_PERCENT)
    ap.add_argument("--daily-cap", type=int, default=config.IG_DAILY_CAP)
    ap.add_argument("--fresh", action="store_true", help="forget previously seen posts and withdraw unapproved drafts")
    ap.add_argument("--workers", type=int, default=8, help="parallel AI calls")
    ap.add_argument("--show", type=int, default=3, help="print this many best drafts in full")
    args = ap.parse_args()

    writer = Writer()
    tty = sys.stdout.isatty()

    def progress(stage: str, i: int, n: int) -> None:
        if not tty and i < n:
            return
        bar = "█" * int(20 * i / max(n, 1))
        print(f"\r  {stage:<18} {bar:<20} {i}/{n}", end="" if i < n else "\n", flush=True)

    with db.session() as conn:
        print(f"Instagram listener · {'dry-run' if writer.dry_run else writer.provider + ' (live AI, ' + str(args.workers) + ' calls at a time)'}")
        t0 = time.time()
        rep = instagram.run(conn, args.source, top_percent=args.top_percent, daily_cap=args.daily_cap,
                            writer=writer, workers=args.workers, fresh=args.fresh, progress=progress)
        print(f"  done in {time.time() - t0:.0f}s\n")
        for w in rep.warnings:
            print(w)
        print(f"source={rep.source} · {rep.mode} · run {rep.run_id}\n")
        print(f"{'#':<6}{'score':>6}  {'rel':>4} {'new':>4} {'talk':>4}  {'intent':<15}{'where':<27}{'decision':<13}{'₹':>6}  reason")
        print("-" * 140)
        for r in rep.results:
            s = r.score
            cost = sum(d.cost_inr for d in r.drafts.values()) if r.drafts else 0
            where = "@mention" if r.post.source == "mention" else (f"#{r.post.hashtag}" if r.post.hashtag else r.post.source)
            print(f"{r.post.id[:6]:<6}{s.total:>6.2f}  {s.relevance:>4.2f} {s.freshness:>4.2f} {s.conversation:>4.2f}  "
                  f"{r.signal.intent:<15}{where[:26]:<27}{r.action:<13}{cost:>6.2f}  {r.reason}")
        if not rep.results:
            print("No new posts (all seen before). Use --fresh to re-run the demo.")
            return
        c = Counter(r.action for r in rep.results)
        f = rep.funnel
        print(f"\nfetched {f['fetched']} → about LDR {f['ldr']} → safe {f['safe']} → top {args.top_percent:g}% {f['top']} → drafted {f['drafted']}")
        print(f"{c['drafted']} drafted · {c['watched']} watched, not replied · {c['content_idea']} content ideas · {c['skipped']} skipped")
        a = rep.agreement
        if a["ai_labelled"]:
            print(f"AI labelled {a['ai_labelled']} posts ({a['keyword_only']} decided by free rules) · agreed with the rules on "
                  f"{a['rate']:.0%} · {a['overruled_flags']} AI safety flags overruled for lack of evidence")
        else:
            print("Dry-run: every post labelled by the free keyword rules (no AI agreement to report).")
        print(f"AI cost this run: ₹{rep.cost_inr:.2f}")

        best = [r for r in rep.results if r.action == "drafted"][: args.show]
        if best:
            print(f"\nBest {len(best)} drafts:")
        for r in best:
            print(f"\n  [{r.post.id}] score {r.score.total:.2f} · “{r.post.caption[:90]}{'…' if len(r.post.caption) > 90 else ''}”")
            for k in ("soft", "reel"):
                d = r.drafts[k]
                mark = "★" if k == r.recommended else " "
                print(f"   {mark} {k:<4} ({len(d.text)} chars, {d.mode}{'' if d.verdict.passed else ', FLAGGED: ' + '; '.join(d.verdict.reasons)}): {d.text}")
        print("\nApprove at http://127.0.0.1:8000/instagram · copy, open the post, paste, then 'I posted it'.")


if __name__ == "__main__":
    main()
