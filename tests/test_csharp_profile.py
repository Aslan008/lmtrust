"""Tests for CSharpProfile — C# language backend for LMTrust.

Two test tiers:
  1. Unit tests (mock _call_tool) — verify Python wrapping logic, no .NET SDK needed.
  2. Integration tests (real Roslyn tool) — verify actual C# analysis, needs built tool.
"""

import json
import subprocess
from pathlib import Path

import pytest

from lmtrust.profiles import get_profile, detect_language
from lmtrust.profiles.csharp import CSharpProfile
from lmtrust.profile import FunctionInfo, TestError, TestRunResult


# ─── Fixtures ─────────────────────────────────────────────────────────────────

@pytest.fixture
def profile():
    return CSharpProfile()


@pytest.fixture
def sample_csharp_source():
    """A sample C# source file with a calculator class."""
    return """\
using System;

namespace MyProject
{
    public class Calculator
    {
        private int _counter = 0;

        public int Add(int a, int b)
        {
            return a + b;
        }

        public double Divide(int a, int b)
        {
            return a / b;
        }

        public async Task<int> ComputeAsync(int x)
        {
            await Task.Delay(100);
            return x * 2;
        }
    }

    public static class Helper
    {
        public static int Square(int n)
        {
            return n * n;
        }
    }
}
"""


@pytest.fixture
def sample_csharp_tests():
    """A sample C# test file with xUnit tests and Lmtrust markers."""
    return """\
using Xunit;
using MyProject;

public class TestSmoke
{
    [Fact]
    [Lmtrust(Layer = "L0", Direction = "D1")]
    public void Test_Add_ReturnsSum()
    {
        var calc = new Calculator();
        var result = calc.Add(2, 3);
        Assert.Equal(5, result);
    }
}

public class TestEdgeCases
{
    [Fact]
    [Lmtrust(Layer = "L2", Direction = "D1")]
    public void Test_Divide_ByZero()
    {
        var calc = new Calculator();
        var result = calc.Divide(10, 0);
    }

    [Fact]
    public void Test_Divide_Overflow()
    {
        var calc = new Calculator();
        var result = calc.Divide(int.MaxValue, 1);
    }
}
"""


# ─── Tool availability check ──────────────────────────────────────────────────

def _tool_available() -> bool:
    """Check if lmtrust-csharp tool is built and available."""
    project_dir = Path(__file__).resolve().parent.parent / "lmtrust-csharp"
    dll_path = project_dir / "bin" / "Release" / "net8.0" / "lmtrust-csharp.dll"
    return dll_path.exists()


skip_no_tool = pytest.mark.skipif(
    not _tool_available(), reason="lmtrust-csharp tool not built — run 'dotnet build -c Release' in lmtrust-csharp/"
)


# ═══════════════════════════════════════════════════════════════════════════════
# TIER 1: UNIT TESTS (mock _call_tool — no .NET SDK required)
# ═══════════════════════════════════════════════════════════════════════════════

class TestUnitSmoke:
    """L0: Basic instantiation and identity — no tool calls needed."""

    def test_profile_instantiable(self, profile):
        assert profile is not None

    def test_language_attribute(self, profile):
        assert profile.language == "csharp"

    def test_file_extension(self, profile):
        assert profile.file_extension == ".cs"

    def test_test_file_pattern(self, profile):
        assert profile.test_file_pattern == "*Tests.cs"

    def test_test_framework(self, profile):
        assert profile.test_framework == "xUnit"

    def test_mutation_tool(self, profile):
        assert profile.mutation_tool == "Stryker.NET"

    def test_get_profile_csharp(self):
        p = get_profile("csharp")
        assert isinstance(p, CSharpProfile)

    def test_detect_language_cs(self):
        assert detect_language("src/MyProject/Calculator.cs") == "csharp"

    def test_detect_language_cs_uppercase(self):
        assert detect_language("Calculator.CS") == "csharp"

    def test_detect_language_unsupported(self):
        with pytest.raises(ValueError, match="Cannot detect language"):
            detect_language("file.rb")

    def test_get_profile_unsupported_language(self):
        with pytest.raises(ValueError, match="Unsupported language"):
            get_profile("ruby")

    def test_get_profile_default_is_python(self):
        p = get_profile()
        assert p.language == "python"

    def test_detect_language_py_still_works(self):
        assert detect_language("foo.py") == "python"

    def test_csharp_profile_satisfies_protocol(self, profile):
        required_methods = [
            "parse_coverage", "run_tests", "format_errors_for_healing",
            "run_mutations", "validate_syntax", "count_test_functions",
            "extract_markers", "check_undefined_names", "extract_functions",
            "auto_detect_layers", "all_function_names",
            "functions_containing_lines", "system_prompt",
            "generation_prompt_suffix", "test_template", "derive_import",
            "runtime_heal_prompt",
        ]
        for method in required_methods:
            assert hasattr(profile, method), f"Missing method: {method}"

    def test_csharp_profile_attributes(self, profile):
        assert hasattr(profile, "language")
        assert hasattr(profile, "file_extension")
        assert hasattr(profile, "test_file_pattern")
        assert hasattr(profile, "test_framework")
        assert hasattr(profile, "mutation_tool")


class TestUnitWrapping:
    """L1: Verify Python wrapping logic — JSON → dataclass conversion."""

    def test_validate_syntax_true(self, profile, monkeypatch):
        monkeypatch.setattr(profile, "_call_tool",
            lambda cmd, src, extra=None: {"valid": True, "errors": []})
        assert profile.validate_syntax("public class A { }") is True

    def test_validate_syntax_false(self, profile, monkeypatch):
        monkeypatch.setattr(profile, "_call_tool",
            lambda cmd, src, extra=None: {"valid": False, "errors": ["CS1002: ; expected"]})
        assert profile.validate_syntax("public class A {") is False

    def test_validate_syntax_empty_no_tool_call(self, profile, monkeypatch):
        """Empty string should return False without calling the tool."""
        called = []
        monkeypatch.setattr(profile, "_call_tool",
            lambda cmd, src, extra=None: called.append(cmd) or {"valid": True, "errors": []})
        assert profile.validate_syntax("") is False
        assert called == []  # Tool should NOT have been called

    def test_validate_syntax_whitespace_no_tool_call(self, profile, monkeypatch):
        called = []
        monkeypatch.setattr(profile, "_call_tool",
            lambda cmd, src, extra=None: called.append(cmd) or {"valid": True, "errors": []})
        assert profile.validate_syntax("   \n\t  ") is False
        assert called == []

    def test_count_test_functions_returns_int(self, profile, monkeypatch):
        monkeypatch.setattr(profile, "_call_tool",
            lambda cmd, src, extra=None: {"count": 3})
        assert profile.count_test_functions("code") == 3

    def test_count_test_functions_none_raises(self, profile):
        with pytest.raises(TypeError, match="code must be a string"):
            profile.count_test_functions(None)

    def test_extract_markers_returns_tuples(self, profile, monkeypatch):
        monkeypatch.setattr(profile, "_call_tool",
            lambda cmd, src, extra=None: [
                {"layer": "L0", "direction": "D1"},
                {"layer": "L2", "direction": "D1"},
            ])
        markers = profile.extract_markers("code")
        assert isinstance(markers, list)
        assert ("L0", "D1") in markers
        assert ("L2", "D1") in markers
        for m in markers:
            assert isinstance(m, tuple)
            assert len(m) == 2

    def test_extract_functions_returns_function_info(self, profile, monkeypatch):
        monkeypatch.setattr(profile, "_call_tool",
            lambda cmd, src, extra=None: [
                {"name": "Add", "params": ["a", "b"], "isMethod": True,
                 "className": "Calculator", "lineno": 4, "isAsync": False},
                {"name": "ComputeAsync", "params": ["x"], "isMethod": True,
                 "className": "Calculator", "lineno": 10, "isAsync": True},
            ])
        funcs = profile.extract_functions("source")
        assert len(funcs) == 2
        assert isinstance(funcs[0], FunctionInfo)
        assert funcs[0].name == "Add"
        assert funcs[0].params == ["a", "b"]
        assert funcs[0].is_method is True
        assert funcs[0].class_name == "Calculator"
        assert funcs[0].lineno == 4
        assert funcs[0].is_async is False
        assert funcs[1].name == "ComputeAsync"
        assert funcs[1].is_async is True

    def test_all_function_names_returns_list_of_str(self, profile, monkeypatch):
        monkeypatch.setattr(profile, "_call_tool",
            lambda cmd, src, extra=None: ["Calculator.Add", "Helper.Square"])
        names = profile.all_function_names("source")
        assert names == ["Calculator.Add", "Helper.Square"]
        for n in names:
            assert isinstance(n, str)

    def test_functions_containing_lines_passes_lines_arg(self, profile, monkeypatch):
        captured = []
        def mock(cmd, src, extra=None):
            captured.append(extra)
            return ["Calculator.Add"]
        monkeypatch.setattr(profile, "_call_tool", mock)
        result = profile.functions_containing_lines("source", [9, 10])
        assert result == ["Calculator.Add"]
        assert captured[0] == ["--lines", "9,10"]

    def test_auto_detect_layers_returns_list_of_str(self, profile, monkeypatch):
        monkeypatch.setattr(profile, "_call_tool",
            lambda cmd, src, extra=None: ["L0", "L1", "L2", "L3", "L4"])
        layers = profile.auto_detect_layers("source")
        assert layers == ["L0", "L1", "L2", "L3", "L4"]
        for l in layers:
            assert isinstance(l, str)

    def test_parse_coverage_returns_test_items(self, profile, monkeypatch):
        monkeypatch.setattr(profile, "_call_tool",
            lambda cmd, src, extra=None: [
                {"name": "Test_Add", "className": "TestSmoke", "layer": "L0",
                 "direction": "D1", "source": "marker", "lineno": 5,
                 "targetFunctions": ["Add"]},
            ])
        from lmtrust.coverage import TestItem
        items = profile.parse_coverage("test_source")
        assert len(items) == 1
        assert isinstance(items[0], TestItem)
        assert items[0].name == "Test_Add"
        assert items[0].class_name == "TestSmoke"
        assert items[0].layer == "L0"
        assert items[0].direction == "D1"
        assert items[0].source == "marker"
        assert items[0].target_functions == ("Add",)

    def test_parse_coverage_empty_response(self, profile, monkeypatch):
        monkeypatch.setattr(profile, "_call_tool",
            lambda cmd, src, extra=None: [])
        assert profile.parse_coverage("source") == []

    def test_tool_failure_raises_runtime_error(self, profile, monkeypatch):
        def failing(cmd, src, extra=None):
            raise RuntimeError("lmtrust-csharp failed: something went wrong")
        monkeypatch.setattr(profile, "_call_tool", failing)
        with pytest.raises(RuntimeError, match="lmtrust-csharp failed"):
            profile.validate_syntax("code")


class TestUnitPythonOnly:
    """L1: Python-only methods — no tool calls, no mocking needed."""

    def test_check_undefined_names_always_empty(self, profile):
        assert profile.check_undefined_names("var x = undefined_name;") == []

    def test_system_prompt_returns_str(self, profile):
        prompt = profile.system_prompt()
        assert isinstance(prompt, str)
        assert len(prompt) > 100

    def test_system_prompt_mentions_xunit(self, profile):
        prompt = profile.system_prompt()
        assert "xUnit" in prompt
        assert "[Fact]" in prompt

    def test_system_prompt_mentions_lmtrust(self, profile):
        prompt = profile.system_prompt()
        assert "Lmtrust" in prompt

    def test_system_prompt_mentions_csharp(self, profile):
        prompt = profile.system_prompt()
        assert "csharp" in prompt.lower() or "C#" in prompt

    def test_system_prompt_no_python(self, profile):
        prompt = profile.system_prompt()
        assert "pytest" not in prompt.lower()
        assert "def test_" not in prompt

    def test_generation_prompt_suffix_returns_str(self, profile):
        suffix = profile.generation_prompt_suffix("using MyProject;")
        assert isinstance(suffix, str)
        assert "MyProject" in suffix
        assert "csharp" in suffix

    def test_generation_prompt_suffix_empty(self, profile):
        assert profile.generation_prompt_suffix("") == ""

    def test_derive_import_returns_str(self, profile):
        result = profile.derive_import("src/MyProject/Calculator.cs")
        assert isinstance(result, str)
        assert result.startswith("using ")

    def test_derive_import_no_directory(self, profile):
        result = profile.derive_import("Calculator.cs")
        assert "Calculator" in result

    def test_derive_import_with_src(self, profile):
        result = profile.derive_import("src/MyProject/Calculator.cs")
        assert "MyProject" in result
        assert "src" not in result

    def test_derive_import_nested(self, profile):
        result = profile.derive_import("src/MyProject/Models/User.cs")
        assert "MyProject" in result
        assert "Models" in result

    def test_derive_import_strips_test_dirs(self, profile):
        result = profile.derive_import("tests/MyProject/Calculator.cs")
        assert "tests" not in result.lower()
        assert "MyProject" in result

    def test_runtime_heal_prompt_returns_str(self, profile):
        errors = [TestError("Test1", "AssertFailed", "Expected 5 but got 3")]
        result = profile.runtime_heal_prompt("output", errors, "code", "prompt")
        assert isinstance(result, str)
        assert "csharp" in result.lower()

    def test_runtime_heal_prompt_mentions_dotnet(self, profile):
        errors = [TestError("Test1", "AssertFailed", "msg")]
        prompt = profile.runtime_heal_prompt("output", errors, "code", "orig")
        assert "dotnet" in prompt.lower()

    def test_runtime_heal_prompt_no_python(self, profile):
        errors = [TestError("Test1", "AssertFailed", "msg")]
        prompt = profile.runtime_heal_prompt("output", errors, "code", "orig")
        assert "pytest" not in prompt.lower()

    def test_format_errors_for_healing_returns_str(self, profile):
        errors = [TestError("Test1", "AssertFailed", "message")]
        result = profile.format_errors_for_healing(errors)
        assert isinstance(result, str)
        assert "Test1" in result

    def test_format_errors_empty(self, profile):
        result = profile.format_errors_for_healing([])
        assert "No specific errors" in result

    def test_test_template_generates_csharp(self, profile):
        funcs = [FunctionInfo(name="Add", params=["a", "b"], is_method=True, class_name="Calculator")]
        template = profile.test_template(funcs, ["L0", "L2"], "MyProject")
        assert "using Xunit;" in template
        assert "using MyProject;" in template
        assert "[Fact]" in template
        assert "[Lmtrust" in template
        assert "public class TestBlindSpots" in template

    def test_test_template_includes_all_layers(self, profile):
        funcs = [FunctionInfo(name="Add", params=[], is_method=False)]
        template = profile.test_template(funcs, ["L0", "L4", "L9"], "Test")
        assert 'Layer = "L0"' in template
        assert 'Layer = "L4"' in template
        assert 'Layer = "L9"' in template


class TestUnitTestExecution:
    """L1: Test execution and mutation testing — mock subprocess."""

    def test_run_tests_file_not_found(self, profile, monkeypatch):
        """run_tests should handle FileNotFoundError when dotnet is not installed."""
        def fake_run(*args, **kwargs):
            raise FileNotFoundError("dotnet not found")
        monkeypatch.setattr("lmtrust.profiles.csharp.subprocess.run", fake_run)
        result = profile.run_tests("test.cs")
        assert result.exit_code == -1
        assert result.error_count == 1
        assert "dotnet CLI not found" in result.errors[0].error_message

    def test_parse_dotnet_test_output_summary(self, profile):
        output = "Passed! - 5 passed, 0 failed, 0 skipped"
        result = profile._parse_dotnet_test_output(output, 0)
        assert result.passed_count == 5
        assert result.failed_count == 0

    def test_parse_dotnet_test_output_failures(self, profile):
        output = "Failed! - 3 passed, 2 failed, 0 skipped\nFailed Test_Add\nFailed Test_Divide"
        result = profile._parse_dotnet_test_output(output, 1)
        assert result.failed_count == 2
        assert result.passed_count == 3
        assert result.error_count == 2

    def test_run_mutations_no_csproj(self, profile, tmp_path):
        """run_mutations should return zero-score result when no .csproj found."""
        result = profile.run_mutations(str(tmp_path / "source.cs"))
        assert result.kill_score == 0.0
        assert "No .csproj" in result.raw_output


# ═══════════════════════════════════════════════════════════════════════════════
# TIER 2: INTEGRATION TESTS (real Roslyn tool — needs dotnet build)
# ═══════════════════════════════════════════════════════════════════════════════

@skip_no_tool
class TestIntegrationAnalysis:
    """L1/L2/L4: Verify Roslyn-based analysis with real tool."""

    def test_validate_syntax_valid_class(self, profile):
        assert profile.validate_syntax("public class A { }") is True

    def test_validate_syntax_valid_method(self, profile):
        code = "public class A { public void B() { } }"
        assert profile.validate_syntax(code) is True

    def test_validate_syntax_unbalanced_braces(self, profile):
        assert profile.validate_syntax("public class A {") is False

    def test_validate_syntax_no_class_or_method(self, profile):
        assert profile.validate_syntax("int x = 42;") is False

    def test_validate_syntax_with_strings_containing_braces(self, profile):
        code = 'public class A { string s = "{ not a brace }"; }'
        assert profile.validate_syntax(code) is True

    def test_validate_syntax_with_comments(self, profile):
        code = 'public class A { /* } comment */ public void B() { } }'
        assert profile.validate_syntax(code) is True

    def test_validate_syntax_with_nested_classes(self, profile):
        code = """
public class Outer
{
    public class Inner
    {
        public void Method() { }
    }
}
"""
        assert profile.validate_syntax(code) is True

    def test_count_test_functions_empty(self, profile):
        assert profile.count_test_functions("") == 0

    def test_count_test_functions_no_tests(self, profile, sample_csharp_source):
        assert profile.count_test_functions(sample_csharp_source) == 0

    def test_count_test_functions_with_facts(self, profile, sample_csharp_tests):
        result = profile.count_test_functions(sample_csharp_tests)
        assert result == 3

    def test_count_test_functions_theory_attribute(self, profile):
        code = """
public class Tests
{
    [Theory]
    [InlineData(1)]
    [InlineData(2)]
    public void Test_With_Data(int x) { }
}
"""
        result = profile.count_test_functions(code)
        assert result == 1

    def test_extract_markers_empty(self, profile):
        assert profile.extract_markers("") == []

    def test_extract_markers_no_markers(self, profile, sample_csharp_source):
        assert profile.extract_markers(sample_csharp_source) == []

    def test_extract_markers_with_markers(self, profile, sample_csharp_tests):
        markers = profile.extract_markers(sample_csharp_tests)
        assert ("L0", "D1") in markers
        assert ("L2", "D1") in markers

    def test_extract_functions_empty(self, profile):
        assert profile.extract_functions("") == []

    def test_extract_functions_with_generics(self, profile):
        """Roslyn handles nested generics correctly — regex couldn't."""
        code = """
public class Container
{
    public List<Dictionary<string, int>> GetItems<T>(int count)
    {
        return new List<Dictionary<string, int>>();
    }
}
"""
        funcs = profile.extract_functions(code)
        assert any(f.name == "GetItems" for f in funcs)

    def test_extract_functions_with_async(self, profile, sample_csharp_source):
        funcs = profile.extract_functions(sample_csharp_source)
        async_funcs = [f for f in funcs if f.is_async]
        assert any(f.name == "ComputeAsync" for f in async_funcs)

    def test_extract_functions_method_in_class(self, profile, sample_csharp_source):
        funcs = profile.extract_functions(sample_csharp_source)
        methods = [f for f in funcs if f.is_method]
        assert any(f.name == "Add" and f.class_name == "Calculator" for f in methods)
        assert any(f.name == "Square" and f.class_name == "Helper" for f in methods)

    def test_extract_functions_nested_class(self, profile):
        code = """
public class Outer
{
    public class Inner
    {
        public void InnerMethod() { }
    }
    public void OuterMethod() { }
}
"""
        funcs = profile.extract_functions(code)
        names = [f.name for f in funcs]
        assert "InnerMethod" in names
        assert "OuterMethod" in names

    def test_extract_functions_with_lambda(self):
        """Roslyn correctly ignores lambda expressions — regex would match them."""
        profile = CSharpProfile()
        code = """
public class A
{
    public void Process()
    {
        var f = (int x) => x * 2;
        var result = f(42);
    }
}
"""
        funcs = profile.extract_functions(code)
        names = [f.name for f in funcs]
        assert "Process" in names
        # Lambda should NOT be extracted as a method
        assert all(n != "x" for n in names)

    def test_all_function_names_qualified(self, profile, sample_csharp_source):
        names = profile.all_function_names(sample_csharp_source)
        assert "Calculator.Add" in names
        assert "Calculator.Divide" in names
        assert "Calculator.ComputeAsync" in names
        assert "Helper.Square" in names

    def test_functions_containing_lines_finds_method(self, profile, sample_csharp_source):
        names = profile.functions_containing_lines(sample_csharp_source, [9])
        assert "Calculator.Add" in names

    def test_functions_containing_lines_outside_method(self, profile, sample_csharp_source):
        names = profile.functions_containing_lines(sample_csharp_source, [1])
        assert names == []

    def test_auto_detect_layers_always_includes_l0_l1(self, profile, sample_csharp_source):
        layers = profile.auto_detect_layers(sample_csharp_source)
        assert "L0" in layers
        assert "L1" in layers

    def test_auto_detect_layers_stateful(self, profile, sample_csharp_source):
        layers = profile.auto_detect_layers(sample_csharp_source)
        assert "L5" in layers

    def test_auto_detect_layers_pure_methods(self, profile):
        source = "public class A { public int Add(int a, int b) { return a + b; } }"
        layers = profile.auto_detect_layers(source)
        assert "L2" in layers

    def test_auto_detect_layers_file_io(self, profile):
        source = """
public class FileHandler
{
    public string ReadFile(string path)
    {
        return File.ReadAllText(path);
    }
}
"""
        layers = profile.auto_detect_layers(source)
        assert "L6" in layers

    def test_auto_detect_layers_dedup(self, profile):
        source = """
public class A {
    private int _x;
    public int Get() { return _x; }
    public void ReadFile(string p) { File.ReadAllText(p); }
}
"""
        layers = profile.auto_detect_layers(source)
        assert layers.count("L4b") == 1

    def test_parse_coverage_with_markers(self, profile, sample_csharp_tests):
        items = profile.parse_coverage(sample_csharp_tests)
        assert len(items) == 3
        marker_items = [i for i in items if i.source == "marker"]
        assert len(marker_items) == 2
        l0 = [i for i in items if i.layer == "L0"]
        assert len(l0) == 1
        assert l0[0].direction == "D1"
        assert l0[0].class_name == "TestSmoke"

    def test_parse_coverage_without_markers_inferred(self, profile, sample_csharp_tests):
        items = profile.parse_coverage(sample_csharp_tests)
        inferred = [i for i in items if i.source == "inferred"]
        assert len(inferred) == 1
        assert inferred[0].layer == "L2"

    def test_parse_coverage_empty_source(self, profile):
        assert profile.parse_coverage("") == []

    def test_parse_coverage_no_test_attrs(self, profile, sample_csharp_source):
        assert profile.parse_coverage(sample_csharp_source) == []

    def test_parse_coverage_target_functions(self, profile, sample_csharp_tests):
        items = profile.parse_coverage(sample_csharp_tests)
        add_test = [i for i in items if "Add" in i.name]
        assert len(add_test) >= 1
        assert "Add" in add_test[0].target_functions

    def test_parse_coverage_test_name_method_convention(self, profile):
        code = """\
using Xunit;
using MyProject;

public class TestSmoke
{
    public void Test_CustomMethod()
    {
        var x = 1;
    }
}
"""
        items = profile.parse_coverage(code)
        assert len(items) >= 1
        assert items[0].layer == "L0"

    def test_parse_coverage_nunit_test_attribute(self, profile):
        code = """\
using NUnit.Framework;

public class TestSmoke
{
    [Test]
    [Lmtrust(Layer = "L0", Direction = "D1")]
    public void Test_Basic()
    {
        Assert.Pass();
    }
}
"""
        items = profile.parse_coverage(code)
        assert len(items) == 1
        assert items[0].layer == "L0"

    def test_extract_functions_multiline_signature(self):
        """Roslyn handles multi-line method signatures — regex couldn't."""
        profile = CSharpProfile()
        code = """
public class A
{
    public int LongMethod(
        int param1,
        string param2,
        double param3)
    {
        return param1;
    }
}
"""
        funcs = profile.extract_functions(code)
        assert any(f.name == "LongMethod" for f in funcs)
        assert funcs[0].params == ["param1", "param2", "param3"]

    def test_extract_functions_with_properties(self):
        """Roslyn distinguishes properties from methods — regex couldn't."""
        profile = CSharpProfile()
        code = """
public class A
{
    public int Value { get; set; }
    public string Name { get; } = "default";
    public void DoSomething() { }
}
"""
        funcs = profile.extract_functions(code)
        names = [f.name for f in funcs]
        assert "DoSomething" in names
        # Properties should NOT be extracted as methods
        assert "Value" not in names
        assert "Name" not in names