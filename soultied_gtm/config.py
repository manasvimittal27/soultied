"""Central configuration.

Every number here is either (a) copied from the case's ILLUSTRATIVE data, or
(b) an explicit ASSUMPTION we make and defend in the deck. Keeping them in one
place means the impact estimate is auditable: change an assumption, re-run,
and the whole funnel moves with it.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

try:  # keys live in .env, never in code
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
except ImportError:  # pragma: no cover
    pass
DATA_DIR = ROOT / "data"
DB_PATH = Path(os.getenv("SOULTIED_DB", DATA_DIR / "soultied.db"))

# --- Case data (illustrative, 8-week appendix) --------------------------------
# signup -> place built: 1,464 / 1,968
SIGNUP_TO_PLACE = 0.744
# place -> partner joined within 7 days: 624 / 1,464
CASE_SECOND_SEAT = 0.426
# seated couple -> both back in week 2: 274 / 624
SEATED_TO_WEEK2 = 0.439
# week-2 couple -> Plus within 30 days: 20 / 274
WEEK2_TO_PLUS = 0.073

# Share of sign-ups and second-seat rate per source (case appendix).
SOURCES: dict[str, dict[str, float]] = {
    "search":       {"share": 0.28, "seat_rate": 0.38},
    "instagram":    {"share": 0.21, "seat_rate": 0.41},
    "reddit":       {"share": 0.17, "seat_rate": 0.49},
    "product_hunt": {"share": 0.14, "seat_rate": 0.27},
    "direct":       {"share": 0.20, "seat_rate": 0.55},
}

# --- Our assumptions: how the empty seat splits ------------------------------
# The case only gives place -> partner joined. We split it into three steps so
# the machine can target each leak separately. Product of the three ~= 0.426.
ASSUMED_PLACE_TO_SHARE = 0.70   # A actually sends the invite
ASSUMED_SHARE_TO_OPEN = 0.75    # B opens the link
# B joins after opening: derived so the baseline reproduces the case's 42.6%.
DERIVED_OPEN_TO_JOIN = CASE_SECOND_SEAT / (ASSUMED_PLACE_TO_SHARE * ASSUMED_SHARE_TO_OPEN)
# Of partners who join within 7 days, how many join within 72 hours.
ASSUMED_JOIN_WITHIN_72H = 0.80
# Couples who hit a free-tier limit before deciding on Plus (week-2 couples).
ASSUMED_WEEK2_HITS_LIMIT = 0.35


@dataclass(frozen=True)
class MachineUplift:
    """Relative uplift ASSUMPTIONS for the 'with machine' scenario.

    These are hypotheses, not results. The deck shows them as a sensitivity
    table; the Phase 3 machine produces the real nudges these stand in for.

    Calibrated so the combined second-seat lift (1.10 x 1.10 x 1.05 = 1.27)
    lands near 54%, just under the 55% that word-of-mouth couples already reach
    in the case data. That is our "already proven possible" ceiling.
    """
    share: float = 1.10   # decorated card + "send at their evening" nudge to A
    open: float = 1.10    # personalised card link preview instead of a bare URL
    join: float = 1.05    # "your spot" hook + nudges to A when the link sits unopened
    week2: float = 1.15   # first-week plan timed to both partners' evenings
    plus: float = 1.00    # Stage 3 not modelled yet; kept flat on purpose


# --- Countries / time zones for mock couples ---------------------------------
COUNTRY_TIMEZONES: dict[str, list[str]] = {
    "IN": ["Asia/Kolkata"],
    "US": ["America/New_York", "America/Chicago", "America/Los_Angeles"],
    "UK": ["Europe/London"],
    "CA": ["America/Toronto", "America/Vancouver"],
    "AU": ["Australia/Sydney", "Australia/Perth"],
    "DE": ["Europe/Berlin"],
}
COUNTRY_WEIGHTS: dict[str, float] = {"IN": 0.30, "US": 0.30, "UK": 0.15, "CA": 0.10, "AU": 0.08, "DE": 0.07}
# Probability the partner lives in a different country (study abroad, visas, jobs).
CROSS_BORDER_RATE = 0.45


@dataclass(frozen=True)
class ConsentRates:
    email: float = 0.85
    push: float = 0.40


@dataclass(frozen=True)
class EdgeCases:
    """Deliberate messy data, so the demo can show the machine coping."""
    duplicate_rate: float = 0.02        # events re-delivered with identical keys
    no_consent_rate: float = 0.06       # owners with email AND push consent off
    force_night_invites: int = 5        # invites shared when B's local time is ~3 AM


@dataclass(frozen=True)
class SimConfig:
    couples: int = 300                  # people who sign up as Person A
    weeks: int = 4
    start: str = "2026-11-02T00:00:00+00:00"
    seed: int = 42
    consent: ConsentRates = field(default_factory=ConsentRates)
    edge: EdgeCases = field(default_factory=EdgeCases)
    uplift: MachineUplift = field(default_factory=MachineUplift)


# --- Later phases (kept here so cost lives next to the assumptions) -----------
# Which AI provider writes and reviews. "auto" = Anthropic if its key is set,
# else OpenAI if its key is set, else dry-run. The case allows either.
LLM_PROVIDER = os.getenv("SOULTIED_LLM_PROVIDER", "auto").lower()
MODELS = {
    # provider: (draft model, cheaper review model). Override in .env if your
    # account has different names.
    "anthropic": (os.getenv("SOULTIED_DRAFT_MODEL", "claude-sonnet-5-5"),
                  os.getenv("SOULTIED_LINT_MODEL", "claude-haiku-5-5")),
    "openai": (os.getenv("SOULTIED_OPENAI_DRAFT_MODEL", "gpt-5.4"),
               os.getenv("SOULTIED_OPENAI_LINT_MODEL", "gpt-5-mini")),
}
DRAFT_MODEL, LINT_MODEL = MODELS["anthropic"]   # kept for older imports

# --- Instagram listener ------------------------------------------------------
IG_TOP_PERCENT = float(os.getenv("IG_TOP_PERCENT", "10"))      # keep the top P% of fetched posts
IG_DAILY_CAP = int(os.getenv("IG_DAILY_CAP", "8"))             # never more comments drafted a day
IG_MAX_AGE_HOURS = 72                                          # older posts get no brand comment
IG_HASHTAG_BUDGET = 30                                         # Meta: 30 unique hashtags per rolling 7 days
IG_GRAPH_VERSION = os.getenv("IG_GRAPH_VERSION", "v21.0")      # check the current version in Meta's docs
IG_SEND_ENABLED = os.getenv("IG_SEND_ENABLED", "0") == "1"     # path B mention replies really sent via API
IG_HASHTAGS = [h.strip().lstrip("#") for h in os.getenv(
    "IG_HASHTAGS",
    "longdistancerelationship,ldr,longdistancecouple,ldrcouple,longdistancelove,ldrproblems,"
    "distancedoesntmatter,studyabroadlife,ldrlife,ldrgoals,timezonelove,virtualdate").split(",") if h.strip()][:12]
IG_REEL_PATH = ROOT / "media" / "video" / "soultied_invite_story_4x5_music.mp4"
MONTHLY_BUDGET_INR = 4000
QUIET_HOURS = (22, 8)                   # no sends 22:00-08:00 recipient local time
MAX_EMPTY_SEAT_NUDGES = 3
MIN_HOURS_BETWEEN_NUDGES = 24

# --- Links shown on /demo (the judges' start page) --------------------------------
REPO_URL = os.getenv("REPO_URL", "https://github.com/manasvimittal27/soultied")
DEMO_VIDEO_URL = os.getenv("DEMO_VIDEO_URL", "")              # paste the unlisted YouTube/Drive link here
