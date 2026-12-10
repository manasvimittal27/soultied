"""/instagram: the Instagram listener's page.

Run it (sample | paste | graph), see the funnel, and approve comments. Hashtag-found and pasted posts
are commented on BY HAND: approve, "Copy comment", "Open post", paste it on Instagram, then "I posted it".
Mention replies (path B) could go through the API; they stay simulated unless IG_SEND_ENABLED=1.
"""
from __future__ import annotations

import json
from collections import Counter

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from .. import config, inbox, instagram
from .deps import get_conn, get_writer, page

router = APIRouter()


def _view(request: Request, conn, error: str = "", notice: str = "") -> HTMLResponse:
    instagram.ensure_schema(conn)
    run = conn.execute("SELECT * FROM ig_runs ORDER BY at DESC, rowid DESC LIMIT 1").fetchone()
    rows, funnel, items = [], {}, []
    if run:
        rows = conn.execute("SELECT * FROM ig_posts WHERE run_id=? ORDER BY CASE action WHEN 'drafted' THEN 0 "
                            "WHEN 'watched' THEN 1 WHEN 'content_idea' THEN 2 ELSE 3 END, score DESC", (run["run_id"],)).fetchall()
        funnel = instagram.live_funnel(conn, run["run_id"])
    for r in conn.execute("SELECT * FROM outbox WHERE kind='ig_comment' AND status != 'skipped' "
                          "ORDER BY CASE status WHEN 'pending' THEN 0 WHEN 'approved' THEN 1 WHEN 'edited' THEN 1 "
                          "ELSE 2 END, id DESC LIMIT 40").fetchall():
        items.append({"row": r, "meta": json.loads(r["meta_json"] or "{}"),
                      "reasons": json.loads(r["brand_reasons"] or "[]")})
    counts = Counter(r["action"] for r in rows)
    graph_ready = bool(instagram.GraphInstagramSource(conn).enabled)
    budget = len(instagram.HashtagBudget(conn).used(instagram.datetime.now(instagram.timezone.utc)))
    return page(request, "instagram.html", run=run, rows=rows, funnel=funnel, items=items, counts=counts,
                warnings=json.loads(run["warnings_json"]) if run else [], error=error, notice=notice,
                graph_ready=graph_ready, budget=budget, cfg=config, video=instagram.VIDEO_URL)


@router.get("/instagram", response_class=HTMLResponse)
def instagram_page(request: Request, conn=Depends(get_conn)):
    return _view(request, conn)


@router.post("/instagram/run")
def run_listener(source: str = Form("sample"), conn=Depends(get_conn), writer=Depends(get_writer)):
    source = source if source in ("sample", "real", "graph") else "sample"
    if source == "real":
        # Real posts are few and human-vetted: draft a comment for every safe one.
        instagram.run(conn, source, writer=writer, fresh=True, top_percent=100)
    else:
        instagram.run(conn, source, writer=writer, fresh=(source == "sample"))
    return RedirectResponse("/instagram", status_code=303)


@router.post("/instagram/paste", response_class=HTMLResponse)
def paste(request: Request, url: str = Form(...), caption: str = Form(...), hours_ago: float = Form(1.0),
          comments_count: int = Form(0), handle: str = Form(""), conn=Depends(get_conn), writer=Depends(get_writer)):
    try:
        instagram.PasteSource(conn).add(url, caption, hours_ago=hours_ago, comments_count=comments_count, handle=handle)
    except ValueError as exc:
        return _view(request, conn, error=str(exc))
    report = instagram.run(conn, "paste", writer=writer)
    r = report.results[0] if report.results else None
    note = "" if not r else (f"Drafted: see the new card below." if r.action == "drafted"
                             else f"No comment for this one: {r.reason}.")
    return _view(request, conn, notice=note)


def _back(item_id: int | None = None) -> RedirectResponse:
    return RedirectResponse(f"/instagram{'#item-' + str(item_id) if item_id else ''}", status_code=303)


@router.post("/instagram/{item_id}/approve")
def approve(item_id: int, text: str = Form(""), conn=Depends(get_conn)):
    row = inbox.get(conn, item_id)
    if text.strip() and text.strip() != row["draft"].strip():
        inbox.edit(conn, item_id, text)          # a chosen variant or a hand edit
    else:
        inbox.approve(conn, item_id)
    return _back(item_id)


@router.post("/instagram/{item_id}/reject")
def reject(item_id: int, reason: str = Form(""), conn=Depends(get_conn)):
    inbox.reject(conn, item_id, reason)
    return _back()


@router.post("/instagram/{item_id}/posted")
def posted(item_id: int, conn=Depends(get_conn)):
    instagram.mark_posted(conn, item_id)
    return _back(item_id)
