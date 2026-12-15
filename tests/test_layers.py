"""Each package may import only from lower layers, so the code keeps one direction.

Imports inside `if TYPE_CHECKING:` are exempt: they only name types and never run.
See docs/architecture.md for what each layer is for.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src" / "jiaoduan"

LAYERS: dict[str, int] = {
    "": 0,  # jiaoduan/__init__.py: the version
    "core": 0,
    "reading": 1,
    "secrets": 1,
    "forms": 2,
    "backends": 3,
    "adapters": 4,
    "engine": 5,
    "daemon": 6,
    "mcp": 7,
    "orchestrator": 7,
    "cli": 8,
}


def _package(module: str) -> str:
    parts = module.split(".")
    return parts[1] if len(parts) > 1 else ""


def _module_name(path: Path) -> str:
    parts = path.relative_to(SRC.parent).with_suffix("").parts
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


def _type_only_nodes(tree: ast.Module) -> set[int]:
    nodes: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.If) and (
            (isinstance(node.test, ast.Name) and node.test.id == "TYPE_CHECKING")
            or (isinstance(node.test, ast.Attribute) and node.test.attr == "TYPE_CHECKING")
        ):
            for child in node.body:
                nodes.update(id(inner) for inner in ast.walk(child))
    return nodes


def _runtime_imports(path: Path) -> list[tuple[int, str]]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    type_only = _type_only_nodes(tree)
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if id(node) in type_only:
            continue
        if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            if node.module == "jiaoduan":
                found += [(node.lineno, f"jiaoduan.{alias.name}") for alias in node.names]
            elif node.module.startswith("jiaoduan."):
                found.append((node.lineno, node.module))
        elif isinstance(node, ast.Import):
            found += [(node.lineno, a.name) for a in node.names if a.name.startswith("jiaoduan.")]
    return found


def _sources() -> list[Path]:
    return sorted(SRC.rglob("*.py"))


def test_every_package_has_a_layer() -> None:
    packages = {_package(_module_name(path)) for path in _sources()}
    assert packages <= set(LAYERS), f"give these packages a layer: {packages - set(LAYERS)}"


@pytest.mark.parametrize("path", _sources(), ids=lambda p: str(p.relative_to(SRC)))
def test_imports_point_down_the_layers(path: Path) -> None:
    importer = _package(_module_name(path))
    upward = []
    for line, module in _runtime_imports(path):
        target = _package(module)
        if target != importer and target in LAYERS and LAYERS[target] > LAYERS[importer]:
            upward.append(f"line {line}: {module} (layer {LAYERS[target]})")
    assert not upward, (
        f"{importer or 'jiaoduan'} is layer {LAYERS[importer]} but imports upward: {upward}"
    )


def test_the_rule_catches_an_upward_import(tmp_path: Path) -> None:
    sample = tmp_path / "sample.py"
    sample.write_text(
        "from typing import TYPE_CHECKING\n"
        "from jiaoduan.engine import Engine\n"
        "if TYPE_CHECKING:\n"
        "    from jiaoduan.cli import main\n"
    )
    assert _runtime_imports(sample) == [(2, "jiaoduan.engine")]
