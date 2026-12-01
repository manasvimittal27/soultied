"""Make on-brand Instagram carousels for the founder to approve.

    python -m scripts.content
    python -m scripts.content --count 3 --theme india_fall_intake
    python -m scripts.content --date 2027-01-03

Themes come from data/moments.json. Each carousel lands in /inbox with its slides.
"""
from __future__ import annotations

import argparse
from datetime import date

from soultied_gtm import content, db
from soultied_gtm.ai import Writer


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--count", type=int, default=3)
    ap.add_argument("--theme", default=None, help="moment id from data/moments.json")
    ap.add_argument("--date", default=None, help="pretend today is YYYY-MM-DD (to preview other seasons)")
    args = ap.parse_args()
    day = date.fromisoformat(args.date) if args.date else None
    writer = Writer()
    print(f"Post maker · {'dry-run' if writer.dry_run else writer.provider + ' ' + writer.draft_model}")
    for m in content.pick_moments(day, args.count, args.theme):
        print(f"  moment: {m['name']}  ({m['angle']})")
    with db.session() as conn:
        ids = content.make_posts(conn, count=args.count, day=day, theme=args.theme, writer=writer)
    if writer.api_error:
        print(f"⚠  API failed, used safe templates instead: {writer.api_error}")
    print(f"\n{len(ids)} carousels ({len(ids) * 3} slides) waiting for approval: #{', #'.join(map(str, ids))}")
    print("Open http://127.0.0.1:8000/inbox to review them. Slides are saved in data/posts/.")


if __name__ == "__main__":
    main()
