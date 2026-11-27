"""xray — optional, on-demand performance profiler for LMTrust.

xray answers a different question than the rest of LMTrust: not *"is this
behaviour tested?"* but *"where does the program actually spend CPU, waiting,
and memory?"*.  It is vendored from the ``Hray/xray-proto`` prototype so the
profiler travels with LMTrust, but it is deliberately kept out of the normal
import path:

* importing :mod:`lmtrust` never imports xray or the vendored modules;
* nothing runs unless the user asks for it (``lmtrust xray`` / ``lmtrust run
  --xray``) or a *full* run decides that profiling is useful (``--full``);
* Python targets need Python 3.12+ (``sys.monitoring``) while LMTrust itself
  still supports 3.10, so the bridge looks for a compatible interpreter
  instead of breaking the base install;
* the profiler runs in a child process.  xray calls ``atexit._run_exitfuncs``
  and rewrites ``sys.argv`` while it measures, which must not leak into the
  LMTrust process.

Typical use::

    from lmtrust.xray import availability, run_xray, format_summary

    if availability("app.py"):
        result = run_xray("app.py", mode="sample", output="reports/xray/report")
        print(format_summary(result))
"""

from __future__ import annotations

import ast
import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

__all__ = [
    "CPP_EXTENSIONS",
    "MODES",
    "PYTHON_EXTENSIONS",
    "SUPPORTED_EXTENSIONS",
    "XRAY_ENTRY",
    "XrayAvailability",
    "XrayResult",
    "XrayUnavailable",
    "availability",
    "find_xray_python",
    "format_summary",
    "is_runnable_script",
    "needs_profiling",
    "run_xray",
    "xray_available",
]

VENDOR_DIR = Path(__file__).resolve().parent / "_vendor"
XRAY_ENTRY = VENDOR_DIR / "xray.py"

PYTHON_EXTENSIONS = frozenset({".py"})
CPP_EXTENSIONS = frozenset(
    {".c", ".cc", ".cpp", ".cxx", ".c++", ".h", ".hh", ".hpp", ".hxx"}
)
SUPPORTED_EXTENSIONS = PYTHON_EXTENSIONS | CPP_EXTENSIONS
MODES = ("sample", "auto", "exact")

# Words that make a blind spot "worth profiling".  D9 is LMTrust's performance
# direction; the rest catch free-text assumptions that do not carry a marker.
_PERFORMANCE_HINTS = (
    "performance",
    "perf",
    "slow",
    "latency",
    "memory",
    "alloc",
    "complexity",
    "quadratic",
    "o(n",
    "throughput",
    "timeout",
    "cache miss",
    "hot path",
    "hotspot",
    "bottleneck",
)


class XrayUnavailable(RuntimeError):
    """Raised when xray cannot run in this environment.

    The message is meant for the user, not for a traceback: it names the
    missing interpreter / compiler and the supported workaround.
    """


@dataclass(frozen=True)
class XrayAvailability:
    """Result of checking whether xray can be launched."""

    available: bool
    reason: str = ""
    python: str = ""
    python_version: tuple[int, ...] = ()

    def __bool__(self) -> bool:  # allows ``if availability(...)``
        return self.available

    def describe(self) -> str:
        if self.available:
            version = ".".join(str(p) for p in self.python_version)
            return f"xray ready (Python {version or '3.12+'} at {self.python})"
        return f"xray unavailable: {self.reason}"


@dataclass
class XrayResult:
    """Outcome of one xray profiling run."""

    ok: bool
    status: str
    mode: str
    returncode: int = 0
    json_path: Path | None = None
    html_path: Path | None = None
    report: dict[str, Any] = field(default_factory=dict)
    stdout: str = ""
    stderr: str = ""
    duration_s: float = 0.0
    error: str = ""
    command: list[str] = field(default_factory=list)

    # ── Parsed views ──────────────────────────────────────────────────────

    @property
    def meta(self) -> dict[str, Any]:
        return self.report.get("meta", {}) if self.report else {}

    @property
    def totals(self) -> dict[str, Any]:
        return self.report.get("totals", {}) if self.report else {}

    @property
    def hotspots(self) -> list[dict[str, Any]]:
        return list(self.report.get("hotspots", [])) if self.report else []

    @property
    def verdicts(self) -> dict[str, int]:
        return dict(self.totals.get("verdicts", {}))

    def summary(self) -> str:
        return format_summary(self)

    def to_report_dict(self, max_hotspots: int = 20) -> dict[str, Any]:
        """Compact, JSON-safe slice for an LMTrust report.

        The full xray report stays in its own ``.json`` artifact; embedding the
        whole thing in every LMTrust report would make the report unreadable.
        """
        meta = self.meta
        totals = self.totals
        hotspots = []
        for item in self.hotspots[:max_hotspots]:
            hotspots.append(
                {
                    "file": item.get("file", ""),
                    "line": item.get("n", item.get("line", 0)),
                    "verdict": item.get("v", item.get("verdict", "")),
                    "share": round(float(item.get("share", 0.0)), 4),
                    "cost_ms": round(float(item.get("cost_ms", 0.0)), 3),
                    "cpu_ms": round(float(item.get("cpu_ms", 0.0)), 3),
                    "wait_ms": round(float(item.get("wait_ms", 0.0)), 3),
                    "text": item.get("text", ""),
                    "reason": item.get("reason", ""),
                }
            )
        return {
            "ok": self.ok,
            "status": self.status,
            "mode": meta.get("mode", self.mode),
            "wall_s": round(float(meta.get("wall_s", self.duration_s)), 3),
            "cpu_s": round(float(totals.get("cpu_s", 0.0)), 3),
            "wait_s": round(float(totals.get("wait_s", 0.0)), 3),
            "peak_rss": int(meta.get("peak_rss", 0) or 0),
            "verdicts": self.verdicts,
            "hotspots": hotspots,
            "artifacts": {
                "html": str(self.html_path)
                if self.html_path
                else str(self.report.get("artifacts", {}).get("html", "")),
                "json": str(self.json_path)
                if self.json_path
                else str(self.report.get("artifacts", {}).get("json", "")),
            },
            "error": self.error,
        }


# ── Interpreter discovery ─────────────────────────────────────────────────────


_PYTHON_PROBE = "import sys; print('%d.%d' % sys.version_info[:2])"
_PYTHON_CACHE: tuple[list[str], tuple[int, int]] | None = None
_PYTHON_CACHE_SET = False


def _probe_python(command: Sequence[str]) -> tuple[int, int] | None:
    try:
        proc = subprocess.run(
            [*command, "-c", _PYTHON_PROBE],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    try:
        major, minor = proc.stdout.strip().split(".")[:2]
        return int(major), int(minor)
    except (TypeError, ValueError):
        return None


def find_xray_python() -> tuple[list[str], tuple[int, int]] | None:
    """Return the command prefix of a Python 3.12+ interpreter, or ``None``.

    ``LMTRUST_XRAY_PYTHON`` wins if it points at a compatible interpreter.
    Otherwise the current interpreter is used when it is new enough, and the
    usual ``python3.12`` / ``py -3.12`` launchers are probed.  The result is
    cached: probing costs a subprocess per candidate.
    """
    global _PYTHON_CACHE, _PYTHON_CACHE_SET
    if _PYTHON_CACHE_SET:
        return _PYTHON_CACHE

    candidates: list[list[str]] = []
    env = os.environ.get("LMTRUST_XRAY_PYTHON", "").strip()
    if env:
        candidates.append([env])

    if sys.version_info >= (3, 12):
        candidates.append([sys.executable])

    for name in ("python3.14", "python3.13", "python3.12", "python3", "python"):
        path = shutil.which(name)
        if path:
            candidates.append([path])

    launcher = shutil.which("py")
    if launcher:
        for tag in ("-3.14", "-3.13", "-3.12"):
            candidates.append([launcher, tag])

    seen: set[tuple[str, ...]] = set()
    for command in candidates:
        key = tuple(command)
        if key in seen:
            continue
        seen.add(key)
        version = _probe_python(command)
        if version is not None and version >= (3, 12):
            _PYTHON_CACHE = (command, version)
            _PYTHON_CACHE_SET = True
            return _PYTHON_CACHE

    _PYTHON_CACHE = None
    _PYTHON_CACHE_SET = True
    return None


def _compiler_available() -> str:
    """Return the C/C++ compiler xray will use, or an empty string."""
    for variable in ("CXX", "CC"):
        configured = os.environ.get(variable, "").strip()
        if configured:
            executable = configured.split()[0]
            if shutil.which(executable) or Path(executable).is_file():
                return configured
    for name in ("g++", "clang++", "cl", "gcc", "cc"):
        found = shutil.which(name)
        if found:
            return found
    return ""


def availability(target: str | Path | None = None) -> XrayAvailability:
    """Check whether xray can profile *target* in this environment.

    ``target=None`` only checks the interpreter and the vendored files.  A
    Python target needs Python 3.12+; a C/C++ target also needs a compiler.
    """
    if not XRAY_ENTRY.is_file():
        return XrayAvailability(
            False,
            f"vendored xray entry point is missing: {XRAY_ENTRY}",
        )

    if target is not None:
        suffix = Path(target).suffix.lower()
        if suffix not in SUPPORTED_EXTENSIONS:
            return XrayAvailability(
                False,
                f"unsupported target type {suffix or '<none>'!r}; "
                f"expected one of {', '.join(sorted(SUPPORTED_EXTENSIONS))}",
            )
        if suffix in CPP_EXTENSIONS:
            compiler = _compiler_available()
            if not compiler:
                return XrayAvailability(
                    False,
                    "no C/C++ compiler found (set CXX or install g++/clang++/cl)",
                )
            return XrayAvailability(True, python=compiler)

    found = find_xray_python()
    if found is None:
        return XrayAvailability(
            False,
            "Python 3.12+ is required for xray; set LMTRUST_XRAY_PYTHON to a "
            "compatible interpreter (LMTrust itself still runs on 3.10+)",
        )
    command, version = found
    return XrayAvailability(True, python=" ".join(command), python_version=version)


def xray_available(target: str | Path | None = None) -> bool:
    """Boolean shortcut for :func:`availability`."""
    return availability(target).available


# ── Launch policy ─────────────────────────────────────────────────────────────


_MAIN_GUARD = re.compile(r"if\s+__name__\s*==\s*[\"']__main__[\"']")
_CPP_MAIN = re.compile(r"\b(?:int|void|auto)\s+main\s*\(")


def _is_main_guard(node: ast.AST) -> bool:
    if not isinstance(node, ast.Compare):
        return False
    if len(node.ops) != 1 or not isinstance(node.ops[0], ast.Eq):
        return False
    left, right = node.left, node.comparators[0]
    values = (left, right)
    has_name = any(
        isinstance(value, ast.Name) and value.id == "__name__" for value in values
    )
    has_main = any(
        isinstance(value, ast.Constant) and value.value == "__main__"
        for value in values
    )
    return has_name and has_main


def is_runnable_script(target: str | Path) -> bool:
    """Heuristically decide whether *target* is an entry point.

    A library module (imports, classes, functions only) has nothing useful to
    profile: xray would measure just the import.  A script with a
    ``if __name__ == "__main__"`` guard, top-level executable statements, or a
    C/C++ ``main`` function does have something to measure.
    """
    path = Path(target)
    suffix = path.suffix.lower()
    if suffix in CPP_EXTENSIONS:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return False
        return bool(_CPP_MAIN.search(text))
    if suffix not in PYTHON_EXTENSIONS:
        return False

    try:
        source = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return False
    if _MAIN_GUARD.search(source):
        return True
    try:
        tree = ast.parse(source, filename=str(path))
    except SyntaxError:
        return False

    for node in tree.body:
        if isinstance(
            node,
            (
                ast.Import,
                ast.ImportFrom,
                ast.FunctionDef,
                ast.AsyncFunctionDef,
                ast.ClassDef,
                ast.Pass,
            ),
        ):
            continue
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            continue  # module docstring / bare constant
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            value = node.value
            if value is None or isinstance(
                value, (ast.Constant, ast.List, ast.Tuple, ast.Dict, ast.Set)
            ):
                continue  # module constants are not behaviour
        return True
    return False


def _texts_from_analysis(analysis: Any, blind_report: Any) -> list[str]:
    texts: list[str] = []

    def add(item: Any) -> None:
        for attribute in (
            "description",
            "violation",
            "suggested_test",
            "suggested_layer",
            "suggested_direction",
            "severity",
            "title",
            "kind",
        ):
            value = getattr(item, attribute, "")
            if isinstance(value, str) and value:
                texts.append(value)

    for assumption in getattr(analysis, "assumptions", []) or []:
        add(assumption)
    for invariant in getattr(analysis, "invariants", []) or []:
        add(invariant)
    for spot in getattr(blind_report, "blind_spots", []) or []:
        add(spot)
        assumption = getattr(spot, "assumption", None)
        if assumption is not None:
            add(assumption)
    for finding in getattr(analysis, "findings", []) or []:
        add(finding)
    return texts


def _has_performance_smell(target: Path) -> bool:
    """Cheap static hint used only by the ``--full`` auto-policy."""
    try:
        source = target.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False

    if target.suffix.lower() in CPP_EXTENSIONS:
        return bool(
            re.search(
                r"\bfor\s*\([^)]*\)\s*\{?[^}]{0,400}\bfor\s*\(",
                source,
                re.DOTALL,
            )
            or re.search(r"\b(?:std::)?endl\b", source)
            or re.search(r"\bpush_back\s*\(", source)
            or re.search(r"\bsort\s*\([^)]*\)\s*;?[^}]{0,200}\bsort\s*\(", source)
        )

    try:
        tree = ast.parse(source)
    except SyntaxError:
        return False

    for node in ast.walk(tree):
        if isinstance(node, (ast.For, ast.While, ast.AsyncFor)):
            for child in ast.walk(node):
                if child is node:
                    continue
                if isinstance(child, (ast.For, ast.While, ast.AsyncFor)):
                    return True
                if isinstance(child, ast.Call):
                    name = ""
                    if isinstance(child.func, ast.Name):
                        name = child.func.id
                    elif isinstance(child.func, ast.Attribute):
                        name = child.func.attr
                    if name in {"sort", "deepcopy", "compile", "sleep"}:
                        return True
    return False


def needs_profiling(
    target: str | Path,
    analysis: Any = None,
    blind_report: Any = None,
) -> tuple[bool, str]:
    """Auto-policy for a full run: is xray worth the child process?

    Returns ``(should_run, reason)``.  The policy is intentionally
    conservative: a library module is never profiled, and a runnable script is
    profiled only when the analysis mentions performance (LMTrust direction D9)
    or the source contains a hot-loop / allocation pattern.
    """
    path = Path(target)
    if not is_runnable_script(path):
        return False, (
            f"{path.name} is not a runnable entry point "
            "(no __main__ guard / top-level statements / main())"
        )

    lowered = " ".join(_texts_from_analysis(analysis, blind_report)).lower()
    matched = sorted({hint for hint in _PERFORMANCE_HINTS if hint in lowered})
    directions = {
        getattr(item, "suggested_direction", "")
        for item in (getattr(blind_report, "blind_spots", []) or [])
    }
    directions.update(
        getattr(item, "suggested_direction", "")
        for item in (getattr(analysis, "assumptions", []) or [])
    )
    if "D9" in directions or matched:
        detail = ", ".join(matched) if matched else "direction D9"
        return True, f"performance-related blind spots found ({detail})"

    if _has_performance_smell(path):
        return True, "source contains a hot-loop or allocation pattern"

    return False, "no performance-related blind spots found"


# ── Runner ────────────────────────────────────────────────────────────────────


def _normalise_output(output: str | Path | None) -> Path:
    if output is None:
        base = Path.cwd() / "reports" / "xray" / "xray_report"
    else:
        base = Path(output)
    if base.suffix.lower() in {".json", ".html"}:
        base = base.with_suffix("")
    return base


def _kill_process_tree(proc: subprocess.Popen) -> None:
    """Stop xray *and* the program it launched, not just the wrapper."""
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True,
                timeout=10,
            )
            return
        except (OSError, subprocess.SubprocessError):
            pass
    else:
        import signal

        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)  # type: ignore[attr-defined]
            return
        except (OSError, ProcessLookupError):
            pass
    try:
        proc.kill()
    except OSError:
        pass


def _communicate(
    command: Sequence[str],
    *,
    cwd: str | None,
    timeout: float | None,
) -> tuple[int, str, str, bool]:
    """Run a child process and return ``(returncode, stdout, stderr, timed_out)``."""
    popen_kwargs: dict[str, Any] = {
        "cwd": cwd,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
    }
    if os.name == "nt":
        popen_kwargs["creationflags"] = getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0
        )
    else:
        popen_kwargs["start_new_session"] = True

    proc = subprocess.Popen(list(command), **popen_kwargs)
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_process_tree(proc)
        try:
            stdout, stderr = proc.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            stdout, stderr = "", ""
        return -1, stdout or "", stderr or "", True
    return proc.returncode, stdout or "", stderr or "", False


def run_xray(
    target: str | Path,
    *,
    args: Sequence[str] = (),
    mode: str = "sample",
    memory: bool = False,
    output: str | Path | None = None,
    root: str | Path | None = None,
    baseline: str | Path | None = None,
    interval_ms: float | None = None,
    timeout: float | None = 600,
    binary: str | Path | None = None,
    sources: Sequence[str | Path] = (),
    cxxflags: str | None = None,
    cov_flags: str | None = None,
    coverage: bool = True,
    keep_build: bool = False,
    alloc_sample: int | None = None,
    mem_frames: int | None = None,
    extra_args: Sequence[str] = (),
    cwd: str | Path | None = None,
) -> XrayResult:
    """Profile *target* in a child process and return the parsed report.

    Options mirror ``xray.py``.  ``args`` are passed to the profiled program;
    everything else configures xray itself.  Raises :class:`XrayUnavailable`
    when no compatible interpreter / compiler exists.
    """
    mode = mode.lower()
    if mode not in MODES:
        raise ValueError(f"unknown xray mode {mode!r}; expected one of {MODES}")

    target_path = Path(target).resolve()
    if not target_path.exists():
        raise FileNotFoundError(f"xray target not found: {target}")

    is_cpp = (
        binary is not None
        or target_path.suffix.lower() in CPP_EXTENSIONS
        or target_path.is_dir()
    )
    if not XRAY_ENTRY.is_file():
        raise XrayUnavailable(f"vendored xray entry point is missing: {XRAY_ENTRY}")

    if is_cpp:
        # C/C++ mode does not use sys.monitoring, so the current interpreter
        # is enough; only a compiler and the native sampler sources are needed.
        if not _compiler_available():
            raise XrayUnavailable(
                "no C/C++ compiler found (set CXX or install g++/clang++/cl)"
            )
        python_command = [sys.executable]
    else:
        check = availability(target_path)
        if not check.available:
            raise XrayUnavailable(check.reason)
        found = find_xray_python()
        if found is None:  # guarded by availability, kept for type checkers
            raise XrayUnavailable("Python 3.12+ is required for xray")
        python_command, _version = found

    output_base = _normalise_output(output).resolve()
    output_base.parent.mkdir(parents=True, exist_ok=True)

    command = [*python_command, str(XRAY_ENTRY)]
    if mode == "auto":
        command.append("--auto")
    elif mode == "exact":
        command.append("--exact")
    if memory:
        command.append("--memory")
    if interval_ms is not None:
        command.extend(["--interval", str(interval_ms)])
    if root is not None:
        command.extend(["--root", str(Path(root).resolve())])
    if baseline is not None:
        command.extend(["--baseline", str(Path(baseline).resolve())])
    if mem_frames is not None:
        command.extend(["--mem-frames", str(mem_frames)])
    if not coverage:
        command.append("--no-coverage")
    if binary is not None:
        command.extend(["--binary", str(Path(binary).resolve())])
    for source in sources:
        command.extend(["--src", str(Path(source).resolve())])
    if cxxflags:
        command.extend(["--cxxflags", cxxflags])
    if cov_flags:
        command.extend(["--cov-flags", cov_flags])
    if keep_build:
        command.append("--keep-build")
    if alloc_sample is not None:
        command.extend(["--alloc-sample", str(alloc_sample)])
    command.extend(str(part) for part in extra_args)
    command.extend(["-o", str(output_base)])
    command.append(str(target_path))
    if args:
        command.append("--")
        command.extend(str(part) for part in args)

    started = time.monotonic()
    try:
        returncode, stdout, stderr, timed_out = _communicate(
            command,
            cwd=str(cwd) if cwd is not None else None,
            timeout=timeout,
        )
    except OSError as exc:
        return XrayResult(
            ok=False,
            status="error",
            mode=mode,
            returncode=-1,
            duration_s=time.monotonic() - started,
            error=f"could not start xray: {exc}",
            command=command,
        )

    duration = time.monotonic() - started
    if timed_out:
        return XrayResult(
            ok=False,
            status="timeout",
            mode=mode,
            returncode=returncode,
            json_path=output_base.with_suffix(".json")
            if output_base.with_suffix(".json").is_file()
            else None,
            html_path=output_base.with_suffix(".html")
            if output_base.with_suffix(".html").is_file()
            else None,
            stdout=stdout,
            stderr=stderr,
            duration_s=duration,
            error=f"xray timed out after {timeout:g} s",
            command=command,
        )
    json_path = output_base.with_suffix(".json")
    html_path = output_base.with_suffix(".html")
    report: dict[str, Any] = {}
    if json_path.is_file():
        try:
            report = json.loads(json_path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as exc:
            return XrayResult(
                ok=False,
                status="error",
                mode=mode,
                returncode=returncode,
                json_path=json_path,
                html_path=html_path if html_path.is_file() else None,
                stdout=stdout,
                stderr=stderr,
                duration_s=duration,
                error=f"xray wrote an unreadable JSON report: {exc}",
                command=command,
            )

    meta = report.get("meta", {}) if report else {}
    status = str(meta.get("status", "")) or (
        "error" if returncode else "unknown"
    )
    ok = returncode == 0 and bool(report) and status in {"ok", "sysexit"}
    error = ""
    if not ok:
        detail = str(meta.get("detail", "")).strip()
        stderr_text = stderr.strip()
        stderr_tail = stderr_text.splitlines()[-1] if stderr_text else ""
        error = detail or stderr_tail
        if not error and not report:
            error = f"xray exited with code {returncode} and wrote no JSON report"

    return XrayResult(
        ok=ok,
        status=status,
        mode=mode,
        returncode=returncode,
        json_path=json_path if json_path.is_file() else None,
        html_path=html_path if html_path.is_file() else None,
        report=report,
        stdout=stdout,
        stderr=stderr,
        duration_s=duration,
        error=error,
        command=command,
    )


# ── Presentation ──────────────────────────────────────────────────────────────


def _fmt_seconds(seconds: float) -> str:
    if seconds >= 60:
        return f"{seconds / 60:.1f} min"
    if seconds >= 1:
        return f"{seconds:.2f} s"
    return f"{seconds * 1000:.0f} ms"


def format_summary(result: XrayResult, limit: int = 10) -> str:
    """Short human-readable summary — not the full HTML report."""
    lines: list[str] = []
    meta = result.meta
    totals = result.totals

    if not result.ok and not result.report:
        lines.append(f"xray failed ({result.status}): {result.error or 'unknown error'}")
        if result.stderr:
            tail = result.stderr.strip().splitlines()[-5:]
            lines.extend(f"  {line}" for line in tail)
        return "\n".join(lines)

    wall = float(meta.get("wall_s", result.duration_s))
    cpu = float(totals.get("cpu_s", 0.0))
    wait = float(totals.get("wait_s", 0.0))
    lines.append(
        f"xray [{meta.get('mode', result.mode)}]: {_fmt_seconds(wall)} wall, "
        f"CPU {_fmt_seconds(cpu)}, waiting {_fmt_seconds(wait)}"
    )

    verdicts = result.verdicts
    if verdicts:
        lines.append(
            "  lines: "
            + ", ".join(
                f"{verdicts.get(key, 0)} {label}"
                for key, label in (
                    ("ok", "ok"),
                    ("warn", "warn"),
                    ("bad", "bad"),
                    ("unrun", "not executed"),
                )
            )
        )

    def _cost(item: dict[str, Any]) -> float:
        cost = float(item.get("cost_ms", 0.0) or 0.0)
        if not cost:
            cost = float(item.get("cpu_ms", 0.0) or 0.0) + float(
                item.get("wait_ms", 0.0) or 0.0
            )
        return cost

    hotspots = [
        item
        for item in result.hotspots
        if item.get("v", item.get("verdict")) in {"bad", "warn"} and _cost(item) > 0
    ]
    if hotspots:
        lines.append("  top hotspots:")
        for item in hotspots[:limit]:
            verdict = item.get("v", item.get("verdict", ""))
            marker = "BAD " if verdict == "bad" else "WARN"
            location = f"{item.get('file', '?')}:{item.get('n', item.get('line', '?'))}"
            share = float(item.get("share", 0.0)) * 100
            text = str(item.get("text", "")).strip()
            if len(text) > 60:
                text = text[:57] + "..."
            lines.append(
                f"    {marker} {location:<32} {share:5.1f}%  "
                f"cpu {float(item.get('cpu_ms', 0.0)):8.1f} ms  "
                f"wait {float(item.get('wait_ms', 0.0)):8.1f} ms  {text}"
            )

    if result.html_path or result.json_path:
        artifacts = []
        if result.html_path:
            artifacts.append(str(result.html_path))
        if result.json_path:
            artifacts.append(str(result.json_path))
        lines.append("  artifacts: " + " | ".join(artifacts))

    if not result.ok:
        lines.append(f"  status: {result.status}" + (f" — {result.error}" if result.error else ""))
    return "\n".join(lines)
