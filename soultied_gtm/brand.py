"""Soultied's voice, as rules a machine can apply.

Two layers on purpose:
  * RULES: cheap, deterministic, explainable checks (banned words, length,
    links, disclosure). They run first, with no AI cost.
  * FACTS: the only claims the AI may make about Soultied. The Claude brand
    check compares every draft against this sheet, so the machine can't
    invent features, prices or "real couples" testimonials.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

VOICE = """Soultied's voice: cosy, warm and clear. Short sentences. Plain words.
Sounds like: "Make it feel like the same room." "Rohan is missing you." "One of you pays, you both get it."
Never sounds like: "Revolutionise your relationship!" "Unlock premium engagement features."
Rules:
- No hype, no fake urgency, no exclamation-mark stacks.
- Explain Soultied-only words the first time: "stitches" (Soultied's little currency for
  decorating your room), "letters" (3 quick cards you both answer each day), "After dark"
  (flirtier questions; playful, never explicit).
- Name streaming services in words (Netflix, Prime Video, JioHotstar...), never logos.
- Flirty is fine. Explicit, never.
- Never invent features, prices, numbers or reviews. Aanya and Rohan are fictional demo
  characters: never present them as real users or quote them as testimonials.
- Never pressure. Respect that long distance is hard."""

FACTS = """What Soultied is (the ONLY facts you may state):
- A shared pixel-art home for two people who live apart: one cosy room, both characters on a couch,
  a fire that grows on days you both show up, a pet you raise together.
- Letters: a few quick tap-to-answer cards a day, silly to deep; you see your person's answers after yours.
- Play: 14 games for two (live or turn by turn) and 4 escape rooms where each of you sees half the clues.
- The wall: notes, doodles, photos, voice notes, memories.
- Watch parties through a browser extension on Netflix, Prime Video, Disney+, Hulu, HBO Max,
  Crunchyroll, JioHotstar, Sony LIV and ZEE5 (newer ones in beta), with chat; cameras and voice on Plus.
  Needs a laptop or desktop. YouTube together works in any browser.
- Web at soultied.app, a browser extension, and an iPhone app planned for December 2026 (in testing).
- Free to start. Free includes daily letters, YouTube together, 3 Netflix/Prime nights a month,
  5 games and 1 escape room.
- Soultied Plus: one of you pays, you both get it. India: Rs 149/month or Rs 1,199/year (UPI, cards,
  netbanking; nothing renews by itself). Elsewhere: $3.99/month or $29.99/year.
  Website purchases: full refund if asked within 7 days.
- Never any ads."""

BANNED_PHRASES = [
    "revolutionise", "revolutionize", "unlock", "premium", "game-changer", "game changer",
    "act now", "limited time", "hurry", "don't miss out", "last chance", "guaranteed",
    "best app ever", "100%", "!!!",
]
EXPLICIT_WORDS = ["nsfw", "nude", "nudes", "sexting", "porn"]

# Max characters per kind: replies and nudges must stay short to stay human.
MAX_LEN = {"reply": 900, "post": 1100, "email": 1400, "nudge": 300, "ig_comment": 220, "instagram": 220}
MAX_LINKS = {"reply": 1, "post": 1, "email": 2, "nudge": 1, "ig_comment": 0}

# Instagram comments are posted by the brand account on a stranger's public post, so the bar is higher:
# short, no links (they aren't clickable in comments anyway), no hashtags, no "DM us", no over-claiming,
# and never pretending to be a user.
IG_BANNED = ["link in bio", "link in our bio", "dm us", "dm me", "check out our", "follow us", "follow for",
             "click the link", "tap the link", "use code", "download now", "sign up now", "will save your",
             "fix your relationship", "the only app", "best app", "#1 app", "never feel apart again"]
IG_FAKE_USER = re.compile(r"\b(my (bf|gf|boyfriend|girlfriend|partner|husband|wife|fianc[eé]e?)|me and my|"
                          r"we('ve| have) been (long[ -]distance|ldr))\b", re.I)
IG_URLISH = re.compile(r"(https?://|www\.|\b[\w-]+\.(com|app|in|co|io|me|net|org)\b)", re.I)
HASHTAG = re.compile(r"(?<!\w)#\w+")
EMOJI = re.compile("[\U0001F300-\U0001FAFF☀-➿\U0001F000-\U0001F2FF❤❣]")


def copies_source(text: str, source: str, n: int = 6) -> bool:
    """True if the draft repeats any run of n words from the post it answers."""
    def words(s: str) -> list[str]:
        return re.findall(r"[a-z0-9']+", s.lower())
    src = words(source)
    grams = {tuple(src[i:i + n]) for i in range(len(src) - n + 1)}
    out = words(text)
    return any(tuple(out[i:i + n]) in grams for i in range(len(out) - n + 1))
# Who we are: a student team working on growth ideas for Soultied, not Soultied staff. A reply must
# say exactly that, and must never claim to be on the Soultied team or to make the product.
DISCLOSURE_LINE = "Full disclosure: I'm on a student team working on growth ideas for Soultied."
DISCLOSURE = re.compile(r"student team working on growth ideas for soultied", re.I)
STAFF_CLAIM = re.compile(r"(soultied team|i work (on|at|for) soultied|i'?m building soultied|i am building soultied|"
                         r"i'?m one of the people (behind|making) soultied|i help make soultied|"
                         r"\bour (app|extension|room|product)\b|\bwe (make|made|built|build)\b)", re.I)
LINK = re.compile(r"(https?://\S+|soultied\.app\S*)", re.I)


@dataclass
class Verdict:
    passed: bool
    reasons: list[str] = field(default_factory=list)
    checked_by: str = "rules"      # rules | rules+claude


def rules_check(text: str, kind: str, source: str = "") -> Verdict:
    """Fast, free, explainable. Anything that fails here never reaches Claude.
    `source` is the post being answered (used to catch drafts that copy it back)."""
    reasons: list[str] = []
    low = text.lower()
    if kind == "ig_comment":
        reasons += _ig_rules(text, low, source)
    if len(text.strip()) < 15 or text.strip() == "(empty draft)":
        reasons.append("draft is empty or too short (the model returned nothing useful)")
    for phrase in BANNED_PHRASES:
        if phrase in low:
            reasons.append(f'uses banned phrase "{phrase}"')
    for w in EXPLICIT_WORDS:
        if re.search(rf"\b{re.escape(w)}\b", low):
            reasons.append(f'explicit word "{w}"')
    if len(text) > MAX_LEN.get(kind, 900):
        reasons.append(f"too long for a {kind}: {len(text)} > {MAX_LEN.get(kind, 900)} characters")
    links = len(LINK.findall(text))
    if links > MAX_LINKS.get(kind, 1):
        reasons.append(f"{links} links; a {kind} may have at most {MAX_LINKS.get(kind, 1)}")
    # Explained = "stitches (...)", "stitches, ..." or the word "currency" nearby.
    if "stitches" in low and not re.search(r"stitches\s*[(,—-]|currency", low):
        reasons.append('says "stitches" without explaining it (Soultied\'s little currency for decorating your room)')
    if "after dark" in low and "flirt" not in low:
        reasons.append('says "After dark" without explaining it (flirtier questions)')
    if kind == "reply":
        if not DISCLOSURE.search(text):
            reasons.append("reply doesn't say it's from a student team working on growth ideas for Soultied (honesty rule)")
        if STAFF_CLAIM.search(text):
            reasons.append("reply claims to be Soultied staff or to make the product; we're a student team (honesty rule)")
        if low.count("soultied") - low.count("soultied.app") > 1:
            reasons.append("mentions Soultied more than once beyond the disclosure")
    if re.search(r"\b(aanya|rohan)\b.*\b(love|loves|said|says|told)\b", low) and kind in ("reply", "post", "email"):
        reasons.append("may present the fictional demo couple as real users")
    return Verdict(passed=not reasons, reasons=reasons)


def _ig_rules(text: str, low: str, source: str) -> list[str]:
    reasons: list[str] = []
    if IG_URLISH.search(text):
        reasons.append("contains a link or web address (not clickable in Instagram comments; point to the pinned reel)")
    if HASHTAG.search(text):
        reasons.append("contains a hashtag (comments from the brand never use hashtags)")
    if len(EMOJI.findall(text)) > 1:
        reasons.append(f"{len(EMOJI.findall(text))} emoji; at most 1")
    for phrase in IG_BANNED:
        if phrase in low:
            reasons.append(f'uses "{phrase}" (spammy or over-claiming on Instagram)')
    if IG_FAKE_USER.search(text):
        reasons.append("sounds like a user talking about their own relationship; it's the brand account")
    if source and copies_source(text, source):
        reasons.append("copies their caption back word for word")
    return reasons
