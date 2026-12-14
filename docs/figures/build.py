"""Regenerate the README figures into docs/assets/ (stdlib only)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ASSETS = HERE.parent / "assets"
TARGETS: dict[str, str] = {
    "fig1_protocol.py": "why-vs-screenshots.svg",
    "fig2_architecture.py": "how-it-works.svg",
    "fig3_gate.py": "commit-gate.svg",
    "fig4_benchmark.py": "benchmark.svg",
    "fig5_fill.py": "fill-timeline.svg",
}


def main() -> None:
    for script, out in TARGETS.items():
        subprocess.run([sys.executable, str(HERE / script), str(ASSETS / out)], cwd=HERE, check=True)
        print(f"wrote docs/assets/{out}")


if __name__ == "__main__":
    main()
