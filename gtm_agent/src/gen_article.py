"""In-house article generator -> AEO-validated, Soultied-branded HTML blog.

Drives off the keyword clusters (Agent 1) and competitor content formats (Agent 4): the
high-citation formats are listicle, alternatives, how_to, comparison, guide. Each article is:
  generate (LLM, Soultied voice) -> validate against src.aeo -> ONE repair pass on failures
  -> inject the single most-relevant Soultied backlink -> render the branded blog page.

ALL AEO checks must pass; the final status is printed and stored next to the HTML.

    python -m src.gen_article                                  # first default topic, live
    python -m src.gen_article --type alternatives --topic "Best Teleparty alternatives"
    python -m src.gen_article --all                            # the whole default plan
    python -m src.gen_article --no-llm                         # template demo (offline)
Output: data/exports/articles/<slug>.html  (+ <slug>.json source, + AEO status)
"""
from __future__ import annotations

import argparse
import json
import re
from datetime import date

from . import aeo, config as C
from . import blog_template
from .llm import LLM
from .soultied_facts import PRODUCT, best_backlink, best_cta, utmize

DEFAULT_PLAN = [
    ("listicle", "Best apps for long-distance couples in 2026"),
    ("alternatives", "The best Teleparty alternatives for watching together"),
    ("how_to", "How to watch movies together in a long-distance relationship"),
    ("comparison", "Soultied vs Paired vs Between: which couples app fits you"),
]

ARTICLE_SYSTEM = """You are a content writer for Soultied (a cosy shared pixel-art room for \
long-distance couples: watch in sync, play games for two, leave daily letters, a place that \
persists). Write an AEO-optimized article as JSON. STRICT rules — the output is validated:
- "answer": a direct 40-70 word answer to the article's core question, first thing, no preamble.
- "sections": 3-6 items. Each {"heading","body", and optionally "cta"}:
   * heading is descriptive or a real question, 3+ words, NEVER "Introduction/Overview/Conclusion".
   * body is 90-140 words that OPENS with a direct 1-2 sentence answer (answer-first), makes \
sense on its own, and NAMES specific things.
   * "cta": ADD this ONLY to the 1-2 sections whose body recommends actually DOING something on \
Soultied (e.g. setting up a watch party, playing a game, writing a letter). Shape: \
{"label":"<imperative button text, 2-4 words e.g. 'Start streaming now'>", \
"feature":"watch|plus|games|letters|room"}. Pick the feature the section is about. Omit "cta" \
on sections that don't recommend a Soultied action — do not force it.
- Name real entities throughout: specific apps (Teleparty, Rave, Scener, Kast, Watch2Gether, \
Paired, Between, Locket), real shows/games, prices, and numbers. Never vague ("this tool").
- Mention Soultied naturally in exactly ONE section as the shared-room option (watch in sync, \
games for two, a place that persists). Honest, concrete, no hype. Name streaming services in \
words, never logos. Flirty ok, never explicit.
- "faq": 3-5 {"q","a"} pairs; each "a" is a direct 1-3 sentence answer.
- If type is "comparison", also add "table": {"columns":[...], "rows":[[...],...]}.
Output ONLY JSON: {"type","title","meta_description","answer",\
"sections":[{"heading","body","cta"(optional)}],"faq":[{"q","a"}],"table"(optional)}."""

SOULTIED_FACTS = (f"Soultied facts you may use (do not invent others): {PRODUCT['one_liner']} "
                  f"Free tier: 3 Netflix/Prime nights a month, 5 games + 1 escape room, daily "
                  f"letters, YouTube together. Plus ($3.99/mo or $29.99/yr; ₹149/₹1,199 in "
                  f"India): unlimited movie nights, cameras & voice, karaoke, all 14 games + 4 "
                  f"escape rooms. 9 streaming services, 0 ads. One of you pays, you both get it.")


def _slug(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:70]


def _template_article(atype: str, topic: str) -> dict:
    return {
        "type": atype, "title": topic,
        "meta_description": f"{topic}: a practical, honest rundown for couples living apart.",
        "answer": ("The best setup for couples apart is one place that does three things: "
                   "watch shows in sync, play a quick game together, and leave small daily "
                   "notes. Teleparty syncs Netflix, Paired handles questions, and Soultied "
                   "keeps watching and playing in one shared room you both return to."),
        "sections": [
            {"heading": "What to look for in a long-distance app",
             "body": ("Pick for shared activity, not just chat. The apps that help most let "
                      "you watch Netflix or Prime Video in sync, play co-op games like Stardew "
                      "Valley, and keep a daily ritual. Teleparty covers syncing a show; Paired "
                      "and Between cover daily questions. Soultied puts watching, games and "
                      "letters in one room that persists between sessions, so date night has a "
                      "place to live. Free tiers matter on a student budget — check how many "
                      "movie nights are free before anything locks.")},
            {"heading": "How do you watch movies together when apart?",
             "body": ("Use a sync tool so play, pause and skip stay in step. Teleparty works on "
                      "Netflix but can desync; Soultied's watch party syncs Netflix, Prime Video "
                      "and YouTube with a chat, and on Plus adds cameras and voice so you see "
                      "each other during the show. You each need your own streaming account — "
                      "only play/pause and chat pass between you, never the video. Start with a "
                      "free movie night before paying for anything.")},
        ],
        "faq": [
            {"q": "What is the best free app for long-distance couples?",
             "a": "For watching together free, Soultied and Teleparty both sync Netflix; "
                  "Soultied also gives 5 free games and daily letters. For daily questions, "
                  "Paired's core is free."},
            {"q": "How can couples watch Netflix together long distance?",
             "a": "Use a watch-party tool that syncs playback. Soultied's watch party syncs "
                  "Netflix, Prime Video and YouTube with chat; each person needs their own "
                  "Netflix login."},
            {"q": "Are these apps worth paying for?",
             "a": "Plus tiers are worth it when both people are active. Soultied Plus ($3.99/mo) "
                  "unlocks unlimited movie nights, cameras, voice and all 14 games."},
        ],
    }


def _generate_dict(llm: LLM, atype: str, topic: str, repair: bool = True,
                   guidance: str = "") -> dict:
    if not llm.available:
        return _template_article(atype, topic)
    steer = (f"\nFOUNDER'S NOTE (follow this exactly): {guidance}\n" if guidance else "")
    user = (f"{SOULTIED_FACTS}\n\nARTICLE TYPE: {atype}\nTOPIC/TITLE: {topic}\n"
            f"{steer}Write the article now.")
    art = None
    for attempt in range(4 if repair else 1):
        try:
            raw = llm.complete(ARTICLE_SYSTEM, user, json_mode=True, max_tokens=2200,
                               temperature=0.75)
            cand = json.loads(raw)
            cand["type"] = atype
            cand.setdefault("title", topic)
        except Exception:
            return _template_article(atype, topic)
        rep = aeo.validate_article({**cand, "backlinks": [{"anchor": "x", "url": "x"}]})
        art = cand
        if rep["passed"]:
            break
        fails = [c for c in rep["checks"] if not c["passed"]]
        lines = []
        for c in fails:
            lines.append(f"- {c['name']}: {c['detail']}")
            if c["name"] == "sections_bite_sized":
                lines.append("  → EVERY section body must be 100-140 words. The ones marked "
                             "too short need 2-3 more concrete sentences (an example, a number, "
                             "a specific product/feature) while staying answer-first.")
        user += ("\n\nYour previous draft FAILED these checks — fix every one and rewrite the "
                 "full JSON:\n" + "\n".join(lines))
    return art or _template_article(atype, topic)


def generate_one(atype: str, topic: str, use_llm: bool = True, guidance: str = "") -> dict:
    llm = LLM()
    if not use_llm:
        llm.provider = None
        llm.name = "template(forced)"
    print(f"\nArticle: [{atype}] {topic}\n  backend = {llm.name}"
          + (f"\n  founder note: {guidance}" if guidance else ""))
    art = _generate_dict(llm, atype, topic, guidance=guidance)
    is_template = llm.available and not llm.healthy
    if is_template:
        print("  ⚠️  LLM NEVER SUCCEEDED — this article is hardcoded TEMPLATE text, "
              "not generated content.")
        print(f"      {llm.failures}/{llm.calls} live calls failed · last error: "
              f"{llm.last_error}")

    slug = _slug(topic)   # stable slug from the plan topic; also the UTM campaign id

    # hero backlink — the single most-relevant Soultied page, UTM-tagged
    anchor_text = " ".join([art.get("title", ""), art.get("answer", "")] +
                           [s.get("body", "") for s in art.get("sections", [])])
    url, anchor = best_backlink(anchor_text)
    url = utmize(url, campaign=slug, content="hero")
    art["backlinks"] = [{"anchor": anchor, "url": url}]

    # contextual inline CTAs — resolve each section's cta to a UTM-tagged button
    n_cta = 0
    for i, sec in enumerate(art.get("sections", []), 1):
        cta = sec.get("cta")
        if not isinstance(cta, dict):
            sec.pop("cta", None)
            continue
        feature = cta.get("feature") or cta.get("label", "")
        curl, default_label, fkey = best_cta(feature)
        label = (cta.get("label") or default_label).strip()
        sec["cta"] = {"label": label, "feature": fkey,
                      "url": utmize(curl, campaign=slug, content=f"{fkey}-s{i}")}
        n_cta += 1
    art["inline_ctas"] = n_cta

    report = aeo.validate_article(art)
    print(f"  AEO: {aeo.summarize(report)}  "
          f"(sections={report['metrics']['sections']}, faq={report['metrics']['faq']}, "
          f"entities={report['metrics']['entities']})")
    if not report["passed"]:
        for c in report["checks"]:
            if not c["passed"]:
                print(f"    ✗ {c['name']}: {c['detail']}")

    # render + write
    adir = C.EXPORT_DIR / "articles"
    adir.mkdir(parents=True, exist_ok=True)
    html = blog_template.render(art, url, anchor)
    html_path = adir / f"{slug}.html"
    html_path.write_text(html, encoding="utf-8")
    (adir / f"{slug}.json").write_text(
        json.dumps({"article": art, "aeo": report, "backlink": {"url": url, "anchor": anchor},
                    "generated": date.today().isoformat()}, indent=2, ensure_ascii=False),
        encoding="utf-8")
    print(f"  wrote {html_path}  (hero → {anchor} · {n_cta} inline CTA(s), all UTM-tagged)")
    return {"slug": slug, "type": atype, "title": art.get("title", topic),
            "passed": report["passed"], "html": str(html_path), "template": is_template}


def main():
    ap = argparse.ArgumentParser(description="In-house article generator (AEO + branded blog)")
    ap.add_argument("--type", choices=sorted(aeo.ALLOWED_TYPES), default=None)
    ap.add_argument("--topic", default=None)
    ap.add_argument("--all", action="store_true", help="generate the whole default plan")
    ap.add_argument("--from-plan", nargs="?", const="__latest__", default=None,
                    metavar="PATH",
                    help="drain the founder-edited Content Plan (latest, or a given xlsx)")
    ap.add_argument("--priority", choices=["P0", "P1", "P2"], default=None,
                    help="with --from-plan: only this priority and above")
    ap.add_argument("--max", type=int, default=None, help="with --from-plan: cap how many")
    ap.add_argument("--no-llm", action="store_true")
    args = ap.parse_args()

    if args.from_plan is not None:
        from . import content_plan
        rank = {"P0": 0, "P1": 1, "P2": 2}
        cap = rank.get(args.priority, 2)
        path = None if args.from_plan == "__latest__" else args.from_plan
        opps = [o for o in content_plan.load(path)
                if o["channel"] == "In-house" and rank.get(o["priority"], 1) <= cap]
        if args.max:
            opps = opps[:args.max]
        if not opps:
            print("No in-house opportunities in the plan (after filters). "
                  "Run src.content_plan build, edit it, then retry.")
            return
        print(f"Draining Content Plan: {len(opps)} in-house opportunities "
              f"(priority <= {args.priority or 'P2'})")
        def _norm(fmt: str) -> str:
            f = (fmt or "").strip().lower().replace("-", "_").replace(" ", "_")
            return f if f in aeo.ALLOWED_TYPES else "guide"
        plan = [(_norm(o["format"]), o["topic"], o["guidance"]) for o in opps]
    elif args.topic:
        plan = [(args.type or "guide", args.topic, "")]
    elif args.all:
        plan = [(t, topic, "") for t, topic in DEFAULT_PLAN]
    else:
        t, topic = DEFAULT_PLAN[0]
        plan = [(t, topic, "")]
    results = [generate_one(t, topic, use_llm=not args.no_llm, guidance=g)
               for t, topic, g in plan]
    ok = sum(1 for r in results if r["passed"])
    tmpl = sum(1 for r in results if r.get("template"))
    print(f"\n{ok}/{len(results)} articles pass all AEO checks.")
    if tmpl:
        print(f"⚠️  {tmpl}/{len(results)} are TEMPLATE fallbacks (LLM failed) — "
              "fix the API key and re-run before shipping.")


if __name__ == "__main__":
    main()
