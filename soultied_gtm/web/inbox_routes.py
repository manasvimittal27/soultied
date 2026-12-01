"""/inbox: the founder's approval page.

Local-only in the demo (no login). In production this sits behind the
founder's account, and the same actions are also offered on Telegram.
"""
from __future__ import annotations

import json

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from collections import Counter

from .. import inbox, instagram, radar
from .deps import get_conn, get_writer, page

router = APIRouter()


INBOX_TABS = [("all", "All", None), ("reddit", "Reddit", "reply"), ("instagram", "Instagram", "ig_comment"),
              ("machine", "Machine messages", "nudge"), ("carousels", "Carousels", "post"), ("emails", "Emails", "email")]


@router.get("/inbox", response_class=HTMLResponse)
def inbox_page(request: Request, show: str = "pending", kind: str = "all", conn=Depends(get_conn)):
    show = "all" if show == "all" else "pending"
    where = "status='pending'" if show == "pending" else "1=1"
    by_kind = Counter({r[0]: r[1] for r in conn.execute(f"SELECT kind, COUNT(*) FROM outbox WHERE {where} GROUP BY kind")})
    tabs = [{"key": k, "label": lbl, "n": (sum(by_kind.values()) if db_kind is None else by_kind.get(db_kind, 0))}
            for k, lbl, db_kind in INBOX_TABS]
    db_kind = {k: v for k, _, v in INBOX_TABS}.get(kind)
    kind = kind if kind in {k for k, _, _ in INBOX_TABS} else "all"
    params: tuple = ()
    if db_kind:
        where += " AND kind=?"
        params = (db_kind,)
    rows = conn.execute(f"SELECT * FROM outbox WHERE {where} ORDER BY id DESC LIMIT 100", params).fetchall()
    items = []
    for r in rows:
        meta = json.loads(r["meta_json"] or "{}")
        slides = None
        if r["kind"] == "post":
            try:
                slides = json.loads(r["draft"])
            except json.JSONDecodeError:
                slides = None
        items.append({"row": r, "reasons": json.loads(r["brand_reasons"] or "[]"), "meta": meta, "post": slides})
    log = conn.execute("SELECT * FROM decisions WHERE trigger LIKE 'outbox:%' ORDER BY id DESC LIMIT 30").fetchall()
    return page(request, "inbox.html", items=items, show=show, kind=kind, tabs=tabs,
                summary=inbox.summary(conn), log=log)


def _back(show: str = "pending") -> RedirectResponse:
    return RedirectResponse(f"/inbox?show={show}", status_code=303)


@router.post("/inbox/{item_id}/approve")
def approve(item_id: int, conn=Depends(get_conn)):
    inbox.approve(conn, item_id)
    return _back()


@router.post("/inbox/{item_id}/edit")
def edit(item_id: int, text: str = Form(...), conn=Depends(get_conn)):
    inbox.edit(conn, item_id, text)
    return _back()


@router.post("/inbox/{item_id}/reject")
def reject(item_id: int, reason: str = Form(""), conn=Depends(get_conn)):
    inbox.reject(conn, item_id, reason)
    return _back()


@router.post("/inbox/{item_id}/posted")
def posted(item_id: int, conn=Depends(get_conn)):
    if inbox.get(conn, item_id)["kind"] == "ig_comment":
        instagram.mark_posted(conn, item_id)      # posted by hand (or a simulated mention reply)
    else:
        inbox.mark_posted(conn, item_id)
    return _back("all")


@router.get("/radar", response_class=HTMLResponse)
def radar_page(request: Request, conn=Depends(get_conn)):
    return _radar_view(request, conn)


@router.post("/radar/paste", response_class=HTMLResponse)
def radar_paste(request: Request, url: str = Form(...), title: str = Form(...), body: str = Form(""),
                hours_ago: float = Form(1.0), promo_ok: str | None = Form(None),
                conn=Depends(get_conn), writer=Depends(get_writer)):
    """Real data, collected by a person: paste a public post you read in your own browser."""
    radar.ensure_schema(conn)
    src = radar.PasteSource(conn)
    try:
        canonical = src.add(url, title, body, hours_ago=hours_ago, promo_ok=bool(promo_ok))
    except ValueError as exc:
        return _radar_view(request, conn, error=str(exc))
    if conn.execute("SELECT 1 FROM radar_posts WHERE url=?", (canonical,)).fetchone():
        conn.execute("UPDATE radar_pasted SET used=1 WHERE url=?", (canonical,))
        conn.commit()
        return _radar_view(request, conn, notice="Already handled: the listener never drafts twice for the same post.")
    results = radar.run(conn, src, top=10, writer=writer)
    r = next((x for x in results if x.post.url == canonical), None)
    if r is None:
        note = "Nothing new to draft."
    elif r.action == "drafted":
        note = f"Drafted a reply for {r.post.community}: approve it in the inbox (#{r.outbox_id})."
    else:
        note = f"No reply for this one ({r.action.replace('_', ' ')}): {r.action_reason}."
    if writer.api_error:
        note += f" ⚠ The AI provider failed, so a safe template was used: {writer.api_error}"
    return _radar_view(request, conn, notice=note)


def _radar_view(request: Request, conn, error: str = "", notice: str = "") -> HTMLResponse:
    radar.ensure_schema(conn)
    rows = conn.execute(
        "SELECT * FROM radar_posts ORDER BY CASE action WHEN 'drafted' THEN 0 WHEN 'below_cut' THEN 1 "
        "WHEN 'content_idea' THEN 2 ELSE 3 END, score DESC").fetchall()
    counts = Counter(r["action"] for r in rows)
    skip_reasons = Counter(r["action_reason"].split(":")[0] for r in rows if r["action"] == "skipped").most_common()
    ai_rows = [r for r in rows if r["ai_used"]]
    agree = {"ai_labelled": len(ai_rows),
             "rate": (sum(1 for r in ai_rows if r["intent"] == r["base_intent"]) / len(ai_rows)) if ai_rows else 0,
             "overruled": sum(1 for r in ai_rows if r["overruled"]), "keyword_only": len(rows) - len(ai_rows)}
    return page(request, "radar.html", rows=rows, counts=counts, skip_reasons=skip_reasons, agree=agree,
                error=error, notice=notice)
