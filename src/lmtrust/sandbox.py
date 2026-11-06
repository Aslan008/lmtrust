"""sandbox.py — Safe pytest runner for Runtime Healing.

Runs generated test files through pytest in a subprocess, captures
the output, and parses it to distinguish **ERROR** entries (broken
test setup — needs healing) from **FAILED** entries (blind spot
found — that is the goal, leave them alone).

The distinction matters:

* ``ERROR`` — the test could not even run: collection error, missing
  fixture, ``ImportError``, wrong mock setup.  The test itself is
  broken and must be fixed.
* ``FAILED`` — the test ran but an assertion failed or an unexpected
  exception was raised.  This means the blind spot was triggered,
  which is exactly what we want.  Do NOT heal these.
"""

from __future__ import annotations

import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional


# ─── Data Structures ───────────────────────────────────────────────────────────


@dataclass
class PytestError:
    """A single ERROR entry from pytest output."""

    test_name: str
    error_type: str
    error_message: str
    traceback: str = ""

    def __str__(self) -> str:
        return f"{self.test_name}: {self.error_type}: {self.error_message}"


@dataclass
class PytestResult:
    """Parsed result of a pytest run."""

    exit_code: int
    output: str
    errors: list[PytestError] = field(default_factory=list)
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


# ─── Pytest Runner ─────────────────────────────────────────────────────────────


def run_pytest_sandbox(
    file_path: str | Path,
    runner: Optional[Callable[..., subprocess.CompletedProcess]] = None,
    extra_args: list[str] | None = None,
    timeout: int = 60,
) -> PytestResult:
    """Run pytest on a file in a subprocess sandbox.

    Parameters
    ----------
    file_path
        Path to the test file to run.
    runner
        Optional callable to use instead of ``subprocess.run``.
        Must accept ``(cmd_list, capture_output, text, timeout)`` and
        return a ``subprocess.CompletedProcess``-like object with
        ``.returncode``, ``.stdout``, ``.stderr`` attributes.
        Used for unit testing.
    extra_args
        Additional pytest CLI arguments.
    timeout
        Subprocess timeout in seconds.

    Returns
    -------
    PytestResult
        Parsed result with errors, failed/passed counts.
    """
    file_str = str(file_path)
    target_name = Path(file_path).name
    py_files_opt = f"{target_name} test_*.py" if target_name.endswith(".py") and not target_name.startswith("test_") else "test_*.py"
    cmd = [
        sys.executable, "-m", "pytest",
        file_str,
        "-q", "--tb=short", "--disable-warnings",
        "-o", f"python_files={py_files_opt}",
    ]
    if extra_args:
        cmd.extend(extra_args)

    if runner is None:
        runner = subprocess.run

    try:
        result = runner(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        stdout_raw = exc.stdout or ""
        stderr_raw = exc.stderr or ""
        stdout_str = stdout_raw if isinstance(stdout_raw, str) else stdout_raw.decode("utf-8", errors="replace")
        stderr_str = stderr_raw if isinstance(stderr_raw, str) else stderr_raw.decode("utf-8", errors="replace")
        output = stdout_str + stderr_str
        err = PytestError(
            test_name="<timeout>",
            error_type="TimeoutExpired",
            error_message=f"pytest execution timed out after {timeout} seconds",
            traceback=str(exc),
        )
        return PytestResult(
            exit_code=124,
            output=output,
            errors=[err],
            failed_count=0,
            passed_count=0,
            error_count=1,
        )

    output = (result.stdout or "") + (result.stderr or "")
    parsed = parse_pytest_output(output)
    parsed.exit_code = result.returncode
    return parsed


# ─── Output Parser ─────────────────────────────────────────────────────────────


# Summary line patterns:
#   "5 passed in 0.12s"
#   "1 failed, 4 errors in 0.12s"
#   "1 failed, 4 passed, 2 errors in 0.12s"
# Order-independent summary patterns (each searched separately):
_RE_PASSED = re.compile(r'(\d+)\s+passed')
_RE_FAILED = re.compile(r'(\d+)\s+failed')
_RE_ERRORS = re.compile(r'(\d+)\s+errors?')

# Short summary error lines:
#   "ERROR tests/test_foo.py::test_bar - fixture 'mock_obj' not found"
#   "ERROR tests/test_foo.py::TestClass::test_baz - ImportError: No module named 'foo'"
_RE_ERROR_LINE = re.compile(
    r'^ERROR\s+(.+?)::(.+?)\s+-\s+(.+)$',
    re.MULTILINE,
)

# ERROR section headers:
#   "ERROR at setup of test_foo"
#   "ERROR at collection of tests/test_bar"
_RE_ERROR_SECTION = re.compile(
    r'ERROR at (?:setup|collection) of (.+?)(?:\s+_?|\s*\n)',
    re.MULTILINE,
)


def parse_pytest_output(output: str) -> PytestResult:
    """Parse pytest output to extract ERROR entries and counts.

    Distinguishes:
    - **ERROR**: test setup/collection failure (needs healing)
    - **FAILED**: assertion failure or unexpected exception (blind spot
      found — OK, do not heal)

    Raises:
        TypeError: If *output* is ``None``.
    """
    if output is None:
        raise TypeError('output must be a string, got None')
    errors: list[PytestError] = []
    failed_count = 0
    passed_count = 0
    error_count = 0

    # ── Parse summary line (order-independent) ───────────────────────────
    passed_match = _RE_PASSED.search(output)
    if passed_match:
        passed_count = int(passed_match.group(1))

    failed_match = _RE_FAILED.search(output)
    if failed_match:
        failed_count = int(failed_match.group(1))

    error_match = _RE_ERRORS.search(output)
    if error_match:
        error_count = int(error_match.group(1))

    # ── Parse ERROR entries from short summary ────────────────────────────
    for match in _RE_ERROR_LINE.finditer(output):
        test_name = match.group(2)
        error_detail = match.group(3)

        # Try to extract error type from the detail
        type_match = re.match(r'(\w+(?:Error|Exception)):', error_detail)
        error_type = type_match.group(1) if type_match else "Unknown"

        errors.append(PytestError(
            test_name=test_name,
            error_type=error_type,
            error_message=error_detail,
        ))

    # ── Fallback: parse ERROR section headers ────────────────────────────
    # Always try this if no errors were found via short summary lines,
    # even when error_count == 0 (no summary line in output).
    if not errors:
        for match in _RE_ERROR_SECTION.finditer(output):
            errors.append(PytestError(
                test_name=match.group(1).strip(),
                error_type="Unknown",
                error_message="See traceback in pytest output",
            ))
            error_count = max(error_count, len(errors))

    # If we still don't have errors but error_count > 0, create placeholder
    if not errors and error_count > 0:
        errors.append(PytestError(
            test_name="<unknown>",
            error_type="Unknown",
            error_message=f"{error_count} error(s) detected — see pytest output",
        ))

    return PytestResult(
        exit_code=0,  # Set by caller (run_pytest_sandbox)
        output=output,
        errors=errors,
        failed_count=failed_count,
        passed_count=passed_count,
        error_count=error_count if error_count else len(errors),
    )


# ─── Formatting ───────────────────────────────────────────────────────────────


def format_errors_for_prompt(
    errors: list[PytestError],
    max_errors: int = 10,
) -> str:
    """Format error entries into a string suitable for an LLM retry prompt.

    Parameters
    ----------
    errors
        List of :class:`PytestError` entries.
    max_errors
        Maximum number of errors to include (to avoid prompt overflow).
    """
    if not errors:
        return "No runtime errors found."

    lines = [f"Found {len(errors)} runtime error(s):\n"]
    for i, err in enumerate(errors[:max_errors], 1):
        lines.append(f"{i}. Test: {err.test_name}")
        lines.append(f"   Error: {err.error_type}: {err.error_message}")
        if err.traceback:
            # Include last 5 lines of traceback for context
            tb_lines = err.traceback.strip().splitlines()[-5:]
            lines.append("   Traceback (last 5 lines):")
            for tb_line in tb_lines:
                lines.append(f"     {tb_line}")
        lines.append("")

    if len(errors) > max_errors:
        lines.append(f"... and {len(errors) - max_errors} more error(s)")

    return "\n".join(lines)
