"""test_smt_solver.py — Unit and blind spot tests for SMT / CDCL solver integration.

Covers:
- L0 Smoke: Data structures (SMTResult), engine initialization, solver availability.
- L1 Contract: check_satisfiability, prove_equivalence, verify_integer_bounds.
- L2 Boundary: threads <= 0, bits <= 0, inverted bounds (lower > upper), empty var_name.
- L4 Adversarial: build_fn returning None, single assertion scalar, exception handling.
- L4b Fallback: graceful degradation when SMT module is unavailable.
"""

from __future__ import annotations

import pytest

from lmtrust.smt_solver import (
    SMTResult,
    SMTVerificationEngine,
    is_smt_available,
)

# ── L0: Smoke & Data Structures ───────────────────────────────────────────────


def test_smt_result_data_structure():
    sat_res = SMTResult(
        status="SAT",
        model={"x": 42, "y": 100},
        conflicts=2,
        time_seconds=0.005,
    )
    assert sat_res.is_sat is True
    assert sat_res.is_unsat is False
    assert "x=42" in sat_res.summary()

    unsat_res = SMTResult(
        status="UNSAT",
        conflicts=0,
        time_seconds=0.001,
    )
    assert unsat_res.is_sat is False
    assert unsat_res.is_unsat is True
    assert "Mathematically Proven" in unsat_res.summary()

    unknown_res = SMTResult(status="UNKNOWN", error="timeout")
    assert unknown_res.is_sat is False
    assert unknown_res.is_unsat is False
    assert "UNKNOWN: timeout" in unknown_res.summary()


def test_smt_engine_availability():
    engine = SMTVerificationEngine()
    assert isinstance(engine.available, bool)


# ── L2: Boundary & Contract Validation ────────────────────────────────────────


def test_smt_engine_threads_validation():
    """L2 Boundary: threads must be a positive integer."""
    with pytest.raises(ValueError, match="threads must be a positive integer"):
        SMTVerificationEngine(threads=0)
    with pytest.raises(ValueError, match="threads must be a positive integer"):
        SMTVerificationEngine(threads=-4)


def test_verify_integer_bounds_validation():
    """L2 Boundary: verify_integer_bounds validates variable name, bits, and bounds ordering."""
    engine = SMTVerificationEngine()

    # Empty var_name
    with pytest.raises(ValueError, match="var_name must be a non-empty string"):
        engine.verify_integer_bounds("", 32, 0, 10, lambda v: v == 5)

    # bits <= 0
    with pytest.raises(ValueError, match="bits must be a positive integer"):
        engine.verify_integer_bounds("x", 0, 0, 10, lambda v: v == 5)
    with pytest.raises(ValueError, match="bits must be a positive integer"):
        engine.verify_integer_bounds("x", -32, 0, 10, lambda v: v == 5)

    # lower_bound > upper_bound (inverted bounds)
    with pytest.raises(ValueError, match=r"lower_bound \(100\) must be <= upper_bound \(50\)"):
        engine.verify_integer_bounds("x", 32, 100, 50, lambda v: v == 75)


def test_prove_equivalence_validation():
    """L2 Boundary: prove_equivalence validates variable name and bits."""
    engine = SMTVerificationEngine()

    with pytest.raises(ValueError, match="var_name must be a non-empty string"):
        engine.prove_equivalence("", 32, lambda x: x, lambda x: x)

    with pytest.raises(ValueError, match="bits must be a positive integer"):
        engine.prove_equivalence("x", 0, lambda x: x, lambda x: x)

    # Duplicate variable names must be rejected to prevent false equivalence proofs
    with pytest.raises(ValueError, match="contains duplicate variable names"):
        engine.prove_equivalence(["x", "x"], 32, lambda a, b: a - b, lambda a, b: 0)


# ── L4b: Fallback when SMT is Unavailable ─────────────────────────────────────


def test_smt_engine_unavailable_fallback():
    """L4b Fallback: when solver is unavailable, check_satisfiability returns clean UNKNOWN."""
    engine = SMTVerificationEngine()
    engine.smt = None  # Force unavailable
    assert engine.available is False

    res = engine.check_satisfiability(lambda ctx, smt: [])
    assert res.status == "UNKNOWN"
    assert "not available" in res.error


# ── L4: Adversarial Assertion Normalization ───────────────────────────────────


def test_check_satisfiability_handles_none_or_single_assertion():
    """L4 Adversarial: build_fn returning None or single item must not crash."""
    if not is_smt_available():
        pytest.skip("Local CDCL SMT solver is not installed or available.")

    engine = SMTVerificationEngine(threads=2)

    # 1. build_fn returns None -> handled cleanly as empty list
    res_none = engine.check_satisfiability(lambda ctx, smt: None)
    # Solver without constraints is trivially SAT or returns clean status
    assert res_none.status in ("SAT", "UNKNOWN")

    # 2. build_fn returns single constraint directly (not wrapped in list)
    def single_builder(ctx, smt):
        x = smt.BitVec("x", 16, ctx=ctx)
        return x == 10  # single assertion

    res_single = engine.check_satisfiability(single_builder)
    assert res_single.is_sat is True


# ── L1: Live Verification Contracts ───────────────────────────────────────────


def test_smt_engine_solve_when_available():
    """L1 Contract: SAT, UNSAT, and Equivalence checks with live solver."""
    if not is_smt_available():
        pytest.skip("Local CDCL SMT solver is not installed or available on this system.")

    engine = SMTVerificationEngine(threads=4)

    # 1. Test SAT: find x such that (x > 10) & (x < 20) & (x == 15)
    def sat_builder(ctx, smt):
        x = smt.BitVec("x", 32, ctx=ctx)
        return [(x > 10) & (x < 20) & (x == 15)]

    res_sat = engine.check_satisfiability(sat_builder)
    assert res_sat.is_sat is True

    # 2. Test UNSAT: prove x * 9 == (x << 3) + x for all 32-bit integers
    res_equiv = engine.prove_equivalence(
        "x",
        32,
        orig_fn=lambda x: x * 9,
        opt_fn=lambda x: (x << 3) + x,
    )
    assert res_equiv.is_unsat is True


def test_verify_integer_bounds_live():
    """L1 Contract: verify_integer_bounds detects reachable vs unreachable states."""
    if not is_smt_available():
        pytest.skip("Local CDCL SMT solver is not installed or available on this system.")

    engine = SMTVerificationEngine(threads=4)

    # 1. Reachable condition (SAT): within [10, 50], can x == 25? YES -> SAT
    res_reachable = engine.verify_integer_bounds(
        "x", 32, 10, 50, crash_condition_fn=lambda x: x == 25
    )
    assert res_reachable.is_sat is True

    # 2. Unreachable condition (UNSAT): within [10, 50], can x == 99? NO -> UNSAT (proven safe)
    res_unreachable = engine.verify_integer_bounds(
        "x", 32, 10, 50, crash_condition_fn=lambda x: x == 99
    )
    assert res_unreachable.is_unsat is True
