from __future__ import annotations

from common import INK, MARKER, MUTED, OPEN_MARKER, RED, icon, line, path, t


class Seq:
    """Helpers for drawing message-sequence charts into a shared body list."""

    def __init__(self, body: list[str]) -> None:
        self.o = body

    def head(
        self,
        x: float,
        y: float,
        ic: str,
        label: str,
        sub: str | None = None,
        bottom: float = 500,
        color: str = INK,
        bg: str = "#f2f2f2",
    ) -> None:
        self.o.append(f'<circle cx="{x:g}" cy="{y + 13:g}" r="19" fill="{bg}" fill-opacity="0.6" stroke="{color}" stroke-width="1"/>')
        self.o.append(icon(ic, x - 12, y + 1, 24, color=color))
        self.o.append(t(x, y + 48, label, 13.5, anchor="middle", weight="700", fill=color))
        top = y + 54
        if sub:
            self.o.append(t(x, y + 61, sub, 9.5, cls="m", anchor="middle", fill=MUTED))
            top = y + 67
        self.o.append(line(x, top, x, bottom, marker=None, color="#9a9a9a", width=1, dash="4 3"))

    def msg(
        self,
        x1: float,
        x2: float,
        y: float,
        label: str,
        ret: bool = False,
        color: str = INK,
        size: float = 10,
        cls: str = "m",
        label_dx: float = 0,
    ) -> None:
        if ret:
            marker = OPEN_MARKER.get(color, "ao")
            self.o.append(line(x1, y, x2, y, marker=marker, color=color, width=1.1, dash="5 3"))
        else:
            self.o.append(line(x1, y, x2, y, marker=MARKER.get(color, "ah"), color=color, width=1.3))
        self.o.append(t((x1 + x2) / 2 + label_dx, y - 5, label, size, cls=cls, anchor="middle", fill=color))

    def fat(self, x1: float, x2: float, y: float, label: str, thickness: float = 7, color: str = "#b9b9b9") -> None:
        """A return message whose stroke width shows a large payload."""
        d = -1 if x2 < x1 else 1
        tip = x2
        base = x2 - d * 12
        self.o.append(line(x1, y, base, y, marker=None, color=color, width=thickness))
        self.o.append(
            f'<path d="M{base:g} {y - thickness:g} L{tip:g} {y:g} L{base:g} {y + thickness:g}z" fill="{color}"/>'
        )
        self.o.append(t((x1 + x2) / 2, y - thickness / 2 - 5, label, 10, cls="m", anchor="middle", fill="#555555"))

    def self_msg(self, x: float, y: float, label: str, color: str = INK, w: float = 22, h: float = 14) -> None:
        self.o.append(path(f"M{x:g} {y:g} h{w:g} v{h:g} h{-(w - 2):g}", marker=MARKER.get(color, "ah"), color=color, width=1.1))
        self.o.append(t(x + w + 6, y + h / 2 + 3.5, label, 10, cls="m", fill=color))

    def activation(self, x: float, y1: float, y2: float, fill: str = "#ffffff", stroke: str = INK) -> None:
        self.o.append(
            f'<rect x="{x - 5:g}" y="{y1:g}" width="10" height="{y2 - y1:g}" fill="{fill}" stroke="{stroke}" stroke-width="1"/>'
        )

    def frame(
        self, x: float, y: float, w: float, h: float, kind: str, guard: str, color: str = INK, bg: str = "none"
    ) -> None:
        self.o.append(
            f'<rect x="{x:g}" y="{y:g}" width="{w:g}" height="{h:g}" fill="{bg}" fill-opacity="0.6" stroke="{color}" stroke-width="1"/>'
        )
        tw = 8 + len(kind) * 7.2
        self.o.append(
            f'<path d="M{x:g} {y:g} h{tw:g} v10 l-6 7 h{-(tw - 6):g}z" fill="{color}" stroke="{color}" stroke-width="1"/>'
        )
        self.o.append(t(x + 5, y + 13, kind, 11, weight="700", fill="#ffffff"))
        self.o.append(t(x + tw + 8, y + 13, guard, 10.5, italic=True))
