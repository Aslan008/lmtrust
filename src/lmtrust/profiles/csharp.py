"""profiles/csharp.py — CSharpProfile, the C# language backend.

Uses the ``lmtrust-csharp`` Roslyn-based dotnet tool for source code analysis
(function extraction, syntax validation, coverage parsing, marker extraction,
layer detection).  The tool is called via subprocess with source passed on
stdin and JSON returned on stdout.

Test execution uses ``dotnet test`` and mutation testing uses ``dotnet stryker``
(Stryker.NET), both via subprocess.

The C# marker syntax uses attributes:
    [Lmtrust(Layer = "L0", Direction = "D1")]

Test framework: xUnit (``[Fact]``, ``[Theory]``) or NUnit (``[Test]``).
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any

from lmtrust.profile import (
    FunctionInfo,
    TestError,
    TestRunResult,
)

# ─── Tool resolution ──────────────────────────────────────────────────────────

# Cache the tool command after first resolution (class-level, shared across instances).
_tool_cmd: list[str] | None = None


def _resolve_tool_cmd() -> list[str]:
    """Return the command prefix for invoking the lmtrust-csharp dotnet tool.

    Resolution order:
    1. Global dotnet tool: ``dotnet lmtrust-csharp``
    2. Pre-built DLL: ``dotnet <path>/lmtrust-csharp.dll``
    3. Dev mode: ``dotnet run --project <path> -c Release --``
    """
    global _tool_cmd
    if _tool_cmd is not None:
        return _tool_cmd

    # 1. Check if installed as a global dotnet tool
    try:
        result = subprocess.run(
            ["dotnet", "tool", "list", "-g"],
            capture_output=True, text=True, timeout=10,
        )
        if "lmtrust-csharp" in (result.stdout or ""):
            _tool_cmd = ["dotnet", "lmtrust-csharp"]
            return _tool_cmd
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
        # Probing for a tool: absence is the answer here, not an error.
        pass

    # 2. Check for pre-built DLL (fastest — no build check overhead)
    project_dir = Path(__file__).resolve().parent.parent.parent.parent / "lmtrust-csharp"
    for build_type in ("Release", "Debug", "release", "debug"):
        dll_path = project_dir / "bin" / build_type / "net8.0" / "lmtrust-csharp.dll"
        if dll_path.exists():
            _tool_cmd = ["dotnet", str(dll_path)]
            return _tool_cmd

    # 3. Fall back to dotnet run (dev mode — will trigger build if needed)
    _tool_cmd = ["dotnet", "run", "--project", str(project_dir), "-c", "Release", "--"]
    return _tool_cmd


# ─── CSharpProfile ────────────────────────────────────────────────────────────


class CSharpProfile:
    """LanguageProfile implementation for C# (xUnit + Stryker.NET + Roslyn).

    Source code analysis is delegated to the ``lmtrust-csharp`` dotnet tool
    (Roslyn-based).  Test execution and mutation testing use subprocess calls
    to ``dotnet test`` and ``dotnet stryker`` respectively.
    """

    language: str = "csharp"
    file_extension: str = ".cs"
    test_file_pattern: str = "*Tests.cs"
    test_framework: str = "xUnit"
    mutation_tool: str = "Stryker.NET"

    # ── Tool invocation ──────────────────────────────────────────────────────

    def _call_tool(
        self,
        command: str,
        source: str,
        extra_args: list[str] | None = None,
    ) -> Any:
        """Call lmtrust-csharp tool, pass source via stdin, parse JSON output.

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
                f"lmtrust-csharp {command} failed (exit {result.returncode}): "
                f"{result.stderr.strip()}"
            )

        return json.loads(result.stdout)

    # ── Coverage parsing ─────────────────────────────────────────────────────

    def parse_coverage(self, test_source: str, filename: str = "<unknown>"):
        """Parse a C# test file and extract TestItem list."""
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
        """Run dotnet test on a file in a subprocess sandbox.

        Expects test_file to be within a .NET project directory.
        Runs ``dotnet test`` on the project containing the test file.
        """
        test_path = Path(test_file)
        # Find the project directory (containing .csproj)
        project_dir = test_path.parent
        while project_dir != project_dir.parent:
            if any(project_dir.glob("*.csproj")):
                break
            project_dir = project_dir.parent

        try:
            proc = subprocess.run(
                ["dotnet", "test", "--no-build", "--logger", "console",
                 str(test_path)],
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
                    error_message=f"dotnet test timed out after {timeout}s",
                )],
                error_count=1,
            )
        except FileNotFoundError:
            return TestRunResult(
                exit_code=-1,
                output="dotnet not found",
                errors=[TestError(
                    test_name="<setup>",
                    error_type="FileNotFoundError",
                    error_message="dotnet CLI not found. Install .NET SDK.",
                )],
                error_count=1,
            )

        return self._parse_dotnet_test_output(output, exit_code)

    def _parse_dotnet_test_output(self, output: str, exit_code: int) -> TestRunResult:
        """Parse dotnet test console output into TestRunResult."""
        errors: list[TestError] = []
        passed = 0
        failed = 0
        error_count = 0

        # dotnet test prints the counts with colons and in the opposite order:
        #   "Passed!  - Failed:     0, Passed:     5, Skipped:     0, Total: 5"
        # The older "5 passed, 2 failed" form is still accepted as a fallback.
        # Matching only the latter meant every real dotnet run was reported as
        # "0 passed, 0 failed" — indistinguishable from "no tests were found".
        summary_match = re.search(
            r'Failed:\s*(\d+)\s*,\s*Passed:\s*(\d+)', output, re.IGNORECASE
        )
        if summary_match:
            failed = int(summary_match.group(1))
            passed = int(summary_match.group(2))
        else:
            legacy_match = re.search(
                r'(?:Passed!|Failed!)\s*.*?(\d+)\s*passed.*?(\d+)\s*failed',
                output, re.IGNORECASE,
            )
            if legacy_match:
                passed = int(legacy_match.group(1))
                failed = int(legacy_match.group(2))

        # Parse individual test failures
        for line in output.split("\n"):
            line = line.strip()
            fail_match = re.match(
                r'(?:Failed|Error)\s+(?P<name>\S+)', line, re.IGNORECASE,
            )
            if fail_match:
                error_count += 1
                errors.append(TestError(
                    test_name=fail_match.group("name"),
                    error_type="AssertFailed",
                    error_message=line,
                ))

        # If no summary found, try counting from individual lines
        if passed == 0 and failed == 0:
            for line in output.split("\n"):
                if re.match(r'Passed\s+\S+', line.strip(), re.IGNORECASE):
                    passed += 1
                elif re.match(r'Failed\s+\S+', line.strip(), re.IGNORECASE):
                    failed += 1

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
        """Run Stryker.NET mutation testing on a C# project.

        Returns a VerifyResult-compatible object with kill_score, killed,
        survived, survived_ids.
        """
        from lmtrust.verify import VerifyResult

        source_path = Path(source)
        # Find the project file
        project_dir = source_path.parent
        csproj = None
        while project_dir != project_dir.parent:
            csprojs = list(project_dir.glob("*.csproj"))
            if csprojs:
                csproj = csprojs[0]
                break
            project_dir = project_dir.parent

        if csproj is None:
            return VerifyResult(
                kill_score=0.0,
                killed=0,
                survived=0,
                survived_ids=[],
                raw_output="No .csproj file found",
            )

        try:
            proc = subprocess.run(
                ["dotnet", "stryker", "--project", csproj.name],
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
                raw_output="Stryker.NET timed out after 300s",
            )
        except FileNotFoundError:
            return VerifyResult(
                kill_score=0.0,
                killed=0,
                survived=0,
                survived_ids=[],
                raw_output="dotnet or stryker not found. Install Stryker.NET: dotnet tool install -g dotnet-stryker",
            )

        # Parse Stryker.NET output
        killed = 0
        survived = 0
        survived_ids: list[str] = []

        killed_match = re.search(r'Killed:\s*(\d+)', output, re.IGNORECASE)
        survived_match = re.search(r'Survived:\s*(\d+)', output, re.IGNORECASE)

        if killed_match:
            killed = int(killed_match.group(1))
        if survived_match:
            survived = int(survived_match.group(1))

        total = killed + survived
        kill_score = killed / total if total > 0 else 0.0

        return VerifyResult(
            kill_score=kill_score,
            killed=killed,
            survived=survived,
            survived_ids=survived_ids,
            raw_output=output,
        )

    # ── Code analysis (Roslyn-backed) ────────────────────────────────────────

    def validate_syntax(self, code: str) -> bool:
        """Check if code string has valid C# syntax (via Roslyn parser)."""
        if not code or not code.strip():
            return False
        result = self._call_tool("validate-syntax", code)
        return result["valid"]

    def count_test_functions(self, code: str) -> int:
        """Count test methods ([Fact]/[Theory]/[Test]) in generated code.

        Also counts methods named ``Test_*`` or ``Should_*`` even without
        a test attribute (naming convention fallback).
        """
        if code is None:
            raise TypeError("code must be a string")
        result = self._call_tool("count-tests", code)
        return result["count"]

    def extract_markers(self, code: str) -> list[tuple[str, str]]:
        """Extract (layer, direction) pairs from [Lmtrust(...)] attributes."""
        data = self._call_tool("extract-markers", code)
        return [(m["layer"], m["direction"]) for m in data]

    def check_undefined_names(self, code: str) -> list[str]:
        """Heuristic check for potentially undefined names in C# code.

        Returns empty list — the C# compiler catches undefined names during
        ``dotnet build``.  This is advisory only.
        """
        return []

    # ── Source analysis (Roslyn-backed) ──────────────────────────────────────

    def extract_functions(
        self, source: str, filename: str = "<unknown>"
    ) -> list[FunctionInfo]:
        """Extract method signatures from C# source via Roslyn."""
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
        """Heuristically detect which test layers are relevant for C# source.

        - Classes with fields/properties (stateful) -> L5, L4b
        - File I/O patterns (File.Read, StreamReader) -> L6, L4b
        - Pure methods -> L2, L3, L4
        - L0 and L1 always included.
        """
        data = self._call_tool("auto-detect-layers", source)
        return list(data)

    def all_function_names(self, source: str) -> list[str]:
        """Return all method names in C# source.

        Methods inside classes are qualified as ``ClassName.method_name``.
        """
        data = self._call_tool("all-functions", source)
        return list(data)

    def functions_containing_lines(
        self, source: str, line_numbers: list[int]
    ) -> list[str]:
        """Find which methods contain the given line numbers."""
        lines_arg = ",".join(str(n) for n in line_numbers)
        data = self._call_tool(
            "functions-at-lines", source, ["--lines", lines_arg],
        )
        return list(data)

    # ── Generation ───────────────────────────────────────────────────────────

    def system_prompt(self) -> str:
        """System prompt for LLM test generation (C#/xUnit specific)."""
        return """\
You are a blind spot test generator for the LMTrust framework.

Your job: given C# source code and a list of uncovered blind spots
(implicit assumptions the code makes), generate **real xUnit test methods**
that would CATCH a violation of each assumption.

THE ONE RULE THAT MATTERS: every test must be an ORACLE, never a probe.
  - An oracle asserts the RESULT the code is supposed to produce when the
    assumption is violated. It passes on correct code and fails on code that
    breaks the promise, which is what makes it able to find a bug.
  - A probe only calls the method with a violating input and lets whatever
    happens fail the test. It fails on correct code too, so it cannot tell a
    working guard from a bug.

Rules:
1. Every test must contain at least one Assert.* call, or an
   Assert.Throws<...> naming the deliberate exception.
2. NEVER write a test that only calls the method and relies on it throwing —
   a bare call with no assertion is a probe.
3. Assert what the code SHOULD do, judged from the assumption and the documented
   intent, not what it happens to do right now.
4. Assert.Throws is allowed only when rejecting the input is correct, and must
   name a deliberate exception type (ArgumentOutOfRangeException,
   ArgumentException), never an accidental NullReferenceException.
5. Each test method must have a [Lmtrust(Layer="...", Direction="...")]
   attribute matching the blind spot's suggested layer and direction.
6. Each test method must have a [Fact] attribute (xUnit).
7. Use descriptive test names: Test_<assumption_type>_<what_violates>.
8. Include necessary using directives (Xunit, the source namespace, etc.).
9. Group tests in a class named TestBlindSpots.
10. Output ONLY C# code — no markdown fences, no explanations.

Example output:

using Xunit;
using MyProject;

public class TestBlindSpots
{
    [Fact]
    [Lmtrust(Layer = "L4", Direction = "D1")]
    public void Test_RangeDivision_ByZeroRejected()
    {
        // Assumption: divisor != 0 (division by critMultiplier)
        // Violation: critMultiplier = 0 must be rejected, not produce infinity
        Assert.Throws<ArgumentOutOfRangeException>(
            () => Calculator.CalculateDamage(baseDamage: 100, critMultiplier: 0));
    }

    [Fact]
    [Lmtrust(Layer = "L4", Direction = "D1")]
    public void Test_RangeDivision_ByZeroUsesDocumentedFallback()
    {
        // Assumption: divisor != 0 (division by critMultiplier)
        // Violation: a zero divisor yields the documented 1.0 multiplier
        Assert.Equal(100, Calculator.CalculateDamage(baseDamage: 100, critMultiplier: 0));
    }
}
"""

    def generation_prompt_suffix(self, module_import: str) -> str:
        """Extra prompt text appended to the generation request."""
        if not module_import:
            return ""
        return (
            "\n## Required import\n\n"
            "Use this exact using directive to access the source namespace:\n"
            "```csharp\n"
            f"{module_import}\n"
            "```\n"
            "Do NOT guess the namespace — use the one above.\n"
        )

    def test_template(
        self,
        functions: list[FunctionInfo],
        layers: list[str],
        module_name: str,
    ) -> str:
        """Generate a C# test skeleton with placeholder comments."""
        lines: list[str] = [
            "using Xunit;",
            f"using {module_name};",
            "",
            "public class TestBlindSpots",
            "{",
        ]

        # Layer class names (same convention as Python)
        layer_class_names: dict[str, str] = {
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
            class_name = layer_class_names.get(layer, "TestBlindSpots")
            for func in functions:
                params_str = ", ".join(func.params) if func.params else ""
                test_name = f"Test_{func.name}_{layer}"
                lines.extend([
                    "",
                    f"    // Layer: {layer} — {class_name}",
                    "    [Fact]",
                    f'    [Lmtrust(Layer = "{layer}", Direction = "D10")]',
                    f"    public void {test_name}()",
                    "    {",
                    "        // Arrange",
                    f"        // var result = {func.name}({params_str});",
                    "        // Act",
                    "        // Assert",
                    "    }",
                ])

        lines.append("}")
        return "\n".join(lines)

    def derive_import(self, source_path: str | Path) -> str:
        """Derive the C# using directive for a source file.

        ``src/MyProject/Calculator.cs`` → ``using MyProject;``
        ``MyProject/Calculator.cs``     → ``using MyProject;``
        ``Calculator.cs`` (no dir)      → ``using Calculator;``
        """
        p = Path(source_path)
        parts = p.parts

        # Skip common root directories
        skip_dirs = {"src", "Source", "Sources", "test", "tests", "Test", "Tests"}
        meaningful = [part for part in parts[:-1] if part not in skip_dirs and not part.endswith(":")]

        if meaningful:
            namespace = ".".join(meaningful)
            return f"using {namespace};"
        return f"using {p.stem};"

    def runtime_heal_prompt(
        self,
        test_output: str,
        errors: list[TestError],
        previous_code: str,
        original_prompt: str,
    ) -> str:
        """Build a retry prompt for runtime healing (C#/xUnit specific)."""
        error_summary = self.format_errors_for_healing(errors)
        snippet = previous_code[:2000] if previous_code else "(empty)"
        return (
            f"Your previous test code has RUNTIME errors when executed:\n\n"
            f"{error_summary}\n\n"
            f"Full dotnet test output (truncated):\n"
            f"```\n{test_output[:3000]}\n```\n\n"
            f"The broken test code was:\n"
            f"```csharp\n{snippet}\n```\n\n"
            f"Fix the runtime errors (wrong using directives, missing "
            f"references, incorrect class names, wrong namespace, etc.).\n"
            f"Do NOT change the test logic — only fix the infrastructure "
            f"(usings, project references, class setup) so the tests can run.\n"
            f"Output ONLY C# code — no markdown fences, no explanations.\n\n"
            f"---\nOriginal request:\n{original_prompt}"
        )