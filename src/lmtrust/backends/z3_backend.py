"""backends/z3_backend.py — Z3 as the default `prove` backend.

Z3 (`pip install lmtrust[prove]`) is a maintained, widely used SMT solver, so
`prove` no longer depends on a bespoke engine living in a folder on someone's
desktop.

Why this shim exists at all
---------------------------
`SMTVerificationEngine` builds constraints through ordinary Python operators
(``v >= 0``, ``x * 8``, ``x << 3``). Those operators have to mean something
precise. Z3's own ``BitVecRef`` comparison operators are **signed**, which is a
soundness trap for this API:

    >>> import z3
    >>> y = z3.BitVec("y", 8); s = z3.Solver(); s.add(y >= 0, y <= 255)
    >>> s.check()
    unsat

``y >= 0`` signed excludes 128..255, so a perfectly reasonable unsigned range
[0, 255] becomes empty. Every query built on it is then vacuously UNSAT — and
this tool would report "mathematically proven" for statements it never proved.
That is the worst possible failure for a verifier, so this module does not
expose Z3's operators: every comparison is routed through the explicit
unsigned primitives (UGT/UGE/ULT/ULE) and right shifts through LShR.

``SMTVerificationEngine`` additionally runs ``self_test()`` canaries before
reporting any proof, so a backend with different semantics fails loudly instead
of silently fabricating results.
"""

from __future__ import annotations

import threading
from typing import Any

# Z3 is not thread-safe, and every Solver here shares Z3's implicit global
# context. Two threads creating and destroying solvers while a third asserts
# crashed the interpreter with "Windows fatal exception: access violation" inside
# Z3_solver_assert, failing 2 of 702 dogfood tests intermittently. One lock around
# the native calls is the price of not corrupting memory; SMT work here is short.
_Z3_LOCK = threading.RLock()

try:
    import z3 as _z3
    AVAILABLE = True
except ImportError:  # pragma: no cover - exercised only without the extra
    _z3 = None
    AVAILABLE = False


if AVAILABLE:  # pragma: no cover - trivial alias block

    class UnsignedBitVec:
        """A bit-vector term whose comparisons are unsigned.

        Mirrors the operator surface the specs use (``+ - * // % << >> & | ^ ~``
        and comparisons) and unwraps transparently when combined with another
        term or a plain Python int.
        """

        __slots__ = ("_ref", "bits", "name")

        def __init__(self, ref: Any, name: str = "", bits: int = 0) -> None:
            self._ref = ref
            self.name = name
            self.bits = bits

        # ── helpers ──────────────────────────────────────────────────────
        def __repr__(self) -> str:
            return f"UnsignedBitVec({self.name or self._ref}, bits={self.bits})"

        def raw(self) -> Any:
            """Return the underlying Z3 expression."""
            return self._ref

        def _unwrap(self, other: Any) -> Any:
            return other._ref if isinstance(other, UnsignedBitVec) else other

        def _wrap(self, expr: Any) -> UnsignedBitVec:
            return UnsignedBitVec(expr, self.name, self.bits)

        # ── comparison: unsigned on purpose ──────────────────────────────
        def __lt__(self, other: Any) -> Any:
            return _z3.ULT(self._ref, self._unwrap(other))

        def __le__(self, other: Any) -> Any:
            return _z3.ULE(self._ref, self._unwrap(other))

        def __gt__(self, other: Any) -> Any:
            return _z3.UGT(self._ref, self._unwrap(other))

        def __ge__(self, other: Any) -> Any:
            return _z3.UGE(self._ref, self._unwrap(other))

        # Equality carries no signedness, so the native operator is correct.
        def __eq__(self, other: Any) -> Any:
            return self._ref == self._unwrap(other)

        def __ne__(self, other: Any) -> Any:
            return self._ref != self._unwrap(other)

        def __hash__(self) -> int:
            # Bit-vector terms are not value-hashable; identity is what the
            # callers need (dict keys in SMTContext.vars).
            return id(self)

        # ── arithmetic / bitwise ─────────────────────────────────────────
        def __add__(self, other: Any) -> UnsignedBitVec:
            return self._wrap(self._ref + self._unwrap(other))

        def __radd__(self, other: Any) -> UnsignedBitVec:
            return self._wrap(self._unwrap(other) + self._ref)

        def __sub__(self, other: Any) -> UnsignedBitVec:
            return self._wrap(self._ref - self._unwrap(other))

        def __rsub__(self, other: Any) -> UnsignedBitVec:
            return self._wrap(self._unwrap(other) - self._ref)

        def __mul__(self, other: Any) -> UnsignedBitVec:
            return self._wrap(self._ref * self._unwrap(other))

        def __rmul__(self, other: Any) -> UnsignedBitVec:
            return self._wrap(self._unwrap(other) * self._ref)

        def __floordiv__(self, other: Any) -> UnsignedBitVec:
            return self._wrap(_z3.UDiv(self._ref, self._unwrap(other)))

        def __rfloordiv__(self, other: Any) -> UnsignedBitVec:
            return self._wrap(_z3.UDiv(self._unwrap(other), self._ref))

        def __truediv__(self, other: Any) -> UnsignedBitVec:
            return self._wrap(_z3.UDiv(self._ref, self._unwrap(other)))

        def __rtruediv__(self, other: Any) -> UnsignedBitVec:
            return self._wrap(_z3.UDiv(self._unwrap(other), self._ref))

        def __mod__(self, other: Any) -> UnsignedBitVec:
            return self._wrap(_z3.URem(self._ref, self._unwrap(other)))

        def __rmod__(self, other: Any) -> UnsignedBitVec:
            return self._wrap(_z3.URem(self._unwrap(other), self._ref))

        def __and__(self, other: Any) -> UnsignedBitVec:
            return self._wrap(self._ref & self._unwrap(other))

        def __rand__(self, other: Any) -> UnsignedBitVec:
            return self._wrap(self._unwrap(other) & self._ref)

        def __or__(self, other: Any) -> UnsignedBitVec:
            return self._wrap(self._ref | self._unwrap(other))

        def __ror__(self, other: Any) -> UnsignedBitVec:
            return self._wrap(self._unwrap(other) | self._ref)

        def __xor__(self, other: Any) -> UnsignedBitVec:
            return self._wrap(self._ref ^ self._unwrap(other))

        def __rxor__(self, other: Any) -> UnsignedBitVec:
            return self._wrap(self._unwrap(other) ^ self._ref)

        def __invert__(self) -> UnsignedBitVec:
            return self._wrap(~self._ref)

        def __lshift__(self, other: Any) -> UnsignedBitVec:
            return self._wrap(self._ref << self._unwrap(other))

        def __rlshift__(self, other: Any) -> UnsignedBitVec:
            return self._wrap(self._unwrap(other) << self._ref)

        def __rshift__(self, other: Any) -> UnsignedBitVec:
            # Logical shift: `>>` on a Z3 BitVec is arithmetic, which would
            # sign-extend and contradict the unsigned model of this module.
            return self._wrap(_z3.LShR(self._ref, self._unwrap(other)))

        def __rrshift__(self, other: Any) -> UnsignedBitVec:
            return self._wrap(_z3.LShR(self._unwrap(other), self._ref))

        def __neg__(self) -> UnsignedBitVec:
            return self._wrap(-self._ref)

    class SMTContext:
        """Registry of the bit-vector variables created in this context."""

        def __init__(self) -> None:
            self.vars: dict[str, Any] = {}

    class _CheckResult:
        """Shape expected by SMTVerificationEngine.check_satisfiability."""

        def __init__(self, status: str) -> None:
            self.status = status
            self.conflicts = 0

    class _Model:
        def __init__(self, assignments: dict[str, int]) -> None:
            self.assignments = assignments

    class Solver:
        """Thin Z3 solver wrapper matching the engine's expectations."""

        def __init__(self, ctx: SMTContext | None = None, threads: int = 8) -> None:
            # `threads` is accepted for API compatibility; Z3 decides its own
            # internal parallelism.
            self._ctx = ctx or SMTContext()
            with _Z3_LOCK:
                self._solver = _z3.Solver()
            self._threads = threads

        def add(self, assertion: Any) -> None:
            if isinstance(assertion, UnsignedBitVec):
                assertion = assertion.raw()
            with _Z3_LOCK:
                self._solver.add(assertion)

        def check(self) -> _CheckResult:
            with _Z3_LOCK:
                outcome = self._solver.check()
            if outcome == _z3.sat:
                return _CheckResult("SAT")
            if outcome == _z3.unsat:
                return _CheckResult("UNSAT")
            return _CheckResult("UNKNOWN")

        def model(self) -> _Model:
            assignments: dict[str, Any] = {}
            with _Z3_LOCK:
                z3_model = self._solver.model()
                # Read the variables of *this* model rather than every variable ever
                # registered on the shared context. That dictionary only grows, so a
                # long-lived process evaluated stale names from earlier queries
                # against the current model (inventing values via model_completion).
                for decl in z3_model.decls():
                    value = z3_model.eval(decl(), model_completion=True)
                    try:
                        assignments[decl.name()] = value.as_long()
                    except AttributeError:  # non-integer value: keep its text form
                        assignments[decl.name()] = str(value)
            return _Model(assignments)

    def BitVec(name: str, bits: int, ctx: SMTContext | None = None) -> UnsignedBitVec:
        """Create an unsigned bit-vector variable and register it on `ctx`."""
        if not isinstance(name, str) or not name:
            raise ValueError(f"name must be a non-empty string, got {name!r}")
        if not isinstance(bits, int) or isinstance(bits, bool) or bits <= 0:
            raise ValueError(f"bits must be a positive integer, got {bits!r}")
        with _Z3_LOCK:
            ref = _z3.BitVec(name, bits)
        if ctx is not None:
            ctx.vars[name] = ref
        return UnsignedBitVec(ref, name, bits)

    __all__ = [
        "AVAILABLE",
        "BitVec",
        "SMTContext",
        "Solver",
        "UnsignedBitVec",
    ]
