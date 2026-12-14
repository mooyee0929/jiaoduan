from __future__ import annotations

import sys

from common import (
    BLUE,
    BLUE_BG,
    GREEN,
    GREEN_BG,
    MUTED,
    PURPLE,
    PURPLE_BG,
    RED,
    RED_BG,
    SLATE,
    SLATE_BG,
    line,
    note,
    rect,
    svg,
    t,
)
from seq import Seq

W, H = 1000, 560
BOTTOM = 470
o: list[str] = []
s = Seq(o)

# divider between panels
o.append(line(500, 20, 500, 540, marker=None, color="#d6d6d6", width=1))

# ---------- (a) snapshot agent
A_LLM, A_MCP, A_PG = 70, 250, 420
s.head(A_LLM, 18, "robot", "LLM", bottom=404, color=PURPLE, bg=PURPLE_BG)
s.head(A_MCP, 18, "server", "browser MCP", "snapshot mode", bottom=404, color=SLATE, bg=SLATE_BG)
s.head(A_PG, 18, "browser", "page", bottom=404, color=GREEN, bg=GREEN_BG)

s.msg(A_LLM, A_MCP, 104, "browser_navigate(url)", color=PURPLE)
s.msg(A_MCP, A_PG, 120, "goto", color=SLATE)
s.fat(A_MCP, A_LLM, 146, "whole page snapshot", color="#e9a59c")

s.frame(26, 168, 462, 226, "loop", "[one action per call, ~105 calls]", color=RED, bg="#fff6f5")
s.msg(A_LLM, A_MCP, 206, "click(ref)", color=PURPLE)
s.msg(A_MCP, A_PG, 222, "click", color=SLATE)
s.fat(A_MCP, A_LLM, 248, "whole page again", color="#e9a59c")
s.msg(A_LLM, A_MCP, 286, 'type(ref, "Ada")', color=PURPLE)
s.msg(A_MCP, A_PG, 302, "type", color=SLATE)
s.self_msg(A_PG, 314, "", color=RED, w=18, h=12)
o.append(t(A_PG - 6, 344, 'autofill → "AdaAda"', 10, cls="m", anchor="end", fill=RED))
s.fat(A_MCP, A_LLM, 334, "whole page again", color="#e9a59c")
o.append(note(A_LLM - 44, 356, 170, 30, fill="#fdf1f0"))
o.append(t(A_LLM - 36, 375, "looks filled, next field", 11, italic=True, fill=RED))

o.append(t(26, 432, "no read-back: a wrong value is only noticed", 11, italic=True, fill=MUTED))
o.append(t(26, 448, "if it happens to be in a later snapshot", 11, italic=True, fill=MUTED))

o.append(rect(26, 482, 462, 30, fill=RED_BG, stroke=RED))
o.append(t(257, 502, "Σ  877,888 input tok · 104.7 calls · 2/3 runs pass", 11.5, cls="m", anchor="middle"))
o.append(t(250, 540, "(a) Snapshot agent (Playwright MCP, arm B)", 14, anchor="middle"))

# ---------- (b) jiaoduan
B_LLM, B_JD, B_PG = 570, 750, 925
s.head(B_LLM, 18, "robot", "LLM", bottom=BOTTOM, color=PURPLE, bg=PURPLE_BG)
s.head(B_JD, 18, "gear", "jiaoduand", "form + fill", bottom=BOTTOM, color=BLUE, bg=BLUE_BG)
s.head(B_PG, 18, "browser", "page", bottom=BOTTOM, color=GREEN, bg=GREEN_BG)

s.msg(B_LLM, B_JD, 104, "form()", color=PURPLE)
s.msg(B_JD, B_PG, 120, "AX tree + DOM", color=BLUE)
s.msg(B_JD, B_LLM, 142, "11 fields, f1…f11", ret=True, color=BLUE)

s.msg(B_LLM, B_JD, 178, "fill({f1: …, f11: …})", color=PURPLE)
s.activation(B_JD, 186, 330, fill=BLUE_BG, stroke=BLUE)
ys = [200, 216, 232, 248, 264]
labels = ["file", "text · date · range", "select", "combobox · 200-row list", "radio · toggle"]
for i, (y, lab) in enumerate(zip(ys, labels)):
    s.msg(B_JD + 5, B_PG, y, f"{i + 1}  {lab}", size=9.5, color=BLUE)
s.self_msg(B_PG, 274, "", color=RED, w=18, h=12)
o.append(t(B_PG - 6, 290, 'autofill → "AdaAda"', 10, cls="m", anchor="end", fill=RED))
s.self_msg(B_JD + 5, 304, "linger 0.8 s, re-read all", w=16, h=12, color=BLUE)
s.msg(B_JD - 5, B_LLM, 346, 'f1 mismatch "AdaAda"', ret=True, color=RED)
o.append(t((B_LLM + B_JD) / 2, 360, "10/11 ok", 10, cls="m", anchor="middle", fill=MUTED))

s.msg(B_LLM, B_JD, 388, 'fill({f1: "Ada"})', color=PURPLE)
s.msg(B_JD, B_PG, 404, "write, re-read", color=BLUE)
s.msg(B_JD, B_LLM, 428, "1/1 ok · evidence driver", ret=True, color=GREEN)

o.append(rect(512, 482, 462, 30, fill=BLUE_BG, stroke=BLUE))
o.append(t(743, 502, "Σ  38,147 input tok · 10.0 calls · 3/3 runs pass", 11.5, cls="m", anchor="middle"))
o.append(t(743, 540, "(b) jiaoduan form level (arm D)", 14, anchor="middle"))

open(sys.argv[1], "w").write(svg(W, H, o))
