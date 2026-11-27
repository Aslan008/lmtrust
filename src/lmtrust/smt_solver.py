"""smt_solver.py — Neuro-Symbolic Verification Engine powered by CDCL SMT Solver.

Bridges LLM semantic extraction with high-performance Physics-CDCL SMT solving
for 100% mathematical proof of invariants, unreachable code (UNSAT), and exact
counter-example generation (SAT).
"""

from __future__ import annotations

import os
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# ─── Solver Discovery & Import ────────────────────────────────────────────────


# A single context shared by every query in the process.
#
# Creating one context per query made z3's native deallocator run mid-session,
# and Z3_del_context faults on Windows ("access violation reading 0x1"). The
# first attempt kept a bounded ring of 32 recent contexts alive, which only
# delayed the fault — 19 spurious failures in test_z3_backend.py happened again
# in a later full run. Reusing one context removes the churn at the source; z3
# documents Context as expensive and meant to be reused.
_SHARED_CONTEXT: Any = None
_SHARED_CONTEXT_MODULE: Any = None


def _shared_context(smt: Any) -> Any:
    """Return the process-wide SMT context, creating it once.

    Bound to the module that created it: if the backend is reloaded or replaced
    (tests swap it), a context from the old module would be invalid.
    """
    global _SHARED_CONTEXT, _SHARED_CONTEXT_MODULE
    if _SHARED_CONTEXT is None or _SHARED_CONTEXT_MODULE is not smt:
        _SHARED_CONTEXT = smt.SMTContext()
        _SHARED_CONTEXT_MODULE = smt
    return _SHARED_CONTEXT


def _is_valid_cdcl_smt(mod: Any) -> bool:
    """Verify that the module exposes the expected CDCL SMT solver API."""
    return mod is not None and hasattr(mod, "SMTContext") and hasattr(mod, "Solver")


def _get_smt_paths() -> list[Path]:
    """Return candidate directories that may contain the optional `smt` solver.

    Only ``LMTRUST_SMT_PATH`` is honoured — one or more directories separated by
    ``os.pathsep``. No machine-specific location is baked into the source: a
    developer's local checkout must not be the reason `prove` works. Without the
    variable the solver is expected to be importable normally (installed package
    or on ``PYTHONPATH``); otherwise `prove` degrades to an honest ``UNKNOWN``.
    """
    raw = os.environ.get("LMTRUST_SMT_PATH", "")
    seen: set[str] = set()
    result: list[Path] = []

    for chunk in raw.split(os.pathsep):
        chunk = chunk.strip().strip('"').strip("'")
        if not chunk:
            continue
        candidate = Path(chunk).expanduser()
        if not candidate.is_dir():
            continue
        resolved = str(candidate.resolve())
        if resolved not in seen:
            seen.add(resolved)
            result.append(candidate)
    return result


def _load_z3_backend():
    """Return the bundled Z3 backend if `z3-solver` is installed, else None."""
    try:
        from lmtrust.backends import z3_backend
    except ImportError:  # pragma: no cover - only if the package is damaged
        return None
    return z3_backend if getattr(z3_backend, "AVAILABLE", False) else None


def get_smt_module():
    """Return a solver module exposing the `smt` API.

    Preference order:
      1. Z3 (`pip install lmtrust[prove]`) — a maintained solver with defined
         semantics, verified by `self_test()` before any proof is reported.
      2. A custom CDCL engine pointed at by ``LMTRUST_SMT_PATH``.
      3. A plain ``import smt`` (installed or on ``PYTHONPATH``).
    """
    # 1. Built-in Z3 backend.
    z3_backend = _load_z3_backend()
    if z3_backend is not None:
        return z3_backend

    # 2. Directories the user pointed at explicitly.
    for candidate in _get_smt_paths():
        str_path = str(candidate)
        if str_path not in sys.path:
            sys.path.insert(0, str_path)
        # Purge any conflicting non-CDCL smt module from sys.modules
        if "smt" in sys.modules and not _is_valid_cdcl_smt(sys.modules["smt"]):
            del sys.modules["smt"]
        try:
            import smt
            if _is_valid_cdcl_smt(smt):
                return smt
        except ImportError:
            continue

    # 3. Check if already loaded valid smt
    if "smt" in sys.modules and _is_valid_cdcl_smt(sys.modules["smt"]):
        return sys.modules["smt"]

    # 4. Standard global import fallback
    try:
        import smt
        if _is_valid_cdcl_smt(smt):
            return smt
    except ImportError:
        # Last-resort probe: no z3-compatible module is installed.
        pass

    return None


def is_smt_available() -> bool:
    """Check if the CDCL SMT solver is available in the environment."""
    return get_smt_module() is not None


# ─── Data Structures ───────────────────────────────────────────────────────────


@dataclass
class SMTResult:
    """Result of an SMT / CDCL satisfiability check."""

    status: str             # "SAT", "UNSAT", "UNKNOWN"
    model: dict[str, Any] = field(default_factory=dict)
    conflicts: int = 0
    time_seconds: float = 0.0
    error: str = ""

    @property
    def is_sat(self) -> bool:
        return self.status == "SAT"

    @property
    def is_unsat(self) -> bool:
        return self.status == "UNSAT"

    def summary(self) -> str:
        if self.is_sat:
            vars_str = ", ".join(f"{k}={v}" for k, v in self.model.items())
            return f"SAT (Counterexample found in {self.time_seconds*1000:.2f}ms: {vars_str})"
        elif self.is_unsat:
            return f"UNSAT (Mathematically Proven in {self.time_seconds*1000:.2f}ms)"
        return f"UNKNOWN: {self.error or 'Timeout/Undecided'}"


# ─── SMT Verification Engine ───────────────────────────────────────────────────


class SMTVerificationEngine:
    """Executes formal verification checks using the CDCL SMT solver."""

    def __init__(self, threads: int = 8):
        if threads <= 0:
            raise ValueError(f"threads must be a positive integer, got {threads}")
        self.threads = threads
        self.smt = get_smt_module()

    @property
    def available(self) -> bool:
        return self.smt is not None

    def check_satisfiability(
        self,
        build_fn: Callable[[Any, Any], list[Any]],
    ) -> SMTResult:
        """Run SMT solver on constraints built via callback.

        Args:
            build_fn: Function taking `(ctx, smt)` and returning list of assertions.
        """
        if not self.available:
            return SMTResult(
                status="UNKNOWN",
                error="CDCL SMT Solver module is not available on this system.",
            )

        smt = self.smt

        try:
            # One context per process, created once. z3 contexts are expensive,
            # and creating one per query made the native deallocator run during
            # the session — Z3_del_context faults on Windows ("access violation
            # reading 0x1"), which took down every following test in the module
            # (19 spurious failures across two separate runs). Reusing a single
            # context removes the churn instead of hiding it.
            ctx = _shared_context(smt)
            solver = smt.Solver(ctx=ctx, threads=self.threads)

            assertions = build_fn(ctx, smt)
            if assertions is None:
                assertions = []
            elif not isinstance(assertions, (list, tuple, set)):
                assertions = [assertions]

            for a in assertions:
                solver.add(a)

            t0 = time.perf_counter()
            res = solver.check()
            elapsed = time.perf_counter() - t0

            status_str = res.status if hasattr(res, "status") else str(res)
            model_dict: dict[str, Any] = {}

            if status_str == "SAT":
                m = solver.model()
                # If model extraction is supported
                if hasattr(m, "assignments"):
                    for k, v in m.assignments.items():
                        model_dict[str(k)] = v
                elif hasattr(m, "__getitem__"):
                    # Extract variables defined in context if accessible
                    for var_name, var_node in getattr(ctx, "vars", {}).items():
                        try:
                            val = m[var_node]
                            if val is not None:
                                model_dict[var_name] = val
                        except Exception:
                            # A variable the model does not assign is simply left
                            # out of the answer rather than failing the query.
                            pass

            return SMTResult(
                status=status_str,
                model=model_dict,
                conflicts=getattr(res, "conflicts", 0),
                time_seconds=elapsed,
            )
        except Exception as exc:
            return SMTResult(status="UNKNOWN", error=str(exc))

    def verify_integer_bounds(
        self,
        var_name: str,
        bits: int,
        lower_bound: int,
        upper_bound: int,
        crash_condition_fn: Callable[[Any], Any],
    ) -> SMTResult:
        """Formally check if a variable within [lower_bound, upper_bound] can trigger a crash."""
        if not var_name or not isinstance(var_name, str):
            raise ValueError("var_name must be a non-empty string")
        if bits <= 0:
            raise ValueError(f"bits must be a positive integer, got {bits}")

        # Type checks come first: comparing a str bound to an int raises
        # TypeError, which would escape as a crash instead of a clear message.
        if not isinstance(lower_bound, int) or isinstance(lower_bound, bool):
            raise ValueError(f"lower_bound must be an integer, got {lower_bound!r}")
        if not isinstance(upper_bound, int) or isinstance(upper_bound, bool):
            raise ValueError(f"upper_bound must be an integer, got {upper_bound!r}")
        if lower_bound > upper_bound:
            raise ValueError(f"lower_bound ({lower_bound}) must be <= upper_bound ({upper_bound})")

        # Bit-vectors are unsigned, so a bound that does not fit the width is not
        # a smaller problem — it silently changes the question. With
        # upper_bound > 2**bits - 1 the constraint would be about a truncated
        # range, and with a negative lower bound it would be about the empty set,
        # making every query vacuously UNSAT. Refusing is the only honest answer.
        if lower_bound < 0:
            raise ValueError(
                f"lower_bound ({lower_bound}) is negative, but bit-vectors are "
                f"unsigned: the range would be empty and any query vacuous"
            )
        max_unsigned = (1 << bits) - 1
        if upper_bound > max_unsigned:
            raise ValueError(
                f"upper_bound ({upper_bound}) does not fit in {bits} bits "
                f"(max unsigned value is {max_unsigned}); the proof would be about a "
                f"truncated range, not the range you stated"
            )

        def build(ctx, smt):
            v = smt.BitVec(var_name, bits, ctx=ctx)
            bounds = (v >= lower_bound) & (v <= upper_bound)
            crash_cond = crash_condition_fn(v)
            return [bounds, crash_cond]

        return self.check_satisfiability(build)

    def prove_equivalence(
        self,
        var_name: str | list[str] | tuple[str, ...],
        bits: int | list[int] = 32,
        orig_fn: Callable[..., Any] | None = None,
        opt_fn: Callable[..., Any] | None = None,
    ) -> SMTResult:
        """Formally prove whether `orig_fn(*vars) == opt_fn(*vars)` for ALL 2^bits states."""
        if orig_fn is None or opt_fn is None:
            raise ValueError("orig_fn and opt_fn must be provided")

        if isinstance(var_name, str):
            if not var_name:
                raise ValueError("var_name must be a non-empty string")
            var_names = [var_name]
        elif isinstance(var_name, (list, tuple)):
            if not var_name or any(not v or not isinstance(v, str) for v in var_name):
                raise ValueError("var_name must contain non-empty strings")
            if len(set(var_name)) != len(var_name):
                raise ValueError(
                    f"var_name contains duplicate variable names: {list(var_name)}. "
                    f"Variable names in prove_equivalence must be distinct; duplicate names "
                    f"force arguments to be identical and falsely constrain the equivalence check."
                )
            var_names = list(var_name)
        else:
            raise ValueError("var_name must be a non-empty string or sequence of strings")

        if isinstance(bits, int):
            if bits <= 0:
                raise ValueError(f"bits must be a positive integer, got {bits}")
            bit_widths = [bits] * len(var_names)
        elif isinstance(bits, (list, tuple)):
            if len(bits) != len(var_names) or any(b <= 0 for b in bits):
                raise ValueError("bits sequence length must match var_names and be positive")
            bit_widths = list(bits)
        else:
            raise ValueError("bits must be a positive integer or sequence of positive integers")

        def build(ctx, smt):
            vars_list = [
                smt.BitVec(name, bw, ctx=ctx)
                for name, bw in zip(var_names, bit_widths, strict=True)
            ]
            diff = orig_fn(*vars_list) != opt_fn(*vars_list)
            return [diff]

        return self.check_satisfiability(build)


# ─── Backend self-test ─────────────────────────────────────────────────────────


def self_test(engine: SMTVerificationEngine) -> list[str]:
    """Check a backend against known-answer queries.

    Returns a list of human-readable failures; an empty list means the backend
    may be trusted to report proofs.

    The first two canaries exist for one specific trap: if a backend compares
    bit-vector terms as *signed*, then ``0 <= v <= 2**bits - 1`` is an empty
    range. Every query built on such bounds is vacuously UNSAT, and the engine
    would report "mathematically proven" for statements it never proved. A
    verifier that fabricates proofs is worse than no verifier, so `prove` runs
    this before printing any result.
    """
    failures: list[str] = []

    def _unsigned_range(ctx, smt):
        v = smt.BitVec("canary_range", 8, ctx=ctx)
        return [(v >= 0) & (v <= 255)]

    sat = engine.check_satisfiability(_unsigned_range)
    if not sat.is_sat:
        failures.append(
            f"the unsigned range [0, 255] over 8 bits must be SAT, "
            f"backend answered {sat.status} (signed comparison semantics?)"
        )

    def _above_200(ctx, smt):
        v = smt.BitVec("canary_above", 8, ctx=ctx)
        return [v > 200]

    above = engine.check_satisfiability(_above_200)
    if not above.is_sat:
        failures.append(
            f"v > 200 over 8 bits must be SAT, backend answered {above.status}"
        )
    else:
        value = above.model.get("canary_above")
        if isinstance(value, int) and not value > 200:
            failures.append(
                f"v > 200 produced the model value {value}, which does not satisfy it"
            )

    def _negated_shift(ctx, smt):
        x = smt.BitVec("canary_shift", 32, ctx=ctx)
        return [(x * 8) != (x << 3)]

    shift = engine.check_satisfiability(_negated_shift)
    if not shift.is_unsat:
        failures.append(
            f"x * 8 != x << 3 must be UNSAT, backend answered {shift.status}"
        )

    def _negative(ctx, smt):
        v = smt.BitVec("canary_negative", 8, ctx=ctx)
        return [v < 0]

    negative = engine.check_satisfiability(_negative)
    if not negative.is_unsat:
        failures.append(
            f"v < 0 over unsigned 8 bits must be UNSAT, backend answered {negative.status}"
        )

    # The guard against proving a truncated range must itself be enforced.
    try:
        engine.verify_integer_bounds("canary_width", 8, 0, 1 << 16, lambda v: v > 5)
    except ValueError:
        # The guard firing IS the expected result of this self-test.
        pass
    else:
        failures.append(
            "bounds wider than the bit-width were accepted; the proof would be "
            "about a truncated range"
        )

    return failures
