"""/awake: the free 'When are we both awake?' tool, plus opt-in and unsubscribe.

Consent rules built in:
  * using the tool needs no account and stores no names or emails;
  * an email is stored only when the person ticks the box, with the exact
    wording they agreed to and a one-click unsubscribe;
  * the welcome email is drafted into the founder's approval inbox, never sent
    automatically, and unsubscribing withdraws anything still waiting.
"""
from __future__ import annotations

import hashlib
import re
import secrets
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, urlencode

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from pydantic import BaseModel

from .. import awake, config, inbox
from ..events import Event, write_event
from .cards import awake_card
from .deps import get_conn, get_writer, page

router = APIRouter()
VISITOR = "st_vis"
CONSENT_TEXT = "Send me Soultied's long-distance tips and the short tour video. I can unsubscribe anytime."
EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[a-z]{2,}$", re.I)
CARD_DIR = config.DATA_DIR / "awake_cards"
HOURS = [(h * 60, f"{(h % 12) or 12} {'am' if h < 12 else 'pm'}") for h in range(24)]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _visitor(request: Request) -> str:
    return request.cookies.get(VISITOR) or "vis_" + secrets.token_hex(4)


def _emit(conn, event: str, visitor: str, tz: str, payload: dict) -> None:
    write_event(conn, Event(event=event, at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                            user_id=visitor, timezone=tz, source="awake_tool", payload=payload))


def _params(a: str, b: str, na: str, nb: str, a0: int, a1: int, b0: int, b1: int) -> dict:
    a = a if a in awake.CITIES else "Pune"
    b = b if b in awake.CITIES else "Toronto"
    clean = lambda s, d: (" ".join((s or "").split())[:16] or d)
    clamp = lambda m: max(0, min(23 * 60, (int(m) // 60) * 60))
    return {"a": a, "b": b, "na": clean(na, "You"), "nb": clean(nb, "Them"),
            "a0": clamp(a0), "a1": clamp(a1), "b0": clamp(b0), "b1": clamp(b1)}


def _compute(p: dict):
    o = awake.overlap(awake.CITIES[p["a"]], awake.CITIES[p["b"]], awake_a=(p["a0"], p["a1"]), awake_b=(p["b0"], p["b1"]))
    you = "you" if p["na"] == "You" else p["na"]
    them = "them" if p["nb"] == "Them" else p["nb"]
    return o, awake.describe(o, you, them), awake.bars(o)


@router.get("/awake", response_class=HTMLResponse)
def awake_page(request: Request, a: str = "Pune", b: str = "Toronto", na: str = "", nb: str = "",
               a0: int = 480, a1: int = 1380, b0: int = 480, b1: int = 1380, go: int = 0, conn=Depends(get_conn)):
    p = _params(a, b, na, nb, a0, a1, b0, b1)
    o, text, cells = _compute(p)
    visitor = _visitor(request)
    if go:   # count real uses, not the empty page
        _emit(conn, "tool_used", visitor, awake.CITIES[p["a"]],
              {"tz_a": awake.CITIES[p["a"]], "tz_b": awake.CITIES[p["b"]], "overlap_minutes": o.total_minutes})
    qs = urlencode({**p, "go": 1})
    base = str(request.base_url).rstrip("/")
    share_url = f"{base}/awake?{qs}"
    resp = page(request, "awake.html", p=p, text=text, cells=cells, overlap=o, cities=list(awake.CITIES),
                hours=HOURS, card_url=f"/awake/card.png?{urlencode(p)}", abs_card_url=f"{base}/awake/card.png?{urlencode(p)}",
                share_url=share_url, wa_url=f"https://wa.me/?text={quote('When are we both awake? ' + share_url)}",
                consent_text=CONSENT_TEXT, go=go, optin=request.query_params.get("optin"))
    resp.set_cookie(VISITOR, visitor, max_age=60 * 60 * 24 * 180, samesite="lax", httponly=True)
    return resp


@router.get("/awake/card.png")
def awake_card_png(a: str = "Pune", b: str = "Toronto", na: str = "", nb: str = "",
                   a0: int = 480, a1: int = 1380, b0: int = 480, b1: int = 1380):
    p = _params(a, b, na, nb, a0, a1, b0, b1)
    o, text, cells = _compute(p)
    key = hashlib.sha256((repr(sorted(p.items())) + text["short"]).encode()).hexdigest()[:20]
    path: Path = CARD_DIR / f"{key}.png"
    if not path.exists():
        CARD_DIR.mkdir(parents=True, exist_ok=True)
        awake_card(name_a=p["na"], name_b=p["nb"], city_a=p["a"], city_b=p["b"], short=text["short"],
                   headline=text["headline"], bars=cells, no_overlap=not o.best).save(path, optimize=True)
    return FileResponse(path, media_type="image/png", headers={"Cache-Control": "public, max-age=600"})


class SharedIn(BaseModel):
    channel: str = "copy_link"
    tz: str = "UTC"


@router.post("/api/awake/shared")
def awake_shared(request: Request, body: SharedIn, conn=Depends(get_conn)):
    channel = body.channel if body.channel in ("whatsapp", "copy_link", "download") else "copy_link"
    _emit(conn, "card_shared", _visitor(request), body.tz if body.tz in awake.CITIES.values() else "UTC", {"channel": channel})
    return {"ok": True}


@router.post("/awake/optin")
def optin(request: Request, email: str = Form(""), agree: str | None = Form(None), back: str = Form("/awake"),
          conn=Depends(get_conn), writer=Depends(get_writer)):
    back = back if back.startswith("/awake") else "/awake"
    sep = "&" if "?" in back else "?"
    if not agree:
        return RedirectResponse(f"{back}{sep}optin=need_consent#optin", status_code=303)
    email = email.strip().lower()
    if not EMAIL.match(email):
        return RedirectResponse(f"{back}{sep}optin=bad_email#optin", status_code=303)
    existing = conn.execute("SELECT id FROM optins WHERE email=? AND unsubscribed_at IS NULL", (email,)).fetchone()
    if not existing:
        token = secrets.token_urlsafe(16)
        conn.execute("INSERT INTO optins (email, consent_text, source, given_at, unsubscribe_token) VALUES (?,?,?,?,?)",
                     (email, CONSENT_TEXT, "awake_tool", _now(), token))
        conn.commit()
        _emit(conn, "optin_given", _visitor(request), "UTC", {"source": "awake_tool"})
        base = str(request.base_url).rstrip("/")
        draft = writer.write("email", {"video_url": f"{base}/tour", "unsubscribe_url": f"{base}/unsubscribe/{token}"})
        inbox.submit(conn, draft, target=f"optin:{email}",
                     why="Asked for tips and the tour video on the 'When are we both awake?' tool (consent stored)",
                     meta={"source": "awake_optin", "email": email})
    return RedirectResponse(f"{back}{sep}optin=thanks#optin", status_code=303)


@router.get("/unsubscribe/{token}", response_class=HTMLResponse)
def unsubscribe(request: Request, token: str, conn=Depends(get_conn)):
    row = conn.execute("SELECT * FROM optins WHERE unsubscribe_token=?", (token,)).fetchone()
    if not row:
        resp = page(request, "message.html", heading="That link didn't work", body="It may be old. Nothing will be sent to you either way.",
                    link=None, link_label="")
        resp.status_code = 404
        return resp
    if not row["unsubscribed_at"]:
        conn.execute("UPDATE optins SET unsubscribed_at=? WHERE id=?", (_now(), row["id"]))
        conn.commit()
        for item in conn.execute("SELECT id FROM outbox WHERE status='pending' AND target=?", (f"optin:{row['email']}",)).fetchall():
            inbox.skip(conn, item["id"], "the person unsubscribed")
    return page(request, "message.html", heading="You're unsubscribed",
                body="We won't email you again. The tool still works whenever you need it.",
                link="/awake", link_label="Back to the tool")


@router.get("/tour", response_class=HTMLResponse)
def tour(request: Request):
    return page(request, "tour.html")
