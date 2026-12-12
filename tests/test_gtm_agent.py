"""The GTM Agent tab (siddo120's agent, merged): honest Reddit drafts, and a read-only showcase page."""
from __future__ import annotations

import json
import re

import pytest
from fastapi.testclient import TestClient

from gtm_agent.src import gen_reddit as gr
from soultied_gtm import config

SNAP = config.ROOT / "data" / "gtm_agent" / "showcase.json"


# ------------------------------------------------------------------ honesty rules ---
@pytest.mark.parametrize("text", [
    "Teleparty is great. My boyfriend and I use it every Friday.",
    "What worked for us was Stardew Valley on Sundays.",
    "We use Soultied for movie nights.",
    "Try Rave, it's free. https://rave.io",
    "I'm on the Soultied team and our app does this.",
])
def test_honesty_check_rejects_fake_experience_links_and_staff_claims(text):
    assert not gr.honesty_check(text, brandable=True)["passed"]


def test_soultied_may_only_appear_inside_the_disclosure():
    plain = "Teleparty syncs Netflix; Stardew Valley is a gentle co-op game for two."
    assert gr.honesty_check(plain, brandable=True)["passed"]
    assert gr.honesty_check(plain + " " + gr.DISCLOSURE, brandable=True)["passed"]
    assert not gr.honesty_check(plain + " Soultied does both in one room.", brandable=True)["passed"]
    assert not gr.honesty_check(plain + " Soultied does both. " + gr.DISCLOSURE, brandable=True)["passed"]


def test_empathy_categories_carry_no_brand_even_disclosed():
    text = "That flat feeling is common; one small daily ritual helps. " + gr.DISCLOSURE
    assert not gr.honesty_check(text, brandable=False)["passed"]


def test_offline_drafts_are_replies_only_honest_and_disclosed(tmp_path, monkeypatch):
    monkeypatch.setattr(gr.C, "EXPORT_DIR", tmp_path)
    monkeypatch.setattr(gr.C, "ensure_dirs", lambda: None)
    rows = gr.run(per_category=1, use_llm=False)
    assert len(rows) == len(gr.CATEGORIES)
    for r in rows:
        assert r["Honesty"] == "PASS" and r["AEO"] == "PASS"
        assert r["Voice"] == "student team (disclosed)"
        assert "never start one" in r["Thread to look for"]
        brandable = gr.CATEGORIES[r["Content Category"]]["brandable"]
        mentions = len(re.findall("soultied", r["Reply draft"], re.I))
        assert mentions == (1 if brandable else 0)
        if brandable:
            assert gr.DISCLOSURE in r["Reply draft"]
    assert not any("Content" == k or "Persona" == k for k in rows[0])   # no seed post, no persona


def test_no_persona_or_seed_post_code_was_brought_over():
    src = config.ROOT / "gtm_agent" / "src"
    for gone in ("personas.py", "persona_intake.py", "generate_posts.py", "generate_comments.py"):
        assert not (src / gone).exists()
    assert not (config.ROOT / "gtm_agent" / "personas").exists()
    code = (src / "gen_reddit.py").read_text()
    assert "POST_SYSTEM" not in code and "load_all" not in code


# ------------------------------------------------------------------ the console tab ---
@pytest.fixture()
def client():
    from soultied_gtm.web import app as webapp
    return TestClient(webapp.app)


def test_snapshot_is_committed_and_every_reply_in_it_is_honest():
    s = json.loads(SNAP.read_text())
    assert s["credit"]["author"] == "siddo120"
    assert s["counts"]["replies"] == s["counts"]["replies_honest"]
    for r in s["replies"]:
        assert r["Honesty"] == "PASS"
        if "soultied" in r["Reply draft"].lower():
            assert gr.DISCLOSURE in r["Reply draft"]


def test_gtm_agent_page_shows_the_run_with_credit_and_the_nav_tab(client):
    html = client.get("/gtm-agent").text
    assert html.count('class="console-nav"') == 1
    assert re.search(r'href="/gtm-agent" class="on"', html)
    assert "siddo120" in html and "pull/1" in html
    for part in ("Keywords people search", "The content plan", "Blog drafts", "Reddit reply drafts",
                 "What we changed", "Full disclosure: I&#39;m on a student team"):
        assert part in html


def test_blog_drafts_are_served_only_by_known_slug(client):
    s = json.loads(SNAP.read_text())
    slug = s["articles"][0]["slug"]
    ok = client.get(f"/gtm-agent/blog/{slug}")
    assert ok.status_code == 200 and "text/html" in ok.headers["content-type"]
    assert client.get("/gtm-agent/blog/nope").status_code == 404
    assert client.get("/gtm-agent/blog/..%2F..%2Fshowcase").status_code == 404


def test_gtm_agent_tab_is_in_every_console_nav(client):
    for url in ("/demo", "/control", "/radar", "/inbox"):
        assert 'href="/gtm-agent"' in client.get(url).text


def test_agents_video_is_on_the_gtm_page_and_served(client):
    html = client.get("/gtm-agent").text
    assert "/media/video/soultied_agents_at_work.mp4" in html and "mock data" in html
    r = client.get("/media/video/soultied_agents_at_work.mp4", headers={"Range": "bytes=0-99"})
    assert r.status_code in (200, 206)
    assert 'href="/gtm-agent#agents-video"' in client.get("/demo").text
