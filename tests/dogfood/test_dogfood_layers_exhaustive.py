"""test_dogfood_layers_exhaustive.py — Exhaustive 11-layer dogfood audit of LMTrust.

Covers all 11 methodology layers (L0 to L9 + L4b) testing the LMTrust core:
- L0: Smoke — imports, CLI execution, core engine initialization
- L1: Contract — data class contracts, SARIF v2.1.0 schema, Known Coordinates (D11)
- L2: Boundary — 8 boundary conditions across inputs, bounds, special characters
- L3: Property — Invariants via Hypothesis (monotonicity, idempotency, mathematical soundness)
- L4: Adversarial — malformed code, corrupted diffs, exceptions in solver callbacks
- L4b: Fallback — graceful degradation when SMT or external compilers are missing
- L5: State — closed-loop heal state machine, SMT context isolation
- L6: Cross-System — No-Mock E2E CLI execution, Cross-Layer Consistency (D12)
- L7: Compositional — simultaneous multiple failures
- L8: Temporal — CLI flag order independence, SMT constraint order independence
- L9: Negative Space — no unprompted mutations, no leaks, no fake success
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from click.testing import CliRunner
from hypothesis import given, settings
from hypothesis import strategies as st

from lmtrust.analyze import (
    AuditResult,
    CallableProvider,
    DiagnosticFinding,
    DiagnosticKind,
    PolishResult,
    PolishSuggestion,
)
from lmtrust.audit import format_combined_sarif, write_audit_report
from lmtrust.cli import cli
from lmtrust.coverage import CoverageMatrix, _infer_direction, analyze_coverage
from lmtrust.heal import HealResult, heal_file
from lmtrust.polish import format_polish_diff, write_polish_report
from lmtrust.sandbox import PytestError, PytestResult, run_pytest_sandbox
from lmtrust.smt_solver import (
    SMTResult,
    SMTVerificationEngine,
    is_smt_available,
)

# ═════════════════════════════════════════════════════════════════════════════
# L0: Smoke — «Оно вообще живое?»
# ═════════════════════════════════════════════════════════════════════════════


class TestL0Smoke:
    """L0: Smoke checks verifying importability, CLI discovery, and basic initialization."""

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_import_all_core_modules(self):
        """L0 x D7: All 17 core modules in lmtrust must import cleanly."""
        import lmtrust.analyze
        import lmtrust.audit
        import lmtrust.cache
        import lmtrust.cli
        import lmtrust.coverage
        import lmtrust.diff
        import lmtrust.generate
        import lmtrust.heal
        import lmtrust.map
        import lmtrust.polish
        import lmtrust.profile
        import lmtrust.report
        import lmtrust.sandbox
        import lmtrust.scaffold
        import lmtrust.smt_solver
        import lmtrust.verify

        assert lmtrust.__file__ is not None

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_cli_all_commands_help(self):
        """L0 x D7: Every CLI command must respond to --help without crashing."""
        runner = CliRunner()
        commands = [
            "analyze", "audit", "batch", "coverage", "generate",
            "heal", "map", "polish", "prove", "report", "review",
            "run", "scaffold", "verify",
        ]
        for cmd in commands:
            res = runner.invoke(cli, [cmd, "--help"])
            assert res.exit_code == 0, f"Command 'lmtrust {cmd} --help' failed: {res.output}"
            assert f"Show this message and exit" in res.output

    @pytest.mark.lmtrust(layer="L0", direction="D1")
    def test_engine_initialization_smoke(self):
        """L0 x D1: SMTVerificationEngine must initialize cleanly."""
        engine = SMTVerificationEngine(threads=2)
        assert engine.threads == 2
        assert isinstance(engine.available, bool)


# ═════════════════════════════════════════════════════════════════════════════
# L1: Contract — «Делает то, что заявляет?»
# ═════════════════════════════════════════════════════════════════════════════


class TestL1Contract:
    """L1: Strict verification of API contracts, SARIF v2.1.0 schemas, and Coordinates."""

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_smt_result_contract(self):
        """L1 x D7: SMTResult properties is_sat, is_unsat, and summary formatting."""
        sat = SMTResult(status="SAT", model={"x": 10}, time_seconds=0.002)
        assert sat.is_sat is True
        assert sat.is_unsat is False
        assert "SAT" in sat.summary()
        assert "x=10" in sat.summary()

        unsat = SMTResult(status="UNSAT", time_seconds=0.001)
        assert unsat.is_sat is False
        assert unsat.is_unsat is True
        assert "UNSAT" in unsat.summary()

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_sarif_v2_1_0_schema_contract(self):
        """L1 x D7: SARIF generation must strictly fulfill SARIF v2.1.0 specification."""
        finding = DiagnosticFinding(
            kind=DiagnosticKind.LOGIC_BUG,
            title="Division by zero",
            function="calc",
            line=42,
            description="division by zero when y=0",
            poc_scenario="calc(1, 0)",
            suggested_layer="L4",
            suggested_direction="D1",
            severity="HIGH",
        )
        audit_res = AuditResult(source_file="math_lib.py", findings=[finding])
        sarif = format_combined_sarif([audit_res])

        assert sarif["version"] == "2.1.0"
        assert "$schema" in sarif
        assert len(sarif["runs"]) == 1
        run = sarif["runs"][0]
        assert run["tool"]["driver"]["name"] == "LMTrust"
        assert len(run["results"]) == 1
        res = run["results"][0]
        assert res["level"] == "error"
        loc = res["locations"][0]["physicalLocation"]
        assert loc["artifactLocation"]["uri"] == "math_lib.py"
        assert loc["region"]["startLine"] == 42

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_known_coordinates_line_mapping(self):
        """L1 x Known Coordinates (D11): Line numbers must be 1-indexed and exact."""
        sug = PolishSuggestion(
            category="contract",
            title="Use non-zero type",
            function="divide",
            line=15,
            description="Replace int with NonZeroInt to prevent zero division",
            rationale="Parse don't validate",
            before_snippet="def divide(x: int, y: int):",
            after_snippet="def divide(x: int, y: NonZeroInt):",
        )
        polish_res = PolishResult(source_file="service.py", suggestions=[sug])
        diff_text = format_polish_diff([polish_res])

        assert "--- a/service.py" in diff_text
        assert "+++ b/service.py" in diff_text
        assert "- def divide(x: int, y: int):" in diff_text
        assert "+ def divide(x: int, y: NonZeroInt):" in diff_text


# ═════════════════════════════════════════════════════════════════════════════
# L2: Boundary — «Что на краях? 8 условий»
# ═════════════════════════════════════════════════════════════════════════════


class TestL2Boundary:
    """L2: 8 boundary conditions across numerical limits, empty inputs, and special chars."""

    @pytest.mark.lmtrust(layer="L2", direction="D1")
    def test_boundary_empty_inputs(self, tmp_path):
        """B1 (Empty input): empty files, empty assertions, empty diffs."""
        empty_file = tmp_path / "empty.py"
        empty_file.write_text("", encoding="utf-8")

        # analyze_coverage on empty file
        matrix = analyze_coverage(empty_file)
        assert matrix.covered_count() == 0
        assert matrix.total_cells() == 110

        # SMT on empty assertion list
        engine = SMTVerificationEngine()
        if engine.available:
            res = engine.check_satisfiability(lambda ctx, smt: [])
            assert res.status in ("SAT", "UNKNOWN")

    @pytest.mark.lmtrust(layer="L2", direction="D1")
    def test_boundary_single_element(self, tmp_path):
        """B2 (Single element): 1-line file, 1 assertion."""
        one_line = tmp_path / "test_one.py"
        one_line.write_text("class TestSmoke:\n    def test_single(self): pass\n", encoding="utf-8")
        matrix = analyze_coverage(one_line)
        assert matrix.covered_count() >= 1

    @pytest.mark.lmtrust(layer="L2", direction="D1")
    def test_boundary_min_values(self):
        """B3 (Min values): threads=1, bits=1, lower_bound == upper_bound."""
        engine = SMTVerificationEngine(threads=1)
        assert engine.threads == 1

        if engine.available:
            # lower_bound == upper_bound (exact single point interval)
            res = engine.verify_integer_bounds(
                "x", 8, 42, 42, crash_condition_fn=lambda x: x == 42
            )
            assert res.is_sat is True

            res_safe = engine.verify_integer_bounds(
                "x", 8, 42, 42, crash_condition_fn=lambda x: x == 43
            )
            assert res_safe.is_unsat is True

    @pytest.mark.lmtrust(layer="L2", direction="D1")
    def test_boundary_max_values(self):
        """B4 (Max values): 64-bit verification."""
        engine = SMTVerificationEngine()
        if engine.available:
            # 64-bit bounds check
            res = engine.verify_integer_bounds(
                "x", 64, 0, (1 << 63) - 1, crash_condition_fn=lambda x: x == 1000000
            )
            assert res.is_sat is True

    @pytest.mark.lmtrust(layer="L2", direction="D1")
    def test_boundary_out_of_bounds_rejection(self):
        """B5 (Out of bounds): threads <= 0, bits <= 0, inverted bounds."""
        with pytest.raises(ValueError, match="threads must be a positive integer"):
            SMTVerificationEngine(threads=0)

        with pytest.raises(ValueError, match="threads must be a positive integer"):
            SMTVerificationEngine(threads=-1)

        engine = SMTVerificationEngine()
        with pytest.raises(ValueError, match="bits must be a positive integer"):
            engine.verify_integer_bounds("x", 0, 0, 10, lambda x: x == 5)

        with pytest.raises(ValueError, match="must be <= upper_bound"):
            engine.verify_integer_bounds("x", 32, 100, 50, lambda x: x == 75)

    @pytest.mark.lmtrust(layer="L2", direction="D8")
    def test_boundary_security_overflow_inference(self):
        """B7/B8: Security overflows (buffer_overflow, stack_overflow) must infer D8, not D1."""
        assert _infer_direction("test_buffer_overflow") == "D8"
        assert _infer_direction("test_stack_overflow") == "D8"
        assert _infer_direction("test_heap_overflow") == "D8"
        # Pure numeric overflow maps to D1
        assert _infer_direction("test_overflow") == "D1"

    @pytest.mark.lmtrust(layer="L2", direction="D7")
    def test_boundary_special_characters_crlf_bom(self, tmp_path):
        """B7 (Special characters): CRLF and UTF-8 BOM must be handled transparently."""
        crlf_file = tmp_path / "test_crlf.py"
        crlf_content = "\ufeffclass TestSmoke:\r\n    def test_crlf(self):\r\n        assert True\r\n"
        crlf_file.write_bytes(crlf_content.encode("utf-8"))

        matrix = analyze_coverage(crlf_file)
        assert matrix.covered_count() >= 1


# ═════════════════════════════════════════════════════════════════════════════
# L3: Property — «Что ВСЕГДА истинно? Инварианты»
# ═════════════════════════════════════════════════════════════════════════════


class TestL3Property:
    """L3: Mathematical invariants proven via Hypothesis property-based testing."""

    @pytest.mark.lmtrust(layer="L3", direction="D10")
    @given(st.integers(min_value=1, max_value=64))
    @settings(max_examples=10)
    def test_invariant_smt_bitwise_identity(self, shift):
        """L3 x D10: Formally prove x * 2^k == (x << k) for any shift."""
        if not is_smt_available():
            pytest.skip("SMT solver not available")

        engine = SMTVerificationEngine()
        multiplier = 1 << (shift % 16)
        res = engine.prove_equivalence(
            "x",
            16,
            orig_fn=lambda x: x * multiplier,
            opt_fn=lambda x: x << (shift % 16),
        )
        assert res.is_unsat is True, f"Failed for shift={shift}"

    @pytest.mark.lmtrust(layer="L3", direction="D10")
    @given(st.lists(st.sampled_from(["L0", "L1", "L2", "L3", "L4", "L5"]), min_size=1, max_size=10))
    @settings(max_examples=15)
    def test_invariant_coverage_monotonicity(self, layers):
        """L3 x D10: Coverage matrix count must be monotonically non-decreasing when items are added."""
        from lmtrust.coverage import TestItem

        matrix = CoverageMatrix()
        prev_count = matrix.covered_count()

        for idx, layer in enumerate(layers):
            item = TestItem(
                name=f"test_{idx}",
                layer=layer,
                direction="D7",
                source="marker",
                class_name="TestClass",
                lineno=idx + 1,
            )
            matrix.add(item)
            current_count = matrix.covered_count()
            assert current_count >= prev_count, "Coverage count decreased!"
            prev_count = current_count


# ═════════════════════════════════════════════════════════════════════════════
# L4: Adversarial — «Что если предположения — ложь?»
# ═════════════════════════════════════════════════════════════════════════════


class TestL4Adversarial:
    """L4: Stress-testing assumptions against broken syntax, exceptions, and invalid formats."""

    @pytest.mark.lmtrust(layer="L4", direction="D4")
    def test_adversarial_invalid_report_format_rejected(self, tmp_path):
        """L4 x D4: Unsupported report_format must raise ValueError, not silently swallow."""
        res = AuditResult(source_file="code.py", findings=[])
        out_p = tmp_path / "report.xml"

        with pytest.raises(ValueError, match="Unsupported report format: xml"):
            write_audit_report(res, out_p, report_format="xml")

        with pytest.raises(ValueError, match="Unsupported report format: csv"):
            write_polish_report([], out_p, report_format="csv")

    @pytest.mark.lmtrust(layer="L4", direction="D4")
    def test_adversarial_solver_callback_exception(self):
        """L4 x D4: Exception inside build_fn must be caught cleanly and return UNKNOWN."""
        engine = SMTVerificationEngine()
        if not engine.available:
            pytest.skip("SMT solver not available")

        def bad_builder(ctx, smt):
            raise ZeroDivisionError("Simulated user error inside SMT builder")

        res = engine.check_satisfiability(bad_builder)
        assert res.status == "UNKNOWN"
        assert "Simulated user error" in res.error

    @pytest.mark.lmtrust(layer="L4", direction="D4")
    def test_adversarial_multivariate_equivalence(self):
        """L4 x D1: Multi-variable equivalence checking (x + y == y + x)."""
        engine = SMTVerificationEngine()
        if not engine.available:
            pytest.skip("SMT solver not available")

        # Commutativity of addition: x + y == y + x (UNSAT on diff -> proven)
        res = engine.prove_equivalence(
            var_name=["x", "y"],
            bits=32,
            orig_fn=lambda x, y: x + y,
            opt_fn=lambda x, y: y + x,
        )
        assert res.is_unsat is True

        # Non-equivalence: x - y != y - x (SAT -> counterexample found)
        res_diff = engine.prove_equivalence(
            var_name=["x", "y"],
            bits=32,
            orig_fn=lambda x, y: x - y,
            opt_fn=lambda x, y: y - x,
        )
        assert res_diff.is_sat is True


# ═════════════════════════════════════════════════════════════════════════════
# L4b: Fallback — «Что когда основной путь недоступен?»
# ═════════════════════════════════════════════════════════════════════════════


class TestL4bFallback:
    """L4b: Graceful degradation when external solvers or compilers are missing."""

    @pytest.mark.lmtrust(layer="L4b", direction="D4")
    def test_fallback_when_smt_missing(self):
        """L4b x D4: SMTVerificationEngine must gracefully return UNKNOWN if solver is absent."""
        engine = SMTVerificationEngine()
        engine.smt = None  # Force unavailable
        assert engine.available is False

        res = engine.check_satisfiability(lambda ctx, smt: [])
        assert res.status == "UNKNOWN"
        assert "not available" in res.error

    @pytest.mark.lmtrust(layer="L4b", direction="D4")
    def test_sandbox_discovery_fallback_for_non_test_prefix(self, tmp_path):
        """L4b x D4: Sandbox must discover test files even if not named test_*.py."""
        poc_file = tmp_path / "poc_reproduce_bug.py"
        poc_file.write_text("def test_it(): assert 1 + 1 == 2\n", encoding="utf-8")

        res = run_pytest_sandbox(poc_file)
        assert res.passed_count == 1
        assert res.failed_count == 0
        assert res.error_count == 0


# ═════════════════════════════════════════════════════════════════════════════
# L5: State Machine — «Все ли состояния достижимы?»
# ═════════════════════════════════════════════════════════════════════════════


class TestL5State:
    """L5: State transitions, context lifecycle, and sandbox healing."""

    @pytest.mark.lmtrust(layer="L5", direction="D2")
    def test_smt_engine_context_isolation(self):
        """L5 x D2: Sequential queries on the same engine must have strictly isolated contexts."""
        engine = SMTVerificationEngine()
        if not engine.available:
            pytest.skip("SMT solver not available")

        # Query 1: SAT
        res1 = engine.verify_integer_bounds("x", 16, 0, 10, lambda x: x == 5)
        assert res1.is_sat is True

        # Query 2: UNSAT — must NOT be affected by Query 1
        res2 = engine.verify_integer_bounds("x", 16, 0, 10, lambda x: x == 99)
        assert res2.is_unsat is True

    @pytest.mark.lmtrust(layer="L5", direction="D2")
    def test_heal_file_sandbox_verified_transition(self, tmp_path):
        """L5 x D2: heal_file with verify_sandbox=True verifies patch through pytest sandbox."""
        f = tmp_path / "math_mod.py"
        f.write_text("def safe_div(a, b):\n    return a / b\n", encoding="utf-8")

        finding = DiagnosticFinding(
            kind=DiagnosticKind.LOGIC_BUG,
            title="Zero div",
            function="safe_div",
            line=2,
            description="Division by zero",
            poc_scenario="safe_div(1, 0)",
            suggested_layer="L4",
            suggested_direction="D1",
            severity="HIGH",
        )

        poc_code = "def test_safe_div():\n    assert safe_div(10, 2) == 5\n"
        patched_code = (
            "def safe_div(a, b):\n"
            "    if b == 0: raise ValueError()\n"
            "    return a / b\n"
        )

        def mock_provider(sys_p, usr_p):
            if "adversarial test engineer" in sys_p:
                return poc_code
            return f"```python\n{patched_code}\n```"

        res = heal_file(
            f,
            finding=finding,
            provider=CallableProvider(mock_provider),
            verify_sandbox=True,
            apply_patch=False,
        )
        assert res.success is True
        assert res.patched_code == patched_code


# ═════════════════════════════════════════════════════════════════════════════
# L6: Cross-System — «No-Mock E2E и Cross-Layer Consistency»
# ═════════════════════════════════════════════════════════════════════════════


class TestL6CrossSystem:
    """L6: Real end-to-end integration without mocks across CLI and core modules."""

    @pytest.mark.lmtrust(layer="L6", direction="D7")
    def test_cli_coverage_no_mock_e2e(self):
        """L6 x D7 (No-Mock E2E): Running coverage CLI on real repo test files."""
        runner = CliRunner()
        target = str(Path(__file__))
        res = runner.invoke(cli, ["coverage", target])
        assert res.exit_code == 0
        assert "| L0" in res.output
        assert "Coverage:" in res.output

    @pytest.mark.lmtrust(layer="L6", direction="D12")
    def test_cross_layer_line_consistency(self, tmp_path):
        """L6 x D12 (Cross-Layer Consistency): Coordinates match across AST, CLI, and SARIF."""
        test_file = tmp_path / "sample.py"
        test_file.write_text(
            "# Line 1\n"
            "# Line 2\n"
            "def target_func():\n"  # Line 3
            "    return 1 / 0\n",   # Line 4
            encoding="utf-8",
        )
        finding = DiagnosticFinding(
            kind=DiagnosticKind.LOGIC_BUG,
            title="Zero div",
            function="target_func",
            line=4,
            description="divide by zero",
            poc_scenario="target_func()",
            suggested_layer="L4",
            suggested_direction="D1",
            severity="HIGH",
        )
        res = AuditResult(source_file=str(test_file), findings=[finding])
        sarif = format_combined_sarif([res])
        sarif_line = sarif["runs"][0]["results"][0]["locations"][0]["physicalLocation"]["region"]["startLine"]
        assert sarif_line == 4


# ═════════════════════════════════════════════════════════════════════════════
# L7: Compositional Failure — «Два сбоя одновременно»
# ═════════════════════════════════════════════════════════════════════════════


class TestL7Compositional:
    """L7: Handling multiple simultaneous failures."""

    @pytest.mark.lmtrust(layer="L7", direction="D4")
    def test_compositional_solver_unavailable_and_invalid_arguments(self):
        """L7 x D4: Both solver unavailable AND invalid bit arguments provided."""
        engine = SMTVerificationEngine()
        engine.smt = None  # SMT is broken/missing

        # Out-of-bounds bits parameter validation must happen before solver dispatch
        with pytest.raises(ValueError, match="bits must be a positive integer"):
            engine.verify_integer_bounds("x", -5, 0, 10, lambda x: x == 5)


# ═════════════════════════════════════════════════════════════════════════════
# L8: Temporal — «Зависит ли порядок?»
# ═════════════════════════════════════════════════════════════════════════════


class TestL8Temporal:
    """L8: Order independence across arguments, calls, and solver assertions."""

    @pytest.mark.lmtrust(layer="L8", direction="D7")
    def test_temporal_cli_argument_order_independence(self, tmp_path):
        """L8 x D7: Changing the order of CLI options yields identical results."""
        runner = CliRunner()
        f = tmp_path / "dummy.py"
        f.write_text("def f(): pass\n", encoding="utf-8")

        # Order 1: --format json then [target]
        res1 = runner.invoke(cli, ["coverage", str(f), "--format", "json"])
        # Order 2: --format json before [target]
        res2 = runner.invoke(cli, ["coverage", "--format", "json", str(f)])

        assert res1.exit_code == res2.exit_code
        data1 = json.loads(res1.output)
        data2 = json.loads(res2.output)
        assert data1["covered_count"] == data2["covered_count"]

    @pytest.mark.lmtrust(layer="L8", direction="D6")
    def test_temporal_smt_assertion_order_independence(self):
        """L8 x D6: Adding assertions in different order yields identical satisfiability."""
        engine = SMTVerificationEngine()
        if not engine.available:
            pytest.skip("SMT solver not available")

        # Order 1: A then B
        def order1(ctx, smt):
            x = smt.BitVec("x", 16, ctx=ctx)
            return [(x > 10), (x < 20), (x == 15)]

        # Order 2: B then A
        def order2(ctx, smt):
            x = smt.BitVec("x", 16, ctx=ctx)
            return [(x == 15), (x < 20), (x > 10)]

        res1 = engine.check_satisfiability(order1)
        res2 = engine.check_satisfiability(order2)
        assert res1.status == res2.status == "SAT"


# ═════════════════════════════════════════════════════════════════════════════
# L9: Negative Space — «Что НЕ должно происходить?»
# ═════════════════════════════════════════════════════════════════════════════


class TestL9NegativeSpace:
    """L9: Verifying strict absence of forbidden side-effects, leaks, or false success."""

    @pytest.mark.lmtrust(layer="L9", direction="D3")
    def test_negative_space_no_unprompted_file_mutation(self, tmp_path):
        """L9 x D3: Files on disk must NEVER be mutated unless apply_patch=True."""
        f = tmp_path / "source.py"
        original_code = "def f(): return 1\n"
        f.write_text(original_code, encoding="utf-8")

        finding = DiagnosticFinding(
            kind=DiagnosticKind.LOGIC_BUG,
            title="Bug",
            function="f",
            line=1,
            description="bug",
            poc_scenario="f()",
            suggested_layer="L4",
            suggested_direction="D1",
            severity="HIGH",
        )

        provider = CallableProvider(lambda sys_p, usr_p: "def f(): return 2\n")
        # Explicitly apply_patch=False
        res = heal_file(f, finding=finding, provider=provider, apply_patch=False)
        assert res.success is True
        # File on disk MUST be untouched
        assert f.read_text(encoding="utf-8") == original_code

    @pytest.mark.lmtrust(layer="L9", direction="D5")
    def test_negative_space_no_temp_directory_leak(self, tmp_path):
        """L9 x D5: Running sandbox must not leave leaked temp folders in target dir."""
        test_file = tmp_path / "test_simple.py"
        test_file.write_text("def test_ok(): pass\n", encoding="utf-8")

        before_files = set(tmp_path.iterdir())
        run_pytest_sandbox(test_file)
        after_files = set(tmp_path.iterdir())

        # No new temporary files/directories created in tmp_path (except standard pytest/python caches)
        new_items = after_files - before_files
        assert not new_items or all(".pytest_cache" in p.name or "__pycache__" in p.name for p in new_items)

    @pytest.mark.lmtrust(layer="L9", direction="D10")
    def test_negative_space_smt_never_claims_unsat_on_violation(self):
        """L9 x D10: SMT solver must NEVER claim UNSAT when a counterexample exists."""
        engine = SMTVerificationEngine()
        if not engine.available:
            pytest.skip("SMT solver not available")

        # x + 1 == x is impossible -> UNSAT for equivalence check of x+1 vs x
        # This means diff (x + 1 != x) is ALWAYS SAT (counterexamples exist everywhere!)
        res = engine.prove_equivalence(
            "x",
            16,
            orig_fn=lambda x: x + 1,
            opt_fn=lambda x: x,
        )
        assert res.is_unsat is False
        assert res.is_sat is True
