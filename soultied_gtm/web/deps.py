"""Shared web plumbing (DB connection per request, templates), used by every router.

One shared `get_conn` means a test can override it once for the whole app.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Iterator

from fastapi import Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from .. import db
from . import pixel as px

HERE = Path(__file__).parent
templates = Jinja2Templates(directory=HERE / "templates")
templates.env.globals["px"] = px
templates.env.filters["fromjson"] = lambda s: __import__("json").loads(s or "{}")


def get_conn() -> Iterator[sqlite3.Connection]:
    conn = db.connect()
    db.init_db(conn)
    try:
        yield conn
    finally:
        conn.close()


def page(request: Request, name: str, **ctx) -> HTMLResponse:
    return templates.TemplateResponse(request, name, ctx)


def get_writer():
    """The AI writer, as a dependency so tests can swap in dry-run."""
    from ..ai import Writer
    return Writer()
