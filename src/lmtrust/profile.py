"""profile.py — LanguageProfile protocol and language-agnostic data structures.

The LanguageProfile protocol defines the contract between lmtrust-core
(analyze, map, report, generate, scaffold, verify, diff) and a language
backend (Python, C#, Rust, ...).

Core modules call ``profile.method()`` instead of using ``ast`` / ``pytest``
/ ``mutmut`` directly.  Each language backend implements the protocol.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol, runtime_checkable


# ─── Language-agnostic data structures ────────────────────────────────────────


@dataclass
class TestError:
    """A single error entry from any test runner."""

    __test__ = False

    test_name: str
    error_type: str
    error_message: str
    traceback: str = ""

    def __str__(self) -> str:
        return f"{self.test_name}: {self.error_type}: {self.error_message}"


@dataclass
class TestRunResult:
    """Parsed result of running a test file in any language.

    Field names match the former ``PytestResult`` for backward compatibility.
    """

    __test__ = False

    exit_code: int
    output: str
    errors: list[TestError] = field(default_factory=list)
    failed_count: int = 0
    passed_count: int = 0
    error_count: int = 0

    @property
    def has_errors(self) -> bool:
        """True if there are ERROR entries (broken test setup)."""
        return self.error_count > 0

    @property
    def is_clean(self) -> bool:
        """True if no ERROR entries (FAILED is OK — blind spots found)."""
        return not self.has_errors

    def summary(self) -> str:
        parts = []
        if self.passed_count:
            parts.append(f"{self.passed_count} passed")
        if self.failed_count:
            parts.append(f"{self.failed_count} failed")
        if self.error_count:
            parts.append(f"{self.error_count} errors")
        return ", ".join(parts) or "no results"


@dataclass
class FunctionInfo:
    """Extracted function/method signature from source code."""

    name: str
    params: list[str]
    is_method: bool = False
    class_name: str = ""
    lineno: int = 0
    is_async: bool = False


# ─── Protocol ─────────────────────────────────────────────────────────────────


@runtime_checkable
class LanguageProfile(Protocol):
    """Contract between lmtrust-core and a language backend.

    Every method that currently uses Python-specific tooling (``ast``,
    ``pytest``, ``mutmut``) is abstracted here.  The core modules call
    these methods instead of calling the tooling directly.
    """

    # ── Identity ──────────────────────────────────────────────────────────
    language: str           # "python", "csharp"
    file_extension: str     # ".py", ".cs"
    test_file_pattern: str  # "test_*.py", "*Tests.cs"
    test_framework: str     # "pytest", "xUnit"
    mutation_tool: str      # "mutmut", "Stryker.NET"

    # ── Coverage parsing ──────────────────────────────────────────────────
    def parse_coverage(
        self, test_source: str, filename: str = "<unknown>"
    ) -> list:
        """Parse a test file and return a list of ``TestItem`` objects.

        Each test method is classified by Layer x Direction:
        1. Explicit marker (e.g. ``@pytest.mark.lmtrust(...)`` or
           ``[Lmtrust(Layer=..., Direction=...)]``) — source="marker"
        2. Fallback: class name -> layer, method name -> direction
           — source="inferred"
        """

    # ── Test execution ────────────────────────────────────────────────────
    def run_tests(
        self, test_file: str | Path, timeout: int = 60
    ) -> TestRunResult:
        """Run a test file in a subprocess sandbox and return parsed results.

        FAILED entries are OK (blind spots found).  ERROR entries
        (broken setup, imports) are returned for runtime healing.
        """

    def format_errors_for_healing(self, errors: list[TestError]) -> str:
        """Format error entries into a prompt for LLM runtime healing."""

    # ── Mutation testing ──────────────────────────────────────────────────
    def run_mutations(
        self,
        source: str | Path,
        tests_dir: str | Path = "tests/",
        kill_threshold: float = 0.5,
    ) -> object:
        """Run mutation testing on source and return a ``VerifyResult``.

        Returns an object with ``kill_score``, ``killed``, ``survived``,
        ``survived_ids`` fields (see ``lmtrust.verify.VerifyResult``).
        """

    # ── Code analysis (for generated test validation) ─────────────────────
    def validate_syntax(self, code: str) -> bool:
        """Check if a code string has valid syntax for this language."""

    def count_test_functions(self, code: str) -> int:
        """Count test functions/methods in generated code."""

    def extract_markers(self, code: str) -> list[tuple[str, str]]:
        """Extract ``(layer, direction)`` pairs from test code markers."""

    def check_undefined_names(self, code: str) -> list[str]:
        """Heuristic check for potentially undefined names in code.

        Returns a list of warning messages.  Advisory only — false
        positives are common.
        """

    # ── Source analysis ───────────────────────────────────────────────────
    def extract_functions(
        self, source: str, filename: str = "<unknown>"
    ) -> list[FunctionInfo]:
        """Extract all functions/methods from source code."""

    def auto_detect_layers(self, source: str) -> list[str]:
        """Heuristically detect which test layers are relevant for source."""

    def all_function_names(self, source: str) -> list[str]:
        """Return all function/method names in source (for diff analysis).

        Methods inside classes are qualified as ``ClassName.method_name``.
        """

    def functions_containing_lines(
        self, source: str, line_numbers: list[int]
    ) -> list[str]:
        """Find which functions/methods contain the given line numbers."""

    # ── Generation ────────────────────────────────────────────────────────
    def system_prompt(self) -> str:
        """System prompt for LLM test generation (language-specific parts).

        Includes: test framework name, marker syntax, example output,
        naming conventions for the target language.
        """

    def generation_prompt_suffix(self, module_import: str) -> str:
        """Extra prompt text appended to the generation request.

        Typically includes the exact import statement to use.
        """

    def test_template(
        self,
        functions: list[FunctionInfo],
        layers: list[str],
        module_name: str,
    ) -> str:
        """Generate a test skeleton template for this language."""

    def derive_import(self, source_path: str | Path) -> str:
        """Derive the import statement for a source file.

        Python: ``from lmtrust.coverage import analyze_coverage``
        C#:     ``using MyProject;``
        """

    def runtime_heal_prompt(
        self,
        test_output: str,
        errors: list[TestError],
        previous_code: str,
        original_prompt: str,
    ) -> str:
        """Build a retry prompt for runtime healing.

        Includes the test runner output, parsed errors, and the broken
        code — asks the LLM to fix infrastructure (imports, fixtures)
        without changing test logic.
        """