"""siddo120's pieces, integrated: the synthetic Reddit day, the distress safety rule it
exposed, and the Excel review sheet (same inbox, same state machine)."""
from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest
from openpyxl import load_workbook

from scripts import make_synthetic, review_sheet
from soultied_gtm import db, inbox, instagram, radar
from soultied_gtm.ai import Draft, Writer
from soultied_gtm.brand import Verdict

NOW = datetime(2026, 11, 29, 7, 0, tzinfo=timezone.utc)


@pytest.fixture()
def conn():
    c = db.connect(":memory:")
    db.init_db(c)
    c.executescript(radar.SCHEMA)
    yield c
    c.close()


# ------------------------------------------------------------ synthetic day
def test_shipped_synthetic_file_matches_the_generator():
    shipped = json.loads(radar.SYNTHETIC_PATH.read_text(encoding="utf-8"))
    assert shipped == json.loads(json.dumps(make_synthetic.generate()))      # reproducible, seed 7
    posts = [p for s in shipped["subreddits"].values() for p in s["posts"]]
    assert len(posts) == 222 and len(shipped["subreddits"]) == 13
    assert all(p["url"].startswith("https://sample.invalid/") for p in posts)  # fictional links only
    assert not any("author" in p for p in posts)                            # no usernames, even fake ones


def test_synthetic_source_rebases_time_and_reads_promo_rules():
    posts = radar.SyntheticSource(now=NOW).fetch()
    assert max(datetime.fromisoformat(p.created_at) for p in posts) == NOW
    open_subs = {p.community for p in posts if p.self_promo_allowed}
    assert open_subs == {"r/NetflixViewingParties"}                          # strict and unknown are not "yes"


def test_synthetic_day_end_to_end_keeps_every_rule(conn):
    results = radar.run(conn, radar.SyntheticSource(now=NOW), top=10, writer=Writer(dry_run=True), now=NOW)
    assert len(results) == 222
    drafted = [r for r in results if r.action == "drafted"]
    assert drafted and all(r.post.self_promo_allowed for r in drafted)       # replies only where allowed
    crisis = [r for r in results if "self harm" in r.post.text.lower()]
    assert crisis and all(r.action == "skipped" and "crisis" in r.action_reason for r in crisis)
    assert not any(r.action == "drafted" and ("minor" in r.signal.flags or "sad_moment" in r.signal.flags)
                   for r in results)
    assert sum(r.action == "content_idea" for r in results) > 20             # questions kept as ideas


# ---------------------------------------------------- distress safety rule
def _post(text):
    return radar.Post("d1", "https://sample.invalid/r/LDR/d1", "r/LDR", NOW.isoformat(), "Long distance", text)


@pytest.mark.parametrize("text", ["my bf is so far away and the dark thoughts are back",
                                  "since she left for Toronto I've been thinking about self-harm again",
                                  "long distance is too much, I want to die"])
def test_distress_is_a_hard_skip_before_any_ai_call(text):
    class Fails:
        def complete(self, **kw):
            raise AssertionError("no AI call should happen for a crisis post")
    sig = radar.LLMClassifier(Writer(client=Fails()), NOW).classify(_post(text))
    assert "distress" in sig.flags and not sig.ai_used
    assert radar.safety_check(_post(text), sig)[0] == "skipped"


def test_ai_can_add_distress_even_without_keywords():
    class Fake:
        def complete(self, **kw):
            return ('{"intent":"ldr_struggle","moment":"none","score":0.9,"flags":["distress"],'
                    '"evidence":"I just can\'t keep going","reason":"crisis"}'), 10, 10
    post = _post("my gf moved to Berlin and honestly I just can't keep going like this")
    sig = radar.LLMClassifier(Writer(client=Fake()), NOW).classify(post)
    assert "distress" in sig.flags and sig.overruled == []                   # accepted, never overruled
    assert radar.safety_check(post, sig) == ("skipped", radar.SKIP_REASONS["distress"])


def test_missing_someone_is_not_distress():
    sig = radar.KeywordClassifier(NOW).classify(_post("missing my boyfriend so much tonight, 9 hours apart"))
    assert "distress" not in sig.flags


def test_instagram_skips_distress_first():
    post = instagram.InstagramPost(id="i1", permalink="https://sample.invalid/p/i1", caption="dark thoughts again", media_type="IMAGE",
                                   timestamp=NOW.isoformat(), hashtag="#ldr")
    sig = radar.Signal("ldr_struggle", "none", 0.9, "", ["distress", "sad_moment"])
    action, key, _ = instagram.ig_safety(None, post, sig, NOW)
    assert (action, key) == ("skipped", "distress")


# ------------------------------------------------------------ review sheet
def _queue(conn, n):
    ids = []
    for i in range(n):
        d = Draft("reply", f"Draft number {i}. Full disclosure: I'm on a student team working on growth ideas for Soultied. soultied.app/tour", "dry_run",
                  Verdict(True, []))
        ids.append(inbox.submit(conn, d, target=f"https://sample.invalid/r/LDR/s{i}", why="test",
                                meta={"community": "r/LDR", "post_excerpt": f"post {i}", "source": "radar"}))
    return ids


def test_sheet_export_has_one_row_per_pending_draft_and_a_dropdown(conn, tmp_path):
    ids = _queue(conn, 3)
    inbox.reject(conn, ids[2], "not this one")
    out, n = review_sheet.export(conn, out=tmp_path / "r.xlsx")
    ws = load_workbook(out)["Review"]
    assert n == 2 and ws.max_row == 3
    assert [c.value for c in ws[1]][:2] == ["id", "kind"] and ws.cell(2, 1).value == ids[0]
    assert ws.data_validations.dataValidation[0].formula1 == '"Approve,Edit,Reject"'


def test_sheet_import_goes_through_the_inbox_state_machine(conn, tmp_path):
    ids = _queue(conn, 5)
    out, _ = review_sheet.export(conn, out=tmp_path / "r.xlsx")
    wb = load_workbook(out)
    ws = wb["Review"]
    ws.cell(2, review_sheet.DECISION_COL, "Approve")
    ws.cell(3, review_sheet.DECISION_COL, "edit")
    ws.cell(3, review_sheet.EDIT_COL, "My own words. Full disclosure: I'm on a student team working on growth ideas for Soultied. soultied.app/tour")
    ws.cell(4, review_sheet.DECISION_COL, "Reject")
    ws.cell(4, review_sheet.REASON_COL, "off-topic")
    ws.cell(5, review_sheet.DECISION_COL, "Edit")                        # but no text: stays pending
    wb.save(out)
    inbox.approve(conn, ids[0])                                         # decided in /inbox meanwhile

    report = review_sheet.import_sheet(conn, out)
    assert report["already handled"] == [f"#{ids[0]}"]
    assert report["edited"] == [f"#{ids[1]}"] and report["rejected"] == [f"#{ids[2]}"]
    assert report["left pending"] == [f"#{ids[4]}"] and len(report["problems"]) == 1
    assert inbox.get(conn, ids[1])["draft"].startswith("My own words")
    assert inbox.get(conn, ids[3])["status"] == "pending"
    assert not conn.execute("SELECT 1 FROM outbox WHERE status='posted'").fetchone()   # never posts
    assert conn.execute("SELECT COUNT(*) FROM decisions WHERE reason LIKE '%founder (sheet)%'").fetchone()[0] == 2
