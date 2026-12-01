"""Shareable images drawn in Soultied's pixel style: the awake card and Instagram slides.

Text is drawn without anti-aliasing (fontmode "1"). That keeps the pixel look,
and it means every pixel in the image is one of the brand colours, which the
tests check. No photos, no gradients, no emoji.
"""
from __future__ import annotations

from PIL import Image, ImageDraw

from . import pixel as px
from .preview import _font, _wrap

W, H = 1080, 1350
NIGHT_TINT = "#3A3552"      # from the night scene's hills


def allowed_colours() -> set[tuple[int, int, int]]:
    """Every colour an image may contain: the palette plus the pixel-art tints in pixel.py."""
    hexes = {px.INK, px.PAPER, px.PAPER_LIGHT, px.TERRACOTTA, px.SAGE, px.BUTTER, px.COCOA, px.STARLIGHT,
             px.SKIN_A, px.SKIN_B, px.BLUSH, NIGHT_TINT}
    for rects in (*px.SCENES.values(), px.SPRITE_A, px.SPRITE_B, px.HEART, px.ROOM_FIRE_LIT, px.ROOM_FIRE_OFF):
        hexes |= {r.fill for r in rects}
    return {tuple(int(h[i:i + 2], 16) for i in (1, 3, 5)) for h in hexes}


def _draw(img: Image.Image) -> ImageDraw.ImageDraw:
    d = ImageDraw.Draw(img)
    d.fontmode = "1"            # crisp pixel text, palette-only pixels
    return d


def _rects(d, rects, ox, oy, s):
    for r in rects:
        d.rectangle([round(ox + r.x * s), round(oy + r.y * s),
                     round(ox + (r.x + r.w) * s) - 1, round(oy + (r.y + r.h) * s) - 1], fill=r.fill)


def _panel(d, x0, y0, x1, y1, fill, border=8, shadow=12):
    d.rectangle([x0 + shadow, y0 + shadow, x1 + shadow, y1 + shadow], fill=px.INK)
    d.rectangle([x0, y0, x1, y1], fill=px.INK)
    d.rectangle([x0 + border, y0 + border, x1 - border, y1 - border], fill=fill)


def _stars(d, colour_a=px.BUTTER, colour_b=px.PAPER_LIGHT):
    for i, (x, y) in enumerate(((70, 60), (960, 110), (120, 1240), (1000, 1200), (540, 40), (40, 700), (1030, 640), (1040, 1300))):
        d.rectangle([x, y, x + 7, y + 7], fill=colour_a if i % 2 else colour_b)


def _scene(d, x, y, width, scene, joined=True):
    """A pixel scene with both characters, scaled to `width` px. Returns its height."""
    s = width / px.GRID_W
    rects = list(px.SCENES[scene]) + (px.ROOM_FIRE_LIT if scene == "room" and joined else [])
    d.rectangle([x - 6, y - 6, x + width + 5, y + round(px.GRID_H * s) + 5], fill=px.INK)
    _rects(d, rects, x, y, s)
    _rects(d, px.offset(px.SPRITE_A, px.A_AT), x, y, s)
    if joined:
        _rects(d, px.offset(px.SPRITE_B, px.B_AT), x, y, s)
        _rects(d, px.HEART, x, y, s)
    return round(px.GRID_H * s)


def _text(d, xy, text, size, fill, bold=False, max_w=None, line_gap=1.25, anchor="la"):
    f = _font(size, bold)
    lines = _wrap(d, text, f, max_w) if max_w else [text]
    x, y = xy
    for ln in lines:
        d.text((x, y), ln, font=f, fill=fill, anchor=anchor)
        y += round(size * line_gap)
    return y


# ------------------------------------------------------------ awake card
CELL = {"off": NIGHT_TINT, "awake": px.SAGE, "both": px.BUTTER}


def awake_card(*, name_a: str, name_b: str, city_a: str, city_b: str, short: str, headline: str,
               bars: dict[str, list[str]], no_overlap: bool) -> Image.Image:
    img = Image.new("RGB", (W, H), px.STARLIGHT)
    d = _draw(img)
    _stars(d)
    _text(d, (90, 90), "WHEN ARE WE BOTH AWAKE?", 38, px.BUTTER)
    _text(d, (90, 150), f"{name_a} & {name_b}", 76, px.PAPER_LIGHT, bold=True, max_w=900)

    # Scene panel: 700 px wide scene (455 px tall) with the two cities under it.
    _panel(d, 140, 280, 940, 860, px.PAPER_LIGHT)
    h = _scene(d, 190, 326, 700, "night", joined=True)
    _text(d, (190, 326 + h + 24), city_a, 38, px.INK, bold=True)
    _text(d, (890, 326 + h + 24), city_b, 38, px.INK, bold=True, anchor="ra")

    y = 905
    for who, label in (("a", f"{name_a} · {city_a}"), ("b", f"{name_b} · {city_b}")):
        _text(d, (90, y), label, 28, px.PAPER_LIGHT)
        y += 40
        for i, c in enumerate(bars[who]):
            x = 90 + i * 18.75
            d.rectangle([round(x), y, round(x + 17), y + 38], fill=CELL[c])
        for hour, lab in ((0, "12am"), (12, "6am"), (24, "12pm"), (36, "6pm")):
            _text(d, (round(90 + hour * 18.75), y + 46), lab, 20, px.PAPER)
        y += 84
    d.rectangle([90, y + 4, 110, y + 24], fill=px.BUTTER)
    _text(d, (120, y), "both awake", 22, px.PAPER)
    d.rectangle([300, y + 4, 320, y + 24], fill=px.SAGE)
    _text(d, (330, y), "awake", 22, px.PAPER)

    msg = "Different hours, same little room." if no_overlap else short
    _text(d, (90, y + 48), msg, 32, px.BUTTER, bold=True, max_w=900)
    _text(d, (90, H - 62), "soultied.app/awake · a little place for two", 26, px.PAPER)
    return img


# ------------------------------------------------------------ instagram slides
SLIDE_SCENES = ["night", "meadow", "room"]


def slide(*, headline: str, line: str, index: int, total: int, scene: str | None = None,
          cta: bool = False) -> Image.Image:
    img = Image.new("RGB", (W, H), px.PAPER)
    d = _draw(img)
    _panel(d, 60, 60, 1008, 1278, px.PAPER_LIGHT, border=10, shadow=14)
    h = _scene(d, 120, 120, 828, scene or SLIDE_SCENES[(index - 1) % 3], joined=True)
    y = 120 + h + 60
    y = _text(d, (120, y), headline, 66, px.INK, bold=True, max_w=828, line_gap=1.18)
    _text(d, (120, y + 24), line, 40, px.COCOA, max_w=828, line_gap=1.35)
    if cta:
        _panel(d, 120, 1060, 700, 1150, px.BUTTER, border=6, shadow=8)
        _text(d, (150, 1086), "Make a place for two", 40, px.INK, bold=True)
    d.rectangle([120, 1188, 290, 1224], fill=px.PAPER)
    _text(d, (130, 1193), "made with AI", 22, px.COCOA)
    _text(d, (948, 1190), f"{index}/{total}", 30, px.COCOA, anchor="ra")
    _text(d, (534, 1190), "soultied.app", 30, px.INK, anchor="ma")
    return img
