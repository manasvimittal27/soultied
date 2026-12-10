"""Stage 1, step 1: the AI writer and the approval inbox."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from soultied_gtm import brand, db, inbox
from soultied_gtm.ai import KINDS, Writer


class FakeClient:
    """Scripted stand-in for Claude: returns the queued answers in order."""

    def __init__(self, answers: list[str]):
        self.answers, self.calls = list(answers), []

    def complete(self, *, model, system, prompt, max_tokens):
        self.calls.append({"model": model, "prompt": prompt})
        return self.answers.pop(0), 400, 120


@pytest.fixture()
def conn():
    c = db.connect(":memory:")
    db.init_db(c)
    yield c
    c.close()


GOOD_REPLY = ("Pick one fixed time that's evening for both of you, and do something together, not just talk. "
              "Full disclosure: I'm on a student team working on growth ideas for Soultied, a shared room for couples apart: soultied.app")
PASS = '{"pass": true, "reasons": []}'


# ---------------------------------------------------------------- brand rules
@pytest.mark.parametrize("text, why", [
    ("Unlock premium features now!!!", "banned phrase"),
    ("Decorate with stitches every day.", "stitches"),
    ("Try After dark tonight.", "After dark"),
    ("Here's a tip. soultied.app and https://x.y", "links"),
])
def test_rules_catch_brand_problems(text, why):
    v = brand.rules_check(text, "nudge")
    assert not v.passed and any(why.lower() in r.lower() for r in v.reasons)


def test_reply_must_disclose_it_is_from_soultied():
    v = brand.rules_check("Pick a fixed evening time. Try soultied.app", "reply")
    assert not v.passed and any("honesty" in r for r in v.reasons)
    assert brand.rules_check(GOOD_REPLY, "reply").passed


def test_dry_run_drafts_all_pass_brand_rules():
    w = Writer(dry_run=True)
    for kind in KINDS:
        d = w.write(kind, {})
        assert d.mode == "dry_run" and d.verdict.passed, (kind, d.verdict.reasons)
        assert "{" not in d.text or kind == "post"           # no raw placeholders left


# ------------------------------------------------------------- writer paths
def test_live_draft_passes_first_time_and_is_billed():
    fake = FakeClient([GOOD_REPLY, PASS])
    d = Writer(client=fake).write("reply", {"post": "moving abroad"})
    assert d.mode == "live" and d.verdict.passed and d.verdict.checked_by == "rules+claude"
    assert len(fake.calls) == 2 and d.tokens_in == 800 and d.cost_usd > 0 and d.cost_inr > 0


def test_failing_draft_is_rewritten_once_with_reasons():
    fake = FakeClient(["Unlock premium love!!!", GOOD_REPLY, PASS])
    d = Writer(client=fake).write("reply", {})
    assert d.mode == "live" and d.verdict.passed
    assert "banned phrase" in fake.calls[1]["prompt"]          # reasons fed back into the rewrite
    assert [a["step"] for a in d.attempts] == ["draft_1", "draft_2"]


def test_two_failures_fall_back_to_safe_template():
    fake = FakeClient(["Unlock it!!!", '{"x":1}', "Still premium!!!"])
    fake.answers = ["Unlock it!!!", "Still premium!!!"]          # both fail the free rules pass
    d = Writer(client=fake).write("reply", {})
    assert d.mode == "template" and d.verdict.passed
    assert d.attempts[-1]["step"] == "fallback_template"


def test_claude_reviewer_can_fail_a_rule_clean_draft():
    fake = FakeClient([GOOD_REPLY, '{"pass": false, "reasons": ["invents a feature"]}',
                       GOOD_REPLY, '{"pass": false, "reasons": ["still invents"]}'])
    d = Writer(client=fake).write("reply", {})
    assert d.mode == "template"


def test_unreadable_review_is_a_fail_not_a_pass():
    fake = FakeClient([GOOD_REPLY, "looks fine to me", GOOD_REPLY, PASS])
    d = Writer(client=fake).write("reply", {})
    assert d.attempts[0]["passed"] is False and d.verdict.passed


# -------------------------------------------------------------------- inbox
def _item(conn, kind="reply"):
    return inbox.submit(conn, Writer(dry_run=True).write(kind, {}), target="https://example.org/p/1",
                        why="test", meta={"post_excerpt": "hi"})


def test_submit_lands_pending_and_is_logged(conn):
    i = _item(conn)
    assert inbox.get(conn, i)["status"] == "pending"
    assert conn.execute("SELECT action FROM decisions").fetchone()[0] == "submit"


def test_cannot_post_without_approval(conn):
    i = _item(conn)
    with pytest.raises(inbox.TransitionError):
        inbox.mark_posted(conn, i)


def test_happy_paths_and_audit_trail(conn):
    a, b, c = _item(conn), _item(conn, "post"), _item(conn, "nudge")
    inbox.approve(conn, a)
    inbox.mark_posted(conn, a)
    inbox.edit(conn, b, "A softer caption about rituals.")
    inbox.reject(conn, c, "too pushy")
    assert [inbox.get(conn, x)["status"] for x in (a, b, c)] == ["posted", "edited", "rejected"]
    assert inbox.get(conn, b)["original_draft"] != inbox.get(conn, b)["draft"]
    actions = [r[0] for r in conn.execute("SELECT action FROM decisions ORDER BY id")]
    assert actions.count("submit") == 3 and {"approved", "posted", "edited", "rejected"} <= set(actions)
    with pytest.raises(inbox.TransitionError):
        inbox.approve(conn, c)                                   # rejected is final


def test_founder_edit_is_rechecked_and_flagged(conn):
    i = _item(conn, "nudge")
    row = inbox.edit(conn, i, "Unlock it now!!!")
    assert row["status"] == "edited" and row["brand_pass"] == 0
    assert "edit kept despite" in conn.execute("SELECT reason FROM decisions ORDER BY id DESC").fetchone()[0]


# --------------------------------------------------------------- /inbox page
def test_inbox_page_and_buttons(tmp_path):
    from soultied_gtm.web import app as webapp
    path = tmp_path / "w.db"

    def override():
        c = db.connect(path)
        db.init_db(c)
        try:
            yield c
        finally:
            c.close()

    webapp.app.dependency_overrides[webapp.get_conn] = override
    try:
        c = db.connect(path)
        db.init_db(c)
        i = _item(c)
        c.close()
        client = TestClient(webapp.app)
        page = client.get("/inbox")
        assert page.status_code == 200 and "1 waiting for you" in page.text and "Approve as is" in page.text
        client.post(f"/inbox/{i}/approve")
        client.post(f"/inbox/{i}/posted")
        c = db.connect(path)
        assert inbox.get(c, i)["status"] == "posted"
        c.close()
        assert "All clear" in client.get("/inbox").text
    finally:
        webapp.app.dependency_overrides.clear()


# ----------------------------------------------------------- provider choice
def test_provider_picks_openai_when_only_openai_key(monkeypatch):
    from soultied_gtm import ai, config
    monkeypatch.setattr(config, "LLM_PROVIDER", "auto")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-not-real")
    assert ai.pick_provider()[0] == "openai"
    w = Writer()                                  # builds the client, makes no network call
    assert w.provider == "openai" and not w.dry_run and w.draft_model == config.MODELS["openai"][0]


def test_no_keys_means_dry_run(monkeypatch):
    from soultied_gtm import ai, config
    monkeypatch.setattr(config, "LLM_PROVIDER", "auto")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert ai.pick_provider()[0] == "dry_run" and Writer().dry_run


def test_empty_model_answer_never_passes():
    fake = FakeClient(["", "", ""])
    d = Writer(client=fake).write("nudge", {})
    assert d.mode == "template"



def test_bad_key_degrades_to_templates_instead_of_crashing():
    class Broken:
        def complete(self, **kw):
            raise RuntimeError("401 Incorrect API key provided")
    w = Writer(client=Broken())
    d = w.write("reply", {})
    assert d.mode == "template" and d.verdict.passed
    assert w.dry_run and "401" in w.api_error
    assert w.write("nudge", {}).mode == "dry_run"          # later calls skip the network entirely


# ---- disclosure: we are a student team, never "the Soultied team" ----
def test_reply_must_use_the_student_team_disclosure():
    from soultied_gtm import brand
    tip = "Pick one fixed evening time for both of you and do something together, not just talk. "
    ok = tip + brand.DISCLOSURE_LINE + " It's a shared room for couples apart: soultied.app/tour"
    assert brand.rules_check(ok, "reply").passed
    for bad in (tip + "I'm on the Soultied team: soultied.app/tour",
                tip + brand.DISCLOSURE_LINE + " Our app has watch parties: soultied.app/tour",
                tip + brand.DISCLOSURE_LINE + " We make a shared room: soultied.app/tour",
                tip + "Soultied is great: soultied.app/tour"):
        assert not brand.rules_check(bad, "reply").passed, bad


def test_every_reply_template_passes_with_the_student_disclosure():
    from soultied_gtm import ai, brand
    texts = [ai.TEMPLATES["reply"]] + [t for (k, _), t in ai.VARIANTS.items() if k == "reply"]
    for t in texts:
        assert brand.DISCLOSURE_LINE in t
        assert brand.rules_check(t, "reply").passed, brand.rules_check(t, "reply").reasons
