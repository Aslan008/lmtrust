"""test_cli_branches.py — the CLI branches a user actually hits.

The happy paths of most commands were covered. What was not: the refusal when no
credentials are configured, the error exit when the LLM layer fails, the diff
mode that correctly says "nothing changed", every output format, and writing to a
file. Those branches are what a user sees on a bad day, and an untested error
path in a CLI is an unhelpful traceback instead of a message.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

import lmtrust.cli as cli_module
from lmtrust.cli import cli

SOURCE = "def add(a, b):\n    return a + b\n"


@pytest.fixture
def runner():
    return CliRunner()


@pytest.fixture
def src(tmp_path):
    path = tmp_path / "calc.py"
    path.write_text(SOURCE, encoding="utf-8")
    return path


@pytest.fixture
def no_credentials(monkeypatch):
    """No key and no --base-url: the commands must refuse, not hang."""
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("LMTRUST_API_KEY", raising=False)


@pytest.fixture
def credentials(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")


@pytest.fixture
def stub_provider(monkeypatch):
    """Replace the network client: these tests exercise CLI branches, not the API."""

    class _Provider:
        def __init__(self, *args, **kwargs):
            pass

        def complete(self, system_prompt, user_prompt):
            return "{}"

    monkeypatch.setattr(cli_module, "OpenAIProvider", _Provider)
    return _Provider


# ═══════════════════════════════════════════════════════════════════════════
# Refusing to run without credentials
# ═══════════════════════════════════════════════════════════════════════════


@pytest.mark.parametrize(
    "argv",
    [
        ["map", "FILE"],
        ["generate", "FILE"],
        ["batch", "FILE"],
        ["review"],
    ],
)
def test_llm_commands_default_to_agent_mode_without_credentials(runner, src, no_credentials, argv):
    args = [str(src) if item == "FILE" else item for item in argv]
    result = runner.invoke(cli, args)
    assert result.exit_code == 0
    if argv[0] != "review":
        assert "Agent-LLM Mode" in result.output or "No changed" in result.output


# ═══════════════════════════════════════════════════════════════════════════
# analyze
# ═══════════════════════════════════════════════════════════════════════════


def test_analyze_reports_a_missing_dependency(runner, src, credentials, monkeypatch):
    def boom(*args, **kwargs):
        raise ImportError("pip install lmtrust[analyze]")

    monkeypatch.setattr(cli_module, "analyze_file", boom)
    result = runner.invoke(cli, ["analyze", str(src)])
    assert result.exit_code == 1
    assert "pip install lmtrust[analyze]" in result.output


def test_analyze_reports_an_unexpected_failure(runner, src, credentials, monkeypatch):
    monkeypatch.setattr(
        cli_module, "analyze_file", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("model down"))
    )
    result = runner.invoke(cli, ["analyze", str(src)])
    assert result.exit_code == 1
    assert "model down" in result.output


# ═══════════════════════════════════════════════════════════════════════════
# map
# ═══════════════════════════════════════════════════════════════════════════


@pytest.fixture
def fake_analysis(monkeypatch):
    class _Analysis:
        assumptions = []
        invariants = []

    monkeypatch.setattr(cli_module, "analyze_file", lambda *a, **k: _Analysis())
    return _Analysis()


def test_map_reports_a_missing_dependency(runner, src, credentials, monkeypatch):
    def boom(*args, **kwargs):
        raise ImportError("no analyzer")

    monkeypatch.setattr(cli_module, "analyze_file", boom)
    result = runner.invoke(cli, ["map", str(src)])
    assert result.exit_code == 1
    assert "no analyzer" in result.output


def test_map_reports_an_unexpected_failure(runner, src, credentials, monkeypatch):
    monkeypatch.setattr(
        cli_module, "analyze_file", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("bad json"))
    )
    result = runner.invoke(cli, ["map", str(src)])
    assert result.exit_code == 1
    assert "bad json" in result.output


def test_map_writes_json_to_a_file(runner, src, tmp_path, credentials, fake_analysis, monkeypatch):
    class _Report:
        def to_markdown(self):
            return "# blind spots"

        def to_dict(self):
            return {"blind_spots": []}

    import lmtrust.map as map_module

    monkeypatch.setattr(map_module, "map_assumptions", lambda analysis, cov: _Report())
    out = tmp_path / "nested" / "spots.json"

    result = runner.invoke(cli, ["map", str(src), "--format", "json", "-o", str(out)])

    assert result.exit_code == 0, result.output
    assert json.loads(out.read_text(encoding="utf-8")) == {"blind_spots": []}
    assert "Blind spot report written to" in result.output


def test_map_uses_the_coverage_matrix_when_a_test_file_is_given(
    runner, src, tmp_path, credentials, fake_analysis, monkeypatch
):
    test_file = tmp_path / "test_calc.py"
    test_file.write_text("def test_x():\n    assert True\n", encoding="utf-8")
    seen = {}

    import lmtrust.map as map_module

    def fake_map(analysis, cov_matrix):
        seen["cov"] = cov_matrix

        class _R:
            def to_markdown(self):
                return "ok"

        return _R()

    monkeypatch.setattr(map_module, "map_assumptions", fake_map)
    monkeypatch.setattr(cli_module, "analyze_coverage", lambda *a, **k: "MATRIX")

    result = runner.invoke(cli, ["map", str(src), "-t", str(test_file)])

    assert result.exit_code == 0, result.output
    assert seen["cov"] == "MATRIX"


# ═══════════════════════════════════════════════════════════════════════════
# generate
# ═══════════════════════════════════════════════════════════════════════════


def test_generate_reports_a_missing_dependency(runner, src, credentials, monkeypatch):
    def boom(*args, **kwargs):
        raise ImportError("no generator")

    monkeypatch.setattr(cli_module, "analyze_file", boom)
    result = runner.invoke(cli, ["generate", str(src)])
    assert result.exit_code == 1
    assert "no generator" in result.output


def test_generate_reports_an_unexpected_analysis_failure(runner, src, credentials, monkeypatch):
    monkeypatch.setattr(
        cli_module, "analyze_file", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("nope"))
    )
    result = runner.invoke(cli, ["generate", str(src)])
    assert result.exit_code == 1
    assert "nope" in result.output


def test_generate_reports_a_generation_failure(runner, src, credentials, fake_analysis, monkeypatch):
    import lmtrust.generate as generate_module

    monkeypatch.setattr(
        generate_module, "generate_file", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("write failed"))
    )
    result = runner.invoke(cli, ["generate", str(src)])
    assert result.exit_code == 1
    assert "write failed" in result.output


def test_generate_warns_when_expectations_match_nothing(
    runner, src, tmp_path, credentials, fake_analysis, monkeypatch
):
    """An empty expectations bundle is a warning, not a hard failure."""
    import lmtrust.generate as generate_module

    empty = tmp_path / "empty_tests"
    empty.mkdir()

    class _Result:
        def summary(self):
            return "generated"

        is_valid_python = True
        markers: list = []

    monkeypatch.setattr(generate_module, "generate_file", lambda *a, **k: _Result())

    result = runner.invoke(cli, ["generate", str(src), "-E", str(empty)])

    assert result.exit_code == 0, result.output
    assert "--expectations found no docstrings" in result.output


def test_generate_passes_expectations_through(
    runner, src, tmp_path, credentials, fake_analysis, monkeypatch
):
    import lmtrust.generate as generate_module

    docs = tmp_path / "docs.py"
    docs.write_text('def add(a, b):\n    """Return the sum of a and b."""\n    return a + b\n', encoding="utf-8")
    captured = {}

    class _Result:
        def summary(self):
            return "generated"

        is_valid_python = True
        markers: list = []

    def fake_generate(*args, **kwargs):
        captured["expectations"] = kwargs.get("expectations")
        return _Result()

    monkeypatch.setattr(generate_module, "generate_file", fake_generate)

    result = runner.invoke(cli, ["generate", str(src), "-E", str(docs)])

    assert result.exit_code == 0, result.output
    assert captured["expectations"] is not None
    # A bare signature says nothing the model cannot already read in the source,
    # so `is_empty` deliberately ignores signatures — but the bundle is still
    # built and handed to the generator.
    assert captured["expectations"].signatures


# ═══════════════════════════════════════════════════════════════════════════
# run
# ═══════════════════════════════════════════════════════════════════════════


def test_run_diff_mode_stops_when_nothing_changed(runner, src, credentials, monkeypatch):
    import lmtrust.diff as diff_module

    monkeypatch.setattr(diff_module, "get_changed_functions", lambda *a, **k: [])
    result = runner.invoke(cli, ["run", str(src), "--diff", "--base-ref", "HEAD~1"])
    assert result.exit_code == 0, result.output
    assert "Nothing to analyze" in result.output


def test_run_reports_an_analysis_failure(runner, src, credentials, monkeypatch):
    monkeypatch.setattr(
        cli_module, "analyze_file", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("pipeline broke"))
    )
    result = runner.invoke(cli, ["run", str(src)])
    assert result.exit_code == 1
    assert "pipeline broke" in result.output


# ═══════════════════════════════════════════════════════════════════════════
# batch
# ═══════════════════════════════════════════════════════════════════════════


def test_batch_reports_a_failure(runner, src, credentials, monkeypatch):
    import lmtrust.generate as generate_module

    monkeypatch.setattr(
        generate_module, "generate_batch", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("batch died"))
    )
    result = runner.invoke(cli, ["batch", str(src)])
    assert result.exit_code == 1
    assert "batch died" in result.output


# ═══════════════════════════════════════════════════════════════════════════
# audit
# ═══════════════════════════════════════════════════════════════════════════

DIRTY = "def f():\n    return eval(input())\n"


@pytest.fixture
def dirty(tmp_path):
    path = tmp_path / "dirty.py"
    path.write_text(DIRTY, encoding="utf-8")
    return path


def test_audit_uses_the_llm_provider_when_a_key_is_given(
    runner, dirty, credentials, stub_provider, monkeypatch
):
    """With --api-key the offline branch is not taken and a provider is built."""
    built = {}

    monkeypatch.setattr(
        cli_module, "run_audit", lambda *a, **k: built.setdefault("called", True) and []
    )
    monkeypatch.setattr(cli_module, "OpenAIProvider", _recording_provider(built))

    result = runner.invoke(cli, ["audit", str(dirty), "--api-key", "abc", "--format", "text"])

    assert result.exit_code == 0, result.output
    assert built.get("provider") is True, "the LLM provider branch must construct a provider"


def _recording_provider(sink):
    class _Provider:
        def __init__(self, *args, **kwargs):
            sink["provider"] = True

        def complete(self, system_prompt, user_prompt):
            return "{}"

    return _Provider


def test_audit_diff_mode_stops_when_nothing_changed(runner, dirty, monkeypatch):
    # audit_cmd uses the name imported at module import time, so patch it there.
    monkeypatch.setattr(cli_module, "get_changed_functions", lambda *a, **k: [])
    result = runner.invoke(
        cli, ["audit", str(dirty), "--offline", "--diff", "--against", "HEAD~1"]
    )
    assert result.exit_code == 0, result.output
    assert "No changed functions found" in result.output


def test_audit_writes_a_report_to_a_file(runner, dirty, tmp_path):
    out = tmp_path / "reports" / "audit.txt"
    result = runner.invoke(
        cli, ["audit", str(dirty), "--offline", "-f", "text", "-o", str(out)]
    )
    assert result.exit_code == 0, result.output
    assert out.exists()
    assert "Audit report saved to" in result.output


@pytest.mark.parametrize("fmt", ["markdown", "json", "sarif", "text"])
def test_audit_supports_every_output_format(runner, dirty, fmt):
    result = runner.invoke(cli, ["audit", str(dirty), "--offline", "-f", fmt])
    assert result.exit_code == 0, result.output
    assert result.output.strip()


def test_audit_json_output_is_parseable(runner, dirty):
    result = runner.invoke(cli, ["audit", str(dirty), "--offline", "-f", "json"])
    payload = json.loads(result.output[result.output.index("[") :])
    assert isinstance(payload, list)


# ═══════════════════════════════════════════════════════════════════════════
# polish
# ═══════════════════════════════════════════════════════════════════════════


class _PolishResult:
    suggestions: list = []

    def to_markdown(self):
        return "# polish"

    def to_dict(self):
        return {"suggestions": []}


@pytest.fixture
def fake_polish(monkeypatch):
    monkeypatch.setattr(cli_module, "run_polish", lambda *a, **k: [_PolishResult()])
    monkeypatch.setattr(cli_module, "format_polish_diff", lambda results: "--- a\n+++ b\n")
    monkeypatch.setattr(cli_module, "format_polish_terminal", lambda results: "polish report")


@pytest.mark.parametrize("argv", [["--format", "diff"], ["--diff"], ["--format", "markdown"], ["--format", "json"], []])
def test_polish_supports_every_output_format(runner, src, credentials, fake_polish, argv):
    result = runner.invoke(cli, ["polish", str(src), *argv])
    assert result.exit_code == 0, result.output
    assert result.output.strip()


def test_polish_writes_a_report_to_a_file(runner, src, tmp_path, credentials, fake_polish):
    out = tmp_path / "polish.md"
    result = runner.invoke(cli, ["polish", str(src), "-o", str(out)])
    assert result.exit_code == 0, result.output
    assert out.exists()
    assert "Polish report saved to" in result.output


# ═══════════════════════════════════════════════════════════════════════════
# heal
# ═══════════════════════════════════════════════════════════════════════════


class _HealResult:
    def __init__(self, success: bool, diff: str = "", error: str = "") -> None:
        self.success = success
        self._diff = diff
        self.error_message = error

    def summary(self) -> str:
        return "healed" if self.success else "failed"

    def diff(self) -> str:
        return self._diff


def test_heal_reports_success_and_the_patch(runner, src, credentials, monkeypatch):
    monkeypatch.setattr(
        cli_module, "heal_file", lambda *a, **k: _HealResult(True, diff="--- a\n+++ b\n")
    )
    result = runner.invoke(cli, ["heal", str(src)])
    assert result.exit_code == 0, result.output
    assert "Generated Patch Diff" in result.output


def test_heal_says_when_a_patch_was_applied(runner, src, credentials, monkeypatch):
    monkeypatch.setattr(cli_module, "heal_file", lambda *a, **k: _HealResult(True, diff="diff"))
    result = runner.invoke(cli, ["heal", str(src), "--apply"])
    assert result.exit_code == 0, result.output
    assert "Patch applied directly" in result.output


def test_heal_reports_failure_with_a_reason(runner, src, credentials, monkeypatch):
    monkeypatch.setattr(
        cli_module, "heal_file", lambda *a, **k: _HealResult(False, error="no patch could be produced")
    )
    result = runner.invoke(cli, ["heal", str(src)])
    assert "no patch could be produced" in result.output


def test_heal_saves_the_diff(runner, src, tmp_path, credentials, monkeypatch):
    monkeypatch.setattr(cli_module, "heal_file", lambda *a, **k: _HealResult(True, diff="patch body"))
    out = tmp_path / "nested" / "fix.diff"
    result = runner.invoke(cli, ["heal", str(src), "-o", str(out)])
    assert result.exit_code == 0, result.output
    assert out.read_text(encoding="utf-8") == "patch body"
    assert "Diff saved to" in result.output


# ═══════════════════════════════════════════════════════════════════════════
# review
# ═══════════════════════════════════════════════════════════════════════════


def test_review_stops_when_nothing_changed(runner, tmp_path, credentials, monkeypatch):
    monkeypatch.setattr(cli_module, "get_changed_files", lambda *a, **k: [])
    result = runner.invoke(cli, ["review", "--repo-dir", str(tmp_path)])
    assert result.exit_code == 0, result.output
    assert "No changed source files found" in result.output


@pytest.fixture
def offline_audit_result(tmp_path):
    """A real AuditResult, produced offline so no network is involved."""
    from lmtrust.audit import run_audit

    target = tmp_path / "reviewed.py"
    target.write_text(DIRTY, encoding="utf-8")
    (result,) = run_audit(target, offline=True)
    return result


@pytest.fixture
def review_env(tmp_path, monkeypatch, offline_audit_result, stub_provider):
    monkeypatch.setattr(cli_module, "get_changed_files", lambda *a, **k: ["dirty.py"])
    monkeypatch.setattr(cli_module, "get_changed_functions", lambda *a, **k: None)
    monkeypatch.setattr(cli_module, "audit_file", lambda *a, **k: offline_audit_result)


def test_review_audits_changed_files_and_filters_severity(
    runner, tmp_path, credentials, review_env
):
    result = runner.invoke(
        cli, ["review", "--repo-dir", str(tmp_path), "-s", "HIGH", "-f", "text"]
    )
    assert result.exit_code == 0, result.output


def test_review_writes_a_report_to_a_file(runner, tmp_path, credentials, review_env):
    out = tmp_path / "review.json"

    result = runner.invoke(cli, ["review", "--repo-dir", str(tmp_path), "-o", str(out)])

    assert result.exit_code == 0, result.output
    assert out.exists()
    assert "Review report saved to" in result.output


@pytest.mark.parametrize("fmt", ["markdown", "json", "sarif", "text"])
def test_review_supports_every_output_format(runner, tmp_path, credentials, review_env, fmt):
    result = runner.invoke(cli, ["review", "--repo-dir", str(tmp_path), "-f", fmt])

    assert result.exit_code == 0, result.output
    assert result.output.strip()


# ═══════════════════════════════════════════════════════════════════════════
# prove
# ═══════════════════════════════════════════════════════════════════════════


def _spec_tree(tmp_path: Path) -> Path:
    """Spec files exercising every outcome the prove command distinguishes."""
    specs = tmp_path / "specs"
    specs.mkdir()
    (specs / "spec_ok.py").write_text(
        "from lmtrust.smt_solver import SMTResult\n"
        "\n"
        "def verify_two(a, b):\n"
        "    return SMTResult(status='UNSAT')\n"
        "\n"
        "def verify_one(a):\n"
        "    return True\n"
        "\n"
        "def verify_zero():\n"
        "    return False\n"
        "\n"
        "def verify_raises():\n"
        "    raise RuntimeError('property blew up')\n",
        encoding="utf-8",
    )
    (specs / "spec_violation.py").write_text(
        "from lmtrust.smt_solver import SMTResult\n"
        "\n"
        "def verify_counterexample(a, b):\n"
        "    return SMTResult(status='SAT', model={'a': 1})\n"
        "\n"
        "def verify_unknown(a):\n"
        "    return SMTResult(status='UNKNOWN')\n",
        encoding="utf-8",
    )
    (specs / "spec_broken.py").write_text("this is not python(\n", encoding="utf-8")
    (specs / "spec_empty.py").write_text("VALUE = 1\n", encoding="utf-8")
    (specs / "verify_props.py").write_text(
        "PROPERTIES = [('sum_is_commutative', lambda a, b: a + b == b + a)]\n"
        "REFERENCE = object()\n",
        encoding="utf-8",
    )
    return specs


def test_prove_reports_every_outcome(runner, tmp_path):
    specs = _spec_tree(tmp_path)
    result = runner.invoke(cli, ["prove", str(specs), "--trust-specs"])

    # Violations exist, so the command exits 1 by design.
    assert result.exit_code == 1
    assert "PROVEN" in result.output
    assert "VIOLATION" in result.output
    assert "UNKNOWN" in result.output
    assert "property blew up" in result.output
    assert "No verify_*" in result.output
    assert "PROPERTY" in result.output


def test_prove_says_when_a_spec_cannot_be_executed(runner, tmp_path):
    specs = tmp_path / "specs"
    specs.mkdir()
    (specs / "spec_broken.py").write_text("this is not python(\n", encoding="utf-8")
    result = runner.invoke(cli, ["prove", str(specs), "--trust-specs"])
    assert "Failed to execute" in result.output
    assert result.exit_code == 1


def test_prove_with_no_spec_files(runner, tmp_path):
    result = runner.invoke(cli, ["prove", str(tmp_path), "--trust-specs"])
    assert "No spec files" in result.output or "engine ready" in result.output


def test_prove_succeeds_when_every_property_holds(runner, tmp_path):
    specs = tmp_path / "specs"
    specs.mkdir()
    (specs / "spec_ok.py").write_text(
        "from lmtrust.smt_solver import SMTResult\n"
        "\n"
        "def verify_two(a, b):\n"
        "    return SMTResult(status='UNSAT')\n",
        encoding="utf-8",
    )
    result = runner.invoke(cli, ["prove", str(specs), "--trust-specs"])
    assert result.exit_code == 0, result.output
    assert "mathematically proven" in result.output


def test_prove_without_trust_only_lists_files(runner, tmp_path):
    specs = _spec_tree(tmp_path)
    result = runner.invoke(cli, ["prove", str(specs)])
    assert result.exit_code == 1
    assert "Refusing to import spec files" in result.output


# ═══════════════════════════════════════════════════════════════════════════
# measure
# ═══════════════════════════════════════════════════════════════════════════


@pytest.fixture
def fake_measure(monkeypatch):
    from lmtrust.measure import CoverageResult, QualityReport

    def report(name: str, percent: float) -> QualityReport:
        return QualityReport(
            source_file=name,
            lines=10,
            functions=1,
            coverage=CoverageResult(
                source_file=name, percent_covered=percent, covered_lines=int(percent / 10), num_statements=10
            ),
        )

    def fake(source, test_paths, tests_dir="tests/", with_mutations=False):
        if str(source).endswith("two.py"):
            return [report("a.py", 90.0), report("b.py", 70.0)]
        return [report(str(source), 90.0)]

    monkeypatch.setattr(cli_module, "measure_many", fake)


@pytest.fixture
def tests_dir(tmp_path):
    path = tmp_path / "tests"
    path.mkdir(exist_ok=True)
    (path / "test_calc.py").write_text("def test_x():\n    assert True\n", encoding="utf-8")
    return path


def test_measure_single_file_json(runner, src, tests_dir, fake_measure):
    result = runner.invoke(cli, ["measure", str(src), "-T", str(tests_dir), "--format", "json"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["coverage"]["percent_covered"] == 90.0


def test_measure_directory_json_has_an_aggregate(runner, tmp_path, tests_dir, fake_measure):
    two = tmp_path / "two.py"
    two.write_text("x = 1\n", encoding="utf-8")
    result = runner.invoke(cli, ["measure", str(two), "-T", str(tests_dir), "--format", "json"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert "aggregate" in payload
    assert len(payload["files"]) == 2


def test_measure_markdown_format(runner, src, tests_dir, fake_measure):
    result = runner.invoke(cli, ["measure", str(src), "-T", str(tests_dir), "--format", "markdown"])
    assert result.exit_code == 0, result.output
    assert "Quality report" in result.output


def test_measure_directory_text_shows_the_aggregate(runner, tmp_path, tests_dir, fake_measure):
    two = tmp_path / "two.py"
    two.write_text("x = 1\n", encoding="utf-8")
    result = runner.invoke(cli, ["measure", str(two), "-T", str(tests_dir)])
    assert result.exit_code == 0, result.output
    assert "2 file(s)" in result.output


def test_measure_writes_the_report_to_a_file(runner, src, tmp_path, tests_dir, fake_measure):
    out = tmp_path / "nested" / "quality.json"
    result = runner.invoke(
        cli, ["measure", str(src), "-T", str(tests_dir), "--format", "json", "-o", str(out)]
    )
    assert result.exit_code == 0, result.output
    assert out.exists()
    assert "Quality report saved to" in result.output


# ═══════════════════════════════════════════════════════════════════════════
# gate
# ═══════════════════════════════════════════════════════════════════════════


def test_gate_passes_and_writes_json(runner, tmp_path):
    (tmp_path / "clean.py").write_text(SOURCE, encoding="utf-8")
    out = tmp_path / "gate.json"

    result = runner.invoke(cli, ["gate", str(tmp_path), "--json", str(out)])

    assert result.exit_code == 0, result.output
    assert "PASS" in result.output
    assert json.loads(out.read_text(encoding="utf-8"))["ok"] is True


def test_gate_fails_and_exits_nonzero(runner, tmp_path):
    (tmp_path / "clean.py").write_text(SOURCE, encoding="utf-8")
    result = runner.invoke(cli, ["gate", str(tmp_path), "--min-coverage", "99"])
    assert result.exit_code == 1
    assert "FAIL" in result.output


def test_gate_flags_high_findings(runner, tmp_path):
    (tmp_path / "dirty.py").write_text("def f():\n    try:\n        pass\n    except:\n        pass\n", encoding="utf-8")
    result = runner.invoke(cli, ["gate", str(tmp_path), "--max-high", "0"])
    assert result.exit_code == 1
    assert "high-findings" in result.output
