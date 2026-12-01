"""Approval inbox from the terminal.

    python -m scripts.inbox demo      # write 4 sample drafts (reply, post, email, nudge)
    python -m scripts.inbox list      # what's waiting
    python -m scripts.inbox approve 3 | reject 3 | posted 3

Uses real Claude if ANTHROPIC_API_KEY is set, otherwise dry-run drafts.
"""
from __future__ import annotations

import argparse
import json

from soultied_gtm import db, inbox
from soultied_gtm.ai import Writer

DEMO = [
    ("reply", "https://www.reddit.com/r/LongDistance/comments/demo1",
     "Public post asks how to stay close after moving abroad for a master's (going_ldr, study_abroad, score 0.91)",
     {"post": "Flying to Toronto for my masters next week, gf stays in Pune. How do we not drift apart?"}),
    ("post", "instagram:@soultied.app",
     "Moment calendar: winter-break goodbyes start in early January",
     {"theme": "winter break goodbyes", "moment": "airport goodbye after the holidays"}),
    ("email", "optin:demo@example.com",
     "Person opted in on the 'When are we both awake?' tool and asked for tips + the tour video",
     {"name_part": " Meera"}),
    ("nudge", "usr_demo_owner (email, consented)",
     "Place built 15 min ago, invite not sent yet; partner's local time is 9 PM",
     {"partner": "Rohan", "partner_time": "9 pm"}),
]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["demo", "list", "approve", "reject", "posted"])
    ap.add_argument("item", nargs="?", type=int)
    args = ap.parse_args()
    with db.session() as conn:
        if args.cmd == "demo":
            w = Writer()
            print(f"Mode: {'dry-run (no API key)' if w.dry_run else 'live Claude'}")
            for kind, target, why, ctx in DEMO:
                d = w.write(kind, ctx)
                item = inbox.submit(conn, d, target=target, why=why, meta={"post_excerpt": ctx.get("post", "")})
                print(f"  #{item} {kind:<6} brand {'pass' if d.verdict.passed else 'FLAG'}  ₹{d.cost_inr:.3f}  {d.mode}")
            if w.api_error:
                print(f"\n⚠  API failed, used safe templates instead: {w.api_error}")
            print("\nOpen http://127.0.0.1:8000/inbox to approve, edit or reject.")
        elif args.cmd == "list":
            for r in inbox.pending(conn):
                print(f"#{r['id']} [{r['kind']}] {r['target']}\n   why: {r['why']}\n   {r['draft'][:140]}...\n")
            print(json.dumps(inbox.summary(conn)))
        else:
            if args.item is None:
                ap.error("give the item number")
            fn = {"approve": inbox.approve, "reject": inbox.reject, "posted": inbox.mark_posted}[args.cmd]
            row = fn(conn, args.item)
            print(f"#{row['id']} is now {row['status']}")


if __name__ == "__main__":
    main()
