from __future__ import annotations

import sys

from common import (
    AMBER,
    AMBER_BG,
    BLUE,
    BLUE_BG,
    GREEN,
    GREEN_BG,
    INK,
    MUTED,
    PURPLE,
    PURPLE_BG,
    RED,
    RED_BG,
    SLATE,
    SLATE_BG,
    TEAL,
    TEAL_BG,
    line,
    path,
    rect,
    svg,
    t,
)

MAGENTA = "#a63d7a"
LANE_COLOURS = [
    (PURPLE, PURPLE_BG),
    (BLUE, BLUE_BG),
    (TEAL, TEAL_BG),
    (GREEN, GREEN_BG),
    (AMBER, AMBER_BG),
    (RED, RED_BG),
    (SLATE, SLATE_BG),
]

W, H = 1000, 305
o: list[str] = []

TX0, TX1 = 210, 712
lanes = [
    "file",
    "text · number · date",
    "select",
    "combobox · listbox",
    "radio · toggle",
    "page scripts",
    "re-read",
]
LY0, LH = 34, 30


def ly(i: int) -> float:
    return LY0 + i * LH


for i, name in enumerate(lanes):
    y = ly(i)
    c, _ = LANE_COLOURS[i]
    o.append(t(TX0 - 12, y + 19, name, 12.5, anchor="end", italic=name == "page scripts", fill=c))
    o.append(line(TX0, y + LH, TX1, y + LH, marker=None, color="#ececec", width=0.8))
o.append(line(TX0, LY0, TX0, ly(len(lanes)), marker=None, width=1))


def bar(i: int, x0: float, x1: float, label: str = "") -> None:
    y = ly(i) + 7
    c, bg = LANE_COLOURS[i]
    o.append(rect(x0, y, x1 - x0, LH - 14, fill=bg, stroke=c, width=1, rx=1))
    if label:
        o.append(t((x0 + x1) / 2, y + 12, label, 9.5, cls="m", anchor="middle", fill=c))


bar(0, 212, 250, "f11")
for k, (a, b) in enumerate([(252, 282), (282, 312), (312, 342), (342, 372)]):
    bar(1, a, b, f"f{k + 1}")
bar(2, 374, 404, "f5")
bar(3, 406, 434, "f6")
bar(3, 434, 476, "f7↓200")
bar(3, 476, 502, "f8")
bar(4, 504, 534, "f9")
bar(4, 534, 564, "f10")

# page events
y5 = ly(5) + LH / 2
o.append(f'<path d="M398 {y5 - 7}l7 7-7 7-7-7z" fill="{RED}"/>')
o.append(t(410, y5 + 4, 'f1 → "AdaAda"', 10, cls="m", fill=RED))
o.append(path(f"M398 {y5 - 7} C398 {ly(2) + 6} 268 {ly(1) + 30} 267 {ly(1) + 24}", marker="ar", color=RED, width=0.9, dash="3 2"))
o.append(f'<path d="M582 {y5 - 7}l7 7-7 7-7-7z" fill="{MAGENTA}"/>')
o.append(t(594, y5 + 4, "f12 appears", 10, cls="m", fill=MAGENTA))

# linger bracket
lx0, lx1 = 566, 652
by = ly(5) - 6
o.append(path(f"M{lx0} {LY0 + 4} v-6 h{lx1 - lx0} v6", marker=None, width=1, color=AMBER))
o.append(t((lx0 + lx1) / 2, LY0 - 7, "linger 0.8 s", 11, anchor="middle", italic=True, fill=AMBER))
o.append(f'<rect x="{lx0}" y="{LY0}" width="{lx1 - lx0}" height="{ly(5) - LY0}" fill="{AMBER_BG}" fill-opacity="0.8"/>')

# re-read
bar(6, 654, 708, "f1…f12")

# time axis
ay = ly(len(lanes)) + 14
o.append(line(TX0, ay, TX1 + 8, ay, width=1))
o.append(t(TX1 + 4, ay + 16, "time", 11, italic=True, anchor="end"))
o.append(t(TX0, ay + 16, "fill() called", 10.5, italic=True, fill=MUTED))
o.append(t(708, ay - 4, "return", 10.5, italic=True, fill=MUTED, anchor="end"))

# order note
o.append(t(TX0 + 4, ay + 34, "writes run in kind order (forms/fill.py: _ORDER); after the linger every field is read back, so late changes and new fields show up in the same reply", 11, italic=True, fill=MUTED))

# output
OX, OY = 734, 44
o.append(rect(OX, OY, 254, 150, fill=SLATE_BG, stroke=SLATE))
o.append(t(OX + 10, OY + 20, "reply to the model", 11, italic=True, fill=MUTED))
lines_ = [
    ("fill: 10/11 ok | 1 mismatch", INK),
    ("  | new fields: f12", INK),
    ('f1 text "First name"', RED),
    ('   mismatch "AdaAda"', RED),
    ("   (changed after write)", RED),
    ('f5 select "Country"', GREEN),
    ('   ok "Taiwan" ev driver', GREEN),
    ('f12 "Visa type" (new)', MAGENTA),
]
for i, (s, c) in enumerate(lines_):
    o.append(t(OX + 10, OY + 40 + i * 14, s, 10, cls="m", fill=c))
o.append(path(f"M708 {ly(6) + LH / 2} C724 {ly(6) + LH / 2} 722 {OY + 150} 770 {OY + 151}", marker="ah", width=1, color=SLATE))

open(sys.argv[1], "w").write(svg(W, H, o))
