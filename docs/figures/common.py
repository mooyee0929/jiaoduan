from __future__ import annotations

from xml.sax.saxutils import escape

SERIF = "'Times New Roman', Times, 'Liberation Serif', 'Nimbus Roman', serif"
MONO = "Menlo, 'DejaVu Sans Mono', Consolas, 'Liberation Mono', monospace"
INK = "#1a1a1a"
MUTED = "#6b6b6b"
RED = "#b3261e"
BLUE = "#2f5f9e"
GREEN = "#2e7d4f"
PURPLE = "#6b4fa0"
TEAL = "#13807a"
AMBER = "#b5650d"
SLATE = "#4a5a70"

# light fills that go with each ink colour
RED_BG = "#fbe9e7"
BLUE_BG = "#e7eff9"
GREEN_BG = "#e4f3ea"
PURPLE_BG = "#f0ebf8"
TEAL_BG = "#dff2f0"
AMBER_BG = "#fdf0dc"
SLATE_BG = "#edf0f4"
OPERATOR_BG = "#fdf6ea"

ICONS = """
<symbol id="i-robot" viewBox="0 0 24 24"><rect x="4" y="7" width="16" height="12" rx="2.5"/><path d="M12 7V4"/><circle cx="12" cy="3.2" r="1"/><circle cx="9" cy="12.5" r="1.3"/><circle cx="15" cy="12.5" r="1.3"/><path d="M9.5 16h5"/><path d="M2 12v3M22 12v3"/></symbol>
<symbol id="i-term" viewBox="0 0 24 24"><rect x="2.5" y="4" width="19" height="16" rx="1.5"/><path d="M6 9.5l3 2.5-3 2.5"/><path d="M11 15h6"/></symbol>
<symbol id="i-person" viewBox="0 0 24 24"><circle cx="12" cy="7.5" r="3.6"/><path d="M4.5 21c.6-4.6 3.6-7 7.5-7s6.9 2.4 7.5 7"/></symbol>
<symbol id="i-browser" viewBox="0 0 24 24"><rect x="2.5" y="4" width="19" height="16" rx="1.5"/><path d="M2.5 8.5h19"/><circle cx="5.3" cy="6.3" r=".6"/><circle cx="7.4" cy="6.3" r=".6"/><circle cx="9.5" cy="6.3" r=".6"/><path d="M6 12.5h7M6 15.5h11"/></symbol>
<symbol id="i-doc" viewBox="0 0 24 24"><path d="M6 2.5h8.5L19 7v14.5H6z"/><path d="M14.5 2.5V7H19"/><path d="M8.5 11h8M8.5 14h8M8.5 17h5"/></symbol>
<symbol id="i-window" viewBox="0 0 24 24"><rect x="2.5" y="4.5" width="19" height="15" rx="2"/><circle cx="5.6" cy="7.6" r=".9"/><circle cx="8.2" cy="7.6" r=".9"/><circle cx="10.8" cy="7.6" r=".9"/><path d="M2.5 10.5h19"/></symbol>
<symbol id="i-key" viewBox="0 0 24 24"><circle cx="7.5" cy="12" r="4"/><path d="M11.5 12H21.5M18 12v3.5M21 12v2.5"/></symbol>
<symbol id="i-lock" viewBox="0 0 24 24"><rect x="5" y="10.5" width="14" height="10" rx="1.5"/><path d="M8 10.5V7.5a4 4 0 0 1 8 0v3"/><path d="M12 14.5v2.5"/></symbol>
<symbol id="i-gear" viewBox="0 0 24 24"><circle cx="12" cy="12" r="3.2"/><path d="M12 2.8v2.6M12 18.6v2.6M2.8 12h2.6M18.6 12h2.6M5.5 5.5l1.8 1.8M16.7 16.7l1.8 1.8M5.5 18.5l1.8-1.8M16.7 7.3l1.8-1.8"/><circle cx="12" cy="12" r="6.6"/></symbol>
<symbol id="i-server" viewBox="0 0 24 24"><rect x="3.5" y="3.5" width="17" height="7" rx="1"/><rect x="3.5" y="13.5" width="17" height="7" rx="1"/><circle cx="7" cy="7" r=".8"/><circle cx="7" cy="17" r=".8"/><path d="M11 7h6M11 17h6"/></symbol>
<symbol id="i-db" viewBox="0 0 24 24"><ellipse cx="12" cy="5.5" rx="7.5" ry="2.8"/><path d="M4.5 5.5v13c0 1.6 3.4 2.8 7.5 2.8s7.5-1.2 7.5-2.8v-13"/><path d="M4.5 12c0 1.6 3.4 2.8 7.5 2.8s7.5-1.2 7.5-2.8"/></symbol>
<symbol id="i-bolt" viewBox="0 0 24 24"><path d="M13.5 2.5L5 13.5h6l-1 8 8.5-11h-6z"/></symbol>
<symbol id="i-eye" viewBox="0 0 24 24"><path d="M2 12s3.6-6.5 10-6.5S22 12 22 12s-3.6 6.5-10 6.5S2 12 2 12z"/><circle cx="12" cy="12" r="3"/></symbol>
"""

DEFS = f"""
<defs>
<style>
  .t {{ font-family: {SERIF}; fill: {INK}; }}
  .m {{ font-family: {MONO}; fill: {INK}; white-space: pre; }}
  .ic {{ fill: none; stroke: {INK}; stroke-width: 1.5; stroke-linecap: round; stroke-linejoin: round; }}
</style>
<marker id="ah" viewBox="0 0 10 10" refX="9.5" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0 0.8L10 5L0 9.2z" fill="{INK}"/></marker>
<marker id="ao" viewBox="0 0 10 10" refX="9.5" refY="5" markerWidth="8" markerHeight="8" orient="auto-start-reverse"><path d="M0.5 0.8L9.5 5L0.5 9.2" fill="none" stroke="{INK}" stroke-width="1.3"/></marker>
<marker id="ar" viewBox="0 0 10 10" refX="9.5" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0 0.8L10 5L0 9.2z" fill="{RED}"/></marker>
<marker id="ab" viewBox="0 0 10 10" refX="9.5" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0 0.8L10 5L0 9.2z" fill="{BLUE}"/></marker>
<marker id="ap" viewBox="0 0 10 10" refX="9.5" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0 0.8L10 5L0 9.2z" fill="{PURPLE}"/></marker>
<marker id="at" viewBox="0 0 10 10" refX="9.5" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0 0.8L10 5L0 9.2z" fill="{TEAL}"/></marker>
<marker id="aa" viewBox="0 0 10 10" refX="9.5" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0 0.8L10 5L0 9.2z" fill="{AMBER}"/></marker>
<marker id="agr" viewBox="0 0 10 10" refX="9.5" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0 0.8L10 5L0 9.2z" fill="{GREEN}"/></marker>
<marker id="aog" viewBox="0 0 10 10" refX="9.5" refY="5" markerWidth="8" markerHeight="8" orient="auto-start-reverse"><path d="M0.5 0.8L9.5 5L0.5 9.2" fill="none" stroke="{GREEN}" stroke-width="1.3"/></marker>
<marker id="aor" viewBox="0 0 10 10" refX="9.5" refY="5" markerWidth="8" markerHeight="8" orient="auto-start-reverse"><path d="M0.5 0.8L9.5 5L0.5 9.2" fill="none" stroke="{RED}" stroke-width="1.3"/></marker>
<marker id="aob" viewBox="0 0 10 10" refX="9.5" refY="5" markerWidth="8" markerHeight="8" orient="auto-start-reverse"><path d="M0.5 0.8L9.5 5L0.5 9.2" fill="none" stroke="{BLUE}" stroke-width="1.3"/></marker>
<marker id="ag" viewBox="0 0 10 10" refX="9.5" refY="5" markerWidth="5" markerHeight="5" orient="auto-start-reverse"><path d="M0 0.8L10 5L0 9.2z" fill="#9a9a9a"/></marker>
<pattern id="hatch" width="7" height="7" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><path d="M0 0V7" stroke="#ebcf9f" stroke-width="1.2"/></pattern>
<pattern id="hatch-dark" width="4" height="4" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><path d="M0 0V4" stroke="{INK}" stroke-width="0.9"/></pattern>
<pattern id="hatch-amber" width="5" height="5" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><path d="M0 0V5" stroke="{AMBER}" stroke-width="1.2"/></pattern>
<pattern id="hatch-red" width="4" height="4" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><path d="M0 0V4" stroke="{RED}" stroke-width="0.9"/></pattern>
<pattern id="dots" width="4" height="4" patternUnits="userSpaceOnUse"><circle cx="2" cy="2" r="0.8" fill="{BLUE}"/></pattern>
{ICONS}
</defs>
"""


def svg(w: int, h: int, body: list[str]) -> str:
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" xml:space="preserve" width="{w}" height="{h}" viewBox="0 0 {w} {h}">\n'
        + DEFS
        + f'<rect width="{w}" height="{h}" fill="#ffffff"/>\n'
        + "\n".join(body)
        + "\n</svg>\n"
    )


def t(
    x: float,
    y: float,
    s: str,
    size: float = 13,
    cls: str = "t",
    anchor: str = "start",
    weight: str | None = None,
    italic: bool = False,
    fill: str | None = None,
    rotate: float | None = None,
) -> str:
    attrs = [f'x="{x:g}"', f'y="{y:g}"', f'class="{cls}"', f'font-size="{size:g}"']
    if anchor != "start":
        attrs.append(f'text-anchor="{anchor}"')
    if weight:
        attrs.append(f'font-weight="{weight}"')
    if italic:
        attrs.append('font-style="italic"')
    if fill:
        attrs.append(f'style="fill:{fill}"')
    if rotate is not None:
        attrs.append(f'transform="rotate({rotate:g} {x:g} {y:g})"')
    return f"<text {' '.join(attrs)}>{escape(s)}</text>"


def icon(name: str, x: float, y: float, size: float = 22, color: str = INK) -> str:
    return (
        f'<use href="#i-{name}" x="{x:g}" y="{y:g}" width="{size:g}" height="{size:g}" '
        f'class="ic" style="stroke:{color}"/>'
    )


def line(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    marker: str | None = "ah",
    color: str = INK,
    width: float = 1.2,
    dash: str | None = None,
    start_marker: str | None = None,
) -> str:
    extra = ""
    if marker:
        extra += f' marker-end="url(#{marker})"'
    if start_marker:
        extra += f' marker-start="url(#{start_marker})"'
    if dash:
        extra += f' stroke-dasharray="{dash}"'
    return (
        f'<line x1="{x1:g}" y1="{y1:g}" x2="{x2:g}" y2="{y2:g}" stroke="{color}" '
        f'stroke-width="{width:g}"{extra}/>'
    )


MARKER = {INK: "ah", RED: "ar", BLUE: "ab", PURPLE: "ap", TEAL: "at", AMBER: "aa", GREEN: "agr"}
OPEN_MARKER = {GREEN: "aog", RED: "aor", BLUE: "aob"}


def path(
    d: str,
    marker: str | None = "ah",
    color: str = INK,
    width: float = 1.2,
    dash: str | None = None,
    fill: str = "none",
) -> str:
    extra = f' marker-end="url(#{marker})"' if marker else ""
    if dash:
        extra += f' stroke-dasharray="{dash}"'
    return f'<path d="{d}" fill="{fill}" stroke="{color}" stroke-width="{width:g}"{extra}/>'


def rect(
    x: float,
    y: float,
    w: float,
    h: float,
    fill: str = "#ffffff",
    stroke: str = INK,
    width: float = 1.1,
    rx: float = 1.5,
    dash: str | None = None,
) -> str:
    extra = f' stroke-dasharray="{dash}"' if dash else ""
    return (
        f'<rect x="{x:g}" y="{y:g}" width="{w:g}" height="{h:g}" rx="{rx:g}" fill="{fill}" '
        f'stroke="{stroke}" stroke-width="{width:g}"{extra}/>'
    )


def step(x: float, y: float, n: int, color: str = INK) -> str:
    return (
        f'<circle cx="{x:g}" cy="{y:g}" r="8" fill="{color}"/>'
        f'<text x="{x:g}" y="{y + 3.9:g}" text-anchor="middle" font-size="11" font-weight="700" '
        f'style="font-family:{SERIF};fill:#ffffff">{n}</text>'
    )


def note(x: float, y: float, w: float, h: float, fill: str = "#fffbea") -> str:
    """A UML-style note with a folded corner."""
    f = 8
    return (
        f'<path d="M{x:g} {y:g}h{w - f:g}l{f} {f}v{h - f:g}h{-w:g}z" fill="{fill}" stroke="{INK}" stroke-width="0.9"/>'
        f'<path d="M{x + w - f:g} {y:g}v{f}h{f}" fill="none" stroke="{INK}" stroke-width="0.9"/>'
    )
