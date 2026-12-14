from __future__ import annotations

import math
import sys

from common import MUTED, RED, line, rect, svg, t

# (task, {arm: (input_tokens, passed_of_3)}) from bench/published/2026-11-09.jsonl via README
DATA: list[tuple[str, dict[str, tuple[int, int]]]] = [
    ("application-fill", {"A": (450518, 1), "B": (877888, 2), "C": (55477, 3), "D": (38147, 3)}),
    ("application-visa", {"A": (368747, 1), "B": (303830, 0), "C": (63779, 2), "D": (44412, 3)}),
    ("checkout-wizard", {"A": (193706, 3), "B": (113065, 3), "C": (61981, 3), "D": (56919, 3)}),
    ("settings-save", {"A": (149920, 3), "B": (72028, 3), "C": (50257, 3), "D": (53282, 3)}),
    ("contact-send", {"A": (126094, 0), "B": (40552, 3), "C": (22862, 3), "D": (24147, 3)}),
    ("orders-lookup", {"A": (34976, 3), "B": (25087, 3), "C": (20729, 3)}),
    ("orders-count", {"A": (19361, 3), "B": (33397, 3), "C": (23729, 3)}),
    ("doc-lookup", {"A": (39737, 3), "B": (23838, 3), "C": (36468, 3)}),
    ("mac-fill", {"C": (24116, 3), "D": (22577, 3)}),
    ("mac-save", {"C": (22944, 3), "D": (24586, 3)}),
]
ARMS = ["A", "B", "C", "D"]
# solid, saturated colours: competitors gray / red, jiaoduan blue / green
FILL = {"A": "#8b949e", "B": "#f85149", "C": "#4c9cf5", "D": "#3fb950"}
BG = FILL
STROKE = {"A": "#6e7681", "B": "#d1352f", "C": "#2f7fd8", "D": "#2a9d3f"}
D_TEXT = "#1f7a33"
NAMES = {
    "A": "A  screenshots + coordinates",
    "B": "B  accessibility snapshots",
    "C": "C  jiaoduan observe + act",
    "D": "D  jiaoduan form + fill",
}

W, H = 1000, 430
o: list[str] = []

# ---- (a) tokens per task, log scale
X0, X1, Y0, Y1 = 78, 690, 330, 46  # plot box: Y0 bottom, Y1 top
LO, HI = 1e4, 1e6


def ypos(v: float) -> float:
    return Y0 - (math.log10(v) - math.log10(LO)) / (math.log10(HI) - math.log10(LO)) * (Y0 - Y1)


for g0, g1, band in ((0, 5, "#f5f8fd"), (5, 8, "#eef7f5"), (8, 10, "#f2f3f6")):
    o.append(f'<rect x="{X0 + g0 * ((X1 - X0) / len(DATA)):g}" y="{Y1}" width="{(g1 - g0) * ((X1 - X0) / len(DATA)):g}" height="{Y0 - Y1}" fill="{band}" />')

for dec in (1e4, 1e5, 1e6):
    for k in range(1, 10):
        v = dec * k
        if v > HI:
            break
        yy = ypos(v)
        major = k == 1
        o.append(line(X0 - (6 if major else 3), yy, X0, yy, marker=None, width=0.9))
        if major or k in (3,):
            o.append(line(X0, yy, X1, yy, marker=None, color="#e3e3e3" if major else "#f0f0f0", width=0.8, dash=None if major else "2 3"))
        if major or k == 3:
            label = {1e4: "10k", 3e4: "30k", 1e5: "100k", 3e5: "300k", 1e6: "1M"}[v]
            o.append(t(X0 - 9, yy + 4, label, 11, anchor="end"))
o.append(line(X0, Y1, X0, Y0, marker=None, width=1))
o.append(line(X0, Y0, X1, Y0, marker=None, width=1))
o.append(t(26, (Y0 + Y1) / 2, "input tokens per run (log scale)", 12.5, anchor="middle", rotate=-90))

group_w = (X1 - X0) / len(DATA)
bw = 11.5
for gi, (task, arms) in enumerate(DATA):
    gx = X0 + gi * group_w
    present = [a for a in ARMS if a in arms]
    start = gx + (group_w - bw * len(present)) / 2
    for i, a in enumerate(present):
        tok, ok = arms[a]
        x = start + i * bw
        yy = ypos(tok)
        o.append(rect(x, yy, bw, Y0 - yy, fill=BG[a], stroke="none", width=0, rx=0))
        o.append(rect(x, yy, bw, Y0 - yy, fill=FILL[a], stroke=STROKE[a], width=0.8, rx=0))
        if ok < 3:
            o.append(t(x + bw / 2, yy - 4, f"{ok}/3", 9, anchor="middle", fill=RED, weight="700"))
        if a == "D" and "B" in arms:
            pct = round((tok / arms["B"][0] - 1) * 100)
            o.append(t(x + bw / 2 + 3.5, yy - 4, f"{pct:+d}%".replace("-", "−"), 9.5, anchor="start", fill=D_TEXT, weight="700", rotate=-90))
    o.append(line(gx + group_w, Y0, gx + group_w, Y0 + 4, marker=None, width=0.8))
    o.append(t(gx + group_w / 2 + 4, Y0 + 14, task, 11, anchor="end", rotate=-32, cls="t"))

o.append(line(X0 + 8 * group_w, Y1, X0 + 8 * group_w, Y0, marker=None, color="#bbbbbb", dash="3 3"))
o.append(t(X0 + 9 * group_w, Y1 + 14, "macOS", 11, italic=True, fill=MUTED, anchor="middle"))
o.append(t(X0 + 6.5 * group_w, Y1 + 14, "read-only web", 11, italic=True, fill=MUTED, anchor="middle"))
o.append(line(X0 + 5 * group_w, Y1, X0 + 5 * group_w, Y0, marker=None, color="#bbbbbb", dash="3 3"))
o.append(t(X0 + 3.2 * group_w, Y1 + 14, "web forms", 11, italic=True, fill=MUTED, anchor="middle"))


o.append(t((X0 + X1) / 2, H - 8, "(a) Input tokens per task. Red: runs passed, when fewer than 3/3. Green: D vs B", 13, anchor="middle"))

# ---- (b) pass rate per arm
PX0, PX1 = 770, 975
o.append(t(PX0 - 10, 48, "tasks passed", 13, weight="700"))
rows = [
    ("A", "web", 17, 24),
    ("B", "web", 20, 24),
    ("C", "web", 23, 24),
    ("C", "mac", 6, 6),
    ("D", "web", 15, 15),
    ("D", "mac", 6, 6),
]
y = 70
prev = None
for arm, plat, k, n in rows:
    if arm != prev:
        y += 10
        o.append(t(PX0 - 10, y + 9, arm, 12, weight="700", anchor="end"))
        prev = arm
    frac = k / n
    o.append(rect(PX0, y, PX1 - PX0, 13, fill="#f3f3f3", stroke="none", width=0, rx=0))
    o.append(rect(PX0, y, (PX1 - PX0) * frac, 13, fill=BG[arm], stroke="none", width=0, rx=0))
    o.append(rect(PX0, y, (PX1 - PX0) * frac, 13, fill=FILL[arm], stroke=STROKE[arm], width=0.8, rx=0))
    o.append(t(PX0 + 4, y + 25, f"{plat}  {k}/{n}", 10, cls="m", fill=MUTED))
    y += 32
o.append(t((PX0 + PX1) / 2, H - 8, "(b) Pass totals", 13, anchor="middle"))

# legend
LY = 336
for i, a in enumerate(ARMS):
    yy = LY + i * 17
    o.append(rect(PX0 - 40, yy, 16, 11, fill=BG[a], stroke="none", width=0, rx=0))
    o.append(rect(PX0 - 40, yy, 16, 11, fill=FILL[a], stroke=STROKE[a], width=0.8, rx=0))
    o.append(t(PX0 - 18, yy + 10, NAMES[a], 11.5))

open(sys.argv[1], "w").write(svg(W, H, o))
