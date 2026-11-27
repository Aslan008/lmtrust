"""profiles/python.py — PythonProfile, the Python language backend.

Thin adapter that delegates to existing functions in coverage.py,
sandbox.py, verify.py, generate.py, scaffold.py, and diff.py.

No logic is duplicated — PythonProfile wraps the existing implementation
so core modules can call ``profile.method()`` instead of calling
``ast`` / ``pytest`` / ``mutmut`` directly.
"""

from __future__ import annotations

import ast
from pathlib import Path

from lmtrust.profile import (
    FunctionInfo,
    TestError,
    TestRunResult,
)


class PythonProfile:
    """LanguageProfile implementation for Python (pytest + mutmut + ast)."""

    language: str = "python"
    file_extension: str = ".py"
    test_file_pattern: str = "test_*.py"
    test_framework: str = "pytest"
    mutation_tool: str = "mutmut"

    # ── Coverage parsing ──────────────────────────────────────────────────

    def parse_coverage(self, test_source: str, filename: str = "<unknown>"):
        """Parse a Python test file and extract TestItem list."""
        from lmtrust.coverage import _parse_test_file
        return _parse_test_file(test_source, filename=filename)

    # ── Test execution ────────────────────────────────────────────────────

    def run_tests(
        self, test_file: str | Path, timeout: int = 60
    ) -> TestRunResult:
        """Run pytest on a file in a subprocess sandbox."""
        from lmtrust.sandbox import run_pytest_sandbox
        return run_pytest_sandbox(test_file, timeout=timeout)

    def format_errors_for_healing(self, errors: list[TestError]) -> str:
        """Format error entries into a prompt for LLM runtime healing."""
        from lmtrust.sandbox import format_errors_for_prompt
        return format_errors_for_prompt(errors)

    # ── Mutation testing ──────────────────────────────────────────────────

    def run_mutations(
        self,
        source: str | Path,
        tests_dir: str | Path = "tests/",
        kill_threshold: float = 0.5,
    ):
        """Run mutmut on a module and return VerifyResult."""
        from lmtrust.verify import run_mutmut
        return run_mutmut(
            str(source),
            tests_dir=str(tests_dir),
            kill_threshold=kill_threshold,
        )

    # ── Code analysis ─────────────────────────────────────────────────────

    def validate_syntax(self, code: str) -> bool:
        """Check if code string is valid Python syntax."""
        try:
            ast.parse(code)
            return True
        except SyntaxError:
            return False

    def count_test_functions(self, code: str) -> int:
        """Count ``def test_*`` functions in generated code."""
        from lmtrust.generate import _count_test_functions
        return _count_test_functions(code)

    def extract_markers(self, code: str) -> list[tuple[str, str]]:
        """Extract (layer, direction) pairs from @pytest.mark.lmtrust markers."""
        from lmtrust.generate import _extract_markers
        return _extract_markers(code)

    def check_undefined_names(self, code: str) -> list[str]:
        """Heuristic check for potentially undefined names in Python code."""
        from lmtrust.generate import _check_undefined_names
        return _check_undefined_names(code)

    # ── Source analysis ───────────────────────────────────────────────────

    def extract_functions(
        self, source: str, filename: str = "<unknown>"
    ) -> list[FunctionInfo]:
        """Extract function and method signatures from Python source."""
        from lmtrust.scaffold import extract_functions
        return extract_functions(source, filename=filename)

    def auto_detect_layers(self, source: str) -> list[str]:
        """Auto-detect appropriate layers using AST heuristics."""
        from lmtrust.scaffold import auto_detect_layers
        return auto_detect_layers(source)

    def all_function_names(self, source: str) -> list[str]:
        """Return all top-level and method function names in Python source.

        Methods inside classes are qualified as ``ClassName.method_name``.
        """
        from lmtrust.diff import _collect_function_names
        try:
            tree = ast.parse(source)
        except SyntaxError:
            return []
        return _collect_function_names(tree.body)

    def functions_containing_lines(
        self, source: str, line_numbers: list[int]
    ) -> list[str]:
        """Find which functions/methods contain the given line numbers."""
        try:
            tree = ast.parse(source)
        except SyntaxError:
            return []

        line_set = set(line_numbers)
        found: set[str] = set()

        def _walk(body, parent_name=None):
            for node in body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    name = f"{parent_name}.{node.name}" if parent_name else node.name
                    start = node.lineno
                    end = getattr(node, "end_lineno", start)
                    if any(start <= ln <= end for ln in line_set):
                        found.add(name)
                    _walk(node.body, name)
                elif isinstance(node, ast.ClassDef):
                    qualified = f"{parent_name}.{node.name}" if parent_name else node.name
                    _walk(node.body, qualified)

        _walk(tree.body)
        return sorted(found)

    # ── Generation ────────────────────────────────────────────────────────

    def system_prompt(self) -> str:
        """System prompt for LLM test generation (Python/pytest specific)."""
        from lmtrust.generate import _SYSTEM_PROMPT
        return _SYSTEM_PROMPT

    def generation_prompt_suffix(self, module_import: str) -> str:
        """Extra prompt text appended to the generation request."""
        if not module_import:
            return ""
        return (
            "\n## Required import\n\n"
            "Use this exact import to access the source module:\n"
            "```python\n"
            f"{module_import}\n"
            "```\n"
            "Do NOT guess the import path — use the one above.\n"
        )

    def test_template(
        self,
        functions: list[FunctionInfo],
        layers: list[str],
        module_name: str,
    ) -> str:
        """Generate a Python test skeleton with placeholder comments."""
        from lmtrust.scaffold import _generate_skeleton
        return _generate_skeleton(functions, layers, module_name)

    def derive_import(self, source_path: str | Path) -> str:
        """Derive the Python import statement for a source file.

        ``src/lmtrust/coverage.py`` → ``from lmtrust.coverage import *``
        ``src/foo.py``             → ``from foo import *``
        ``foo.py`` (no src/)       → ``import foo``
        """
        p = Path(source_path)
        parts = p.parts
        if "src" in parts:
            idx = parts.index("src")
            module_parts = parts[idx + 1:]
        else:
            return f"import {p.stem}"
        module_dotted = ".".join(
            part.replace(".py", "") for part in module_parts
        )
        return f"from {module_dotted} import *"

    def runtime_heal_prompt(
        self,
        test_output: str,
        errors: list[TestError],
        previous_code: str,
        original_prompt: str,
    ) -> str:
        """Build a retry prompt for runtime healing (Python/pytest specific)."""
        from lmtrust.generate import _build_runtime_retry_prompt
        return _build_runtime_retry_prompt(
            test_output, errors, previous_code, original_prompt
        )