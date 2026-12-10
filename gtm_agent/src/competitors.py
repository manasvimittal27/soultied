"""Agent 4 — competitor + content-format research (a ~3-daily run).

Step A — WHO: find competitors cited on trusted forums (reddit / quora / "best apps"
listicles) by searching our keyword base, counting seed-list brand mentions in the
results, and (with an LLM) extracting extra brand names people name as alternatives.
Ranked by how often they're cited.

Step B — WHAT they ship: deep-search the top brands (brand + alternative/vs/review/how
to/blog) and classify each result's CONTENT FORMAT (how-to, listicle, comparison,
"X alternative", review, guide). The format tally → the 5-6 content ideas to plan.

    python -m src.competitors
    python -m src.competitors --mock data/synthetic/tavily_web.json
    python -m src.competitors --max-competitors 5 --no-llm

Outputs: a Markdown report + competitors.csv + content_formats.csv. Public web only.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
from collections import Counter, defaultdict
from datetime import date

from . import config as C
from . import websearch as W
from .embed import Aligner
from .llm import LLM

_RE_LISTICLE = re.compile(r"(^\s*\d+\b|\btop\s+\d+\b|\bbest\s+\d+\b|\b\d+\s+best\b)", re.I)
_RE_VS = re.compile(r"\bvs\.?\b|\bversus\b", re.I)
_RE_ALT = re.compile(r"\balternatives?\b", re.I)


def classify_format(title: str) -> str:
    t = (title or "").lower()
    if _RE_ALT.search(t):
        return "alternative"
    if _RE_VS.search(t):
        return "comparison"
    if "how to" in t:
        return "how-to"
    if _RE_LISTICLE.search(t):
        return "listicle"
    if "review" in t:
        return "review"
    if "guide" in t:
        return "guide"
    return "other"


EXTRACT_SYSTEM = """You are a competitive analyst for Soultied, an app for long-distance \
couples (watch together, games for two, shared room). Given forum/listicle snippets, list \
the PRODUCT / APP / BRAND names mentioned as tools people use (watch-party tools, couples \
apps, co-watching or co-play services) — competitors or alternatives. Output ONLY JSON: \
{"brands":["Name", ...]}. Real product names only; no generic words, no Soultied."""


def llm_extract_brands(snippets: list[str], model: str | None) -> list[str]:
    llm = LLM(model)
    if not llm.available or not snippets:
        return []
    user = "SNIPPETS:\n" + "\n".join(f"- {s[:240]}" for s in snippets[:60])
    try:
        raw = llm.complete(EXTRACT_SYSTEM, user, json_mode=True, max_tokens=500,
                           temperature=0.2)
        return [b.strip() for b in json.loads(raw).get("brands", []) if b.strip()]
    except Exception as e:
        print(f"  (brand extraction LLM failed: {type(e).__name__}; seed list only)")
        return []


# commodity comms / streaming / generic words are NOT product competitors (per the context
# doc, WhatsApp/FaceTime/Discord are "what couples already use"). Drop them from extraction.
_COMMODITY = {"couple", "couples", "facetime", "whatsapp", "discord", "zoom", "skype",
              "telegram", "messenger", "instagram", "snapchat", "phone", "app", "apps",
              "netflix", "prime video", "hulu", "disney+", "disney", "hbo max", "hbo",
              "youtube", "google meet", "meet", "text", "call", "video call"}


def _clean_brands(brands: list[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for b in brands:
        low = b.strip().lower()
        if len(low) < 3 or low in _COMMODITY or low in seen:
            continue
        seen.add(low)
        out.append(b.strip())
    return out


def run(mock_path: str | None = None, max_competitors: int | None = None,
        max_queries: int | None = None, use_llm: bool = True, use_embed: bool = True,
        model: str | None = None) -> dict:
    C.ensure_dirs()
    cfg = C.load_config()
    comp = cfg.get("competitors", {})
    seeds = comp.get("seed_competitors", [])
    anchors = cfg.get("discovery", {}).get("alignment", {}).get("anchors", [])
    top_n = max_competitors if max_competitors is not None \
        else int(comp.get("max_competitors", 8))
    cap = max_queries if max_queries is not None else int(comp.get("max_queries", 40))
    max_results = int(comp.get("max_results", 6))

    mock = W.load_mock(mock_path) if mock_path else None
    api_key = W.get_api_key()
    if mock is None and not api_key:
        print("  ! No TAVILY_API_KEY and no --mock file. Add it to soultied.env or use --mock.")
        return {}
    if mock is not None:
        print(f"  MOCK mode: {mock_path} (no network, no spend)")

    # ---- Step A: who is cited ---------------------------------------------
    keywords = W.relevant_keywords(cfg, cap=12)
    tactics = comp.get("mention_tactics", ["reddit", "quora"])
    mention_q = [f"{kw} {t}" for kw in keywords for t in tactics][:cap // 2]
    print(f"Competitors: {len(mention_q)} citation queries (who's mentioned)")

    cited: dict[str, set] = defaultdict(set)
    seen: list[tuple[str, str]] = []                   # (lowercased text, url)
    for q in mention_q:
        for r in W.search(q, mock=mock, api_key=api_key, max_results=max_results):
            seen.append((f"{r['title']} {r['content']}".lower(), r["url"] or ""))

    def tally(brands: list[str]):
        for b in brands:
            pat = re.compile(r"\b" + re.escape(b.lower()) + r"\b")   # word-boundary
            for low, url in seen:
                if pat.search(low):
                    cited[b].add(url)                  # distinct URLs = citations

    tally(seeds)
    # LLM-extract extra brands named in the snippets (minus commodity/comms noise),
    # then count their distinct citations
    extra = _clean_brands(llm_extract_brands([t for t, _ in seen], model)) if use_llm else []
    tally(extra)
    allbrands = list(dict.fromkeys(seeds + extra))     # seeds first, dedupe
    mentions = {b: len(cited[b]) for b in allbrands}
    ranked = sorted([b for b in allbrands if mentions[b] > 0],
                    key=lambda b: -mentions[b])
    if not ranked:                                     # nothing cited (thin mock/run)
        ranked = seeds[:top_n]
    top = ranked[:top_n]
    print(f"  {len(ranked)} competitors cited; deep-searching top {len(top)}: "
          f"{', '.join(top)}")

    # ---- Step B: what formats they ship -----------------------------------
    probe = comp.get("probe_modifiers", ["alternative", "vs", "review", "blog"])
    # "<brand> app <modifier>" — the "app" anchors ambiguous names (Between, Rave) to the
    # PRODUCT, not the English word, so probes don't pull in grammar/dictionary pages.
    probe_q = [(f"{b} app {m}", b) for b in top for m in probe][:cap]
    raw: list[dict] = []
    seen_urls: set[str] = set()
    for q, brand in probe_q:
        for r in W.search(q, mock=mock, api_key=api_key, max_results=max_results):
            if r["url"] and r["url"] in seen_urls:     # one piece counted once
                continue
            seen_urls.add(r["url"])
            fmt = classify_format(r["title"])
            if fmt == "other":
                continue
            raw.append({"format": fmt, "brand": brand, "title": r["title"],
                        "url": r["url"], "query": q,
                        "text": f"{r['title']} {r['content']}"})
    # alignment-filter: keep only pieces actually about LDR / couples / apps, so an
    # ambiguous brand name can't drag in off-topic results that merely matched the word.
    align = Aligner(anchors, enabled=use_embed)
    fmt_rows: list[dict] = []
    fmt_counts: Counter = Counter()
    if raw:
        for p, s in zip(raw, align.score([p["text"] for p in raw])):
            if s["tier"] == "below":
                continue
            p["alignment"] = s["score"]
            p.pop("text", None)
            fmt_rows.append(p)
            fmt_counts[p["format"]] += 1
    print(f"  {len(probe_q)} probes → {len(raw)} candidate pieces → "
          f"{len(fmt_rows)} on-topic ({align.method})")

    stamp = date.today().strftime("%Y%m%d")
    summary = {"competitors": len(ranked), "deep_searched": len(top),
               "formats": len(fmt_counts), "pieces": len(fmt_rows), "stamp": stamp}
    md = _write_md(summary, ranked, mentions, cited, fmt_counts, fmt_rows, comp, mock_path)
    cpath, fpath = _write_sheets(ranked, mentions, cited, fmt_rows, stamp)
    print("\nWrote:")
    for p in (md, cpath, fpath):
        print(f"  {p}")
    print(f"\nSummary: {summary['competitors']} competitors, "
          f"{summary['formats']} content formats across {summary['pieces']} pieces.")
    return summary


# one-line Soultied angle per format, for the "ideas to plan" section
_ANGLE = {
    "alternative": "Honest \"Teleparty / X alternative\" deep-dive — where each tool breaks "
                   "for couples, and the one-room answer.",
    "comparison": "True side-by-side (X vs Y vs Soultied) on the things couples apart "
                  "actually need: sync, cameras, something to come back to.",
    "how-to": "Genuinely useful how-to (watch in sync across time zones, set up a date "
              "night) that earns the mention.",
    "listicle": "A real, tested \"things to do / apps for long distance\" list — not a plug "
                "farm; Soultied earns its slot.",
    "review": "Plain-spoken review of what works and what doesn't for couples living apart.",
    "guide": "A proper guide to surviving the first months apart, anchored in rituals + "
             "co-presence.",
}


def _write_md(summ, ranked, mentions, cited, fmt_counts, fmt_rows, comp, mock_path):
    mode = "MOCK (offline)" if mock_path else "live Tavily"
    L = [f"# Soultied — Competitor & Content-Format Scan · {summ['stamp']}", "",
         f"> Who couples are pointed to, and what content those brands ship. "
         f"Source: {mode}.", "",
         "## At a glance", "",
         f"- **{summ['competitors']}** competitors cited "
         f"(deep-searched the top **{summ['deep_searched']}**)",
         f"- **{summ['formats']}** content formats across **{summ['pieces']}** pieces", "",
         "## Competitor leaderboard (by citations)", "",
         "| Competitor | Citations | Where it's cited |", "|---|---|---|"]
    for b in ranked[:15]:
        srcs = [u for u in cited.get(b, []) if u][:2]
        links = " · ".join(f"[src]({u})" for u in srcs) if srcs else "—"
        L.append(f"| {b} | {mentions[b]} | {links} |")
    L.append("")

    L += ["## Content formats in the wild", "",
          "| Format | Pieces | Examples |", "|---|---|---|"]
    by_fmt: dict[str, list] = defaultdict(list)
    for r in fmt_rows:
        by_fmt[r["format"]].append(r)
    for fmt, _n in fmt_counts.most_common():
        ex = by_fmt[fmt][:2]
        exs = "<br>".join(f"[{(e['title'] or '')[:46]}]({e['url']}) ({e['brand']})"
                          for e in ex)
        L.append(f"| **{fmt}** | {fmt_counts[fmt]} | {exs} |")
    L.append("")

    L += ["## 5–6 content-format ideas to plan", "",
          "_Derived from the formats above — the honest, deep-dive version, not plug spam._",
          ""]
    for i, (fmt, _n) in enumerate(fmt_counts.most_common(6), 1):
        L.append(f"{i}. **{fmt.title()}** — {_ANGLE.get(fmt, '')}")
    L += ["", "---", "**Next:** lock 5-6 formats here → these become the content plan the "
          "generator writes to (deep-dives that answer the ICP's real questions)."]
    out = C.EXPORT_DIR / f"competitors_{summ['stamp']}.md"
    out.write_text("\n".join(L), encoding="utf-8")
    return out


def _write_sheets(ranked, mentions, cited, fmt_rows, stamp):
    cpath = C.EXPORT_DIR / f"competitors_{stamp}.csv"
    with open(cpath, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["competitor", "citations", "cited_sources"])
        for b in ranked:
            w.writerow([b, mentions[b], " | ".join(list(cited.get(b, []))[:5])])
    fpath = C.EXPORT_DIR / f"content_formats_{stamp}.csv"
    with open(fpath, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["format", "brand", "title", "url", "query"])
        for r in fmt_rows:
            w.writerow([r["format"], r["brand"], r["title"], r["url"], r["query"]])
    return cpath, fpath


def main():
    ap = argparse.ArgumentParser(description="Agent 4 — competitor & content-format research")
    ap.add_argument("--mock")
    ap.add_argument("--max-competitors", type=int, default=None)
    ap.add_argument("--max-queries", type=int, default=None)
    ap.add_argument("--no-llm", action="store_true")
    ap.add_argument("--no-embed", action="store_true")
    ap.add_argument("--model", default=None)
    args = ap.parse_args()
    run(mock_path=args.mock, max_competitors=args.max_competitors,
        max_queries=args.max_queries, use_llm=not args.no_llm,
        use_embed=not args.no_embed, model=args.model)


if __name__ == "__main__":
    main()
