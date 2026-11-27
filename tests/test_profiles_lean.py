"""tests/test_profiles_lean.py — Unit tests for LeanProfile."""

from pathlib import Path

from lmtrust.profile import FunctionInfo, TestError
from lmtrust.profiles import detect_language, get_profile
from lmtrust.profiles.lean import LeanProfile


def test_detect_language_lean():
    assert detect_language("foo.lean") == "lean"
    assert detect_language(Path("src/math/combat.lean")) == "lean"


def test_get_profile_lean():
    profile = get_profile("lean")
    assert isinstance(profile, LeanProfile)
    assert profile.language == "lean"
    assert profile.file_extension == ".lean"
    assert profile.test_file_pattern == "*Test.lean"


def test_lean_extract_functions():
    code = """
def clamp_hp (hp max_hp : Nat) : Nat :=
  if hp > max_hp then max_hp else hp

theorem hp_le_max (hp max_hp : Nat) :
  clamp_hp hp max_hp <= max_hp := by
  sorry

lemma helper_lemma (x : Nat) : x + 0 = x := by
  rfl

structure Player where
  hp : Nat
  name : String
"""
    profile = LeanProfile()
    funcs = profile.extract_functions(code)
    names = [f.name for f in funcs]
    assert "clamp_hp" in names
    assert "hp_le_max" in names
    assert "helper_lemma" in names
    assert "Player" in names

    clamp_fn = next(f for f in funcs if f.name == "clamp_hp")
    assert "hp" in clamp_fn.params or "max_hp" in clamp_fn.params


def test_lean_parse_coverage_markers_and_inferred():
    code = """
@[lmtrust(layer = "L0", direction = "D1")]
theorem test_smoke_init : True := by trivial

-- @lmtrust(L2, D1)
def test_custom_boundary : True := by trivial

theorem test_boundary_zero : True := by trivial
def test_monotonic_invariant : True := by trivial
"""
    profile = LeanProfile()
    items = profile.parse_coverage(code)
    assert len(items) == 4

    # Marker 1
    assert items[0].name == "test_smoke_init"
    assert items[0].layer == "L0"
    assert items[0].direction == "D1"
    assert items[0].source == "marker"

    # Marker 2
    assert items[1].name == "test_custom_boundary"
    assert items[1].layer == "L2"
    assert items[1].direction == "D1"
    assert items[1].source == "marker"

    # Inferred 1 (boundary)
    assert items[2].name == "test_boundary_zero"
    assert items[2].layer == "L2"
    assert items[2].source == "inferred"

    # Inferred 2 (invariant)
    assert items[3].name == "test_monotonic_invariant"
    assert items[3].layer == "L3"
    assert items[3].source == "inferred"


def test_lean_validate_syntax():
    profile = LeanProfile()
    assert profile.validate_syntax("def foo (x : Nat) : Nat := x + 1")
    assert not profile.validate_syntax("")
    assert not profile.validate_syntax("def broken (x : Nat : Nat := [")

    # Blind spot tests: brackets inside string literals and comments
    assert profile.validate_syntax('def msg : String := "hello ("')
    assert profile.validate_syntax('def foo : Nat := 1 -- note: ) comment')
    assert profile.validate_syntax('def bar : Nat := 1 /- ( nested [ -/ ')


def test_lean_parse_coverage_reversed_attribute_order():
    code = '@[lmtrust(direction = "D2", layer = "L5")]\ntheorem test_fsm : True := by trivial'
    profile = LeanProfile()
    items = profile.parse_coverage(code)
    assert len(items) == 1
    assert items[0].layer == "L5"
    assert items[0].direction == "D2"


def test_lean_count_test_functions():
    code = """
def test_one : True := by trivial
theorem test_two : True := by trivial
#eval 42
def regular_func : Nat := 10
"""
    profile = LeanProfile()
    assert profile.count_test_functions(code) == 3


def test_lean_auto_detect_layers():
    profile = LeanProfile()
    math_code = "def calc (x y : Nat) : Nat := if x > y then x + y else 0"
    layers = profile.auto_detect_layers(math_code)
    assert "L0" in layers
    assert "L1" in layers
    assert "L2" in layers
    assert "L3" in layers
    assert "L4" in layers


def test_lean_all_function_names():
    code = """
def foo : Nat := 1
theorem bar : True := by trivial
structure Baz where
  val : Nat
"""
    profile = LeanProfile()
    names = profile.all_function_names(code)
    assert names == ["foo", "bar", "Baz"]


def test_lean_functions_containing_lines():
    code = """-- Line 1
def first (x : Nat) : Nat :=
  x + 1

-- Line 5
theorem second : True := by
  trivial
"""
    profile = LeanProfile()
    # Line 2 is inside 'first'
    assert profile.functions_containing_lines(code, [2]) == ["first"]
    # Line 6 is inside 'second'
    assert profile.functions_containing_lines(code, [6]) == ["second"]


def test_lean_generate_mutations():
    profile = LeanProfile()
    code = """
def check (a b : Nat) : Bool :=
  if a <= b then true else false

theorem proof_check (x : Nat) : True := by
  trivial
"""
    mutants = profile._generate_mutations(code)
    assert len(mutants) > 0
    # One mutation should replace <= with <
    assert any("a < b" in m for m in mutants)
    # One mutation should flip true to false
    assert any("false else false" in m or "true else true" in m for m in mutants)
    # One mutation should replace tactic with sorry
    assert any("by sorry" in m for m in mutants)

    # Identifiers containing 'true'/'false' must not be corrupted
    ident_mutants = profile._generate_mutations("def is_true (x : Nat) : Nat := x")
    assert ident_mutants == []


def test_lean_run_tests_missing_file():
    profile = LeanProfile()
    res = profile.run_tests("non_existent_file.lean")
    assert res.exit_code != 0
    assert res.has_errors
    assert res.errors[0].error_type == "FileNotFoundError"


def test_lean_format_errors_and_scaffolding():
    profile = LeanProfile()
    errs = [TestError(test_name="test_foo", error_type="TacticFailed", error_message="unsolved goals")]
    prompt = profile.format_errors_for_healing(errs)
    assert "TacticFailed" in prompt
    assert "unsolved goals" in prompt

    funcs = [FunctionInfo(name="calc_dmg", params=["atk", "def"])]
    template = profile.test_template(funcs, ["L0", "L2"], "MyModule")
    assert "import MyModule" in template
    assert "test_calc_dmg_smoke" in template
    assert "test_calc_dmg_boundary" in template


def test_lean_run_mutations_missing_file():
    profile = LeanProfile()
    res = profile.run_mutations("non_existent_file.lean")
    assert res.kill_score == 0.0
    assert res.killed == 0
    assert res.survived == 0
    assert "Source file not found" in res.raw_output


def test_lean_run_mutations_no_test_file(tmp_path):
    src = tmp_path / "Math.lean"
    src.write_text("def f (a b : Nat) : Bool := a <= b\n", encoding="utf-8")
    profile = LeanProfile()
    res = profile.run_mutations(src, tests_dir=tmp_path / "missing_tests")
    assert res.kill_score == 0.0
    assert res.survived > 0
    assert "No test file found" in res.raw_output


def test_lean_infer_layer_and_direction_branches():
    profile = LeanProfile()
    cases = [
        ("test_contract_api", ("L1", "D7")),
        ("test_fallback_err", ("L4b", "D4")),
        ("test_adversarial_sec", ("L4", "D8")),
        ("test_state_transition", ("L5", "D2")),
        ("test_cross_data", ("L6", "D3")),
        ("test_concurrent_race", ("L7", "D6")),
        ("test_temporal_perf", ("L8", "D9")),
        ("test_negative_leak", ("L9", "D5")),
        ("test_monoton_invariant", ("L3", "D10")),
        ("test_math_overflow", ("L2", "D1")),
    ]
    for name, expected in cases:
        assert profile._infer_layer_direction(name) == expected


def test_lean_run_tests_and_parse_output(tmp_path):
    import subprocess
    from types import SimpleNamespace
    from unittest.mock import patch

    profile = LeanProfile()
    test_file = tmp_path / "MathTest.lean"
    test_file.write_text("theorem test_ok : True := by trivial\n", encoding="utf-8")

    # Missing toolchain
    with patch.object(profile, "_resolve_lake", return_value=None), patch.object(profile, "_resolve_lean", return_value=None):
        res = profile.run_tests(test_file)
        assert res.has_errors
        assert res.errors[0].error_type == "ToolchainMissing"

    # Lake project execution + mixed output parsing
    (tmp_path / "lakefile.lean").write_text("-- lake\n", encoding="utf-8")
    proc_out = SimpleNamespace(
        returncode=1,
        stdout="✓ test_a passed\n✗ test_b: failed\nMain.lean:5: error: type mismatch\n",
        stderr="",
    )
    with patch.object(profile, "_resolve_lake", return_value="lake"), patch("subprocess.run", return_value=proc_out):
        res = profile.run_tests(test_file)
        assert res.passed_count == 1
        assert res.failed_count == 1
        assert res.error_count == 1

    # Timeout and generic exception
    with patch.object(profile, "_resolve_lake", return_value="lake"), patch("subprocess.run", side_effect=subprocess.TimeoutExpired("lake", 5)):
        res = profile.run_tests(test_file, timeout=5)
        assert res.errors[0].error_type == "Timeout"

    with patch.object(profile, "_resolve_lake", return_value="lake"), patch("subprocess.run", side_effect=OSError("boom")):
        res = profile.run_tests(test_file)
        assert res.errors[0].error_type == "OSError"

    # Non-zero exit with empty output
    parsed = profile._parse_test_output("", 2)
    assert parsed.errors[0].error_type == "NonZeroExit"


def test_lean_run_mutations_kills_and_restores(tmp_path):
    from unittest.mock import patch

    from lmtrust.profile import TestRunResult

    src = tmp_path / "Combat.lean"
    original = "def clamp (a b : Nat) : Bool := a <= b\n"
    src.write_text(original, encoding="utf-8")
    test_file = tmp_path / "CombatTest.lean"
    test_file.write_text("theorem test_clamp : True := by trivial\n", encoding="utf-8")

    profile = LeanProfile()
    calls = {"n": 0}

    def fake_run_tests(_path, timeout=30):
        calls["n"] += 1
        if calls["n"] == 1:
            return TestRunResult(exit_code=1, output="failed", failed_count=1)
        return TestRunResult(exit_code=0, output="ok", passed_count=1)

    with patch.object(profile, "run_tests", side_effect=fake_run_tests):
        res = profile.run_mutations(src, tests_dir=tmp_path)
        assert res.killed == 1
        assert res.survived >= 0
        assert src.read_text(encoding="utf-8") == original

    # Empty source -> 0 mutants, score 1.0
    empty_src = tmp_path / "Empty.lean"
    empty_src.write_text("-- nothing\n", encoding="utf-8")
    empty_res = profile.run_mutations(empty_src, tests_dir=tmp_path)
    assert empty_res.total == 0
    assert empty_res.kill_score == 0.0


def test_lean_derive_import_and_validate_with_lean(tmp_path):
    from types import SimpleNamespace
    from unittest.mock import patch

    profile = LeanProfile()
    assert profile.derive_import("src/Game/Combat.lean") == "Combat"
    assert profile.derive_import("") == ""

    with patch.object(profile, "_resolve_lean", return_value="lean"), patch(
        "subprocess.run", return_value=SimpleNamespace(returncode=0)
    ):
        assert profile.validate_syntax("def x : Nat := 1") is True

    with patch.object(profile, "_resolve_lean", return_value="lean"), patch(
        "subprocess.run", side_effect=OSError("fail")
    ):
        assert profile.validate_syntax("def x : Nat := 1") is True
