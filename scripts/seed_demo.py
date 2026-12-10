"""Load the demo data into an empty database, so a fresh deploy has something to show.

Runs on every boot of the hosted demo (Render's disk is wiped on each restart). It uses the
safe dry-run writer unless an AI key is set, and does nothing if the listener already has posts.

    python -m scripts.seed_demo

Reddit is seeded from REAL public posts (data/real_posts.json, found 2026-12-10),
not the fictional sample posts. The sample file (data/sample_posts.json) is still
in the repo for tests and for local runs with ``python -m scripts.radar --source sample``.
The synthetic 222-post day is no longer seeded on the deployed demo either, so
/radar shows only real posts. Consequence, stated honestly: all three real posts
are r/LongDistance, which bans self-promotion, so they are saved as content ideas
and no reply is drafted for them. The inbox is therefore empty on a fresh deploy
until a real post from a promo-allowed community is added (paste mode on /radar,
or a new entry in data/real_posts.json). A fourth candidate ('What do I do?',
1yh26i2) is held out of the file: two mirror reads showed different excerpts,
the second suggesting fear the relationship is ending, so it needs a full human
read on Reddit before any use.
"""
from __future__ import annotations

from datetime import datetime, timezone

from soultied_gtm import db, instagram, radar
from soultied_gtm.ai import Writer

REAL_NOW = datetime(2026, 12, 10, 5, 0, tzinfo=timezone.utc)   # the real posts' clock (9-10 Dec 2026)


def main() -> None:
    with db.session() as conn:
        radar.ensure_schema(conn)
        if conn.execute("SELECT COUNT(*) FROM radar_posts").fetchone()[0]:
            print("Demo data already loaded; nothing to do.")
            return
        writer = Writer()
        a = radar.run(conn, radar.RealSource(), top=10, writer=writer, now=REAL_NOW)
        ig = instagram.run(conn, "sample", writer=writer, fresh=True)
    mode = "dry-run" if writer.dry_run else writer.provider
    print(f"Seeded ({mode}): {len(a)} real Reddit posts, "
          f"{len(ig.results)} Instagram posts (sample data, still fictional).")


if __name__ == "__main__":
    main()
