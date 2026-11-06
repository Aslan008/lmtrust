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


def get_smt_module():
    """Try to import the CDCL SMT module, dynamically adding candidate paths if needed."""
    # 1. Check candidate paths first to prioritize local CDCL solver over any unrelated pip 'smt'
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

    # 2. Check if already loaded valid smt
    if "smt" in sys.modules and _is_valid_cdcl_smt(sys.modules["smt"]):
        return sys.modules["smt"]

    # 3. Standard global import fallback
    try:
        import smt
        if _is_valid_cdcl_smt(smt):
            return smt
    except ImportError:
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
            ctx = smt.SMTContext()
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
        if lower_bound > upper_bound:
            raise ValueError(f"lower_bound ({lower_bound}) must be <= upper_bound ({upper_bound})")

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
