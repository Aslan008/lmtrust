"""tests/dogfood/test_dogfood_csharp_profile.py — Deep dogfood tests for CSharpProfile.

Tests all methods and edge cases of CSharpProfile (LanguageProfile protocol implementation for C#):
- Roslyn-based AST extraction, parameters, classes, and async methods
- Test execution and dotnet test error parsing
- Marker extraction and syntax validation
- Layer auto-detection (stateful classes, file I/O, concurrency)
- Deriving templates, prompts, and skeletons
- Runtime heal prompt construction
- Boundary conditions and invalid inputs
"""

from __future__ import annotations

from pathlib import Path

import pytest

from lmtrust.profile import FunctionInfo, TestError, TestRunResult
from lmtrust.profiles.csharp import CSharpProfile


@pytest.fixture
def csharp_profile():
    return CSharpProfile()


# ── Metadata & Attributes ─────────────────────────────────────────────────────


class TestCSharpProfileAttributes:
    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_profile_attributes(self, csharp_profile):
        assert csharp_profile.language == "csharp"
        assert csharp_profile.file_extension == ".cs"
        assert csharp_profile.test_file_pattern == "*Tests.cs"
        assert csharp_profile.test_framework == "xUnit"
        assert csharp_profile.mutation_tool == "Stryker.NET"

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_csharp_test_error_formatting(self, csharp_profile):
        errors = [
            TestError(
                test_name="MyProject.Tests.CalculatorTests.Test_DivideByZero",
                error_type="AssertFailed",
                error_message="Assert.Equal() Failure: Expected 0, Actual System.DivideByZeroException",
                traceback="at MyProject.Calculator.Divide(Int32 a, Int32 b)",
            )
        ]
        formatted = csharp_profile.format_errors_for_healing(errors)
        assert "MyProject.Tests.CalculatorTests.Test_DivideByZero" in formatted
        assert "AssertFailed" in formatted
        assert "DivideByZeroException" in formatted
        assert "MyProject.Calculator.Divide" in formatted

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_csharp_format_errors_empty(self, csharp_profile):
        assert "No specific errors" in csharp_profile.format_errors_for_healing([])


# ── Code Analysis & Syntax ────────────────────────────────────────────────────


class TestCSharpProfileSyntaxAndAnalysis:
    @pytest.mark.lmtrust(layer="L1", direction="D3")
    def test_validate_syntax_valid(self, csharp_profile):
        code = "public class Foo { public int Bar() => 42; }"
        assert csharp_profile.validate_syntax(code) is True

    @pytest.mark.lmtrust(layer="L2", direction="D4")
    def test_validate_syntax_invalid(self, csharp_profile):
        code = "public class Foo { public int Bar( broken syntax"
        assert csharp_profile.validate_syntax(code) is False

    @pytest.mark.lmtrust(layer="L2", direction="D9")
    def test_validate_syntax_empty_and_whitespace(self, csharp_profile):
        assert csharp_profile.validate_syntax("") is False
        assert csharp_profile.validate_syntax("   \n\t  ") is False

    @pytest.mark.lmtrust(layer="L1", direction="D3")
    def test_count_test_functions(self, csharp_profile):
        code = """
        public class TestSuite
        {
            [Fact]
            public void Test_One() { }

            [Theory]
            public void Test_Two() { }

            public void HelperMethod() { }
        }
        """
        assert csharp_profile.count_test_functions(code) == 2

    @pytest.mark.lmtrust(layer="L2", direction="D9")
    def test_count_test_functions_none_raises(self, csharp_profile):
        with pytest.raises(TypeError, match="code must be a string"):
            csharp_profile.count_test_functions(None)

    @pytest.mark.lmtrust(layer="L1", direction="D3")
    def test_extract_markers(self, csharp_profile):
        code = """
        public class Tests
        {
            [Fact]
            [Lmtrust(Layer = "L0", Direction = "D1")]
            public void Test_Alpha() { }

            [Fact]
            [Lmtrust(Layer = "L4", Direction = "D4")]
            public void Test_Beta() { }
        }
        """
        markers = csharp_profile.extract_markers(code)
        assert ("L0", "D1") in markers
        assert ("L4", "D4") in markers

    @pytest.mark.lmtrust(layer="L2", direction="D9")
    def test_check_undefined_names_empty(self, csharp_profile):
        assert csharp_profile.check_undefined_names("var x = 123;") == []


# ── Function & Layer Extraction ───────────────────────────────────────────────


class TestCSharpProfileExtraction:
    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_extract_functions_class_methods(self, csharp_profile):
        source = """
        namespace MyCompany.Core
        {
            public class PaymentProcessor
            {
                public PaymentProcessor(int id) { }
                public bool ProcessPayment(string card, double amount) => true;
                public async Task<int> RefundAsync(string txId) => 0;
            }
        }
        """
        funcs = csharp_profile.extract_functions(source)
        assert len(funcs) >= 2

        names = {f.name: f for f in funcs}
        assert "ProcessPayment" in names
        assert "RefundAsync" in names

        proc = names["ProcessPayment"]
        assert proc.class_name == "PaymentProcessor"
        assert proc.is_method is True
        assert proc.params == ["card", "amount"]

    @pytest.mark.lmtrust(layer="L1", direction="D2")
    def test_auto_detect_layers_stateful(self, csharp_profile):
        source = """
        public class Player
        {
            private int _health;
            public void TakeDamage(int dmg) { _health -= dmg; }
        }
        """
        layers = csharp_profile.auto_detect_layers(source)
        assert "L0" in layers
        assert "L1" in layers
        assert "L5" in layers
        assert "L4b" in layers

    @pytest.mark.lmtrust(layer="L1", direction="D6")
    def test_auto_detect_layers_concurrent(self, csharp_profile):
        source = """
        public class Worker
        {
            public async Task RunAsync() { await Task.Yield(); }
        }
        """
        layers = csharp_profile.auto_detect_layers(source)
        assert "D6" in layers or "L8" in layers

    @pytest.mark.lmtrust(layer="L1", direction="D5")
    def test_auto_detect_layers_pure(self, csharp_profile):
        source = """
        public static class MathUtil
        {
            public static int Add(int a, int b) => a + b;
        }
        """
        layers = csharp_profile.auto_detect_layers(source)
        assert "L0" in layers
        assert "L1" in layers
        assert "L2" in layers


# ── Code Generation & Template Support ─────────────────────────────────────────


class TestCSharpProfileCodeGen:
    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_system_prompt_and_suffix(self, csharp_profile):
        prompt = csharp_profile.system_prompt()
        assert "blind spot test generator" in prompt.lower()
        assert "xunit" in prompt.lower()

        suffix = csharp_profile.generation_prompt_suffix("using SuperApp.Services;")
        assert "using SuperApp.Services;" in suffix

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_test_template_generation(self, csharp_profile):
        funcs = [
            FunctionInfo(name="Execute", params=["int a", "int b"], is_method=True, class_name="Engine"),
        ]
        template = csharp_profile.test_template(funcs, ["L0", "L1", "L4b"], "Engine")
        assert "using Xunit;" in template
        assert "using Engine;" in template
        assert "Test_Execute_L0" in template
        assert "Test_Execute_L1" in template
        assert "Test_Execute_L4b" in template
        assert "public class TestBlindSpots" in template
