"""Post maker (content engine): moments -> on-brand carousel -> approval inbox.

The calendar picks the moment ("Indian fall intake", "winter-break goodbyes"),
the AI writes three short slides and a caption, the brand check runs, and the
slides are drawn as pixel art from the same art data as the product. Nothing
is posted: each carousel waits in the founder's inbox with its images.
"""
from __future__ import annotations

import json
import re
import sqlite3
from datetime import date, datetime, timezone
from pathlib import Path

from . import brand, config, inbox
from .ai import TEMPLATES, Draft, Writer
from .web.cards import slide

MOMENTS_PATH = config.DATA_DIR / "moments.json"
POSTS_DIR = config.DATA_DIR / "posts"


def load_moments() -> dict:
    return json.loads(MOMENTS_PATH.read_text())


def _in_window(day: date, start: str, end: str) -> bool:
    md = day.strftime("%m-%d")
    return start <= md <= end if start <= end else (md >= start or md <= end)   # windows over New Year


def pick_moments(day: date | None = None, count: int = 1, theme: str | None = None) -> list[dict]:
    """Moments active today (soonest-ending first), padded with the evergreen theme."""
    data = load_moments()
    if theme:
        found = [m for m in data["moments"] if m["id"] == theme]
        return (found or [data["evergreen"]]) * count
    day = day or date.today()
    active = [m for m in data["moments"] if _in_window(day, m["from"], m["to"])]
    picks = active[:count]
    while len(picks) < count:
        picks.append(data["evergreen"])
    return picks


def parse_post(text: str) -> dict | None:
    """Accept the AI's JSON (even with stray text around it); demand exactly 3 slides."""
    m = re.search(r"\{.*\}", text, re.S)
    try:
        data = json.loads(m.group(0)) if m else None
    except json.JSONDecodeError:
        return None
    if not data or len(data.get("slides", [])) != 3:
        return None
    for s in data["slides"]:
        if not s.get("headline") or not s.get("line"):
            return None
    data.setdefault("caption", "")
    data.setdefault("hashtags", [])
    return data


def make_posts(conn: sqlite3.Connection, *, count: int = 3, day: date | None = None, theme: str | None = None,
               writer: Writer | None = None, out_dir: Path = POSTS_DIR) -> list[int]:
    writer = writer or Writer()
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    ids = []
    for n, moment in enumerate(pick_moments(day, count, theme), 1):
        d: Draft = writer.write("post", {"theme": moment["name"], "moment": moment["angle"],
                                         "variant_key": moment["id"] if moment["id"] != "evergreen" else moment["name"],
                                         "variation": f"post {n} of {count}: take a different angle from the others"})
        post = parse_post(d.text)
        if post is None:   # unusable shape: fall back to the safe template, honestly labelled
            d.text, d.mode = TEMPLATES["post"], "template"
            d.verdict = brand.rules_check(d.text, "post")
            post = parse_post(d.text)
        images = []
        for i, s in enumerate(post["slides"], 1):
            img = slide(headline=s["headline"], line=s["line"], index=i, total=3, cta=(i == 3))
            path = out_dir / f"{stamp}-{moment['id']}-{n}-{i}.png"
            img.save(path, optimize=True)
            images.append(f"media/posts/{path.name}")
        ids.append(inbox.submit(conn, d, target="instagram:@soultied.app (carousel)",
                                why=f"Moment calendar: {moment['name']} · {moment['angle']}",
                                meta={"source": "content", "moment": moment["id"], "images": images,
                                      "caption": post["caption"], "hashtags": post["hashtags"],
                                      "label": "made with AI (shown on each slide)"}))
    return ids
