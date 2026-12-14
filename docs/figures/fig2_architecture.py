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
    RED_BG,
    SLATE,
    SLATE_BG,
    TEAL,
    TEAL_BG,
    icon,
    line,
    path,
    rect,
    step,
    svg,
    t,
)

W, H = 1000, 590
B = 452  # trust boundary
o: list[str] = []

# operator plane
o.append(f'<rect x="0" y="{B}" width="{W}" height="{H - B}" fill="{OPERATOR_BG}"/>')
o.append(f'<rect x="0" y="{B}" width="{W}" height="{H - B}" fill="url(#hatch)" opacity="0.55"/>')
o.append(line(0, B, W, B, marker=None, color=RED, width=1.3, dash="7 4"))
o.append(t(W - 12, B - 7, "model plane: everything the agent can reach through MCP tools", 11.5, anchor="end", italic=True, fill=RED))
o.append(t(W - 12, B + 16, "operator plane: needs Touch ID or the login password, never a tool", 11.5, anchor="end", italic=True, fill=RED))

# ---- clients
def client(y: float, ic: str, title: str, sub: str, stacked: bool = False, color: str = PURPLE, bg: str = PURPLE_BG) -> None:
    if stacked:
        o.append(rect(30, y + 8, 176, 56, fill=bg, stroke=color))
        o.append(rect(27, y + 4, 176, 56, fill=bg, stroke=color))
    o.append(rect(24, y, 176, 56, fill=bg, stroke=color))
    o.append(icon(ic, 34, y + 14, 26, color=color))
    o.append(t(70, y + 24, title, 15, fill=color))
    o.append(t(70, y + 42, sub, 10, cls="m", fill=MUTED))

client(66, "robot", "MCP client", "Claude Code, …")
client(150, "robot", "plan workers", "run plan.toml ×N", stacked=True)
client(490, "term", "operator", "gate · secret · login", color=AMBER, bg=AMBER_BG)
o.append(icon("person", 172, 494, 22, color=AMBER))

# jiaoduan-mcp shim
o.append(rect(232, 112, 66, 50, fill=SLATE_BG, stroke=SLATE))
o.append(t(265, 133, "jiaoduan", 10.5, cls="m", anchor="middle"))
o.append(t(265, 147, "-mcp", 10.5, cls="m", anchor="middle"))
o.append(path("M200 94 C216 94 216 124 231 124", color=PURPLE, marker="ap"))
o.append(path("M206 182 C220 182 218 150 231 150", color=PURPLE, marker="ap"))
o.append(t(214, 84, "stdio", 10, cls="m", fill=MUTED))
o.append(step(214, 112, 1, color=PURPLE))

# socket
o.append(line(298, 137, 336, 137))
o.append('<circle cx="338" cy="137" r="4" fill="#ffffff" stroke="#1a1a1a" stroke-width="1.2"/>')
o.append(t(317, 128, "unix", 9.5, cls="m", anchor="middle", fill=MUTED))
o.append(t(317, 156, "socket", 9.5, cls="m", anchor="middle", fill=MUTED))

# ---- daemon
DX, DY, DW, DH = 338, 46, 312, 496
o.append(rect(DX, DY, DW, DH, fill="#f7faff", stroke=BLUE, width=1.8, rx=3))
o.append(icon("gear", DX + 12, DY + 10, 24, color=BLUE))
o.append(t(DX + 44, DY + 28, "jiaoduand", 18, weight="700", fill=BLUE))
o.append(t(DX + 128, DY + 28, "one process owns the browser", 12, italic=True, fill=MUTED))

# engine
o.append(rect(352, 92, 284, 80, fill=BLUE_BG, stroke=BLUE))
o.append(t(362, 111, "Engine", 14, weight="700", fill=BLUE))
o.append(t(362, 130, "observe · act · form · fill · read", 10.5, cls="m"))
o.append(t(362, 147, "refs: [eN] rebound on unique", 10, cls="m", fill=MUTED))
o.append(t(362, 161, "(role, name, scope), else STALE_REF", 10, cls="m", fill=MUTED))
o.append(step(622, 108, 2, color=BLUE))

# claims / settle
o.append(rect(352, 186, 134, 58, fill=BLUE_BG, stroke=BLUE))
o.append(t(362, 205, "Claims", 13.5, weight="700"))
o.append(t(362, 222, "surface → agent", 10, cls="m"))
o.append(t(362, 236, "site locks", 10, cls="m", fill=MUTED))
o.append(rect(502, 186, 134, 58, fill=BLUE_BG, stroke=BLUE))
o.append(t(512, 205, "Settle + verify", 13.5, weight="700"))
o.append(t(512, 222, "delivery ×", 10, cls="m"))
o.append(t(512, 236, "evidence", 10, cls="m"))

# adapters / plans
o.append(rect(352, 258, 134, 50, fill=SLATE_BG, stroke=SLATE))
o.append(t(362, 277, "Adapters", 13.5))
o.append(t(362, 295, "data-only TOML", 10, cls="m", fill=MUTED))
o.append(rect(502, 258, 134, 50, fill=SLATE_BG, stroke=SLATE))
o.append(t(512, 277, "Orchestrator", 13.5))
o.append(t(512, 295, "multi-agent plans", 10, cls="m", fill=MUTED))

# commit gate straddling the boundary
GX, GY, GW, GH = 352, 324, 134, 204
o.append(rect(GX, GY, GW, GH, fill=RED_BG, stroke=RED, width=1.3))
o.append(f'<rect x="{GX}" y="{B}" width="{GW}" height="{GY + GH - B}" fill="{AMBER_BG}"/>')
o.append(f'<rect x="{GX}" y="{B}" width="{GW}" height="{GY + GH - B}" fill="url(#hatch)"/>')
o.append(rect(GX, GY, GW, GH, fill="none", stroke=RED, width=1.3))
o.append(icon("lock", GX + 10, GY + 9, 18, color=RED))
o.append(t(GX + 32, GY + 23, "Commit gate", 13.5, weight="700", fill=RED))
o.append(t(GX + 10, GY + 44, "submit heuristics", 10, cls="m"))
o.append(t(GX + 10, GY + 58, "GUARD_JS in page", 10, cls="m"))
o.append(t(GX + 10, GY + 72, "Fetch hold", 10, cls="m"))
o.append(t(GX + 10, GY + 86, "(NET_GATE=1)", 10, cls="m", fill=MUTED))
o.append(t(GX + 10, GY + 106, "→ COMMIT_GATED g3", 10, cls="m", fill=RED))
o.append(t(GX + 10, B + 34, "approve / reject", 10.5, cls="m"))
o.append(t(GX + 10, B + 50, "single-use token", 10, cls="m", fill=MUTED))
o.append(step(GX + GW - 14, GY + 16, 3, color=RED))

# secrets straddling
SX = 502
o.append(rect(SX, GY, GW, GH, fill=GREEN_BG, stroke=GREEN, width=1.3))
o.append(f'<rect x="{SX}" y="{B}" width="{GW}" height="{GY + GH - B}" fill="{AMBER_BG}"/>')
o.append(f'<rect x="{SX}" y="{B}" width="{GW}" height="{GY + GH - B}" fill="url(#hatch)"/>')
o.append(rect(SX, GY, GW, GH, fill="none", stroke=GREEN, width=1.3))
o.append(icon("key", SX + 9, GY + 9, 18, color=GREEN))
o.append(t(SX + 32, GY + 23, "Secrets", 13.5, weight="700", fill=GREEN))
o.append(t(SX + 10, GY + 44, "{{secret:name}}", 10, cls="m"))
o.append(t(SX + 10, GY + 58, "{{totp:name}}", 10, cls="m"))
o.append(t(SX + 10, GY + 80, "replies masked", 10, cls="m", fill=MUTED))
o.append(t(SX + 10, GY + 94, "→ ••••••", 10, cls="m", fill=MUTED))
o.append(t(SX + 10, B + 34, "value resolved", 10.5, cls="m"))
o.append(t(SX + 10, B + 50, "for its origin only", 10, cls="m", fill=MUTED))

# keychain (right of the daemon, below the boundary)
o.append(icon("db", 668, 482, 34, color=AMBER))
o.append(t(685, 532, "Keychain", 11.5, anchor="middle", fill=AMBER))
o.append(path(f"M666 499 L{SX + GW + 1} 499", color=AMBER, marker="aa"))
o.append(path("M112 546 V580 H685 V541", color=AMBER, marker="aa"))
o.append(t(420, 574, "secret add (origin-bound)", 10, cls="m", fill="#6b6b6b", anchor="middle"))

# operator -> gate
o.append(path(f"M200 512 L{GX - 1} 512", color=AMBER, marker="aa", width=1.4))
o.append(t(276, 504, "gate approve g3", 10, cls="m", anchor="middle", fill=AMBER))
o.append(step(276, 528, 4, color=AMBER))

# ---- backends
BX, BW = 732, 150
def backend(y: float, h: float, ic: str, title: str, sub: list[str], color: str, bg: str) -> None:
    o.append(rect(BX, y, BW, h, fill=bg, stroke=color))
    o.append(icon(ic, BX + 10, y + 10, 24, color=color))
    o.append(t(BX + 42, y + 27, title, 14.5, fill=color))
    for i, s in enumerate(sub):
        o.append(t(BX + 12, y + 48 + i * 14, s, 10, cls="m", fill=MUTED))

backend(64, 82, "doc", "Direct reader", ["stdlib HTTP + HTML/CSS", "pypdf text layer"], TEAL, TEAL_BG)
backend(196, 96, "browser", "Chrome", ["dedicated profile", "isolated contexts", "AX tree + DOM"], GREEN, GREEN_BG)
backend(346, 82, "window", "macOS apps", ["Accessibility API", "pointer stays put"], SLATE, SLATE_BG)

# daemon -> backends
o.append(line(650, 105, 731, 105, color=TEAL, marker="at", width=1.4))
o.append(t(690, 98, "fetch / read", 9.5, cls="m", anchor="middle", fill=TEAL))
o.append(line(650, 244, 731, 244, color=GREEN, marker="agr", width=1.4))
o.append(t(690, 237, "CDP · pipe", 9.5, cls="m", anchor="middle", fill=GREEN))
o.append(t(690, 258, "no TCP port", 9.5, anchor="middle", italic=True, fill=MUTED))
o.append(line(650, 387, 731, 387, color=SLATE, width=1.4))
o.append(t(690, 380, "AXUIElement", 9.5, cls="m", anchor="middle", fill=SLATE))

# fallback reader -> chrome
o.append(path("M882 120 C 918 120 918 230 884 232", dash="4 3", color=MUTED, marker="ag"))
o.append(t(918, 166, "needs JS?", 10.5, italic=True, fill=MUTED))
o.append(t(918, 180, "fall back", 10.5, italic=True, fill=MUTED))

# targets
o.append(icon("server", 930, 262, 26, color=GREEN))
o.append(t(943, 304, "site API", 11, anchor="middle"))
o.append(path("M882 270 L926 270", marker="agr", color=GREEN))
o.append(path("M928 286 L884 286", marker="aog", color=GREEN, dash="3 2"))
o.append(t(905, 322, "POST 200", 9.5, cls="m", anchor="middle", fill=MUTED))
o.append(t(905, 335, "→ evidence", 9.5, cls="m", anchor="middle", fill=MUTED))
o.append(step(905, 255, 5, color=GREEN))
o.append(t(890, 372, "Cocoa / Electron", 10.5, italic=True, fill=MUTED))
o.append(t(890, 386, "off-screen OK", 10.5, italic=True, fill=MUTED))

# legend: one colour per role
LX, LY = 732, 484
roles = [
    (PURPLE, PURPLE_BG, "agent side"),
    (BLUE, BLUE_BG, "jiaoduand"),
    (RED, RED_BG, "commit gate"),
    (GREEN, GREEN_BG, "browser + site"),
    (TEAL, TEAL_BG, "fast read path"),
    (AMBER, AMBER_BG, "operator"),
]
for i, (c, bg, name) in enumerate(roles):
    x = LX + (i // 3) * 128
    y = LY + (i % 3) * 19
    o.append(rect(x, y, 18, 12, fill=bg, stroke=c, width=1.1))
    o.append(t(x + 25, y + 10.5, name, 11))
ly2 = LY + 3 * 19 + 6
o.append(line(LX, ly2 + 6, LX + 18, ly2 + 6, color=MUTED, marker="ag", dash="4 3"))
o.append(t(LX + 25, ly2 + 10.5, "fallback", 11))
o.append(f'<rect x="{LX + 128}" y="{ly2}" width="18" height="12" fill="{AMBER_BG}"/>')
o.append(f'<rect x="{LX + 128}" y="{ly2}" width="18" height="12" fill="url(#hatch)" stroke="{AMBER}" stroke-width="0.8"/>')
o.append(t(LX + 153, ly2 + 10.5, "operator-only", 11))

open(sys.argv[1], "w").write(svg(W, H, o))
