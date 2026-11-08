"""coverage.py — Layer x Direction coverage matrix.

Primary source: @pytest.mark.lmtrust(layer="L4", direction="D1") decorators
parsed from the AST.  This is reliable and unambiguous.

Fallback (when no markers are present): class-name -> layer mapping plus
direction inference from method names.  Every cell derived from the fallback
is flagged with source="inferred" so the caller knows it is a guess.

This module does NOT use fragile keyword heuristics (e.g. searching for
"state", "patch", "@given" in test bodies).  The analysis report showed
those produce false positives; explicit markers are the correct approach.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover - import cycle guard, typing only
    from lmtrust.profile import LanguageProfile

# ── Constants ────────────────────────────────────────────────────────────────

LAYERS = ["L0", "L1", "L2", "L3", "L4", "L4b", "L5", "L6", "L7", "L8", "L9"]
DIRECTIONS = ["D1", "D2", "D3", "D4", "D5", "D6", "D7", "D8", "D9", "D10"]

# Class name -> Layer (fallback when no explicit markers)
_CLASS_TO_LAYER: dict[str, str] = {
    "TestSmoke": "L0",
    "TestContract": "L1",
    "TestCoordinates": "L1",
    "TestEdgeCases": "L2",
    "TestProperties": "L3",
    "TestAdversarial": "L4",
    "TestFallback": "L4b",
    "TestState": "L5",
    "TestIntegration": "L6",
    "TestLayerConsistency": "L6",
    "TestCompositional": "L7",
    "TestTemporal": "L8",
    "TestNegativeSpace": "L9",
}

# Method-name substrings -> Direction (fallback)
_NAME_TO_DIRECTION: list[tuple[str, str]] = [
    ("nan", "D1"),
    ("inf", "D1"),
    ("buffer_overflow", "D8"),
    ("stack_overflow", "D8"),
    ("heap_overflow", "D8"),
    ("overflow", "D1"),
    ("float", "D1"),
    ("numeric", "D1"),
    ("math", "D1"),
    ("state", "D2"),
    ("transition", "D2"),
    ("dead", "D2"),
    ("alive", "D2"),
    ("lifecycle", "D2"),
    ("corrupt", "D3"),
    ("serial", "D3"),
    ("loss", "D3"),
    ("consistency", "D3"),
    ("data", "D3"),
    ("error", "D4"),
    ("raise", "D4"),
    ("exception", "D4"),
    ("fallback", "D4"),
    ("swallow", "D4"),
    ("leak", "D5"),
    ("resource", "D5"),
    ("cleanup", "D5"),
    ("exhaust", "D5"),
    ("race", "D6"),
    ("concurr", "D6"),
    ("deadlock", "D6"),
    ("atomic", "D6"),
    ("contract", "D7"),
    ("interface", "D7"),
    ("protocol", "D7"),
    ("compat", "D7"),
    ("inject", "D8"),
    ("privilege", "D8"),
    ("security", "D8"),
    ("perf", "D9"),
    ("timeout", "D9"),
    ("memory", "D9"),
    ("scale", "D9"),
    ("degrad", "D9"),
    ("invariant", "D10"),
    ("monoton", "D10"),
    ("idempot", "D10"),
    ("bound", "D10"),
    ("conservation", "D10"),
    ("property", "D10"),
]


# ── Data classes ─────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class TestItem:
    """One test method with its Layer x Direction classification."""

    # Prevent pytest from trying to collect this as a test class
    __test__ = False

    name: str
    layer: str
    direction: str
    source: str  # "marker" (explicit) or "inferred" (fallback)
    class_name: str
    lineno: int
    target_functions: tuple[str, ...] = ()  # functions called in the test body


@dataclass
class CoverageMatrix:
    """11x10 Layer x Direction matrix with covered cells."""

    items: list[TestItem] = field(default_factory=list)
    layers: list[str] = field(default_factory=lambda: LAYERS.copy())
    directions: list[str] = field(default_factory=lambda: DIRECTIONS.copy())

    def add(self, item: TestItem) -> None:
        """Add a TestItem to the matrix."""
        self.items.append(item)

    def merge(self, other: CoverageMatrix) -> CoverageMatrix:
        """Merge items from another CoverageMatrix into this matrix."""
        self.items.extend(other.items)
        return self

    def __add__(self, other: CoverageMatrix) -> CoverageMatrix:
        """Combine two CoverageMatrix instances into a new one."""
        new_matrix = CoverageMatrix(layers=self.layers.copy(), directions=self.directions.copy())
        new_matrix.items = list(self.items) + list(other.items)
        return new_matrix

    # ── Queries ──────────────────────────────────────────────────────────────

    def covered_cells(self) -> set[tuple[str, str]]:
        """Set of (layer, direction) pairs that have at least one test."""
        return {(item.layer, item.direction) for item in self.items}

    def covered_cells_with_functions(self) -> set[tuple[str, str, str]]:
        """Set of (layer, direction, function) triples for granular coverage.

        When a test has ``target_functions`` populated, each function gets
        its own triple. When ``target_functions`` is empty (old-style tests
        or tests that don't call specific functions), a wildcard ``"*"``
        is used — this maintains backward compatibility with cell-level
        coverage checking.
        """
        result: set[tuple[str, str, str]] = set()
        for item in self.items:
            if item.target_functions:
                for func in item.target_functions:
                    result.add((item.layer, item.direction, func))
            else:
                result.add((item.layer, item.direction, "*"))
        return result

    def uncovered(self) -> list[tuple[str, str]]:
        """All (layer, direction) pairs with no test."""
        covered = self.covered_cells()
        return [
            (l, d) for l in self.layers for d in self.directions if (l, d) not in covered
        ]

    def covered_count(self) -> int:
        return len(self.covered_cells())

    def total_cells(self) -> int:
        return len(self.layers) * len(self.directions)

    def coverage_pct(self) -> float:
        total = self.total_cells()
        return (self.covered_count() / total * 100) if total else 0.0

    def items_for(self, layer: str, direction: str) -> list[TestItem]:
        """All test items matching a specific cell."""
        return [
            item
            for item in self.items
            if item.layer == layer and item.direction == direction
        ]

    def marker_count(self) -> int:
        return sum(1 for item in self.items if item.source == "marker")

    def inferred_count(self) -> int:
        return sum(1 for item in self.items if item.source == "inferred")

    # ── Rendering ────────────────────────────────────────────────────────────

    def to_markdown(self) -> str:
        """Render the matrix as a markdown table."""
        covered = self.covered_cells()

        # Header
        lines = []
        header = "|     | " + " | ".join(self.directions) + " |"
        sep = "|-----|" + "|".join(["---"] * len(self.directions)) + "|"
        lines.append(header)
        lines.append(sep)

        for layer in self.layers:
            cells = []
            for direction in self.directions:
                if (layer, direction) in covered:
                    count = len(self.items_for(layer, direction))
                    cells.append(f"{count}")
                else:
                    cells.append("—")
            lines.append(f"| {layer:<3} | " + " | ".join(cells) + " |")

        lines.append("")
        lines.append(
            f"**Coverage:** {self.covered_count()}/{self.total_cells()} "
            f"({self.coverage_pct():.1f}%) — "
            f"{self.marker_count()} marker, {self.inferred_count()} inferred"
        )
        return "\n".join(lines)

    def to_html(self) -> str:
        """Render the matrix as a standalone HTML document.

        `lmtrust coverage --format html` advertised html and then fell through to
        the markdown branch, so the flag silently produced a markdown table.
        """
        from html import escape

        covered = self.covered_cells()
        rows = []
        for layer in self.layers:
            cells = []
            for direction in self.directions:
                if (layer, direction) in covered:
                    count = len(self.items_for(layer, direction))
                    cells.append(f"<td class='covered'>{count}</td>")
                else:
                    cells.append("<td class='empty'>—</td>")
            rows.append(f"<tr><th scope='row'>{escape(layer)}</th>{''.join(cells)}</tr>")

        header = "".join(f"<th scope='col'>{escape(d)}</th>" for d in self.directions)
        summary = (
            f"{self.covered_count()}/{self.total_cells()} "
            f"({self.coverage_pct():.1f}%) — "
            f"{self.marker_count()} marker, {self.inferred_count()} inferred"
        )
        return (
            "<!DOCTYPE html>\n"
            '<html lang="en">\n<head>\n<meta charset="utf-8">\n'
            "<title>LMTrust coverage matrix</title>\n"
            "<style>\n"
            "body{font-family:system-ui,sans-serif;margin:2rem}\n"
            "table{border-collapse:collapse}\n"
            "th,td{border:1px solid #999;padding:.35rem .6rem;text-align:center}\n"
            ".covered{background:#d6f5d6}\n.empty{color:#999}\n"
            "</style>\n</head>\n<body>\n"
            "<h1>Layer × Direction coverage</h1>\n"
            f"<table>\n<thead><tr><th></th>{header}</tr></thead>\n"
            f"<tbody>{''.join(rows)}</tbody>\n</table>\n"
            f"<p>{escape(summary)}</p>\n"
            "</body>\n</html>\n"
        )

    def to_dict(self) -> dict:
        return {
            "covered_count": self.covered_count(),
            "total_cells": self.total_cells(),
            "coverage_pct": round(self.coverage_pct(), 1),
            "marker_count": self.marker_count(),
            "inferred_count": self.inferred_count(),
            "items": [
                {
                    "name": item.name,
                    "layer": item.layer,
                    "direction": item.direction,
                    "source": item.source,
                    "class_name": item.class_name,
                    "lineno": item.lineno,
                    "target_functions": list(item.target_functions),
                }
                for item in self.items
            ],
            "uncovered": [
                {"layer": l, "direction": d} for l, d in self.uncovered()
            ],
        }


# ── AST parsing ──────────────────────────────────────────────────────────────


def _extract_marker(decorator: ast.expr) -> tuple[str, str] | None:
    """Extract (layer, direction) from a @pytest.mark.lmtrust(...) decorator.

    Returns None if the decorator is not an lmtrust marker.
    """
    if not isinstance(decorator, ast.Call):
        return None

    func = decorator.func
    if not isinstance(func, ast.Attribute) or func.attr != "lmtrust":
        return None

    # Walk down: pytest.mark.lmtrust
    if not isinstance(func.value, ast.Attribute) or func.value.attr != "mark":
        return None
    if not isinstance(func.value.value, ast.Name) or func.value.value.id != "pytest":
        return None

    layer = None
    direction = None
    for kw in decorator.keywords:
        if kw.arg == "layer" and isinstance(kw.value, ast.Constant):
            val = kw.value.value
            if isinstance(val, str) and val in LAYERS:
                layer = val
        elif kw.arg == "direction" and isinstance(kw.value, ast.Constant):
            val = kw.value.value
            if isinstance(val, str) and val in DIRECTIONS:
                direction = val

    if layer and direction:
        return (layer, direction)
    return None


def _infer_direction(method_name: str) -> str:
    """Infer a Direction from the method name (fallback only)."""
    lower = method_name.lower()
    for substring, direction in _NAME_TO_DIRECTION:
        if substring in lower:
            return direction
    return "D10"  # default: invariant — most common in blind-spot tests


def _infer_layer(class_name: str) -> str | None:
    """Infer a Layer from the test class name (fallback only)."""
    return _CLASS_TO_LAYER.get(class_name)


def _extract_target_functions(test_body: ast.FunctionDef | ast.AsyncFunctionDef) -> tuple[str, ...]:
    """Extract names of functions called within a test method body.

    Handles both direct calls (``ast.Name``) and attribute calls
    (``ast.Attribute``) — e.g. ``module.func()`` or ``obj.method()``.
    Builtins are filtered out.

    Returns a sorted tuple of unique function names.
    """
    import builtins

    targets: set[str] = set()
    for node in ast.walk(test_body):
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                targets.add(node.func.id)
            elif isinstance(node.func, ast.Attribute):
                # module.func() or obj.method() — extract .attr
                targets.add(node.func.attr)
    # Remove builtins (print, len, str, int, etc.)
    targets -= set(dir(builtins))
    return tuple(sorted(targets))


def _parse_test_file(source: str, filename: str = "<unknown>") -> list[TestItem]:
    """Parse a Python test file and extract all test items.

    Each test method is classified by Layer x Direction:
      1. Explicit @pytest.mark.lmtrust(layer=..., direction=...) — source="marker"
      2. Fallback: class name -> layer, method name -> direction — source="inferred"

    Collects both class-based tests (inside TestXxx classes) and standalone
    test functions (top-level def test_...()). Standalone functions without
    an explicit marker are only collected if they have a marker — without a
    class name there is no reliable fallback for layer inference.
    """
    tree = ast.parse(source, filename=filename)
    items: list[TestItem] = []

    # ── Class-based tests ────────────────────────────────────────────────────
    for node in ast.walk(tree):
        if not isinstance(node, ast.ClassDef):
            continue

        class_name = node.name

        # Check for class-level @pytest.mark.lmtrust marker — inherited by
        # all methods unless overridden by a method-level marker.
        class_layer = None
        class_direction = None
        for decorator in node.decorator_list:
            result = _extract_marker(decorator)
            if result:
                class_layer, class_direction = result
                break

        for member in node.body:
            if not isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if not member.name.startswith("test_"):
                continue

            # 1. Try explicit method-level marker
            layer = None
            direction = None
            source = "marker"

            for decorator in member.decorator_list:
                result = _extract_marker(decorator)
                if result:
                    layer, direction = result
                    break

            # 2. Inherit from class-level marker (if method has no own marker)
            if layer is None:
                layer = class_layer
            if direction is None:
                direction = class_direction

            # 3. Fallback: infer from class name + method name
            if layer is None or direction is None:
                inferred_layer = _infer_layer(class_name)
                inferred_direction = _infer_direction(member.name)
                layer = layer or inferred_layer
                direction = direction or inferred_direction
                source = "inferred"

            if layer and direction:
                target_fns = _extract_target_functions(member)
                items.append(
                    TestItem(
                        name=f"{class_name}::{member.name}",
                        layer=layer,
                        direction=direction,
                        source=source,
                        class_name=class_name,
                        lineno=member.lineno,
                        target_functions=target_fns,
                    )
                )

    # ── Standalone test functions (top-level, not inside classes) ────────────
    for node in tree.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if not node.name.startswith("test_"):
            continue

        # Only collect standalone functions with explicit markers — without a
        # class name, fallback layer inference is not possible.
        layer = None
        direction = None

        for decorator in node.decorator_list:
            result = _extract_marker(decorator)
            if result:
                layer, direction = result
                break

        if layer and direction:
            target_fns = _extract_target_functions(node)
            items.append(
                TestItem(
                    name=node.name,
                    layer=layer,
                    direction=direction,
                    source="marker",
                    class_name="<module>",
                    lineno=node.lineno,
                    target_functions=target_fns,
                )
            )

    return items


# ── Public API ───────────────────────────────────────────────────────────────


def analyze_coverage(
    test_path: str | Path,
    profile: LanguageProfile | None = None,
) -> CoverageMatrix:
    """Analyze a test file and return its Layer x Direction coverage matrix.

    Args:
        test_path: Path to a test file.
        profile: Optional LanguageProfile. If None, uses PythonProfile
            (delegates to ``_parse_test_file`` for backward compatibility).

    Returns:
        CoverageMatrix with all test items classified.
    """
    path = Path(test_path)
    try:
        source = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError(
            f"Cannot read {path} as UTF-8: {exc}. "
            "Ensure the file is valid UTF-8 or use analyze_coverage_string() with pre-decoded source."
        ) from exc
    return analyze_coverage_string(source, filename=str(path), profile=profile)


def analyze_coverage_string(
    source: str,
    filename: str = "<string>",
    profile: LanguageProfile | None = None,
) -> CoverageMatrix:
    """Analyze test source code from a string (for testing).

    Args:
        source: Test source code as a string.
        filename: Filename for error messages.
        profile: Optional LanguageProfile. If None, uses the built-in
            Python parser (``_parse_test_file``) for backward compatibility.

    Raises:
        ValueError: If *source* has syntax errors (wrapped from SyntaxError).
    """
    if source.startswith("\ufeff"):
        source = source.lstrip("\ufeff")

    if profile is not None:
        items = profile.parse_coverage(source, filename=filename)
        return CoverageMatrix(items=items)

    # Backward-compatible path: use the built-in Python AST parser
    try:
        items = _parse_test_file(source, filename=filename)
    except SyntaxError as exc:
        raise ValueError(f"Source has syntax errors: {exc}") from exc
    return CoverageMatrix(items=items)