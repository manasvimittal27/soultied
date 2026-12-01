"""Server-rendered link preview (Open Graph image) for an invite.

Why this matters: the partner's first contact with Soultied is a link in a
chat app. A bare URL gets ignored; a picture of a card with a spot waiting
for *them* gets tapped. The image is drawn from the same pixel data as the
web card (pixel.py), so the preview never drifts from the page.

1200x630 is the size WhatsApp, iMessage, X and Slack all render well.
"""
from __future__ import annotations

import hashlib
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .. import config
from . import pixel as px

FONT_DIR = Path(__file__).parent / "static" / "fonts"
CACHE_DIR = config.DATA_DIR / "previews"
W, H = 1200, 630


@lru_cache(maxsize=16)
def _font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    name = "pixelify-sans-latin-600-normal.woff" if bold else "pixelify-sans-latin-400-normal.woff"
    # BASIC layout: no ligatures. Pixelify's "fi" ligature otherwise renders "fire" as "Are".
    return ImageFont.truetype(str(FONT_DIR / name), size, layout_engine=ImageFont.Layout.BASIC)


def _wrap(draw: ImageDraw.ImageDraw, text: str, font, max_w: int) -> list[str]:
    words, lines, cur = text.split(), [], ""
    for w in words:
        trial = f"{cur} {w}".strip()
        if draw.textlength(trial, font=font) <= max_w:
            cur = trial
        else:
            if cur:
                lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def _box(d: ImageDraw.ImageDraw, x0, y0, x1, y1, fill, border=px.INK, bw=4, shadow=0):
    if shadow:
        d.rectangle([x0 + shadow, y0 + shadow, x1 + shadow, y1 + shadow], fill=px.INK)
    d.rectangle([x0, y0, x1, y1], fill=border)
    d.rectangle([x0 + bw, y0 + bw, x1 - bw, y1 - bw], fill=fill)


def _draw_rects(d, rects, ox, oy, s):
    for r in rects:
        d.rectangle([round(ox + r.x * s), round(oy + r.y * s),
                     round(ox + (r.x + r.w) * s) - 1, round(oy + (r.y + r.h) * s) - 1], fill=r.fill)


def _dashed_rect(d, x, y, w, h, s, ox, oy, colour):
    """Pixel-dotted outline: one-cell dashes, like the SVG stroke-dasharray."""
    t = max(2, round(0.6 * s))
    steps_x, steps_y = int(w * 2), int(h * 2)
    for i in range(0, steps_x, 2):
        cx = ox + (x + i / 2) * s
        for cy in (oy + y * s, oy + (y + h) * s - t):
            d.rectangle([round(cx), round(cy), round(cx + s / 2), round(cy + t)], fill=colour)
    for i in range(0, steps_y, 2):
        cy = oy + (y + i / 2) * s
        for cx in (ox + x * s, ox + (x + w) * s - t):
            d.rectangle([round(cx), round(cy), round(cx + t), round(cy + s / 2)], fill=colour)


def draw_card(img: Image.Image, x: int, y: int, *, frame: str, scene: str, title: str,
              line: str, joined: bool, k: float = 1.25) -> None:
    """Draw the couple card with its top-left corner at (x, y), scaled by k."""
    d = ImageDraw.Draw(img)
    f = px.FRAMES.get(frame, px.FRAMES["terracotta"])
    cw, ch = round(300 * k), round(430 * k)
    _box(d, x, y, x + cw, y + ch, f["bg"], bw=round(4 * k), shadow=round(7 * k))
    inset = round(8 * k)
    d.rectangle([x + inset, y + inset, x + cw - inset, y + ch - inset], outline=f["trim"], width=max(2, round(2 * k)))
    c = round(6 * k)
    for (cx, cy, sx, sy) in ((x + c, y + c, 1, 1), (x + cw - c, y + c, -1, 1), (x + c, y + ch - c, 1, -1), (x + cw - c, y + ch - c, -1, -1)):
        u = round(2.2 * k)
        d.rectangle([min(cx, cx + sx * 6 * u), min(cy, cy + sy * u), max(cx, cx + sx * 6 * u), max(cy, cy + sy * u)], fill=f["trim"])
        d.rectangle([min(cx, cx + sx * u), min(cy, cy + sy * 6 * u), max(cx, cx + sx * u), max(cy, cy + sy * 6 * u)], fill=f["trim"])
        d.rectangle([min(cx + sx * 2 * u, cx + sx * 4 * u), min(cy + sy * 2 * u, cy + sy * 4 * u),
                     max(cx + sx * 2 * u, cx + sx * 4 * u), max(cy + sy * 2 * u, cy + sy * 4 * u)], fill=f["trim"])

    pad = round(16 * k)
    ix0, ix1 = x + pad, x + cw - pad
    cy = y + round(14 * k)
    small = _font(round(11 * k))
    d.text((ix0, cy), "No. 001", font=small, fill=f["ink"])
    d.text((ix1 - d.textlength("1 OF 1", font=small), cy), "1 OF 1", font=small, fill=f["ink"])
    cy += round(20 * k)

    plate_h = round(38 * k)
    _box(d, ix0, cy, ix1, cy + plate_h, px.PAPER_LIGHT, bw=round(3 * k), shadow=round(3 * k))
    tf = _font(round(20 * k))
    tw = d.textlength(title, font=tf)
    d.text(((ix0 + ix1 - tw) / 2, cy + plate_h / 2), title, font=tf, fill=px.INK, anchor="lm")
    cy += plate_h + round(9 * k)

    bw = round(3 * k)
    s = (ix1 - ix0 - 2 * bw) / px.GRID_W
    scene_h = round(px.GRID_H * s)
    d.rectangle([ix0, cy, ix1, cy + scene_h + 2 * bw], fill=px.INK)
    sx0, sy0 = ix0 + bw, cy + bw
    rects = list(px.SCENES.get(scene, px.SCENES["night"]))
    if scene == "room":
        rects += px.ROOM_FIRE_LIT if joined else px.ROOM_FIRE_OFF
    _draw_rects(d, rects, sx0, sy0, s)
    _draw_rects(d, px.offset(px.SPRITE_A, px.A_AT), sx0, sy0, s)
    if joined:
        _draw_rects(d, px.offset(px.SPRITE_B, px.B_AT), sx0, sy0, s)
        _draw_rects(d, px.HEART, sx0, sy0, s)
    else:
        bx, by = px.B_AT
        for (ox, oy, w, h) in px.SPOT_OUTLINE:
            _dashed_rect(d, bx + ox, by + oy, w, h, s, sx0, sy0, px.SPOT_COLOUR.get(scene, px.BUTTER))
        tag = (41, 16, 18, 6)
        d.rectangle([round(sx0 + tag[0] * s), round(sy0 + tag[1] * s), round(sx0 + (tag[0] + tag[2]) * s), round(sy0 + (tag[1] + tag[3]) * s)],
                    fill=px.BUTTER, outline=px.INK, width=2)
        d.text((sx0 + 50 * s, sy0 + 19 * s), "your spot", font=_font(round(3.6 * s)), fill=px.INK, anchor="mm")
    cy += scene_h + 2 * bw + round(8 * k)

    mf = _font(round(14 * k))
    lines = _wrap(d, line, mf, ix1 - ix0 - round(40 * k))[:2]
    msg_h = round(54 * k)
    _box(d, ix0, cy, ix1, cy + msg_h, px.PAPER_LIGHT, bw=round(2 * k))
    q = round(3 * k)
    for qx in (0, 3):
        d.rectangle([ix0 + round(10 * k) + qx * q, cy + round(12 * k), ix0 + round(10 * k) + qx * q + 2 * q - 1, cy + round(12 * k) + 2 * q - 1], fill=px.TERRACOTTA)
    for i, ln in enumerate(lines):
        d.text((ix0 + round(30 * k), cy + round(9 * k) + i * round(19 * k)), ln, font=mf, fill=px.INK)
    cy += msg_h + round(8 * k)

    st_h = round(50 * k)
    _box(d, ix0, cy, ix1, cy + st_h, px.PAPER_LIGHT, bw=round(2 * k))
    sf = _font(round(13 * k))
    rows = (("Seats", "2 of 2" if joined else "1 of 2"), ("The fire", "Lit · day 1" if joined else "Waiting for you"))
    for i, (label, val) in enumerate(rows):
        ry = cy + round(9 * k) + i * round(18 * k)
        d.text((ix0 + round(12 * k), ry), label, font=sf, fill=px.COCOA)
        d.text((ix1 - round(12 * k) - d.textlength(val, font=sf), ry), val, font=sf, fill=px.INK)

    a, b = px.split_names(title)
    ff = _font(round(11 * k))
    d.text((ix0, y + ch - round(26 * k)), f"Made by {a}, for {b}", font=ff, fill=f["ink"])
    d.text((ix1 - d.textlength("soultied.app", font=ff), y + ch - round(26 * k)), "soultied.app", font=ff, fill=f["ink"])


def render_preview(*, frame: str, scene: str, title: str, line: str, joined: bool = False) -> Image.Image:
    img = Image.new("RGB", (W, H), px.STARLIGHT)
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(glow).ellipse([60, 60, 560, 600], fill=(226, 179, 89, 70))
    img.paste(glow.filter(ImageFilter.GaussianBlur(70)), (0, 0), glow.filter(ImageFilter.GaussianBlur(70)))
    d = ImageDraw.Draw(img)
    for (sx, sy, c) in ((40, 40, px.BUTTER), (600, 70, px.PAPER_LIGHT), (1130, 60, px.BUTTER), (1080, 560, px.PAPER_LIGHT),
                        (560, 560, px.BUTTER), (980, 300, px.BUTTER), (1150, 400, px.PAPER_LIGHT), (520, 300, px.PAPER_LIGHT)):
        d.rectangle([sx, sy, sx + 5, sy + 5], fill=c)
    draw_card(img, 110, 34, frame=frame, scene=scene, title=title, line=line, joined=joined)

    a, b = px.split_names(title)
    tx, maxw = 590, 560
    d.text((tx, 120), f"FOR {b.upper()}" if b != "you" else "FOR YOU", font=_font(26), fill=px.BUTTER)
    head = f"{a} and {b} are on one card." if joined else f"{a} made you a card."
    y = 170
    for ln in _wrap(d, head, _font(64, True), maxw):
        d.text((tx, y), ln, font=_font(64, True), fill=px.PAPER_LIGHT)
        y += 76
    sub = "The fire's lit." if joined else "There's a spot on it for you."
    for ln in _wrap(d, sub, _font(38), maxw):
        d.text((tx, y + 14), ln, font=_font(38), fill="#D9CBB0")
        y += 48
    d.rectangle([tx, 500, tx + 300, 503], fill=px.BUTTER)
    d.text((tx, 520), "soultied.app · a home for two", font=_font(26), fill=px.BUTTER)
    return img


def preview_png(*, frame: str, scene: str, title: str, line: str, joined: bool = False) -> Path:
    """Render once per card design and cache the file; previews get fetched a lot."""
    key = hashlib.sha256(f"{frame}|{scene}|{title}|{line}|{joined}".encode()).hexdigest()[:20]
    path = CACHE_DIR / f"{key}.png"
    if not path.exists():
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        render_preview(frame=frame, scene=scene, title=title, line=line, joined=joined).save(path, optimize=True)
    return path
