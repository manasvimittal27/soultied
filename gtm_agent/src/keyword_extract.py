"""Hybrid keyword extraction — learn the language that gets LDR-activity posts seen.

Corpus = the scraped posts that are about activities / watching together (the Soultied
wedge). Two stages:
  1) STATISTICAL (free, deterministic): mine 1-3 gram candidate phrases, score by
     frequency x phrase-length x salience, drop stopwords/boilerplate.
  2) LLM (optional): cluster the candidates into themes, label each, and note WHY it
     drives visibility + an example. Falls back to grouping by the config keyword bank.

Output: a ranked, themed keyword bank -> data/exports/keywords_extracted.yaml, and rows
the Excel export picks up. This feeds the generators (what language to write in) and can
top up config.yaml's hand-curated bank.

    python -m src.keyword_extract              # auto (LLM if key)
    python -m src.keyword_extract --top 40
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
from collections import Counter
from pathlib import Path

import yaml

from . import config as C
from .llm import LLM

ACTIVITY_GROUPS = {"activities_and_apps", "watch_together"}

STOP = set("""a an the and or but if then else of to in on for with without from into over
under about as at by is are was were be been being this that these those it its it's i you
we they he she my your our their me us them do does did doing done have has had having will
would should could can cant can't just so not no yes all any some more most much many lot
really very too also only even still ever never now today day week weeks months year years
time times want wants need needs looking look like feel feels feeling get got getting make
makes made out up down off than there here what when where who how why which while because
our are what's im i'm we're thing things something anything someone anyone my our his her
their he's she's they're been long distance ldr partner boyfriend girlfriend bf gf""".split())

TOKEN = re.compile(r"[a-z][a-z'+-]*")


def _posts(db: Path) -> list[tuple[str, str, str]]:
    """Return (id, title, selftext) for activity/watch-tagged posts."""
    con = sqlite3.connect(db)
    con.row_factory = sqlite3.Row
    rows = con.execute(
        "SELECT id, title, selftext, keyword_groups, group_name FROM posts").fetchall()
    con.close()
    out = []
    for r in rows:
        groups = (r["keyword_groups"] or "")
        if any(g in groups for g in ACTIVITY_GROUPS) or r["group_name"] == "watch_intent":
            out.append((r["id"], r["title"] or "", r["selftext"] or ""))
    return out


def _ngrams(text: str, n: int) -> list[str]:
    toks = TOKEN.findall(text.lower())
    grams = []
    for i in range(len(toks) - n + 1):
        gram = toks[i:i + n]
        if gram[0] in STOP or gram[-1] in STOP:
            continue
        if sum(1 for w in gram if w in STOP) > (1 if n == 3 else 0):
            continue
        grams.append(" ".join(gram))
    return grams


def mine_candidates(corpus: list[tuple[str, str, str]], top: int) -> list[dict]:
    counts: Counter = Counter()
    example_of: dict[str, str] = {}
    for _id, title, body in corpus:
        text = f"{title}. {body}"
        for n in (2, 3, 1):
            for g in _ngrams(text, n):
                counts[g] += (1 if n == 1 else n)      # weight longer phrases
                example_of.setdefault(g, title or body[:80])
    # score = weighted frequency; prefer multi-word phrases
    scored = []
    for phrase, c in counts.items():
        words = phrase.split()
        if c < 2 and len(words) == 1:
            continue
        salience = c * (1 + 0.6 * (len(words) - 1))
        scored.append({"phrase": phrase, "count": c, "score": round(salience, 1),
                       "example": example_of.get(phrase, "")})
    scored.sort(key=lambda d: d["score"], reverse=True)
    return scored[:top]


LLM_SYSTEM = """You are a Reddit growth strategist for Soultied, an app for long-distance \
couples (watch in sync, play games, shared room, letters). You are given candidate keyword \
phrases mined from real LDR-activity posts. Cluster them into 4-7 THEMES. For each phrase \
worth keeping, output JSON: {"keywords":[{"phrase","theme","why","example_intent"}]}, where \
'why' is one short clause on why this phrase helps a post get seen / found by the right \
people, and 'example_intent' is the kind of post it signals. Drop generic/irrelevant \
phrases. Keep it tight. Output ONLY the JSON object."""


def llm_cluster(candidates: list[dict], model: str | None) -> list[dict] | None:
    llm = LLM(model)
    if not llm.available:
        return None
    phrases = [c["phrase"] for c in candidates]
    user = "CANDIDATE PHRASES:\n" + "\n".join(f"- {p}" for p in phrases)
    try:
        raw = llm.complete(LLM_SYSTEM, user, json_mode=True, max_tokens=1200, temperature=0.3)
        data = json.loads(raw)
        kws = data.get("keywords", [])
        by_phrase = {c["phrase"]: c for c in candidates}
        for k in kws:
            src = by_phrase.get(k.get("phrase", ""), {})
            k["score"] = src.get("score", 0)
            k["example"] = src.get("example", k.get("example_intent", ""))
        kws.sort(key=lambda d: d.get("score", 0), reverse=True)
        return kws
    except Exception as e:
        print(f"  (LLM clustering failed: {type(e).__name__}; using heuristic themes)")
        return None


def heuristic_themes(candidates: list[dict]) -> list[dict]:
    """Group candidates by matching the config keyword bank themes (no LLM)."""
    bank = C.load_config().get("keyword_bank", {})
    theme_terms = {theme: set(" ".join(spec.get("phrases", [])).lower().split())
                   for theme, spec in bank.items()}
    out = []
    for c in candidates:
        words = set(c["phrase"].split())
        best, overlap = "activities_and_apps", 0
        for theme, terms in theme_terms.items():
            o = len(words & terms)
            if o > overlap:
                best, overlap = theme, o
        out.append({"phrase": c["phrase"], "theme": best, "score": c["score"],
                    "why": "high-frequency phrase in activity/watch posts",
                    "example": c["example"]})
    return out


def run(top: int = 40, model: str | None = None) -> list[dict]:
    C.ensure_dirs()
    corpus = _posts(C.DB_PATH)
    print(f"Keyword corpus: {len(corpus)} activity/watch posts")
    if not corpus:
        print("  (no posts — run the scraper first)")
        return []
    candidates = mine_candidates(corpus, top)
    print(f"Mined {len(candidates)} candidate phrases (statistical)")

    themed = llm_cluster(candidates, model)
    backend = "hybrid:llm"
    if themed is None:
        themed = heuristic_themes(candidates)
        backend = "statistical+heuristic-themes"
    print(f"Keyword backend = {backend} | {len(themed)} themed keywords")

    # write an extracted bank yaml (grouped), for topping up config.yaml
    grouped: dict[str, list[str]] = {}
    for k in themed:
        grouped.setdefault(k["theme"], []).append(k["phrase"])
    out_yaml = C.EXPORT_DIR / "keywords_extracted.yaml"
    with open(out_yaml, "w", encoding="utf-8") as fh:
        yaml.safe_dump({"keyword_bank_extracted": grouped}, fh, sort_keys=False,
                       allow_unicode=True)
    print(f"  extracted bank -> {out_yaml}")
    return themed


def main():
    ap = argparse.ArgumentParser(description="Hybrid keyword extraction")
    ap.add_argument("--top", type=int, default=40)
    ap.add_argument("--model", default=None)
    args = ap.parse_args()
    rows = run(top=args.top, model=args.model)
    for r in rows[:20]:
        print(f"  [{r['theme']:<20}] {r['phrase']:<32} (score {r['score']}) — {r.get('why','')}")


if __name__ == "__main__":
    main()
