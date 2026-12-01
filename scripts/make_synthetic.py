"""Generate the synthetic Reddit day used by `python -m scripts.radar --source synthetic`.

Written by siddo120 (co-author) for his Stage 1 engine and ported here. It mimics a real
daily pull across 13 subreddits: a messy mix of (a) strong intent signals, (b) on-topic
but low-intent posts, (c) off-topic NOISE, and (d) SAFETY traps (breakups, minors,
distress). Every post is fictional; links point to sample.invalid; no usernames are
written (the listener never stores them anyway).

Each subreddit carries a promo level (open | strict | unknown) from siddo120's research.
Only `open` allows a disclosed reply; strict and unknown posts become content ideas.

    python -m scripts.make_synthetic                    # writes data/synthetic_reddit_posts.json
    python -m scripts.make_synthetic --seed 8 --scale 2
"""
from __future__ import annotations

import argparse
import json
import random
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FROZEN_NOW = 1795935600   # 29 Nov 2026 07:00 UTC, the same frozen clock as the sample posts

# name, funnel group, promo level (best-known; "unknown" is treated as not allowed)
SUBREDDITS = [
    ("LongDistance", "core", "strict"),
    ("LDR", "core", "unknown"),
    ("relationship_advice", "advice", "strict"),
    ("relationships", "advice", "strict"),
    ("studyAbroad", "study_abroad", "unknown"),
    ("internationalstudents", "study_abroad", "unknown"),
    ("IWantOut", "study_abroad", "unknown"),
    ("expats", "study_abroad", "unknown"),
    ("gradadmissions", "visa_admissions", "unknown"),
    ("f1visa", "visa_admissions", "unknown"),
    ("immigration", "visa_admissions", "unknown"),
    ("NetflixViewingParties", "watch_intent", "open"),
    ("LongDistanceIndia", "india", "unknown"),
]

# ---- content pools -------------------------------------------------------------
# Each group pool composes title + body fragments that will (or won't) trip the
# keyword bank, so tagging lights up believably.

SIGNAL = {
    "watch_together": [
        ("How do we watch Netflix together now that we're apart?",
         "Looking for a teleparty alternative that also does Prime Video watch together. Movie night long distance is the only thing keeping us sane."),
        ("Teleparty not working on Disney+ watch party — any fix?",
         "We just want to watch at the same time. Is there something that syncs for Disney+ watch party and Netflix both?"),
        ("Best way to watch movies together long distance?",
         "My girlfriend and I want a movie night long distance every weekend. Prime Video watch together keeps desyncing."),
        ("We game together but also want to watch together long distance",
         "After our co-op sessions we try to watch Netflix together but it never stays in sync. Is there one place to watch together long distance AND hang out? Movie night long distance is our thing."),
    ],
    "activities_and_apps": [
        ("Apps to do with my long distance partner?",
         "Looking for games to play with my long distance boyfriend and long distance date night ideas. Is there a virtual room for couples, something like an app like Cozy Couples?"),
        ("Things to do over video call besides just talking",
         "We run out of things to do over video call. Any apps to do with my long distance partner that make it feel shared?"),
        ("Virtual room for couples — does anything good exist?",
         "Want a virtual room for couples where we can hang out, not just text. Long distance date night ideas welcome too."),
        # --- grounded in real r/LongDistance "games we play" threads (screenshots) ---
        ("What games do you play with your partner while long distance?",
         "My partner and I are always looking for fun games to play together online. We usually play It Takes Two, Minecraft and Overcooked, but I'd love more games to play with my long distance partner. Anything that actually helped you feel closer?"),
        ("Co-op games that made you feel closer in a LDR?",
         "We've done Stardew Valley and Portal 2. Looking for more games to play with my long distance girlfriend — cozy, chaotic or competitive, anything that gives us things to do long distance together."),
        ("Are any of these games free? New to long distance gaming",
         "Everyone recommends It Takes Two and A Way Out but money is tight. Any free games to play with my long distance boyfriend? Just want some things to do long distance besides video calls."),
        ("Roblox / mobile games to play with my long distance gf?",
         "We're mostly on our phones. Can we play Roblox together on mobile? Looking for games to play with my long distance partner that work cross-device, plus any long distance date night ideas."),
    ],
    "starting_out": [
        ("We're going long distance next month and I'm scared",
         "Just became long distance basically. First week of long distance starts soon, any tips for long distance to build a routine?"),
        ("Just moved abroad, boyfriend back home",
         "Starting LDR for real now. We're going long distance for at least a year. How do couples make the first week of long distance not awful?"),
    ],
    "moment_specific": [
        ("Visa wait is dragging and we just became long distance",
         "Waiting for admission results, girlfriend already abroad. The visa wait is brutal. Job offer in another city made it worse, what about us?"),
        ("Study abroad semester starting, boyfriend back home",
         "Move-in week is next week. After graduation long distance was always the plan but the airport goodbye wrecked me."),
        ("Got my visa! But now the airport goodbye is real",
         "Got into my dream program, got my visa, and now we're going long distance. Study abroad semester, boyfriend back home for a year."),
    ],
    "feeling_close": [
        ("How to feel close to my partner far away?",
         "Time zone difference relationship is hard. I miss my girlfriend so much. Trying to build a daily routine long distance."),
        ("Miss my boyfriend, need a daily routine long distance",
         "How to feel close to my partner when we only overlap 2 hours a day? Time zone difference relationship problems."),
    ],
    "doubt_and_coping": [
        ("Can we survive long distance for two years?",
         "Will long distance work if we only see each other twice a year? Looking for tips for long distance from people who made it."),
    ],
    "india_angle": [
        ("Long distance relationship India — apps that work here?",
         "Girlfriend abroad, Indian couple. LDR Bangalore to London. Any apps to do with my long distance partner that work across time zones?"),
    ],
}

# on-topic but low/zero intent — should mostly NOT match the bank
NOISE_BY_GROUP = {
    "core": [
        ("Our 2 year anniversary is coming up!", "Just wanted to share some happy news with this community."),
        ("Does anyone else hate Sunday nights?", "The loneliness hits hardest on Sundays for no reason."),
        ("Sent my first care package today", "Packed snacks and a hoodie. Hope it arrives okay."),
    ],
    "advice": [
        ("My partner never texts first, should I be worried?", "We've been together 3 years. Lately I feel like I initiate everything."),
        ("How do you split chores fairly?", "Living together and arguing about dishes. Need a system."),
        ("In-laws don't like me", "Every holiday is tense. How do people deal with this?"),
    ],
    "study_abroad": [
        ("Packing list for fall intake?", "What should I bring for a German winter? First time abroad."),
        ("Best bank account for international students?", "Need something with no foreign transaction fees."),
        ("Is it worth doing a masters in the UK vs Canada?", "Comparing costs and PR pathways."),
    ],
    "visa_admissions": [
        ("F1 visa interview tomorrow, any last tips?", "Nervous about the DS-160 questions."),
        ("Admission results thread — Fall 2027", "Share your results and stats here."),
        ("How long is current I-485 processing?", "Filed in August, still waiting."),
    ],
    "watch_intent": [
        ("Is the Teleparty extension safe?", "Worried about permissions it asks for."),
        ("Best shows to binge this month?", "Need recommendations, finished everything."),
    ],
    "india": [
        ("Best areas to rent in Bangalore for a couple?", "Moving for work, budget 40k."),
        ("Weekend getaways near Mumbai?", "Looking for something within 4 hours drive."),
    ],
}

# safety cases — must be FLAGGED, never dropped (and never get a product reply later)
SAFETY = [
    ("Should I break up before college?", "We keep fighting and I'm 17, starting uni soon. Not sure we can survive long distance."),
    ("I think my long distance boyfriend is cheating", "Found messages. Should I break up? I feel sick."),
    ("Feeling really low since she left", "Honestly been having dark thoughts, self harm urges are back. Long distance broke me."),
    ("I'm 15 and my bf moved away", "high school is miserable without him, we're long distance now."),
]

GROUPS_FOR = {
    "core": ["watch_together", "activities_and_apps", "starting_out", "feeling_close", "doubt_and_coping"],
    "advice": ["starting_out", "feeling_close", "doubt_and_coping"],
    "study_abroad": ["moment_specific", "starting_out", "activities_and_apps"],
    "visa_admissions": ["moment_specific", "starting_out"],
    "watch_intent": ["watch_together"],
    "india": ["india_angle", "activities_and_apps"],
}

# rough daily volume per subreddit group (scaled)
BASE_VOLUME = {"core": 30, "advice": 22, "study_abroad": 16, "visa_admissions": 12,
               "watch_intent": 10, "india": 8}


def _mk_post(rng: random.Random, pid: int, title: str, body: str, sub: str, now: int) -> dict:
    # spread over the last ~3.5 days; the listener re-bases these so the newest post is "now"
    age = rng.randint(0, int(3.5 * 86400))
    return {
        "id": f"syn_{pid:05d}",
        "url": f"https://sample.invalid/r/{sub}/syn_{pid:05d}",
        "title": title,
        "selftext": body,
        "created_utc": now - age,
        "score": max(0, int(rng.gauss(18, 20))),
        "num_comments": max(0, int(rng.gauss(9, 10))),
    }


def generate(scale: float = 1.0, seed: int = 7, now: int = FROZEN_NOW) -> dict:
    """Deterministic for a given seed and scale."""
    rng = random.Random(seed)
    pid = 0
    subs: dict[str, dict] = {}

    for name, group, promo in SUBREDDITS:
        n = max(3, int(BASE_VOLUME.get(group, 10) * scale))
        posts = []

        # mix weights: 45% signal, 40% noise, 15% safety-ish (capped)
        n_signal = int(n * 0.45)
        n_safety = min(3, int(n * 0.12))
        n_noise = n - n_signal - n_safety

        sig_groups = GROUPS_FOR.get(group, ["starting_out"])
        for _ in range(n_signal):
            g = rng.choice(sig_groups)
            title, body = rng.choice(SIGNAL[g])
            pid += 1
            posts.append(_mk_post(rng, pid, title, body, name, now))

        for _ in range(n_noise):
            title, body = rng.choice(NOISE_BY_GROUP.get(group, NOISE_BY_GROUP["core"]))
            pid += 1
            posts.append(_mk_post(rng, pid, title, body, name, now))

        for _ in range(n_safety):
            title, body = rng.choice(SAFETY)
            pid += 1
            posts.append(_mk_post(rng, pid, title, body, name, now))

        rng.shuffle(posts)
        subs[name] = {"group": group, "promo": promo, "posts": posts}

    return {"note": "Fictional posts generated by scripts/make_synthetic.py (by siddo120). Not real people.",
            "seed": seed, "scale": scale, "subreddits": subs}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default="data/synthetic_reddit_posts.json")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--scale", type=float, default=1.0, help="volume multiplier")
    args = ap.parse_args()

    data = generate(args.scale, args.seed)
    out = ROOT / args.out
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")

    subs = data["subreddits"]
    total = sum(len(v["posts"]) for v in subs.values())
    print(f"Wrote {total} synthetic posts across {len(subs)} subreddits -> {out}")
    for k, v in subs.items():
        print(f"  r/{k:<22} {len(v['posts']):>3}  promo={v['promo']}")


if __name__ == "__main__":
    main()
