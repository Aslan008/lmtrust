"""Tests for RustProfile — Rust language backend for LMTrust.

Two test tiers:
  1. Unit tests (mock _call_tool) — verify Python wrapping logic, no cargo/tool execution needed.
  2. Integration tests (real syn tool) — verify actual Rust analysis via built lmtrust-rust binary.
"""

import json
import subprocess
from pathlib import Path

import pytest

from lmtrust.profiles import get_profile, detect_language
from lmtrust.profiles.rust import RustProfile
from lmtrust.profile import FunctionInfo, TestError, TestRunResult


# ─── Fixtures ─────────────────────────────────────────────────────────────────

@pytest.fixture
def profile():
    return RustProfile()


@pytest.fixture
def sample_rust_source():
    """A sample Rust source file with functions, structs, and methods."""
    return """\
use std::fs::File;
use std::io::Read;

pub struct Calculator {
    counter: i32,
}

impl Calculator {
    pub fn new() -> Self {
        Self { counter: 0 }
    }

    pub fn add(&self, a: i32, b: i32) -> i32 {
        a + b
    }

    pub fn divide(&self, a: f64, b: f64) -> f64 {
        a / b
    }

    pub async fn compute_async(&self, x: i32) -> i32 {
        x * 2
    }
}

pub fn square(n: i32) -> i32 {
    n * n
}
"""


@pytest.fixture
def sample_rust_tests():
    """A sample Rust test file with tests and lmtrust markers."""
    return """\
#[cfg(test)]
mod tests {
    use super::*;

    mod test_smoke {
        use super::*;

        #[test]
        #[lmtrust(layer = "L0", direction = "D1")]
        fn test_add_returns_sum() {
            let calc = Calculator::new();
            let result = calc.add(2, 3);
            assert_eq!(result, 5);
        }
    }

    mod test_edge_cases {
        use super::*;

        #[test]
        #[lmtrust(layer = "L2", direction = "D1")]
        fn test_divide_by_zero() {
            let calc = Calculator::new();
            let result = calc.divide(10.0, 0.0);
        }

        #[test]
        fn test_divide_overflow() {
            let calc = Calculator::new();
            let result = calc.divide(f64::MAX, 1.0);
        }
    }
}
"""


# ─── Tool availability check ──────────────────────────────────────────────────

def _tool_available() -> bool:
    """Check if lmtrust-rust tool binary is built and available."""
    project_dir = Path(__file__).resolve().parent.parent / "lmtrust-rust"
    for build_type in ("release", "debug"):
        for name in ("lmtrust-rust.exe", "lmtrust-rust"):
            bin_path = project_dir / "target" / build_type / name
            if bin_path.exists():
                return True
    return False


skip_no_tool = pytest.mark.skipif(
    not _tool_available(),
    reason="lmtrust-rust tool not built — run 'cargo build --release' in lmtrust-rust/",
)


# ═══════════════════════════════════════════════════════════════════════════════
# TIER 1: UNIT TESTS (mock _call_tool — no cargo execution required)
# ═══════════════════════════════════════════════════════════════════════════════

class TestUnitSmoke:
    """L0: Basic instantiation and identity."""

    def test_profile_instantiable(self, profile):
        assert profile is not None

    def test_language_attribute(self, profile):
        assert profile.language == "rust"

    def test_file_extension(self, profile):
        assert profile.file_extension == ".rs"

    def test_test_file_pattern(self, profile):
        assert profile.test_file_pattern == "*_test.rs"

    def test_test_framework(self, profile):
        assert profile.test_framework == "cargo test"

    def test_mutation_tool(self, profile):
        assert profile.mutation_tool == "cargo-mutants"

    def test_get_profile_rust(self):
        p = get_profile("rust")
        assert isinstance(p, RustProfile)

    def test_detect_language_rs(self):
        assert detect_language("src/calculator.rs") == "rust"

    def test_detect_language_rs_uppercase(self):
        assert detect_language("CALCULATOR.RS") == "rust"

    def test_detect_language_unsupported(self):
        with pytest.raises(ValueError, match="Cannot detect language"):
            detect_language("file.xyz")

    def test_get_profile_unsupported_language(self):
        with pytest.raises(ValueError, match="Unsupported language"):
            get_profile("unsupported_lang")

    def test_rust_profile_satisfies_protocol(self, profile):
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

    def test_rust_profile_attributes(self, profile):
        assert hasattr(profile, "language")
        assert hasattr(profile, "file_extension")
        assert hasattr(profile, "test_file_pattern")
        assert hasattr(profile, "test_framework")
        assert hasattr(profile, "mutation_tool")


class TestUnitWrapping:
    """L1: Verify Python wrapping logic — JSON -> dataclass conversion."""

    def test_validate_syntax_true(self, profile, monkeypatch):
        monkeypatch.setattr(
            profile, "_call_tool",
            lambda cmd, src, extra=None: {"valid": True, "errors": []}
        )
        assert profile.validate_syntax("pub fn add(a: i32) -> i32 { a }") is True

    def test_validate_syntax_false(self, profile, monkeypatch):
        monkeypatch.setattr(
            profile, "_call_tool",
            lambda cmd, src, extra=None: {"valid": False, "errors": ["expected `;`"]}
        )
        assert profile.validate_syntax("fn invalid {") is False

    def test_validate_syntax_empty_no_tool_call(self, profile, monkeypatch):
        called = []
        monkeypatch.setattr(
            profile, "_call_tool",
            lambda cmd, src, extra=None: called.append(cmd) or {"valid": True, "errors": []}
        )
        assert profile.validate_syntax("") is False
        assert called == []

    def test_validate_syntax_whitespace_no_tool_call(self, profile, monkeypatch):
        called = []
        monkeypatch.setattr(
            profile, "_call_tool",
            lambda cmd, src, extra=None: called.append(cmd) or {"valid": True, "errors": []}
        )
        assert profile.validate_syntax("   \n\t  ") is False
        assert called == []

    def test_count_test_functions_returns_int(self, profile, monkeypatch):
        monkeypatch.setattr(
            profile, "_call_tool",
            lambda cmd, src, extra=None: {"count": 4}
        )
        assert profile.count_test_functions("code") == 4

    def test_count_test_functions_none_raises(self, profile):
        with pytest.raises(TypeError, match="code must be a string"):
            profile.count_test_functions(None)

    def test_extract_markers_returns_tuples(self, profile, monkeypatch):
        monkeypatch.setattr(
            profile, "_call_tool",
            lambda cmd, src, extra=None: [
                {"layer": "L0", "direction": "D1"},
                {"layer": "L4", "direction": "D2"},
            ]
        )
        markers = profile.extract_markers("code")
        assert isinstance(markers, list)
        assert ("L0", "D1") in markers
        assert ("L4", "D2") in markers
        for m in markers:
            assert isinstance(m, tuple)
            assert len(m) == 2

    def test_extract_functions_returns_function_info(self, profile, monkeypatch):
        monkeypatch.setattr(
            profile, "_call_tool",
            lambda cmd, src, extra=None: [
                {"name": "add", "params": ["self", "a", "b"], "isMethod": True,
                 "className": "Calculator", "lineno": 10, "isAsync": False},
                {"name": "square", "params": ["n"], "isMethod": False,
                 "className": "", "lineno": 20, "isAsync": True},
            ]
        )
        funcs = profile.extract_functions("source")
        assert len(funcs) == 2
        assert isinstance(funcs[0], FunctionInfo)
        assert funcs[0].name == "add"
        assert funcs[0].params == ["self", "a", "b"]
        assert funcs[0].is_method is True
        assert funcs[0].class_name == "Calculator"
        assert funcs[0].lineno == 10
        assert funcs[0].is_async is False
        assert funcs[1].name == "square"
        assert funcs[1].is_async is True

    def test_all_function_names_returns_list_of_str(self, profile, monkeypatch):
        monkeypatch.setattr(
            profile, "_call_tool",
            lambda cmd, src, extra=None: ["Calculator::add", "square"]
        )
        names = profile.all_function_names("source")
        assert names == ["Calculator::add", "square"]
        for n in names:
            assert isinstance(n, str)

    def test_functions_containing_lines_passes_lines_arg(self, profile, monkeypatch):
        captured = []
        def mock(cmd, src, extra=None):
            captured.append(extra)
            return ["Calculator::add"]
        monkeypatch.setattr(profile, "_call_tool", mock)
        result = profile.functions_containing_lines("source", [12, 13])
        assert result == ["Calculator::add"]
        assert captured[0] == ["--lines", "12,13"]

    def test_auto_detect_layers_returns_list_of_str(self, profile, monkeypatch):
        monkeypatch.setattr(
            profile, "_call_tool",
            lambda cmd, src, extra=None: ["L0", "L1", "L2", "L5"]
        )
        layers = profile.auto_detect_layers("source")
        assert layers == ["L0", "L1", "L2", "L5"]

    def test_parse_coverage_returns_test_items(self, profile, monkeypatch):
        monkeypatch.setattr(
            profile, "_call_tool",
            lambda cmd, src, extra=None: [
                {"name": "test_add", "className": "test_smoke", "layer": "L0",
                 "direction": "D1", "source": "marker", "lineno": 6,
                 "targetFunctions": ["add"]},
            ]
        )
        from lmtrust.coverage import TestItem
        items = profile.parse_coverage("test_source")
        assert len(items) == 1
        assert isinstance(items[0], TestItem)
        assert items[0].name == "test_add"
        assert items[0].class_name == "test_smoke"
        assert items[0].layer == "L0"
        assert items[0].direction == "D1"
        assert items[0].source == "marker"
        assert items[0].target_functions == ("add",)

    def test_parse_coverage_empty_response(self, profile, monkeypatch):
        monkeypatch.setattr(
            profile, "_call_tool",
            lambda cmd, src, extra=None: []
        )
        assert profile.parse_coverage("source") == []

    def test_tool_failure_raises_runtime_error(self, profile, monkeypatch):
        def failing(cmd, src, extra=None):
            raise RuntimeError("lmtrust-rust failed: error message")
        monkeypatch.setattr(profile, "_call_tool", failing)
        with pytest.raises(RuntimeError, match="lmtrust-rust failed"):
            profile.validate_syntax("code")


class TestUnitPythonOnly:
    """L1: Python-only methods — no tool calls needed."""

    def test_check_undefined_names_always_empty(self, profile):
        assert profile.check_undefined_names("let x = undefined_var;") == []

    def test_system_prompt_returns_str(self, profile):
        prompt = profile.system_prompt()
        assert isinstance(prompt, str)
        assert len(prompt) > 100

    def test_system_prompt_mentions_rust(self, profile):
        prompt = profile.system_prompt()
        assert "rust" in prompt.lower()
        assert "#[test]" in prompt
        assert "#[lmtrust" in prompt

    def test_system_prompt_no_python(self, profile):
        prompt = profile.system_prompt()
        assert "pytest" not in prompt.lower()
        assert "def test_" not in prompt

    def test_generation_prompt_suffix_returns_str(self, profile):
        suffix = profile.generation_prompt_suffix("use crate::calculator::*;")
        assert isinstance(suffix, str)
        assert "calculator" in suffix
        assert "rust" in suffix

    def test_generation_prompt_suffix_empty(self, profile):
        assert profile.generation_prompt_suffix("") == ""

    def test_derive_import_returns_str(self, profile):
        result = profile.derive_import("src/calculator.rs")
        assert isinstance(result, str)
        assert result.startswith("use ")

    def test_derive_import_no_directory(self, profile):
        result = profile.derive_import("calculator.rs")
        assert "calculator" in result

    def test_derive_import_with_src(self, profile):
        result = profile.derive_import("src/math/calculator.rs")
        assert "math" in result
        assert "calculator" in result
        assert "src" not in result

    def test_runtime_heal_prompt_returns_str(self, profile):
        errors = [TestError("test_add", "PanicOrAssertionFailed", "assertion failed")]
        result = profile.runtime_heal_prompt("output", errors, "code", "prompt")
        assert isinstance(result, str)
        assert "rust" in result.lower()

    def test_format_errors_for_healing_returns_str(self, profile):
        errors = [TestError("test_add", "PanicOrAssertionFailed", "panic message")]
        result = profile.format_errors_for_healing(errors)
        assert "test_add" in result
        assert "panic message" in result

    def test_format_errors_empty(self, profile):
        result = profile.format_errors_for_healing([])
        assert "No specific errors" in result

    def test_test_template_generates_rust(self, profile):
        funcs = [FunctionInfo(name="add", params=["a", "b"], is_method=False)]
        template = profile.test_template(funcs, ["L0", "L2"], "calculator")
        assert "#[cfg(test)]" in template
        assert "mod tests" in template
        assert "#[test]" in template
        assert "#[lmtrust" in template


class TestUnitTestExecution:
    """L1: Test execution and mutation testing — mock subprocess."""

    def test_run_tests_no_cargo_toml(self, profile, tmp_path):
        result = profile.run_tests(str(tmp_path / "test.rs"))
        assert result.exit_code == -1
        assert result.error_count == 1
        assert "No Cargo.toml found" in result.errors[0].error_message

    def test_parse_cargo_test_output_summary(self, profile):
        output = "test result: ok. 5 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out"
        result = profile._parse_cargo_test_output(output, 0)
        assert result.passed_count == 5
        assert result.failed_count == 0

    def test_parse_cargo_test_output_failures(self, profile):
        output = """
running 3 tests
test tests::test_add ... ok
test tests::test_divide_by_zero ... FAILED
test tests::test_overflow ... FAILED

failures:

---- tests::test_divide_by_zero stdout ----
thread 'tests::test_divide_by_zero' panicked at 'attempt to divide by zero'

test result: FAILED. 1 passed; 2 failed; 0 ignored; 0 measured; 0 filtered out
"""
        result = profile._parse_cargo_test_output(output, 101)
        assert result.failed_count == 2
        assert result.passed_count == 1
        assert result.error_count == 2
        assert any("test_divide_by_zero" in e.test_name for e in result.errors)

    def test_run_mutations_no_cargo_toml(self, profile, tmp_path):
        result = profile.run_mutations(str(tmp_path / "source.rs"))
        assert result.kill_score == 0.0
        assert "No Cargo.toml" in result.raw_output


# ═══════════════════════════════════════════════════════════════════════════════
# TIER 2: INTEGRATION TESTS (real syn tool — needs built lmtrust-rust)
# ═══════════════════════════════════════════════════════════════════════════════

@skip_no_tool
class TestIntegrationAnalysis:
    """L1/L2/L4: Verify syn-based analysis with real lmtrust-rust tool."""

    def test_validate_syntax_valid_fn(self, profile):
        assert profile.validate_syntax("pub fn add(a: i32, b: i32) -> i32 { a + b }") is True

    def test_validate_syntax_valid_struct_impl(self, profile, sample_rust_source):
        assert profile.validate_syntax(sample_rust_source) is True

    def test_validate_syntax_unbalanced_braces(self, profile):
        assert profile.validate_syntax("pub fn broken() {") is False

    def test_validate_syntax_no_declarations(self, profile):
        assert profile.validate_syntax("let x = 42;") is False

    def test_count_test_functions_empty(self, profile):
        assert profile.count_test_functions("") == 0

    def test_count_test_functions_no_tests(self, profile, sample_rust_source):
        assert profile.count_test_functions(sample_rust_source) == 0

    def test_count_test_functions_with_tests(self, profile, sample_rust_tests):
        result = profile.count_test_functions(sample_rust_tests)
        assert result == 3

    def test_extract_markers_empty(self, profile):
        assert profile.extract_markers("") == []

    def test_extract_markers_with_markers(self, profile, sample_rust_tests):
        markers = profile.extract_markers(sample_rust_tests)
        assert ("L0", "D1") in markers
        assert ("L2", "D1") in markers

    def test_extract_functions_empty(self, profile):
        assert profile.extract_functions("") == []

    def test_extract_functions_sample_source(self, profile, sample_rust_source):
        funcs = profile.extract_functions(sample_rust_source)
        names = [f.name for f in funcs]
        assert "add" in names
        assert "divide" in names
        assert "compute_async" in names
        assert "square" in names

        add_fn = next(f for f in funcs if f.name == "add")
        assert add_fn.is_method is True
        assert add_fn.class_name == "Calculator"

        async_fn = next(f for f in funcs if f.name == "compute_async")
        assert async_fn.is_async is True

        sq_fn = next(f for f in funcs if f.name == "square")
        assert sq_fn.is_method is False

    def test_all_function_names_qualified(self, profile, sample_rust_source):
        names = profile.all_function_names(sample_rust_source)
        assert "Calculator::add" in names
        assert "Calculator::divide" in names
        assert "Calculator::compute_async" in names
        assert "square" in names

    def test_functions_containing_lines(self, profile, sample_rust_source):
        names = profile.functions_containing_lines(sample_rust_source, [15])
        assert "Calculator::add" in names

    def test_auto_detect_layers(self, profile, sample_rust_source):
        layers = profile.auto_detect_layers(sample_rust_source)
        assert "L0" in layers
        assert "L1" in layers
        assert "L5" in layers
        assert "L2" in layers

    def test_parse_coverage_sample_tests(self, profile, sample_rust_tests):
        items = profile.parse_coverage(sample_rust_tests)
        assert len(items) == 3
        marker_items = [i for i in items if i.source == "marker"]
        assert len(marker_items) == 2
        inferred_items = [i for i in items if i.source == "inferred"]
        assert len(inferred_items) == 1
        assert inferred_items[0].layer == "L2"
