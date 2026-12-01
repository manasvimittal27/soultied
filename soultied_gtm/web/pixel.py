"""Pixel art as data: one source of truth for the card.

The same rectangles are drawn twice: as SVG <rect>s in the browser (Jinja)
and with Pillow for the link-preview image. Keeping them as data means the
WhatsApp preview can never drift from what the partner sees on the page.

Coordinates are in a 80x52 grid. A rect is (x, y, w, h, colour, css_class, delay_s).
"""
from __future__ import annotations

from typing import NamedTuple

INK, PAPER, PAPER_LIGHT = "#2B1E1C", "#F4E8D0", "#FFF8EA"
TERRACOTTA, SAGE, BUTTER, COCOA, STARLIGHT = "#B8674F", "#8A9A72", "#E2B359", "#7A5A48", "#1B1F3A"
SKIN_A, SKIN_B, BLUSH = "#E8B48A", "#C98E6A", "#D98C6E"

GRID_W, GRID_H = 80, 52


class R(NamedTuple):
    x: float
    y: float
    w: float
    h: float
    fill: str
    cls: str = ""
    delay: float = 0.0


FRAMES: dict[str, dict[str, str]] = {
    # frame colour, trim (gold line + corners), text on the frame
    "terracotta": {"bg": TERRACOTTA, "trim": BUTTER, "ink": PAPER_LIGHT, "label": "Terracotta"},
    "sage":       {"bg": SAGE, "trim": PAPER_LIGHT, "ink": INK, "label": "Sage"},
    "night":      {"bg": STARLIGHT, "trim": BUTTER, "ink": PAPER_LIGHT, "label": "Night"},
    "butter":     {"bg": BUTTER, "trim": COCOA, "ink": INK, "label": "Butter"},
}
SCENE_LABELS = {"night": "Night sky", "meadow": "Meadow", "room": "Our room"}


def _tw(x, y, fill=BUTTER, delay=0.0) -> R:
    return R(x, y, 1, 1, fill, "st-tw", delay)


SCENES: dict[str, list[R]] = {
    "night": [
        R(0, 0, 80, 52, STARLIGHT), R(0, 22, 80, 8, "#232848"), R(0, 30, 80, 10, "#2C3156"),
        _tw(5, 5), _tw(14, 11, PAPER_LIGHT, .8), _tw(25, 4, BUTTER, 1.4), _tw(36, 9, PAPER_LIGHT, .3),
        _tw(48, 3, BUTTER, 2), _tw(56, 14, PAPER_LIGHT, 1.1), _tw(75, 8, BUTTER, .5), _tw(20, 17, BUTTER, 1.7),
        R(65, 4, 5, 7, PAPER_LIGHT), R(64, 5, 7, 5, PAPER_LIGHT), R(66, 6, 1, 1, PAPER), R(68, 8, 2, 1, PAPER),
        R(0, 31, 14, 10, "#3A3552"), R(10, 27, 18, 14, "#3A3552"), R(26, 31, 20, 10, "#3A3552"),
        R(44, 28, 16, 13, "#3A3552"), R(58, 30, 22, 11, "#3A3552"),
        R(0, 40, 80, 12, "#5C4336"), R(0, 40, 80, 1, INK),
        R(3, 46, 1, 2, SAGE), R(11, 48, 1, 2, SAGE), R(66, 47, 1, 2, SAGE), R(74, 45, 1, 2, SAGE),
        R(6, 44, 1, 1, BUTTER), R(70, 46, 1, 1, TERRACOTTA),
        R(13, 34, 1, 1, BUTTER, "st-ff"), R(64, 36, 1, 1, BUTTER, "st-ff", 1.6), R(30, 30, 1, 1, BUTTER, "st-ff", 3),
    ],
    "meadow": [
        R(0, 0, 80, 52, PAPER), R(0, 18, 80, 12, "#EADBBE"),
        R(8, 4, 6, 8, BUTTER), R(7, 5, 8, 6, BUTTER), R(5, 7, 1, 2, BUTTER), R(16, 7, 1, 2, BUTTER), R(10, 2, 2, 1, BUTTER),
        R(30, 6, 12, 3, PAPER_LIGHT), R(33, 4, 6, 2, PAPER_LIGHT), R(56, 10, 14, 3, PAPER_LIGHT), R(59, 8, 7, 2, PAPER_LIGHT),
        R(0, 28, 22, 12, "#B7BF9F"), R(18, 24, 26, 16, "#B7BF9F"), R(42, 27, 20, 13, "#B7BF9F"), R(60, 25, 20, 15, "#B7BF9F"),
        R(0, 34, 30, 6, SAGE), R(50, 33, 30, 7, SAGE),
        R(0, 40, 80, 12, "#7E8D66"), R(0, 40, 80, 1, "#5F6B4C"),
        R(4, 44, 2, 2, TERRACOTTA), R(12, 48, 2, 2, BUTTER), R(18, 45, 2, 2, PAPER_LIGHT),
        R(62, 47, 2, 2, TERRACOTTA), R(70, 44, 2, 2, BUTTER), R(76, 49, 2, 2, PAPER_LIGHT),
        R(22, 20, 1, 1, TERRACOTTA, "st-ff"), R(58, 18, 1, 1, TERRACOTTA, "st-ff", 2), R(70, 30, 1, 1, TERRACOTTA, "st-ff", 3.4),
    ],
    "room": [
        R(0, 0, 80, 52, PAPER),
        *[R(x, 0, 1, 40, "#EADBBE") for x in (6, 18, 30, 42, 54)],
        R(0, 3, 80, 1, COCOA),
        *[_tw(x, 4, BUTTER, d) for x, d in ((4, 0), (14, .6), (24, 1.2), (34, .3), (44, .9), (54, 1.5), (64, .4), (74, 1))],
        R(5, 9, 18, 15, INK), R(6, 10, 16, 13, STARLIGHT), R(13, 10, 1, 13, INK), R(6, 16, 16, 1, INK),
        R(18, 12, 2, 2, PAPER_LIGHT), _tw(9, 12),
        R(56, 18, 22, 2, COCOA), R(58, 20, 18, 20, INK), R(61, 24, 12, 16, STARLIGHT), R(63, 37, 8, 2, COCOA),
        R(0, 40, 80, 12, COCOA), R(0, 40, 80, 1, INK), R(0, 45, 80, 1, "#6A4D3D"),
        R(20, 43, 38, 5, TERRACOTTA), R(20, 43, 38, 1, BUTTER),
    ],
}
# The fireplace in "our room" is lit only once both seats are filled.
ROOM_FIRE_LIT = [R(64, 30, 6, 7, TERRACOTTA, "st-fl"), R(65, 28, 4, 7, BUTTER, "st-fl", .3)]
ROOM_FIRE_OFF = [_tw(65, 36, TERRACOTTA), _tw(68, 36, TERRACOTTA, .9)]

# Person A, standing, drawn at offset (23, 24).
SPRITE_A = [
    R(3, 0, 6, 1, COCOA), R(2, 1, 8, 2, COCOA), R(2, 3, 1, 8, COCOA), R(9, 3, 1, 8, COCOA),
    R(3, 3, 6, 5, SKIN_A), R(3, 3, 6, 1, COCOA), R(3, 4, 2, 1, COCOA),
    R(4, 5, 1, 1, INK), R(7, 5, 1, 1, INK), R(3, 7, 1, 1, BLUSH), R(8, 7, 1, 1, BLUSH), R(5, 7, 2, 1, TERRACOTTA),
    R(2, 8, 8, 6, TERRACOTTA), R(5, 8, 2, 1, PAPER_LIGHT), R(1, 9, 1, 3, SKIN_A), R(10, 9, 1, 3, SKIN_A),
    R(4, 14, 1, 2, SKIN_A), R(7, 14, 1, 2, SKIN_A), R(3, 16, 2, 1, INK), R(7, 16, 2, 1, INK),
]
A_AT = (23, 24)
# Person B, drawn at offset (44, 24) once they join.
SPRITE_B = [
    R(3, 0, 6, 1, INK), R(2, 1, 8, 2, INK), R(2, 3, 1, 2, INK), R(9, 3, 1, 2, INK),
    R(3, 3, 6, 5, SKIN_B), R(3, 3, 6, 1, INK), R(7, 4, 2, 1, INK),
    R(4, 5, 1, 1, INK), R(7, 5, 1, 1, INK), R(5, 7, 2, 1, COCOA),
    R(2, 8, 8, 6, BUTTER), R(5, 8, 1, 2, PAPER_LIGHT), R(1, 9, 1, 4, BUTTER), R(10, 9, 1, 4, BUTTER),
    R(3, 14, 6, 2, STARLIGHT), R(3, 16, 2, 1, INK), R(7, 16, 2, 1, INK),
]
B_AT = (44, 24)
HEART = [
    R(38, 17, 2, 1, TERRACOTTA), R(41, 17, 2, 1, TERRACOTTA), R(37, 18, 7, 2, TERRACOTTA),
    R(38, 20, 5, 1, TERRACOTTA), R(39, 21, 3, 1, TERRACOTTA), R(40, 22, 1, 1, TERRACOTTA), R(38, 18, 1, 1, PAPER_LIGHT),
]
BURST = [R(34, 20, 1, 1, BUTTER, "st-burst"), R(47, 19, 1, 1, BUTTER, "st-burst"),
         R(36, 13, 1, 1, PAPER_LIGHT, "st-burst", .45), R(45, 14, 1, 1, PAPER_LIGHT, "st-burst", .5)]
SPOT_SPARKLES = [R(45, 34, 1, 1, BUTTER, "st-sp"), R(55, 31, 1, 1, PAPER_LIGHT, "st-sp", .8), R(50, 36, 1, 1, BUTTER, "st-sp", 1.6)]
# The dotted "your spot" outline (head box, body box) in B's position.
SPOT_OUTLINE = [(3, 0.5, 6, 7.5), (2, 8.5, 8, 8)]
# Gold reads on the night sky; on the light scenes it needs a darker line.
SPOT_COLOUR = {"night": BUTTER, "meadow": COCOA, "room": COCOA}


def offset(rects: list[R], at: tuple[int, int]) -> list[R]:
    dx, dy = at
    return [r._replace(x=r.x + dx, y=r.y + dy) for r in rects]


def split_names(title: str) -> tuple[str, str]:
    """'Aanya & Rohan' -> ('Aanya', 'Rohan'); anything else -> (title, 'you')."""
    parts = [p.strip() for p in title.split("&") if p.strip()]
    if len(parts) >= 2:
        return parts[0], parts[1]
    return (parts[0] if parts else "Me"), "you"


def initials(title: str) -> str:
    a, b = split_names(title)
    return f"{a[:1].upper()}+{b[:1].upper()}" if b != "you" else a[:1].upper()
