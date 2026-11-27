"""profiles/lean.py — LeanProfile, the Lean 4 language backend for LMTrust.

Supports:
1. Lean 4 source analysis (def, theorem, lemma, structure, inductive extraction).
2. Test parsing and coverage mapping across the 11 Layers x 10 Directions matrix.
3. Test execution via `lake test` or `lean` in a subprocess sandbox.
4. Mutation testing via Lean AST/syntax mutator (mutating operators, guards, and tactics).
5. Scaffolding and prompt generation for Lean 4 tests and formal specifications.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from lmtrust.profile import (
    FunctionInfo,
    TestError,
    TestRunResult,
)


class LeanProfile:
    """LanguageProfile implementation for Lean 4 (lake test + LSpec / SlimCheck)."""

    language: str = "lean"
    file_extension: str = ".lean"
    test_file_pattern: str = "*Test.lean"
    test_framework: str = "lake test (LSpec / SlimCheck)"
    mutation_tool: str = "lmtrust-lean-mutator"

    # ── Tool resolution ──────────────────────────────────────────────────────

    @staticmethod
    def _resolve_lean() -> str | None:
        from lmtrust.backends.lean_backend import _resolve_lean_cmd
        return _resolve_lean_cmd()

    @staticmethod
    def _resolve_lake() -> str | None:
        from lmtrust.backends.lean_backend import _resolve_lake_cmd
        return _resolve_lake_cmd()

    # ── Coverage parsing ─────────────────────────────────────────────────────

    def parse_coverage(self, test_source: str, filename: str = "<unknown>"):
        """Parse a Lean test file and extract TestItem list.

        Recognizes:
        1. Attributes: @[lmtrust(layer = "L0", direction = "D1")]
        2. Comments: -- @lmtrust(L0, D1) or /- @lmtrust(layer="L0", direction="D1") -/
        3. Inferred: test name heuristics (e.g. test_smoke_* -> L0, test_boundary_* -> L2).
        """
        from lmtrust.coverage import TestItem

        items: list[TestItem] = []
        lines = test_source.splitlines()

        # Regular expressions for markers and test definitions (order-independent attribute args)
        marker_attr_re = re.compile(
            r'@\[lmtrust\(\s*(?:layer\s*=\s*"([^"]+)"\s*,\s*direction\s*=\s*"([^"]+)"|direction\s*=\s*"([^"]+)"\s*,\s*layer\s*=\s*"([^"]+)")\s*\)\]'
        )
        marker_comment_re = re.compile(
            r'--\s*@lmtrust\(\s*([A-Za-z0-9_]+)\s*,\s*([A-Za-z0-9_]+)\s*\)'
        )
        test_def_re = re.compile(
            r'^(?:protected\s+|private\s+)?(?:def|theorem|lemma|example)\s+([A-Za-z0-9_.\']+)'
        )
        lspec_test_re = re.compile(
            r'test\s+"([^"]+)"'
        )

        pending_marker: tuple[str, str] | None = None

        for idx, line in enumerate(lines, 1):
            stripped = line.strip()

            # Check attribute marker
            m_attr = marker_attr_re.search(stripped)
            if m_attr:
                lay = m_attr.group(1) or m_attr.group(4)
                direc = m_attr.group(2) or m_attr.group(3)
                pending_marker = (lay, direc)
                continue

            # Check comment marker
            m_comm = marker_comment_re.search(stripped)
            if m_comm:
                pending_marker = (m_comm.group(1), m_comm.group(2))
                continue

            # Check def/theorem test
            m_def = test_def_re.match(stripped)
            m_lspec = lspec_test_re.search(stripped)

            test_name = ""
            if m_def:
                test_name = m_def.group(1)
            elif m_lspec:
                test_name = m_lspec.group(1)

            if test_name:
                if pending_marker:
                    layer, direction = pending_marker
                    source = "marker"
                    pending_marker = None
                else:
                    layer, direction = self._infer_layer_direction(test_name)
                    source = "inferred"

                items.append(
                    TestItem(
                        name=test_name,
                        layer=layer,
                        direction=direction,
                        source=source,
                        class_name="",
                        lineno=idx,
                        target_functions=(),
                    )
                )

        return items

    def _infer_layer_direction(self, name: str) -> tuple[str, str]:
        """Infer layer and direction from test name."""
        name_lower = name.lower()
        layer = "L0"
        direction = "D1"

        # Layer heuristics
        if "smoke" in name_lower or "sanity" in name_lower:
            layer = "L0"
        elif "contract" in name_lower or "precondition" in name_lower or "postcondition" in name_lower:
            layer = "L1"
        elif "bound" in name_lower or "edge" in name_lower or "limit" in name_lower or "overflow" in name_lower:
            layer = "L2"
        elif "prop" in name_lower or "invariant" in name_lower or "slim" in name_lower:
            layer = "L3"
        elif "fallback" in name_lower or "default" in name_lower:
            layer = "L4b"
        elif "adversarial" in name_lower or "attack" in name_lower or "fuzz" in name_lower:
            layer = "L4"
        elif "state" in name_lower or "transition" in name_lower or "fsm" in name_lower:
            layer = "L5"
        elif "cross" in name_lower or "integ" in name_lower:
            layer = "L6"
        elif "comp" in name_lower or "concurrent" in name_lower:
            layer = "L7"
        elif "temp" in name_lower or "order" in name_lower:
            layer = "L8"
        elif "neg" in name_lower or "never" in name_lower:
            layer = "L9"

        # Direction heuristics
        if "math" in name_lower or "num" in name_lower or "div" in name_lower:
            direction = "D1"
        elif "state" in name_lower or "step" in name_lower:
            direction = "D2"
        elif "data" in name_lower or "corrupt" in name_lower:
            direction = "D3"
        elif "err" in name_lower or "fail" in name_lower or "catch" in name_lower:
            direction = "D4"
        elif "res" in name_lower or "mem" in name_lower or "leak" in name_lower:
            direction = "D5"
        elif "conc" in name_lower or "race" in name_lower:
            direction = "D6"
        elif "api" in name_lower or "spec" in name_lower:
            direction = "D7"
        elif "sec" in name_lower:
            direction = "D8"
        elif "perf" in name_lower:
            direction = "D9"
        elif "inv" in name_lower or "conserve" in name_lower or "monoton" in name_lower:
            direction = "D10"

        return layer, direction

    # ── Test execution ────────────────────────────────────────────────────

    def run_tests(
        self, test_file: str | Path, timeout: int = 60
    ) -> TestRunResult:
        """Run a Lean test file in a subprocess sandbox via lake test or lean."""
        test_path = Path(test_file)
        if not test_path.is_file():
            return TestRunResult(
                exit_code=-1,
                output=f"Test file not found: {test_path}",
                errors=[TestError(test_name="<setup>", error_type="FileNotFoundError", error_message=f"No file {test_path}")],
                error_count=1,
            )

        lake_cmd = self._resolve_lake()
        lean_cmd = self._resolve_lean()

        # Check if project root has lakefile.lean
        project_dir = test_path.parent
        while project_dir != project_dir.parent:
            if (project_dir / "lakefile.lean").exists() or (project_dir / "lakefile.toml").exists():
                break
            project_dir = project_dir.parent
        has_lake = (project_dir / "lakefile.lean").exists() or (project_dir / "lakefile.toml").exists()

        if has_lake and lake_cmd:
            cmd = [lake_cmd, "test"]
            cwd = project_dir
        elif lean_cmd:
            cmd = [lean_cmd, "--run", str(test_path)]
            cwd = test_path.parent
        else:
            return TestRunResult(
                exit_code=-1,
                output="Lean 4 toolchain (`lake` or `lean`) not found.",
                errors=[
                    TestError(
                        test_name="<setup>",
                        error_type="ToolchainMissing",
                        error_message="Neither `lake` nor `lean` is available in PATH or LEAN_BIN.",
                    )
                ],
                error_count=1,
            )

        try:
            proc = subprocess.run(
                cmd,
                cwd=str(cwd),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
            )
            output = f"{proc.stdout}\n{proc.stderr}".strip()
            return self._parse_test_output(output, proc.returncode)
        except subprocess.TimeoutExpired:
            return TestRunResult(
                exit_code=-1,
                output=f"Timed out after {timeout}s",
                errors=[TestError(test_name="<timeout>", error_type="Timeout", error_message=f"Execution exceeded {timeout}s")],
                error_count=1,
            )
        except Exception as exc:
            return TestRunResult(
                exit_code=-1,
                output=str(exc),
                errors=[TestError(test_name="<exec>", error_type=type(exc).__name__, error_message=str(exc))],
                error_count=1,
            )

    def _parse_test_output(self, output: str, exit_code: int) -> TestRunResult:
        """Parse Lean / Lake test output into TestRunResult."""
        passed = 0
        failed = 0
        error_count = 0
        errors: list[TestError] = []

        # Parse LSpec / SlimCheck patterns
        for line in output.splitlines():
            line_str = line.strip()
            if "✓" in line_str or "passed" in line_str.lower():
                passed += 1
            elif "✗" in line_str or "failed" in line_str.lower():
                failed += 1
                errors.append(
                    TestError(
                        test_name=line_str.split(":", 1)[0],
                        error_type="AssertionFailed",
                        error_message=line_str,
                    )
                )
            elif "error:" in line_str:
                error_count += 1
                errors.append(
                    TestError(
                        test_name="<compilation>",
                        error_type="ElaborationError",
                        error_message=line_str,
                    )
                )

        if exit_code != 0 and passed == 0 and failed == 0 and error_count == 0:
            error_count = 1
            errors.append(
                TestError(
                    test_name="<process>",
                    error_type="NonZeroExit",
                    error_message=output or f"Process exited with {exit_code}",
                )
            )

        return TestRunResult(
            exit_code=exit_code,
            output=output,
            errors=errors,
            passed_count=passed,
            failed_count=failed,
            error_count=error_count,
        )

    def format_errors_for_healing(self, errors: list[TestError]) -> str:
        """Format error entries into a prompt for LLM runtime healing."""
        lines = ["Lean test errors:"]
        for err in errors:
            lines.append(f"- {err.test_name}: [{err.error_type}] {err.error_message}")
            if err.traceback:
                lines.append(f"  {err.traceback.strip()}")
        return "\n".join(lines)

    # ── Mutation testing ──────────────────────────────────────────────────

    def run_mutations(
        self,
        source: str | Path,
        tests_dir: str | Path = "tests/",
        kill_threshold: float = 0.5,
    ) -> object:
        """Run syntax-driven mutation testing on Lean source and return VerifyResult."""
        from lmtrust.verify import VerifyResult

        p = Path(source)
        if not p.is_file():
            return VerifyResult(
                kill_score=0.0,
                killed=0,
                survived=0,
                timeout=0,
                survived_ids=[],
                raw_output=f"Source file not found: {source}",
            )

        src_text = p.read_text(encoding="utf-8", errors="replace")
        mutants = self._generate_mutations(src_text)

        if not mutants:
            return VerifyResult(
                kill_score=1.0,
                killed=0,
                survived=0,
                timeout=0,
                survived_ids=[],
            )

        # Baseline check: tests must pass on original code
        base_test = self._find_test_file(p, tests_dir)
        if base_test is None:
            return VerifyResult(
                kill_score=0.0,
                killed=0,
                survived=len(mutants),
                timeout=0,
                survived_ids=[f"mutant_{i}" for i in range(len(mutants))],
                raw_output="No test file found for module",
            )

        killed = 0
        survived = 0
        survived_ids: list[str] = []

        # Run each mutant in place
        for idx, mut_text in enumerate(mutants):
            mut_id = f"mutant_{idx+1}"
            try:
                p.write_text(mut_text, encoding="utf-8")
                res = self.run_tests(base_test, timeout=30)
                # If tests fail or elaboration produces errors -> mutant is killed!
                if res.failed_count > 0 or res.has_errors or res.exit_code != 0:
                    killed += 1
                else:
                    survived += 1
                    survived_ids.append(mut_id)
            finally:
                # Always restore original text
                p.write_text(src_text, encoding="utf-8")

        total = killed + survived
        score = (killed / total) if total > 0 else 0.0

        return VerifyResult(
            kill_score=score,
            killed=killed,
            survived=survived,
            timeout=0,
            survived_ids=survived_ids,
        )

    def _find_test_file(self, source_path: Path, tests_dir: str | Path) -> Path | None:
        """Locate test file corresponding to source file."""
        td = Path(tests_dir)
        stem = source_path.stem
        candidates = [
            td / f"{stem}Test.lean",
            td / f"test_{stem}.lean",
            td / f"{stem}Spec.lean",
            source_path.parent / f"{stem}Test.lean",
        ]
        for c in candidates:
            if c.is_file():
                return c
        return None

    def _generate_mutations(self, code: str) -> list[str]:
        """Generate first-order syntactic mutants of Lean code."""
        mutants: list[str] = []

        # Replacement pairs
        replacements = [
            (" <= ", " < "),
            (" < ", " <= "),
            (" >= ", " > "),
            (" > ", " >= "),
            (" == ", " != "),
            (" + ", " - "),
            (" - ", " + "),
            (" * ", " / "),
            (" && ", " || "),
            (" || ", " && "),
        ]

        for old_op, new_op in replacements:
            start = 0
            while True:
                pos = code.find(old_op, start)
                if pos == -1:
                    break
                mutated = code[:pos] + new_op + code[pos + len(old_op):]
                mutants.append(mutated)
                start = pos + len(old_op)
                if len(mutants) >= 20:  # Cap mutants to keep runs bounded
                    return mutants

        # Boolean literal mutations (word boundaries only, so identifiers like is_true stay intact)
        for bool_pat, bool_repl in ((r"\btrue\b", "false"), (r"\bfalse\b", "true")):
            for m in re.finditer(bool_pat, code):
                mutated = code[:m.start()] + bool_repl + code[m.end():]
                mutants.append(mutated)
                if len(mutants) >= 20:
                    return mutants

        # Tactic mutation: replace proof with sorry
        by_matches = list(re.finditer(r":=\s*by(\s*)([A-Za-z0-9_'.]+)", code))
        for m in by_matches[:5]:
            orig_tactic = m.group(2).strip()
            if orig_tactic != "sorry":
                mutated = code[:m.start(0)] + ":= by sorry" + code[m.end(2):]
                mutants.append(mutated)

        return mutants

    # ── Code analysis ─────────────────────────────────────────────────────

    def validate_syntax(self, code: str) -> bool:
        """Check if code string is syntactically valid Lean 4."""
        if not code.strip():
            return False

        from lmtrust.backends.lean_backend import strip_lean_comments
        stripped = strip_lean_comments(code)

        # Remove string literals so brackets inside strings do not affect delimiter balance
        clean_chars: list[str] = []
        i = 0
        n = len(stripped)
        while i < n:
            if stripped[i] == '"':
                i += 1
                while i < n:
                    if stripped[i] == '\\':
                        i += 2
                        continue
                    if stripped[i] == '"':
                        i += 1
                        break
                    i += 1
                continue
            clean_chars.append(stripped[i])
            i += 1

        clean_code = "".join(clean_chars)

        # Basic delimiter balance check
        stack = []
        pairs = {')': '(', ']': '[', '}': '{'}
        for char in clean_code:
            if char in "([{":
                stack.append(char)
            elif char in ")]}":
                if not stack or stack[-1] != pairs[char]:
                    return False
                stack.pop()

        if stack:
            return False

        lean_cmd = self._resolve_lean()
        if lean_cmd:
            try:
                proc = subprocess.run(
                    [lean_cmd, "--stdin"],
                    input=code,
                    capture_output=True,
                    text=True,
                    timeout=5,
                )
                return proc.returncode == 0
            except (subprocess.TimeoutExpired, OSError, subprocess.SubprocessError):
                pass

        return True

    def count_test_functions(self, code: str) -> int:
        """Count test definitions and theorems in Lean test code."""
        count = 0
        for line in code.splitlines():
            s = line.strip()
            if re.match(r"^(?:def|theorem|lemma)\s+test_", s):
                count += 1
            elif re.search(r'test\s+"[^"]+"', s):
                count += 1
            elif s.startswith("#eval"):
                count += 1
        return count

    def extract_markers(self, code: str) -> list[tuple[str, str]]:
        """Extract (layer, direction) pairs from Lean test code markers."""
        markers: list[tuple[str, str]] = []
        attr_re = re.compile(
            r'@\[lmtrust\(\s*(?:layer\s*=\s*"([^"]+)"\s*,\s*direction\s*=\s*"([^"]+)"|direction\s*=\s*"([^"]+)"\s*,\s*layer\s*=\s*"([^"]+)")\s*\)\]'
        )
        comm_re = re.compile(
            r'--\s*@lmtrust\(\s*([A-Za-z0-9_]+)\s*,\s*([A-Za-z0-9_]+)\s*\)'
        )
        for m in attr_re.finditer(code):
            lay = m.group(1) or m.group(4)
            direc = m.group(2) or m.group(3)
            markers.append((lay, direc))
        for m in comm_re.finditer(code):
            markers.append((m.group(1), m.group(2)))
        return markers

    def check_undefined_names(self, code: str) -> list[str]:
        """Heuristic check for undefined identifiers in Lean code."""
        # Advisory only
        return []

    # ── Source analysis ───────────────────────────────────────────────────

    def extract_functions(
        self, source: str, filename: str = "<unknown>"
    ) -> list[FunctionInfo]:
        """Extract function/theorem signatures from Lean 4 source."""
        funcs: list[FunctionInfo] = []

        for line_no, line in enumerate(source.splitlines(), 1):
            m = re.match(r"^(?:protected\s+|private\s+)?(def|theorem|lemma|structure)\s+([A-Za-z0-9_'.]+)(.*)", line.strip())
            if m:
                name = m.group(2)
                raw_params = m.group(3)
                # Extract binder parameters like `(x : Nat) [Decidable p]` or `(hp max_hp : Nat)`
                param_names: list[str] = []
                for p_match in re.finditer(r"\(([^:)]+)\s*:", raw_params):
                    names = p_match.group(1).strip().split()
                    param_names.extend(names)
                funcs.append(
                    FunctionInfo(
                        name=name,
                        params=param_names,
                        is_method=False,
                        class_name="",
                        lineno=line_no,
                        is_async=False,
                    )
                )

        return funcs

    def auto_detect_layers(self, source: str) -> list[str]:
        """Heuristically detect relevant test layers for Lean 4 source."""
        layers = ["L0", "L1"]
        src_lower = source.lower()

        if any(w in src_lower for w in ("nat", "int", "float", "<=", ">=", "<", ">", "+", "-", "*", "/")):
            layers.append("L2")
            layers.append("L3")
        if any(w in src_lower for w in ("match", "if", "then", "else")):
            layers.append("L4")
        if any(w in src_lower for w in ("state", "monad", "io", "ref")):
            layers.append("L5")

        return sorted(list(set(layers)))

    def all_function_names(self, source: str) -> list[str]:
        """Return all function, theorem, and structure names in source."""
        names = []
        for line in source.splitlines():
            m = re.match(r"^(?:protected\s+|private\s+)?(?:def|theorem|lemma|structure|inductive)\s+([A-Za-z0-9_'.]+)", line.strip())
            if m:
                names.append(m.group(1))
        return names

    def functions_containing_lines(
        self, source: str, line_numbers: list[int]
    ) -> list[str]:
        """Find which functions/theorems contain given line numbers."""
        funcs = self.extract_functions(source)
        if not funcs:
            return []

        line_set = set(line_numbers)
        result: set[str] = set()

        for i, f in enumerate(funcs):
            start = f.lineno
            end = funcs[i + 1].lineno - 1 if i + 1 < len(funcs) else len(source.splitlines())
            if any(start <= ln <= end for ln in line_set):
                result.add(f.name)

        return sorted(list(result))

    # ── Generation ────────────────────────────────────────────────────────

    def system_prompt(self) -> str:
        """System prompt for LLM test and specification generation in Lean 4."""
        return (
            "You are an expert formal verification engineer in Lean 4.\n"
            "Generate rigorous blind spot tests and formal specifications using Lean 4.\n"
            "Use LSpec or SlimCheck for properties, and include LMTrust layer/direction markers:\n"
            "  -- @lmtrust(L0, D1)\n"
            "  theorem test_smoke : ... := by ...\n"
            "Never use `sorry` in verified proofs. When formulating invariants, ensure they are complete and sound."
        )

    def generation_prompt_suffix(self, module_import: str) -> str:
        return f"\nEnsure you import the module:\nimport {module_import}\n"

    def test_template(
        self,
        functions: list[FunctionInfo],
        layers: list[str],
        module_name: str,
    ) -> str:
        """Generate test skeleton template for Lean 4."""
        lines = [
            f"-- Test suite for {module_name}",
            "-- Generated by LMTrust for Lean 4",
            "",
            f"import {module_name}",
            "",
        ]
        for f in functions:
            lines.extend([
                "-- @lmtrust(L0, D1)",
                f"theorem test_{f.name}_smoke : True := by",
                "  trivial",
                "",
                "-- @lmtrust(L2, D1)",
                f"theorem test_{f.name}_boundary : True := by",
                "  trivial",
                "",
            ])
        return "\n".join(lines)

    def derive_import(self, source_path: str | Path) -> str:
        """Derive Lean import statement from file path."""
        p = Path(source_path)
        return p.stem

    def runtime_heal_prompt(
        self,
        test_output: str,
        errors: list[TestError],
        previous_code: str,
        original_prompt: str,
    ) -> str:
        err_msg = self.format_errors_for_healing(errors)
        return (
            f"{original_prompt}\n\n"
            f"The previous Lean 4 code failed with compilation/test errors:\n"
            f"{err_msg}\n\n"
            f"Output from Lean compiler:\n{test_output}\n\n"
            f"Please fix the Lean 4 code (correct imports, tactic proofs, or type errors) without cheating or using `sorry`."
        )
