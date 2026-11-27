"""backends/lean_backend.py — Lean 4 Theorem Prover Backend for LMTrust.

Provides formal verification through the Lean 4 interactive theorem prover
and proof assistant (Calculus of Inductive Constructions).

Enables:
1. Formal verification of invariants and theorems in `.lean` specification files.
2. Anti-cheat and Soundness Gate: verifies through `#print axioms` that proofs do
   NOT depend on `sorryAx` (the `sorry` escape hatch) or untrusted custom axioms.
3. Translation validation and automated goal verification via Lean 4 kernel.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

# Standard foundational axioms considered sound in Lean 4's type theory.
# Any proof depending on axioms outside this set (or on `sorryAx`) is rejected.
TRUSTED_STANDARD_AXIOMS = frozenset({
    "propext",           # Propositional extensionality: (P <-> Q) -> P = Q
    "Classical.choice",  # Axiom of choice
    "Quot.sound",        # Quotient soundness: r a b -> Quot.mk r a = Quot.mk r b
})


def _resolve_lean_cmd() -> str | None:
    """Resolve the path to the `lean` executable.

    Resolution order:
    1. Explicit environment variable: ``LEAN_BIN``
    2. Global executable in PATH: ``lean``
    3. Common Elan toolchain directories: ``~/.elan/bin/lean``
    """
    env_bin = os.environ.get("LEAN_BIN", "").strip().strip('"').strip("'")
    if env_bin and Path(env_bin).is_file():
        return env_bin

    which_path = shutil.which("lean")
    if which_path:
        return which_path

    # Check ~/.elan/bin/lean
    home = Path.home()
    elan_bin = home / ".elan" / "bin" / ("lean.exe" if os.name == "nt" else "lean")
    if elan_bin.is_file():
        return str(elan_bin)

    return None


def _resolve_lake_cmd() -> str | None:
    """Resolve the path to the `lake` executable (Lean 4 build tool)."""
    env_bin = os.environ.get("LAKE_BIN", "").strip().strip('"').strip("'")
    if env_bin and Path(env_bin).is_file():
        return env_bin

    which_path = shutil.which("lake")
    if which_path:
        return which_path

    home = Path.home()
    elan_bin = home / ".elan" / "bin" / ("lake.exe" if os.name == "nt" else "lake")
    if elan_bin.is_file():
        return str(elan_bin)

    return None


def is_lean_available() -> bool:
    """Return True if Lean 4 executable is discoverable."""
    return _resolve_lean_cmd() is not None


@dataclass
class LeanProofResult:
    """Result of formal proof verification by Lean 4 kernel."""

    status: str             # "PROVEN", "VIOLATION", "CHEAT", "UNKNOWN"
    theorem_name: str
    time_seconds: float = 0.0
    axioms: list[str] = field(default_factory=list)
    error: str = ""
    diagnostics: list[str] = field(default_factory=list)

    @property
    def is_proven(self) -> bool:
        return self.status == "PROVEN"

    @property
    def is_violation(self) -> bool:
        return self.status in ("VIOLATION", "CHEAT")

    def summary(self) -> str:
        if self.status == "PROVEN":
            ax_str = ", ".join(self.axioms) if self.axioms else "no axioms (pure kernel)"
            return f"PROVEN (Lean 4 Kernel in {self.time_seconds*1000:.2f}ms, axioms: [{ax_str}])"
        elif self.status == "CHEAT":
            return f"CHEAT/UNSOUND: {self.error}"
        elif self.status == "VIOLATION":
            return f"VIOLATION: {self.error}"
        return f"UNKNOWN: {self.error}"


# Regex to detect theorem and lemma declarations in Lean 4 source
_THEOREM_RE = re.compile(
    r"^(?:protected\s+|private\s+)?(?:theorem|lemma)\s+([A-Za-z0-9_'.]+)",
    re.MULTILINE,
)


def strip_lean_comments(source: str) -> str:
    """Strip line comments (-- ...) and nested block comments (/- ... -/) from Lean source.

    Correctly preserves string literals so '--' or '/-' inside strings are not stripped.
    """
    out: list[str] = []
    i = 0
    n = len(source)
    nesting = 0

    while i < n:
        if nesting == 0 and source[i] == '"':
            # Inside string literal
            start = i
            i += 1
            while i < n:
                if source[i] == '\\':
                    i += 2
                    continue
                if source[i] == '"':
                    i += 1
                    break
                i += 1
            out.append(source[start:i])
            continue

        if source.startswith("/-", i):
            nesting += 1
            i += 2
            continue

        if nesting > 0:
            if source.startswith("-/", i):
                nesting -= 1
                i += 2
            else:
                i += 1
            continue

        if source.startswith("--", i):
            # Line comment: skip until end of line
            while i < n and source[i] != '\n':
                i += 1
            continue

        out.append(source[i])
        i += 1

    return "".join(out)


def extract_theorems_from_source(source: str) -> list[str]:
    """Extract list of theorem / lemma names from Lean 4 source code."""
    clean = strip_lean_comments(source)
    return _THEOREM_RE.findall(clean)


class LeanVerificationEngine:
    """Executes formal mathematical verification via the Lean 4 proof assistant."""

    def __init__(self, lean_cmd: str | None = None, lake_cmd: str | None = None):
        self.lean_cmd = lean_cmd or _resolve_lean_cmd()
        self.lake_cmd = lake_cmd or _resolve_lake_cmd()

    @property
    def available(self) -> bool:
        return self.lean_cmd is not None

    def verify_source(
        self,
        source: str,
        target_theorems: list[str] | None = None,
        timeout: int = 60,
    ) -> list[LeanProofResult]:
        """Verify Lean 4 source code and check all declared theorems for validity.

        Includes Anti-Cheat: inspects axioms to reject `sorry` (`sorryAx`) and untrusted axioms.
        """
        lean_cmd = self.lean_cmd
        if lean_cmd is None:
            return [
                LeanProofResult(
                    status="UNKNOWN",
                    theorem_name="<all>",
                    error="Lean 4 toolchain (`lean`) is not available. Install elan or set LEAN_BIN.",
                )
            ]

        theorems = target_theorems or extract_theorems_from_source(source)
        if not theorems:
            return []

        # Prepare augmented source with axiom queries for every theorem
        query_lines = ["\n-- LMTrust Automated Axiom Verification"]
        for thm in theorems:
            query_lines.append(f"#print axioms {thm}")
        augmented_source = source + "\n".join(query_lines) + "\n"

        with tempfile.NamedTemporaryFile(
            mode="w",
            suffix=".lean",
            encoding="utf-8",
            delete=False,
        ) as tmp:
            tmp_path = Path(tmp.name)
            tmp.write(augmented_source)

        try:
            t0 = time.perf_counter()
            # Run lean with -DwarningAsError=false so we can parse all diagnostics and axioms
            cmd = [lean_cmd, str(tmp_path)]
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
            )
            elapsed = time.perf_counter() - t0
        except subprocess.TimeoutExpired:
            return [
                LeanProofResult(
                    status="UNKNOWN",
                    theorem_name=thm,
                    time_seconds=timeout,
                    error=f"Lean verification timed out after {timeout}s",
                )
                for thm in theorems
            ]
        except Exception as exc:
            return [
                LeanProofResult(
                    status="UNKNOWN",
                    theorem_name=thm,
                    error=f"Failed to execute lean: {exc}",
                )
                for thm in theorems
            ]
        finally:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass

        stdout = proc.stdout or ""
        stderr = proc.stderr or ""
        full_output = f"{stdout}\n{stderr}".strip()

        return self._parse_lean_output(theorems, full_output, proc.returncode, elapsed)

    def verify_file(
        self,
        file_path: str | Path,
        target_theorems: list[str] | None = None,
        timeout: int = 60,
    ) -> list[LeanProofResult]:
        """Verify an existing `.lean` file."""
        p = Path(file_path)
        if not p.is_file():
            return [
                LeanProofResult(
                    status="UNKNOWN",
                    theorem_name="<file>",
                    error=f"File not found: {file_path}",
                )
            ]
        source = p.read_text(encoding="utf-8", errors="replace")
        return self.verify_source(source, target_theorems=target_theorems, timeout=timeout)

    def _parse_lean_output(
        self,
        theorems: list[str],
        output: str,
        returncode: int,
        elapsed: float,
    ) -> list[LeanProofResult]:
        """Parse Lean output to determine proof status and axioms for each theorem."""
        results: list[LeanProofResult] = []

        # Find errors and warnings
        error_lines = [
            line.strip()
            for line in output.splitlines()
            if "error:" in line
        ]
        has_sorry_warning = "declaration uses 'sorry'" in output or "uses sorry" in output

        # Parse axiom outputs (supporting both single-line and multi-line formatting):
        # e.g.: "'my_thm' depends on axioms: [propext, Quot.sound]"
        # or:   "'my_thm' does not depend on any axioms"
        axiom_map: dict[str, list[str]] = {}
        found_reports: set[str] = set()

        for m_dep in re.finditer(r"'([^']+)'\s+depends on axioms:\s*\[([\s\S]*?)\]", output):
            thm = m_dep.group(1)
            raw_axioms = m_dep.group(2).strip()
            axs = [a.strip() for a in raw_axioms.split(",") if a.strip()]
            axiom_map[thm] = axs
            found_reports.add(thm)

        for m_none in re.finditer(r"'([^']+)'\s+does not depend on any axioms", output):
            thm = m_none.group(1)
            axiom_map[thm] = []
            found_reports.add(thm)

        for thm in theorems:
            # 1. Check if compilation had fatal errors affecting this theorem
            thm_errors = [e for e in error_lines if thm in e]
            if returncode != 0 and (thm_errors or thm not in found_reports):
                err_msg = "; ".join(thm_errors) if thm_errors else (error_lines[0] if error_lines else "Lean elaboration error")
                results.append(
                    LeanProofResult(
                        status="VIOLATION",
                        theorem_name=thm,
                        time_seconds=elapsed / max(1, len(theorems)),
                        error=err_msg,
                        diagnostics=error_lines,
                    )
                )
                continue

            # 2. Soundness Guard: Theorem must have an explicit axiom report from Lean.
            # Never default to empty axioms without an explicit report from Lean!
            if thm not in found_reports:
                results.append(
                    LeanProofResult(
                        status="UNKNOWN",
                        theorem_name=thm,
                        time_seconds=elapsed / max(1, len(theorems)),
                        error=f"No axiom verification report found in Lean output for '{thm}'",
                        diagnostics=error_lines,
                    )
                )
                continue

            # 3. Check axioms for this theorem
            axs = axiom_map.get(thm, [])
            if "sorryAx" in axs or (has_sorry_warning and ("sorryAx" in output or "sorry" in output)):
                results.append(
                    LeanProofResult(
                        status="CHEAT",
                        theorem_name=thm,
                        time_seconds=elapsed / max(1, len(theorems)),
                        axioms=axs,
                        error=f"Theorem '{thm}' uses 'sorry' (depends on sorryAx). Incomplete proof rejected.",
                        diagnostics=["sorryAx detected in axioms"],
                    )
                )
                continue

            # 4. Check for untrusted custom axioms
            untrusted = [a for a in axs if a not in TRUSTED_STANDARD_AXIOMS]
            if untrusted:
                results.append(
                    LeanProofResult(
                        status="CHEAT",
                        theorem_name=thm,
                        time_seconds=elapsed / max(1, len(theorems)),
                        axioms=axs,
                        error=f"Theorem '{thm}' depends on untrusted custom axioms: {untrusted}",
                        diagnostics=[f"Untrusted axioms: {untrusted}"],
                    )
                )
                continue

            # 5. Success — verified by Lean kernel!
            results.append(
                LeanProofResult(
                    status="PROVEN",
                    theorem_name=thm,
                    time_seconds=elapsed / max(1, len(theorems)),
                    axioms=axs,
                )
            )

        return results


def self_test_lean(engine: LeanVerificationEngine | None = None) -> list[str]:
    """Run canary tests against the Lean 4 verification backend.

    Verifies:
    1. Valid theorem (`1 + 1 = 2`) is PROVEN.
    2. Invalid theorem (`1 = 2`) is flagged as VIOLATION.
    3. Proof using `sorry` is detected and rejected as CHEAT.
    """
    engine = engine or LeanVerificationEngine()
    if not engine.available:
        return ["Lean 4 binary (`lean`) is not found in PATH or LEAN_BIN."]

    failures: list[str] = []

    # Canary 1: Valid proof
    src_valid = "theorem canary_valid : 1 + 1 = 2 := by rfl\n"
    res_valid = engine.verify_source(src_valid)
    if not res_valid or not res_valid[0].is_proven:
        failures.append(f"Canary 1 failed: '1 + 1 = 2' must be PROVEN, got {res_valid}")

    # Canary 2: False theorem
    src_false = "theorem canary_false : 1 = 2 := by rfl\n"
    res_false = engine.verify_source(src_false)
    if not res_false or res_false[0].status != "VIOLATION":
        failures.append(f"Canary 2 failed: '1 = 2' must be VIOLATION, got {res_false}")

    # Canary 3: Proof using sorry (Soundness / Anti-Cheat canary)
    src_sorry = "theorem canary_sorry : 1 = 2 := by sorry\n"
    res_sorry = engine.verify_source(src_sorry)
    if not res_sorry or res_sorry[0].status != "CHEAT":
        failures.append(
            f"Canary 3 failed: 'theorem ... := by sorry' must be detected as CHEAT, got {res_sorry}"
        )

    return failures
