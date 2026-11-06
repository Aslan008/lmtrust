"""Blind-spot tests for lmtrust.verify.

Covers:
  B13 (HIGH)   — run_mutmut crashes when proc.stdout is None.
  B14 (MEDIUM) — _RE_MUTATION_ID false positive on '2-1 result'.
  B15 (LOW)    — format_result(None) raises AttributeError.

Plus contract, boundary, adversarial, and negative tests.
"""

from __future__ import annotations

import pytest

from lmtrust.verify import (
    parse_mutmut_results,
    VerifyResult,
    format_result,
    run_mutmut,
)


# ── B13 (HIGH): run_mutmut with proc.stdout=None ──────────────────────────────


class FakeProc:
    """Minimal CompletedProcess-like object whose stdout is None."""

    def __init__(self, stdout=None, stderr="", returncode=0):
        self.stdout = stdout
        self.stderr = stderr
        self.returncode = returncode


def test_b13_run_mutmut_stdout_none_handled_gracefully():
    """B13 (FIXED): run_mutmut now uses `(proc.stdout or "")` so None stdout
    is handled gracefully instead of raising TypeError.
    """

    def fake_runner(cmd):
        # First call: mutmut run  → return success
        # Second call: mutmut results → stdout=None (previously crashed)
        if "results" in cmd:
            return FakeProc(stdout=None, stderr="", returncode=0)
        return FakeProc(stdout="", stderr="", returncode=0)

    # Should NOT raise — None stdout is handled
    result = run_mutmut("src/mymodule.py", runner=fake_runner, use_wsl=False)
    assert isinstance(result, VerifyResult)


# ── B14 (MEDIUM): _RE_MUTATION_ID false positive ──────────────────────────────


def test_b14_mutation_id_no_false_positive_dash():
    """B14 (FIXED): The regex now only matches colons (not dashes), so a line
    like '2 - 1 result' is no longer misinterpreted as a survived mutation ID.
    """

    result = parse_mutmut_results("2 - 1 result")
    # The false positive is fixed: '2' should NOT be in survived_ids
    assert "2" not in result.survived_ids
    assert result.survived_ids == []


# ── B15 (LOW): format_result(None) ─────────────────────────────────────────────


def test_b15_format_result_none_raises_attributeerror():
    """format_result accesses result.kill_score on None → AttributeError."""

    with pytest.raises(AttributeError):
        format_result(None)


# ── L0 smoke ───────────────────────────────────────────────────────────────────


def test_l0_smoke_empty_string_returns_all_zeros():
    """parse_mutmut_results('') returns a VerifyResult with all zero counts."""

    result = parse_mutmut_results("")
    assert isinstance(result, VerifyResult)
    assert result.killed == 0
    assert result.survived == 0
    assert result.timeout == 0
    assert result.skipped == 0
    assert result.total == 0
    assert result.kill_score == 0.0


# ── L1 contract ────────────────────────────────────────────────────────────────


def test_l1_contract_killed_and_survived_counts():
    """parse_mutmut_results parses 'Killed 13 mutations' and 'Survived 2 mutations'."""

    result = parse_mutmut_results("Killed 13 mutations\nSurvived 2 mutations")
    assert result.killed == 13
    assert result.survived == 2


def test_l1_contract_rating_excellent():
    """kill_score >= 0.8 → 'excellent'."""

    result = VerifyResult(killed=8, survived=2)  # 8/10 = 0.8
    assert result.kill_score >= 0.8
    assert result.rating == "excellent"


def test_l1_contract_rating_acceptable():
    """0.5 <= kill_score < 0.8 → 'acceptable'."""

    result = VerifyResult(killed=5, survived=5)  # 5/10 = 0.5
    assert 0.5 <= result.kill_score < 0.8
    assert result.rating == "acceptable"


def test_l1_contract_rating_weak():
    """kill_score < 0.5 → 'weak'."""

    result = VerifyResult(killed=2, survived=8)  # 2/10 = 0.2
    assert result.kill_score < 0.5
    assert result.rating == "weak"


def test_l1_contract_format_result_contains_kill_score():
    """format_result output contains 'Kill score'."""

    result = VerifyResult(killed=10, survived=0)
    output = format_result(result)
    assert "Kill score" in output


# ── L2 boundary ────────────────────────────────────────────────────────────────


def test_l2_boundary_none_input_raises_typeerror():
    """parse_mutmut_results(None) raises TypeError."""

    with pytest.raises(TypeError):
        parse_mutmut_results(None)


def test_l2_boundary_total_zero_kill_score_zero():
    """VerifyResult with total=0 and all zeros → kill_score=0.0."""

    result = VerifyResult(killed=0, survived=0, timeout=0, skipped=0, total=0)
    assert result.total == 0
    assert result.kill_score == 0.0


# ── L4 adversarial ─────────────────────────────────────────────────────────────


def test_l4_adversarial_timeout_parsed():
    """parse_mutmut_results parses 'Timeout 5 mutations' → timeout=5."""

    result = parse_mutmut_results("Timeout 5 mutations")
    assert result.timeout == 5


def test_l4_adversarial_skipped_parsed():
    """parse_mutmut_results parses 'Skipped 3 mutations' → skipped=3."""

    result = parse_mutmut_results("Skipped 3 mutations")
    assert result.skipped == 3


# ── L9 negative ────────────────────────────────────────────────────────────────


def test_l9_negative_to_dict_contains_all_expected_keys():
    """VerifyResult.to_dict() contains all expected keys."""

    result = VerifyResult(killed=5, survived=2, timeout=1, skipped=1)
    d = result.to_dict()
    expected_keys = {
        "killed",
        "survived",
        "timeout",
        "skipped",
        "total",
        "kill_score",
        "kill_pct",
        "rating",
        "survived_ids",
    }
    assert expected_keys.issubset(d.keys())


def test_l9_negative_survived_ids_defaults_to_empty_list():
    """VerifyResult.survived_ids defaults to [] (not None)."""

    result = VerifyResult()
    assert result.survived_ids is not None
    assert result.survived_ids == []
