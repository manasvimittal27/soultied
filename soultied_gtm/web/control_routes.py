"""/control: the control room. One screen for the demo and for the founder's weekly look."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from .. import config, control, machine, quiet, uplift
from .deps import get_conn, page

router = APIRouter()


@router.get("/control", response_class=HTMLResponse)
def control_room(request: Request, live: int = 0, conn=Depends(get_conn)):
    return page(request, "control.html", snap=control.snapshot(conn), live=bool(live))


@router.get("/api/control")
def control_json(conn=Depends(get_conn)):
    s = control.snapshot(conn)
    s["at"] = s["at"].isoformat()
    s["feed"] = [dict(r) for r in s["feed"]]
    return s


@router.get("/quiet", response_class=HTMLResponse)
def quiet_page(request: Request, conn=Depends(get_conn)):
    """The went-quiet model: its card (what, how, how well, limits) and every seated couple's risk now."""
    machine.ensure_schema(conn)
    m = quiet.load()
    at = machine.now(conn)
    couples = []
    for st in machine.load_states(conn):
        if st.partner and "partner_joined" in st.first:
            a = quiet.assess(conn, st.place["place_id"], st.owner, st.partner, at, m)
            last = conn.execute("SELECT at, outcome FROM nudge_log WHERE place_id=? AND trigger LIKE 'grow_back@%'"
                                " ORDER BY id DESC LIMIT 1", (st.place["place_id"],)).fetchone()
            couples.append({"title": st.place["card_title"], "a": a, "last": last})
    couples.sort(key=lambda c: -c["a"].risk)
    labels = dict(quiet.FEATURES)
    weights = sorted(((labels[n], w) for n, w in zip(quiet.NAMES, m.w[1:])), key=lambda t: -abs(t[1]))
    return page(request, "quiet.html", m=m, x=m.metrics, weights=weights, couples=couples, labels=labels, at=at)


@router.get("/uplift", response_class=HTMLResponse)
def uplift_page(request: Request, conn=Depends(get_conn)):
    """Smarter nudges: the uplift model's card, its evidence, and every scored nudge so far."""
    import json
    machine.ensure_schema(conn)
    m = uplift.load()
    rows = []
    for r in conn.execute("SELECT id, status, why, meta_json, created_at FROM outbox WHERE kind='nudge'"
                          " AND json_extract(meta_json,'$.uplift') IS NOT NULL ORDER BY id DESC LIMIT 30"):
        meta = json.loads(r["meta_json"])
        rows.append({"id": r["id"], "status": r["status"], "trigger": meta.get("trigger"), "u": meta["uplift"]})
    skipped = conn.execute("SELECT place_id, trigger, reason, at FROM nudge_log WHERE outcome='skipped'"
                           " ORDER BY id DESC LIMIT 30").fetchall()
    labels = dict(uplift.FEATURES)
    def weights(part):
        return sorted(((labels[n], w) for n, w in zip(uplift.NAMES, part["w"][1:])), key=lambda t: -abs(t[1]))
    peak = max(m.metrics["qini"], key=lambda t: t[1])
    return page(request, "uplift.html", m=m, x=m.metrics, rows=rows, skipped=skipped, peak=peak,
                wt=weights(m.treated), wc=weights(m.control), mode=uplift.POLICY)


@router.get("/api/nav")
def nav_counts(conn=Depends(get_conn)):
    """The console nav's live badge: how many things are waiting for a person."""
    try:
        n = conn.execute("SELECT COUNT(*) FROM outbox WHERE status='pending'").fetchone()[0]
    except Exception:
        n = 0
    return {"pending": n}


@router.get("/demo", response_class=HTMLResponse)
def demo(request: Request, conn=Depends(get_conn)):
    """Start here: the whole solution in demo order, mapped to the judging criteria, with live numbers."""
    s = control.snapshot(conn)
    safe_zero = sum(1 for v in s["safety"].values() if v == 0)
    return page(request, "demo.html", s=s, safe_zero=safe_zero, safe_total=len(s["safety"]), cfg=config,
                has_pdfs=(config.ROOT / "submission").is_dir(), active="demo")
