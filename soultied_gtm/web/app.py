"""Mock Soultied web app (Phase 2).

A thin stand-in for the real product, just enough to run the go-to-market
flow for real: sign up -> build a place -> decorate the invite card ->
share -> partner opens the card -> takes their spot. Every step writes a
starter-pack event through the same `write_event` the simulator uses, so
the Phase 3 machine listens to one stream whether the data is live or mocked.

Run:  uvicorn soultied_gtm.web.app:app --reload
"""
from __future__ import annotations

from contextlib import asynccontextmanager

import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import quote
from zoneinfo import ZoneInfo, available_timezones

from fastapi import Depends, FastAPI, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .. import config, db
from ..events import Event, write_event
from . import pixel as px
from .deps import get_conn, page, templates  # noqa: F401  (re-exported for tests)
from .awake_routes import router as awake_router
from .inbox_routes import router as inbox_router
from .instagram_routes import router as instagram_router
from .control_routes import router as control_router
from .gtm_agent_routes import router as gtm_agent_router
from .preview import preview_png

HERE = Path(__file__).parent
INVITE_TTL = timedelta(days=14)
COOKIE = "st_uid"
LIVE = {"scenario": "live", "run_id": "live"}

COUNTRIES = [("IN", "India"), ("US", "United States"), ("UK", "United Kingdom"),
             ("CA", "Canada"), ("AU", "Australia"), ("DE", "Germany")]
PARTNER_TIMEZONES = sorted({tz for tzs in config.COUNTRY_TIMEZONES.values() for tz in tzs} |
                           {"Asia/Singapore", "Asia/Dubai", "Europe/Paris", "Asia/Tokyo"})
STARTER_LINES = [
    ("Same couch", "Same couch, different cities. Come sit with me."),
    ("A spot for you", "I made us a little place. There's a spot with your name on it."),
    ("By the fire", "I saved you a spot by the fire."),
]
# Link-preview fetchers. Their visits must not count as "the partner opened it".
PREVIEW_BOTS = ("whatsapp", "facebookexternalhit", "facebot", "twitterbot", "slackbot", "telegrambot",
                "discordbot", "linkedinbot", "applebot", "skypeuripreview", "googlebot", "bingbot", "iframely")
_VALID_TZ = available_timezones()

@asynccontextmanager
async def _lifespan(_app):
    print("\n  Soultied GTM machine is running.\n  Start here:   http://127.0.0.1:8000/demo"
          "\n  The product:  http://127.0.0.1:8000/\n", flush=True)
    yield


app = FastAPI(title="Soultied mock", docs_url="/api/docs", lifespan=_lifespan)
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
(config.DATA_DIR / "posts").mkdir(parents=True, exist_ok=True)
app.mount("/media/posts", StaticFiles(directory=config.DATA_DIR / "posts"), name="posts")
(config.ROOT / "media" / "video").mkdir(parents=True, exist_ok=True)
app.mount("/media/video", StaticFiles(directory=config.ROOT / "media" / "video"), name="video")
if (config.ROOT / "submission").is_dir():                      # the deck and run sheet, linked from /demo
    app.mount("/submission", StaticFiles(directory=config.ROOT / "submission"), name="submission")

app.include_router(inbox_router)
app.include_router(awake_router)
app.include_router(instagram_router)
app.include_router(control_router)
app.include_router(gtm_agent_router)


# ---------------------------------------------------------------- helpers ---
def now_utc(conn=None) -> datetime:
    """Real time, or the machine's clock (real time + demo fast-forward) when a connection is given."""
    if conn is not None:
        from ..machine import now as machine_now
        return machine_now(conn)
    return datetime.now(timezone.utc).replace(microsecond=0)


def safe_tz(tz: str | None) -> str:
    return tz if tz in _VALID_TZ else "UTC"


def clean(text: str, limit: int) -> str:
    return " ".join((text or "").split())[:limit]


def emit(conn, event: str, user: sqlite3.Row, place_id: str | None = None, *, channel: str | None = None,
         payload: dict[str, Any] | None = None, tz: str | None = None) -> str:
    """Write one live event, timestamped in the actor's local time."""
    actor_tz = safe_tz(tz or user["timezone"])
    ev = Event(event=event, at=now_utc(conn).astimezone(ZoneInfo(actor_tz)).isoformat(timespec="seconds"),
               user_id=user["user_id"], place_id=place_id, country=user["country"], timezone=actor_tz,
               source=user["source"], channel=channel,
               consent={"email": bool(user["consent_email"]), "push": bool(user["consent_push"])},
               payload=payload or {})
    return write_event(conn, ev, **LIVE)


def current_user(request: Request, conn) -> sqlite3.Row | None:
    uid = request.cookies.get(COOKIE)
    return conn.execute("SELECT * FROM users WHERE user_id=?", (uid,)).fetchone() if uid else None


def own_place(request: Request, conn, place_id: str) -> tuple[sqlite3.Row, sqlite3.Row]:
    """Mock auth: only the owner's browser (cookie) may see or change their place."""
    user = current_user(request, conn)
    place = conn.execute("SELECT * FROM places WHERE place_id=?", (place_id,)).fetchone()
    if not place:
        raise HTTPException(404, "No such place")
    if not user or user["user_id"] not in (place["owner_id"], place["partner_id"]):
        raise HTTPException(403, "This place belongs to someone else")
    return user, place


def card_ctx(place: sqlite3.Row) -> dict[str, str]:
    a, b = px.split_names(place["card_title"])
    return {"frame": place["card_frame"], "scene": place["card_scene"], "title": place["card_title"],
            "line": place["card_line"], "from_name": a, "to_name": b, "initials": px.initials(place["card_title"])}


def partner_hint(conn, place_id: str) -> str | None:
    row = conn.execute("SELECT json_extract(payload_json,'$.partner_timezone_hint') FROM events"
                       " WHERE place_id=? AND event='place_created'", (place_id,)).fetchone()
    return row[0] if row and row[0] in _VALID_TZ else None


def send_time_advice(partner_tz: str | None) -> dict[str, str] | None:
    """Tell A whether now is a kind time to send, in the partner's local time."""
    if not partner_tz:
        return None
    local = now_utc().astimezone(ZoneInfo(partner_tz))
    h = local.hour
    if 18 <= h < 23:
        advice = "Good moment: it's their evening."
    elif h >= 23 or h < 6:
        advice = "It's the middle of their night. Keep the reminder on and send it in their evening."
    elif h < 8:
        advice = "It's early morning for them. Their evening is a kinder moment, so keep the reminder on."
    else:
        advice = "They're probably busy. Evenings get the most replies, so the reminder can wait for that."
    return {"partner_local": local.strftime("%I:%M %p").lstrip("0").lower(), "advice": advice}


def is_preview_bot(request: Request) -> bool:
    ua = request.headers.get("user-agent", "").lower()
    return any(b in ua for b in PREVIEW_BOTS)


def base_url(request: Request) -> str:
    return str(request.base_url).rstrip("/")


def message(request: Request, heading: str, body: str, status: int = 200, link: str | None = None,
            link_label: str = "") -> HTMLResponse:
    resp = page(request, "message.html", heading=heading, body=body, link=link, link_label=link_label)
    resp.status_code = status
    return resp


# ------------------------------------------------------------------ pages ---
@app.get("/", response_class=HTMLResponse)
def index(request: Request, utm_source: str = "direct"):
    sample = {"frame": "terracotta", "scene": "night", "title": "Aanya & Rohan",
              "line": STARTER_LINES[0][1], "from_name": "Aanya", "to_name": "Rohan", "initials": "A+R"}
    source = utm_source if utm_source in config.SOURCES or utm_source in EXTRA_SOURCES else "direct"
    return page(request, "index.html", sample=sample, countries=COUNTRIES, source=source)


EXTRA_SOURCES = ("awake_tool", "tour", "referral")


@app.get("/r/{code}")
def referral(code: str, conn=Depends(get_conn)):
    """A couple's personal referral link (Stage 3). It only remembers which place referred, never who clicked."""
    from .. import grow
    known = any(grow.referral_code(r[0]) == code for r in conn.execute("SELECT place_id FROM places"))
    resp = RedirectResponse("/?utm_source=referral" if known else "/", status_code=303)
    if known:
        resp.set_cookie("soultied_ref", code, httponly=True, samesite="lax", max_age=60 * 60 * 24 * 14)
    return resp


@app.post("/signup")
def signup(request: Request, name: str = Form(...), country: str = Form("IN"), timezone_: str = Form("UTC", alias="timezone"),
           source: str = Form("direct"), consent_email: str | None = Form(None), consent_push: str | None = Form(None),
           conn=Depends(get_conn)):
    uid = "usr_" + secrets.token_hex(4)
    tz = safe_tz(timezone_)
    country = country if country in dict(COUNTRIES) else "IN"
    conn.execute("INSERT INTO users VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                 (uid, clean(name, 20) or "Me", "A", country, tz, source if source in config.SOURCES or source in EXTRA_SOURCES else "direct",
                  int(bool(consent_email)), int(bool(consent_push)), now_utc().isoformat(), "live", "live"))
    user = conn.execute("SELECT * FROM users WHERE user_id=?", (uid,)).fetchone()
    ref = request.cookies.get("soultied_ref", "")
    emit(conn, "signed_up", user, payload={"role": "A", **({"referred_by": ref[:8]} if source == "referral" and ref else {})})
    resp = RedirectResponse("/place/new", status_code=303)
    resp.set_cookie(COOKIE, uid, httponly=True, samesite="lax", max_age=60 * 60 * 24 * 30)
    return resp


@app.get("/place/new", response_class=HTMLResponse)
def place_new(request: Request, conn=Depends(get_conn)):
    user = current_user(request, conn)
    if not user:
        return RedirectResponse("/", status_code=303)
    return page(request, "place_new.html", user=user, timezones=PARTNER_TIMEZONES)


@app.post("/place/new")
def place_create(request: Request, partner_name: str = Form(...), partner_timezone: str = Form(""),
                 conn=Depends(get_conn)):
    user = current_user(request, conn)
    if not user:
        return RedirectResponse("/", status_code=303)
    place_id, token = "plc_" + secrets.token_hex(3), secrets.token_urlsafe(9)
    title = f"{user['name']} & {clean(partner_name, 20) or 'you'}"[:22]
    conn.execute("INSERT INTO places (place_id, owner_id, invite_token, card_frame, card_scene, card_title,"
                 " card_line, created_at, scenario, run_id) VALUES (?,?,?,?,?,?,?,?,?,?)",
                 (place_id, user["user_id"], token, "terracotta", "night", title, STARTER_LINES[0][1],
                  now_utc(conn).isoformat(), "live", "live"))
    payload = {"partner_timezone_hint": partner_timezone} if partner_timezone in _VALID_TZ else {}
    emit(conn, "place_created", user, place_id, payload=payload)
    return RedirectResponse(f"/place/{place_id}/card", status_code=303)


@app.get("/place/{place_id}/card", response_class=HTMLResponse)
def decorate(request: Request, place_id: str, conn=Depends(get_conn)):
    _, place = own_place(request, conn, place_id)
    return page(request, "decorate.html", place=place, c=card_ctx(place), lines=STARTER_LINES)


@app.post("/place/{place_id}/card")
def decorate_save(request: Request, place_id: str, frame: str = Form("terracotta"), scene: str = Form("night"),
                  title: str = Form(""), line: str = Form(""), skip: str | None = Form(None), conn=Depends(get_conn)):
    user, place = own_place(request, conn, place_id)
    if not skip:
        frame = frame if frame in px.FRAMES else "terracotta"
        scene = scene if scene in px.SCENE_LABELS else "night"
        title = clean(title, 22) or place["card_title"]
        line = clean(line, 70) or place["card_line"]
        conn.execute("UPDATE places SET card_frame=?, card_scene=?, card_title=?, card_line=? WHERE place_id=?",
                     (frame, scene, title, line, place_id))
        emit(conn, "card_decorated", user, place_id, payload={"frame": frame, "scene": scene,
                                                              "title_changed": title != place["card_title"],
                                                              "line_changed": line != place["card_line"]})
    return RedirectResponse(f"/place/{place_id}/share", status_code=303)


@app.get("/place/{place_id}/share", response_class=HTMLResponse)
def share(request: Request, place_id: str, conn=Depends(get_conn)):
    _, place = own_place(request, conn, place_id)
    c = card_ctx(place)
    invite_url = f"{base_url(request)}/invite/{place['invite_token']}"
    text = f"{c['line']} {invite_url}"
    return page(request, "share.html", place=place, c=c, invite_url=invite_url,
                whatsapp_url=f"https://wa.me/?text={quote(text)}", sms_url=f"sms:&body={quote(text)}",
                suggest=send_time_advice(partner_hint(conn, place_id)))


class ShareIn(BaseModel):
    channel: str = "copy_link"
    remind: bool = True


@app.post("/api/places/{place_id}/shared")
def shared(request: Request, place_id: str, body: ShareIn, conn=Depends(get_conn)):
    user, place = own_place(request, conn, place_id)
    channel = body.channel if body.channel in ("whatsapp", "imessage", "copy_link") else "copy_link"
    result = emit(conn, "invite_shared", user, place_id, channel=channel,
                  payload={"remind_at_partner_evening": body.remind})
    return {"ok": True, "result": result}


@app.get("/place/{place_id}", response_class=HTMLResponse)
def place_status(request: Request, place_id: str, conn=Depends(get_conn)):
    _, place = own_place(request, conn, place_id)
    joined = bool(place["partner_id"])
    day, plan = None, []
    if joined:
        row = conn.execute("SELECT at FROM events WHERE place_id=? AND event='partner_joined' ORDER BY id LIMIT 1",
                           (place_id,)).fetchone()
        try:
            from .. import machine
            now = machine.now(conn)
            day = max(1, (now - datetime.fromisoformat(row["at"]).astimezone(now.tzinfo)).days + 1) if row else 1
            plan = conn.execute("SELECT trigger, channel, send_at, status FROM scheduled_sends WHERE place_id=?"
                                " AND trigger LIKE 'week1_%' ORDER BY send_at", (place_id,)).fetchall()
        except Exception:                                    # machine tables not created yet: room still renders
            day = day or 1
    return page(request, "place.html", place=place, c=card_ctx(place), joined=joined, day=day, plan=plan)


# ----------------------------------------------------------------- invite ---
def _invite_place(conn, token: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM places WHERE invite_token=?", (token,)).fetchone()


def _expired(place: sqlite3.Row) -> bool:
    return now_utc() - datetime.fromisoformat(place["created_at"]) > INVITE_TTL


@app.get("/invite/{token}", response_class=HTMLResponse)
def invite(request: Request, token: str, conn=Depends(get_conn)):
    place = _invite_place(conn, token)
    if not place:
        return message(request, "This card isn't here", "The link may be mistyped. Ask your person to send it again.", 404)
    c = card_ctx(place)
    if place["partner_id"]:
        viewer = current_user(request, conn)
        if viewer and viewer["user_id"] == place["partner_id"]:
            return RedirectResponse(f"/invite/{token}/welcome", status_code=303)
        return message(request, "This spot has been taken", f"Someone already took the spot on {c['from_name']}'s card.", 410)
    if _expired(place):
        return message(request, "This card has expired", f"Invites last 14 days. Ask {c['from_name']} to send a fresh one.", 410)
    if not is_preview_bot(request):
        owner = conn.execute("SELECT * FROM users WHERE user_id=?", (place["owner_id"],)).fetchone()
        # The partner is anonymous until they join, so the event belongs to the owner.
        emit(conn, "invite_opened", owner, place["place_id"], payload={"viewer": "partner"})
    invite_url = f"{base_url(request)}/invite/{token}"
    return page(request, "invite.html", place=place, c=c, invite_url=invite_url,
                preview_url=f"{invite_url}/preview.png")


@app.get("/invite/{token}/preview.png")
def invite_preview(token: str, conn=Depends(get_conn)):
    place = _invite_place(conn, token)
    if not place:
        raise HTTPException(404)
    path = preview_png(frame=place["card_frame"], scene=place["card_scene"], title=place["card_title"],
                       line=place["card_line"], joined=bool(place["partner_id"]))
    return FileResponse(path, media_type="image/png", headers={"Cache-Control": "public, max-age=600"})


@app.post("/invite/{token}/join")
def join(request: Request, token: str, name: str = Form(...), timezone_: str = Form("UTC", alias="timezone"),
         consent_email: str | None = Form(None), consent_push: str | None = Form(None), conn=Depends(get_conn)):
    place = _invite_place(conn, token)
    if not place:
        raise HTTPException(404)
    if _expired(place):
        return message(request, "This card has expired", "Invites last 14 days. Ask your person to send a fresh one.", 410)
    owner = conn.execute("SELECT * FROM users WHERE user_id=?", (place["owner_id"],)).fetchone()
    uid = "usr_" + secrets.token_hex(4)
    tz = safe_tz(timezone_)
    # First person to claim the seat wins; the UPDATE is conditional so two
    # people opening a forwarded link at once can't both take it.
    conn.execute("INSERT INTO users VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                 (uid, clean(name, 20) or "Me", "B", owner["country"], tz, owner["source"],
                  int(bool(consent_email)), int(bool(consent_push)), now_utc().isoformat(), "live", "live"))
    claimed = conn.execute("UPDATE places SET partner_id=? WHERE place_id=? AND partner_id IS NULL",
                           (uid, place["place_id"])).rowcount
    if not claimed:
        conn.execute("DELETE FROM users WHERE user_id=?", (uid,))
        conn.commit()
        return message(request, "This spot has been taken", "Someone already took this spot.", 410)
    partner = conn.execute("SELECT * FROM users WHERE user_id=?", (uid,)).fetchone()
    emit(conn, "signed_up", partner, payload={"role": "B", "place_id": place["place_id"]})
    emit(conn, "partner_joined", partner, place["place_id"])
    resp = RedirectResponse(f"/invite/{token}/welcome", status_code=303)
    resp.set_cookie(COOKIE, uid, httponly=True, samesite="lax", max_age=60 * 60 * 24 * 30)
    return resp


@app.get("/invite/{token}/welcome", response_class=HTMLResponse)
def welcome(request: Request, token: str, conn=Depends(get_conn)):
    place = _invite_place(conn, token)
    if not place or not place["partner_id"]:
        return RedirectResponse(f"/invite/{token}", status_code=303)
    return page(request, "welcome.html", place=place, c=card_ctx(place))


# ------------------------------------------------------------------ admin ---
@app.get("/admin/events", response_class=HTMLResponse)
def admin_events(request: Request, event: str = "", place: str = "", conn=Depends(get_conn)):
    where, params = ["run_id='live'"], []
    if event:
        where.append("event=?"); params.append(event)
    if place:
        where.append("place_id=?"); params.append(place)
    events = conn.execute(f"SELECT * FROM events WHERE {' AND '.join(where)} ORDER BY id DESC LIMIT 200", params).fetchall()
    kinds = [r[0] for r in conn.execute("SELECT DISTINCT event FROM events WHERE run_id='live' ORDER BY event")]
    places = [r[0] for r in conn.execute("SELECT DISTINCT place_id FROM events WHERE run_id='live' AND place_id IS NOT NULL ORDER BY place_id")]
    rejections = conn.execute("SELECT * FROM event_rejections WHERE run_id='live' ORDER BY id DESC LIMIT 50").fetchall()
    return page(request, "admin_events.html", events=events, rejections=rejections, kinds=kinds, places=places,
                f_event=event, f_place=place)


@app.get("/api/events")
def api_events(limit: int = 100, conn=Depends(get_conn)):
    import json
    rows = conn.execute("SELECT * FROM events WHERE run_id='live' ORDER BY id DESC LIMIT ?", (min(limit, 1000),)).fetchall()
    return JSONResponse([{"event": r["event"], "at": r["at"], "place_id": r["place_id"], "user_id": r["user_id"],
                          "country": r["country"], "timezone": r["timezone"], "source": r["source"],
                          "channel": r["channel"], "consent": json.loads(r["consent_json"]),
                          **({"payload": json.loads(r["payload_json"])} if r["payload_json"] != "{}" else {})}
                         for r in rows])
