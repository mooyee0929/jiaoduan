"""Preferences a person sets once, from `jiaoduan settings` or the menu bar app.

They live in settings.json next to the daemon's socket and are read when the daemon starts.
An environment variable, when set, still wins, so scripts and tests stay in control.
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, fields
from pathlib import Path

from jiaoduan.core import paths
from jiaoduan.core.errors import INVALID_ARGS, LayerError
from jiaoduan.secrets.store import atomic_write


@dataclass(frozen=True)
class Settings:
    # Agents work in a visible Chrome window instead of a headless one.
    show_browser: bool = False
    # Agents get look (pictures of a surface) and pointer (real pointer input), for what the
    # accessibility tree cannot reach.
    pointer: bool = False
    # Agents may ask to work in tabs of the person's own Chrome, for sites that refuse the one
    # jiaoduan runs. Chrome still asks the person to allow each connection.
    own_chrome: bool = False


NAMES = tuple(f.name.replace("_", "-") for f in fields(Settings))
POINTER_ENV = "JIAODUAN_POINTER"
OWN_CHROME_ENV = "JIAODUAN_OWN_CHROME"


def settings_path() -> Path:
    return paths.home() / "settings.json"


def load(path: Path | None = None) -> Settings:
    """The saved settings; a missing file means the defaults, a broken one is an error."""
    target = path or settings_path()
    if not target.exists():
        return Settings()
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise LayerError(
            INVALID_ARGS, f"could not read {target}: {exc}",
            hint=f"fix or delete {target}",
        ) from exc
    if not isinstance(raw, dict):
        raise LayerError(INVALID_ARGS, f"expected a JSON object in {target}")
    known = {f.name for f in fields(Settings)}
    return Settings(**{k: bool(v) for k, v in raw.items() if k in known})


def save(settings: Settings, path: Path | None = None) -> None:
    atomic_write(path or settings_path(), json.dumps(asdict(settings), indent=2) + "\n")


def update(name: str, value: str, path: Path | None = None) -> Settings:
    """Set one setting by its command-line name, such as ``show-browser on``."""
    if name not in NAMES:
        raise LayerError(
            INVALID_ARGS, f"unknown setting {name!r}", hint=f"known: {', '.join(NAMES)}"
        )
    words = {"on": True, "true": True, "yes": True, "off": False, "false": False, "no": False}
    if value.lower() not in words:
        raise LayerError(INVALID_ARGS, f"{name} takes on or off, not {value!r}")
    current = asdict(load(path))
    current[name.replace("-", "_")] = words[value.lower()]
    settings = Settings(**current)
    save(settings, path)
    return settings


def pointer_enabled(path: Path | None = None) -> bool:
    """JIAODUAN_POINTER wins when set; otherwise the person's saved setting decides."""
    return _enabled(POINTER_ENV, "pointer", path)


def own_chrome_enabled(path: Path | None = None) -> bool:
    """JIAODUAN_OWN_CHROME wins when set; otherwise the person's saved setting decides."""
    return _enabled(OWN_CHROME_ENV, "own_chrome", path)


def _enabled(env: str, name: str, path: Path | None) -> bool:
    configured = os.environ.get(env)
    if configured is not None:
        return configured == "1"
    try:
        return bool(getattr(load(path), name))
    except LayerError:
        return False
