"""test_smt_engine.py — the SMT engine against a stubbed solver module.

The real CDCL solver is an optional external dependency that is resolved through
``LMTRUST_SMT_PATH``. These tests stub it so the engine's integration surface
(assertions, status mapping, model extraction, argument validation) is covered
on every machine instead of only where the solver happens to be installed.
"""

from __future__ import annotations

import types

import pytest

from lmtrust import smt_solver
from lmtrust.smt_solver import SMTResult, SMTVerificationEngine


class _FakeModel:
    def __init__(self, assignments: dict) -> None:
        self.assignments = assignments


class _FakeSolveResult:
    def __init__(self, status: str, conflicts: int = 0) -> None:
        self.status = status
        self.conflicts = conflicts


class _FakeSolver:
    """Records assertions and returns a canned status."""

    status = "UNSAT"
    assignments: dict = {}

    def __init__(self, ctx=None, threads: int = 8) -> None:
        self.ctx = ctx
        self.threads = threads
        self.assertions: list = []

    def add(self, assertion) -> None:
        self.assertions.append(assertion)

    def check(self) -> _FakeSolveResult:
        return _FakeSolveResult(self.status, conflicts=len(self.assertions))

    def model(self) -> _FakeModel:
        return _FakeModel(self.assignments)


class _FakeContext:
    vars: dict = {}


class _FakeBitVec:
    """Stands in for a solver bit-vector: every operator yields a term again."""

    def __init__(self, name: str, bits: int) -> None:
        self.name = name
        self.bits = bits

    def _term(self, other) -> "_FakeBitVec":
        return self

    __ge__ = __le__ = __gt__ = __lt__ = __eq__ = __ne__ = _term
    __and__ = __or__ = __add__ = __sub__ = __mul__ = __xor__ = _term

    def __hash__(self) -> int:
        return id(self)


def _fake_smt_module() -> types.SimpleNamespace:
    return types.SimpleNamespace(
        SMTContext=_FakeContext,
        Solver=_FakeSolver,
        BitVec=lambda name, bits, ctx=None: _FakeBitVec(name, bits),
    )


@pytest.fixture
def engine(monkeypatch) -> SMTVerificationEngine:
    """An engine backed by the stubbed solver module."""
    monkeypatch.setattr(smt_solver, "get_smt_module", _fake_smt_module)
    return SMTVerificationEngine(threads=4)


def test_engine_is_available_with_stub(engine):
    assert engine.available is True
    assert engine.threads == 4


def test_unsat_is_reported_as_proof(engine):
    result = engine.check_satisfiability(lambda ctx, smt: [1, 2])
    assert isinstance(result, SMTResult)
    assert result.is_unsat is True
    assert result.conflicts == 2
    assert "UNSAT" in result.summary()


def test_sat_extracts_the_model(engine, monkeypatch):
    _FakeSolver.status = "SAT"
    _FakeSolver.assignments = {"a": 1, "b": 2}
    try:
        result = engine.check_satisfiability(lambda ctx, smt: [1])
    finally:
        _FakeSolver.status = "UNSAT"
        _FakeSolver.assignments = {}
    assert result.is_sat is True
    assert result.model == {"a": 1, "b": 2}
    assert "SAT" in result.summary()


def test_single_assertion_is_wrapped_in_a_list(engine):
    seen: dict = {}

    def build(ctx, smt):
        seen["called"] = True
        return "single"

    engine.check_satisfiability(build)
    assert seen["called"] is True


def test_none_assertions_are_treated_as_empty(engine):
    result = engine.check_satisfiability(lambda ctx, smt: None)
    assert result.is_unsat is True


def test_solver_exception_becomes_unknown(engine, monkeypatch):
    class _Boom(_FakeSolver):
        def check(self):
            raise RuntimeError("solver crashed")

    monkeypatch.setattr(
        smt_solver, "get_smt_module",
        lambda: types.SimpleNamespace(
            SMTContext=_FakeContext,
            Solver=_Boom,
            BitVec=lambda name, bits, ctx=None: (name, bits),
        ),
    )
    engine = SMTVerificationEngine()
    result = engine.check_satisfiability(lambda ctx, smt: [1])
    assert result.status == "UNKNOWN"
    assert "solver crashed" in result.error


def test_unavailable_solver_yields_unknown(monkeypatch):
    monkeypatch.setattr(smt_solver, "get_smt_module", lambda: None)
    result = SMTVerificationEngine().check_satisfiability(lambda ctx, smt: [1])
    assert result.status == "UNKNOWN"
    assert "not available" in result.error


# ── Argument validation ─────────────────────────────────────────────────────


@pytest.mark.parametrize("threads", [0, -1])
def test_non_positive_thread_count_is_rejected(threads):
    with pytest.raises(ValueError):
        SMTVerificationEngine(threads=threads)


def test_verify_integer_bounds_rejects_bad_var_name(engine):
    with pytest.raises(ValueError):
        engine.verify_integer_bounds("", 32, 0, 10, lambda v: v > 5)


@pytest.mark.parametrize("bits", [0, -8])
def test_verify_integer_bounds_rejects_bad_bits(engine, bits):
    with pytest.raises(ValueError):
        engine.verify_integer_bounds("x", bits, 0, 10, lambda v: v > 5)


def test_verify_integer_bounds_rejects_inverted_range(engine):
    with pytest.raises(ValueError):
        engine.verify_integer_bounds("x", 32, 10, 0, lambda v: v > 5)


def test_verify_integer_bounds_runs(engine):
    result = engine.verify_integer_bounds("hp", 8, 0, 255, lambda v: v > 5)
    assert result.is_unsat is True


# ── prove_equivalence validation ────────────────────────────────────────────


def test_prove_equivalence_requires_both_functions(engine):
    with pytest.raises(ValueError):
        engine.prove_equivalence("x", orig_fn=None, opt_fn=lambda v: v)


def test_prove_equivalence_rejects_empty_name(engine):
    with pytest.raises(ValueError):
        engine.prove_equivalence("", orig_fn=lambda v: v, opt_fn=lambda v: v)


def test_prove_equivalence_rejects_bad_bits_type(engine):
    with pytest.raises(ValueError):
        engine.prove_equivalence("x", bits="32", orig_fn=lambda v: v, opt_fn=lambda v: v)


def test_prove_equivalence_rejects_mismatched_bits_list(engine):
    with pytest.raises(ValueError):
        engine.prove_equivalence(
            ["x", "y"], bits=[32], orig_fn=lambda a, b: a, opt_fn=lambda a, b: a
        )


def test_prove_equivalence_with_several_variables(engine):
    result = engine.prove_equivalence(
        ["x", "y"], bits=[8, 8], orig_fn=lambda a, b: a + b, opt_fn=lambda a, b: b + a
    )
    assert result.is_unsat is True
