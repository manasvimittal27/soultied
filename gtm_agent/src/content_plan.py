"""The Content Plan — the bridge between Radar (research, Stage A) and Studio (generation).

Radar's outputs (discovery keywords, competitor content formats, channel map) are turned into
a ranked queue of OPPORTUNITIES — one row per (channel x format/category x keyword cluster).
The founder then OWNS that queue: he opens the Excel and edits five columns —

    decision          Include | Skip           (blank = Include)
    topic_override    rewrite the angle/title   (wins over the suggested Topic)
    format_override   change the format/category
    priority_override P0 | P1 | P2
    notes             free-text steer — injected verbatim into the generation prompt

Studio (gen_article / gen_reddit) then DRAINS the edited plan instead of inventing topics.

    python -m src.content_plan build              # Radar -> ranked plan (xlsx + json)
    python -m src.content_plan build --merge      # keep my edits from the previous plan
    python -m src.content_plan show               # print the current plan

Output: data/exports/content_plan_YYYYMMDD.xlsx  (+ .json machine mirror)
"""
from __future__ import annotations

import argparse
import csv
import glob
import json
import math
import re
from datetime import date
from pathlib import Path

from . import config as C
from .soultied_facts import best_backlink

# competitor content "format" (as mined by Agent 4) -> AEO article type we can generate
FORMAT_MAP = {
    "alternative": "alternatives", "alternatives": "alternatives",
    "comparison": "comparison", "vs": "comparison",
    "how-to": "how_to", "how to": "how_to", "howto": "how_to",
    "listicle": "listicle", "list": "listicle", "best": "listicle",
    "review": "guide", "guide": "guide", "research": "research", "faq": "faq",
}
FOUNDER_COLS = ["decision", "topic_override", "format_override", "priority_override", "notes"]
PLAN_COLS = ["id", "Channel", "Priority", "Format / Category", "Topic / Angle",
             "Keyword cluster", "Target", "Score", "Why"] + FOUNDER_COLS


# --------------------------------------------------------------------------- helpers
def _latest(pattern: str) -> Path | None:
    hits = sorted(glob.glob(str(C.EXPORT_DIR / pattern)))
    return Path(hits[-1]) if hits else None


def _read_csv(path: Path | None) -> list[dict]:
    if not path or not path.exists():
        return []
    with open(path, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:60]


def _fnum(x, default=0.0) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return default


def _band(scores: list[float], score: float) -> str:
    """Quantile band WITHIN a channel so both channels get P0s."""
    if not scores:
        return "P1"
    s = sorted(scores, reverse=True)
    top = s[max(0, int(len(s) * 0.25) - 1)]
    mid = s[max(0, int(len(s) * 0.70) - 1)]
    return "P0" if score >= top else ("P1" if score >= mid else "P2")


# --------------------------------------------------------------------------- Radar -> opportunities
def _inhouse_opps(keywords: list[dict], formats: list[dict]) -> list[dict]:
    """Cluster keywords by their routed Soultied feature, pair each with evidenced formats."""
    # how often each competitor-proven format appears (citation signal)
    fmt_freq: dict[str, int] = {}
    brands: list[str] = []
    for f in formats:
        t = FORMAT_MAP.get((f.get("format") or "").strip().lower())
        if t:
            fmt_freq[t] = fmt_freq.get(t, 0) + 1
        b = (f.get("brand") or "").strip()
        if b and b.lower() not in {x.lower() for x in brands}:
            brands.append(b)
    if not fmt_freq:
        fmt_freq = {"comparison": 3, "alternatives": 2, "how_to": 2, "listicle": 1}
    max_freq = max(fmt_freq.values())
    comp = (brands[0] if brands else "Teleparty")

    # cluster keywords by best_anchor (the feature they route to)
    clusters: dict[str, dict] = {}
    for k in keywords:
        kw = (k.get("keyword") or "").strip()
        if not kw:
            continue
        anchor = (k.get("best_anchor") or kw).strip()
        sim = _fnum(k.get("similarity"))
        tier = (k.get("tier") or "").strip().lower()
        if tier == "weak" and sim < 0.45:
            continue
        c = clusters.setdefault(anchor, {"anchor": anchor, "kws": [], "sim": 0.0,
                                         "searcher": k.get("searcher", "")})
        c["kws"].append(kw)
        c["sim"] = max(c["sim"], sim)

    # pick a sensible format per cluster theme + build a suggested title
    opps = []
    for c in clusters.values():
        theme = c["anchor"]
        kws = c["kws"]
        low = theme.lower()
        if "watch" in low or "movie" in low or "sync" in low:
            fmt, title = "how_to", f"How to {theme} in a long-distance relationship"
        elif "app" in " ".join(kws).lower() or "best" in low:
            fmt, title = "listicle", f"Best apps for {theme} in 2026"
        else:
            fmt, title = "comparison", f"Soultied vs {comp}: {theme} compared"
        url, anchor_text = best_backlink(theme + " " + " ".join(kws))
        # score: keyword strength + format citation-frequency + cluster breadth + brand fit
        fit = 1.0 if url.rstrip("/").endswith(("watch", "plus")) else 0.6
        score = round(c["sim"] * 0.5
                      + (fmt_freq.get(fmt, 1) / max_freq) * 0.3
                      + min(len(kws), 5) / 5 * 0.1
                      + fit * 0.1, 3)
        opps.append({
            "id": f"inhouse-{fmt}-{_slug(theme)}",
            "Channel": "In-house",
            "Format / Category": fmt,
            "Topic / Angle": title,
            "Keyword cluster": ", ".join(kws[:6]),
            "Target": f"{anchor_text} → {url}",
            "Score": score,
            "Why": f"{len(kws)} kw (sim {c['sim']:.2f}); {fmt} is competitor-proven "
                   f"({fmt_freq.get(fmt,0)} cited); searcher: {c['searcher'][:48]}",
        })
    return opps


def _reddit_opps(channels: list[dict]) -> list[dict]:
    """Rank the generator's category x subreddit combos using the live channel map."""
    from .gen_reddit import CATEGORIES
    # index channel signal by subreddit name (lowercased, no r/)
    chan = {}
    for c in channels:
        if (c.get("type") or "").lower() != "reddit":
            continue
        name = (c.get("name_or_domain") or "").strip().lstrip("r/").lower()
        chan[name] = {"align": _fnum(c.get("alignment"), 0.5),
                      "mentions": _fnum(c.get("mentions"), 1),
                      "distinct": _fnum(c.get("distinct_keywords"), 1)}
    opps = []
    for cat, spec in CATEGORIES.items():
        for sub in spec["subs"]:
            sig = chan.get(sub.lower(), {"align": 0.45, "mentions": 1, "distinct": 1})
            score = round(sig["align"] * 0.6
                          + min(math.log1p(sig["mentions"]) / 3.5, 1.0) * 0.25
                          + min(sig["distinct"] / 8, 1.0) * 0.15, 3)
            evidenced = sub.lower() in chan
            opps.append({
                "id": f"reddit-{_slug(cat)}-{sub.lower()}",
                "Channel": "Reddit",
                "Format / Category": cat,
                "Topic / Angle": f"r/{sub}: {cat}",
                "Keyword cluster": ", ".join(spec["keywords"][:6]),
                "Target": f"r/{sub}",
                "Score": score,
                "Why": (f"align {sig['align']:.2f}, {int(sig['mentions'])} mentions, "
                        f"{int(sig['distinct'])} kw"
                        + ("" if evidenced else "; not yet in channel map (baseline)"))
                       + ("" if spec["brandable"] else "; empathy-only (no brand)"),
            })
    return opps


def build(stamp: str | None = None, merge: bool = False) -> Path:
    C.ensure_dirs()
    stamp = stamp or date.today().strftime("%Y%m%d")
    kws = _read_csv(_latest("discovery_keywords_*.csv"))
    fmts = _read_csv(_latest("content_formats_*.csv"))
    chans = _read_csv(_latest("channels_*.csv"))
    if not (kws or chans):
        raise SystemExit("No Radar outputs found. Run src.discover / src.competitors / "
                         "src.map_channels first (data/exports/*.csv).")

    opps = _inhouse_opps(kws, fmts) + _reddit_opps(chans)
    # priority bands within each channel
    for channel in ("In-house", "Reddit"):
        scores = [o["Score"] for o in opps if o["Channel"] == channel]
        for o in opps:
            if o["Channel"] == channel:
                o["Priority"] = _band(scores, o["Score"])
    # blank founder columns
    for o in opps:
        for col in FOUNDER_COLS:
            o.setdefault(col, "")
    # carry prior founder edits forward (customization survives a re-research)
    if merge:
        prior = load(latest_only=True, apply_overrides=False)
        pri = {p["id"]: p for p in prior}
        kept = 0
        for o in opps:
            p = pri.get(o["id"])
            if p and any(p.get(col) for col in FOUNDER_COLS):
                for col in FOUNDER_COLS:
                    o[col] = p.get(col, "")
                kept += 1
        print(f"  merged founder edits from previous plan: {kept} rows carried forward")

    opps.sort(key=lambda o: (o["Channel"], {"P0": 0, "P1": 1, "P2": 2}[o["Priority"]],
                             -o["Score"]))
    _write_xlsx(opps, stamp)
    jpath = C.EXPORT_DIR / f"content_plan_{stamp}.json"
    jpath.write_text(json.dumps(opps, indent=2, ensure_ascii=False), encoding="utf-8")
    xpath = C.EXPORT_DIR / f"content_plan_{stamp}.xlsx"
    n0 = sum(1 for o in opps if o["Priority"] == "P0")
    print(f"Content Plan: {len(opps)} opportunities "
          f"({sum(1 for o in opps if o['Channel']=='In-house')} in-house, "
          f"{sum(1 for o in opps if o['Channel']=='Reddit')} reddit) · {n0} are P0")
    print(f"  wrote {xpath}")
    print("  → open it, set decision/topic_override/notes, then run Studio with --from-plan")
    return xpath


# --------------------------------------------------------------------------- editable Excel
def _write_xlsx(opps: list[dict], stamp: str) -> Path:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.datavalidation import DataValidation
    wb = Workbook(); ws = wb.active; ws.title = "Content Plan"
    head_fill = PatternFill("solid", fgColor="8E2F28")
    founder_fill = PatternFill("solid", fgColor="E2B359")
    head_font = Font(bold=True, color="F4E8D0")
    wrap = Alignment(wrap_text=True, vertical="top")
    widths = {"id": 30, "Channel": 10, "Priority": 9, "Format / Category": 20,
              "Topic / Angle": 44, "Keyword cluster": 34, "Target": 30, "Score": 8,
              "Why": 40, "decision": 11, "topic_override": 36, "format_override": 16,
              "priority_override": 10, "notes": 34}
    for ci, name in enumerate(PLAN_COLS, 1):
        c = ws.cell(1, ci, name)
        c.fill = founder_fill if name in FOUNDER_COLS else head_fill
        c.font = Font(bold=True, color="2B1E1C") if name in FOUNDER_COLS else head_font
        c.alignment = Alignment(vertical="center", wrap_text=True)
        ws.column_dimensions[get_column_letter(ci)].width = widths.get(name, 16)
    ws.freeze_panes = "B2"; ws.row_dimensions[1].height = 28
    pri_fill = {"P0": "F6C9C3", "P1": "FBE6C5", "P2": "E7E7E7"}
    for o in opps:
        ws.append([o.get(k, "") for k in PLAN_COLS])
        ri = ws.max_row
        ws.row_dimensions[ri].height = 70
        for ci in range(1, len(PLAN_COLS) + 1):
            ws.cell(ri, ci).alignment = wrap
        pc = ws.cell(ri, PLAN_COLS.index("Priority") + 1)
        pc.fill = PatternFill("solid", fgColor=pri_fill.get(o["Priority"], "FFFFFF"))
    # dropdowns on the founder columns
    dcol = get_column_letter(PLAN_COLS.index("decision") + 1)
    dv = DataValidation(type="list", formula1='"Include,Skip"', allow_blank=True)
    ws.add_data_validation(dv); dv.add(f"{dcol}2:{dcol}{ws.max_row}")
    pcol = get_column_letter(PLAN_COLS.index("priority_override") + 1)
    pv = DataValidation(type="list", formula1='"P0,P1,P2"', allow_blank=True)
    ws.add_data_validation(pv); pv.add(f"{pcol}2:{pcol}{ws.max_row}")
    out = C.EXPORT_DIR / f"content_plan_{stamp}.xlsx"
    wb.save(out)
    return out


# --------------------------------------------------------------------------- Studio reads this
def load(path: str | Path | None = None, latest_only: bool = False,
         apply_overrides: bool = True) -> list[dict]:
    """Read the (founder-edited) plan. With apply_overrides, returns effective, non-skipped
    opportunities with founder edits folded in and a `guidance` field (the notes)."""
    import openpyxl
    p = Path(path) if path else _latest("content_plan_*.xlsx")
    if not p or not p.exists():
        return []
    ws = openpyxl.load_workbook(p).active
    hdr = [c.value for c in ws[1]]
    rows = []
    for raw in ws.iter_rows(min_row=2, values_only=True):
        rows.append({hdr[i]: (raw[i] if i < len(raw) else None) for i in range(len(hdr))})
    if not apply_overrides:
        return [{k: (v or "") for k, v in r.items()} for r in rows]

    out = []
    for r in rows:
        if str(r.get("decision") or "").strip().lower() == "skip":
            continue
        fmt = str(r.get("format_override") or r.get("Format / Category") or "").strip()
        topic = str(r.get("topic_override") or r.get("Topic / Angle") or "").strip()
        pri = str(r.get("priority_override") or r.get("Priority") or "P1").strip()
        out.append({
            "id": r.get("id"), "channel": r.get("Channel"),
            "format": fmt, "topic": topic, "priority": pri,
            "keywords": str(r.get("Keyword cluster") or ""),
            "target": str(r.get("Target") or ""),
            "guidance": str(r.get("notes") or "").strip(),
        })
    out.sort(key=lambda o: {"P0": 0, "P1": 1, "P2": 2}.get(o["priority"], 1))
    return out


def apply_edits(edits: list[dict], path: str | Path | None = None) -> dict:
    """Write the founder's edits into the plan Excel — the conversational-gate path.

    Each edit targets a row by `id` (exact) or `match` (case-insensitive substring of the
    id or topic) and sets any of: decision, topic_override, format_override,
    priority_override, notes. Returns {applied, unmatched}.
    """
    import openpyxl
    p = Path(path) if path else _latest("content_plan_*.xlsx")
    if not p or not p.exists():
        raise SystemExit("No content plan to edit — run build first.")
    ws = openpyxl.load_workbook(p).active
    hdr = [c.value for c in ws[1]]
    col = {h: i + 1 for i, h in enumerate(hdr)}
    rows = {ws.cell(r, col["id"]).value: r for r in range(2, ws.max_row + 1)}
    norm = lambda s: re.sub(r"[^a-z0-9]+", " ", str(s or "").lower()).strip()
    applied, unmatched = 0, []
    for e in edits:
        targets = []
        if e.get("id") and e["id"] in rows:
            targets = [rows[e["id"]]]
        elif e.get("match"):
            m = norm(e["match"])
            for idv, ri in rows.items():
                hay = norm(idv) + " | " + norm(ws.cell(ri, col["Topic / Angle"]).value)
                if m and m in hay:
                    targets.append(ri)
                    if not e.get("all"):     # first match only unless bulk
                        break
        if not targets:
            unmatched.append(e.get("id") or e.get("match"))
            continue
        for r in targets:
            for fcol in FOUNDER_COLS:
                if fcol in e and e[fcol] is not None:
                    ws.cell(r, col[fcol]).value = e[fcol]
            applied += 1
    ws.parent.save(p)
    return {"applied": applied, "unmatched": unmatched, "path": str(p)}


def main():
    ap = argparse.ArgumentParser(description="Content Plan — Radar's ranked queue for the founder")
    ap.add_argument("cmd", choices=["build", "show"], nargs="?", default="build")
    ap.add_argument("--merge", action="store_true", help="carry my edits from the last plan")
    args = ap.parse_args()
    if args.cmd == "show":
        for o in load(apply_overrides=False):
            print(f"  [{o.get('Priority')}] {o.get('Channel'):9} {o.get('Format / Category'):20} "
                  f"{(o.get('topic_override') or o.get('Topic / Angle'))[:50]}"
                  f"{'  (SKIP)' if str(o.get('decision')).lower()=='skip' else ''}")
    else:
        build(merge=args.merge)


if __name__ == "__main__":
    main()
