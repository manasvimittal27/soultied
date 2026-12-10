"""Run the listener (signal radar).

    python -m scripts.radar                      # sample posts, top 10 drafted
    python -m scripts.radar --source real        # real public posts in data/real_posts.json
    python -m scripts.radar --top 5
    python -m scripts.radar --source synthetic   # a busy day: 222 fictional posts, 13 subreddits (by siddo120)
    python -m scripts.radar --source reddit --subs LongDistance studyabroad   # needs .env keys
    python -m scripts.radar --source paste --add URL --title "..." --body "..." --hours-ago 2 --promo-ok
    python -m scripts.radar --source paste       # drafts anything pasted on /radar but not yet handled

Every drafted reply lands in the approval inbox (/inbox). Nothing is posted.
"""
from __future__ import annotations

import argparse
import sys
import time
from collections import Counter
from datetime import datetime, timezone

from soultied_gtm import db, radar
from soultied_gtm.ai import Writer


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--source", choices=["sample", "real", "synthetic", "reddit", "paste"], default="sample")
    ap.add_argument("--add", help="paste mode: a public Reddit post link you read yourself")
    ap.add_argument("--title", default="", help="paste mode: the post's title")
    ap.add_argument("--body", default="", help="paste mode: the post's text")
    ap.add_argument("--hours-ago", type=float, default=1.0, help="paste mode: how long ago it was posted")
    ap.add_argument("--promo-ok", action="store_true",
                    help="paste mode: you checked the community's rules and a disclosed company reply is allowed")
    ap.add_argument("--subs", nargs="*", default=["LongDistance", "studyabroad"])
    ap.add_argument("--top", type=int, default=10)
    ap.add_argument("--fresh", action="store_true", help="forget previously seen posts (demo re-runs)")
    ap.add_argument("--workers", type=int, default=8, help="parallel AI calls")
    args = ap.parse_args()

    # Sample and synthetic posts are frozen at 29 Nov 2026 07:00 UTC so "recent" stays meaningful in demos.
    # Real posts use their real dates (9-10 Dec 2026), so no frozen clock is set for them.
    now = datetime(2026, 11, 29, 7, 0, tzinfo=timezone.utc) if args.source in ("sample", "synthetic") else None
    writer = Writer()
    with db.session() as conn:
        radar.ensure_schema(conn)
        if args.source == "paste":
            source = radar.PasteSource(conn)
            if args.add:
                try:
                    url = source.add(args.add, args.title, args.body, hours_ago=args.hours_ago, promo_ok=args.promo_ok)
                except ValueError as exc:
                    sys.exit(f"Not added: {exc}")
                print(f"Added {url}" + ("" if args.promo_ok else " (rules not confirmed: it will be a content idea, no reply)"))
        elif args.source == "sample":
            source = radar.SampleSource()
        elif args.source == "real":
            source = radar.RealSource()
        elif args.source == "synthetic":
            source = radar.SyntheticSource(now=now)
        else:
            source = radar.RedditSource(args.subs)
        if args.fresh:
            conn.execute("DELETE FROM radar_posts")
            conn.commit()
            n = radar.withdraw_pending(conn)
            if n:
                print(f"Withdrew {n} unapproved drafts from the last run (kept in the audit trail).")
        print(f"Listener starting · {'dry-run' if writer.dry_run else writer.provider + ' (live AI, ' + str(args.workers) + ' calls at a time)'}")

        tty = sys.stdout.isatty()

        def progress(stage: str, i: int, n: int) -> None:
            if not tty and i < n:          # logs and pipes: one line per stage
                return
            bar = "█" * int(20 * i / max(n, 1))
            print(f"\r  {stage:<17} {bar:<20} {i}/{n}", end="" if i < n else "\n", flush=True)

        t0 = time.time()
        results = radar.run(conn, source, top=args.top, writer=writer, now=now,
                            workers=args.workers, progress=progress)
        print(f"  done in {time.time() - t0:.0f}s\n")

    if writer.api_error:
        print(f"⚠  The {writer.provider} API failed, so the machine switched to dry-run and kept going.\n"
              f"   Reason: {writer.api_error}\n   Check the key in .env (OpenAI keys start with 'sk-').\n")
    mode = "keywords (dry-run)" if writer.dry_run and not writer.api_error else (
        "keywords (dry-run after API error)" if writer.api_error else f"{writer.provider} {writer.lint_model}")
    print(f"Listener · source={args.source} · classifier={mode}\n")
    print(f"{'#':<4}{'score':>6}  {'intent':<15}{'moment':<16}{'community':<26}{'action':<13}reason")
    print("-" * 130)
    for r in results:
        print(f"{r.post.id:<4}{r.signal.score:>6.2f}  {r.signal.intent:<15}{r.signal.moment:<16}"
              f"{r.post.community[:25]:<26}{r.action:<13}{r.action_reason}")
    if not results:
        print("No new posts (all seen before). Use --fresh to re-run the demo.")
        return
    c = Counter(r.action for r in results)
    print(f"\n{len(results)} posts · {c['drafted']} replies drafted for approval · {c['below_cut']} below today's cut · "
          f"{c['content_idea']} saved as content ideas · {c['skipped']} skipped")
    a = radar.agreement(results)
    if a["ai_labelled"]:
        print(f"AI labelled {a['ai_labelled']} posts ({a['keyword_only']} decided by free rules) · agreed with the rules on "
              f"{a['rate']:.0%} · {a['overruled_flags']} AI safety flags overruled for lack of evidence")
    print("Approve them at http://127.0.0.1:8000/inbox · see every decision at http://127.0.0.1:8000/radar")


if __name__ == "__main__":
    main()
