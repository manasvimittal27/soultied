"""Real Instagram posts (data/real_instagram.json): verified shape, links and drafts.

These are real public posts, so the tests check what was actually verified on
2026-12-10 — real instagram.com permalinks, written captions as verified by
direct lookup, no handles stored, and a human-written comment per post (max
25 words, no link, no Soultied mention). They do not assert that the posts
are help-seeking: only 1 of the 5 is a clean help-seeker, and the file says so.
"""
from datetime import datetime, timezone

import pytest

from soultied_gtm import brand, db, instagram
from soultied_gtm.ai import Writer

NOW = datetime(2026, 12, 10, 5, 0, tzinfo=timezone.utc)


@pytest.fixture()
def conn():
    c = db.connect(":memory:")
    db.init_db(c)
    instagram.ensure_schema(c)
    yield c
    c.close()


def test_real_instagram_shape_and_links():
    posts = instagram.RealInstagramSource().fetch()
    assert len(posts) == 5
    assert [p.id for p in posts] == ["ig-r01", "ig-r02", "ig-r03", "ig-r04", "ig-r05"]
    for p in posts:
        assert p.source == "real"
        assert p.permalink.startswith("https://www.instagram.com/")
        assert "sample.invalid" not in p.permalink
        assert p.caption and p.media_type in ("VIDEO", "CAROUSEL_ALBUM", "IMAGE")
        assert p.timestamp.startswith("2026-12-0")
        # No handles are stored anywhere in the real file (ig-r04's handle mention was removed).
        assert "@" not in p.caption


def test_real_instagram_draft_comments():
    posts = instagram.RealInstagramSource().fetch()
    for p in posts:
        assert p.draft_comment, p.id
        assert len(p.draft_comment.split()) <= 25, p.id
        assert len(p.draft_comment) <= 220, p.id
        assert "Soultied" not in p.draft_comment
        assert "http" not in p.draft_comment and "#" not in p.draft_comment
        # Every supplied comment must pass the brand rules for ig_comment.
        verdict = brand.rules_check(p.draft_comment, "ig_comment", p.caption)
        assert verdict.passed, (p.id, verdict.reasons)


def test_real_instagram_run_drafts_all_five(conn):
    rep = instagram.run(conn, "real", writer=Writer(dry_run=True), now=NOW, top_percent=100, fresh=True)
    assert rep.funnel["fetched"] == 5
    drafted = [r for r in rep.results if r.action == "drafted"]
    assert len(drafted) == 5, [(r.post.id, r.action, r.reason) for r in rep.results]
    for r in drafted:
        assert r.recommended == "soft"  # kind comment only; never the reel variant
        assert r.drafts["soft"].text == r.post.draft_comment
        assert r.drafts["soft"].mode == "supplied"
        assert r.outbox_id is not None
    # Nothing is posted by the run: all five wait in the approval inbox.
    assert conn.execute("SELECT COUNT(*) FROM outbox WHERE kind='ig_comment' AND status='pending'").fetchone()[0] == 5
