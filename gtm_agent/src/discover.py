"""Stage 0 "Listen-out" — the outward-facing discovery + alignment agent.

AGENT 1 (keyword discovery)
  - Build simple keywords as seed + modifier ("best long distance couple apps").
  - Search each on the open web via Tavily.
  - Mine extra candidate keywords from the result titles/snippets (phrases we're missing).
  - Collect the result snippets as "what our ICP is actually searching" chunks.

AGENT 2 (alignment + founder report)
  - Score every candidate keyword AND every chunk by cosine similarity to the value-prop
    anchors (OpenAI embeddings; lexical fallback offline). Keep the ones above threshold.
  - A lived-situation search ("trouble having dates with my long distance gf") scores as
    highly as "best apps for long distance couples" — both are our ICP searching.
  - Dedupe keywords against the existing keyword bank, so the report surfaces what's NEW.
  - Write a Markdown digest for the founder + a ranked keywords sheet (.xlsx + .csv).

    python -m src.discover                                   # live
    python -m src.discover --mock data/synthetic/tavily_results.json   # offline, no spend
    python -m src.discover --max-queries 12 --no-llm         # a cheap sample run

Guardrails: public web only (Tavily), no posting, no personal data; max_queries x
max_results caps every run; nothing here contacts anyone.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
from datetime import date
from pathlib import Path

import yaml
from . import config as C
from .embed import Aligner
from .envload import load_env
from .keyword_extract import mine_candidates
from .llm import LLM

load_env()

TAVILY_URL = "https://api.tavily.com/search"
_WS = re.compile(r"\s+")
_QUESTION = re.compile(r"\b(how|what|any|anyone|anybody|does|do|is there|are there|"
                       r"can i|should i|ways to|tips for|help)\b", re.I)
_SITUATION = re.compile(r"\b(my (gf|bf|boyfriend|girlfriend|partner|husband|wife|so)|"
                        r"we('| a)re|just moved|going long distance|miss (him|her|them))\b",
                        re.I)


# --------------------------------------------------------------------------- queries
def build_queries(disc: dict) -> list[dict]:
    """seed + modifier -> simple keywords. Returns [{query, type, seed}], de-duped."""
    seeds = disc.get("seeds", [])
    mods = disc.get("modifiers", {})
    prefixes = mods.get("prefix", [])
    suffixes = mods.get("suffix", [])
    rows: list[dict] = []
    seen: set[str] = set()

    def add(q: str, typ: str, seed: str):
        key = _norm(q)
        if key and key not in seen:
            seen.add(key)
            rows.append({"query": q, "type": typ, "seed": seed})

    for s in seeds:
        add(s, "seed", s)
    for s in seeds:
        for p in prefixes:
            add(f"{p} {s}", "prefix", s)
    for s in seeds:
        for suf in suffixes:
            add(f"{s} {suf}", "suffix", s)

    cap = int(disc.get("tavily", {}).get("max_queries", 40))
    return rows[:cap]


def _norm(s: str) -> str:
    return _WS.sub(" ", (s or "").strip().lower())


# --------------------------------------------------------------------------- search
def tavily_search(query: str, disc: dict, api_key: str) -> list[dict]:
    import requests
    tv = disc.get("tavily", {})
    body = {
        "api_key": api_key,
        "query": query,
        "search_depth": tv.get("search_depth", "basic"),
        "max_results": int(tv.get("max_results", 6)),
        "include_answer": bool(tv.get("include_answer", False)),
    }
    r = requests.post(TAVILY_URL, json=body, timeout=45)
    r.raise_for_status()
    data = r.json()
    return [
        {"title": x.get("title", ""), "url": x.get("url", ""),
         "content": x.get("content", ""), "score": x.get("score", 0.0)}
        for x in data.get("results", [])
    ]


def mock_search(query: str, mock: dict) -> list[dict]:
    """Mock returns results for the query, or the '*' fallback bucket."""
    return mock.get(query) or mock.get(_norm(query)) or mock.get("*", [])


# --------------------------------------------------------------------------- bank
def existing_bank_phrases(cfg: dict) -> set[str]:
    """Everything we already target: config bank phrases + seeds + extracted yaml."""
    out: set[str] = set()
    for spec in (cfg.get("keyword_bank") or {}).values():
        for p in spec.get("phrases", []):
            out.add(_norm(p))
    for s in (cfg.get("discovery", {}).get("seeds") or []):
        out.add(_norm(s))
    extracted = C.EXPORT_DIR / "keywords_extracted.yaml"
    if extracted.exists():
        try:
            doc = yaml.safe_load(extracted.read_text(encoding="utf-8")) or {}
            for phrases in (doc.get("keyword_bank_extracted") or {}).values():
                for p in phrases:
                    out.add(_norm(p))
        except Exception:
            pass
    return out


def in_bank(phrase: str, bank: set[str]) -> bool:
    n = _norm(phrase)
    if n in bank:
        return True
    # near-match: phrase contained in a known one or vice versa (avoid re-reporting dups)
    for b in bank:
        if n in b or b in n:
            if abs(len(n) - len(b)) <= 6:
                return True
    return False


# --------------------------------------------------------------------------- why-note
WHY_SYSTEM = """You are a growth strategist for Soultied, an app for long-distance couples \
(watch movies/shows in sync, play games for two, a shared pixel-art room, daily letters). \
For each keyword, give ONE short clause on why it's worth targeting for Soultied and the \
kind of searcher behind it. Output ONLY JSON: {"notes":[{"keyword","why","searcher"}]}. \
Keep each 'why' under 14 words. No hype."""


def why_notes(keywords: list[str], model: str | None) -> dict[str, dict]:
    llm = LLM(model)
    if not llm.available or not keywords:
        return {}
    user = "KEYWORDS:\n" + "\n".join(f"- {k}" for k in keywords)
    try:
        raw = llm.complete(WHY_SYSTEM, user, json_mode=True, max_tokens=1200,
                           temperature=0.3)
        notes = json.loads(raw).get("notes", [])
        return {_norm(n.get("keyword", "")): n for n in notes}
    except Exception as e:
        print(f"  (why-notes LLM failed: {type(e).__name__}; skipping notes)")
        return {}


# --------------------------------------------------------------------------- run
def run(mock_path: str | None = None, max_queries: int | None = None,
        depth: str | None = None, use_embed: bool = True, use_llm: bool = True,
        top: int | None = None, model: str | None = None) -> dict:
    C.ensure_dirs()
    cfg = C.load_config()
    disc = cfg.get("discovery", {})
    if max_queries is not None:
        disc.setdefault("tavily", {})["max_queries"] = max_queries
    if depth:
        disc.setdefault("tavily", {})["search_depth"] = depth

    queries = build_queries(disc)
    print(f"Discovery: {len(queries)} seed+modifier queries "
          f"(depth={disc.get('tavily', {}).get('search_depth', 'basic')}, "
          f"max_results={disc.get('tavily', {}).get('max_results', 6)})")

    # ---- search ------------------------------------------------------------
    mock = None
    api_key = os.getenv("TAVILY_API_KEY", "")
    if mock_path:
        mock = json.loads(Path(mock_path).read_text(encoding="utf-8"))
        print(f"  MOCK mode: {mock_path} (no network, no spend)")
    elif not api_key:
        print("  ! No TAVILY_API_KEY in .env and no --mock file. Nothing to search.")
        print("    Add TAVILY_API_KEY to .env, or run with "
              "--mock data/synthetic/tavily_results.json")
        return {}

    results: list[dict] = []        # flat: each result carries its source query/type/seed
    per_seed: dict[str, dict] = {}
    for q in queries:
        try:
            hits = (mock_search(q["query"], mock) if mock
                    else tavily_search(q["query"], disc, api_key))
        except Exception as e:
            print(f"  search failed for {q['query']!r}: {type(e).__name__}")
            hits = []
        seed = q["seed"]
        per_seed.setdefault(seed, {"results": 0})
        per_seed[seed]["results"] += len(hits)
        for h in hits:
            text = f"{h['title']} {h['content']}"
            results.append({**h, "query": q["query"], "qtype": q["type"], "seed": seed,
                            "icp_point": bool(_QUESTION.search(text) or
                                              _SITUATION.search(text)),
                            "situation": bool(_SITUATION.search(text))})
    # dedupe results by URL: the SAME page surfacing under many queries is one chunk,
    # but how many queries found it is useful demand signal (hit_count).
    uniq: dict[str, dict] = {}
    for r in results:
        key = r["url"] or f"title::{_norm(r['title'])}"
        if key in uniq:
            uniq[key]["hit_count"] += 1
            if r["score"] > uniq[key]["score"]:
                uniq[key]["score"] = r["score"]
        else:
            uniq[key] = {**r, "hit_count": 1}
    uniq_results = list(uniq.values())
    print(f"  {len(results)} web results → {len(uniq_results)} unique pages "
          f"across {len(per_seed)} seeds")

    # ---- candidate keywords -----------------------------------------------
    # (a) the seed+modifier queries themselves are clean simple keywords
    cand: dict[str, dict] = {}
    for q in queries:
        cand[_norm(q["query"])] = {"keyword": q["query"], "type": q["type"],
                                   "source": "seed+modifier"}
    # (b) mine extra phrases from the (unique) titles/snippets (ones we may be missing).
    # Keep only multi-word phrases — single generic words ("relationship") aren't keywords.
    corpus = [(r["url"], r["title"], r["content"]) for r in uniq_results]
    mined = mine_candidates(corpus, top=(top or disc.get("report", {}).get(
        "top_keywords", 40)) * 3) if corpus else []
    for m in mined:
        n = _norm(m["phrase"])
        if len(n.split()) < 2:
            continue
        if n not in cand:
            cand[n] = {"keyword": m["phrase"], "type": "mined", "source": "snippet-mined"}
    print(f"  {len(cand)} candidate keywords "
          f"({sum(1 for c in cand.values() if c['type'] == 'mined')} mined from snippets)")

    # ---- alignment (Agent 2) ----------------------------------------------
    anchors = disc.get("alignment", {}).get("anchors", [])
    align = Aligner(
        anchors, enabled=use_embed,
        min_keep=disc.get("alignment", {}).get("min_similarity"),
        strong=disc.get("alignment", {}).get("strong_similarity"),
    )
    print(f"  alignment method = {align.method} "
          f"(keep>={align.min_keep}, strong>={align.strong})")

    cand_list = list(cand.values())
    kw_scores = align.score([c["keyword"] for c in cand_list]) if cand_list else []
    bank = existing_bank_phrases(cfg)
    kept_kw: list[dict] = []
    for c, s in zip(cand_list, kw_scores):
        if s["tier"] == "below":
            continue
        kept_kw.append({**c, "score": s["score"], "tier": s["tier"],
                        "best_anchor": s["best_anchor"],
                        "in_bank": in_bank(c["keyword"], bank)})
    kept_kw.sort(key=lambda d: (d["tier"] != "strong", -d["score"]))

    # chunks: score the (unique) ICP search snippets
    chunk_scores = align.score(
        [f"{r['title']} — {r['content'][:200]}" for r in uniq_results]) \
        if uniq_results else []
    kept_chunks: list[dict] = []
    for r, s in zip(uniq_results, chunk_scores):
        if s["tier"] == "below":
            continue
        kept_chunks.append({**r, "score": s["score"], "tier": s["tier"],
                            "best_anchor": s["best_anchor"]})
    kept_chunks.sort(key=lambda d: (d["tier"] != "strong", -d["score"]))

    # ---- why-notes on the NEW kept keywords -------------------------------
    notes = {}
    if use_llm and disc.get("alignment", {}).get("why_note", True):
        new_kw = [k["keyword"] for k in kept_kw if not k["in_bank"]][:30]
        notes = why_notes(new_kw, model)
    for k in kept_kw:
        n = notes.get(_norm(k["keyword"]), {})
        k["why"] = n.get("why", "")
        k["searcher"] = n.get("searcher", "")

    stamp = date.today().strftime("%Y%m%d")
    summary = {
        "queries": len(queries), "results": len(results),
        "candidates": len(cand), "kept_keywords": len(kept_kw),
        "new_keywords": sum(1 for k in kept_kw if not k["in_bank"]),
        "strong": sum(1 for k in kept_kw if k["tier"] == "strong"),
        "kept_chunks": len(kept_chunks),
        "icp_chunks": sum(1 for c in kept_chunks if c["icp_point"]),
        "method": align.method, "stamp": stamp,
    }

    # ---- outputs -----------------------------------------------------------
    md = write_markdown(summary, kept_kw, kept_chunks, per_seed, disc, mock_path)
    xlsx, csvp = write_keyword_sheet(kept_kw, stamp)
    chunks_csv = write_chunks_csv(kept_chunks, stamp)

    print("\nWrote:")
    for p in (md, xlsx, csvp, chunks_csv):
        if p:
            print(f"  {p}")
    print(f"\nSummary: {summary['new_keywords']} new keywords to target "
          f"({summary['strong']} strong), {summary['icp_chunks']} ICP search chunks.")
    return summary


# --------------------------------------------------------------------------- writers
def write_markdown(summ, kept_kw, kept_chunks, per_seed, disc, mock_path) -> Path:
    top_kw = disc.get("report", {}).get("top_keywords", 40)
    top_ch = disc.get("report", {}).get("top_chunks", 25)
    method_note = ("real embeddings (OpenAI)" if summ["method"] == "embeddings"
                   else "lexical heuristic — add OPENAI_API_KEY for true cosine")
    mode_note = "MOCK (offline sample, no spend)" if mock_path else "live Tavily"

    L: list[str] = []
    L.append(f"# Soultied — Daily Discovery Report · {summ['stamp']}")
    L.append("")
    L.append(f"> What our ICP is searching online, and the keywords to target. "
             f"Source: {mode_note}. Alignment: {method_note}.")
    L.append("")
    L.append("## At a glance")
    L.append("")
    L.append(f"- **{summ['queries']}** seed+modifier queries → **{summ['results']}** web results")
    L.append(f"- **{summ['candidates']}** candidate keywords → "
             f"**{summ['kept_keywords']}** aligned with our value prop")
    L.append(f"- **{summ['new_keywords']} NEW keywords** to target "
             f"(**{summ['strong']}** strong-fit) — not yet in your bank")
    L.append(f"- **{summ['kept_chunks']}** relevant chunks to read "
             f"(**{summ['icp_chunks']}** are direct ICP questions/situations)")
    L.append("")

    new = [k for k in kept_kw if not k["in_bank"]][:top_kw]
    L.append("## 🎯 New keywords to target (not yet in your bank)")
    L.append("")
    if new:
        L.append("| Keyword | Tier | Sim | Type | Why it's us |")
        L.append("|---|---|---|---|---|")
        for k in new:
            tier = "🔥 strong" if k["tier"] == "strong" else "priority"
            L.append(f"| {k['keyword']} | {tier} | {k['score']} | {k['type']} | "
                     f"{k.get('why', '')} |")
    else:
        L.append("_Nothing new above threshold this run._")
    L.append("")

    covered = [k for k in kept_kw if k["in_bank"]][:15]
    if covered:
        L.append("## 🔁 Already in your bank (confirmed still relevant)")
        L.append("")
        L.append(", ".join(f"`{k['keyword']}`" for k in covered))
        L.append("")

    L.append("## 👂 What our ICP is actually searching")
    L.append("")
    L.append("_A lived-situation search counts as much as a 'best apps' search — "
             "both are our ICP._")
    L.append("")
    shown = kept_chunks[:top_ch]
    if shown:
        for c in shown:
            tag = "situation" if c["situation"] else ("question" if c["icp_point"]
                                                      else "listicle")
            fire = "🔥 " if c["tier"] == "strong" else ""
            title = c["title"] or "(untitled)"
            snippet = _WS.sub(" ", c["content"])[:160]
            L.append(f"- {fire}**[{tag}]** {title} — _{snippet}…_  ")
            hits = f" · found by {c['hit_count']} queries" if c.get("hit_count", 1) > 1 \
                else ""
            L.append(f"  sim {c['score']} · via `{c['query']}`{hits} · "
                     f"[source]({c['url']})")
    else:
        L.append("_No chunks above threshold this run._")
    L.append("")

    L.append("## 🌱 Seed coverage")
    L.append("")
    for seed, v in per_seed.items():
        L.append(f"- `{seed}` → {v['results']} results")
    L.append("")
    L.append("---")
    L.append("**Next:** keep `Tier = strong` keywords for the content plan; the ICP "
             "chunks are the real questions to answer honestly (deep-dives, not plugs). "
             "New keywords can top up `config.yaml → keyword_bank`.")
    L.append("")

    out = C.EXPORT_DIR / f"discovery_{summ['stamp']}.md"
    out.write_text("\n".join(L), encoding="utf-8")
    return out


def write_keyword_sheet(kept_kw: list[dict], stamp: str):
    from openpyxl import Workbook
    cols = ["keyword", "type", "in_bank", "similarity", "tier", "best_anchor",
            "why", "searcher"]
    # new first, then strong, then score
    rows = sorted(kept_kw, key=lambda d: (d["in_bank"], d["tier"] != "strong",
                                          -d["score"]))
    wb = Workbook()
    ws = wb.active
    ws.title = "keywords"
    ws.append(cols)
    for k in rows:
        ws.append([k["keyword"], k["type"], "no" if not k["in_bank"] else "yes",
                   k["score"], k["tier"], k["best_anchor"], k.get("why", ""),
                   k.get("searcher", "")])
    xlsx = C.EXPORT_DIR / f"discovery_keywords_{stamp}.xlsx"
    wb.save(xlsx)

    csvp = C.EXPORT_DIR / f"discovery_keywords_{stamp}.csv"
    with open(csvp, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(cols)
        for k in rows:
            w.writerow([k["keyword"], k["type"], "no" if not k["in_bank"] else "yes",
                        k["score"], k["tier"], k["best_anchor"], k.get("why", ""),
                        k.get("searcher", "")])
    return xlsx, csvp


def write_chunks_csv(kept_chunks: list[dict], stamp: str):
    if not kept_chunks:
        return None
    cols = ["tier", "similarity", "hit_count", "icp_point", "situation", "query",
            "best_anchor", "title", "url", "content"]
    out = C.EXPORT_DIR / f"discovery_chunks_{stamp}.csv"
    with open(out, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(cols)
        for c in kept_chunks:
            w.writerow([c["tier"], c["score"], c.get("hit_count", 1), c["icp_point"],
                        c["situation"], c["query"], c["best_anchor"], c["title"],
                        c["url"], _WS.sub(" ", c["content"])])
    return out


def main():
    ap = argparse.ArgumentParser(description="Soultied discovery + alignment agent")
    ap.add_argument("--mock", help="path to a mock Tavily results JSON (offline)")
    ap.add_argument("--max-queries", type=int, default=None)
    ap.add_argument("--depth", choices=["basic", "advanced"], default=None)
    ap.add_argument("--no-embed", action="store_true", help="lexical alignment only")
    ap.add_argument("--no-llm", action="store_true", help="skip the why-notes LLM call")
    ap.add_argument("--top", type=int, default=None)
    ap.add_argument("--model", default=None)
    args = ap.parse_args()
    run(mock_path=args.mock, max_queries=args.max_queries, depth=args.depth,
        use_embed=not args.no_embed, use_llm=not args.no_llm, top=args.top,
        model=args.model)


if __name__ == "__main__":
    main()
