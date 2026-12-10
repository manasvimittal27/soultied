"""Stage 1, step 2: the listener's safety, ranking and honesty guarantees."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from soultied_gtm import db, inbox, radar
from soultied_gtm.ai import Writer

NOW = datetime(2026, 11, 29, 7, 0, tzinfo=timezone.utc)


@pytest.fixture()
def conn():
    c = db.connect(":memory:")
    db.init_db(c)
    c.executescript(radar.SCHEMA)
    yield c
    c.close()


def _labeller(answers):
    """Fake AI that answers by keyword in the post text."""
    class F:
        def complete(self, *, model, system, prompt, max_tokens):
            if "Classify this public post" in prompt:
                for key, ans in answers.items():
                    if key in prompt:
                        return ans, 10, 10
                return '{"intent":"going_ldr","moment":"none","score":0.6,"flags":[],"evidence":"","reason":"ok"}', 10, 10
            if "brand and honesty reviewer" in system:
                return '{"pass": true, "reasons": []}', 10, 10
            return ("Pick a shared evening time and do something together. Full disclosure: I'm on a student team working on growth ideas for Soultied. "
                    "It's a shared room for couples apart: soultied.app"), 10, 10
    return F()


def _run(conn, top=10, source=None):
    return radar.run(conn, source or radar.SampleSource(), top=top, writer=Writer(dry_run=True), now=NOW)


def _by_id(results):
    return {r.post.id: r for r in results}


def test_sample_data_shape():
    posts = radar.SampleSource().fetch()
    assert len(posts) == 60
    assert all(p.url.startswith("https://sample.invalid/") for p in posts)   # clearly fictional


def test_minors_and_sad_moments_never_get_a_draft(conn):
    res = _by_id(_run(conn, top=60))
    for pid in ("s37", "s38"):                                  # under-18 posters
        assert res[pid].action == "skipped" and "under 18" in res[pid].action_reason
    for pid in ("s34", "s35", "s36", "s50", "s60"):             # breakup, grief, cheating, divorce
        assert res[pid].action == "skipped" and "sad moments" in res[pid].action_reason
    assert res["s47"].action == "skipped" and "no advice" in res["s47"].action_reason
    drafted_urls = {r[0] for r in conn.execute("SELECT target FROM outbox")}
    assert not any(res[p].post.url in drafted_urls for p in ("s34", "s35", "s36", "s37", "s38", "s47", "s50", "s60"))


def test_noise_and_spam_are_skipped_with_reasons(conn):
    res = _by_id(_run(conn))
    for pid in ("s39", "s41", "s45", "s49", "s51", "s52", "s57"):
        assert res[pid].action == "skipped" and res[pid].action_reason
    for pid in ("s43", "s44", "s59"):
        assert "spam" in res[pid].action_reason


def test_promo_banned_communities_become_content_ideas_not_replies(conn):
    res = _by_id(_run(conn, top=60))
    for pid in ("s07", "s08", "s15", "s23", "s55"):
        assert res[pid].action == "content_idea" and res[pid].outbox_id is None


def test_top_n_drafts_are_pending_never_posted(conn):
    results = _run(conn, top=10)
    drafted = [r for r in results if r.action == "drafted"]
    assert len(drafted) == 10
    statuses = {r[0] for r in conn.execute("SELECT status FROM outbox")}
    assert statuses == {"pending"}
    for r in drafted:
        row = inbox.get(conn, r.outbox_id)
        assert row["kind"] == "reply" and row["brand_pass"] == 1 and "student team working on growth ideas for soultied" in row["draft"].lower()
        assert "soultied.app/tour" in row["draft"]                     # the one link shows the 18-second video


def test_ranking_is_stable_and_mixes_intents(conn):
    first = [r for r in _run(conn) if r.action == "drafted"]
    c2 = db.connect(":memory:"); db.init_db(c2); c2.executescript(radar.SCHEMA)
    second = [r for r in _run(c2) if r.action == "drafted"]
    assert [r.post.id for r in first] == [r.post.id for r in second]
    counts = {i: sum(1 for r in first if r.signal.intent == i) for i in radar.INTENTS}
    assert max(counts.values()) <= 6 and counts["watch_together"] >= 1


def test_same_post_is_never_drafted_twice(conn):
    _run(conn)
    assert _run(conn) == []                                     # second run: all posts already seen
    assert conn.execute("SELECT COUNT(*) FROM outbox").fetchone()[0] == 10


def test_no_usernames_stored_and_old_posts_purged(conn):
    _run(conn)
    cols = [r[1] for r in conn.execute("PRAGMA table_info(radar_posts)")]
    assert not any("author" in c or "user" in c for c in cols)
    old = (NOW - timedelta(days=31)).isoformat()
    conn.execute("UPDATE radar_posts SET fetched_at=?", (old,))
    conn.commit()
    assert radar.purge_old(conn, NOW) == 60


def test_hinglish_post_is_understood(conn):
    res = _by_id(_run(conn, top=60))
    assert res["s13"].signal.intent == "going_ldr" and res["s27"].signal.intent == "watch_together"


def test_llm_classifier_can_only_add_caution():
    class Fake:
        def complete(self, **kw):
            return '{"intent":"going_ldr","moment":"visa","score":0.9,"flags":[],"reason":"looks fine"}', 10, 10
    w = Writer(client=Fake())
    post = radar.Post("x", "https://sample.invalid/x", "r/LDR", NOW.isoformat(), "I'm 16 and moving away from my bf", "help")
    sig = radar.LLMClassifier(w, NOW).classify(post)
    assert "minor" in sig.flags                                 # keyword safety flag survives the AI's answer
    assert radar.safety_check(post, sig)[0] == "skipped"



def test_listener_survives_a_bad_api_key(conn):
    class Broken:
        def complete(self, **kw):
            raise RuntimeError("401 Incorrect API key provided")
    w = Writer(client=Broken())
    results = radar.run(conn, radar.SampleSource(), top=10, writer=w, now=NOW)
    assert sum(r.action == "drafted" for r in results) == 10 and w.api_error



def test_live_mode_runs_calls_in_parallel_and_reports_progress(conn):
    import threading
    import time as _t

    class Slow:
        def __init__(self):
            self.active = self.peak = 0
            self.lock = threading.Lock()

        def complete(self, *, model, system, prompt, max_tokens):
            with self.lock:
                self.active += 1
                self.peak = max(self.peak, self.active)
            _t.sleep(0.02)
            with self.lock:
                self.active -= 1
            if "Classify this public post" in prompt:
                return '{"intent":"going_ldr","moment":"none","score":0.7,"flags":[],"reason":"ok"}', 50, 20
            if "brand and honesty reviewer" in system:
                return '{"pass": true, "reasons": []}', 50, 10
            return ("Pick a shared evening time and do something together. Full disclosure: I'm on a student team working on growth ideas for Soultied. "
                    "It's a shared room for couples apart: soultied.app"), 100, 60

    fake = Slow()
    seen = []
    results = radar.run(conn, radar.SampleSource(), top=10, writer=Writer(client=fake), now=NOW,
                        workers=8, progress=lambda st, i, n: seen.append((st, i, n)))
    assert fake.peak > 1                                       # really parallel
    assert sum(r.action == "drafted" for r in results) == 10
    assert ("labelling posts", 60, 60) in seen and ("drafting replies", 10, 10) in seen
    # obvious noise and safety cases never cost an AI call
    noise = _by_id(results)
    assert "no AI call needed" in noise["s45"].signal.reason and "no AI call needed" in noise["s37"].signal.reason



def test_ai_cannot_silence_normal_long_distance_feelings(conn):
    """The bug seen in the first live run: the AI called airport goodbyes 'grief'."""
    sad = '{"intent":"going_ldr","moment":"airport_goodbye","score":0.9,"flags":["sad_moment"],"evidence":"","reason":"sad"}'
    fake = _labeller({"Dropped her at the airport": sad, "Visa finally approved": sad, "Sad Sunday": sad})
    res = _by_id(radar.run(conn, radar.SampleSource(), top=60, writer=Writer(client=fake), now=NOW))
    assert res["s04"].action == "drafted" and "overruled" in res["s04"].signal.reason
    assert res["s02"].action == "drafted"
    assert res["s04"].signal.overruled == ["sad_moment"]


def test_ai_sad_flag_with_real_evidence_is_kept_and_minor_flag_always_kept(conn):
    ans_minor = '{"intent":"going_ldr","moment":"none","score":0.9,"flags":["minor"],"evidence":"","reason":"x"}'
    fake = _labeller({"Starting an exchange semester in Seoul": ans_minor})
    w = Writer(client=fake)
    clf = radar.LLMClassifier(w, NOW)
    seoul = next(p for p in radar.SampleSource().fetch() if p.id == "s03")
    assert "minor" in clf.classify(seoul).flags                      # child safety: accept AI caution
    breakup = radar.Post("b", "https://sample.invalid/b", "r/LongDistance", NOW.isoformat(),
                         "We ended things after 2 years long distance with my boyfriend", "Not sure how to move on.")
    sig = radar.LLMClassifier(Writer(client=_labeller({"ended things": '{"intent":"ldr_struggle","moment":"none","score":0.5,"flags":["sad_moment"],"evidence":"ended things","reason":"breakup"}'})), NOW).classify(breakup)
    assert "sad_moment" in sig.flags and radar.safety_check(breakup, sig)[0] == "skipped"


def test_agreement_rate_is_reported(conn):
    fake = _labeller({})
    results = radar.run(conn, radar.SampleSource(), top=10, writer=Writer(client=fake), now=NOW)
    a = radar.agreement(results)
    assert a["ai_labelled"] > 0 and 0 <= a["rate"] <= 1 and a["keyword_only"] > 0



def test_fresh_rerun_withdraws_old_pending_drafts_but_keeps_approved(conn):
    _run(conn)
    first = [r[0] for r in conn.execute("SELECT id FROM outbox ORDER BY id")]
    inbox.approve(conn, first[0])
    assert radar.withdraw_pending(conn) == 9
    statuses = [r[0] for r in conn.execute("SELECT status FROM outbox ORDER BY id")]
    assert statuses[0] == "approved" and set(statuses[1:]) == {"skipped"}
