"""Load the fictional demo data into an empty database, so a fresh deploy has something to show.

Runs on every boot of the hosted demo (Render's disk is wiped on each restart). It uses the
safe dry-run writer unless an AI key is set, and does nothing if the listener already has posts.

    python -m scripts.seed_demo
"""
from __future__ import annotations

from datetime import datetime, timezone

from soultied_gtm import db, instagram, radar
from soultied_gtm.ai import Writer

SAMPLE_NOW = datetime(2026, 11, 29, 7, 0, tzinfo=timezone.utc)   # the sample posts' frozen clock


def main() -> None:
    with db.session() as conn:
        radar.ensure_schema(conn)
        if conn.execute("SELECT COUNT(*) FROM radar_posts").fetchone()[0]:
            print("Demo data already loaded; nothing to do.")
            return
        writer = Writer()
        a = radar.run(conn, radar.SampleSource(), top=10, writer=writer, now=SAMPLE_NOW)
        b = radar.run(conn, radar.SyntheticSource(now=SAMPLE_NOW), top=10, writer=writer, now=SAMPLE_NOW)
        ig = instagram.run(conn, "sample", writer=writer, fresh=True)
    mode = "dry-run" if writer.dry_run else writer.provider
    print(f"Seeded ({mode}): {len(a)} sample + {len(b)} synthetic Reddit posts, "
          f"{len(ig.results)} Instagram posts.")


if __name__ == "__main__":
    main()
