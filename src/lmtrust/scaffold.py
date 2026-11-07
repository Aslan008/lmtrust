"""scaffold.py — test skeleton generator.

Parses a Python source file via AST, extracts function/class signatures,
and generates a test skeleton from templates.

Layer selection:
  1. Explicit --layers parameter (primary, reliable)
  2. AST heuristics (fallback, with warning) — detects:
     - Classes with self.* assignments -> L5, L4b
     - open()/pathlib calls -> L6, L4b
     - Pure functions -> L2, L3, L4
  L0 and L1 are always included.

The generated skeleton contains placeholder comments, NOT real assertions.
Writing assertions is the job of an LLM via SKILL.md.
"""

from __future__ import annotations

import ast
import sys
from dataclasses import dataclass, field
from pathlib import Path

# FunctionInfo lives in lmtrust.profile: a second copy here would make
# ScaffoldResult.functions a different type depending on whether the caller
# passed a language profile.
from lmtrust.profile import FunctionInfo, LanguageProfile

# ── Constants ────────────────────────────────────────────────────────────────

ALL_LAYERS = ["L0", "L1", "L2", "L3", "L4", "L4b", "L5", "L6", "L7", "L8", "L9"]

# Template directory is relative to the project root
_TEMPLATE_DIR = Path(__file__).resolve().parent.parent.parent / "templates"

# Class names per layer (matches SKILL.md template file)
_LAYER_CLASS_NAMES: dict[str, str] = {
    "L0": "TestSmoke",
    "L1": "TestContract",
    "L2": "TestEdgeCases",
    "L3": "TestProperties",
    "L4": "TestAdversarial",
    "L4b": "TestFallback",
    "L5": "TestState",
    "L6": "TestIntegration",
    "L7": "TestCompositional",
    "L8": "TestTemporal",
    "L9": "TestNegativeSpace",
}

_LAYER_FILE_NAMES: dict[str, str] = {
    "L0": "l0_smoke.py",
    "L1": "l1_contract.py",
    "L2": "l2_boundary.py",
    "L3": "l3_property.py",
    "L4": "l4_adversarial.py",
    "L4b": "l4b_fallback.py",
    "L5": "l5_state.py",
    "L6": "l6_integration.py",
    "L7": "l7_compositional.py",
    "L8": "l8_temporal.py",
    "L9": "l9_negative_space.py",
}


# ── Data classes ─────────────────────────────────────────────────────────────


@dataclass
class ScaffoldResult:
    """Result of a scaffold run."""

    source_file: str
    functions: list[FunctionInfo] = field(default_factory=list)
    layers: list[str] = field(default_factory=list)
    layers_source: str = "explicit"  # "explicit" or "auto"
    output_file: str = ""
    output_content: str = ""


# ── AST extraction ───────────────────────────────────────────────────────────


def extract_functions(source: str, filename: str = "<unknown>") -> list[FunctionInfo]:
    """Extract function and method signatures from Python source."""
    try:
        tree = ast.parse(source, filename=filename)
    except SyntaxError as exc:
        raise ValueError(f"Source has syntax errors: {exc}") from exc
    functions: list[FunctionInfo] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            for member in node.body:
                if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    params = _extract_params(member)
                    functions.append(
                        FunctionInfo(
                            name=member.name,
                            params=params,
                            is_method=True,
                            class_name=node.name,
                            lineno=member.lineno,
                            is_async=isinstance(member, ast.AsyncFunctionDef),
                        )
                    )
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            # Top-level function (skip if already captured as method)
            if not any(f.name == node.name and f.lineno == node.lineno for f in functions):
                params = _extract_params(node)
                functions.append(
                    FunctionInfo(
                        name=node.name,
                        params=params,
                        is_method=False,
                        lineno=node.lineno,
                        is_async=isinstance(node, ast.AsyncFunctionDef),
                    )
                )

    return functions


def _extract_params(func: ast.FunctionDef | ast.AsyncFunctionDef) -> list[str]:
    """Extract parameter names from a function, excluding self/cls.

    Includes ``*args`` and ``**kwargs`` when present so the generated
    test skeleton knows about variadic parameters.
    """
    params = []
    args = func.args
    all_args = args.posonlyargs + args.args
    for arg in all_args:
        if arg.arg in ("self", "cls"):
            continue
        params.append(arg.arg)
    if args.vararg is not None:
        params.append(f"*{args.vararg.arg}")
    if args.kwarg is not None:
        params.append(f"**{args.kwarg.arg}")
    return params


# ── Layer detection ──────────────────────────────────────────────────────────


def _detect_stateful_classes(tree: ast.Module) -> bool:
    """Check if any class assigns to self.* attributes (stateful)."""
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            for member in node.body:
                if isinstance(member, ast.FunctionDef):
                    for stmt in ast.walk(member):
                        if isinstance(stmt, ast.Assign):
                            for target in stmt.targets:
                                if (
                                    isinstance(target, ast.Attribute)
                                    and isinstance(target.value, ast.Name)
                                    and target.value.id == "self"
                                ):
                                    return True
                        elif isinstance(stmt, (ast.AnnAssign, ast.AugAssign)):
                            target = stmt.target
                            if (
                                isinstance(target, ast.Attribute)
                                and isinstance(target.value, ast.Name)
                                and target.value.id == "self"
                            ):
                                return True
    return False


def _detect_file_io(tree: ast.Module) -> bool:
    """Check if source contains file I/O patterns (open, pathlib, etc.)."""
    for node in ast.walk(tree):
        # open(...) call
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id == "open":
                return True
        # os.open / Path.open calls
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr == "open":
                return True
        # pathlib.Path(...).read_text / write_text etc.
        if isinstance(node, ast.Attribute):
            if node.attr in ("read_text", "write_text", "read_bytes", "write_bytes"):
                return True
    return False


def _detect_pure_functions(tree: ast.Module) -> bool:
    """Check if there are top-level functions (pure function candidates)."""
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            return True
    return False


def auto_detect_layers(source: str) -> list[str]:
    """Auto-detect appropriate layers using AST heuristics.

    This is a FALLBACK. The caller should prefer explicit --layers.
    """
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        raise ValueError(f"Source has syntax errors: {exc}") from exc
    layers = ["L0", "L1"]  # always include smoke + contract

    has_state = _detect_stateful_classes(tree)
    has_io = _detect_file_io(tree)
    has_pure = _detect_pure_functions(tree)

    if has_state:
        layers.extend(["L5", "L4b"])
    if has_io:
        layers.extend(["L6"])
    if has_pure:
        layers.extend(["L2", "L3", "L4"])

    # Always include negative space
    layers.append("L9")

    # Deduplicate preserving order
    seen: set[str] = set()
    unique: list[str] = []
    for layer in layers:
        if layer not in seen:
            seen.add(layer)
            unique.append(layer)

    return unique


# ── Skeleton generation ──────────────────────────────────────────────────────


def _load_template(layer: str) -> str:
    """Load a template file for the given layer."""
    filename = _LAYER_FILE_NAMES.get(layer)
    if not filename:
        return ""
    template_path = _TEMPLATE_DIR / filename
    if not template_path.exists():
        raise FileNotFoundError(f"Template not found for layer {layer}: {template_path}")
    return template_path.read_text(encoding="utf-8-sig")


def _generate_skeleton(
    functions: list[FunctionInfo],
    layers: list[str],
    module_name: str,
) -> str:
    """Generate a test skeleton with placeholder comments.

    The skeleton has the structure of the templates but with placeholder
    comments instead of real assertions. The LLM fills in the assertions.
    """
    lines: list[str] = [
        f"# test_{module_name}.py — LMTrust test skeleton",
        "# Generated by lmtrust scaffold",
        f"# Layers: {', '.join(layers)}",
        f"# Functions: {', '.join(f.name for f in functions)}",
        "",
        "import pytest",
        "",
    ]

    # Add hypothesis import if L3 is included
    if "L3" in layers:
        lines.append("from hypothesis import given, strategies as st")
        lines.append("")

    # Generate one class per layer
    for layer in layers:
        class_name = _LAYER_CLASS_NAMES.get(layer, f"Test{layer}")
        lines.append(f"# ── {layer}: {class_name} ────────────────────────────────────────")
        lines.append(f"class {class_name}:")
        lines.append(f'    """{layer}: TODO — fill in via SKILL.md methodology."""')
        lines.append("")

        # Generate one placeholder test per function
        for func in functions:
            func_ref = func.name
            if func.is_method:
                func_ref = f"{func.class_name}.{func.name}"

            param_str = ", ".join(func.params) if func.params else ""

            lines.append(f"    def test_{func.name}_{layer.lower().replace('b', '_b')}_placeholder(self):")
            lines.append(f"        # TODO: {layer} test for {func_ref}({param_str})")
            lines.append(f"        # Review SKILL.md -> {layer} for what to test")
            lines.append("        # Write assertions that CAN fail (avoid AP4)")
            lines.append(f"        # result = {func_ref}({param_str})")
            lines.append("        # assert result == <expected>")
            lines.append("        pass")
            lines.append("")

        # Add lmtrust marker example for the class
        lines.append("    # Tip: mark tests explicitly for coverage tracking:")
        lines.append(f'    # @pytest.mark.lmtrust(layer="{layer}", direction="D1")')
        lines.append("")

    return "\n".join(lines)


# ── Public API ───────────────────────────────────────────────────────────────


def scaffold_tests(
    file_path: str | Path,
    output_dir: str | Path = "tests/",
    layers: str | None = None,
    profile: LanguageProfile | None = None,
) -> ScaffoldResult:
    """Generate a test skeleton from a source file.

    Args:
        file_path: Path to the source file.
        output_dir: Directory to write the test file.
        layers: Comma-separated layers (e.g. "L0,L1,L4,L9").
                If None, auto-detect via heuristics (with warning).
        profile: Optional LanguageProfile. If None, uses built-in Python
            AST functions for backward compatibility.

    Returns:
        ScaffoldResult with metadata and generated content.
    """
    path = Path(file_path)
    if not path.exists():
        raise FileNotFoundError(f"Source file not found: {path}")
    source = path.read_text(encoding="utf-8-sig")
    module_name = path.stem

    # Extract functions — via profile or built-in
    if profile is not None:
        functions = profile.extract_functions(source, filename=str(path))
    else:
        functions = extract_functions(source, filename=str(path))

    # Determine layers
    if layers:
        selected_layers = [l.strip() for l in layers.split(",") if l.strip()]
        layers_source = "explicit"
    else:
        if profile is not None:
            selected_layers = profile.auto_detect_layers(source)
        else:
            selected_layers = auto_detect_layers(source)
        layers_source = "auto"
        print(
            f"\u26a0\ufe0f  Auto-detected layers: {', '.join(selected_layers)} "
            f"(based on heuristics).",
            file=sys.stderr,
        )
        print("   Override with --layers if incorrect.", file=sys.stderr)

    # Generate skeleton — via profile or built-in
    if profile is not None:
        content = profile.test_template(functions, selected_layers, module_name)
    else:
        content = _generate_skeleton(functions, selected_layers, module_name)

    # Write output
    output_path = Path(output_dir)
    try:
        output_path.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ValueError(f"output_dir exists but is not a directory: {output_dir}") from exc

    # Use profile's file extension for the output filename
    if profile is not None:
        ext = profile.file_extension
    else:
        ext = ".py"
    test_file = output_path / f"test_{module_name}{ext}"
    test_file.write_text(content, encoding="utf-8")

    return ScaffoldResult(
        source_file=str(path),
        functions=functions,
        layers=selected_layers,
        layers_source=layers_source,
        output_file=str(test_file),
        output_content=content,
    )
