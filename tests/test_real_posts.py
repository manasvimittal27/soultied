"""Real Reddit posts (data/real_posts.json): verified shape, links and rules.

These are real public posts, so the tests check what was actually verified on
2026-12-10 — canonical reddit.com links, no usernames, r/LongDistance marked
no-promo — and that the keyword classifier recognises them as long-distance
help-seeking, not as off-topic. They do not assert a full body: the file stores
the excerpt as listed on the mirror used to find them.
"""
from datetime import datetime, timezone

import pytest

from soultied_gtm import db, radar
from soultied_gtm.ai import Writer

NOW = datetime(2026, 12, 10, 5, 0, tzinfo=timezone.utc)


@pytest.fixture()
def conn():
    c = db.connect(":memory:")
    db.init_db(c)
    c.executescript(radar.SCHEMA)
    yield c
    c.close()


def test_real_posts_shape_and_links():
    posts = radar.RealSource().fetch()
    assert len(posts) == 3
    assert [p.id for p in posts] == ["r02", "r03", "r04"]
    for p in posts:
        assert p.url.startswith("https://www.reddit.com/r/LongDistance/comments/")
        assert "sample.invalid" not in p.url
        assert p.community == "r/LongDistance"
        assert p.title and p.body
        # No usernames are stored anywhere in the real file.
        assert "u/" not in p.url and "u/" not in p.title and "u/" not in p.body


def test_real_posts_are_no_promo_content_ideas():
    # r/LongDistance bans self-promotion, so no reply may be drafted for them.
    posts = radar.RealSource().fetch()
    assert all(not p.self_promo_allowed for p in posts)
    for p in posts:
        assert "2026-12-09" in p.created_at or "2026-12-10" in p.created_at


def test_real_posts_have_help_only_drafts():
    # The drafts are shown on /radar for the founder to copy by hand.
    # Help-only because r/LongDistance is no-promo: no brand, no link,
    # no disclosure line, max 90 words.
    posts = radar.RealSource().fetch()
    for p in posts:
        assert p.draft_reply, p.id
        assert len(p.draft_reply.split()) <= 90, p.id
        assert "Soultied" not in p.draft_reply
        assert "http" not in p.draft_reply
        assert "Full disclosure" not in p.draft_reply


def test_real_posts_classify_as_long_distance():
    posts = {p.id: p for p in radar.RealSource().fetch()}
    clf = radar.KeywordClassifier(NOW)
    intents = {pid: clf.classify(p).intent for pid, p in posts.items()}
    assert intents["r02"] == "ldr_struggle"     # losing our connection, less interested
    assert intents["r03"] == "going_ldr"        # starting long-distance again
    assert intents["r04"] == "going_ldr"        # first days after leaving him
    # And the pipeline must still hold them back as content ideas, not drafts.
    for p in posts.values():
        sig = clf.classify(p)
        assert radar.safety_check(p, sig)[0] == "content_idea"


def test_real_posts_drafts_are_stored_and_not_sent_to_inbox(conn):
    # The help-only draft is stored on the radar row and shown on /radar;
    # it is NOT submitted to the outbox, so nothing is waiting to be posted.
    results = radar.run(conn, radar.RealSource(), top=10, writer=Writer(dry_run=True), now=NOW)
    assert all(r.action == "content_idea" and r.outbox_id is None for r in results)
    rows = conn.execute("SELECT url, draft_reply FROM radar_posts ORDER BY url").fetchall()
    assert len(rows) == 3
    assert all(r[1] for r in rows)
    assert "Soultied" not in " ".join(r[1] for r in rows)
    assert conn.execute("SELECT COUNT(*) FROM outbox").fetchone()[0] == 0
