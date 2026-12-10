"""Agent 3 — community / forum mapper (a ~weekly run).

Takes our relevant keywords, searches the open web scoped to communities (keyword + reddit
/ quora / forum), and maps WHERE our ICP's topics are discussed:
  - Subreddits (ranked by how many distinct keywords surface them), flagged NEW vs the
    subreddits already in config.yaml.
  - Quora questions, YouTube videos, forums, and competitor blogs / listicles (the last
    feed Agent 4).

Alignment: each channel's sample text is scored vs the value-prop anchors (embeddings,
lexical fallback) so off-topic hits ("Rave" the festival, generic forums) are dropped.

    python -m src.map_channels
    python -m src.map_channels --mock data/synthetic/tavily_web.json
    python -m src.map_channels --max-queries 12 --no-embed

Outputs: a weekly Markdown report + a channels sheet (.xlsx + .csv). Public web only;
nothing is posted or scraped from private profiles.
"""
from __future__ import annotations

import argparse
import csv
from collections import defaultdict
from datetime import date

from . import config as C
from .embed import Aligner
from . import websearch as W


def _known_subreddits(cfg: dict) -> set[str]:
    return {W.norm(s["name"]) for s in (cfg.get("subreddits") or []) if s.get("name")}


def run(mock_path: str | None = None, max_queries: int | None = None,
        use_embed: bool = True) -> dict:
    C.ensure_dirs()
    cfg = C.load_config()
    ch = cfg.get("channels", {})
    cap = max_queries if max_queries is not None else int(ch.get("max_queries", 30))
    max_results = int(ch.get("max_results", 8))

    keywords = W.relevant_keywords(cfg, intents=tuple(ch.get("keyword_intents",
                                   ["highest", "high"])), cap=cap)
    tactics = ch.get("tactics", ["reddit", "quora", "forum"])

    # build community-scoped queries: keyword + tactic
    queries: list[tuple[str, str]] = []       # (query, source_keyword)
    for kw in keywords:
        for t in tactics:
            queries.append((f"{kw} {t}", kw))
    queries = queries[:cap]
    print(f"Channel map: {len(queries)} community queries from {len(keywords)} keywords")

    mock = W.load_mock(mock_path) if mock_path else None
    api_key = W.get_api_key()
    if mock is None and not api_key:
        print("  ! No TAVILY_API_KEY and no --mock file. Add it to soultied.env or use --mock.")
        return {}
    if mock is not None:
        print(f"  MOCK mode: {mock_path} (no network, no spend)")

    # aggregate
    subs: dict[str, dict] = defaultdict(lambda: {"mentions": 0, "keywords": set(),
                                                 "sample_title": "", "sample_url": ""})
    others: dict[str, dict] = {}              # keyed by url, for quora/youtube/forum/web
    for q, kw in queries:
        for r in W.search(q, mock=mock, api_key=api_key, max_results=max_results):
            kind = W.classify_url(r["url"])
            if kind == "reddit":
                name = W.subreddit_of(r["url"])
                if not name:
                    continue
                s = subs[W.norm(name)]
                s["name"] = name
                s["mentions"] += 1
                s["keywords"].add(kw)
                if not s["sample_title"]:
                    s["sample_title"], s["sample_url"] = r["title"], r["url"]
            else:
                key = r["url"]
                if key and key not in others:
                    others[key] = {"type": kind, "title": r["title"], "url": r["url"],
                                   "content": r["content"], "keyword": kw,
                                   "domain": W.domain_of(r["url"])}

    # alignment filter (drop off-topic channels)
    anchors = cfg.get("discovery", {}).get("alignment", {}).get("anchors", [])
    align = Aligner(anchors, enabled=use_embed)
    min_align = float(ch.get("min_alignment", 0.30)) if align.method == "embeddings" \
        else align.min_keep
    print(f"  alignment = {align.method} (keep sample >= {min_align})")

    sub_list = list(subs.values())
    if sub_list:
        texts = [f"r/{s['name']} {s['sample_title']}" for s in sub_list]
        for s, sc in zip(sub_list, align.score(texts)):
            s["alignment"] = sc["score"]
    other_list = list(others.values())
    if other_list:
        texts = [f"{o['title']} — {o['content'][:160]}" for o in other_list]
        for o, sc in zip(other_list, align.score(texts)):
            o["alignment"] = sc["score"]

    for s in sub_list:
        s["n_keywords"] = len(s["keywords"])
    # A subreddit surfaced by 2+ of our (already ICP-aligned) keywords is trustworthy even
    # if one sample title scores low — don't drop it on a single weak snippet.
    sub_list = [s for s in sub_list
                if s["n_keywords"] >= 2 or s.get("alignment", 0) >= min_align]
    other_list = [o for o in other_list if o.get("alignment", 0) >= min_align]

    known = _known_subreddits(cfg)
    for s in sub_list:
        s["in_config"] = W.norm(s["name"]) in known
    sub_list.sort(key=lambda s: (-s["n_keywords"], -s["mentions"]))
    other_list.sort(key=lambda o: (o["type"], -o.get("alignment", 0)))

    stamp = date.today().strftime("%Y%m%d")
    summary = {
        "queries": len(queries), "subreddits": len(sub_list),
        "new_subreddits": sum(1 for s in sub_list if not s["in_config"]),
        "others": len(other_list), "method": align.method, "stamp": stamp,
    }
    md = _write_md(summary, sub_list, other_list, ch, mock_path)
    xlsx, csvp = _write_sheet(sub_list, other_list, stamp)
    print("\nWrote:")
    for p in (md, xlsx, csvp):
        print(f"  {p}")
    print(f"\nSummary: {summary['subreddits']} relevant subreddits "
          f"({summary['new_subreddits']} NEW to config), {summary['others']} other channels.")
    return summary


def _write_md(summ, subs, others, ch, mock_path) -> "C.Path":
    top_s = ch.get("report", {}).get("top_subreddits", 25)
    top_o = ch.get("report", {}).get("top_other", 20)
    mode = "MOCK (offline)" if mock_path else "live Tavily"
    L = [f"# Soultied — Weekly Channel Map · {summ['stamp']}", "",
         f"> Where our ICP's topics are discussed. Source: {mode}. "
         f"Alignment: {summ['method']}.", "",
         "## At a glance", "",
         f"- **{summ['subreddits']}** relevant subreddits "
         f"(**{summ['new_subreddits']} NEW** — not yet in `config.yaml`)",
         f"- **{summ['others']}** other channels (Quora / YouTube / forums / blogs)", ""]

    L += ["## Subreddits to target", "",
          "| Subreddit | Keywords | Mentions | In config? | Sample thread |",
          "|---|---|---|---|---|"]
    for s in subs[:top_s]:
        flag = "✅ yes" if s["in_config"] else "🆕 **NEW**"
        sample = f"[{(s['sample_title'] or '')[:48]}]({s['sample_url']})" \
            if s["sample_url"] else ""
        L.append(f"| r/{s['name']} | {s['n_keywords']} | {s['mentions']} | {flag} | "
                 f"{sample} |")
    L.append("")

    by_type: dict[str, list] = defaultdict(list)
    for o in others:
        by_type[o["type"]].append(o)
    labels = {"quora": "Quora questions", "youtube": "YouTube videos",
              "forum": "Forums", "substack": "Substacks",
              "web": "Blogs / listicles (→ feed Agent 4)"}
    for t in ("quora", "youtube", "forum", "substack", "web"):
        items = by_type.get(t, [])
        if not items:
            continue
        L += [f"## {labels[t]}", ""]
        for o in items[:top_o]:
            L.append(f"- [{(o['title'] or o['domain'])[:70]}]({o['url']}) "
                     f"· `{o['domain']}` · via `{o['keyword']}`")
        L.append("")

    L += ["---", "**Next:** add the 🆕 subreddits to `config.yaml → subreddits` (set "
          "`verified: false` so the scraper confirms them); the blogs/listicles are "
          "Agent 4's competitor-content input."]
    out = C.EXPORT_DIR / f"channels_{summ['stamp']}.md"
    out.write_text("\n".join(L), encoding="utf-8")
    return out


def _write_sheet(subs, others, stamp):
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "subreddits"
    ws.append(["subreddit", "distinct_keywords", "mentions", "in_config", "alignment",
               "sample_title", "sample_url"])
    for s in subs:
        ws.append([s["name"], s["n_keywords"], s["mentions"],
                   "yes" if s["in_config"] else "no", round(s.get("alignment", 0), 3),
                   s["sample_title"], s["sample_url"]])
    ws2 = wb.create_sheet("other_channels")
    ws2.append(["type", "domain", "title", "url", "via_keyword", "alignment"])
    for o in others:
        ws2.append([o["type"], o["domain"], o["title"], o["url"], o["keyword"],
                    round(o.get("alignment", 0), 3)])
    xlsx = C.EXPORT_DIR / f"channels_{stamp}.xlsx"
    wb.save(xlsx)

    csvp = C.EXPORT_DIR / f"channels_{stamp}.csv"
    with open(csvp, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["type", "name_or_domain", "distinct_keywords", "mentions",
                    "in_config", "alignment", "sample_title", "url"])
        for s in subs:
            w.writerow(["reddit", f"r/{s['name']}", s["n_keywords"], s["mentions"],
                        "yes" if s["in_config"] else "no",
                        round(s.get("alignment", 0), 3), s["sample_title"],
                        s["sample_url"]])
        for o in others:
            w.writerow([o["type"], o["domain"], "", "", "",
                        round(o.get("alignment", 0), 3), o["title"], o["url"]])
    return xlsx, csvp


def main():
    ap = argparse.ArgumentParser(description="Agent 3 — community / forum mapper")
    ap.add_argument("--mock")
    ap.add_argument("--max-queries", type=int, default=None)
    ap.add_argument("--no-embed", action="store_true")
    args = ap.parse_args()
    run(mock_path=args.mock, max_queries=args.max_queries, use_embed=not args.no_embed)


if __name__ == "__main__":
    main()
