"""expectations.py — give the generator a source of expected behaviour.

The measured bottleneck is not the shape of the generated test. After the prompt
was rewritten to demand an oracle, the model did start writing assertions — and
still guessed the expected outcome wrong, leaving 16 of 29 tests failing on the
*correct* code (see ``benchmarks/README.md``). One test in 29 actually revealed a
defect.

A better instruction cannot fix that: the model has no way to know what the code
is supposed to do. The project, however, does — its docstrings state contracts,
and its passing tests encode intended behaviour in executable form. This module
collects that material so the generator asserts what the project already says
instead of inventing an expectation.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
from pathlib import Path

from lmtrust._source import strip_bom

# Enough material to be useful, small enough not to crowd out the source code.
DEFAULT_CHAR_LIMIT = 6000


@dataclass
class Expectations:
    """Material from a project that states what its code is supposed to do."""

    signatures: list[str] = field(default_factory=list)
    docstrings: list[str] = field(default_factory=list)
    existing_tests: list[tuple[str, str]] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)

    @property
    def is_empty(self) -> bool:
        return not (self.docstrings or self.existing_tests)

    @property
    def has_tests(self) -> bool:
        """Tests outrank docstrings: they are executed, so they do not drift."""
        return bool(self.existing_tests)

    def to_prompt_block(self, char_limit: int = DEFAULT_CHAR_LIMIT) -> str:
        """Render the material as a prompt section, or ``""`` when there is none."""
        if self.is_empty:
            return ""

        budget = char_limit
        parts: list[str] = [
            "## What this code is supposed to do",
            "",
            "The project states the expected behaviour below. Where it does, "
            "assert THAT — it outranks your own guess, and asserting your guess "
            "is what produced tests that fail on correct code.",
            "",
        ]

        if self.docstrings:
            parts.append("### Docstrings (the stated contract)")
            parts.append("```python")
            for entry in self.docstrings:
                if budget <= 0:
                    break
                chunk = entry[:budget]
                budget -= len(chunk)
                parts.append(chunk)
            parts.append("```")
            parts.append("")

        if self.existing_tests:
            parts.append(
                "### Existing tests for these functions\n"
                "These already pass against the current code, so they encode the "
                "intended behaviour. Match their expectations."
            )
            parts.append("```python")
            for _name, source in self.existing_tests:
                if budget <= 0:
                    break
                chunk = source[:budget]
                budget -= len(chunk)
                parts.append(chunk)
            parts.append("```")
            parts.append("")

        return "\n".join(parts).strip()

    def to_dict(self) -> dict:
        return {
            "signatures": self.signatures,
            "docstrings": self.docstrings,
            "existing_tests": [name for name, _ in self.existing_tests],
            "sources": self.sources,
        }


def _signature(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    """Render a compact signature with annotations, without the body."""
    def render(arg: ast.arg) -> str:
        text = arg.arg
        if arg.annotation is not None:
            try:
                text = f"{text}: {ast.unparse(arg.annotation)}"
            except Exception:
                # Cosmetic only: if the annotation cannot be unparsed we keep the
                # bare parameter name rather than dropping the signature.
                pass
        return text

    # Every parameter, in source order. Visiting only `args.args` produced
    # `def f(y)` for `def f(x, /, y, *, z=1)`, so the model was asked to write calls
    # for a signature the function does not have.
    args: list[str] = []
    for arg in node.args.posonlyargs:
        args.append(render(arg))
    if node.args.posonlyargs:
        args.append("/")
    for arg in node.args.args:
        args.append(render(arg))
    if node.args.vararg is not None:
        args.append(f"*{render(node.args.vararg)}")
    elif node.args.kwonlyargs:
        args.append("*")
    for arg, default in zip(node.args.kwonlyargs, node.args.kw_defaults, strict=True):
        text = render(arg)
        if default is not None:
            try:
                text = f"{text}={ast.unparse(default)}"
            except Exception:
                text = f"{text}=..."
        args.append(text)
    if node.args.kwarg is not None:
        args.append(f"**{render(node.args.kwarg)}")
    returns = ""
    if node.returns is not None:
        try:
            returns = f" -> {ast.unparse(node.returns)}"
        except Exception:
            returns = ""
    return f"def {node.name}({', '.join(args)}){returns}"


def _names_in(node: ast.AST) -> set[str]:
    return {sub.id for sub in ast.walk(node) if isinstance(sub, ast.Name)}


def _parse(source: str, filename: str) -> ast.Module | None:
    try:
        return ast.parse(strip_bom(source), filename=filename)
    except (SyntaxError, ValueError, RecursionError):
        return None


def collect_expectations(
    source_code: str,
    test_sources: dict[str, str] | None = None,
    filename: str = "<source>",
    max_tests: int = 12,
) -> Expectations:
    """Collect stated expectations for the functions in *source_code*.

    Args:
        source_code: The module under test.
        test_sources: ``{path: text}`` of the project's existing tests.
        filename: Used for parse errors only.
        max_tests: Cap on how many existing tests are carried into the prompt.
    """
    expectations = Expectations()
    tree = _parse(source_code, filename)
    if tree is None:
        return expectations

    expectations.sources.append(filename)

    module_doc = ast.get_docstring(tree)
    if module_doc:
        expectations.docstrings.append(f'"""Module: {module_doc.strip()}"""')

    function_names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            function_names.add(node.name)
            signature = _signature(node)
            expectations.signatures.append(signature)
            doc = ast.get_docstring(node)
            if doc:
                body = "\n".join(f"    {line}" for line in doc.strip().splitlines())
                expectations.docstrings.append(
                    f'{signature}:\n    """\n{body}\n    """'
                )
        elif isinstance(node, ast.ClassDef):
            function_names.add(node.name)
            doc = ast.get_docstring(node)
            if doc:
                expectations.docstrings.append(
                    f'class {node.name}:\n    """{doc.strip()}"""'
                )

    if not test_sources:
        return expectations

    for path, text in test_sources.items():
        test_tree = _parse(text, path)
        if test_tree is None:
            continue
        for node in ast.walk(test_tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if not node.name.startswith("test"):
                continue
            if not (_names_in(node) & function_names):
                continue
            segment = ast.get_source_segment(text, node)
            if segment:
                expectations.existing_tests.append((node.name, segment))
                expectations.sources.append(path)
            if len(expectations.existing_tests) >= max_tests:
                return expectations

    return expectations


def expectations_from_paths(
    source_code: str,
    paths: list[str | Path] | None,
    filename: str = "<source>",
) -> Expectations:
    """Read existing tests from *paths* (files or directories) and collect from them."""
    test_sources: dict[str, str] = {}
    for raw in paths or []:
        path = Path(raw)
        candidates = (
            [path]
            if path.is_file()
            else sorted(p for p in path.rglob("*.py") if "__pycache__" not in p.parts)
        )
        for candidate in candidates:
            if candidate.name.startswith("test") or "test" in candidate.parts:
                try:
                    test_sources[str(candidate)] = candidate.read_text(encoding="utf-8-sig")
                except (OSError, UnicodeDecodeError):
                    continue
    return collect_expectations(source_code, test_sources, filename=filename)
