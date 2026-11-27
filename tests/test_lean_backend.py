"""tests/test_lean_backend.py — Unit tests for Lean 4 verification backend."""

from unittest.mock import patch

from lmtrust.backends.lean_backend import (
    TRUSTED_STANDARD_AXIOMS,
    LeanProofResult,
    LeanVerificationEngine,
    extract_theorems_from_source,
    self_test_lean,
)


def test_trusted_axioms():
    assert "propext" in TRUSTED_STANDARD_AXIOMS
    assert "Classical.choice" in TRUSTED_STANDARD_AXIOMS
    assert "Quot.sound" in TRUSTED_STANDARD_AXIOMS
    assert "sorryAx" not in TRUSTED_STANDARD_AXIOMS


def test_extract_theorems_from_source():
    source = """
def helper : Nat := 1
theorem my_thm (x : Nat) : x + 0 = x := by rfl
lemma another_lemma : True := by trivial
protected theorem qualified.thm : 1 = 1 := by rfl

-- Line comment: theorem commented_line : 1 = 1
/- Block comment:
theorem commented_block : 1 = 1
-/
/- Nested /- comment -/ theorem nested_fake : 1 = 1 -/
"""
    thms = extract_theorems_from_source(source)
    assert thms == ["my_thm", "another_lemma", "qualified.thm"]


def test_parse_lean_output_multiline_axioms():
    engine = LeanVerificationEngine(lean_cmd="mock_lean")
    output = """
'multiline_thm' depends on axioms: [
  propext,
  Classical.choice
]
"""
    theorems = ["multiline_thm"]
    results = engine._parse_lean_output(theorems, output, returncode=0, elapsed=0.1)
    assert len(results) == 1
    assert results[0].is_proven
    assert results[0].axioms == ["propext", "Classical.choice"]


def test_parse_lean_output_multiline_sorry_detected():
    engine = LeanVerificationEngine(lean_cmd="mock_lean")
    output = """
'cheated_thm' depends on axioms: [
  propext,
  sorryAx
]
"""
    theorems = ["cheated_thm"]
    results = engine._parse_lean_output(theorems, output, returncode=0, elapsed=0.1)
    assert len(results) == 1
    assert results[0].status == "CHEAT"
    assert "sorry" in results[0].error


def test_parse_lean_output_unreported_theorem_is_unknown():
    engine = LeanVerificationEngine(lean_cmd="mock_lean")
    output = "'other_thm' does not depend on any axioms\n"
    theorems = ["unreported_thm"]
    results = engine._parse_lean_output(theorems, output, returncode=0, elapsed=0.1)
    assert len(results) == 1
    assert results[0].status == "UNKNOWN"
    assert "No axiom verification report found" in results[0].error


def test_parse_lean_output_proven():
    engine = LeanVerificationEngine(lean_cmd="mock_lean")
    output = """
'thm1' depends on axioms: [propext, Quot.sound]
'thm2' does not depend on any axioms
"""
    theorems = ["thm1", "thm2"]
    results = engine._parse_lean_output(theorems, output, returncode=0, elapsed=0.1)

    assert len(results) == 2
    assert results[0].is_proven
    assert results[0].theorem_name == "thm1"
    assert results[0].axioms == ["propext", "Quot.sound"]

    assert results[1].is_proven
    assert results[1].theorem_name == "thm2"
    assert results[1].axioms == []


def test_parse_lean_output_cheat_sorry():
    engine = LeanVerificationEngine(lean_cmd="mock_lean")
    output = """
'cheated_thm' depends on axioms: [sorryAx]
warning: declaration uses 'sorry'
"""
    theorems = ["cheated_thm"]
    results = engine._parse_lean_output(theorems, output, returncode=0, elapsed=0.1)

    assert len(results) == 1
    assert results[0].status == "CHEAT"
    assert "sorry" in results[0].error


def test_parse_lean_output_untrusted_axiom():
    engine = LeanVerificationEngine(lean_cmd="mock_lean")
    output = """
'bogus_thm' depends on axioms: [propext, my_untrusted_axiom]
"""
    theorems = ["bogus_thm"]
    results = engine._parse_lean_output(theorems, output, returncode=0, elapsed=0.1)

    assert len(results) == 1
    assert results[0].status == "CHEAT"
    assert "untrusted custom axioms" in results[0].error


def test_parse_lean_output_violation_error():
    engine = LeanVerificationEngine(lean_cmd="mock_lean")
    output = """
test.lean:10:4: error: type mismatch
  expected 1 = 2
  got 1 = 1
"""
    theorems = ["failed_thm"]
    results = engine._parse_lean_output(theorems, output, returncode=1, elapsed=0.1)

    assert len(results) == 1
    assert results[0].status == "VIOLATION"
    assert "error: type mismatch" in results[0].error


def test_verify_file_missing():
    engine = LeanVerificationEngine(lean_cmd="mock_lean")
    results = engine.verify_file("non_existent_path.lean")
    assert len(results) == 1
    assert results[0].status == "UNKNOWN"
    assert "not found" in results[0].error.lower()


def test_self_test_lean_unavailable():
    engine = LeanVerificationEngine(lean_cmd=None)
    failures = self_test_lean(engine)
    assert len(failures) == 1
    assert "not found" in failures[0].lower()


def test_self_test_lean_canary_evaluation():
    engine = LeanVerificationEngine(lean_cmd="mock_lean")

    # Simulate canary results: canary 1 passes, canary 2 passes (fails false thm), canary 3 passes (catches sorry)
    def mock_verify_source(src, target_theorems=None, timeout=60):
        if "canary_valid" in src:
            return [LeanProofResult(status="PROVEN", theorem_name="canary_valid")]
        elif "canary_false" in src:
            return [LeanProofResult(status="VIOLATION", theorem_name="canary_false")]
        elif "canary_sorry" in src:
            return [LeanProofResult(status="CHEAT", theorem_name="canary_sorry")]
        return []

    with patch.object(engine, "verify_source", side_effect=mock_verify_source):
        failures = self_test_lean(engine)
        assert failures == []


def test_self_test_lean_catches_broken_verifier():
    engine = LeanVerificationEngine(lean_cmd="mock_lean")

    # Verifier that accepts everything (even false and sorry)
    def broken_verify_source(src, target_theorems=None, timeout=60):
        return [LeanProofResult(status="PROVEN", theorem_name="canary")]

    with patch.object(engine, "verify_source", side_effect=broken_verify_source):
        failures = self_test_lean(engine)
        assert len(failures) >= 2  # canary_false and canary_sorry must trigger


def test_resolve_lean_and_lake_cmds(monkeypatch, tmp_path):
    from lmtrust.backends import lean_backend

    fake_lean = tmp_path / "lean.exe"
    fake_lean.write_text("", encoding="utf-8")
    fake_lake = tmp_path / "lake.exe"
    fake_lake.write_text("", encoding="utf-8")

    monkeypatch.setenv("LEAN_BIN", str(fake_lean))
    monkeypatch.setenv("LAKE_BIN", str(fake_lake))
    assert lean_backend._resolve_lean_cmd() == str(fake_lean)
    assert lean_backend._resolve_lake_cmd() == str(fake_lake)
    assert lean_backend.is_lean_available() is True

    monkeypatch.delenv("LEAN_BIN", raising=False)
    monkeypatch.delenv("LAKE_BIN", raising=False)
    with patch("shutil.which", return_value="/usr/bin/lean"):
        assert lean_backend._resolve_lean_cmd() == "/usr/bin/lean"
        assert lean_backend._resolve_lake_cmd() == "/usr/bin/lean"


def test_lean_proof_result_summary_and_flags():
    proven = LeanProofResult(status="PROVEN", theorem_name="t1", time_seconds=0.05, axioms=["propext"])
    assert proven.is_proven and not proven.is_violation
    assert "PROVEN" in proven.summary()
    assert "propext" in proven.summary()

    cheat = LeanProofResult(status="CHEAT", theorem_name="t2", error="uses sorryAx")
    assert cheat.is_violation and not cheat.is_proven
    assert "CHEAT/UNSOUND" in cheat.summary()

    viol = LeanProofResult(status="VIOLATION", theorem_name="t3", error="type mismatch")
    assert viol.is_violation
    assert "VIOLATION" in viol.summary()

    unk = LeanProofResult(status="UNKNOWN", theorem_name="t4", error="timeout")
    assert not unk.is_violation
    assert "UNKNOWN" in unk.summary()


def test_verify_source_execution_paths(tmp_path):
    import subprocess
    from types import SimpleNamespace

    engine = LeanVerificationEngine(lean_cmd="mock_lean")
    src = 'def s := "escaped \\" quote"\ntheorem ok_thm : 1 = 1 := by rfl\n'

    # Success path
    ok_proc = SimpleNamespace(returncode=0, stdout="'ok_thm' does not depend on any axioms\n", stderr="")
    with patch("subprocess.run", return_value=ok_proc):
        res = engine.verify_source(src)
        assert len(res) == 1
        assert res[0].is_proven

    # Timeout path
    with patch("subprocess.run", side_effect=subprocess.TimeoutExpired(cmd="lean", timeout=5)):
        res = engine.verify_source(src, timeout=5)
        assert len(res) == 1
        assert res[0].status == "UNKNOWN"
        assert "timed out" in res[0].error

    # Generic subprocess error path
    with patch("subprocess.run", side_effect=OSError("no binary")):
        res = engine.verify_source(src)
        assert len(res) == 1
        assert res[0].status == "UNKNOWN"
        assert "Failed to execute" in res[0].error

    # No theorems in source -> empty list
    assert engine.verify_source("def pure_fn := 42") == []

    # verify_file on valid file
    lean_file = tmp_path / "Ok.lean"
    lean_file.write_text(src, encoding="utf-8")
    with patch("subprocess.run", return_value=ok_proc):
        file_res = engine.verify_file(lean_file)
        assert len(file_res) == 1 and file_res[0].is_proven
