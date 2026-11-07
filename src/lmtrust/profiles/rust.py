"""profiles/rust.py — RustProfile, the Rust language backend.

Uses the ``lmtrust-rust`` syn-based Rust tool for source code analysis
(function extraction, syntax validation, coverage parsing, marker extraction,
layer detection). The tool is called via subprocess with source passed on
stdin and JSON returned on stdout.

Test execution uses ``cargo test`` and mutation testing uses ``cargo-mutants``,
both via subprocess.

The Rust marker syntax uses attributes:
    #[lmtrust(layer = "L0", direction = "D1")]

Test framework: cargo test (``#[test]``, ``#[tokio::test]``).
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
    """Return the command prefix for invoking the lmtrust-rust tool.

    Resolution order:
    1. Global binary in PATH: ``lmtrust-rust``
    2. Pre-built binary in target/release or target/debug
    3. Dev mode: ``cargo run --manifest-path <path>/Cargo.toml --release --``
    """
    global _tool_cmd
    if _tool_cmd is not None:
        return _tool_cmd

    # 1. Check if installed globally in PATH
    which_path = shutil.which("lmtrust-rust")
    if which_path:
        _tool_cmd = [which_path]
        return _tool_cmd

    # 2. Check for pre-built binary
    project_dir = Path(__file__).resolve().parent.parent.parent.parent / "lmtrust-rust"
    for build_type in ("release", "debug"):
        for name in ("lmtrust-rust.exe", "lmtrust-rust"):
            bin_path = project_dir / "target" / build_type / name
            if bin_path.exists():
                _tool_cmd = [str(bin_path)]
                return _tool_cmd

    # 3. Fall back to cargo run (dev mode)
    cargo_toml = project_dir / "Cargo.toml"
    _tool_cmd = ["cargo", "run", "--manifest-path", str(cargo_toml), "--release", "--"]
    return _tool_cmd


# ─── RustProfile ──────────────────────────────────────────────────────────────


class RustProfile:
    """LanguageProfile implementation for Rust (cargo test + cargo-mutants + syn).

    Source code analysis is delegated to the ``lmtrust-rust`` tool
    (syn-based). Test execution and mutation testing use subprocess calls
    to ``cargo test`` and ``cargo mutants`` respectively.
    """

    language: str = "rust"
    file_extension: str = ".rs"
    test_file_pattern: str = "*_test.rs"
    test_framework: str = "cargo test"
    mutation_tool: str = "cargo-mutants"

    # ── Tool invocation ──────────────────────────────────────────────────────

    def _call_tool(
        self,
        command: str,
        source: str,
        extra_args: list[str] | None = None,
    ) -> Any:
        """Call lmtrust-rust tool, pass source via stdin, parse JSON output.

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
                f"lmtrust-rust {command} failed (exit {result.returncode}): "
                f"{result.stderr.strip()}"
            )

        return json.loads(result.stdout)

    # ── Coverage parsing ─────────────────────────────────────────────────────

    def parse_coverage(self, test_source: str, filename: str = "<unknown>"):
        """Parse a Rust test file and extract TestItem list."""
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
        """Run cargo test on a file in a subprocess sandbox.

        Expects test_file to be within a Rust project directory containing Cargo.toml.
        """
        test_path = Path(test_file)
        # Find the project directory (containing Cargo.toml)
        project_dir = test_path.parent
        while project_dir != project_dir.parent:
            if (project_dir / "Cargo.toml").exists():
                break
            project_dir = project_dir.parent

        if not (project_dir / "Cargo.toml").exists():
            return TestRunResult(
                exit_code=-1,
                output="No Cargo.toml found in parent directories",
                errors=[TestError(
                    test_name="<setup>",
                    error_type="FileNotFoundError",
                    error_message=f"No Cargo.toml found for {test_file}",
                )],
                error_count=1,
            )

        try:
            proc = subprocess.run(
                ["cargo", "test", "--", "--nocapture"],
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
                    error_message=f"cargo test timed out after {timeout}s",
                )],
                error_count=1,
            )
        except FileNotFoundError:
            return TestRunResult(
                exit_code=-1,
                output="cargo not found",
                errors=[TestError(
                    test_name="<setup>",
                    error_type="FileNotFoundError",
                    error_message="cargo CLI not found. Install Rust toolchain via rustup.",
                )],
                error_count=1,
            )

        return self._parse_cargo_test_output(output, exit_code)

    def _parse_cargo_test_output(self, output: str, exit_code: int) -> TestRunResult:
        """Parse cargo test console output into TestRunResult."""
        errors: list[TestError] = []
        passed = 0
        failed = 0
        error_count = 0

        # Look for summary lines like:
        # test result: FAILED. 3 passed; 2 failed; 0 ignored; 0 measured; 0 filtered out
        for match in re.finditer(
            r'test result:\s*(?:ok|FAILED)\.\s*(\d+)\s*passed;\s*(\d+)\s*failed',
            output,
            re.IGNORECASE,
        ):
            passed += int(match.group(1))
            failed += int(match.group(2))

        # Look for individual test results: "test test_name ... FAILED" / "test test_name ... ok"
        for line in output.split("\n"):
            line_clean = line.strip()
            fail_match = re.match(r'test\s+(\S+)\s+\.\.\.\s+FAILED', line_clean)
            if fail_match:
                name = fail_match.group(1)
                error_count += 1
                errors.append(TestError(
                    test_name=name,
                    error_type="PanicOrAssertionFailed",
                    error_message=line_clean,
                ))

        # If summary wasn't matched (e.g. compile error or direct output), check for compilation errors
        if passed == 0 and failed == 0:
            if "error[" in output or "error: could not compile" in output:
                error_count += 1
                errors.append(TestError(
                    test_name="<compilation>",
                    error_type="CompileError",
                    error_message="Rust compilation failed. See output details.",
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
        """Run cargo-mutants mutation testing on a Rust project.

        Returns a VerifyResult-compatible object with kill_score, killed,
        survived, survived_ids.
        """
        from lmtrust.verify import VerifyResult

        source_path = Path(source)
        # Find the project directory containing Cargo.toml
        project_dir = source_path.parent
        while project_dir != project_dir.parent:
            if (project_dir / "Cargo.toml").exists():
                break
            project_dir = project_dir.parent

        if not (project_dir / "Cargo.toml").exists():
            return VerifyResult(
                kill_score=0.0,
                killed=0,
                survived=0,
                survived_ids=[],
                raw_output="No Cargo.toml found in parent directories",
            )

        try:
            proc = subprocess.run(
                ["cargo", "mutants", "--json"],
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
                raw_output="cargo-mutants timed out after 300s",
            )
        except FileNotFoundError:
            return VerifyResult(
                kill_score=0.0,
                killed=0,
                survived=0,
                survived_ids=[],
                raw_output=(
                    "cargo or cargo-mutants not found. "
                    "Install cargo-mutants: cargo install cargo-mutants"
                ),
            )

        # Parse cargo-mutants output
        killed = 0
        survived = 0
        survived_ids: list[str] = []

        # Check for JSON output lines
        for line in output.split("\n"):
            line_clean = line.strip()
            if not line_clean.startswith("{") or not line_clean.endswith("}"):
                continue
            try:
                data = json.loads(line_clean)
                status = data.get("scenario", {}).get("result") or data.get("status")
                if status in ("Caught", "Killed"):
                    killed += 1
                elif status in ("Missed", "Survived"):
                    survived += 1
                    if "id" in data:
                        survived_ids.append(str(data["id"]))
            except (json.JSONDecodeError, AttributeError):
                # Not a JSON progress line; the text fallback below handles it.
                pass

        # Fallback text parsing if JSON wasn't present
        if killed == 0 and survived == 0:
            caught_match = re.search(r'(\d+)\s*caught|(\d+)\s*killed', output, re.IGNORECASE)
            missed_match = re.search(r'(\d+)\s*missed|(\d+)\s*survived', output, re.IGNORECASE)
            if caught_match:
                killed = int(caught_match.group(1) or caught_match.group(2) or 0)
            if missed_match:
                survived = int(missed_match.group(1) or missed_match.group(2) or 0)

        total = killed + survived
        kill_score = killed / total if total > 0 else 0.0

        return VerifyResult(
            kill_score=kill_score,
            killed=killed,
            survived=survived,
            survived_ids=survived_ids,
            raw_output=output,
        )

    # ── Code analysis (syn-backed) ───────────────────────────────────────────

    def validate_syntax(self, code: str) -> bool:
        """Check if code string has valid Rust syntax (via syn parser)."""
        if not code or not code.strip():
            return False
        result = self._call_tool("validate-syntax", code)
        return result["valid"]

    def count_test_functions(self, code: str) -> int:
        """Count test functions (#[test], #[tokio::test], test_*, should_*) in generated code."""
        if code is None:
            raise TypeError("code must be a string")
        result = self._call_tool("count-tests", code)
        return result["count"]

    def extract_markers(self, code: str) -> list[tuple[str, str]]:
        """Extract (layer, direction) pairs from #[lmtrust(...)] attributes."""
        data = self._call_tool("extract-markers", code)
        return [(m["layer"], m["direction"]) for m in data]

    def check_undefined_names(self, code: str) -> list[str]:
        """Heuristic check for potentially undefined names in Rust code.

        Returns empty list — rustc catches undefined names during compilation.
        """
        return []

    # ── Source analysis (syn-backed) ─────────────────────────────────────────

    def extract_functions(
        self, source: str, filename: str = "<unknown>"
    ) -> list[FunctionInfo]:
        """Extract function and method signatures from Rust source via syn."""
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
        """Heuristically detect which test layers are relevant for Rust source.

        - Structs with fields or mutable methods -> L5, L4b
        - File I/O patterns (std::fs, File::open) -> L6, L4b
        - Functions present -> L2, L3, L4
        - Concurrency (async, threads, Mutex) -> D6
        - L0 and L1 always included.
        """
        data = self._call_tool("auto-detect-layers", source)
        return list(data)

    def all_function_names(self, source: str) -> list[str]:
        """Return all function/method names in Rust source.

        Methods inside structs/traits are qualified as ``TypeName::method_name``.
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
        """System prompt for LLM test generation (Rust / cargo test specific)."""
        return """\
You are a blind spot test generator for the LMTrust framework.

Your job: given Rust source code and a list of uncovered blind spots
(implicit assumptions the code makes), generate **real Rust test functions**
that would CATCH a violation of each assumption.

THE ONE RULE THAT MATTERS: every test must be an ORACLE, never a probe.
  - An oracle asserts the RESULT the code is supposed to produce when the
    assumption is violated. It passes on correct code and fails on code that
    breaks the promise, which is what makes it able to find a bug.
  - A probe only calls the function with a violating input and lets whatever
    happens fail the test. It fails on correct code too, so it cannot tell a
    working guard from a bug.

Rules:
1. Every test must contain at least one assert!/assert_eq!/assert_ne! check, or
   a should_panic test naming the expected failure.
2. NEVER write a test that only calls the function and relies on it panicking —
   a bare call with no assertion is a probe.
3. Assert what the code SHOULD do, judged from the assumption and the documented
   intent, not what it happens to do right now.
4. #[should_panic] is allowed only when rejecting the input is correct, and must
   state the expected message or error type — never an accidental panic from the
   implementation.
5. Each test method must have a #[lmtrust(layer = "...", direction = "...")]
   attribute matching the blind spot's suggested layer and direction.
6. Each test method must have a #[test] (or #[tokio::test]) attribute.
7. Use descriptive test names: test_<assumption_type>_<what_violates>.
8. Include necessary use declarations (e.g. `use super::*;`).
9. Group tests in `#[cfg(test)] mod tests { ... }`.
10. Output ONLY Rust code — no markdown fences, no explanations.

Example output:

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    #[lmtrust(layer = "L4", direction = "D1")]
    fn test_range_zero_divisor_returns_documented_fallback() {
        // Assumption: divisor != 0 (division by crit_multiplier)
        // Violation: a zero divisor yields the documented 1.0 multiplier
        assert_eq!(Calculator::calculate_damage(100, 0), 100);
    }

    #[test]
    #[lmtrust(layer = "L4", direction = "D1")]
    #[should_panic(expected = "divisor must be non-zero")]
    fn test_range_zero_divisor_is_rejected() {
        // Assumption: divisor != 0 (division by crit_multiplier)
        // Violation: crit_multiplier = 0 must be rejected, not produce inf
        let _ = Calculator::calculate_damage(100, 0);
    }
}
"""

    def generation_prompt_suffix(self, module_import: str) -> str:
        """Extra prompt text appended to the generation request."""
        if not module_import:
            return ""
        return (
            "\n## Required import\n\n"
            "Use this exact use declaration to access the source module:\n"
            "```rust\n"
            f"{module_import}\n"
            "```\n"
            "Do NOT guess the module path — use the one above.\n"
        )

    def test_template(
        self,
        functions: list[FunctionInfo],
        layers: list[str],
        module_name: str,
    ) -> str:
        """Generate a Rust test skeleton with placeholder comments."""
        lines: list[str] = [
            "#[cfg(test)]",
            "mod tests {",
            "    use super::*;",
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
            layer_title = layer_names.get(layer, "TestBlindSpots")
            for func in functions:
                test_name = f"test_{func.name}_{layer.lower()}"
                lines.extend([
                    f"    // Layer: {layer} — {layer_title}",
                    "    #[test]",
                    f'    #[lmtrust(layer = "{layer}", direction = "D10")]',
                    f"    fn {test_name}() {{",
                    "        // Arrange",
                    "        // Act",
                    "        // Assert",
                    "    }",
                    "",
                ])

        lines.append("}")
        return "\n".join(lines)

    def derive_import(self, source_path: str | Path) -> str:
        """Derive the Rust use declaration for a source file.

        ``src/calculator.rs``         → ``use crate::calculator::*;``
        ``src/math/calculator.rs``    → ``use crate::math::calculator::*;``
        ``calculator.rs`` (no dir)    → ``use calculator::*;``
        """
        p = Path(source_path)
        parts = p.parts

        skip_dirs = {"src", "source", "sources", "test", "tests"}
        meaningful = [
            part.replace(".rs", "")
            for part in parts
            if part.lower() not in skip_dirs and not part.endswith(":")
        ]

        if meaningful:
            path_str = "::".join(meaningful)
            return f"use crate::{path_str}::*;"
        return f"use {p.stem}::*;"

    def runtime_heal_prompt(
        self,
        test_output: str,
        errors: list[TestError],
        previous_code: str,
        original_prompt: str,
    ) -> str:
        """Build a retry prompt for runtime healing (Rust / cargo test specific)."""
        error_summary = self.format_errors_for_healing(errors)
        snippet = previous_code[:2000] if previous_code else "(empty)"
        return (
            f"Your previous test code has RUNTIME or COMPILATION errors when executed:\n\n"
            f"{error_summary}\n\n"
            f"Full cargo test output (truncated):\n"
            f"```\n{test_output[:3000]}\n```\n\n"
            f"The broken test code was:\n"
            f"```rust\n{snippet}\n```\n\n"
            f"Fix the compilation or runtime errors (wrong use declarations, missing "
            f"dependencies, type mismatches, borrow checker errors, etc.).\n"
            f"Do NOT change the test logic — only fix the infrastructure and types "
            f"so the tests can compile and run.\n"
            f"Output ONLY Rust code — no markdown fences, no explanations.\n\n"
            f"---\nOriginal request:\n{original_prompt}"
        )
