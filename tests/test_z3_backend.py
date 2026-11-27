"""test_z3_backend.py — the default `prove` backend.

The load-bearing test here is ``test_self_test_detects_signed_backend``: a
backend that compares bit-vectors as *signed* makes ``0 <= v <= 2**bits - 1`` an
empty range, so every query built on it is vacuously UNSAT and the tool would
report proofs it never performed. The canaries must catch that, and the CLI must
refuse to print results when they do.
"""

from __future__ import annotations

import types

import pytest

from lmtrust import smt_solver
from lmtrust.smt_solver import SMTVerificationEngine, self_test

z3 = pytest.importorskip("z3", reason="z3-solver is the optional [prove] extra")

from lmtrust.backends import z3_backend  # noqa: E402  (after importorskip)

# ── The bundled backend ─────────────────────────────────────────────────────


def test_backend_reports_available():
    assert z3_backend.AVAILABLE is True


def test_get_smt_module_prefers_z3(monkeypatch):
    monkeypatch.delenv("LMTRUST_SMT_PATH", raising=False)
    assert smt_solver.get_smt_module() is z3_backend


def test_engine_is_available():
    assert SMTVerificationEngine().available is True


def test_comparisons_are_unsigned():
    """The same query answers differently with raw Z3 — that is the whole point.

    Under unsigned semantics 100 > 200 is false, so the query is UNSAT.
    Raw Z3 compares signed, where 200 reads as -56, so 100 > 200 holds.
    """
    ctx = z3_backend.SMTContext()
    solver = z3_backend.Solver(ctx=ctx)
    ours = z3_backend.BitVec("ours", 8, ctx=ctx)
    solver.add(ours == 100)
    solver.add(ours > 200)
    assert solver.check().status == "UNSAT"

    raw_solver = z3.Solver()
    raw = z3.BitVec("raw", 8)
    raw_solver.add(raw == 100)
    raw_solver.add(raw > 200)
    assert raw_solver.check() == z3.sat


def test_unsigned_full_range_is_satisfiable():
    engine = SMTVerificationEngine()

    def build(ctx, smt):
        v = smt.BitVec("r", 8, ctx=ctx)
        return [(v >= 0) & (v <= 255)]

    assert engine.check_satisfiability(build).is_sat is True


def test_right_shift_is_logical_not_arithmetic():
    """`>>` on a signed ref would sign-extend; unsigned semantics must not."""
    engine = SMTVerificationEngine()

    def build(ctx, smt):
        v = smt.BitVec("s", 8, ctx=ctx)
        return [v == 128, (v >> 4) == 8]

    result = engine.check_satisfiability(build)
    assert result.is_sat is True


def test_reverse_arithmetic_and_bitwise_operators():
    """Integer on left-hand side must evaluate to UnsignedBitVec terms, not TypeError."""
    ctx = z3_backend.SMTContext()
    x = z3_backend.BitVec("x", 32, ctx=ctx)

    term_div = 100 // x
    term_mod = 100 % x
    term_and = 0xFF & x
    term_or = 0x01 | x
    term_xor = 0xAA ^ x
    term_lshift = 1 << x
    term_rshift = 100 >> x

    assert isinstance(term_div, z3_backend.UnsignedBitVec)
    assert isinstance(term_mod, z3_backend.UnsignedBitVec)
    assert isinstance(term_and, z3_backend.UnsignedBitVec)
    assert isinstance(term_or, z3_backend.UnsignedBitVec)
    assert isinstance(term_xor, z3_backend.UnsignedBitVec)
    assert isinstance(term_lshift, z3_backend.UnsignedBitVec)
    assert isinstance(term_rshift, z3_backend.UnsignedBitVec)


def test_self_test_passes_for_the_bundled_backend():
    assert self_test(SMTVerificationEngine()) == []


def test_verify_integer_bounds_proves_a_negative_is_impossible():
    result = SMTVerificationEngine().verify_integer_bounds(
        "damage", 32, 0, 1000, lambda d: d < 0
    )
    assert result.is_unsat is True


def test_verify_integer_bounds_finds_a_real_counterexample():
    result = SMTVerificationEngine().verify_integer_bounds(
        "damage", 32, 0, 1000, lambda d: d > 500
    )
    assert result.is_sat is True
    assert result.model["damage"] > 500


# ── Bounds must fit the bit-width, or the proof is about a different question ──


def test_upper_bound_wider_than_the_width_is_rejected():
    """1000 does not fit in 8 bits; proving over a truncated range is worthless."""
    with pytest.raises(ValueError, match="does not fit in 8 bits"):
        SMTVerificationEngine().verify_integer_bounds(
            "x", 8, 0, 1000, lambda v: v > 5
        )


def test_negative_lower_bound_is_rejected():
    """Bit-vectors are unsigned: a negative bound makes the range empty."""
    with pytest.raises(ValueError, match="negative"):
        SMTVerificationEngine().verify_integer_bounds(
            "x", 32, -10, 100, lambda v: v > 5
        )


def test_full_unsigned_range_is_accepted():
    """The widest legal 8-bit range must go through and be provable.

    The crash condition only uses constants that also fit in 8 bits: a larger
    literal would itself be truncated to the width before the comparison.
    """
    engine = SMTVerificationEngine()
    result = engine.verify_integer_bounds("hp", 8, 0, 255, lambda v: v > 255)
    assert result.is_unsat is True


@pytest.mark.parametrize("bad", [1000.5, "1000"])
def test_non_integer_bounds_are_rejected(bad):
    with pytest.raises(ValueError):
        SMTVerificationEngine().verify_integer_bounds(
            "x", 32, 0, bad, lambda v: v > 5
        )


def test_self_test_catches_a_backend_that_ignores_the_width_guard():
    """The canary must fail if the guard is ever removed."""
    engine = SMTVerificationEngine()

    class _Permissive:
        """Pretends to verify, but accepts bounds that do not fit."""

        def __init__(self, real):
            self._real = real
            self.available = real.available

        def check_satisfiability(self, build_fn):
            return self._real.check_satisfiability(build_fn)

        def verify_integer_bounds(self, *args, **kwargs):
            return None

    failures = self_test(_Permissive(engine))
    assert any("truncated range" in failure for failure in failures)


def test_prove_equivalence_of_shift_and_multiply():
    result = SMTVerificationEngine().prove_equivalence(
        "x", 32, orig_fn=lambda x: x * 8, opt_fn=lambda x: x << 3
    )
    assert result.is_unsat is True


def test_prove_equivalence_detects_a_real_difference():
    result = SMTVerificationEngine().prove_equivalence(
        "x", 8, orig_fn=lambda x: x * 2, opt_fn=lambda x: x << 2
    )
    assert result.is_sat is True


# ── The guard: a signed backend must be rejected ────────────────────────────


class _SignedContext:
    def __init__(self) -> None:
        self.vars: dict = {}


class _SignedSolver:
    """Mimics the `smt` API but leaves Z3's signed operators in place."""

    def __init__(self, ctx: _SignedContext | None = None, threads: int = 8) -> None:
        self.ctx = ctx or _SignedContext()
        self._solver = z3.Solver()

    def add(self, assertion) -> None:
        self._solver.add(assertion)

    def check(self):
        outcome = self._solver.check()
        status = {z3.sat: "SAT", z3.unsat: "UNSAT"}.get(outcome, "UNKNOWN")
        return types.SimpleNamespace(status=status, conflicts=0)

    def model(self):
        model = self._solver.model()
        return types.SimpleNamespace(
            assignments={
                name: model.eval(ref, model_completion=True).as_long()
                for name, ref in self.ctx.vars.items()
            }
        )


def _signed_module():
    def bitvec(name: str, bits: int, ctx: _SignedContext | None = None):
        ref = z3.BitVec(name, bits)
        if ctx is not None:
            ctx.vars[name] = ref
        return ref

    return types.SimpleNamespace(
        SMTContext=_SignedContext,
        Solver=_SignedSolver,
        BitVec=bitvec,
    )


def test_self_test_detects_signed_backend(monkeypatch):
    monkeypatch.setattr(smt_solver, "get_smt_module", _signed_module)
    engine = SMTVerificationEngine()

    failures = self_test(engine)

    assert failures, "a signed backend must not pass the self-test"
    assert any("signed" in failure for failure in failures)


def test_cli_refuses_to_report_proofs_when_self_test_fails(monkeypatch, tmp_path):
    from click.testing import CliRunner

    import lmtrust.cli as cli_mod

    monkeypatch.setattr(cli_mod, "is_smt_available", lambda: True)
    monkeypatch.setattr(cli_mod, "self_test", lambda engine: ["synthetic failure"])

    spec = tmp_path / "spec_x.py"
    spec.write_text("def prove_x(engine, bits):\n    return None\n", encoding="utf-8")

    result = CliRunner().invoke(cli_mod.cli, ["prove", str(tmp_path), "--trust-specs"])

    assert result.exit_code == 2
    assert "refusing to report any proof" in result.output
    assert "synthetic failure" in result.output
