"""Single source of truth for content generation: Soultied's real product facts, the
backlink map (feature -> the page on soultied.app), the brand tokens (pulled from the live
site's CSS, for 100%-consistent blog pages), and the voice rules.

All product facts/prices are from the CaseUnion 4.0 problem statement (real as of Nov 2026).
Generators import from here so every post/article is traceable to real facts — never invented.
"""
from __future__ import annotations

import re

SITE = "https://soultied.app"

# --------------------------------------------------------------------------- product facts
PRODUCT = {
    "one_liner": ("Soultied is a shared pixel-art room for long-distance couples: watch in "
                  "sync, play games for two, leave daily letters, and grow a place that's "
                  "only yours."),
    "pillars": {
        "the room": "Your two characters on one couch, a fire that grows with every day you "
                    "both show up (the streak), and a pet you raise together.",
        "letters": "A few tap-to-answer cards a day (silly to deep); After dark is a flirtier "
                   "set that stays playful, never explicit.",
        "play": "14 games for two (live or turn-by-turn) and 4 escape rooms where each of you "
                "sees half the clues.",
        "the wall": "Notes, doodles, photos, voice notes and the memories you keep.",
        "watch party": "Watch Netflix, Prime Video and more in sync, with chat, and (on Plus) "
                       "cameras and voice.",
    },
    "numbers": {"streaming_services": 9, "games": 14, "escape_rooms": 4,
                "free_songs": 20, "ways_in": 3, "ads": 0},
    "watch_services": ["Netflix", "Prime Video", "Disney+", "Hulu", "HBO Max", "Crunchyroll",
                       "JioHotstar", "Sony LIV", "ZEE5"],
    "ways_in": {
        "website": "The whole place in any browser, including YouTube watched together in sync.",
        "extension": "A watch-party browser extension for Netflix, Prime Video and more — "
                     "works even without a Soultied place.",
        "iphone": "The same place in your pocket, with home-screen widgets. In testing; App "
                  "Store launch planned Dec 2026.",
    },
    "pricing": {
        "india": {"month": "₹149", "year": "₹1,199"},
        "global": {"month": "$3.99", "year": "$29.99"},
        "refund": "7-day full refund if bought on the website.",
        "model": "One of you pays, you both get it. Nothing auto-renews.",
    },
    "free_vs_plus": {
        "free": ["Daily letters & questions", "Watch YouTube together",
                 "3 Netflix/Prime nights a month", "5 games + 1 escape room",
                 "Decorating with stitches"],
        "plus": ["Unlimited Netflix & Prime movie nights", "Cameras and voice while watching",
                 "Karaoke night", "All 14 games + 4 escape rooms", "After dark's bolder cards",
                 "+150 bonus stitches a month"],
    },
}

# --------------------------------------------------------------------------- backlinks
# feature-intent keyword  ->  (page on soultied.app, visible anchor text)
_BACKLINKS = [
    (re.compile(r"watch part|watch together|watch (netflix|movies|shows|in sync)|movie night|"
                r"co-?watch|sync", re.I),
     (f"{SITE}/watch/", "Soultied’s watch party")),
    (re.compile(r"\bplus\b|cameras? and voice|camera|voice chat|karaoke|unlimited|"
                r"all (the )?games", re.I),
     (f"{SITE}/plus/", "Soultied Plus")),
    (re.compile(r"extension|chrome|browser add", re.I),
     ("https://chromewebstore.google.com/detail/soultied-watch-together/"
      "hcfmbadgbnfdkebllinmonemahalikcn", "the Soultied watch-together extension")),
    (re.compile(r"games? for two|co-?op|escape room|play together|board game|game night", re.I),
     (f"{SITE}/", "Soultied’s games for two")),
    (re.compile(r"letters?|questions|cards|after dark", re.I),
     (f"{SITE}/", "Soultied’s daily letters")),
    (re.compile(r"room|decorat|streak|record player|the place|virtual (room|home)|pet", re.I),
     (f"{SITE}/", "your Soultied place")),
]
_DEFAULT_BACKLINK = (f"{SITE}/", "Soultied")


def best_backlink(text: str) -> tuple[str, str]:
    """Pick the single most relevant Soultied page + anchor for a topic/section."""
    for pat, link in _BACKLINKS:
        if pat.search(text or ""):
            return link
    return _DEFAULT_BACKLINK


# --------------------------------------------------------------------------- inline CTAs
# feature key -> (page, action button copy). Drives the contextual "Try it now" buttons
# the founder wants next to every product-service mention in a blog.
FEATURE_CTA = {
    "watch":   (f"{SITE}/watch/", "Start a watch party"),
    "plus":    (f"{SITE}/plus/",  "Try Soultied Plus"),
    "games":   (f"{SITE}/",       "Play a game together"),
    "letters": (f"{SITE}/",       "Write a daily letter"),
    "room":    (f"{SITE}/",       "Make your room"),
    "default": (f"{SITE}/",       "Try Soultied"),
}
_FEATURE_PATTERNS = [
    ("watch",   re.compile(r"watch part|watch together|watch (netflix|movies|shows|in sync)|"
                           r"movie night|co-?watch|\bsync\b|streaming", re.I)),
    ("plus",    re.compile(r"\bplus\b|cameras? and voice|camera|voice chat|karaoke|unlimited", re.I)),
    ("games",   re.compile(r"games? for two|co-?op|escape room|play together|game night", re.I)),
    ("letters", re.compile(r"letters?|daily question|cards|after dark", re.I)),
    ("room",    re.compile(r"\broom\b|decorat|streak|virtual (room|home)|the place|pet", re.I)),
]


def classify_feature(text: str) -> str:
    """Route a chunk of text to the Soultied feature it's about (for an inline CTA)."""
    for key, pat in _FEATURE_PATTERNS:
        if pat.search(text or ""):
            return key
    return "default"


def best_cta(feature_or_text: str) -> tuple[str, str, str]:
    """Return (url, button_label, feature_key). Accepts a feature key or free text."""
    key = feature_or_text if feature_or_text in FEATURE_CTA else classify_feature(feature_or_text)
    url, label = FEATURE_CTA.get(key, FEATURE_CTA["default"])
    return url, label, key


def utmize(url: str, campaign: str, content: str,
           source: str = "blog", medium: str = "aeo") -> str:
    """Append UTM params so clicks attribute to the exact blog / section / feature."""
    from urllib.parse import urlencode, urlparse, urlunparse, parse_qsl
    p = urlparse(url)
    q = dict(parse_qsl(p.query))
    q.update({"utm_source": source, "utm_medium": medium,
              "utm_campaign": campaign, "utm_content": content})
    return urlunparse(p._replace(query=urlencode(q)))


# --------------------------------------------------------------------------- brand tokens
# Pulled live from soultied.app's CSS (:root) — use these verbatim for blog pages.
BRAND = {
    "vars": {
        "--ink": "#2b1e1c", "--ink-soft": "#3a2a26", "--muted": "#7a5a48",
        "--paper": "#f4e8d0", "--paper-2": "#eadbbd", "--paper-hi": "#fff8ea",
        "--paper-shade": "#d6c29c", "--butter": "#e2b359",
        "--sage": "#5f8a5a", "--sage-d": "#46704a",
        "--terracotta": "#b8433a", "--terracotta-d": "#8e2f28", "--thread": "#b23a32",
        "--px": "3px",
    },
    "page_bg": "#1a1214",          # dark backdrop behind the cream cards
    "body_color": "#483b36",
    "font_stack": '"Pixelify Sans", ui-sans-serif, system-ui, sans-serif',
    "font_ttf": f"{SITE}/fonts/PixelifySans-Variable.ttf",
    "google_font": "https://fonts.googleapis.com/css2?family=Pixelify+Sans:wght@400..700&display=swap",
    "body_size": "18px", "body_lh": "1.5",
    # the signature chunky pixel-border (four 3px sides in ink + inset highlights)
    "pixel_shadow": ("0 -3px 0 0 var(--ink), 0 3px 0 0 var(--ink), -3px 0 0 0 var(--ink), "
                     "3px 0 0 0 var(--ink)"),
    "button_shadow": ("0 -3px 0 0 var(--ink), 0 3px 0 0 var(--ink), -3px 0 0 0 var(--ink), "
                      "3px 0 0 0 var(--ink), inset 0 -4.5px 0 0 var(--paper-shade), "
                      "inset 0 3px 0 0 rgba(255,255,255,0.22)"),
}

# --------------------------------------------------------------------------- voice rules
VOICE = {
    "sounds_like": ["cosy", "warm", "plain", "specific", "flirty ok, never explicit"],
    "never": ["revolutionise", "unlock premium", "engagement features", "game-changer",
              "elevate", "seamless", "supercharge"],
    "rules": [
        "Name streaming services in words, never as logos.",
        "Explain Soultied-only words (stitches, After dark) the first time.",
        "Pixel characters only; never claim photos of real couples.",
        "Aanya & Rohan are demo characters, never 'a real couple who loves Soultied'.",
        "No hype, no jargon. Concrete small moments over big claims.",
    ],
}

# Known entities, so the validator can confirm content names specific things (not vague).
KNOWN_ENTITIES = (PRODUCT["watch_services"] + [
    "Soultied", "Soultied Plus", "YouTube", "Teleparty", "Rave", "Scener", "Kast",
    "Watch2Gether", "Twoseven", "Paired", "Cozy Couples", "Between", "Locket",
    "Marco Polo", "Cupla", "SyncUp", "Stardew Valley", "It Takes Two", "skribbl.io",
    "Lichess", "Razorpay", "stitches", "After dark",
])
