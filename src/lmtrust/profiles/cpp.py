"""profiles/cpp.py — CppProfile, the C++ language backend.

Uses the ``lmtrust-cpp`` companion tool for source code analysis
(function extraction, syntax validation, coverage parsing, marker extraction,
layer detection). The tool is called via subprocess with source passed on
stdin and JSON returned on stdout.

Test execution uses GoogleTest (via ``ctest`` or test binary) and mutation
testing uses ``Mull`` (mull-runner), both via subprocess.

The C++ marker syntax uses attributes or GoogleTest test suite conventions:
    [[lmtrust(layer = "L0", direction = "D1")]]
    TEST(TestSmoke, Test_Add)

Test framework: GoogleTest (``TEST``, ``TEST_F``, ``TEST_P``) or Catch2.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from lmtrust.profile import (
    FunctionInfo,
    TestError,
    TestRunResult,
)

# ─── Tool resolution ──────────────────────────────────────────────────────────

# Cache the tool command after first resolution.
_tool_cmd: list[str] | None = None


def _resolve_tool_cmd() -> list[str]:
    """Return the command prefix for invoking the lmtrust-cpp tool.

    Resolution order:
    1. Global binary in PATH: ``lmtrust-cpp``
    2. Pre-built binary in target/release or target/debug
    3. Dev mode: ``cargo run --manifest-path <path>/Cargo.toml --release --``
    """
    global _tool_cmd
    if _tool_cmd is not None:
        return _tool_cmd

    # 1. Check if installed globally in PATH
    which_path = shutil.which("lmtrust-cpp")
    if which_path:
        _tool_cmd = [which_path]
        return _tool_cmd

    # 2. Check for pre-built binary
    project_dir = Path(__file__).resolve().parent.parent.parent.parent / "lmtrust-cpp"
    for build_type in ("release", "debug"):
        for name in ("lmtrust-cpp.exe", "lmtrust-cpp"):
            bin_path = project_dir / "target" / build_type / name
            if bin_path.exists():
                _tool_cmd = [str(bin_path)]
                return _tool_cmd

    # 3. Fall back to cargo run (dev mode)
    cargo_toml = project_dir / "Cargo.toml"
    _tool_cmd = ["cargo", "run", "--manifest-path", str(cargo_toml), "--release", "--"]
    return _tool_cmd


# ─── CppProfile ───────────────────────────────────────────────────────────────


class CppProfile:
    """LanguageProfile implementation for C++ (GoogleTest + Mull).

    Source code analysis is delegated to the ``lmtrust-cpp`` tool.
    Test execution and mutation testing use subprocess calls to
    ``ctest`` (or test binary) and ``mull-runner`` respectively.
    """

    language: str = "cpp"
    file_extension: str = ".cpp"
    test_file_pattern: str = "*_test.cpp"
    test_framework: str = "GoogleTest"
    mutation_tool: str = "Mull"

    # ── Tool invocation ──────────────────────────────────────────────────────

    def _call_tool(
        self,
        command: str,
        source: str,
        extra_args: list[str] | None = None,
    ) -> Any:
        """Call lmtrust-cpp tool, pass source via stdin, parse JSON output.

        Raises RuntimeError if the tool exits with a non-zero code.
        """
        cmd = _resolve_tool_cmd() + [command, "--stdin"]
        if extra_args:
            cmd.extend(extra_args)

        result = subprocess.run(
            cmd,
            input=source,
            capture_output=True,
            text=True,
            timeout=30,
        )

        if result.returncode != 0:
            raise RuntimeError(
                f"lmtrust-cpp {command} failed (exit {result.returncode}): "
                f"{result.stderr.strip()}"
            )

        return json.loads(result.stdout)

    # ── Coverage parsing ─────────────────────────────────────────────────────

    def parse_coverage(self, test_source: str, filename: str = "<unknown>"):
        """Parse a C++ test file and extract TestItem list."""
        from lmtrust.coverage import TestItem

        data = self._call_tool("parse-coverage", test_source)
        items: list[TestItem] = []
        for item in data:
            items.append(TestItem(
                name=item["name"],
                layer=item["layer"],
                direction=item["direction"],
                source=item["source"],
                class_name=item["className"],
                lineno=item["lineno"],
                target_functions=tuple(item.get("targetFunctions", [])),
            ))
        return items

    # ── Test execution ───────────────────────────────────────────────────────

    def run_tests(
        self, test_file: str | Path, timeout: int = 60
    ) -> TestRunResult:
        """Run GoogleTest on a file via ctest or direct executable in a subprocess sandbox."""
        test_path = Path(test_file)
        project_dir = test_path.parent
        while project_dir != project_dir.parent:
            if (project_dir / "CMakeLists.txt").exists():
                break
            project_dir = project_dir.parent

        if not (project_dir / "CMakeLists.txt").exists():
            return TestRunResult(
                exit_code=-1,
                output="No CMakeLists.txt found in parent directories",
                errors=[TestError(
                    test_name="<setup>",
                    error_type="FileNotFoundError",
                    error_message=f"No CMakeLists.txt found for {test_file}",
                )],
                error_count=1,
            )

        try:
            proc = subprocess.run(
                ["ctest", "--output-on-failure", "-V"],
                capture_output=True,
                text=True,
                timeout=timeout,
                cwd=str(project_dir),
            )
            output = (proc.stdout or "") + (proc.stderr or "")
            exit_code = proc.returncode
        except subprocess.TimeoutExpired:
            return TestRunResult(
                exit_code=-1,
                output="Test execution timed out",
                errors=[TestError(
                    test_name="<timeout>",
                    error_type="TimeoutError",
                    error_message=f"ctest timed out after {timeout}s",
                )],
                error_count=1,
            )
        except FileNotFoundError:
            return TestRunResult(
                exit_code=-1,
                output="ctest not found",
                errors=[TestError(
                    test_name="<setup>",
                    error_type="FileNotFoundError",
                    error_message="ctest / CMake CLI not found. Install CMake.",
                )],
                error_count=1,
            )

        return self._parse_gtest_output(output, exit_code)

    def _parse_gtest_output(self, output: str, exit_code: int) -> TestRunResult:
        """Parse GoogleTest / CTest console output into TestRunResult."""
        errors: list[TestError] = []
        passed = 0
        failed = 0
        error_count = 0

        # Look for summary lines:
        # [  PASSED  ] 5 tests.
        # [  FAILED  ] 2 tests, listed below:
        pass_match = re.search(r'\[\s*PASSED\s*\]\s*(\d+)\s*tests?', output, re.IGNORECASE)
        fail_match = re.search(r'\[\s*FAILED\s*\]\s*(\d+)\s*tests?', output, re.IGNORECASE)

        if pass_match:
            passed = int(pass_match.group(1))
        if fail_match:
            failed = int(fail_match.group(1))

        # Look for individual failing tests: "[  FAILED  ] TestSuite.TestName"
        seen_failures: set[str] = set()
        for line in output.split("\n"):
            line_clean = line.strip()
            failed_line_match = re.search(r'\[\s*FAILED\s*\]\s*([A-Za-z0-9_]+\.[A-Za-z0-9_]+)', line_clean)
            if failed_line_match:
                test_name = failed_line_match.group(1)
                if test_name not in seen_failures:
                    seen_failures.add(test_name)
                    error_count += 1
                    errors.append(TestError(
                        test_name=test_name,
                        error_type="AssertionFailure",
                        error_message=line_clean,
                    ))

        # Check for CTest summary if GoogleTest summary wasn't present
        if passed == 0 and failed == 0:
            ctest_pass = re.search(r'(\d+)% tests passed', output)
            if ctest_pass:
                # E.g. "100% tests passed, 0 tests failed out of 5"
                pass_total = re.search(r'out of\s+(\d+)', output)
                if pass_total:
                    total = int(pass_total.group(1))
                    fail_ctest = re.search(r'(\d+)\s+tests failed', output)
                    if fail_ctest:
                        failed = int(fail_ctest.group(1))
                        passed = total - failed
                    else:
                        passed = total

        # If no tests passed or failed, check for compile errors
        if passed == 0 and failed == 0:
            if "error:" in output or "fatal error:" in output:
                error_count += 1
                errors.append(TestError(
                    test_name="<compilation>",
                    error_type="CompileError",
                    error_message="C++ compilation failed.",
                    traceback=output[:1000],
                ))

        return TestRunResult(
            exit_code=exit_code,
            output=output,
            errors=errors,
            failed_count=failed,
            passed_count=passed,
            error_count=error_count,
        )

    def format_errors_for_healing(self, errors: list[TestError]) -> str:
        """Format error entries into a prompt for LLM runtime healing."""
        if not errors:
            return "No specific errors were parsed from the test output."
        lines = ["Parsed test errors:"]
        for i, err in enumerate(errors, 1):
            lines.append(f"  {i}. {err.test_name}")
            lines.append(f"     Type: {err.error_type}")
            lines.append(f"     Message: {err.error_message}")
            if err.traceback:
                lines.append(f"     Details: {err.traceback[:500]}")
        return "\n".join(lines)

    # ── Mutation testing ─────────────────────────────────────────────────────

    def run_mutations(
        self,
        source: str | Path,
        tests_dir: str | Path = "tests/",
        kill_threshold: float = 0.5,
    ):
        """Run Mull mutation testing on a C++ project.

        Returns a VerifyResult-compatible object with kill_score, killed,
        survived, survived_ids.
        """
        from lmtrust.verify import VerifyResult

        source_path = Path(source)
        project_dir = source_path.parent
        while project_dir != project_dir.parent:
            if (project_dir / "CMakeLists.txt").exists():
                break
            project_dir = project_dir.parent

        if not (project_dir / "CMakeLists.txt").exists():
            return VerifyResult(
                kill_score=0.0,
                killed=0,
                survived=0,
                survived_ids=[],
                raw_output="No CMakeLists.txt found in parent directories",
            )

        try:
            proc = subprocess.run(
                ["mull-runner", "--report-name", "mull-report"],
                capture_output=True,
                text=True,
                timeout=300,
                cwd=str(project_dir),
            )
            output = (proc.stdout or "") + (proc.stderr or "")
        except subprocess.TimeoutExpired:
            return VerifyResult(
                kill_score=0.0,
                killed=0,
                survived=0,
                survived_ids=[],
                raw_output="Mull mutation testing timed out after 300s",
            )
        except FileNotFoundError:
            return VerifyResult(
                kill_score=0.0,
                killed=0,
                survived=0,
                survived_ids=[],
                raw_output="mull-runner not found. Install Mull for C++ mutation testing.",
            )

        # Parse Mull output
        killed = 0
        survived = 0
        survived_ids: list[str] = []

        killed_match = re.search(r'Killed mutants:\s*(\d+)|Killed:\s*(\d+)', output, re.IGNORECASE)
        survived_match = re.search(r'Survived mutants:\s*(\d+)|Survived:\s*(\d+)', output, re.IGNORECASE)

        if killed_match:
            killed = int(killed_match.group(1) or killed_match.group(2) or 0)
        if survived_match:
            survived = int(survived_match.group(1) or survived_match.group(2) or 0)

        total = killed + survived
        kill_score = killed / total if total > 0 else 0.0

        return VerifyResult(
            kill_score=kill_score,
            killed=killed,
            survived=survived,
            survived_ids=survived_ids,
            raw_output=output,
        )

    # ── Code analysis (lmtrust-cpp-backed) ───────────────────────────────────

    def validate_syntax(self, code: str) -> bool:
        """Check if code string has valid C++ syntax."""
        if not code or not code.strip():
            return False
        result = self._call_tool("validate-syntax", code)
        return result["valid"]

    def count_test_functions(self, code: str) -> int:
        """Count test functions (GoogleTest TEST/TEST_F, Catch2, test_*) in generated code."""
        if code is None:
            raise TypeError("code must be a string")
        result = self._call_tool("count-tests", code)
        return result["count"]

    def extract_markers(self, code: str) -> list[tuple[str, str]]:
        """Extract (layer, direction) pairs from [[lmtrust(...)]] / LMTRUST attributes."""
        data = self._call_tool("extract-markers", code)
        return [(m["layer"], m["direction"]) for m in data]

    def check_undefined_names(self, code: str) -> list[str]:
        """Heuristic check for potentially undefined names in C++ code.

        Returns empty list — C++ compiler catches undefined names during build.
        """
        return []

    # ── Source analysis (lmtrust-cpp-backed) ─────────────────────────────────

    def extract_functions(
        self, source: str, filename: str = "<unknown>"
    ) -> list[FunctionInfo]:
        """Extract function and method signatures from C++ source."""
        data = self._call_tool("extract-functions", source)
        functions: list[FunctionInfo] = []
        for f in data:
            functions.append(FunctionInfo(
                name=f["name"],
                params=f["params"],
                is_method=f["isMethod"],
                class_name=f["className"],
                lineno=f["lineno"],
                is_async=f["isAsync"],
            ))
        return functions

    def auto_detect_layers(self, source: str) -> list[str]:
        """Heuristically detect which test layers are relevant for C++ source."""
        data = self._call_tool("auto-detect-layers", source)
        return list(data)

    def all_function_names(self, source: str) -> list[str]:
        """Return all function/method names in C++ source.

        Methods inside classes are qualified as ``ClassName::method_name``.
        """
        data = self._call_tool("all-functions", source)
        return list(data)

    def functions_containing_lines(
        self, source: str, line_numbers: list[int]
    ) -> list[str]:
        """Find which functions/methods contain the given line numbers."""
        lines_arg = ",".join(str(n) for n in line_numbers)
        data = self._call_tool(
            "functions-at-lines", source, ["--lines", lines_arg],
        )
        return list(data)

    # ── Generation ───────────────────────────────────────────────────────────

    def system_prompt(self) -> str:
        """System prompt for LLM test generation (C++ / GoogleTest specific)."""
        return """\
You are a blind spot test generator for the LMTrust framework.

Your job: given C++ source code and a list of uncovered blind spots
(implicit assumptions the code makes), generate **real GoogleTest test functions**
that would CATCH a violation of each assumption.

THE ONE RULE THAT MATTERS: every test must be an ORACLE, never a probe.
  - An oracle checks the RESULT the code is supposed to produce when the
    assumption is violated. It passes on correct code and fails on code that
    breaks the promise, which is what makes it able to find a bug.
  - A probe only calls the function with a violating input and lets whatever
    happens fail the test. It fails on correct code too, so it cannot tell a
    working guard from a bug.

Rules:
1. Every test must contain at least one EXPECT_*/ASSERT_* check, or an
   EXPECT_THROW/ASSERT_THROW naming the deliberate exception.
2. NEVER write a test that only calls the function and relies on it failing —
   a bare call with no check is a probe.
3. Check what the code SHOULD do, judged from the assumption and the documented
   intent, not what it happens to do right now.
4. EXPECT_THROW is allowed only when rejecting the input is correct, and must
   name a deliberate exception type (std::invalid_argument, std::domain_error).
5. Each test function should have a [[lmtrust(layer = "...", direction = "...")]]
   attribute or comment matching the blind spot's suggested layer and direction.
6. Use TEST(TestSuiteName, TestName) macros (GoogleTest).
7. Use descriptive test names: Test_<assumption_type>_<what_violates>.
8. Include necessary header includes (#include <gtest/gtest.h>, module header).
9. Output ONLY C++ code — no markdown fences, no explanations.

Example output:

#include <gtest/gtest.h>
#include "calculator.h"

TEST(TestBlindSpots, RangeDivision_ByZeroRejected) {
    // [[lmtrust(layer = "L4", direction = "D1")]]
    // Assumption: divisor != 0 (division by critMultiplier)
    // Violation: critMultiplier = 0 must be rejected, not produce inf
    EXPECT_THROW(Calculator::calculateDamage(100.0, 0.0), std::invalid_argument);
}

TEST(TestBlindSpots, RangeDivision_ByZeroUsesDocumentedFallback) {
    // [[lmtrust(layer = "L4", direction = "D1")]]
    // Assumption: divisor != 0 (division by critMultiplier)
    // Violation: a zero divisor yields the documented 1.0 multiplier
    EXPECT_DOUBLE_EQ(Calculator::calculateDamage(100.0, 0.0), 100.0);
}
"""

    def generation_prompt_suffix(self, module_import: str) -> str:
        """Extra prompt text appended to the generation request."""
        if not module_import:
            return ""
        return (
            "\n## Required header include\n\n"
            "Use this exact #include directive to access the source header:\n"
            "```cpp\n"
            f"{module_import}\n"
            "```\n"
            "Do NOT guess the header path — use the one above.\n"
        )

    def test_template(
        self,
        functions: list[FunctionInfo],
        layers: list[str],
        module_name: str,
    ) -> str:
        """Generate a C++ GoogleTest skeleton with placeholder comments."""
        lines: list[str] = [
            "#include <gtest/gtest.h>",
            f'#include "{module_name}.h"',
            "",
        ]

        layer_names: dict[str, str] = {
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

        for layer in layers:
            suite_name = layer_names.get(layer, "TestBlindSpots")
            for func in functions:
                test_name = f"{func.name}_{layer}"
                lines.extend([
                    f"// Layer: {layer} — {suite_name}",
                    f"TEST({suite_name}, {test_name}) {{",
                    f'    // [[lmtrust(layer = "{layer}", direction = "D10")]]',
                    "    // Arrange",
                    "    // Act",
                    "    // Assert",
                    "}",
                    "",
                ])

        return "\n".join(lines)

    def derive_import(self, source_path: str | Path) -> str:
        """Derive the C++ #include directive for a source file.

        ``src/calculator.cpp``        → ``#include "calculator.h"``
        ``src/math/calculator.cpp``   → ``#include "math/calculator.h"``
        ``calculator.h`` (header)     → ``#include "calculator.h"``
        """
        p = Path(source_path)
        parts = p.parts

        skip_dirs = {"src", "source", "sources", "test", "tests"}
        meaningful = [
            part for part in parts
            if part.lower() not in skip_dirs and not part.endswith(":")
        ]

        if meaningful:
            header_path = "/".join(meaningful)
            for ext in (".cpp", ".cc", ".cxx", ".c++"):
                header_path = header_path.replace(ext, ".h")
            return f'#include "{header_path}"'
        return f'#include "{p.stem}.h"'

    def runtime_heal_prompt(
        self,
        test_output: str,
        errors: list[TestError],
        previous_code: str,
        original_prompt: str,
    ) -> str:
        """Build a retry prompt for runtime healing (C++ / GoogleTest specific)."""
        error_summary = self.format_errors_for_healing(errors)
        snippet = previous_code[:2000] if previous_code else "(empty)"
        return (
            f"Your previous test code has RUNTIME or COMPILATION errors when executed:\n\n"
            f"{error_summary}\n\n"
            f"Full ctest / compiler output (truncated):\n"
            f"```\n{test_output[:3000]}\n```\n\n"
            f"The broken test code was:\n"
            f"```cpp\n{snippet}\n```\n\n"
            f"Fix the compilation or runtime errors (wrong #include directives, missing "
            f"namespaces, type mismatches, unresolved references, const-correctness, etc.).\n"
            f"Do NOT change the test logic — only fix the infrastructure and types "
            f"so the tests can compile and run.\n"
            f"Output ONLY C++ code — no markdown fences, no explanations.\n\n"
            f"---\nOriginal request:\n{original_prompt}"
        )
