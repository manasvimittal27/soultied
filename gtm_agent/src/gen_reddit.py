"""Reddit reply drafts -> the review Excel (AEO-gated, honesty-gated).

Adapted from siddo120/soultied-gtm (PR #1, "GTM Agent v2") for the main Soultied repo.
What changed, and why (the case rules: no fake users, a person approves anything public):

  - No seed posts. The original wrote Reddit POSTS in a made-up persona's voice. Starting a
    thread as a pretend couple is astroturfing, so this module drafts REPLIES only, for
    threads where a real person has already asked.
  - No personas. Replies are written as who we are: a student team. They never claim a
    partner, a relationship or "what worked for us".
  - Disclosure. In brandable categories the ONLY Soultied mention allowed is the disclosure
    sentence below. Empathy categories carry no brand at all.
  - Nothing is posted. Every draft lands in a review sheet; a person finds the real thread,
    reads it, and decides.

For each prioritized (subreddit x content category) it drafts ONE reply, checks it against
src.aeo AND honesty_check(), gives failures up to two LLM repair passes, and writes the final
PASS/FAIL to the sheet.

    python -m src.gen_reddit                       # live (uses OpenAI key)
    python -m src.gen_reddit --per-category 2 --no-llm   # template fallback, offline
Output: data/exports/reddit_content_YYYYMMDD.xlsx
"""
from __future__ import annotations

import argparse
import re
from datetime import date

from . import aeo, config as C
from .llm import LLM

DISCLOSURE = "Full disclosure: I'm on a student team working on growth ideas for Soultied."

# category -> subreddits, keyword cluster, whether a disclosed mention is appropriate,
# and the kind of thread a person should look for before replying
CATEGORIES = {
    "Product Recommendation Request": {
        "subs": ["LongDistance", "LDR", "dating", "datingoverthirty"],
        "keywords": ["best apps for long distance couples", "long distance couple apps",
                     "apps to watch movies together"], "brandable": True,
        "thread": "someone asks which apps long-distance couples actually use"},
    "LDR Date Ideas": {
        "subs": ["LongDistance", "LDR", "longdistancedating"],
        "keywords": ["long distance date ideas", "virtual date night",
                     "long distance date night"], "brandable": True,
        "thread": "someone asks for long-distance date-night ideas"},
    "Watch-Together / Movie Night": {
        "subs": ["LongDistance", "NetflixViewingParties"],
        "keywords": ["watch netflix together", "teleparty alternative",
                     "movie night long distance"], "brandable": True,
        "thread": "someone asks how to watch a film in sync with a partner far away"},
    "Games for Two": {
        "subs": ["LongDistance", "CoupleGaming", "gamerecommendations", "tabletop"],
        "keywords": ["games to play long distance", "co-op games for couples",
                     "online games for couples"], "brandable": True,
        "thread": "someone asks for games to play online with a partner"},
    "LDR Issues / Coping": {
        "subs": ["LongDistance", "LDR", "relationship_advice"],
        "keywords": ["long distance feeling boring", "keep the spark long distance"],
        "brandable": False,
        "thread": "someone says the distance feels flat or hard (empathy only, no brand)"},
    "Starting LDR / Trigger Moment": {
        "subs": ["studyAbroad", "internationalstudents", "f1visa"],
        "keywords": ["just went long distance", "study abroad relationship"],
        "brandable": False,
        "thread": "someone is about to move abroad and worried about the relationship "
                  "(empathy only, no brand)"},
}

VOICE = "student team (disclosed)"

COMMENT_SYSTEM = """You draft ONE Reddit reply to a real person's question. You are a student \
on a small team studying growth ideas for Soultied. You are NOT in a long-distance \
relationship: never invent a partner, a relationship, personal history, or "what worked for \
us". Share practical advice that long-distance couples commonly report, in plain words.
Style: crisp, warm, a little funny, reassuring.
Rules:
- Answer-first: open with a direct, useful answer, not a question or a greeting.
- Name specific things (real apps, games, shows, or concrete rituals) — no vague advice.
- {brand_rule}
- No links or URLs. No hype, no jargon; never explicit.
Output ONLY the reply text (no quotes)."""

BRAND_RULE_DISCLOSED = ("If it is useful to the poster, you may end with exactly this sentence "
                        "and nothing after it: \"" + DISCLOSURE + "\" Do not mention Soultied "
                        "anywhere else, and never claim to use it yourself.")
BRAND_RULE_NONE = ("Do NOT mention Soultied or any brand of ours at all — this is pure empathy "
                   "and practical help; the goal is trust, not promotion.")

# first-person relationship claims a student team cannot honestly make
_FAKE_EXPERIENCE = re.compile(
    r"\b(my|our) (partner|boyfriend|girlfriend|bf|gf|husband|wife|fianc[eé]e?|so|s\.o\.|"
    r"relationship|ldr)\b|\bfor us\b|\bme and my\b|\bwe (use|used|keep|kept|did|tried|love|"
    r"swear by)\b|\bwhen (i|we) (was|were) long distance\b", re.I)
_LINK = re.compile(r"https?://|www\.|\b[a-z0-9-]+\.(com|app|io|in|co)\b", re.I)
_STAFF_CLAIM = re.compile(r"soultied team|i work (at|for) soultied|our app|my app", re.I)


def honesty_check(text: str, brandable: bool) -> dict:
    """The rules a reply must meet before a person even reviews it."""
    t = text or ""
    mentions = len(re.findall(r"soultied", t, re.I))
    has_disclosure = DISCLOSURE.lower() in t.lower()
    checks = [
        {"name": "no_fake_experience", "passed": not _FAKE_EXPERIENCE.search(t),
         "detail": "claims a partner or 'what worked for us'"},
        {"name": "no_links", "passed": not _LINK.search(t), "detail": "contains a link"},
        {"name": "no_staff_claim", "passed": not _STAFF_CLAIM.search(t),
         "detail": "claims to be Soultied staff or owner"},
    ]
    if brandable:
        ok = mentions == 0 or (mentions == 1 and has_disclosure)
        checks.append({"name": "brand_only_in_disclosure", "passed": ok,
                       "detail": f"Soultied named {mentions}x; only the disclosure may name it"})
    else:
        checks.append({"name": "no_brand_in_empathy", "passed": mentions == 0,
                       "detail": f"Soultied named {mentions}x in an empathy-only category"})
    return {"passed": all(c["passed"] for c in checks), "checks": checks,
            "disclosed": has_disclosure, "mentions": mentions}


def _summ(rep: dict) -> str:
    fails = [c["name"] for c in rep["checks"] if not c["passed"]]
    return "PASS" if not fails else "FAIL(" + ",".join(fails) + ")"


# offline fallback drafts, one per category: written in the team's voice, no lived-experience claims
TEMPLATES = {
    "Product Recommendation Request": (
        "Depends on what you want to do together. For watching, Teleparty syncs Netflix and Rave "
        "covers YouTube; for daily check-ins, Paired sends one question a day; for games, Stardew "
        "Valley or Skribbl work over a call. Most couples here end up with one app per habit, so "
        "start with the habit you'd miss most."),
    "LDR Date Ideas": (
        "Pick a date with a shared activity, not just a call: cook the same recipe on video, watch "
        "the same film in sync on Netflix, or play a round of Skribbl and then a co-op game like "
        "It Takes Two. Plan it like a real date: same start time, dressed up, phones away. The "
        "ritual is what makes it feel like one."),
    "Watch-Together / Movie Night": (
        "Use a sync tool so play and pause stay matched. Teleparty works for Netflix in Chrome, Rave "
        "and Kast cover more services, and you each need your own streaming account. Keep a voice "
        "call running on the side so you laugh at the same moment; that is what makes it feel like "
        "the same sofa."),
    "Games for Two": (
        "Co-op beats competitive for long distance. Stardew Valley is the cosy pick, It Takes Two is "
        "built for exactly two players (the Friend's Pass means only one of you buys it), and "
        "Skribbl or Lichess are free in a browser. Keep one game as a standing weekly slot so it "
        "becomes a ritual."),
    "LDR Issues / Coping": (
        "Flat stretches are really common, and they usually mean the calls have turned into status "
        "reports, not that something is wrong. Swap one call a week for doing something side by "
        "side, a film in sync on Netflix or a short game like Stardew Valley, and keep one tiny daily "
        "habit, like a voice note before bed. It's okay to say out loud that it feels flat; the "
        "other person often feels it too."),
    "Starting LDR / Trigger Moment": (
        "The first month is the hardest, and a little planning helps more than worrying. Agree on "
        "one fixed call time that works across both time zones, keep one shared thing going (a show "
        "you only watch together on Netflix, or a game like Stardew Valley), and put the next visit "
        "on the calendar as soon as you can. Having a date to count down to changes a lot."),
}
_GENERIC = ("Doing things together beats just calling. A synced movie night on Netflix (Teleparty "
            "handles the sync), a short co-op game like Stardew Valley, and one tiny daily ritual "
            "you both protect, like a voice note before bed. Couples in this sub keep saying the "
            "ritual matters more than which app you pick.")


def _tmpl_comment(cat: str, brandable: bool) -> str:
    base = TEMPLATES.get(cat, _GENERIC)
    if brandable:
        base += " " + DISCLOSURE
    return base


def _generate(llm: LLM, sub: str, cat: str, spec: dict,
              repair: bool = True, guidance: str = "") -> dict:
    brandable = spec["brandable"]
    steer = (f"\nFOUNDER'S NOTE (follow exactly, within the rules): {guidance}"
             if guidance else "")
    sys = COMMENT_SYSTEM.format(brand_rule=BRAND_RULE_DISCLOSED if brandable
                                else BRAND_RULE_NONE)
    comment = _tmpl_comment(cat, brandable)
    backend = "template"
    if llm.available:
        user = (f"SUBREDDIT: r/{sub}\nCATEGORY: {cat}\n"
                f"The poster is asking about: {', '.join(spec['keywords'])}{steer}")
        for attempt in range(3 if repair else 1):
            try:
                txt = llm.complete(sys, user, max_tokens=300, temperature=0.85)
            except Exception:
                break
            if not (txt and txt.strip()):
                continue
            cand = txt.strip().strip('"')
            a = aeo.validate_reddit(cand, kind="comment", max_brand=1 if brandable else 0)
            h = honesty_check(cand, brandable)
            if h["passed"]:
                comment, backend = cand, llm.name   # never keep a dishonest draft
            if a["passed"] and h["passed"]:
                break
            fails = [c for c in a["checks"] + h["checks"] if not c["passed"]]
            user += ("\n\nFix these before replying: " +
                     "; ".join(f"{c['name']} ({c['detail']})" for c in fails))

    com_rep = aeo.validate_reddit(comment, kind="comment", max_brand=1 if brandable else 0)
    hon = honesty_check(comment, brandable)
    return {
        "Channel": "Reddit",
        "Sub-Reddit Name": f"r/{sub}",
        "Content Category": cat,
        "Thread to look for": (f"Reply only where {spec.get('thread', 'someone has asked')}. "
                               "Read the whole thread first; never start one."),
        "Keywords covered": ", ".join(spec["keywords"]),
        "Reply draft": comment,
        "AEO": aeo.summarize(com_rep),
        "Honesty": _summ(hon),
        "Voice": VOICE,
        "Brand mention": ("disclosed (student team), no link" if hon["disclosed"]
                          else "none" + ("" if brandable else " (empathy)")),
        "backend": backend,
    }


def _plan_tasks(path, priority):
    """(cat, sub, spec, guidance) tuples from the founder-edited Content Plan."""
    from . import content_plan
    rank = {"P0": 0, "P1": 1, "P2": 2}
    cap = rank.get(priority, 2)
    tasks = []
    for o in content_plan.load(None if path == "__latest__" else path):
        if o["channel"] != "Reddit" or rank.get(o["priority"], 1) > cap:
            continue
        cat = o["format"]                      # Format/Category holds the category for reddit
        sub = o["target"].lstrip("r/").strip() or "LongDistance"
        base = CATEGORIES.get(cat, {})
        kws = [k.strip() for k in o["keywords"].split(",") if k.strip()] or \
            base.get("keywords", ["long distance relationship"])
        spec = {"keywords": kws, "brandable": base.get("brandable", False),
                "thread": base.get("thread", "someone has asked")}
        tasks.append((cat, sub, spec, o["guidance"]))
    return tasks


def run(per_category: int = 2, use_llm: bool = True, seed: int = 7,
        from_plan=None, priority=None) -> list[dict]:
    C.ensure_dirs()
    llm = LLM()
    if not use_llm:                      # force the template path
        llm.provider = None
        llm.name = "template(forced)"
    print(f"Reddit reply backend = {llm.name}")

    rows: list[dict] = []
    if from_plan is not None:
        tasks = _plan_tasks(from_plan, priority)
        if not tasks:
            print("  no Reddit opportunities in the plan (after filters).")
            return []
        print(f"Draining Content Plan: {len(tasks)} Reddit opportunities "
              f"(priority <= {priority or 'P2'})")
        for cat, sub, spec, guidance in tasks:
            rows.append(_generate(llm, sub, cat, spec, guidance=guidance))
    else:
        for cat, spec in CATEGORIES.items():
            for sub in spec["subs"][:per_category]:
                rows.append(_generate(llm, sub, cat, spec))
    na = sum(1 for r in rows if r["AEO"] == "PASS")
    nh = sum(1 for r in rows if r["Honesty"] == "PASS")
    print(f"Drafted {len(rows)} Reddit replies ({na}/{len(rows)} pass AEO, "
          f"{nh}/{len(rows)} pass honesty)")
    if llm.available and not llm.healthy:
        n_tmpl = sum(1 for r in rows if r["backend"] == "template")
        print("\n  ⚠️  LLM NEVER SUCCEEDED — every row is hardcoded TEMPLATE text, "
              "not generated content.")
        print(f"      {llm.failures}/{llm.calls} live calls failed · last error: "
              f"{llm.last_error}")
        print(f"      {n_tmpl}/{len(rows)} rows are identical templates. "
              "Fix the API key and re-run before shipping.")
    return rows


# --------------------------------------------------------------------------- excel
REDDIT_COLS = [
    ("Channel", 10), ("Sub-Reddit Name", 18), ("Content Category", 24),
    ("Thread to look for", 40), ("Keywords covered", 30), ("Reply draft", 62),
    ("AEO", 14), ("Honesty", 16), ("Voice", 16), ("Brand mention", 22),
    ("decision", 12), ("edited_version", 48), ("notes", 20),
]


def export(rows: list[dict], stamp: str):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.datavalidation import DataValidation
    wb = Workbook(); ws = wb.active; ws.title = "Reddit"
    head_fill = PatternFill("solid", fgColor="8E2F28"); head_font = Font(bold=True, color="F4E8D0")
    wrap = Alignment(wrap_text=True, vertical="top")
    for ci, (name, width) in enumerate(REDDIT_COLS, 1):
        c = ws.cell(1, ci, name); c.fill = head_fill; c.font = head_font
        c.alignment = Alignment(vertical="center", wrap_text=True)
        ws.column_dimensions[get_column_letter(ci)].width = width
    ws.freeze_panes = "A2"; ws.row_dimensions[1].height = 24
    keys = [n for n, _ in REDDIT_COLS]
    for r in rows:
        ws.append([r.get(k, "") for k in keys])
    for ri in range(2, ws.max_row + 1):
        ws.row_dimensions[ri].height = 150
        for ci in range(1, len(REDDIT_COLS) + 1):
            ws.cell(ri, ci).alignment = wrap
        for ci in (7, 8):                                   # AEO, Honesty
            cell = ws.cell(ri, ci)
            good = str(cell.value) == "PASS"
            cell.fill = PatternFill("solid", fgColor="CDE4C8" if good else "F6C9C3")
    dcol = get_column_letter(11)
    dv = DataValidation(type="list", formula1='"Approve,Edit,Reject"', allow_blank=True)
    ws.add_data_validation(dv); dv.add(f"{dcol}2:{dcol}{ws.max_row}")
    out = C.EXPORT_DIR / f"reddit_content_{stamp}.xlsx"
    wb.save(out)
    return out


def main():
    ap = argparse.ArgumentParser(description="Reddit reply drafter (AEO + honesty gated)")
    ap.add_argument("--per-category", type=int, default=2)
    ap.add_argument("--from-plan", nargs="?", const="__latest__", default=None,
                    metavar="PATH",
                    help="drain the founder-edited Content Plan (latest, or a given xlsx)")
    ap.add_argument("--priority", choices=["P0", "P1", "P2"], default=None,
                    help="with --from-plan: only this priority and above")
    ap.add_argument("--no-llm", action="store_true")
    args = ap.parse_args()
    rows = run(per_category=args.per_category, use_llm=not args.no_llm,
               from_plan=args.from_plan, priority=args.priority)
    if rows:
        out = export(rows, date.today().strftime("%Y%m%d"))
        print(f"Wrote {out}")


if __name__ == "__main__":
    main()
