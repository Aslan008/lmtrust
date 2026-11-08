"""test_gemini_regressions.py — the ten defects an outside review found, pinned.

Each case names the failure that was reproduced before the fix, so a regression
says which mechanism came back instead of just "assertion failed".
"""

from __future__ import annotations

import ast
import subprocess
from pathlib import Path

import pytest
from click.testing import CliRunner

import lmtrust.generate as generate_module
from lmtrust.cli import cli
from lmtrust.diff import get_changed_files
from lmtrust.heuristics import heuristic_audit
from lmtrust.mutation import _apply, _char_offset, _splice, generate_mutants
from lmtrust.probe import build_cases, probe_module

# ── 2. mutation: CPython reports UTF-8 *byte* offsets ──────────────────────


def test_char_offset_converts_bytes_to_characters():
    line = 'x = "привет" + 1\n'
    byte_offset = line.encode("utf-8").index(b"1")
    assert byte_offset != line.index("1"), "the two must differ for this test to mean anything"
    assert _char_offset(line, byte_offset) == line.index("1")


def test_splice_lands_on_the_right_token_after_cyrillic():
    source = 'x = "привет" + "1"\n'
    node = next(
        n for n in ast.walk(ast.parse(source)) if isinstance(n, ast.Constant) and n.value == "1"
    )
    assert _splice(source, node, "'ZZZ'") == 'x = "привет" + \'ZZZ\'\n'


def test_apply_does_not_replace_a_later_literal_after_cyrillic():
    """The offset points past the intended token; a naive slice hits the next one."""
    source = 'x = "привет" + "1" + "尾" * 40\n'
    mutants = [m for m in generate_mutants(source, "m.py") if '"1"' in (m.original or "")]
    if not mutants:
        pytest.skip("no mutant targets the first literal in this source")
    for mutant in mutants:
        mutated = _apply(source, mutant)
        assert mutated is not None
        assert '"1"' not in mutated, "the targeted literal must be the one replaced"


def test_every_generated_mutant_still_compiles_with_cyrillic():
    source = 'x = "привет" * 2\n'
    for mutant in generate_mutants(source, "m.py"):
        mutated = _apply(source, mutant)
        if mutated is None:
            continue
        compile(mutated, "m.py", "exec")  # must not raise


def test_a_mutant_that_would_not_compile_is_not_counted(tmp_path, monkeypatch):
    """A splice in the wrong place must be dropped, never run and counted a kill."""
    from lmtrust import mutation as mutation_module

    module = tmp_path / "m.py"
    module.write_text("def f(x):\n    return x + 1\n", encoding="utf-8")
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_m.py").write_text(
        "import m\n\ndef test_f():\n    assert m.f(1) == 2\n", encoding="utf-8"
    )
    monkeypatch.chdir(tmp_path)

    real_apply = mutation_module._apply

    def broken_splice(src, mut):
        # An unmatched paren: definitely not valid Python, unlike `x + + 1`.
        spliced = real_apply(src, mut)
        return None if spliced is None else spliced + "\n)\n"

    monkeypatch.setattr(mutation_module, "_apply", broken_splice)

    report = mutation_module.run_mutations(module, [str(tests)], timeout=120)

    assert report.killed == 0, "an unparsable mutant must not be scored as a kill"
    assert report.skipped_unparsable == report.total
    assert "not compilable" in report.summary()


# ── 3. probe: keyword-only and positional-only parameters ─────────────────


def _fn(source: str) -> ast.FunctionDef:
    return next(n for n in ast.parse(source).body if isinstance(n, ast.FunctionDef))


def test_keyword_only_parameter_is_passed_by_name():
    cases = build_cases(_fn("def f(a, *, b):\n    return a\n"))
    assert all("b=" in call for call in cases), cases


def test_positional_only_parameter_is_not_dropped():
    cases = build_cases(_fn("def f(a, /, b):\n    return a\n"))
    assert all(call.count(",") == 1 for call in cases), cases


def test_generated_calls_for_star_and_slash_are_accepted(tmp_path):
    module = tmp_path / "m.py"
    module.write_text(
        "def f(a, *, b):\n    return (a, b)\n\ndef g(a, /, b):\n    return (a, b)\n",
        encoding="utf-8",
    )
    report = probe_module(module, trust=True, timeout=60)
    assert report.crashes == 0, [f.message for f in report.findings]


# ── 4. probe: Literal / Annotated return annotations ──────────────────────


def test_literal_return_annotation_does_not_kill_the_probe(tmp_path):
    module = tmp_path / "m.py"
    module.write_text(
        "from typing import Literal\n\ndef f(x: int) -> Literal['a']:\n    return 'a'\n",
        encoding="utf-8",
    )
    report = probe_module(module, trust=True, timeout=60)
    assert report.ok, report.error
    assert report.findings == []


def test_annotated_return_annotation_is_checked_against_its_inner_type(tmp_path):
    module = tmp_path / "m.py"
    module.write_text(
        "from typing import Annotated\n"
        "\n"
        "def f(x: int) -> Annotated[int, 'meta']:\n"
        "    if x == 0:\n"
        "        return 'not an int'\n"
        "    return x\n",
        encoding="utf-8",
    )
    report = probe_module(module, trust=True, timeout=60)
    assert report.ok, report.error
    assert report.contracts == 1


# ── 5. probe: Path and container unions ──────────────────────────────────


def test_path_parameter_is_probed(tmp_path):
    module = tmp_path / "m.py"
    module.write_text(
        "from pathlib import Path\n\ndef f(p: Path) -> str:\n    return p.name\n",
        encoding="utf-8",
    )
    report = probe_module(module, trust=True, timeout=60)
    assert report.functions == 1, "a Path parameter must not skip the whole function"


def test_container_union_is_probed():
    cases = build_cases(_fn("def f(x: list[int] | None):\n    return x\n"))
    assert "f([])" in cases


# ── 6. review: uncommitted edits to a tracked file ───────────────────────


def test_changed_files_sees_an_uncommitted_modification(tmp_path):
    git = ["git", "-c", "user.email=t@t", "-c", "user.name=t"]
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run([*git, "init", "-q"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run([*git, "add", "-A"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run([*git, "commit", "-qm", "one"], cwd=tmp_path, check=True, capture_output=True)

    (tmp_path / "a.py").write_text("x = 2\n", encoding="utf-8")  # never committed

    assert get_changed_files("HEAD", tmp_path) == [Path("a.py")]


# ── 7. generate: __future__ imports must stay first ──────────────────────


def test_merge_imports_keeps_future_first():
    merged = generate_module._merge_imports(
        ["import os\n\nx = 1\n", "from __future__ import annotations\n\ny = 2\n"]
    )
    compile(merged, "<merged>", "exec")  # must not raise
    assert merged.index("from __future__") < merged.index("import os")


# ── 8. heuristics: yaml.load with a positional safe loader ───────────────


def _yaml_hits(source: str) -> int:
    return sum(1 for f in heuristic_audit(source, "m.py") if "yaml.load" in f.title)


def test_positional_safe_loader_is_not_a_vulnerability():
    assert _yaml_hits("import yaml\nd = yaml.load(data, yaml.SafeLoader)\n") == 0


def test_keyword_safe_loader_is_not_a_vulnerability():
    assert _yaml_hits("import yaml\nd = yaml.load(data, Loader=yaml.SafeLoader)\n") == 0


def test_bare_yaml_load_is_still_a_vulnerability():
    assert _yaml_hits("import yaml\nd = yaml.load(data)\n") == 1


# ── 9. coverage --format html ────────────────────────────────────────────


def test_coverage_html_emits_html(tmp_path):
    test_file = tmp_path / "test_x.py"
    test_file.write_text("def test_a():\n    assert 1\n", encoding="utf-8")
    result = CliRunner().invoke(cli, ["coverage", str(test_file), "--format", "html"])
    assert result.exit_code == 0
    assert "<!DOCTYPE html>" in result.output
    assert "<table>" in result.output


# ── 10. verify: an explicit test path is honoured ────────────────────────


def test_verify_routes_explicit_tests_to_the_engine_that_honours_them(tmp_path, monkeypatch):
    """mutmut 3.7 cannot take a test path, so naming one must change the engine."""
    from lmtrust import verify as verify_module

    module = tmp_path / "m.py"
    module.write_text("def f():\n    return 1\n", encoding="utf-8")

    seen = {}

    def fake_run_mutations(path, tests):
        seen["tests"] = tests
        from lmtrust.mutation import MutationReport

        return MutationReport(module=str(path), total=1, killed=1)

    monkeypatch.setattr(
        "lmtrust.mutation.run_mutations", lambda p, t: fake_run_mutations(p, t)
    )
    result = verify_module.run_mutmut(
        str(module), tests_dir="tests/", runner=lambda cmd: None, use_wsl=False
    )

    assert seen["tests"] == ["tests/"]
    assert result.killed == 1
