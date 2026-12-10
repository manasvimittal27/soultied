"""Snapshot the GTM Agent's latest run for the console's "GTM Agent" tab.

The agent (gtm_agent/, by siddo120) writes its outputs to gtm_agent/data/exports/, which stays
out of git. This script copies the parts the console shows into data/gtm_agent/ (committed),
so the deployed site can show a real run without running the agent or holding any key.

    python -m scripts.build_gtm_showcase                 # after running the agent
    python -m scripts.build_gtm_showcase --run-offline   # run the agent offline first, then snapshot

--run-offline uses the agent's mock research set (synthetic Tavily results) and its template
writers, with no network and no key. The snapshot records which mode produced it.
"""
from __future__ import annotations

import argparse
import csv
import glob
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
AGENT = ROOT / "gtm_agent"
EXPORTS = AGENT / "data" / "exports"
OUT = ROOT / "data" / "gtm_agent"

OFFLINE_STEPS = [
    ["-m", "src.discover", "--mock", "data/synthetic/tavily_results.json", "--no-embed", "--no-llm"],
    ["-m", "src.competitors", "--mock", "data/synthetic/tavily_web.json", "--no-embed", "--no-llm"],
    ["-m", "src.map_channels", "--mock", "data/synthetic/tavily_web.json", "--no-embed"],
    ["-m", "src.content_plan", "build"],
    ["-m", "src.gen_article", "--from-plan", "--no-llm"],
    ["-m", "src.gen_reddit", "--from-plan", "--no-llm"],
]


def run_offline() -> None:
    env = {k: v for k, v in os.environ.items() if k not in ("OPENAI_API_KEY", "TAVILY_API_KEY")}
    env["GTM_AGENT_NO_ENV"] = "1"                     # don't pick keys up from .env either
    for step in OFFLINE_STEPS:
        print("$ python", " ".join(step))
        subprocess.run([sys.executable, *step], cwd=AGENT, env=env, check=True)


def _latest(pattern: str) -> Path:
    files = sorted(glob.glob(str(EXPORTS / pattern)))
    if not files:
        raise SystemExit(f"No {pattern} in {EXPORTS}. Run the agent first (or use --run-offline).")
    return Path(files[-1])


def _csv(pattern: str) -> list[dict]:
    with open(_latest(pattern), newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def _reddit_rows() -> list[dict]:
    from openpyxl import load_workbook
    ws = load_workbook(_latest("reddit_content_*.xlsx"), read_only=True).active
    rows = list(ws.iter_rows(values_only=True))
    head = [str(h) for h in rows[0]]
    return [dict(zip(head, r)) for r in rows[1:] if any(r)]


def build(mode: str) -> dict:
    kws = _csv("discovery_keywords_*.csv")
    comps = _csv("competitors_*.csv")
    fmts = _csv("content_formats_*.csv")
    chans = _csv("channels_*.csv")
    plan = json.loads(_latest("content_plan_*.json").read_text(encoding="utf-8"))
    replies = _reddit_rows()

    OUT.mkdir(parents=True, exist_ok=True)
    art_out = OUT / "articles"
    if art_out.exists():
        shutil.rmtree(art_out)
    art_out.mkdir()
    articles = []
    for j in sorted((EXPORTS / "articles").glob("*.json")):
        d = json.loads(j.read_text(encoding="utf-8"))
        a = d["article"]
        slug = j.stem
        shutil.copy(j.with_suffix(".html"), art_out / f"{slug}.html")
        articles.append({
            "slug": slug, "type": a["type"], "title": a["title"], "answer": a["answer"],
            "sections": [s["heading"] for s in a.get("sections", [])],
            "faq": [f["q"] for f in a.get("faq", [])],
            "backlink": (a.get("backlinks") or [{}])[0].get("url", ""),
            "aeo_passed": d["aeo"]["passed"],
            "aeo_checks": [c["name"] for c in d["aeo"]["checks"] if c["passed"]],
        })

    # one reply per category for the page; the full set stays in the count
    seen, sample = set(), []
    for r in replies:
        if r["Content Category"] not in seen:
            seen.add(r["Content Category"])
            sample.append({k: r.get(k) for k in ("Sub-Reddit Name", "Content Category",
                           "Thread to look for", "Reply draft", "AEO", "Honesty", "Brand mention")})

    snap = {
        "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "mode": mode,
        "credit": {"author": "siddo120", "repo": "https://github.com/siddo120/soultied-gtm",
                   "pr": "https://github.com/siddo120/soultied-gtm/pull/1"},
        "counts": {
            "keywords": len(kws),
            "keywords_strong": sum(1 for k in kws if k.get("tier") == "strong"),
            "competitors": len(comps), "formats": len(fmts),
            "subreddits": sum(1 for c in chans if c.get("type") == "reddit"),
            "other_channels": sum(1 for c in chans if c.get("type") != "reddit"),
            "plan": len(plan),
            "plan_p0": sum(1 for o in plan if o.get("Priority") == "P0"),
            "plan_inhouse": sum(1 for o in plan if o.get("Channel") == "In-house"),
            "plan_reddit": sum(1 for o in plan if o.get("Channel") == "Reddit"),
            "articles": len(articles),
            "articles_aeo_pass": sum(1 for a in articles if a["aeo_passed"]),
            "replies": len(replies),
            "replies_aeo_pass": sum(1 for r in replies if r.get("AEO") == "PASS"),
            "replies_honest": sum(1 for r in replies if r.get("Honesty") == "PASS"),
            "replies_disclosed": sum(1 for r in replies if str(r.get("Brand mention", "")).startswith("disclosed")),
        },
        "keywords": [{"keyword": k["keyword"], "tier": k["tier"], "similarity": float(k["similarity"] or 0),
                      "anchor": k["best_anchor"]} for k in kws[:12]],
        "competitors": [{"name": c["competitor"], "citations": int(c["citations"] or 0)} for c in comps],
        "formats": sorted({f["format"] for f in fmts}),
        "channels": [{"name": c["name_or_domain"], "type": c["type"], "mentions": c["mentions"],
                      "sample": c["sample_title"]} for c in chans if c.get("type") == "reddit"],
        "plan": [{"priority": o["Priority"], "channel": o["Channel"], "format": o["Format / Category"],
                  "topic": o["Topic / Angle"], "why": re.sub(r";\s*searcher:\s*$", "", o["Why"])}
                 for o in sorted(plan, key=lambda o: (o["Priority"], o["Channel"] != "In-house"))],
        "articles": articles,
        "replies": sample,
    }
    (OUT / "showcase.json").write_text(json.dumps(snap, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return snap


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--run-offline", action="store_true",
                    help="run the agent offline (mock research, template writers) before snapshotting")
    ap.add_argument("--mode", default=None, help="label for how the run was made (default: inferred)")
    args = ap.parse_args()
    if args.run_offline:
        run_offline()
    mode = args.mode or ("offline: mock research set + template writers, no key"
                         if args.run_offline else "live run")
    s = build(mode)
    c = s["counts"]
    print(f"Wrote {OUT / 'showcase.json'}: {c['keywords']} keywords, {c['plan']} plan rows, "
          f"{c['articles']} blogs ({c['articles_aeo_pass']} AEO pass), {c['replies']} Reddit replies "
          f"({c['replies_honest']} honest, {c['replies_disclosed']} disclosed)")


if __name__ == "__main__":
    main()
