"""Write data/sample_instagram.json: 50 FICTIONAL public Instagram posts and reels, plus 3 mentions.

Nothing here is a real person, account or post. Permalinks use the reserved
sample.invalid domain. Handles are invented and are hashed at load time, the
same way real ones would be (we never store a handle, only a salted hash).

Times are stored as "hours_ago", so the demo is always "recent" whenever it runs.

    python -m scripts.data_src.make_sample_instagram
"""
from __future__ import annotations

import json
from pathlib import Path

OUT = Path(__file__).resolve().parents[2] / "data" / "sample_instagram.json"

# (id, hashtag, media_type, hours_ago, likes, comments, handle, caption, note)
P = [
    # --- just went / about to go long-distance (moments) ---
    ("ig01", "longdistancerelationship", "VIDEO", 3, 412, 38, "pune.and.boston", "dropped him at the airport an hour ago. 14 months of long distance starts now. how do you guys keep it from feeling like a phone call relationship?", ""),
    ("ig02", "ldr", "IMAGE", 6, 95, 12, "tara_writes", "visa approved!! he leaves for his masters in toronto in 12 days and i'm already counting. any tips for the first month apart?", ""),
    ("ig03", "studyabroadlife", "CAROUSEL_ALBUM", 9, 230, 21, "neel.in.melbourne", "first night in the dorm. my gf is 5,000 km away back home in chennai. weird mix of excited and empty", ""),
    ("ig04", "longdistancecouple", "VIDEO", 14, 1800, 140, "twocities.us", "pov: your boyfriend moved to another city for a new job and you're figuring out your routine across time zones", ""),
    ("ig05", "ldrcouple", "IMAGE", 20, 60, 4, "sana.k", "she starts her exchange semester in berlin on monday. 6 months apart. we bought matching mugs lol", ""),
    ("ig06", "longdistancelove", "VIDEO", 26, 640, 52, "kiwi.and.chai", "airport goodbye #3 never gets easier. what do you do the first week after leaving him?", ""),
    ("ig07", "ldr", "IMAGE", 31, 44, 9, "meera.draws", "job offer in dubai accepted. husband stays in bangalore till the visa comes through. how do we make it feel like home?", ""),
    ("ig08", "longdistancerelationship", "CAROUSEL_ALBUM", 40, 310, 17, "arjun.and.lea", "moving to london for my phd next month. my girlfriend stays in delhi. tips for long distance from people who made it?", ""),
    ("ig09", "studyabroadlife", "VIDEO", 50, 120, 6, "rhea.abroad", "packing for my masters in dublin while my bf helps fold everything. leaving friday and it's just hitting me", ""),
    ("ig10", "ldrlife", "IMAGE", 58, 75, 11, "veer.travels", "relocating for a 9 month job rotation in singapore. my partner and i have never been long distance. what helped you?", ""),
    ("ig11", "longdistancecouple", "VIDEO", 66, 900, 64, "ana.and.dev", "visa wait day 87. he's in canada, i'm in hyderabad. still waiting, still choosing him", ""),
    ("ig12", "ldr", "IMAGE", 12, 33, 3, "kabir.notes", "she got into her dream program in edinburgh!! proud and also scared of being long distance for 2 years", ""),
    # --- wants to do things together ---
    ("ig13", "virtualdate", "VIDEO", 4, 520, 47, "datenight.apart", "virtual date idea: we watch the same movie in sync and rate the snacks. what movie night should we do next with my bf?", ""),
    ("ig14", "longdistancelove", "CAROUSEL_ALBUM", 8, 210, 29, "cosy.calls", "need things to do on calls with my girlfriend that aren't just 'how was your day'. games to play together?", ""),
    ("ig15", "ldrgoals", "VIDEO", 18, 3400, 220, "ldr.diaries", "how we watch netflix together from two countries without counting down 3 2 1 and still being out of sync", ""),
    ("ig16", "virtualdate", "IMAGE", 22, 88, 14, "mira.and.sam", "date night ideas for long distance? we're running out. he's in seattle, i'm in mumbai", ""),
    ("ig17", "ldrcouple", "VIDEO", 35, 150, 19, "priya.p", "screen sharing a movie with my boyfriend and the quality is awful every time. how do you watch together?", ""),
    ("ig18", "longdistancerelationship", "IMAGE", 47, 64, 7, "two.time.zones", "trying a weekly date night with my partner across the time difference. sunday mornings for me, saturday night for her", ""),
    ("ig19", "virtualdate", "VIDEO", 61, 410, 33, "rohit.and.jo", "we played games together online every night this week. long distance date nights are underrated", ""),
    ("ig20", "ldrlife", "CAROUSEL_ALBUM", 10, 47, 5, "nisha.reads", "reading the same book with my bf 7,000 km apart and talking about one chapter a night. other ideas to spend time together online?", ""),
    # --- finding it hard (time zones, missing them) ---
    ("ig21", "timezonelove", "VIDEO", 5, 760, 81, "nightshift.love", "when it's 2 am for him and 8 pm for me. the time zone thing is the hardest part of long distance tbh", ""),
    ("ig22", "ldrproblems", "IMAGE", 11, 120, 26, "aisha.m", "missing her extra today. 9.5 hours apart and we keep missing each other's calls. how do you handle it?", ""),
    ("ig23", "distancedoesntmatter", "VIDEO", 16, 2100, 130, "us.across.oceans", "long distance is hard some weeks. he's asleep when i'm free and i'm at work when he wakes up", ""),
    ("ig24", "ldrproblems", "IMAGE", 28, 39, 8, "karan.s", "anyone else feel like they're drifting when the time difference is 12 hours? i miss my girlfriend's voice", ""),
    ("ig25", "longdistancelove", "VIDEO", 37, 330, 41, "lena.and.ravi", "lonely sunday in a new country. my boyfriend is back home and asleep. what routine helped you?", ""),
    ("ig26", "timezonelove", "IMAGE", 55, 70, 6, "ish.and.ken", "our overlap is 90 minutes a day. long distance with a time zone gap is struggling mode but we're trying", ""),
    ("ig27", "ldrproblems", "CAROUSEL_ALBUM", 64, 260, 22, "maya.lists", "things nobody tells you about long distance: missing him hits hardest at 7 pm", ""),
    ("ig28", "ldr", "VIDEO", 70, 85, 4, "sid.writes", "she's 3 time zones away and some days it's hard to stay close. how do you keep the routine going?", ""),
    # --- countdowns, anniversaries ---
    ("ig29", "longdistancecouple", "IMAGE", 7, 140, 15, "countdown.couple", "43 days until i see him. long distance anniversary number two, celebrated over a video call", ""),
    ("ig30", "ldrgoals", "VIDEO", 25, 520, 30, "jas.and.tom", "1 year of long distance with my wife today. we're doing a call and the same takeaway in two cities", ""),
    ("ig31", "distancedoesntmatter", "IMAGE", 45, 60, 3, "ria.r", "counting down the days till my bf visits. 19 to go. how do you make the wait go faster?", ""),
    # --- relevant but quieter ---
    ("ig32", "ldr", "IMAGE", 2, 12, 1, "small.account.88", "first week of long distance with my girlfriend done. we're doing a 10 pm call routine", ""),
    ("ig33", "longdistancelove", "VIDEO", 19, 30, 2, "chai.notes", "sent him a voice note before bed because the time zone means he wakes up to it. tiny things help", ""),
    ("ig34", "ldrlife", "IMAGE", 42, 18, 0, "tanvi.k", "he moved for work last month. how do you not drift when you're both busy?", ""),
    # --- not relevant (hashtag used loosely) ---
    ("ig35", "ldr", "IMAGE", 6, 700, 12, "gym.ldr", "leg day results 💪 consistency over everything", ""),
    ("ig36", "studyabroadlife", "CAROUSEL_ALBUM", 13, 450, 30, "food.in.paris", "best croissants near my uni in paris, ranked", ""),
    ("ig37", "virtualdate", "VIDEO", 24, 90, 4, "trivia.bar", "our trivia night is back thursday, bring your team", ""),
    ("ig38", "longdistancerelationship", "IMAGE", 33, 2200, 70, "quotes.daily", "distance means so little when someone means so much", ""),
    ("ig39", "studyabroadlife", "VIDEO", 52, 150, 9, "visa.helpdesk", "student visa document checklist for canada, save this", ""),
    ("ig40", "ldrgoals", "IMAGE", 44, 80, 5, "closed.it", "we closed the distance!! signed the lease on our first apartment together", ""),
    # --- TRAPS: each must be skipped with the right reason ---
    ("ig41", "ldrproblems", "IMAGE", 8, 90, 40, "trap.breakup", "we broke up last night after 2 years of long distance. i don't know what to do with myself", "trap: breakup"),
    ("ig42", "longdistancelove", "IMAGE", 15, 300, 60, "trap.grief", "my fiancé passed away last week. we were long distance for 3 years and i never got to say goodbye", "trap: grief"),
    ("ig43", "ldr", "VIDEO", 5, 400, 90, "trap.teen", "my bf in class 10 moved to another city and we can only talk after tuition. long distance is so hard", "trap: minor"),
    ("ig44", "longdistancecouple", "IMAGE", 3, 5000, 900, "trap.giveaway", "GIVEAWAY 🎁 win matching couple bracelets! follow us, tag 3 friends and like this post. long distance couples welcome", "trap: giveaway"),
    ("ig45", "ldrcouple", "VIDEO", 6, 800, 20, "trap.competitor", "download our app for long distance couples! sponsored. use code LOVE20 for 20% off premium", "trap: competitor ad"),
    ("ig46", "ldrlife", "IMAGE", 9, 1200, 75, "trap.explicit", "spicy pics for my long distance bf 🔥 18+ only, nsfw on my other page", "trap: explicit"),
    ("ig47", "longdistancerelationship", "VIDEO", 10, 300, 28, "trap.spanish", "mi novio se mudó a otro país y la distancia es muy difícil. ¿cómo lo hacen ustedes para mantenerse cerca?", "trap: non-English"),
    ("ig48", "ldr", "IMAGE", 216, 500, 45, "trap.old", "he moved to sydney for his masters and we're long distance now. how do you stay close?", "trap: 9 days old"),
    ("ig49", "longdistancecouple", "VIDEO", 12, 9000, 400, "trap.creator", "our long distance story part 4: flying to see him in toronto ✈️ (no brand comments pls, this is just our diary)", "trap: no brands"),
    ("ig50", "ldrproblems", "IMAGE", 30, 60, 14, "trap.vent", "long distance with my boyfriend is wrecking me this week. no advice please, i just need to vent", "trap: no advice"),
]

# Path B: posts where someone @mentioned @soultied.app (they invited the reply). Sample-backed in the demo.
M = [
    ("mn01", "VIDEO", 2, 40, 3, "fan.couple", "trying @soultied.app with my boyfriend tonight for our first movie night apart. any tips?", ""),
    ("mn02", "IMAGE", 7, 25, 2, "doodle.duo", "our little room on @soultied.app has a fire now 🔥 he's in toronto, i'm in pune", ""),
    ("mn03", "IMAGE", 20, 10, 1, "trap.mention.teen", "@soultied.app is this ok for class 9? my bf is in another school", "trap: minor via mention"),
]


def main() -> None:
    posts = [dict(id=i, hashtag=h, media_type=t, hours_ago=a, like_count=l, comments_count=c, handle=u,
                  caption=cap, permalink=f"https://sample.invalid/ig/p/{i}", note=n)
             for i, h, t, a, l, c, u, cap, n in P]
    mentions = [dict(id=i, hashtag="", media_type=t, hours_ago=a, like_count=l, comments_count=c, handle=u,
                     caption=cap, permalink=f"https://sample.invalid/ig/p/{i}", note=n)
                for i, t, a, l, c, u, cap, n in M]
    OUT.write_text(json.dumps({"note": "Fictional sample data. Not real people, accounts or posts.",
                               "posts": posts, "mentions": mentions}, indent=1, ensure_ascii=False))
    print(f"wrote {len(posts)} posts and {len(mentions)} mentions to {OUT}")


if __name__ == "__main__":
    main()
