"""Real Reddit posts (data/real_posts.json): verified shape, links and rules.

These are real public posts, so the tests check what was actually verified on
2026-12-10 — canonical reddit.com links, no usernames, r/LongDistance marked
no-promo — and that the keyword classifier recognises them as long-distance
help-seeking, not as off-topic. They do not assert a full body: the file stores
the excerpt as listed on the mirror used to find them.
"""
from datetime import datetime, timezone

from soultied_gtm import radar

NOW = datetime(2026, 12, 10, 5, 0, tzinfo=timezone.utc)


def test_real_posts_shape_and_links():
    posts = radar.RealSource().fetch()
    assert len(posts) == 4
    assert [p.id for p in posts] == ["r01", "r02", "r03", "r04"]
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


def test_real_posts_classify_as_long_distance():
    posts = {p.id: p for p in radar.RealSource().fetch()}
    clf = radar.KeywordClassifier(NOW)
    intents = {pid: clf.classify(p).intent for pid, p in posts.items()}
    assert intents["r01"] == "watch_together"   # virtual date nights, little communication
    assert intents["r02"] == "ldr_struggle"     # awkward, disconnected, lost chemistry
    assert intents["r03"] == "going_ldr"        # starting long-distance again
    assert intents["r04"] == "going_ldr"        # first days after leaving him
    # And the pipeline must still hold them back as content ideas, not drafts.
    for p in posts.values():
        sig = clf.classify(p)
        assert radar.safety_check(p, sig)[0] == "content_idea"
