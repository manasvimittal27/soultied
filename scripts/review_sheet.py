"""The approval inbox as an Excel sheet, for a founder working offline or on a phone.

Idea and column layout from siddo120's marketer worksheet (co-author). It is the same
inbox, not a second one: export reads the pending drafts, import applies your decisions
through the same strict state machine as /inbox, and nothing is ever posted from here.

    python -m scripts.review_sheet export                  # every pending draft
    python -m scripts.review_sheet export --kind reply     # only Reddit replies
    python -m scripts.review_sheet import data/exports/review_20261202-0300.xlsx

In the sheet, pick a decision for each row (Approve / Edit / Reject), put your text in
"your edit" for Edit, and optionally a reason for Reject. Blank rows are left pending.
Machine nudges approved here still need `python -m scripts.machine send`.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation

from soultied_gtm import config, db, inbox

EXPORT_DIR = config.DATA_DIR / "exports"
DECISIONS = ("Approve", "Edit", "Reject")
COLUMNS = [  # (header, width)
    ("id", 6), ("kind", 11), ("where", 22), ("about", 40), ("why it was drafted", 40),
    ("draft", 70), ("brand check", 12), ("written by", 10),
    ("decision", 12), ("your edit", 60), ("reject reason", 24),
]
DECISION_COL, EDIT_COL, REASON_COL = 9, 10, 11   # 1-based

INK, PAPER, BUTTER, PAPER_LIGHT = "2B1E1C", "F4E8D0", "E2B359", "FFF8EA"


def _where(row: sqlite3.Row, meta: dict) -> str:
    return meta.get("community") or meta.get("hashtag") or row["target"]


def _about(meta: dict) -> str:
    return meta.get("post_excerpt") or meta.get("caption") or meta.get("trigger") or ""


def export(conn: sqlite3.Connection, kind: str | None = None, out: Path | None = None) -> tuple[Path, int]:
    rows = inbox.pending(conn, kind)
    wb = Workbook()
    ws = wb.active
    ws.title = "Review"
    ws.append([h for h, _ in COLUMNS])
    for i, (_, width) in enumerate(COLUMNS, 1):
        cell = ws.cell(row=1, column=i)
        cell.font = Font(bold=True, color=PAPER)
        cell.fill = PatternFill("solid", fgColor=INK)
        ws.column_dimensions[cell.column_letter].width = width
    for r in rows:
        meta = json.loads(r["meta_json"] or "{}")
        ws.append([r["id"], r["kind"], _where(r, meta), _about(meta)[:300], r["why"],
                   r["draft"], "pass" if r["brand_pass"] else "check", r["mode"], None, None, None])
    wrap = Alignment(wrap_text=True, vertical="top")
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = wrap
        row[DECISION_COL - 1].fill = PatternFill("solid", fgColor=BUTTER)
        row[EDIT_COL - 1].fill = PatternFill("solid", fgColor=PAPER_LIGHT)
    if rows:
        dv = DataValidation(type="list", formula1='"' + ",".join(DECISIONS) + '"', allow_blank=True,
                            showErrorMessage=True, errorTitle="Pick one", error="Approve, Edit or Reject")
        ws.add_data_validation(dv)
        col = ws.cell(row=1, column=DECISION_COL).column_letter
        dv.add(f"{col}2:{col}{len(rows) + 1}")
    ws.freeze_panes = "B2"

    notes = wb.create_sheet("How to use")
    for line in ("Pick Approve, Edit or Reject in the yellow column. Leave it blank to decide later.",
                 "Edit: write your version in 'your edit'. It replaces the draft and counts as approval.",
                 "Then run: python -m scripts.review_sheet import <this file>",
                 "Nothing is posted from this sheet. Approved Reddit/Instagram replies are posted by hand.",
                 "Approved machine nudges still need: python -m scripts.machine send"):
        notes.append([line])
    notes.column_dimensions["A"].width = 100

    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    out = out or EXPORT_DIR / f"review_{datetime.now().strftime('%Y%m%d-%H%M%S')}.xlsx"
    wb.save(out)
    return out, len(rows)


def import_sheet(conn: sqlite3.Connection, path: Path) -> dict[str, list[str]]:
    """Apply the decisions in a filled-in sheet. Returns lines grouped by outcome."""
    ws = load_workbook(path, read_only=True)["Review"]
    report: dict[str, list[str]] = {"approved": [], "edited": [], "rejected": [], "left pending": [],
                                    "already handled": [], "problems": []}
    for values in ws.iter_rows(min_row=2, values_only=True):
        if not values or values[0] is None:
            continue
        try:
            item_id = int(values[0])
        except (TypeError, ValueError):
            report["problems"].append(f"row with id {values[0]!r}: not a number")
            continue
        decision = str(values[DECISION_COL - 1] or "").strip().capitalize()
        edit_text = str(values[EDIT_COL - 1] or "").strip()
        reason = str(values[REASON_COL - 1] or "").strip()
        if not decision:
            report["left pending"].append(f"#{item_id}")
            continue
        if decision not in DECISIONS:
            report["problems"].append(f"#{item_id}: unknown decision {decision!r}")
            continue
        try:
            if inbox.get(conn, item_id)["status"] != "pending":
                report["already handled"].append(f"#{item_id}")
                continue
            if decision == "Approve":
                inbox.approve(conn, item_id, by="founder (sheet)")
                report["approved"].append(f"#{item_id}")
            elif decision == "Edit":
                if not edit_text:
                    report["problems"].append(f"#{item_id}: Edit chosen but 'your edit' is empty, left pending")
                    continue
                row = inbox.edit(conn, item_id, edit_text, by="founder (sheet)")
                note = "" if row["brand_pass"] else " (your edit trips a brand rule; kept anyway)"
                report["edited"].append(f"#{item_id}{note}")
            else:
                inbox.reject(conn, item_id, reason, by="founder (sheet)")
                report["rejected"].append(f"#{item_id}")
        except (KeyError, inbox.TransitionError) as exc:
            report["problems"].append(f"#{item_id}: {exc}")
    return report


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    ex = sub.add_parser("export", help="write pending drafts to an .xlsx")
    ex.add_argument("--kind", choices=["reply", "post", "email", "nudge", "ig_comment"])
    ex.add_argument("--out", type=Path)
    im = sub.add_parser("import", help="apply the decisions from a filled-in .xlsx")
    im.add_argument("path", type=Path)
    args = ap.parse_args()

    with db.session() as conn:
        if args.cmd == "export":
            out, n = export(conn, args.kind, args.out)
            print(f"Wrote {n} pending drafts -> {out}" if n else f"Nothing pending; wrote an empty sheet -> {out}")
            return
        if not args.path.exists():
            sys.exit(f"No such file: {args.path}")
        report = import_sheet(conn, args.path)
    for outcome, items in report.items():
        if items:
            print(f"{outcome:<16} {len(items):>3}  " + ", ".join(items[:12]) + (" …" if len(items) > 12 else ""))
    if not any(report[k] for k in ("approved", "edited", "rejected")):
        print("No decisions applied.")
    else:
        print("Done. Nothing was posted. Approved machine nudges still need: python -m scripts.machine send")


if __name__ == "__main__":
    main()
