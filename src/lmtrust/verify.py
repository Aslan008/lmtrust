"""verify.py — mutmut wrapper for mutation testing.

Runs mutmut via subprocess, parses the results, and returns a structured
VerifyResult with kill score.

Unit tests mock subprocess.run; the real mutmut integration test is marked
@pytest.mark.slow and requires mutmut to be installed.
"""

from __future__ import annotations

import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

# ── Data classes ─────────────────────────────────────────────────────────────


@dataclass
class VerifyResult:
    """Result of a mutmut verification run."""

    killed: int = 0
    survived: int = 0
    timeout: int = 0
    skipped: int = 0
    total: int = 0
    kill_score: float = 0.0
    survived_ids: list[str] | None = None
    raw_output: str = ""

    def __post_init__(self):
        if self.survived_ids is None:
            self.survived_ids = []
        if self.total == 0:
            self.total = self.killed + self.survived + self.timeout + self.skipped
        if self.total > 0:
            self.kill_score = self.killed / self.total
        else:
            self.kill_score = 0.0

    @property
    def rating(self) -> str:
        """Human-readable rating based on kill score."""
        if self.kill_score >= 0.8:
            return "excellent"
        elif self.kill_score >= 0.5:
            return "acceptable"
        else:
            return "weak"

    @property
    def rating_label(self) -> str:
        """Russian rating label matching SKILL.md."""
        if self.kill_score >= 0.8:
            return "Отлично — тесты сильные"
        elif self.kill_score >= 0.5:
            return "Приемлемо — проверить непойманные мутации"
        else:
            return "Слабые — усилить assertions, перезапустить"

    def to_dict(self) -> dict:
        return {
            "killed": self.killed,
            "survived": self.survived,
            "timeout": self.timeout,
            "skipped": self.skipped,
            "total": self.total,
            "kill_score": round(self.kill_score, 4),
            "kill_pct": round(self.kill_score * 100, 1),
            "rating": self.rating,
            "survived_ids": self.survived_ids,
        }


# ── Parsing ──────────────────────────────────────────────────────────────────

# Patterns for mutmut 2.x output
_RE_KILLED = re.compile(r"killed[:\s]+(\d+)", re.IGNORECASE)
_RE_SURVIVED = re.compile(r"survived[:\s]+(\d+)", re.IGNORECASE)
_RE_TIMEOUT = re.compile(r"timeout[:\s]+(\d+)", re.IGNORECASE)
_RE_SKIPPED = re.compile(r"skipped[:\s]+(\d+)", re.IGNORECASE)

# mutmut 2.x "mutmut results" lists survived mutations like:
#   "    src/mymodule.py:123"
# or shows IDs. We capture lines that look like mutation identifiers.
# Only match a colon (not a dash) so date strings like '2024-05-01' don't match.
_RE_MUTATION_ID = re.compile(r"^[.\s]*(\d+)\s*[:]\s")


def parse_mutmut_results(output: str) -> VerifyResult:
    """Parse the text output of `mutmut results`.

    Handles mutmut 2.x format:
        Killed 13 mutations
        Survived 2 mutations
        Timeout 0 mutations

    Also extracts survived mutation IDs if present.
    """
    if output is None:
        raise TypeError('output must be a string')
    killed = 0
    survived = 0
    timeout = 0
    skipped = 0
    survived_ids: list[str] = []

    for line in output.splitlines():
        m = _RE_KILLED.search(line)
        if m:
            killed = int(m.group(1))
            continue
        m = _RE_SURVIVED.search(line)
        if m:
            survived = int(m.group(1))
            continue
        m = _RE_TIMEOUT.search(line)
        if m:
            timeout = int(m.group(1))
            continue
        m = _RE_SKIPPED.search(line)
        if m:
            skipped = int(m.group(1))
            continue

    # Try to extract survived mutation IDs from lines
    for line in output.splitlines():
        m = _RE_MUTATION_ID.match(line)
        if m:
            survived_ids.append(m.group(1))

    return VerifyResult(
        killed=killed,
        survived=survived,
        timeout=timeout,
        skipped=skipped,
        survived_ids=survived_ids,
        raw_output=output,
    )


# ── Execution ────────────────────────────────────────────────────────────────


def _run_command(cmd: list[str], cwd: str | None = None) -> subprocess.CompletedProcess:
    """Run a command and return the completed process. (Seam for mocking.)"""
    try:
        return subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            cwd=cwd,
            timeout=300,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f'Command timed out after 300 seconds: {cmd}') from exc


# ── WSL helpers (Windows-only) ───────────────────────────────────────────────


def _is_windows() -> bool:
    """Return True if running on native Windows."""
    import os
    return os.name == 'nt'


def _wsl_available(runner=_run_command) -> bool:
    """Check if WSL (Windows Subsystem for Linux) is installed and working.

    Uses ``wsl --status`` to detect availability.  Returns True if the
    command exits successfully, False otherwise.
    """
    try:
        proc = runner(["wsl", "--status"])
        return proc is not None and proc.returncode == 0
    except (FileNotFoundError, RuntimeError):
        return False


def _to_wsl_path(windows_path: str, runner=_run_command) -> str:
    """Convert a Windows path to a WSL (Linux) path via ``wsl wslpath``.

    Example: ``C:\\Users\\project`` → ``/mnt/c/Users/project``
    """
    proc = runner(["wsl", "wslpath", "-a", windows_path])
    if proc is not None and proc.returncode == 0 and proc.stdout.strip():
        return proc.stdout.strip()
    # Fallback: manual conversion C:\path → /mnt/c/path
    import re
    m = re.match(r'^([A-Za-z]):[\\/](.*)', windows_path)
    if m:
        drive = m.group(1).lower()
        rest = m.group(2).replace("\\", "/")
        return f"/mnt/{drive}/{rest}"
    return windows_path


def _wsl_python_cmd() -> list[str]:
    """Return the command prefix for running Python inside WSL.

    Uses ``python3`` which is typically available in WSL distributions.
    """
    return ["wsl", "python3"]


def run_mutmut(
    module: str,
    tests_dir: str | list[str] = "",
    kill_threshold: float = 0.5,
    runner=_run_command,
    use_wsl: bool | None = None,
) -> VerifyResult:
    """Run mutmut on a module and return verification results.

    Args:
        module: Path to the module to mutate (e.g. "src/mymodule.py" or "mymodule").
        tests_dir: Directory containing the tests.
        kill_threshold: Minimum acceptable kill score (for reporting).
        runner: Callable that executes a command (injectable for tests).
        use_wsl: Override WSL routing.  ``None`` = auto-detect (default),
            ``True`` = force WSL routing, ``False`` = skip WSL routing.

    Returns:
        VerifyResult with kill score and mutation counts.

    Raises:
        FileNotFoundError: if mutmut is not installed.
        RuntimeError: if mutmut fails unexpectedly.

    On Windows, automatically routes mutmut through WSL (Windows Subsystem
    for Linux) because mutmut has fundamental issues on native Windows.
    If WSL is not available, prints a warning and returns an empty
    VerifyResult (graceful degradation).
    """
    # ── WSL routing on Windows ──────────────────────────────────────────────
    # Whether the caller chose, or we fell back because WSL is absent: an
    # auto-detected "no WSL" must reach the built-in engine, while an explicit
    # use_wsl=False keeps the old direct-mutmut behaviour.
    auto_detect = use_wsl is None
    if auto_detect:
        # Use real _run_command for WSL checks, NOT the injected runner (which
        # is mocked in tests and only expects mutmut commands).
        use_wsl = _is_windows() and _wsl_available()

    # Accept one test path or several: the native engine runs a list, the mutmut
    # paths below can only take one, so they use the first.
    requested_tests: list[str | Path] = (
        ([tests_dir] if isinstance(tests_dir, str) else [str(p) for p in tests_dir])
        if tests_dir
        else []
    )

    # An explicit test path is honoured by the built-in engine, on every platform.
    # mutmut 3.7 has no flag for it — the selection lives in the project config
    # (`pytest_add_cli_args_test_selection`) — so passing one to mutmut silently
    # measured a different suite. Choosing the engine that can honour the request
    # is the only way to keep the number honest without editing the user's config.
    if requested_tests:
        from lmtrust.mutation import run_mutations

        report = run_mutations(module, requested_tests)
        if not report.ok:
            raise RuntimeError(f"mutation testing unavailable: {report.error}")
        return VerifyResult(
            killed=report.killed,
            survived=report.survived,
            timeout=report.timeout,
            skipped=max(
                0,
                report.total
                - report.killed
                - report.survived
                - report.timeout
                - report.skipped_unparsable,
            ),
            survived_ids=[m.mutant_id for m in report.survivors],
            raw_output=report.summary(),
        )

    if use_wsl:
        # Convert Windows paths to WSL paths (uses real _run_command)
        module = _to_wsl_path(module)
        # No test path here: mutmut cannot take one, and a caller that named tests
        # is served by the built-in engine above.
        # Run mutmut via WSL's Python: wsl python3 -m mutmut run ...
        run_cmd = [
            "wsl", "python3", "-m", "mutmut", "run",
            f"--paths-to-mutate={module}",
        ]
        results_cmd = ["wsl", "python3", "-m", "mutmut", "results"]
    elif _is_windows() and not use_wsl and not auto_detect:
        # Windows, use_wsl explicitly False: the caller knows what they want,
        # so use direct mutmut commands.
        run_cmd = [
            sys.executable, "-m", "mutmut", "run",
            f"--paths-to-mutate={module}",
        ]
        results_cmd = [sys.executable, "-m", "mutmut", "results"]
    elif _is_windows():
        # mutmut 3.x refuses to start natively on Windows, and reporting an
        # empty result as a 0.0% kill score reads as "your tests are terrible"
        # rather than "nothing was measured". Use the built-in engine instead.
        from lmtrust.mutation import run_mutations

        report = run_mutations(module, requested_tests)
        if not report.ok:
            # Returning a zeroed VerifyResult here made the caller print
            # "Kill score: 0.0% (0/0)" — a fabricated number that reads as
            # "your tests catch nothing". Nothing was measured, so say that.
            raise RuntimeError(f"mutation testing unavailable: {report.error}")
        return VerifyResult(
            killed=report.killed,
            survived=report.survived,
            timeout=report.timeout,
            skipped=max(0, report.total - report.killed - report.survived - report.timeout),
            survived_ids=[m.mutant_id for m in report.survivors],
            raw_output=report.summary(),
        )
    else:
        # Non-Windows — direct commands
        run_cmd = [
            sys.executable, "-m", "mutmut", "run",
            f"--paths-to-mutate={module}",
        ]
        results_cmd = [sys.executable, "-m", "mutmut", "results"]

    # Step 1: run mutmut
    proc = runner(run_cmd)
    if proc is None:
        raise RuntimeError('runner returned None — expected a CompletedProcess-like object')
    stderr = proc.stderr
    if isinstance(stderr, bytes):
        stderr = stderr.decode('utf-8', errors='replace')
    if proc.returncode != 0 and ("no command 'run'" in stderr.lower() or 'no module named mutmut' in stderr.lower()):
        if use_wsl:
            raise FileNotFoundError(
                "mutmut is not installed inside WSL. "
                "Install with: wsl pip install mutmut"
            )
        raise FileNotFoundError(
            "mutmut is not installed. Install with: pip install mutmut"
        )

    # Step 2: get results
    proc = runner(results_cmd)
    if proc is None:
        raise RuntimeError('runner returned None — expected a CompletedProcess-like object')
    stderr = proc.stderr
    if isinstance(stderr, bytes):
        stderr = stderr.decode('utf-8', errors='replace')
    output = (proc.stdout or "") + "\n" + stderr

    result = parse_mutmut_results(output)

    # Check threshold
    if result.kill_score < kill_threshold:
        result = VerifyResult(
            killed=result.killed,
            survived=result.survived,
            timeout=result.timeout,
            skipped=result.skipped,
            survived_ids=result.survived_ids,
            raw_output=output,
        )

    return result


def format_result(result: VerifyResult) -> str:
    """Format a VerifyResult as a human-readable string."""
    lines = [
        f"Kill score: {result.kill_score * 100:.1f}% ({result.killed}/{result.total})",
        f"  Killed:   {result.killed}",
        f"  Survived: {result.survived}",
        f"  Timeout:  {result.timeout}",
        f"  Skipped:  {result.skipped}",
        f"  Rating:   {result.rating_label}",
    ]
    if result.survived_ids:
        lines.append(f"  Survived IDs: {', '.join(result.survived_ids)}")
    return "\n".join(lines)
