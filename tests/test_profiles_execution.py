"""test_profiles_execution.py — the parts of the C++/C#/Rust backends that shell out.

`parse_coverage`, prompts and templates were covered; `run_tests`, `run_mutations`
and the failure branches of the output parsers were not. Those are precisely the
paths that decide what a user sees when the toolchain is missing, the build
times out, or the test binary crashes — silence there turns "CMake is not
installed" into "your tests are broken".

Every test injects a stub subprocess; none of them needs ctest, dotnet, cargo,
mull-runner or stryker to be installed.
"""

from __future__ import annotations

import subprocess

import pytest

import lmtrust.profiles.cpp as cpp_module
import lmtrust.profiles.csharp as csharp_module
import lmtrust.profiles.rust as rust_module
from lmtrust.profiles.cpp import CppProfile
from lmtrust.profiles.csharp import CSharpProfile
from lmtrust.profiles.rust import RustProfile


class _Completed:
    def __init__(self, returncode: int = 0, stdout: str = "", stderr: str = "") -> None:
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


class _Stub:
    """Stands in for the `subprocess` module inside a profile module."""

    TimeoutExpired = subprocess.TimeoutExpired
    CalledProcessError = subprocess.CalledProcessError

    def __init__(self, result=None, raises: BaseException | None = None) -> None:
        self.result = result
        self.raises = raises
        self.calls: list[tuple[list[str], dict]] = []

    def run(self, cmd, **kwargs):
        self.calls.append((list(cmd), kwargs))
        if self.raises is not None:
            raise self.raises
        return self.result


@pytest.fixture
def stub():
    return _Stub()


@pytest.fixture
def cpp_profile():
    return CppProfile()


@pytest.fixture
def csharp_profile():
    return CSharpProfile()


@pytest.fixture
def rust_profile():
    return RustProfile()


# ═══════════════════════════════════════════════════════════════════════════
# C++ — ctest
# ═══════════════════════════════════════════════════════════════════════════


def test_cpp_run_tests_without_cmakelists_reports_it(tmp_path):
    result = CppProfile().run_tests(tmp_path / "test_x.cpp")
    assert result.exit_code == -1
    assert result.error_count == 1
    assert "No CMakeLists.txt" in result.output


def test_cpp_run_tests_parses_a_passing_run(tmp_path, monkeypatch, stub):
    (tmp_path / "CMakeLists.txt").write_text("project(x)\n", encoding="utf-8")
    stub.result = _Completed(0, stdout="[  PASSED  ] 5 tests.\n")
    monkeypatch.setattr(cpp_module, "subprocess", stub)

    result = CppProfile().run_tests(tmp_path / "test_x.cpp")

    assert result.exit_code == 0
    assert result.passed_count == 5
    assert result.failed_count == 0
    assert stub.calls[0][0][0] == "ctest"


def test_cpp_run_tests_reports_a_timeout_rather_than_zero_scores(tmp_path, monkeypatch):
    (tmp_path / "CMakeLists.txt").write_text("project(x)\n", encoding="utf-8")
    monkeypatch.setattr(
        cpp_module, "subprocess", _Stub(raises=subprocess.TimeoutExpired("ctest", 5))
    )

    result = CppProfile().run_tests(tmp_path / "test_x.cpp", timeout=5)

    assert result.exit_code == -1
    assert result.errors[0].error_type == "TimeoutError"
    assert "timed out" in result.output


def test_cpp_run_tests_reports_ctest_missing(tmp_path, monkeypatch):
    (tmp_path / "CMakeLists.txt").write_text("project(x)\n", encoding="utf-8")
    monkeypatch.setattr(cpp_module, "subprocess", _Stub(raises=FileNotFoundError()))

    result = CppProfile().run_tests(tmp_path / "test_x.cpp")

    assert result.exit_code == -1
    assert "ctest not found" in result.output
    assert "Install CMake" in result.errors[0].error_message


def test_cpp_ctest_summary_is_understood_when_gtest_prints_none():
    output = "100% tests passed, 0 tests failed out of 5\n"
    result = CppProfile()._parse_gtest_output(output, 0)
    assert result.passed_count == 5
    assert result.failed_count == 0


def test_cpp_ctest_summary_counts_partial_failures():
    output = "60% tests passed, 2 tests failed out of 5\n"
    result = CppProfile()._parse_gtest_output(output, 1)
    assert result.failed_count == 2
    assert result.passed_count == 3


def test_cpp_compilation_error_is_reported_when_no_test_ran():
    output = "main.cpp:3:5: error: expected ';' before 'return'\n"
    result = CppProfile()._parse_gtest_output(output, 1)
    assert result.errors[0].error_type == "CompileError"
    assert result.error_count == 1


def test_cpp_failed_test_names_are_not_counted_twice():
    output = (
        "[  FAILED  ] 1 test, listed below:\n"
        "[  FAILED  ] Calc.Adds\n"
        "[  FAILED  ] Calc.Adds\n"
    )
    result = CppProfile()._parse_gtest_output(output, 1)
    assert result.error_count == 1
    assert result.errors[0].test_name == "Calc.Adds"


# ═══════════════════════════════════════════════════════════════════════════
# C++ — mull
# ═══════════════════════════════════════════════════════════════════════════


def test_cpp_mutations_without_cmakelists_says_so(tmp_path):
    report = CppProfile().run_mutations(tmp_path / "src" / "calc.cpp")
    assert report.killed == 0
    assert "No CMakeLists.txt" in report.raw_output


def test_cpp_mutations_reports_a_timeout(tmp_path, monkeypatch):
    (tmp_path / "CMakeLists.txt").write_text("project(x)\n", encoding="utf-8")
    monkeypatch.setattr(
        cpp_module, "subprocess", _Stub(raises=subprocess.TimeoutExpired("mull", 300))
    )
    report = CppProfile().run_mutations(tmp_path / "calc.cpp")
    assert report.killed == 0
    assert "timed out" in report.raw_output


def test_cpp_mutations_reports_mull_missing(tmp_path, monkeypatch):
    (tmp_path / "CMakeLists.txt").write_text("project(x)\n", encoding="utf-8")
    monkeypatch.setattr(cpp_module, "subprocess", _Stub(raises=FileNotFoundError()))
    report = CppProfile().run_mutations(tmp_path / "calc.cpp")
    assert report.killed == 0
    assert "mull-runner not found" in report.raw_output


def test_cpp_mutations_parses_killed_and_survived(tmp_path, monkeypatch):
    (tmp_path / "CMakeLists.txt").write_text("project(x)\n", encoding="utf-8")
    output = "Killed mutants: 8\nSurvived mutants: 2\n"
    monkeypatch.setattr(cpp_module, "subprocess", _Stub(_Completed(0, stdout=output)))

    report = CppProfile().run_mutations(tmp_path / "calc.cpp")

    assert report.killed == 8
    assert report.survived == 2
    assert report.kill_score == pytest.approx(0.8)


def test_cpp_mutations_without_numbers_scores_zero_not_crash(tmp_path, monkeypatch):
    (tmp_path / "CMakeLists.txt").write_text("project(x)\n", encoding="utf-8")
    monkeypatch.setattr(cpp_module, "subprocess", _Stub(_Completed(0, stdout="nothing here")))
    report = CppProfile().run_mutations(tmp_path / "calc.cpp")
    assert report.killed == 0
    assert report.kill_score == 0.0


# ═══════════════════════════════════════════════════════════════════════════
# C# — dotnet test
# ═══════════════════════════════════════════════════════════════════════════


def test_csharp_run_tests_parses_a_summary_line(tmp_path, monkeypatch):
    (tmp_path / "App.csproj").write_text("<Project/>", encoding="utf-8")
    stub = _Stub(_Completed(0, stdout="Passed!  - Failed: 0, Passed: 5, Skipped: 0\n"))
    monkeypatch.setattr(csharp_module, "subprocess", stub)

    result = CSharpProfile().run_tests(tmp_path / "Tests.cs")

    assert result.passed_count == 5
    assert result.failed_count == 0
    assert stub.calls[0][0][:2] == ["dotnet", "test"]


def test_csharp_run_tests_reports_a_timeout(tmp_path, monkeypatch):
    (tmp_path / "App.csproj").write_text("<Project/>", encoding="utf-8")
    monkeypatch.setattr(
        csharp_module, "subprocess", _Stub(raises=subprocess.TimeoutExpired("dotnet", 5))
    )
    result = CSharpProfile().run_tests(tmp_path / "Tests.cs", timeout=5)
    assert result.exit_code == -1
    assert result.errors[0].error_type == "TimeoutError"


def test_csharp_run_tests_reports_dotnet_missing(tmp_path, monkeypatch):
    (tmp_path / "App.csproj").write_text("<Project/>", encoding="utf-8")
    monkeypatch.setattr(csharp_module, "subprocess", _Stub(raises=FileNotFoundError()))
    result = CSharpProfile().run_tests(tmp_path / "Tests.cs")
    assert "dotnet not found" in result.output
    assert "Install .NET SDK" in result.errors[0].error_message


def test_csharp_reads_the_real_dotnet_summary_format(tmp_path, monkeypatch):
    """dotnet prints "Failed: 0, Passed: 5" — reversed order, with colons."""
    (tmp_path / "App.csproj").write_text("<Project/>", encoding="utf-8")
    line = (
        "Passed!  - Failed:     2, Passed:     7, Skipped:     1, Total:    10, "
        "Duration: 1 s\n"
    )
    stub = _Stub(_Completed(1, stdout=line))
    monkeypatch.setattr(csharp_module, "subprocess", stub)

    result = CSharpProfile().run_tests(tmp_path / "Tests.cs")

    assert result.passed_count == 7
    assert result.failed_count == 2


def test_csharp_ignores_a_stale_pass_banner_without_counts():
    """A banner alone must not be counted as a passing test."""
    result = CSharpProfile()._parse_dotnet_test_output("Passed!\n", 0)
    assert result.passed_count == 0


def test_csharp_counts_individual_results_without_a_summary():
    output = "Passed Tests.Add\nFailed Tests.Sub\nPassed Tests.Mul\n"
    result = CSharpProfile()._parse_dotnet_test_output(output, 1)
    assert result.passed_count == 2
    assert result.failed_count == 1


def test_csharp_failure_lines_become_errors():
    output = "Failed Tests.Divides\n"
    result = CSharpProfile()._parse_dotnet_test_output(output, 1)
    assert result.errors[0].test_name == "Tests.Divides"
    assert result.error_count == 1


# ═══════════════════════════════════════════════════════════════════════════
# C# — Stryker
# ═══════════════════════════════════════════════════════════════════════════


def test_csharp_mutations_without_csproj_says_so(tmp_path):
    report = CSharpProfile().run_mutations(tmp_path / "Calc.cs")
    assert report.killed == 0
    assert "No .csproj" in report.raw_output


def test_csharp_mutations_reports_a_timeout(tmp_path, monkeypatch):
    (tmp_path / "App.csproj").write_text("<Project/>", encoding="utf-8")
    monkeypatch.setattr(
        csharp_module, "subprocess", _Stub(raises=subprocess.TimeoutExpired("stryker", 300))
    )
    report = CSharpProfile().run_mutations(tmp_path / "Calc.cs")
    assert "timed out" in report.raw_output


def test_csharp_mutations_reports_stryker_missing(tmp_path, monkeypatch):
    (tmp_path / "App.csproj").write_text("<Project/>", encoding="utf-8")
    monkeypatch.setattr(csharp_module, "subprocess", _Stub(raises=FileNotFoundError()))
    report = CSharpProfile().run_mutations(tmp_path / "Calc.cs")
    assert "stryker not found" in report.raw_output


def test_csharp_mutations_parses_stryker_counts(tmp_path, monkeypatch):
    (tmp_path / "App.csproj").write_text("<Project/>", encoding="utf-8")
    stub = _Stub(_Completed(0, stdout="Killed: 6\nSurvived: 2\n"))
    monkeypatch.setattr(csharp_module, "subprocess", stub)

    report = CSharpProfile().run_mutations(tmp_path / "Calc.cs")

    assert report.killed == 6
    assert report.survived == 2
    assert report.kill_score == pytest.approx(0.75)


# ═══════════════════════════════════════════════════════════════════════════
# Rust — cargo test
# ═══════════════════════════════════════════════════════════════════════════


def test_rust_run_tests_without_cargo_toml_reports_it(tmp_path):
    result = RustProfile().run_tests(tmp_path / "test_x.rs")
    assert result.exit_code == -1
    assert "No Cargo.toml" in result.output


def test_rust_run_tests_parses_a_passing_summary(tmp_path, monkeypatch):
    (tmp_path / "Cargo.toml").write_text("[package]\n", encoding="utf-8")
    stub = _Stub(_Completed(0, stdout="test result: ok. 3 passed; 0 failed; 0 ignored\n"))
    monkeypatch.setattr(rust_module, "subprocess", stub)

    result = RustProfile().run_tests(tmp_path / "lib.rs")

    assert result.passed_count == 3
    assert result.failed_count == 0
    assert stub.calls[0][0][:2] == ["cargo", "test"]


def test_rust_run_tests_reports_a_timeout(tmp_path, monkeypatch):
    (tmp_path / "Cargo.toml").write_text("[package]\n", encoding="utf-8")
    monkeypatch.setattr(
        rust_module, "subprocess", _Stub(raises=subprocess.TimeoutExpired("cargo", 5))
    )
    result = RustProfile().run_tests(tmp_path / "lib.rs", timeout=5)
    assert result.errors[0].error_type == "TimeoutError"


def test_rust_run_tests_reports_cargo_missing(tmp_path, monkeypatch):
    (tmp_path / "Cargo.toml").write_text("[package]\n", encoding="utf-8")
    monkeypatch.setattr(rust_module, "subprocess", _Stub(raises=FileNotFoundError()))
    result = RustProfile().run_tests(tmp_path / "lib.rs")
    assert "cargo not found" in result.output
    assert "rustup" in result.errors[0].error_message


def test_rust_failed_tests_become_errors():
    output = "test calc::tests::adds ... FAILED\ntest result: FAILED. 0 passed; 1 failed\n"
    result = RustProfile()._parse_cargo_test_output(output, 1)
    assert result.failed_count == 1
    assert result.errors[0].test_name == "calc::tests::adds"


def test_rust_compile_error_is_reported_when_no_test_ran():
    output = 'error[E0308]: mismatched types\n'
    result = RustProfile()._parse_cargo_test_output(output, 101)
    assert result.errors[0].error_type == "CompileError"


# ═══════════════════════════════════════════════════════════════════════════
# Rust — cargo-mutants
# ═══════════════════════════════════════════════════════════════════════════


def test_rust_mutations_without_cargo_toml_says_so(tmp_path):
    report = RustProfile().run_mutations(tmp_path / "lib.rs")
    assert report.killed == 0
    assert "No Cargo.toml" in report.raw_output


def test_rust_mutations_reports_a_timeout(tmp_path, monkeypatch):
    (tmp_path / "Cargo.toml").write_text("[package]\n", encoding="utf-8")
    monkeypatch.setattr(
        rust_module, "subprocess", _Stub(raises=subprocess.TimeoutExpired("cargo", 300))
    )
    report = RustProfile().run_mutations(tmp_path / "lib.rs")
    assert "timed out" in report.raw_output


def test_rust_mutations_reports_cargo_mutants_missing(tmp_path, monkeypatch):
    (tmp_path / "Cargo.toml").write_text("[package]\n", encoding="utf-8")
    monkeypatch.setattr(rust_module, "subprocess", _Stub(raises=FileNotFoundError()))
    report = RustProfile().run_mutations(tmp_path / "lib.rs")
    assert "cargo-mutants not found" in report.raw_output


def test_rust_mutations_reads_json_lines(tmp_path, monkeypatch):
    (tmp_path / "Cargo.toml").write_text("[package]\n", encoding="utf-8")
    output = (
        '{"scenario": {"result": "Caught"}}\n'
        '{"scenario": {"result": "Caught"}}\n'
        '{"scenario": {"result": "Missed"}, "id": "m7"}\n'
    )
    monkeypatch.setattr(rust_module, "subprocess", _Stub(_Completed(0, stdout=output)))

    report = RustProfile().run_mutations(tmp_path / "lib.rs")

    assert report.killed == 2
    assert report.survived == 1
    assert report.survived_ids == ["m7"]


def test_rust_mutations_falls_back_to_text_when_no_json(tmp_path, monkeypatch):
    (tmp_path / "Cargo.toml").write_text("[package]\n", encoding="utf-8")
    monkeypatch.setattr(
        rust_module, "subprocess", _Stub(_Completed(0, stdout="5 caught, 2 missed\n"))
    )
    report = RustProfile().run_mutations(tmp_path / "lib.rs")
    assert report.killed == 5
    assert report.survived == 2


def test_rust_mutations_ignores_a_broken_json_line(tmp_path, monkeypatch):
    (tmp_path / "Cargo.toml").write_text("[package]\n", encoding="utf-8")
    output = '{not valid json}\n{"status": "Killed"}\n'
    monkeypatch.setattr(rust_module, "subprocess", _Stub(_Completed(0, stdout=output)))
    report = RustProfile().run_mutations(tmp_path / "lib.rs")
    assert report.killed == 1
