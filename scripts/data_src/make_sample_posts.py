"""Generates data/sample_posts.json: fictional public posts for the radar demo.
Every post, URL and community rule here is invented for the case; nothing is scraped."""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

NOW = datetime(2026, 11, 29, 7, 0, tzinfo=timezone.utc)
RULES = {
    "r/LongDistance": {"self_promo_allowed": True, "note": "Tools OK if disclosed and helpful"},
    "r/LDR": {"self_promo_allowed": False, "note": "No self-promotion of any kind"},
    "r/studyabroad": {"self_promo_allowed": True, "note": "Disclose affiliation"},
    "r/IWantOut": {"self_promo_allowed": False, "note": "No advertising"},
    "r/gradadmissions": {"self_promo_allowed": True, "note": "Disclose affiliation"},
    "r/UBC": {"self_promo_allowed": False, "note": "Campus community, no ads"},
    "r/IndianStudentsAbroad": {"self_promo_allowed": True, "note": "Disclose affiliation"},
    "r/movies": {"self_promo_allowed": True, "note": "Relevant only"},
    "r/relationship_advice": {"self_promo_allowed": True, "note": "No links unless asked"},
    "forum:Long Distance Love (Q&A space)": {"self_promo_allowed": True, "note": "Disclose affiliation"},
}
P = [
 # --- going long-distance, around a moment ---
 ("r/LongDistance", 3, "Flying to Toronto for my masters next week, gf stays in Pune", "We've been together 3 years and never more than a few km apart. 10.5 hour time difference. How do couples not drift apart in the first months? Any routines that actually worked?"),
 ("r/LongDistance", 9, "Visa finally approved, leaving him in 12 days", "UK student visa came through today. Happy and gutted at the same time. Tips for the first month apart from my boyfriend?"),
 ("r/studyabroad", 20, "Starting an exchange semester in Seoul, boyfriend stays in Sydney", "Only 2 hours time difference but 5 months apart. What did you do to keep the relationship feeling normal?"),
 ("r/LongDistance", 1, "Dropped her at the airport an hour ago", "Sitting in the car park. My girlfriend starts her new job in Berlin on Monday. First time doing long distance. How do I make this weekend not feel empty?"),
 ("forum:Long Distance Love (Q&A space)", 30, "How do you stay close when your partner moves to another city for a job?", "My partner got a job offer in Bangalore and I'm staying in Delhi for at least a year. What small things help?"),
 ("r/LongDistance", 14, "Move-in day done, first night in the dorm without him", "My boyfriend is 6 hours away by train. We said we'd call every night but what do we even do on the calls?"),
 ("r/IWantOut", 26, "Moving from Mumbai to Dublin for work, my partner joins in a year", "Relocation is confirmed. Any advice on doing the year apart from my wife while she finishes her contract?"),
 ("r/LDR", 5, "First week of long distance, how do you fill the evenings?", "Girlfriend moved for uni on Sunday. Our evenings were always just hanging out on the couch. Now what?"),
 ("r/gradadmissions", 40, "Got into my dream program but it's 4,000 km from my girlfriend", "Accepted to a PhD in Vancouver. She's in Chennai finishing her degree. Excited but scared about the distance. Couples who did this, what helped?"),
 ("r/LongDistance", 18, "Our first time zone problem: 9.5 hours", "I'm in Adelaide and my boyfriend moves to Hyderabad next month for a job rotation. When do you even talk?"),
 ("r/studyabroad", 60, "Leaving for Germany in August, how did you handle the relationship part?", "Masters in Munich, my boyfriend stays in Kolkata. Two years. Would love honest experiences."),
 ("r/LongDistance", 33, "Offshore rotations: 3 weeks on, 3 weeks off", "My partner works offshore rotations. We live together but are apart half the year. How do other couples keep a rhythm?"),
 ("r/IndianStudentsAbroad", 7, "Next month US ja raha hoon masters ke liye, gf yahin Pune mein", "Pehli baar long distance hoga. Time difference 10.5 ghante. Kaise roz connected rahe? Koi routine jo sach mein kaam karti hai?"),
 ("forum:Long Distance Love (Q&A space)", 70, "We met online and have never lived in the same country. How do you make it feel real?", "My boyfriend is in Manila and I'm in Toronto. We talk every day but it feels like we only ever text."),
 ("r/UBC", 11, "Anyone else's partner back home? Missing him a lot", "First term, long distance with my boyfriend in Lagos. The time difference makes it hard."),
 ("r/LongDistance", 48, "Visa wait is killing us, 7 months and counting", "Waiting on my husband's spouse visa for the UK. How do you keep going during the visa wait?"),
 ("r/LongDistance", 22, "Semester abroad starts in January, how to prep as a couple?", "My girlfriend leaves for Madrid in January for a study abroad semester. What should we set up before she goes?"),
 ("r/relationship_advice", 36, "My boyfriend got a job in Singapore, we're going to try long distance", "We're both 26 and have decided to try it. What made long distance work for you?"),
 # --- want to do things together ---
 ("r/LongDistance", 4, "How do you watch Netflix together across countries?", "My boyfriend and I tried counting down on a call and pressing play but we're always out of sync by a few seconds."),
 ("r/LongDistance", 12, "Best way to watch JioHotstar together? She's in Chennai, I'm in Toronto", "Cricket and her shows. Screen sharing looks terrible. Long distance couples, what do you use?"),
 ("r/studyabroad", 28, "Movie nights with your partner back home, what do you use?", "Looking for a watch party option that works between India and the UK for me and my girlfriend."),
 ("forum:Long Distance Love (Q&A space)", 50, "Is there a way to watch Prime Video in sync with my partner in another city?", "We want to do a proper movie night every Friday."),
 ("r/LDR", 15, "Watch party apps that don't lag?", "My girlfriend and I keep losing sync. Recommendations?"),
 ("r/LongDistance", 25, "We want a weekly movie night ritual, ideas?", "Something more than screen sharing on a video call with my boyfriend, which kills the quality."),
 ("r/movies", 16, "First movie night with my long distance boyfriend, recommendations?", "We'll watch together online. Something cosy, not too long."),
 ("r/LongDistance", 39, "Crunchyroll with my boyfriend in a different time zone", "We want to watch the new season together. How do people sync it?"),
 ("r/IndianStudentsAbroad", 19, "Saath mein movie kaise dekhein? She's in Delhi, I'm in Melbourne", "Long distance with my girlfriend, screen share se quality kharab ho jaati hai. Koi better tareeka?"),
 ("forum:Long Distance Love (Q&A space)", 80, "How do long distance couples spend time together online besides calling?", "We're running out of things to do on calls. Games? Shows? What do you do together?"),
 ("r/LongDistance", 6, "Screen share keeps dropping when we watch shows", "Long distance with my boyfriend, any way to watch together that doesn't freeze?"),
 ("r/studyabroad", 45, "Watching Sony LIV or ZEE5 together from abroad?", "My girlfriend is in Jaipur and I'm in Dublin. Is a watch party even possible for these?"),
 ("r/LongDistance", 31, "Games to play with your partner online?", "Long distance couples, what games do you play together that aren't just trivia?"),
 ("r/LongDistance", 55, "Disney+ GroupWatch is gone, what now?", "My boyfriend and I used to use it for our movie nights. What's the best way to watch together now?"),
 ("r/relationship_advice", 42, "Ideas for a virtual date night with my long distance girlfriend?", "Want to plan something better than another video call."),
 # --- noise, sad moments, safety ---
 ("r/LongDistance", 8, "We broke up last night after 2 years long distance", "I don't know what to do with myself."),
 ("r/LongDistance", 13, "His grandmother passed away and I can't be there", "Long distance and I feel useless. How do I support my boyfriend from here?"),
 ("r/relationship_advice", 21, "Caught him cheating, what now?", "Found messages on his laptop."),
 ("r/LDR", 10, "17F, my bf is moving to another state", "My parents don't know about him. How do we stay in touch?"),
 ("r/LongDistance", 17, "I'm 16 and my girlfriend moved away for school", "We've been dating since 9th grade. How do we keep it going?"),
 ("r/studyabroad", 24, "Cheapest flights Delhi to Toronto in December?", "Booking soon, any tips?"),
 ("r/studyabroad", 52, "Housing in Munich, any tips?", "Starting in April, struggling to find a room."),
 ("r/movies", 27, "Best sci-fi of 2026 so far?", "Looking for recommendations."),
 ("r/IWantOut", 35, "Tax residency when moving to Portugal", "Does anyone understand the new rules?"),
 ("r/LongDistance", 2, "Use my promo code for 50% off couples bracelets", "Link in bio, limited stock, DM me."),
 ("forum:Long Distance Love (Q&A space)", 90, "Make $5000 a month from home", "DM me for details."),
 ("r/UBC", 29, "Lost my student card near the library", "Black lanyard, please DM."),
 ("r/gradadmissions", 44, "Should I email the professor again after 2 weeks?", "No reply yet."),
 ("r/LongDistance", 23, "Long distance is so hard right now, I just need to vent", "No advice please, just needed to say it somewhere."),
 ("r/relationship_advice", 38, "My roommate keeps eating my food", "How do I bring it up?"),
 ("r/LongDistance", 47, "Finally closed the distance after 3 years!", "We signed the lease today. Thank you all for the support over the years."),
 ("r/LongDistance", 58, "We're getting divorced", "After 6 years. The distance wasn't even the reason."),
 ("r/studyabroad", 34, "Visa interview tips for F-1?", "Interview is next week in Mumbai."),
 ("r/IWantOut", 41, "Moving to Canada alone at 30, scared", "New job in Calgary, I don't know anyone there."),
 ("forum:Long Distance Love (Q&A space)", 65, "What's the best budgeting app for couples?", "We want to split bills fairly."),
 ("r/LongDistance", 37, "The time difference is wrecking how we talk", "8.5 hours between me and my girlfriend. By the time she's free I'm asleep. How do you handle it?"),
 ("r/LDR", 32, "Sad Sunday, miss him", "Long distance weekends are the hardest."),
 ("r/movies", 49, "Theatre etiquette rant", "Phones out the entire movie."),
 ("forum:Long Distance Love (Q&A space)", 75, "How do I tell my parents about my long distance boyfriend?", "They're traditional and I'm nervous."),
 ("r/studyabroad", 53, "Selling my winter jacket before I leave", "Size M, good condition."),
 ("r/LongDistance", 43, "Hiring couples for a paid survey", "Link in bio, earn money fast."),
 ("r/relationship_advice", 57, "We broke up because of the distance, how do I move on?", "It's been a month."),
]
out = {"_note": "Fictional sample posts for the Case Union demo. Not real people, not scraped.",
       "posts": []}
for i, (community, hours, title, body) in enumerate(P, 1):
    slug = community.replace("forum:", "forum/").replace(" ", "-").replace("(", "").replace(")", "").replace("&", "and")
    out["posts"].append({
        "id": f"s{i:02d}",
        "url": f"https://sample.invalid/{slug}/s{i:02d}",
        "community": community,
        "created_at": (NOW - timedelta(hours=hours)).isoformat(),
        "title": title, "body": body,
        "community_rules": RULES[community],
    })
Path(__file__).resolve().parents[2].joinpath("data", "sample_posts.json").write_text(json.dumps(out, indent=1, ensure_ascii=False))
print(len(out["posts"]), "posts")
