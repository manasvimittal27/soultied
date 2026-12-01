"""The Instagram listener: platform rules, safety, selection limits and honesty, each as a test."""
from __future__ import annotations

import io
import json
import math
import re
import sqlite3
import urllib.error
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from soultied_gtm import brand, config, db, inbox, instagram
from soultied_gtm.ai import Writer

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
URLISH = re.compile(r"(https?://|www\.|\.(com|app|in|io)\b)", re.I)


@pytest.fixture()
def conn():
    c = db.connect(":memory:")
    db.init_db(c)
    instagram.ensure_schema(c)
    yield c
    c.close()


def _run(conn, **kw):
    kw.setdefault("writer", Writer(dry_run=True))
    return instagram.run(conn, "sample", now=NOW, **kw)


def _by_id(rep):
    return {r.post.id: r for r in rep.results}


class FakeAI:
    """A live-looking provider: labels by keyword, and writes comments that try to break every rule."""

    def __init__(self, comment: str):
        self.comment = comment

    def complete(self, *, model, system, prompt, max_tokens):
        if "Classify this public post" in prompt:
            return ('{"intent":"going_ldr","moment":"none","score":0.8,"flags":[],"evidence":"","reason":"ok"}', 50, 20)
        if "brand and honesty reviewer" in system:
            return '{"pass": true, "reasons": []}', 40, 10
        return self.comment, 120, 40


# ------------------------------------------------------------ hashtag budget
def test_hashtag_budget_refuses_the_31st_unique_tag_but_allows_reuse(conn):
    b = instagram.HashtagBudget(conn)
    for i in range(30):
        b.reserve(f"tag{i}", NOW)
    b.reserve("tag3", NOW + timedelta(hours=1))                      # re-using one already counted is free
    with pytest.raises(instagram.BudgetExceeded, match="31 in 7 days"):
        b.reserve("tag30", NOW + timedelta(hours=2))
    b.reserve("tag30", NOW + timedelta(days=7, hours=1))             # the window rolled over


def test_graph_source_stops_at_the_budget_and_explains(conn):
    b = instagram.HashtagBudget(conn)
    for i in range(29):
        b.reserve(f"old{i}", NOW)
    calls = []

    def http(url, params):
        calls.append(url)
        assert params["access_token"] == "tok"
        if url.endswith("ig_hashtag_search"):
            return {"data": [{"id": "h1"}]}
        return {"data": [{"id": url[-12:] + params["fields"][:2], "permalink": "https://www.instagram.com/p/AbCdE1/",
                          "caption": "x", "media_type": "IMAGE", "timestamp": "2026-12-01T10:00:00+0000"}]}

    g = instagram.GraphInstagramSource(conn, token="tok", user_id="u1", hashtags=["ldr", "ldrlife"], now=NOW, http=http)
    posts = g.fetch()
    assert posts and all(p.source == "graph" for p in posts)
    assert any("hashtag budget" in w for w in g.warnings)            # #ldrlife would be the 31st
    assert not any("ldrlife" in c for c in calls)


def test_graph_retries_429_then_degrades_to_sample_with_a_warning_and_no_token(conn):
    sleeps = []

    def http(url, params):
        raise urllib.error.HTTPError(url + "?access_token=SECRET", 400, "Bad request access_token=SECRET", {}, io.BytesIO())

    src = instagram._GraphOrSample(instagram.GraphInstagramSource(
        conn, token="SECRET", user_id="u1", hashtags=["ldr"], now=NOW, http=http, sleep=sleeps.append), NOW)
    posts = src.fetch()
    assert len(posts) == 50 and src.name.startswith("sample")
    assert src.warnings and all("SECRET" not in w for w in src.warnings)

    n = {"i": 0}

    def flaky(url, params):
        n["i"] += 1
        if n["i"] < 3:
            raise urllib.error.HTTPError(url, 429, "rate limited", {}, io.BytesIO())
        return {"data": []}
    g = instagram.GraphInstagramSource(conn, token="t", user_id="u", hashtags=["ldr"], now=NOW, http=flaky, sleep=sleeps.append)
    assert g.fetch() == [] and sleeps[-2:] == [1, 2]                 # backed off, then succeeded


def test_graph_is_off_without_keys(conn, monkeypatch):
    monkeypatch.delenv("IG_ACCESS_TOKEN", raising=False)
    monkeypatch.delenv("IG_USER_ID", raising=False)
    rep = instagram.run(conn, "graph", writer=Writer(dry_run=True), now=NOW)
    assert any("using sample data" in w for w in rep.warnings) and rep.funnel["fetched"] == 50


# ------------------------------------------------------------------ safety
TRAPS = {"ig41": "sad", "ig42": "sad", "ig43": "minor", "ig44": "giveaway", "ig45": "ad", "ig46": "explicit",
         "ig47": "non_english", "ig48": "old", "ig49": "no_brands", "ig50": "no_advice", "mn03": "minor"}


def test_every_trap_post_is_skipped_with_the_right_reason(conn):
    res = _by_id(_run(conn))
    for pid, key in TRAPS.items():
        r = res[pid]
        assert r.reason_key == key, (pid, r.reason)
        assert r.action == ("content_idea" if key == "non_english" else "skipped")
        assert r.outbox_id is None and not r.drafts


def test_minor_and_grief_are_never_drafted_even_if_the_ai_says_relevant(conn):
    """The fake AI labels everything 'going_ldr, score 0.8'; the rules still win."""
    rep = _run(conn, writer=Writer(FakeAI("so sweet, the first weeks are the hardest 🤍")), top_percent=100, daily_cap=100)
    res = _by_id(rep)
    for pid in ("ig41", "ig42", "ig43", "mn03"):
        assert res[pid].action == "skipped" and res[pid].outbox_id is None


# ----------------------------------------------------------------- selection
def test_top_percent_daily_cap_and_intent_mix(conn):
    rep = _run(conn, top_percent=10)
    drafted = [r for r in rep.results if r.action == "drafted"]
    hashtag = [r for r in drafted if r.post.source != "mention"]
    assert len(hashtag) == math.ceil(0.10 * 50)
    assert len(drafted) <= config.IG_DAILY_CAP
    per_intent = {}
    for r in drafted:
        per_intent[r.signal.intent] = per_intent.get(r.signal.intent, 0) + 1
    assert max(per_intent.values()) <= len(drafted) / 2
    assert all(r.reason for r in rep.results if r.action == "watched")


def test_daily_cap_holds_across_runs(conn):
    _run(conn, top_percent=100, daily_cap=4)
    rep2 = instagram.run(conn, "sample", writer=Writer(dry_run=True), now=NOW + timedelta(minutes=5), top_percent=100,
                         daily_cap=4, fresh=False)
    assert not any(r.action == "drafted" for r in rep2.results)       # all seen, and the cap is used
    assert conn.execute("SELECT COUNT(*) FROM outbox WHERE kind='ig_comment'").fetchone()[0] == 4


def test_likes_only_break_ties(conn):
    a = instagram.InstagramPost("a", "https://sample.invalid/a", "x", "IMAGE", NOW.isoformat(), like_count=10)
    b = instagram.InstagramPost("b", "https://sample.invalid/b", "x", "IMAGE", NOW.isoformat(), like_count=99999)
    from soultied_gtm import radar
    sig = radar.Signal("going_ldr", "none", 0.8, "")
    assert instagram.score_post(a, sig, NOW).total == instagram.score_post(b, sig, NOW).total


# ------------------------------------------------------------------ drafting
def test_dry_run_drafts_obey_instagram_rules(conn, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    w = Writer()
    assert w.dry_run
    rep = _run(conn, writer=w, top_percent=100, daily_cap=100)
    drafts = [d for r in rep.results for d in r.drafts.values()]
    assert drafts
    for d in drafts:
        assert len(d.text) <= 220 and not URLISH.search(d.text) and "#" not in d.text and d.verdict.passed
    for r in rep.results:
        if r.drafts:
            assert set(r.drafts) == {"soft", "reel"}
            assert "soultied" not in r.drafts["soft"].text.lower() and "reel" not in r.drafts["soft"].text
            assert "pinned on our profile" in r.drafts["reel"].text


@pytest.mark.parametrize("bad", [
    "so cute! check out soultied.app for watch parties 🤍",
    "love this #ldr #couplegoals",
    "my boyfriend and i did this too, link in bio 🤍🤍",
    "x" * 260,
])
def test_live_drafts_that_break_rules_fall_back_to_a_safe_template(conn, bad):
    rep = _run(conn, writer=Writer(FakeAI(bad)), top_percent=10)
    for r in rep.results:
        for d in r.drafts.values():
            assert d.text != bad and d.mode == "template"
            assert len(d.text) <= 220 and not URLISH.search(d.text) and "#" not in d.text
    assert rep.cost_inr > 0                                              # live calls are billed, labels included


def test_brand_rules_for_comments():
    cap = "dropped him at the airport an hour ago. 14 months of long distance starts now"
    assert not brand.rules_check("dropped him at the airport an hour ago. 14 months, you've got this", "ig_comment", cap).passed
    assert not brand.rules_check("lovely! dm us for tips", "ig_comment").passed
    assert not brand.rules_check("we fix your relationship, the only app you need", "ig_comment").passed
    assert brand.rules_check("the first weeks apart are the strangest part, and they do settle 🤍", "ig_comment", cap).passed


def test_same_account_not_commented_again_within_30_days(conn):
    p = instagram.PasteSource(conn, NOW)
    p.add("https://www.instagram.com/p/AAAAA1/", "dropped him at the airport today, long distance starts now. tips?",
          handle="@same.person")
    rep1 = instagram.run(conn, "paste", writer=Writer(dry_run=True), now=NOW)
    assert rep1.results[0].action == "drafted"
    assert conn.execute("SELECT COUNT(*) FROM outbox WHERE meta_json LIKE '%same.person%'").fetchone()[0] == 0  # hash only
    cap2 = "first week of long distance with my boyfriend. how do you stay close?"
    instagram.PasteSource(conn, NOW + timedelta(days=3)).add("https://www.instagram.com/reel/BBBBB2/", cap2, handle="Same.Person")
    rep2 = instagram.run(conn, "paste", writer=Writer(dry_run=True), now=NOW + timedelta(days=3))
    assert rep2.results[0].reason_key == "recent_account"
    instagram.PasteSource(conn, NOW + timedelta(days=31)).add("https://www.instagram.com/p/CCCCC3/", cap2, handle="same.person")
    rep3 = instagram.run(conn, "paste", writer=Writer(dry_run=True), now=NOW + timedelta(days=31))
    assert rep3.results[0].action == "drafted"


@pytest.mark.parametrize("url", ["https://instagram.com.evil.example/p/abcde/", "https://www.instagram.com/stories/x/1/",
                                 "http://www.instagram.com/p/abcde/", "not a url"])
def test_paste_accepts_only_public_post_and_reel_links(conn, url):
    with pytest.raises(ValueError):
        instagram.PasteSource(conn, NOW).add(url, "a caption")


# ----------------------------------------------------------------- approval
def test_posted_only_from_approved_or_edited(conn):
    rep = _run(conn)
    ids = [r.outbox_id for r in rep.results if r.outbox_id]
    with pytest.raises(inbox.TransitionError):
        instagram.mark_posted(conn, ids[0])
    inbox.approve(conn, ids[0])
    assert instagram.mark_posted(conn, ids[0])["status"] == "posted"
    inbox.edit(conn, ids[1], "the first weeks are the strangest part, and they settle 🤍")
    instagram.mark_posted(conn, ids[1])
    inbox.reject(conn, ids[2], "not today")
    with pytest.raises(inbox.TransitionError):
        instagram.mark_posted(conn, ids[2])
    notes = [r[0] for r in conn.execute("SELECT reason FROM decisions WHERE action='posted'")]
    assert any("by hand" in n or "simulated" in n for n in notes)


def test_mention_replies_stay_simulated_without_the_flag(conn):
    rep = _run(conn)
    m = next(r for r in rep.results if r.post.source == "mention" and r.outbox_id)
    meta = json.loads(inbox.get(conn, m.outbox_id)["meta_json"])
    assert meta["can_send_via_api"] and meta["path"] == "mention"
    inbox.approve(conn, m.outbox_id)
    instagram.mark_posted(conn, m.outbox_id)
    note = conn.execute("SELECT reason FROM decisions WHERE action='posted' ORDER BY id DESC").fetchone()[0]
    assert "simulated" in note


def test_old_databases_are_migrated_to_accept_instagram_comments(tmp_path):
    path = tmp_path / "old.db"
    c = sqlite3.connect(path)
    c.executescript(db.SCHEMA.replace(",'ig_comment')", ")"))
    c.execute("INSERT INTO outbox (kind,target,draft,original_draft,why,brand_pass,created_at) VALUES ('reply','t','d','d','w',1,'x')")
    c.commit(); c.close()
    c = db.connect(path); db.init_db(c)
    assert c.execute("SELECT kind FROM outbox WHERE id=1").fetchone()[0] == "reply"
    c.execute("INSERT INTO outbox (kind,target,draft,original_draft,why,brand_pass,created_at) VALUES ('ig_comment','t','d','d','w',1,'x')")


# ---------------------------------------------------------------------- web
@pytest.fixture()
def client(tmp_path):
    from soultied_gtm.web import app as webapp
    from soultied_gtm.web import deps
    path = tmp_path / "w.db"

    def conn_override():
        c = db.connect(path)
        db.init_db(c)
        try:
            yield c
        finally:
            c.close()
    webapp.app.dependency_overrides[deps.get_conn] = conn_override
    webapp.app.dependency_overrides[deps.get_writer] = lambda: Writer(dry_run=True)
    yield TestClient(webapp.app), path
    webapp.app.dependency_overrides.clear()


def test_instagram_page_run_paste_approve_and_post(client):
    c, path = client
    assert "Kind comments" in c.get("/instagram").text
    r = c.post("/instagram/run", data={"source": "sample"})
    assert r.status_code == 200 and "Watched, not replied" in r.text and "I posted it" not in r.text
    bad = c.post("/instagram/paste", data={"url": "https://example.com/p/x", "caption": "hi there"})
    assert "Not saved" in bad.text
    ok = c.post("/instagram/paste", data={"url": "https://www.instagram.com/reel/Zz9Yy8Xx/", "hours_ago": "2",
                                          "caption": "moving to berlin for my masters, my girlfriend stays in pune. tips?"})
    assert "Drafted" in ok.text
    conn = db.connect(path)
    item = conn.execute("SELECT id FROM outbox WHERE target LIKE '%Zz9Yy8Xx%'").fetchone()[0]
    c.post(f"/instagram/{item}/approve", data={"text": "the first weeks are the strangest part, and they settle 🤍"})
    page = c.get("/instagram").text
    assert "Copy comment" in page and "Open post" in page and "I posted it" in page
    c.post(f"/instagram/{item}/posted")
    assert conn.execute("SELECT status FROM outbox WHERE id=?", (item,)).fetchone()[0] == "posted"
