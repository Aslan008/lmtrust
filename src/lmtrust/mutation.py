"""mutation.py — a mutation engine that runs on Windows.

`verify`, `measure --mutations` and `gate --min-mutation` all rest on mutation
testing, and all three were dead on Windows: mutmut 3.x refuses to start natively
("To run mutmut on Windows, please use the WSL"), and the fallback reported an
empty result as a 0.0% kill score — which reads as "your tests are terrible"
rather than "nothing was measured".

This module does the job itself, with no external binary:

1. Parse the module, collect single-line mutation sites (comparisons, boolean
   operators, arithmetic, constants, and a bare `return`), and emit one mutant
   per site.
2. Check the unmutated suite passes. If it does not, mutation scores are
   meaningless, so say so instead of guessing.
3. For each mutant: write it in place, run the tests, restore the original. The
   original bytes are held in memory and restored in a ``finally`` — a crash must
   never leave the user's file mutated.

A mutant is *killed* when the tests fail on it and *survived* when they pass. A
surviving mutant is a real finding: the suite accepts a program that behaves
differently.
"""

from __future__ import annotations

import ast
import os
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

from lmtrust._source import strip_bom

# Swaps that are semantically plausible and commonly caught by real test suites.
_COMPARE_SWAPS = {
    ast.Eq: ("!=", ast.NotEq),
    ast.NotEq: ("==", ast.Eq),
    ast.Lt: ("<=", ast.LtE),
    ast.LtE: ("<", ast.Lt),
    ast.Gt: (">=", ast.GtE),
    ast.GtE: (">", ast.Gt),
    ast.Is: ("is not", ast.IsNot),
    ast.IsNot: ("is", ast.Is),
    ast.In: ("not in", ast.NotIn),
    ast.NotIn: ("in", ast.In),
}

_BINOP_SWAPS = {
    ast.Add: (ast.Sub, "-"),
    ast.Sub: (ast.Add, "+"),
    ast.Mult: (ast.Div, "/"),
    ast.Div: (ast.Mult, "*"),
}


@dataclass
class Mutation:
    """One edited program: an operator or constant swapped for another."""

    index: int
    line: int
    column: int
    operator: str
    original: str
    mutated: str

    @property
    def label(self) -> str:
        return f"{self.operator}@L{self.line}"

    @property
    def mutant_id(self) -> str:
        return f"mut_{self.index}_{self.line}"

    def to_dict(self) -> dict:
        return {
            "id": self.mutant_id,
            "line": self.line,
            "operator": self.operator,
            "original": self.original,
            "mutated": self.mutated,
        }


@dataclass
class MutationReport:
    """Outcome of a mutation run."""

    module: str
    total: int = 0
    killed: int = 0
    survived: int = 0
    timeout: int = 0
    survivors: list[Mutation] = field(default_factory=list)
    ok: bool = True
    error: str = ""
    note: str = ""
    # Mutants whose spliced source did not compile. They are excluded from the
    # score instead of being counted as kills.
    skipped_unparsable: int = 0

    @property
    def kill_score(self) -> float:
        measured = self.killed + self.survived + self.timeout
        return self.killed / measured if measured else 0.0

    def summary(self) -> str:
        if not self.ok:
            return f"mutation unavailable: {self.error}"
        text = (
            f"{self.kill_score * 100:.1f}% ({self.killed}/{self.total} mutants killed, "
            f"{self.survived} survived, {self.timeout} timeout)"
        )
        if self.skipped_unparsable:
            text += f", {self.skipped_unparsable} not compilable (excluded)"
        if self.note:
            text += f" [{self.note}]"
        return text

    def to_dict(self) -> dict:
        return {
            "module": self.module,
            "total": self.total,
            "killed": self.killed,
            "survived": self.survived,
            "timeout": self.timeout,
            "kill_score": round(self.kill_score, 4),
            "survivors": [m.to_dict() for m in self.survivors],
            "ok": self.ok,
            "error": self.error,
            "note": self.note,
            "skipped_unparsable": self.skipped_unparsable,
        }


def _single_line_span(node: ast.AST) -> bool:
    lineno = getattr(node, "lineno", None)
    return (
        lineno is not None
        and getattr(node, "end_lineno", None) == lineno
        and getattr(node, "col_offset", None) is not None
        and getattr(node, "end_col_offset", None) is not None
    )


def _char_offset(line: str, byte_offset: int) -> int:
    """Turn a CPython AST column into a str index.

    ``node.col_offset`` counts **UTF-8 bytes**, not characters. Slicing a ``str``
    with it shifts every edit to the right on a line that holds non-ASCII text.
    Two symptoms, both reproduced with one Cyrillic word before the mutation:

      * ``x = "привет" + "1"``      -> the offset runs past the line, the splice is
                                      refused and the mutant is silently dropped;
      * ``x = "привет" + "1" + "尾"`` -> the wrong token is replaced, so the mutant
                                      tests something else and still compiles.

    Either way the mutation score is a lie, which is worse than a crash.

    Raises:
        ValueError: when *byte_offset* does not land on a character boundary.
    """
    if byte_offset <= 0:
        return 0
    encoded = line.encode("utf-8")
    if byte_offset > len(encoded):
        raise ValueError("column outside the line")
    return len(encoded[:byte_offset].decode("utf-8"))


def _splice(source: str, node: ast.AST, replacement: str) -> str | None:
    """Replace a single-line node's exact span with *replacement*."""
    if not _single_line_span(node):
        return None
    lines = source.splitlines(keepends=True)
    index = node.lineno - 1  # type: ignore[attr-defined]
    if index < 0 or index >= len(lines):
        return None
    line = lines[index]
    try:
        start = _char_offset(line, node.col_offset)  # type: ignore[attr-defined]
        end = _char_offset(line, node.end_col_offset)  # type: ignore[attr-defined]
    except ValueError:
        return None
    if end < start or end > len(line):
        return None
    lines[index] = line[:start] + replacement + line[end:]
    return "".join(lines)


def _text(node: ast.AST) -> str:
    try:
        return ast.unparse(node)
    except Exception:
        return ""


def generate_mutants(source: str, filename: str = "<module>") -> list[Mutation]:
    """Return every single-line mutant that can be produced from *source*.

    Offsets are relative to the original text, so applying one mutation never
    depends on another being applied first.
    """
    # A UTF-8 BOM (common on Windows) makes ast.parse fail, which silently
    # produced zero mutants and a meaningless 0.0% kill score.
    source = strip_bom(source)
    try:
        tree = ast.parse(source, filename=filename)
    except SyntaxError:
        return []

    # Docstrings are string constants, but no behaviour depends on them, so a
    # mutated docstring can never be caught by a test. Emitting them produced
    # "survivors" that were not defects: on lmtrust/polish.py, 48 of 61 reported
    # survivors were string constants, most of them docstrings.
    docstring_ids: set[int] = set()
    for holder in ast.walk(tree):
        if isinstance(
            holder, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
        ):
            body = getattr(holder, "body", [])
            if (
                body
                and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)
            ):
                docstring_ids.add(id(body[0].value))

    mutants: list[Mutation] = []
    counter = 0

    def add(node: ast.AST, operator: str, original: str, mutated: str) -> None:
        nonlocal counter
        updated = _splice(source, node, mutated)
        if updated is None or updated == source:
            return
        mutants.append(
            Mutation(
                index=counter,
                line=int(getattr(node, "lineno", 0)),
                column=int(getattr(node, "col_offset", 0)),
                operator=operator,
                original=original,
                mutated=mutated,
            )
        )
        counter += 1

    for node in ast.walk(tree):
        if isinstance(node, ast.Compare) and len(node.ops) == 1:
            compare_swap = _COMPARE_SWAPS.get(type(node.ops[0]))
            if compare_swap is None:
                continue
            new_op_text, _new_op = compare_swap
            left = _text(node.left)
            right = _text(node.comparators[0])
            if not left or not right:
                continue
            mutated = f"{left} {new_op_text} {right}"
            add(node, f"compare {type(node.ops[0]).__name__}->{new_op_text}", _text(node), mutated)

        elif isinstance(node, ast.BoolOp):
            new_value = (
                ast.Or() if isinstance(node.op, ast.And) else ast.And()
            )
            old_kind = "and" if isinstance(node.op, ast.And) else "or"
            new_kind = "or" if old_kind == "and" else "and"
            values = [_text(v) for v in node.values]
            if not all(values):
                continue
            add(
                node,
                f"bool {old_kind}->{new_kind}",
                _text(node),
                f" {new_kind} ".join(values),
            )
            _ = new_value

        elif isinstance(node, ast.BinOp):
            binop_swap = _BINOP_SWAPS.get(type(node.op))
            if binop_swap is None:
                continue
            new_node_cls, new_symbol = binop_swap
            left = _text(node.left)
            right = _text(node.right)
            if not left or not right:
                continue
            add(
                node,
                f"binop {type(node.op).__name__}->{new_node_cls.__name__}",
                _text(node),
                f"({left} {new_symbol} {right})",
            )

        elif isinstance(node, ast.Constant):
            if id(node) in docstring_ids:
                continue
            value = node.value
            if isinstance(value, bool):
                add(node, "constant bool", repr(value), repr(not value))
            elif isinstance(value, (int, float)) and not isinstance(value, bool):
                add(node, "constant number", repr(value), repr(value + 1))
            elif isinstance(value, str) and value:
                add(node, "constant string", repr(value), repr(value + "_mutated"))

        elif isinstance(node, ast.Return) and node.value is not None:
            if _single_line_span(node) and not isinstance(node.value, ast.Constant):
                add(node, "return value->None", _text(node), "return None")

    return mutants


def _clear_bytecode(module_path: Path) -> None:
    """Delete cached bytecode for *module_path*.

    Python validates a ``.pyc`` by source size and mtime in whole seconds. Two
    mutants of equal length written within the same second therefore look like
    "nothing changed", and the interpreter runs the *previous* mutant's bytecode.
    The observed effect was a mutant in an untested function being reported as
    killed because the cached module still carried an earlier mutation.
    """
    cache = module_path.parent / "__pycache__"
    if not cache.is_dir():
        return
    for pyc in cache.glob(f"{module_path.stem}.*.pyc"):
        try:
            pyc.unlink()
        except OSError:  # pragma: no cover - read-only cache
            # Best effort: an undeletable cache entry means one mutant may be
            # misread, but aborting the whole run would report nothing at all.
            pass


_BACKUP_SUFFIX = ".lmtrust.bak"


def _backup_path(module: Path) -> Path:
    """Sidecar file holding the pre-run bytes of *module*."""
    return module.with_name(module.name + _BACKUP_SUFFIX)


def repair_interrupted_runs(root: str | Path = ".", max_entries: int = 20000) -> list[Path]:
    """Restore every source left mutated by a killed run; return what was repaired.

    A sidecar still on disk means the run that wrote it never finished. Nothing
    else reads those files, so without this a hard-killed `gate --min-mutation`
    leaves the project with a corrupted module: during the review of this very
    feature a 300-second timeout doubled the blank lines of
    ``src/lmtrust/__init__.py`` and 16 tests failed against it, with the correct
    bytes sitting in the sidecar the whole time.

    The walk is bounded and skips the usual noise directories: this runs on every
    CLI invocation and must not make a large repository feel slow.
    """
    repaired: list[Path] = []
    skip = {
        ".git",
        ".venv",
        "venv",
        "node_modules",
        "__pycache__",
        ".mypy_cache",
        ".ruff_cache",
        ".pytest_cache",
    }
    seen = 0
    for dirpath, dirnames, filenames in os.walk(Path(root)):
        dirnames[:] = [name for name in dirnames if name not in skip]
        for name in filenames:
            if not name.endswith(_BACKUP_SUFFIX):
                continue
            seen += 1
            if seen > max_entries:
                return repaired
            target = Path(dirpath) / name[: -len(_BACKUP_SUFFIX)]
            if recover_stale_backup(target):
                repaired.append(target)
    return repaired


def recover_stale_backup(module: str | Path) -> bool:
    """Repair a module that a killed run left mutated. True when it repaired one.

    ``finally`` does not run when the process is killed outright, and this engine
    rewrites the user's source file for every mutant. That happened twice while
    building it: the module was left with a mutant in it. The sidecar is written
    before the first mutant and removed by the normal exit, so its presence at
    start-up means the previous run did not finish.
    """
    path = Path(module)
    if not path.name:
        # `Path('')` and `Path('.')` are directories, not modules, and asking for
        # `.with_name()` on one raises ValueError from deep inside pathlib.
        return False
    backup = _backup_path(path)
    if not backup.exists():
        return False
    try:
        path.write_bytes(backup.read_bytes())
        backup.unlink()
    except OSError:
        return False
    return True


def _run(cmd: list[str], cwd: Path, timeout: int) -> tuple[int | None, str]:
    """Run *cmd*; return (exit code or None on timeout, combined output)."""
    # PYTHONDONTWRITEBYTECODE stops the run from creating the very cache that
    # makes the next mutant invisible.
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    try:
        completed = subprocess.run(
            cmd,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            env=env,
        )
    except subprocess.TimeoutExpired:
        return None, "timeout"
    except OSError as exc:  # pragma: no cover - environment failure
        return None, str(exc)
    return completed.returncode, (completed.stdout or "") + (completed.stderr or "")


def run_mutations(
    module_path: str | Path,
    test_paths: list[str | Path],
    timeout: int = 120,
    max_mutants: int | None = None,
) -> MutationReport:
    """Mutate *module_path* in place, run *test_paths* against each mutant, restore.

    The original bytes are restored in a ``finally`` block: a crash, a timeout or
    a KeyboardInterrupt must never leave the user's source file mutated.
    """
    path = Path(module_path).resolve()
    report = MutationReport(module=str(path))
    if not path.exists():
        report.ok = False
        report.error = f"not found: {path}"
        return report

    # Heal first: if a previous run was killed, the file on disk is a mutant.
    repaired = recover_stale_backup(path)
    if repaired:
        report.note = "restored the module from a backup left by an interrupted run"
    original_bytes = path.read_bytes()
    try:
        # utf-8-sig drops a BOM if present, which is what Windows editors write.
        source = original_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        report.ok = False
        report.error = "module is not valid UTF-8"
        return report

    # Resolve against the caller's working directory. Tests then still run with
    # `cwd` set to the module's folder, so a relative "tests" used to be looked
    # up inside the package directory, pytest exited 4, and the caller was told
    # "the test suite fails on the unmutated code" — which was not true.
    tests = [str(Path(t).resolve()) for t in test_paths]
    if not tests:
        report.ok = False
        report.error = "no test paths given"
        return report

    # Run the suite from where the user runs it. Jumping to the module's own
    # directory broke every project whose tests need the repository root (conftest
    # discovery, package imports): the whole suite then failed from the wrong
    # place, and the reason was reported as "your tests fail".
    workdir = Path.cwd()
    pytest_cmd = [sys.executable, "-m", "pytest", *tests, "-q", "-x", "-p", "no:cacheprovider"]

    # Baseline: a red suite makes every mutant look killed. Clear any stale
    # bytecode first, or the baseline itself may run a previous build.
    _clear_bytecode(path)
    code, output = _run(pytest_cmd, workdir, timeout)
    if code is None:
        report.ok = False
        report.error = f"baseline test run timed out after {timeout}s"
        return report
    if "No module named pytest" in output:
        report.ok = False
        report.error = "pytest is not installed"
        return report
    if code != 0:
        report.ok = False
        # 4 and 5 are pytest refusing to run what it was given, not a red suite.
        # Calling both "your tests fail" sends the user hunting the wrong bug.
        if code == 4:
            detail = output.strip().splitlines()[-1][:160] if output.strip() else ""
            report.error = f"pytest could not run the given test paths (exit 4): {detail}"
        elif code == 5:
            report.error = "pytest collected no tests from the given paths (exit 5)"
        else:
            report.error = "the test suite fails on the unmutated code; fix it first"
        return report

    mutants = generate_mutants(source, str(path))
    if max_mutants is not None:
        mutants = mutants[:max_mutants]
    report.total = len(mutants)

    # Sidecar copy, so a run that is killed mid-flight (CI timeout, closed
    # terminal, Task Manager) can be repaired by the next invocation. `finally`
    # never runs on SIGKILL, and this module rewrites the user's source.
    backup = _backup_path(path)
    try:
        backup.write_bytes(original_bytes)
    except OSError as exc:
        report.ok = False
        report.error = f"cannot create a safety backup next to the module: {exc}"
        return report

    try:
        for mutant in mutants:
            mutated_source = _apply(source, mutant)
            if mutated_source is None:
                continue
            # Never run a mutant that does not compile. A splice landed in the wrong
            # place would otherwise make pytest fail with SyntaxError, which counts
            # as a kill — a fabricated 100% score, the exact opposite of the point.
            try:
                compile(mutated_source, str(path), "exec")
            except SyntaxError:
                report.skipped_unparsable += 1
                continue
            path.write_text(mutated_source, encoding="utf-8")
            _clear_bytecode(path)
            code, _output = _run(pytest_cmd, workdir, timeout)
            if code is None:
                report.timeout += 1
            elif code == 0:
                report.survived += 1
                report.survivors.append(mutant)
            else:
                report.killed += 1
            path.write_bytes(original_bytes)
    finally:
        # Unconditional: never leave a mutated file behind, nor bytecode built
        # from a mutant.
        path.write_bytes(original_bytes)
        _clear_bytecode(path)
        backup.unlink(missing_ok=True)

    return report


def _apply(source: str, mutant: Mutation) -> str | None:
    """Rebuild the mutated source for *mutant* from the pristine *source*."""
    lines = source.splitlines(keepends=True)
    index = mutant.line - 1
    if index < 0 or index >= len(lines):
        return None
    line = lines[index]
    # The original text length is not stored, so re-derive the span by locating
    # the node again. Cheap and exact: regenerate from the AST.
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if getattr(node, "lineno", None) != mutant.line:
            continue
        if getattr(node, "col_offset", None) != mutant.column:
            continue
        if not _single_line_span(node):
            continue
        end_offset = getattr(node, "end_col_offset", None)
        if end_offset is None:
            continue
        try:
            start = _char_offset(line, mutant.column)
            end = _char_offset(line, end_offset)
        except ValueError:
            continue
        if end < start or end > len(line):
            continue
        lines[index] = line[:start] + mutant.mutated + line[end:]
        return "".join(lines)
    return None
