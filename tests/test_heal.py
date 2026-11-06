"""test_heal.py — Comprehensive tests for Closed-Loop Self-Healing engine (heal.py).

Covers:
- L0 Smoke: HealResult creation, summaries, diff extraction, fence stripping, prompt builders
- L1 Contract: No defects scenario, successful patch generation, apply_patch disk write
- L2 Boundary: max_retries=0 (no UnboundLocalError), negative max_retries validation, custom findings
- L4 Adversarial: Syntax invalid patches, unchanged/empty patches, retry exhaustion
- L6 Multi-language: C# and Rust profiles prompting with correct language & framework
"""

from __future__ import annotations

import json
from pathlib import Path
import pytest

from lmtrust.analyze import (
    AuditResult,
    CallableProvider,
    DiagnosticFinding,
    DiagnosticKind,
)
from lmtrust.heal import (
    HealResult,
    _build_patch_system_prompt,
    _build_poc_system_prompt,
    _strip_fences,
    heal_file,
)
from lmtrust.profiles.csharp import CSharpProfile
from lmtrust.profiles.python import PythonProfile
from lmtrust.profiles.rust import RustProfile


# ── L0: TestSmoke ─────────────────────────────────────────────────────────────


class TestSmoke:
    """L0: Smoke tests for data structures and pure utility functions."""

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_heal_result_diff_empty(self):
        res = HealResult(source_file="foo.py")
        assert res.diff() == ""

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_heal_result_summary_healed(self):
        finding = DiagnosticFinding(
            kind=DiagnosticKind.LOGIC_BUG,
            title="Zero division",
            function="calc",
            line=10,
            description="division by zero",
            poc_scenario="calc(0)",
            suggested_layer="L4",
            suggested_direction="D1",
            severity="HIGH",
        )
        res = HealResult(source_file="math.py", finding=finding, success=True, attempts_made=1)
        assert "[✅ HEALED]" in res.summary()
        assert "Zero division" in res.summary()

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_heal_result_summary_failed(self):
        res = HealResult(source_file="math.py", success=False, attempts_made=3)
        assert "[❌ FAILED]" in res.summary()

    @pytest.mark.lmtrust(layer="L0", direction="D3")
    def test_strip_fences(self):
        assert _strip_fences("```python\nprint('hello')\n```") == "print('hello')"
        assert _strip_fences("```csharp\nint x = 1;\n```") == "int x = 1;"
        assert _strip_fences("raw text") == "raw text"

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_build_prompts(self):
        poc_p = _build_poc_system_prompt("rust", "cargo-test")
        assert "rust" in poc_p
        assert "cargo-test" in poc_p

        patch_p = _build_patch_system_prompt("csharp")
        assert "csharp" in patch_p


# ── L1: TestContract ──────────────────────────────────────────────────────────


class TestContract:
    """L1: Contract tests verifying core healing workflows."""

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_heal_result_diff_unified(self):
        res = HealResult(
            source_file="code.py",
            original_code="def f():\n    return 1\n",
            patched_code="def f():\n    return 2\n",
        )
        diff = res.diff()
        assert "--- a/code.py" in diff
        assert "+++ b/code.py" in diff
        assert "-    return 1" in diff
        assert "+    return 2" in diff

    @pytest.mark.lmtrust(layer="L1", direction="D4")
    def test_heal_file_no_defects_found(self, tmp_path):
        f = tmp_path / "clean.py"
        f.write_text("def add(a, b): return a + b\n", encoding="utf-8")
        provider = CallableProvider(lambda sys_p, usr_p: json.dumps({"findings": []}))

        res = heal_file(f, provider=provider)
        assert res.success is True
        assert res.error_message == "No defects found to heal."
        assert res.original_code == res.patched_code

    @pytest.mark.lmtrust(layer="L1", direction="D4")
    def test_heal_file_successful_patch(self, tmp_path):
        f = tmp_path / "calc.py"
        original = "def div(a, b):\n    return a / b\n"
        f.write_text(original, encoding="utf-8")

        audit_json = json.dumps({
            "findings": [{
                "kind": "LOGIC_BUG",
                "title": "Zero division error",
                "function": "div",
                "line": 2,
                "description": "dividing by zero",
                "poc_scenario": "div(1, 0)",
                "suggested_layer": "L4",
                "suggested_direction": "D1",
                "severity": "HIGH",
            }]
        })

        patched_code = (
            "def div(a, b):\n"
            "    if b == 0:\n"
            "        raise ValueError('b cannot be zero')\n"
            "    return a / b\n"
        )

        def mock_complete(sys_p, usr_p):
            if "Logic Vulnerability Hunter" in sys_p:
                return audit_json
            if "adversarial test engineer" in sys_p:
                return "def test_div(): div(1, 0)"
            # Patch prompt
            return f"```python\n{patched_code}\n```"

        provider = CallableProvider(mock_complete)
        res = heal_file(f, provider=provider, apply_patch=False)

        assert res.success is True
        assert res.attempts_made == 1
        assert res.original_code == original
        assert res.patched_code == patched_code
        assert "+        raise ValueError('b cannot be zero')" in res.diff()
        # Original file unchanged when apply_patch=False
        assert f.read_text(encoding="utf-8") == original

    @pytest.mark.lmtrust(layer="L1", direction="D3")
    def test_heal_file_apply_patch_writes_to_disk(self, tmp_path):
        f = tmp_path / "fix_disk.py"
        original = "def f(): return None\n"
        f.write_text(original, encoding="utf-8")

        finding = DiagnosticFinding(
            kind=DiagnosticKind.LOGIC_BUG,
            title="None deref",
            function="f",
            line=1,
            description="returns None",
            poc_scenario="f().foo",
            suggested_layer="L4",
            suggested_direction="D4",
            severity="HIGH",
        )

        patched = "def f(): return 42\n"
        provider = CallableProvider(lambda sys_p, usr_p: patched)

        res = heal_file(f, finding=finding, provider=provider, apply_patch=True)
        assert res.success is True
        assert f.read_text(encoding="utf-8") == patched


# ── L2: TestBoundary ──────────────────────────────────────────────────────────


class TestBoundary:
    """L2: Boundary condition tests for heal_file."""

    @pytest.mark.lmtrust(layer="L2", direction="D1")
    def test_heal_file_max_retries_zero(self, tmp_path):
        """Boundary: max_retries=0 must NOT raise UnboundLocalError; returns attempts_made=0."""
        f = tmp_path / "zero_retries.py"
        f.write_text("def foo(): pass\n", encoding="utf-8")

        finding = DiagnosticFinding(
            kind=DiagnosticKind.LOGIC_BUG,
            title="Boundary defect",
            function="foo",
            line=1,
            description="test defect",
            poc_scenario="foo()",
            suggested_layer="L4",
            suggested_direction="D1",
            severity="HIGH",
        )

        provider = CallableProvider(lambda sys_p, usr_p: "def foo(): pass\n")
        res = heal_file(f, finding=finding, provider=provider, max_retries=0)

        assert res.success is False
        assert res.attempts_made == 0
        assert "Failed to generate valid patch after 0 attempt(s)" in res.error_message

    @pytest.mark.lmtrust(layer="L2", direction="D1")
    def test_heal_file_negative_max_retries_raises(self, tmp_path):
        """Boundary: negative max_retries raises ValueError."""
        f = tmp_path / "neg.py"
        f.write_text("def f(): pass\n", encoding="utf-8")

        with pytest.raises(ValueError, match="max_retries must be non-negative"):
            heal_file(f, max_retries=-1)


# ── L4: TestAdversarial ───────────────────────────────────────────────────────


class TestAdversarial:
    """L4: Adversarial tests verifying robust error and retry handling."""

    @pytest.mark.lmtrust(layer="L4", direction="D4")
    def test_invalid_syntax_retries_exhausted(self, tmp_path):
        f = tmp_path / "bad_syntax.py"
        f.write_text("def f(): pass\n", encoding="utf-8")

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

        # Provider always returns invalid Python syntax
        provider = CallableProvider(lambda sys_p, usr_p: "def invalid_syntax(:::")
        res = heal_file(f, finding=finding, provider=provider, max_retries=2)

        assert res.success is False
        assert res.attempts_made == 2
        assert "syntax validation" in res.error_message

    @pytest.mark.lmtrust(layer="L4", direction="D4")
    def test_unchanged_patch_fails(self, tmp_path):
        f = tmp_path / "unchanged.py"
        code = "def f(): return 1\n"
        f.write_text(code, encoding="utf-8")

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

        # Provider returns the exact same code
        provider = CallableProvider(lambda sys_p, usr_p: code)
        res = heal_file(f, finding=finding, provider=provider, max_retries=2)

        assert res.success is False
        assert res.attempts_made == 2
        assert "Patch did not modify source" in res.error_message


# ── L6: TestMultiLanguage ─────────────────────────────────────────────────────


class TestMultiLanguage:
    """L6: Cross-language integration verifying profile language propagation."""

    @pytest.mark.lmtrust(layer="L6", direction="D7")
    def test_heal_file_csharp_profile(self, tmp_path):
        f = tmp_path / "Game.cs"
        f.write_text("public class Game { public int Health = 100; }", encoding="utf-8")

        recorded_prompts = []

        def mock_complete(sys_p, usr_p):
            recorded_prompts.append((sys_p, usr_p))
            if "adversarial test engineer" in sys_p:
                return "[Fact] public void Test() {}"
            return "public class Game { public int Health = 120; }"

        provider = CallableProvider(mock_complete)
        profile = CSharpProfile()

        finding = DiagnosticFinding(
            kind=DiagnosticKind.LOGIC_BUG,
            title="Health issue",
            function="Game",
            line=1,
            description="health",
            poc_scenario="Game.Health",
            suggested_layer="L4",
            suggested_direction="D1",
            severity="HIGH",
        )

        res = heal_file(f, finding=finding, provider=provider, profile=profile, max_retries=1)
        assert res.success is True
        # Verify csharp was passed in prompt
        assert any("csharp" in usr_p for _, usr_p in recorded_prompts)
        assert any("csharp" in sys_p for sys_p, _ in recorded_prompts)

    @pytest.mark.lmtrust(layer="L6", direction="D7")
    def test_heal_file_rust_profile(self, tmp_path):
        f = tmp_path / "lib.rs"
        f.write_text("pub fn score() -> i32 { 10 }", encoding="utf-8")

        recorded_prompts = []

        def mock_complete(sys_p, usr_p):
            recorded_prompts.append((sys_p, usr_p))
            if "adversarial test engineer" in sys_p:
                return "#[test] fn test() {}"
            return "pub fn score() -> i32 { 20 }"

        provider = CallableProvider(mock_complete)
        profile = RustProfile()

        finding = DiagnosticFinding(
            kind=DiagnosticKind.LOGIC_BUG,
            title="Score issue",
            function="score",
            line=1,
            description="score",
            poc_scenario="score()",
            suggested_layer="L4",
            suggested_direction="D1",
            severity="HIGH",
        )

        res = heal_file(f, finding=finding, provider=provider, profile=profile, max_retries=1)
        assert res.success is True
        # Verify rust was passed in prompt
        assert any("rust" in usr_p for _, usr_p in recorded_prompts)
        assert any("rust" in sys_p for sys_p, _ in recorded_prompts)
