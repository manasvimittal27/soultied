"""Render the 18-second "invite story" video from Soultied's own pixel art.

    python -m scripts.video.render_story            # both videos + poster
    python -m scripts.video.render_story --frames   # just a few full-size test frames
    python -m scripts.video.render_story --music path/to/cc0_track.ogg [--music-start 4]

Outputs (in media/video/): soultied_invite_story_9x16.mp4, soultied_invite_story_4x5.mp4,
soultied_invite_story_poster.png. Silent on purpose: no music without rights.

Everything is drawn from soultied_gtm/web/pixel.py (the same rectangles the product and
the link preview use), in the 8 brand colours, with Pixelify Sans drawn without
anti-aliasing. One ffmpeg encode per scene, joined with the concat demuxer.
"""
from __future__ import annotations

import argparse
import math
import os
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw

from soultied_gtm.web import pixel as px
from soultied_gtm.web.preview import _font, _wrap

FPS = 24
OUT = Path(__file__).resolve().parents[2] / "media" / "video"
NIGHT_TINT, DAY_TINT = "#3A3552", "#B7BF9F"
TITLE, LINE, FROM, TO = "Aanya & Rohan", "Same couch, different cities. Come sit with me.", "Aanya", "Rohan"
SCENES = [  # (start, end, caption)
    (0.0, 3.0, "Two cities."),
    (3.0, 7.0, "One little invite."),
    (7.0, 11.0, "There's a spot for you."),
    (11.0, 15.0, "Same couch, different cities."),
    (15.0, 18.0, None),
]


@dataclass(frozen=True)
class Layout:
    name: str
    W: int
    H: int
    stage_h: int        # where the world's ground sits (bottom of the stage)
    card_k: float       # scale of the big card (1 = 300x430)
    card_cy: int        # centre y of the big card
    cap_y: int          # caption box top
    cap_size: int
    u: int              # world pixel size for characters and buildings
    small_k: float      # card scale while it's being made


L916 = Layout("9x16", 1080, 1920, 1380, 2.3, 760, 1560, 60, 20, 1.0)
L45 = Layout("4x5", 1080, 1350, 1010, 1.6, 515, 1150, 56, 13, 0.72)


# ------------------------------------------------------------------ helpers
def draw(img: Image.Image) -> ImageDraw.ImageDraw:
    d = ImageDraw.Draw(img)
    d.fontmode = "1"
    return d


def ease_out(x: float) -> float:
    x = min(max(x, 0.0), 1.0)
    return 1 - (1 - x) ** 3


def step12(t: float) -> float:
    """Character motion at 12 fps: snap time to twelfths of a second."""
    return math.floor(t * 12) / 12


def text(d, xy, s, size, fill, bold=False, anchor="la"):
    if size >= 4:          # tiny thumbnails skip unreadable text
        d.text(xy, s, font=_font(size, bold), fill=fill, anchor=anchor)


def box(d, x0, y0, x1, y1, fill):
    """Rectangle that never inverts at tiny scales."""
    d.rectangle([x0, y0, max(x0, x1), max(y0, y1)], fill=fill)


def rects(d, items, ox, oy, s, *, skip_cls: bool = False):
    for r in items:
        box(d, round(ox + r.x * s), round(oy + r.y * s),
            round(ox + (r.x + r.w) * s) - 1, round(oy + (r.y + r.h) * s) - 1, r.fill)


def sprite(d, items, ox, oy, s, scale=1.0, feet=(6, 17)):
    """Draw a 12x17 sprite, optionally scaled about its feet (for the pop-in)."""
    fx, fy = feet
    for r in items:
        x0, y0 = fx + (r.x - fx) * scale, fy + (r.y - fy) * scale
        x1, y1 = fx + (r.x + r.w - fx) * scale, fy + (r.y + r.h - fy) * scale
        box(d, round(ox + x0 * s), round(oy + y0 * s), round(ox + x1 * s) - 1, round(oy + y1 * s) - 1, r.fill)


def twinkle(d, pts, t, a=px.BUTTER, b=px.PAPER_LIGHT, size=6):
    for i, (x, y) in enumerate(pts):
        on = (int(t * 2) + i) % 3 != 0
        d.rectangle([x, y, x + size - 1, y + size - 1], fill=(a if (i % 2) else b) if on else NIGHT_TINT)


def caption(img, L: Layout, s: str | None):
    if not s:
        return
    d = draw(img)
    m = round(L.W * 0.08)
    lines = _wrap(d, s, _font(L.cap_size, True), L.W - 2 * m - 60)
    h = 50 + len(lines) * round(L.cap_size * 1.25)
    d.rectangle([m + 8, L.cap_y + 8, L.W - m + 8, L.cap_y + h + 8], fill=px.STARLIGHT)
    d.rectangle([m, L.cap_y, L.W - m, L.cap_y + h], fill=px.INK)
    y = L.cap_y + 25
    for ln in lines:
        text(d, (L.W // 2, y), ln, L.cap_size, px.PAPER_LIGHT, bold=True, anchor="ma")
        y += round(L.cap_size * 1.25)


# --------------------------------------------------------------- the card
def card_front(k: float, *, joined: bool, b_scale: float = 1.0, heart_dy: float = 0, sparkle: int = -1,
               spot_on: bool = True, fire_frame: int = 0, status_joined: bool | None = None) -> Image.Image:
    """The couple card (room scene), drawn crisp at scale k, on a transparent canvas."""
    cw, ch, sh = round(300 * k), round(430 * k), round(7 * k)
    img = Image.new("RGBA", (cw + sh + 1, ch + sh + 1), (0, 0, 0, 0))
    d = draw(img)
    f = px.FRAMES["terracotta"]
    d.rectangle([sh, sh, cw + sh, ch + sh], fill=px.INK)
    d.rectangle([0, 0, cw, ch], fill=px.INK)
    b = round(4 * k)
    d.rectangle([b, b, cw - b, ch - b], fill=f["bg"])
    ins = round(8 * k)
    d.rectangle([ins, ins, cw - ins, ch - ins], outline=f["trim"], width=max(2, round(2 * k)))
    u = round(2.2 * k)
    for cx, cy, sx, sy in ((round(6 * k), round(6 * k), 1, 1), (cw - round(6 * k), round(6 * k), -1, 1),
                           (round(6 * k), ch - round(6 * k), 1, -1), (cw - round(6 * k), ch - round(6 * k), -1, -1)):
        for (ax, ay, bx, by) in ((0, 0, 6, 1), (0, 0, 1, 6), (2, 2, 4, 4)):
            xs = sorted([cx + sx * ax * u, cx + sx * bx * u])
            ys = sorted([cy + sy * ay * u, cy + sy * by * u])
            d.rectangle([xs[0], ys[0], xs[1], ys[1]], fill=f["trim"])
    pad = round(16 * k)
    x0, x1 = pad, cw - pad
    y = round(14 * k)
    text(d, (x0, y), "No. 001", round(11 * k), f["ink"])
    text(d, (x1, y), "1 OF 1", round(11 * k), f["ink"], anchor="ra")
    y += round(20 * k)
    ph = round(38 * k)
    d.rectangle([x0 + round(3 * k), y + round(3 * k), x1 + round(3 * k), y + ph + round(3 * k)], fill=px.INK)
    d.rectangle([x0, y, x1, y + ph], fill=px.INK)
    bw = round(3 * k)
    d.rectangle([x0 + bw, y + bw, x1 - bw, y + ph - bw], fill=px.PAPER_LIGHT)
    text(d, ((x0 + x1) // 2, y + ph // 2), TITLE, round(20 * k), px.INK, anchor="mm")
    y += ph + round(9 * k)

    s = (x1 - x0 - 2 * bw) / px.GRID_W
    sh_ = round(px.GRID_H * s)
    d.rectangle([x0, y, x1, y + sh_ + 2 * bw], fill=px.INK)
    sx0, sy0 = x0 + bw, y + bw
    rects(d, px.SCENES["room"], sx0, sy0, s)
    if joined:
        fire = px.ROOM_FIRE_LIT if fire_frame % 2 == 0 else [r._replace(y=r.y + 1, h=r.h - 1) for r in px.ROOM_FIRE_LIT]
        rects(d, fire, sx0, sy0, s)
    else:
        rects(d, px.ROOM_FIRE_OFF, sx0, sy0, s)
    sprite(d, px.SPRITE_A, sx0 + px.A_AT[0] * s, sy0 + px.A_AT[1] * s, s)
    if joined and b_scale > 0:
        sprite(d, px.SPRITE_B, sx0 + px.B_AT[0] * s, sy0 + px.B_AT[1] * s, s, scale=b_scale)
        if heart_dy is not None:
            rects(d, [r._replace(y=r.y + heart_dy) for r in px.HEART], sx0, sy0, s)
        if 0 <= sparkle < 6:
            for i, (gx, gy) in enumerate(((34, 20), (47, 19), (36, 13), (45, 14), (31, 16), (50, 24))):
                spread = sparkle * 0.6
                ox = gx + (gx - 40.5) * spread * 0.15
                oy = gy + (gy - 18) * spread * 0.15
                box(d, round(sx0 + ox * s), round(sy0 + oy * s), round(sx0 + (ox + 1) * s) - 1,
                    round(sy0 + (oy + 1) * s) - 1, px.BUTTER if i % 2 == 0 else px.PAPER_LIGHT)
    if not joined:
        colour = px.BUTTER if spot_on else px.COCOA
        bx, by = px.B_AT
        for (ox, oy, w, h) in px.SPOT_OUTLINE:
            dashed(d, bx + ox, by + oy, w, h, s, sx0, sy0, colour)
        tx0, ty0 = sx0 + 41 * s, sy0 + 16 * s
        d.rectangle([round(tx0), round(ty0), round(tx0 + 18 * s), round(ty0 + 6 * s)], fill=px.BUTTER, outline=px.INK, width=2)
        text(d, (round(sx0 + 50 * s), round(sy0 + 19 * s)), "your spot", round(3.6 * s), px.INK, anchor="mm")
    y += sh_ + 2 * bw + round(8 * k)

    mh = round(54 * k)
    b2 = round(2 * k)
    d.rectangle([x0, y, x1, y + mh], fill=px.INK)
    d.rectangle([x0 + b2, y + b2, x1 - b2, y + mh - b2], fill=px.PAPER_LIGHT)
    q = round(3 * k)
    for qx in (0, 3):
        d.rectangle([x0 + round(10 * k) + qx * q, y + round(12 * k), x0 + round(10 * k) + qx * q + 2 * q - 1,
                     y + round(12 * k) + 2 * q - 1], fill=px.TERRACOTTA)
    for i, ln in enumerate(_wrap(d, LINE, _font(round(14 * k)), x1 - x0 - round(40 * k))[:2]):
        text(d, (x0 + round(30 * k), y + round(9 * k) + i * round(19 * k)), ln, round(14 * k), px.INK)
    y += mh + round(8 * k)

    stj = joined if status_joined is None else status_joined
    sth = round(50 * k)
    d.rectangle([x0, y, x1, y + sth], fill=px.INK)
    d.rectangle([x0 + b2, y + b2, x1 - b2, y + sth - b2], fill=px.PAPER_LIGHT)
    for i, (label, val) in enumerate((("Seats", "2 of 2" if stj else "1 of 2"),
                                      ("The fire", "Lit · day 1" if stj else "Waiting for you"))):
        ry = y + round(9 * k) + i * round(18 * k)
        text(d, (x0 + round(12 * k), ry), label, round(13 * k), px.COCOA)
        text(d, (x1 - round(12 * k), ry), val, round(13 * k), px.TERRACOTTA if stj else px.INK, bold=stj, anchor="ra")
    text(d, (x0, ch - round(26 * k)), f"Made by {FROM}, for {TO}", round(11 * k), f["ink"])
    text(d, (x1, ch - round(26 * k)), "soultied.app", round(11 * k), f["ink"], anchor="ra")
    return img


def dashed(d, x, y, w, h, s, ox, oy, colour):
    t = max(2, round(0.6 * s))
    for i in range(0, int(w * 2), 2):
        cx = ox + (x + i / 2) * s
        for cy in (oy + y * s, oy + (y + h) * s - t):
            d.rectangle([round(cx), round(cy), round(cx + s / 2), round(cy + t)], fill=colour)
    for i in range(0, int(h * 2), 2):
        cy = oy + (y + i / 2) * s
        for cx in (ox + x * s, ox + (x + w) * s - t):
            d.rectangle([round(cx), round(cy), round(cx + t), round(cy + s / 2)], fill=colour)


def card_back(k: float) -> Image.Image:
    cw, ch, sh = round(300 * k), round(430 * k), round(7 * k)
    img = Image.new("RGBA", (cw + sh + 1, ch + sh + 1), (0, 0, 0, 0))
    d = draw(img)
    d.rectangle([sh, sh, cw + sh, ch + sh], fill=px.INK)
    d.rectangle([0, 0, cw, ch], fill=px.INK)
    b = round(4 * k)
    d.rectangle([b, b, cw - b, ch - b], fill=px.STARLIGHT)
    g = round(24 * k)
    for gy in range(b, ch - b, g):
        for gx in range(b, cw - b, g):
            u = max(1, round(k))
            for (ax, ay, aw, ah) in ((4, 4, 2, 2), (7, 4, 2, 2), (3, 6, 7, 2), (4, 8, 5, 2), (6, 10, 1, 1)):
                d.rectangle([gx + ax * u, gy + ay * u, gx + (ax + aw) * u - 1, gy + (ay + ah) * u - 1], fill=NIGHT_TINT)
    ins = round(8 * k)
    d.rectangle([ins, ins, cw - ins, ch - ins], outline=px.BUTTER, width=max(2, round(2 * k)))
    cx, cy, r = cw // 2, round(ch * 0.34), round(54 * k)
    u = r / 6
    for (ax, ay, aw, ah, col) in ((-3, -6, 6, 12, px.INK), (-6, -3, 12, 6, px.INK), (-5, -5, 10, 10, px.INK),
                                  (-3, -5, 6, 10, px.TERRACOTTA), (-5, -3, 10, 6, px.TERRACOTTA), (-4, -4, 8, 8, px.TERRACOTTA),
                                  (-3, -4, 6, 1, px.BUTTER), (-4, -3, 1, 6, px.BUTTER), (3, -3, 1, 6, px.BUTTER), (-3, 3, 6, 1, px.BUTTER)):
        d.rectangle([round(cx + ax * u), round(cy + ay * u), round(cx + (ax + aw) * u) - 1, round(cy + (ay + ah) * u) - 1], fill=col)
    text(d, (cx, cy), "A+R", round(26 * k), px.PAPER_LIGHT, anchor="mm")
    text(d, (cx, round(ch * 0.58)), "soultied", round(34 * k), px.PAPER_LIGHT, anchor="mm")
    text(d, (cx, round(ch * 0.66)), "A HOME FOR TWO", round(13 * k), px.BUTTER, anchor="mm")
    fw, fh = round(130 * k), round(32 * k)
    fy = round(ch * 0.76)
    d.rectangle([cx - fw // 2, fy, cx + fw // 2, fy + fh], outline=px.BUTTER, width=max(2, round(2 * k)))
    text(d, (cx, fy + fh // 2), "For Rohan", round(17 * k), px.PAPER_LIGHT, anchor="mm")
    return img


def paste_center(img, card, cx, cy, width_scale=1.0):
    w, h = card.size
    if width_scale < 1:
        nw = max(2, round(w * width_scale))
        card = card.resize((nw, h), Image.NEAREST)
        w = nw
    img.paste(card, (round(cx - w / 2), round(cy - h / 2)), card)


# ----------------------------------------------------------------- scenes
STAR_PTS = [(70, 90), (210, 40), (330, 150), (460, 70), (150, 260), (400, 320), (60, 420), (500, 230)]


def cities(img, L: Layout, t: float, *, lit: tuple[bool, bool], show_people=True):
    """Split world: Pune at night on the left, Toronto in the morning on the right."""
    d = draw(img)
    half = L.W // 2
    g = L.stage_h
    d.rectangle([0, 0, half, L.H], fill=px.STARLIGHT)
    d.rectangle([half, 0, L.W, L.H], fill=px.PAPER)
    twinkle(d, [(x * L.W // 1080, y * L.H // 1920) for x, y in STAR_PTS], t)
    mx, my, mr = round(half * 0.72), round(L.H * 0.12), round(L.u * 2.5)
    d.rectangle([mx - mr, my - mr + L.u, mx + mr, my + mr - L.u], fill=px.PAPER_LIGHT)
    d.rectangle([mx - mr + L.u, my - mr, mx + mr - L.u, my + mr], fill=px.PAPER_LIGHT)
    d.rectangle([mx - L.u, my - L.u // 2, mx, my + L.u // 2], fill=px.PAPER)
    sx, sy, sr = half + round(half * 0.68), round(L.H * 0.12), round(L.u * 3)
    d.rectangle([sx - sr, sy - sr + L.u, sx + sr, sy + sr - L.u], fill=px.BUTTER)
    d.rectangle([sx - sr + L.u, sy - sr, sx + sr - L.u, sy + sr], fill=px.BUTTER)
    for cx, cy in ((half + round(half * 0.12), round(L.H * 0.2)), (half + round(half * 0.42), round(L.H * 0.26))):
        d.rectangle([cx, cy, cx + 7 * L.u, cy + 2 * L.u], fill=px.PAPER_LIGHT)
        d.rectangle([cx + 2 * L.u, cy - L.u, cx + 5 * L.u, cy], fill=px.PAPER_LIGHT)
    u = L.u
    blocks_l = [(20, 8, 20), (150, 7, 30), (280, 9, 24), (420, 5, 16)]
    blocks_r = [(560, 7, 22), (680, 9, 32), (850, 7, 19), (970, 6, 27)]
    for side, blocks, col, win_on in (("l", blocks_l, NIGHT_TINT, lit[0]), ("r", blocks_r, DAY_TINT, lit[1])):
        for i, (bx, bw_, bh) in enumerate(blocks):
            bx = round(bx * L.W / 1080)
            top = max(round(L.H * 0.12), g - bh * u)
            d.rectangle([bx, top, bx + bw_ * u, g], fill=col)
            for wy in range(top + u, g - 2 * u, 3 * u):
                for wx in range(bx + u, bx + bw_ * u - u, 3 * u):
                    on = win_on and (i + wy // u + wx // u) % 3 != 0
                    d.rectangle([wx, wy, wx + u, wy + u], fill=(px.BUTTER if on else px.INK) if side == "l" else (px.PAPER_LIGHT if on else px.COCOA))
    d.rectangle([0, g, L.W, L.H], fill="#5C4336")
    d.rectangle([0, g, L.W, g + 4], fill=px.INK)
    d.rectangle([half - 4, 0, half + 4, L.H], fill=px.INK)
    if show_people:
        sprite(d, px.SPRITE_A, round(half * 0.5) - 6 * u, g - 17 * u, u)
        sprite(d, px.SPRITE_B, half + round(half * 0.5) - 6 * u, g - 17 * u, u)
    lab = round(L.cap_size * 0.75)
    for x, label, fg, bg in ((half // 2, "Pune · 6:30 pm", px.PAPER_LIGHT, px.INK), (half + half // 2, "Toronto · 8:00 am", px.INK, px.PAPER_LIGHT)):
        w = d.textlength(label, font=_font(lab, True))
        y = round(L.H * 0.035) + (0 if L.H > 1500 else 0)
        d.rectangle([x - w / 2 - 18, y - 10, x + w / 2 + 18, y + lab + 14], fill=bg, outline=px.INK, width=4)
        text(d, (x, y), label, lab, fg, bold=True, anchor="ma")


def chat_bubble(L: Layout, k_thumb: float) -> Image.Image:
    thumb = card_front(k_thumb * 1.0, joined=False)
    tw, th = thumb.size
    pad = round(18 * L.small_k)
    lines = [("Aanya made you a card", round(30 * L.small_k), True), ("soultied.app", round(24 * L.small_k), False)]
    tx = tw + 2 * pad
    probe = draw(Image.new("RGB", (10, 10)))
    w = tx + round(max(probe.textlength(s, font=_font(size, b)) for s, size, b in lines)) + 2 * pad
    h = max(th, 120) + 2 * pad
    img = Image.new("RGBA", (w + 10, h + 10), (0, 0, 0, 0))
    d = draw(img)
    d.rectangle([10, 10, w + 9, h + 9], fill=px.INK)
    d.rectangle([0, 0, w, h], fill=px.INK)
    d.rectangle([6, 6, w - 6, h - 6], fill=px.PAPER_LIGHT)
    img.paste(thumb, (pad, pad), thumb)
    y = pad + round(th * 0.25)
    for s, size, bold in lines:
        text(d, (tx, y), s, size, px.INK if bold else px.COCOA, bold=bold)
        y += round(size * 1.5)
    return img


def frame(t: float, L: Layout, cache: dict) -> Image.Image:
    img = Image.new("RGB", (L.W, L.H), px.STARLIGHT)
    tq = step12(t)
    if t < 3.0:                                        # 1 · Two cities
        cities(img, L, t, lit=(tq >= 0.9, tq >= 1.5))
        caption(img, L, SCENES[0][2])
    elif t < 7.0:                                      # 2 · One little invite
        cities(img, L, t, lit=(True, True))
        half = L.W // 2
        g = L.stage_h
        cx_l, cx_r = half // 2, half + half // 2
        top_y = round(L.H * 0.14)
        if tq < 4.8:
            grow = ease_out((tq - 3.0) / 0.5)
            k = L.small_k * max(0.25, grow)
            stage = "frame" if tq < 3.6 else ("scene" if tq < 4.2 else "full")
            c = card_front(k, joined=False)
            if stage == "frame":
                c = Image.new("RGBA", c.size, (0, 0, 0, 0))
                dd = draw(c)
                w, h = round(300 * k), round(430 * k)
                dd.rectangle([0, 0, w, h], fill=px.INK)
                dd.rectangle([round(4 * k), round(4 * k), w - round(4 * k), h - round(4 * k)], fill=px.TERRACOTTA)
            elif stage == "scene":
                full = card_front(k, joined=False)
                c = full.copy()
                dd = draw(c)
                pad, y0 = round(16 * k), round(34 * k)
                dd.rectangle([pad, y0, round(284 * k), y0 + round(38 * k)], fill=px.TERRACOTTA)
            paste_center(img, c, cx_l, top_y + c.size[1] // 2)
            if tq >= 3.0 and int(tq * 4) % 2 == 0 and tq < 4.6:   # Aanya's tap
                d = draw(img)
                u = L.u
                hx, hy = cx_l + 4 * u, g - 12 * u
                d.rectangle([hx, hy, hx + u, hy + u], fill=px.BUTTER)
        else:
            if "bubble" not in cache:
                cache["bubble"] = chat_bubble(L, 0.3 * L.small_k)
            bub = cache["bubble"]
            p = ease_out((tq - 5.0) / 1.4)
            if tq < 5.0:   # card shrinks into the bubble
                k = L.small_k * (1 - 0.7 * ease_out((tq - 4.8) / 0.2))
                c = card_front(k, joined=False)
                paste_center(img, c, cx_l, top_y + round(430 * L.small_k) // 2)
            else:
                cx_r = min(cx_r, L.W - bub.size[0] // 2 - 24)
                x = cx_l + (cx_r - cx_l) * p
                y = top_y + round(140 * L.small_k) - round(math.sin(p * math.pi) * 60 * L.small_k)
                if tq >= 6.6 and int(tq * 12) % 2 == 0 and tq < 6.85:
                    y -= L.u
                paste_center(img, bub, round(x), y + bub.size[1] // 2)
        caption(img, L, SCENES[1][2])
    elif t < 15.0:                                     # 3 + 4 · flip, then join
        d = draw(img)
        twinkle(d, [(x * L.W // 1080, y * L.H // 1920) for x, y in STAR_PTS + [(980, 600), (900, 1200), (120, 1400)]], t)
        k = L.card_k
        if "back" not in cache:
            cache["back"] = card_back(k)
        if t < 11.0:
            if tq < 8.0:
                slide = ease_out((tq - 7.0) / 0.6)
                cy = round(L.card_cy + (1 - slide) * L.H * 0.6)
                paste_center(img, cache["back"], L.W // 2, cy)
            elif t < 8.75:
                ph = (t - 8.0) / 0.75
                ws = abs(math.cos(ph * math.pi))
                card = cache["back"] if ph < 0.5 else card_front(k, joined=False)
                paste_center(img, card, L.W // 2, L.card_cy, width_scale=max(ws, 0.02))
                if 0.6 <= ph < 0.7:                         # 2-frame glint stripe on the opening front
                    w = round(card.size[0] * ws)
                    gx = L.W // 2 - w // 2 + round(w * (ph - 0.6) * 6)
                    d.rectangle([gx, L.card_cy - card.size[1] // 2 + 8, gx + max(6, w // 7),
                                 L.card_cy + card.size[1] // 2 - 8], fill=px.PAPER_LIGHT)
            else:
                paste_center(img, card_front(k, joined=False, spot_on=int(t * 2) % 2 == 0), L.W // 2, L.card_cy)
            caption(img, L, SCENES[2][2])
        else:
            a = tq - 11.0
            b_scale = 0.0 if a < 0.1 else (1.18 if a < 0.35 else (0.94 if a < 0.5 else 1.0)) if a < 0.6 else 1.0
            if 0.1 <= a < 0.2:
                b_scale = 0.5
            heart_dy = None if a < 0.3 else 4 - 4 * ease_out((a - 0.3) / 0.9)
            sparkle = int((a - 0.4) * 10) if 0.4 <= a < 1.0 else -1
            card = card_front(k, joined=True, b_scale=b_scale, heart_dy=heart_dy, sparkle=sparkle,
                              fire_frame=int(t * 6), status_joined=a >= 0.5)
            paste_center(img, card, L.W // 2, L.card_cy)
            caption(img, L, SCENES[3][2])
    else:                                              # 5 · cosy hold, then the end card
        if t < 16.5:
            img.paste(px.PAPER, [0, 0, L.W, L.H])
            d = draw(img)
            for i, x in enumerate(range(40, L.W, 90)):
                d.rectangle([0, 70, L.W, 74], fill=px.COCOA)
                on = (i + int(t * 2)) % 3 != 0
                d.rectangle([x, 76, x + 14, 90], fill=px.BUTTER if on else px.COCOA)
            card = card_front(L.card_k, joined=True, fire_frame=int(t * 6))
            paste_center(img, card, L.W // 2, L.card_cy)
            caption(img, L, SCENES[3][2])
        else:
            d = draw(img)
            twinkle(d, [(x * L.W // 1080, y * L.H // 1920) for x, y in STAR_PTS], t)
            small = cache.setdefault("end_card", card_front(L.card_k * 0.62, joined=True))
            cy = round(L.H * 0.33)
            paste_center(img, small, L.W // 2, cy)
            y = cy + small.size[1] // 2 + round(L.H * 0.05)
            m = round(L.W * 0.08)
            for ln in ("A little place", "for the two of you"):
                text(d, (L.W // 2, y), ln, round(L.cap_size * 1.15), px.PAPER_LIGHT, bold=True, anchor="ma")
                y += round(L.cap_size * 1.4)
            y += round(L.cap_size * 0.6)
            text(d, (L.W // 2, y), "soultied.app", round(L.cap_size * 1.05), px.BUTTER, bold=True, anchor="ma")
            y += round(L.cap_size * 1.6)
            text(d, (L.W // 2, y), "Free to start · never any ads", round(L.cap_size * 0.7), px.PAPER, anchor="ma")
    return img


# ---------------------------------------------------------------- encode
def encode_scene(L: Layout, start: float, end: float, path: Path) -> None:
    n = round((end - start) * FPS)
    tmp = path.with_name(path.stem + ".tmp.mp4")
    proc = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
                             "-s", f"{L.W}x{L.H}", "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-preset", "veryfast",
                             "-crf", "23", "-pix_fmt", "yuv420p", "-r", str(FPS), str(tmp)], stdin=subprocess.PIPE)
    cache: dict = {}
    for i in range(n):
        proc.stdin.write(frame(start + i / FPS, L, cache).tobytes())
    proc.stdin.close()
    if proc.wait() != 0:
        raise RuntimeError(f"ffmpeg failed on {path.name}")
    os.replace(tmp, path)


def render(L: Layout) -> Path:
    OUT.mkdir(parents=True, exist_ok=True)
    final = OUT / f"soultied_invite_story_{L.name}.mp4"
    with tempfile.TemporaryDirectory() as td:
        parts = []
        for i, (a, b, _) in enumerate(SCENES):
            p = Path(td) / f"scene{i}.mp4"
            encode_scene(L, a, b, p)
            parts.append(p)
        lst = Path(td) / "list.txt"
        lst.write_text("".join(f"file '{p}'\n" for p in parts))
        tmp = final.with_name(final.stem + ".tmp.mp4")
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst),
                        "-c", "copy", "-movflags", "+faststart", str(tmp)], check=True)
        os.replace(tmp, final)
    return final


def add_music(video: Path, music: Path, *, start: float = 0.0, volume_lufs: float = -16.0) -> Path:
    """Lay a licensed track under a finished (silent) video without re-encoding the picture.

    The track is cut to the video's length, fades in over 0.4 s and out over the last 1.5 s,
    and is loudness-normalised so it isn't jarring on a phone. Only use music you have the
    right to use (CC0, Pixabay licence, or Soultied's own).
    """
    dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                                str(video)], capture_output=True, text=True, check=True).stdout)
    out = video.with_name(video.stem + "_music.mp4")
    tmp = out.with_name(out.stem + ".tmp.mp4")
    af = (f"atrim=start={start}:duration={dur},asetpts=PTS-STARTPTS,loudnorm=I={volume_lufs}:TP=-1.5:LRA=11,"
          f"afade=t=in:st=0:d=0.4,afade=t=out:st={max(0.0, dur - 1.5)}:d=1.5")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(video), "-i", str(music), "-map", "0:v", "-map", "1:a",
                    "-c:v", "copy", "-af", af, "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-t", f"{dur}",
                    "-movflags", "+faststart", str(tmp)], check=True)
    os.replace(tmp, out)
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--frames", action="store_true", help="only write test frames")
    ap.add_argument("--music", type=Path, help="add this licensed track to the existing videos (no re-render)")
    ap.add_argument("--music-start", type=float, default=0.0, help="start the track this many seconds in")
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    if args.music:
        for L in (L916, L45):
            v = OUT / f"soultied_invite_story_{L.name}.mp4"
            if not v.exists():
                render(L)
            print("with music:", add_music(v, args.music, start=args.music_start))
        return
    if args.frames:
        for L in (L916, L45):
            for t in (1.5, 4.0, 6.0, 8.4, 9.5, 11.6, 16.0, 17.5):
                frame(t, L, {}).save(OUT / f"test_{L.name}_{t:04.1f}.png")
        print(f"Test frames in {OUT}")
        return
    for L in (L916, L45):
        print("rendered", render(L))
    frame(15.2, L916, {}).save(OUT / "soultied_invite_story_poster.png")
    print("poster", OUT / "soultied_invite_story_poster.png")


if __name__ == "__main__":
    main()
