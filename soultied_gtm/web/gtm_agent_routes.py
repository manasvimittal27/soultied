"""/gtm-agent: the GTM Agent tab. Shows the latest snapshot of siddo120's research-to-content agent
(gtm_agent/), read from data/gtm_agent/. Read-only: nothing here runs the agent, calls a model or posts."""
from __future__ import annotations

import json
import re

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse

from .. import config
from .deps import page

router = APIRouter()

SNAP_DIR = config.ROOT / "data" / "gtm_agent"
_SLUG = re.compile(r"^[a-z0-9-]{1,120}$")


def load_snapshot() -> dict | None:
    p = SNAP_DIR / "showcase.json"
    if not p.exists():
        return None
    return json.loads(p.read_text(encoding="utf-8"))


@router.get("/gtm-agent", response_class=HTMLResponse)
def gtm_agent_page(request: Request):
    s = load_snapshot()
    return page(request, "gtm_agent.html", s=s)


@router.get("/gtm-agent/blog/{slug}")
def gtm_agent_blog(slug: str):
    """One of the agent's branded blog drafts, rendered as the agent wrote it."""
    s = load_snapshot() or {}
    if not _SLUG.match(slug) or slug not in {a["slug"] for a in s.get("articles", [])}:
        raise HTTPException(404, "No such draft")
    return FileResponse(SNAP_DIR / "articles" / f"{slug}.html", media_type="text/html")


@router.get("/api/gtm-agent")
def gtm_agent_json():
    return load_snapshot() or {}
