from __future__ import annotations

import sys

from common import (
    AMBER,
    AMBER_BG,
    BLUE,
    BLUE_BG,
    GREEN,
    GREEN_BG,
    MUTED,
    OPERATOR_BG,
    PURPLE,
    PURPLE_BG,
    RED,
    SLATE_BG,
    line,
    note,
    step,
    svg,
    t,
)
from seq import Seq

W, H = 1000, 470
BOTTOM = 448
o: list[str] = []
s = Seq(o)

# operator plane on the right
BX = 790
o.append(f'<rect x="{BX}" y="0" width="{W - BX}" height="{H}" fill="{OPERATOR_BG}"/>')
o.append(f'<rect x="{BX}" y="0" width="{W - BX}" height="{H}" fill="url(#hatch)" opacity="0.55"/>')
o.append(line(BX, 0, BX, H, marker=None, color=RED, width=1.3, dash="7 4"))
o.append(t(BX + 8, H - 10, "person only", 11, italic=True, fill=RED))
o.append(t(BX - 8, H - 10, "reachable by the model", 11, italic=True, fill=RED, anchor="end"))

AG, JD, ST, OP = 90, 360, 620, 895
s.head(AG, 16, "robot", "agent", "MCP tools", bottom=BOTTOM, color=PURPLE, bg=PURPLE_BG)
s.head(JD, 16, "gear", "jiaoduand", "gate.py", bottom=BOTTOM, color=BLUE, bg=BLUE_BG)
s.head(ST, 16, "server", "website", "Chrome → API", bottom=BOTTOM, color=GREEN, bg=GREEN_BG)
s.head(OP, 16, "person", "operator", "Touch ID", bottom=BOTTOM, color=AMBER, bg=AMBER_BG)

y = 106
s.msg(AG, JD, y, 'act("e31", "press")', color=PURPLE)
o.append(t((AG + JD) / 2, y + 14, "button: Submit order", 10, italic=True, anchor="middle", fill=MUTED))
o.append(step(AG + 16, y - 14, 1, color=PURPLE))

s.activation(JD, 114, 150, fill="url(#hatch-red)", stroke=RED)
o.append(t(JD + 12, 127, "label / submit heuristic matches", 10, cls="m"))
o.append(t(JD + 12, 141, "policy ask → file request g3", 10, cls="m", fill=RED))
o.append(line(JD + 12, 158, ST - 10, 158, marker=None, color=MUTED, width=1, dash="2 3"))
o.append(t(JD + 12, 172, "nothing reaches the site", 10.5, italic=True, fill=MUTED))

s.msg(JD - 5, AG, 196, "COMMIT_GATED  gate=g3", ret=True, color=RED)
o.append(t((AG + JD) / 2, 210, '"waits for a person"', 10, cls="m", anchor="middle", fill=RED))
o.append(step(JD - 22, 182, 2, color=RED))

o.append(note(AG - 70, 226, 196, 34, fill=PURPLE_BG))
o.append(t(AG - 62, 247, "stops; tells the person “g3”", 11.5, italic=True))

s.msg(OP, JD + 5, 282, "$ jiaoduan gate approve g3", color=AMBER)
o.append(step(OP - 20, 268, 3, color=AMBER))
o.append(t(BX + 8, 300, "jiaoduand asks for Touch ID", 10, italic=True, fill=MUTED))
s.msg(JD + 5, OP, 318, "approved g3", ret=True, color=BLUE)

s.msg(AG, JD, 352, 'act("e31", "press", gate="g3")', color=PURPLE)
o.append(step(AG + 16, 338, 4, color=PURPLE))
s.activation(JD, 360, 418, fill=BLUE_BG, stroke=BLUE)
o.append(t(JD - 12, 374, "token used once,", 10, italic=True, anchor="end", fill=MUTED))
o.append(t(JD - 12, 387, "same agent + surface + ref", 10, italic=True, anchor="end", fill=MUTED))
s.msg(JD + 5, ST, 372, "click → POST /api/submit", color=BLUE)
s.msg(ST, JD + 5, 392, "200", ret=True, color=GREEN)
s.msg(JD - 5, AG, 414, "delivered · evidence network", ret=True, color=GREEN)
o.append(step(JD - 22, 400, 5, color=GREEN))

# NET_GATE aside
o.append(note(ST + 16, 196, 150, 66, fill=SLATE_BG))
o.append(t(ST + 24, 214, "JIAODUAN_NET_GATE=1", 9.5, cls="m"))
o.append(t(ST + 24, 230, "also fails unarmed or", 10.5, italic=True))
o.append(t(ST + 24, 244, "cross-origin writes", 10.5, italic=True))
o.append(t(ST + 24, 258, "at CDP Fetch", 10.5, italic=True))

open(sys.argv[1], "w").write(svg(W, H, o))
