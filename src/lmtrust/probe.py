"""probe.py — find real defects by executing the code, not by guessing about it.

Every other bug-finding path in this project asks a model to guess where a bug
might be, and measured against real fixed bugs that guess is close to useless
(0 of 53 assumptions localised). This module does not guess. It calls each
function with hostile but type-correct arguments and reports what actually
happens:

  * **crash**    — an uncaught exception the docstring does not declare
                   (ZeroDivisionError, IndexError, KeyError, AttributeError ...);
  * **contract** — a return value whose type contradicts the annotation
                   (`-> int` returning None on an edge input is a real defect).

What it cannot see is also stated plainly in the report: a function that returns
a plausible but wrong number raises nothing, and this tool will not notice. It
finds crash-class and contract-class defects — not logic errors.

Execution happens in a child process with a timeout, so a hang or a hard crash in
the probed code cannot take the caller with it. Probing runs arbitrary code, so
it must be asked for explicitly (`trust=True`).
"""

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

from lmtrust._source import read_source, strip_bom

# Values are Python *source expressions*, so the child can eval the whole call in
# the module's own namespace: no serialisation of exotic objects required.
_TYPE_VALUES: dict[str, list[str]] = {
    "int": ["0", "1", "-1"],
    "float": ["0.0", "-1.0"],
    "str": ["''", "'a'"],
    "bool": ["True", "False"],
    "list": ["[]", "[0]"],
    "dict": ["{}"],
    "bytes": ["b''"],
    "tuple": ["()"],
    "set": ["set()"],
    # Filesystem parameters are everywhere in real code, and skipping them left
    # those functions entirely unprobed. The runner binds `Path` into the module
    # namespace, so this works even when the module does not import it itself.
    "Path": ["Path('missing.txt')"],
    "PosixPath": ["Path('missing.txt')"],
    "WindowsPath": ["Path('missing.txt')"],
}

_OPTIONAL_VALUES = ["None"]

# Most real Python is unannotated. For those parameters a value is a guess, so
# only exception types that a *wrong argument type cannot cause* may be reported:
# passing "" where a number was meant gives TypeError, which is our mistake, not
# the code's. These six mean the code itself broke on an input it accepted.
# One value per ordinary container/scalar shape, so an unannotated function is
# still exercised with a dict (a missing key raises KeyError, which is a real
# defect) and a non-empty list.
_GENERIC_VALUES = ["0", "''", "[]", "{}", "None", "True"]

_GENUINE_TYPES = frozenset(
    {
        "ZeroDivisionError",
        "IndexError",
        "KeyError",
        "OverflowError",
        "RecursionError",
        "MemoryError",
    }
)

# Failures caused by the world we invented, not by the code: we hand every function
# a path that does not exist, so FileNotFoundError is the correct answer and
# reporting it would flag every file reader in the project. Never a finding,
# whatever the annotation says.
_ENVIRONMENT_TYPES = frozenset(
    {
        "FileNotFoundError",
        "PermissionError",
        "IsADirectoryError",
        "NotADirectoryError",
        "FileExistsError",
    }
)

_RUNNER = r'''
import asyncio, importlib.util, inspect, json, pathlib, sys, typing

module_path, cases_json = sys.argv[1], sys.argv[2]
calls = json.loads(cases_json)

spec = importlib.util.spec_from_file_location("probe_target", module_path)
module = importlib.util.module_from_spec(spec)
sys.modules["probe_target"] = module
try:
    spec.loader.exec_module(module)
except BaseException as exc:
    print(json.dumps({"load_error": type(exc).__name__ + ": " + str(exc)[:300]}))
    raise SystemExit(0)

namespace = dict(vars(module))
# Annotated parameters such as `source: Path` are called with `Path('.')`; bind it
# so that works even when the module itself never imported Path.
namespace.setdefault("Path", pathlib.Path)


def resolved_return_hint(fn):
    """The return annotation as a runtime object, or None if unresolvable.

    Comparing the annotation *text* with the returned type name is wrong:
    `from lmtrust.profile import TestRunResult as PytestResult` makes the two
    strings differ while the types are identical. get_type_hints resolves
    aliases, forward references and PEP 604 unions.
    """
    try:
        return typing.get_type_hints(fn).get("return")
    except Exception:
        return None


def matches(hint, value):
    """Whether *value* satisfies the return annotation.

    Never raises: an annotation this cannot evaluate is not evidence of a defect.
    `Literal["a"]` and `Annotated[int, ...]` are objects, not classes, so
    `isinstance(value, Literal)` throws TypeError — passing that up killed the
    whole probe process and reported "produced no result" for the module.
    """
    try:
        return _matches(hint, value)
    except Exception:
        return True


def _matches(hint, value):
    if hint is None or hint is typing.Any:
        return True
    origin = typing.get_origin(hint)
    if origin is typing.Annotated:
        return _matches(typing.get_args(hint)[0], value)
    if origin is typing.Literal:
        return value in typing.get_args(hint)
    if origin is typing.Union:
        return any(_matches(member, value) for member in typing.get_args(hint))
    if origin is not None:
        return isinstance(value, origin)
    if isinstance(hint, type):
        return isinstance(value, hint)
    return True


out = []
for call in calls:
    name = call.split("(", 1)[0]
    fn = namespace.get(name)
    try:
        value = eval(call, namespace)
        if inspect.iscoroutine(value):
            value = asyncio.run(value)
    except (SystemExit, KeyboardInterrupt):
        # Exiting is control flow, not a defect: probing a Click command with no
        # arguments legitimately raises SystemExit(2).
        out.append({"call": call, "outcome": "exited"})
    except BaseException as exc:
        cls = type(exc)
        # Failures about the world, not about the code: no network, no API key, no
        # such file. Probing this module reported 31 "crashes" that were all
        # `AuthenticationError: 401` from an LLM client with no key configured.
        environmental = isinstance(exc, OSError) or (
            cls.__module__ not in ("builtins", "exceptions")
            and any(
                token in cls.__name__
                for token in ("Auth", "Connection", "Timeout", "RateLimit", "Permission")
            )
        )
        out.append({
            "call": call,
            "outcome": "raised",
            "error_type": cls.__name__,
            "message": str(exc)[:300],
            "environmental": environmental,
        })
    else:
        hint = resolved_return_hint(fn) if callable(fn) else None
        out.append({
            "call": call,
            "outcome": "returned",
            "value_type": type(value).__name__,
            "value_repr": repr(value)[:200],
            "contract_ok": matches(hint, value) if hint is not None else True,
            "expected": getattr(hint, "__name__", str(hint)) if hint is not None else "",
        })
print(json.dumps(out))
'''


@dataclass
class ProbeFinding:
    """One concrete defect: a call that crashed or broke the return contract."""

    function: str
    line: int
    kind: str
    call: str
    error_type: str
    message: str

    def to_dict(self) -> dict:
        return {
            "function": self.function,
            "line": self.line,
            "kind": self.kind,
            "call": self.call,
            "error_type": self.error_type,
            "message": self.message,
        }

    def format(self) -> str:
        icon = "CRASH" if self.kind == "crash" else "CONTRACT"
        return f"  [{icon}] {self.function}() line {self.line}: {self.call}\n           {self.error_type}: {self.message}"


@dataclass
class ProbeReport:
    """Outcome of probing one module."""

    module: str
    functions: int = 0
    cases: int = 0
    findings: list[ProbeFinding] = field(default_factory=list)
    ok: bool = True
    error: str = ""

    @property
    def crashes(self) -> int:
        return sum(1 for f in self.findings if f.kind == "crash")

    @property
    def contracts(self) -> int:
        return sum(1 for f in self.findings if f.kind == "contract")

    def to_dict(self) -> dict:
        return {
            "module": self.module,
            "functions": self.functions,
            "cases": self.cases,
            "crashes": self.crashes,
            "contracts": self.contracts,
            "findings": [f.to_dict() for f in self.findings],
            "ok": self.ok,
            "error": self.error,
        }

    def summary(self) -> str:
        if not self.ok:
            return f"probe unavailable: {self.error}"
        if not self.findings:
            return f"{self.functions} function(s), {self.cases} call(s): no defect found"
        return (
            f"{self.functions} function(s), {self.cases} call(s): "
            f"{self.crashes} crash(es), {self.contracts} contract violation(s)"
        )


def _annotation_name(node: ast.expr | None) -> str | None:
    """Return a plain annotation name: ``int``, ``Optional[int]``, ``list[str]``."""
    if node is None:
        return None
    try:
        text = ast.unparse(node)
    except Exception:
        # unparse refuses a few exotic annotation nodes; a missing annotation is
        # better than a crash while discovering what to call.
        return None
    return text.replace("typing.", "").replace(" ", "")


def _split_top_level(text: str, delimiter: str) -> list[str]:
    """Split text by delimiter only at bracket depth 0."""
    parts = []
    current = []
    depth = 0
    for char in text:
        if char == "[":
            depth += 1
            current.append(char)
        elif char == "]":
            depth = max(0, depth - 1)
            current.append(char)
        elif char == delimiter and depth == 0:
            part = "".join(current).strip()
            if part:
                parts.append(part)
            current = []
        else:
            current.append(char)
    last = "".join(current).strip()
    if last:
        parts.append(last)
    return parts


def _union_members(annotation: str) -> list[str] | None:
    """Split ``Optional[X]``, ``Union[X, Y]`` or ``X | Y`` into member names.

    Bracket-aware: respects nested brackets so `Union[dict[str, int], list[str]]`
    is not split inside the type arguments.
    """
    text = annotation
    if text.startswith("Optional[") and text.endswith("]"):
        inner = text[len("Optional[") : -1]
        return _split_top_level(inner, ",") + ["None"]
    for wrapper in ("Union[",):
        if text.startswith(wrapper) and text.endswith("]"):
            inner = text[len(wrapper) : -1]
            return _split_top_level(inner, ",")
    if "|" in text:
        return _split_top_level(text, "|")
    return None


def _values_for(
    annotation: str | None, default: ast.expr | None, generic: bool = False
) -> list[str] | None:
    """Source expressions that are type-correct for one parameter.

    ``None`` means "cannot construct safely", and the function is skipped rather
    than called with a wrong type — passing an int where a filename is expected
    produces a TypeError that is not a defect.
    """
    if annotation is None:
        if default is not None:
            try:
                return [repr(ast.literal_eval(default))]
            except (ValueError, SyntaxError):
                return None
        if generic:
            return list(_GENERIC_VALUES)
        return None

    # `Optional[X]` / `X | None` where X is a class we cannot construct: None is a
    # legal value and the most useful edge case, so use it. Returning None here
    # dropped the entire function — every `provider: LLMProvider | None = None`
    # signature in a library was silently never probed.
    members = _union_members(annotation)
    if members is not None:
        values: list[str] = []
        for member in members:
            if member in ("None", "NoneType"):
                values.extend(_OPTIONAL_VALUES)
                continue
            expanded = _single_annotation_values(member)
            if expanded:
                values.extend(expanded)
        if values:
            return values
        return None

    built = _single_annotation_values(annotation)
    if built:
        return built

    # An annotation we cannot build for (`Widget`, `Protocol`, ...). A literal
    # default is the only trustworthy value; without one, skipping is safer than
    # inventing an object and reporting the resulting AttributeError as a defect.
    if default is not None:
        try:
            return [repr(ast.literal_eval(default))]
        except (ValueError, SyntaxError):
            return None
    return None


def _single_annotation_values(annotation: str) -> list[str] | None:
    """Values for one non-union annotation, or None when it cannot be built."""
    if annotation in _TYPE_VALUES:
        return list(_TYPE_VALUES[annotation])

    # list[X], dict[K, V], set[X], tuple[...] — the element type matters. Passing
    # [0] to something annotated list[QualityReport] raises AttributeError, which
    # is our bad argument, not a defect in the code. Fill the container with a
    # correctly typed value when the element type is known, and otherwise pass
    # only the empty container.
    for container in ("list[", "set[", "tuple[", "dict["):
        if not (annotation.startswith(container) and annotation.endswith("]")):
            continue
        inner = annotation[len(container) : -1]
        parts = [part for part in inner.split(",") if part]
        if container == "dict[":
            if len(parts) == 2 and all(part in _TYPE_VALUES for part in parts):
                key, value = (_TYPE_VALUES[part][0] for part in parts)
                return ["{}", f"{{{key}: {value}}}"]
            return ["{}"]
        if len(parts) == 1 and parts[0] in _TYPE_VALUES:
            element = _TYPE_VALUES[parts[0]]
            if container == "tuple[":
                return ["()", f"({element[0]},)"]
            if container == "set[":
                return ["set()", f"{{{element[0]}}}"]
            return ["[]", f"[{element[0]}]"]
        if container == "tuple[":
            return ["()"]
        if container == "set[":
            return ["set()"]
        return ["[]"]

    return None


def declared_raises(docstring: str | None) -> set[str]:
    """Exception names a docstring declares, so they are not reported as crashes.

    A function that documents ``Raises: ValueError`` for bad input is correct
    when it raises, and reporting that would be noise.
    """
    if not docstring:
        return set()
    names: set[str] = set()
    lowered = docstring.lower()
    index = lowered.find("raises:")
    if index == -1:
        index = lowered.find(":raises")
    if index == -1:
        return names
    for line in docstring[index:].splitlines()[1:]:
        stripped = line.strip()
        if not stripped:
            break
        # "ValueError: if b is zero"  /  ":raises ValueError: ..."
        token = stripped.lstrip(":").split(":")[0].strip()
        if token.endswith("Error") or token.endswith("Exception") or token == "Exception":
            for part in token.replace(",", " ").split():
                if part.endswith("Error") or part.endswith("Exception"):
                    names.add(part)
    return names


def _public_functions(tree: ast.Module) -> list[ast.FunctionDef | ast.AsyncFunctionDef]:
    return [
        node
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not node.name.startswith("_")
    ]


def _param_specs(
    fn: ast.FunctionDef | ast.AsyncFunctionDef,
) -> list[tuple[str, ast.expr | None, ast.expr | None, bool]]:
    """``(name, annotation, default, keyword_only)`` for every callable parameter.

    ``posonlyargs`` must be passed positionally and ``kwonlyargs`` by name. Calling
    a keyword-only parameter positionally produces a TypeError that probe used to
    report as a defect in the user's code, and dropping a positional-only one
    produced a call with the wrong arity — the same false positive from the other
    side. Both were real on any function using ``/`` or ``*``.
    """
    positional = list(fn.args.posonlyargs) + list(fn.args.args)
    defaults = list(fn.args.defaults)
    first_default = len(positional) - len(defaults)
    specs: list[tuple[str, ast.expr | None, ast.expr | None, bool]] = []
    for index, arg in enumerate(positional):
        default = defaults[index - first_default] if index >= first_default else None
        specs.append((arg.arg, arg.annotation, default, False))
    for arg, default in zip(fn.args.kwonlyargs, fn.args.kw_defaults, strict=True):
        specs.append((arg.arg, arg.annotation, default, True))
    return specs


def build_cases(fn: ast.FunctionDef | ast.AsyncFunctionDef, max_cases: int = 6) -> list[str]:
    """Call expressions for one function: vary one argument at a time.

    Unannotated parameters fall back to a generic pool, so functions in ordinary
    untyped code are still exercised. That makes the argument a guess, which is
    why :func:`probe_module` then narrows which exception types may be reported.
    """
    specs = _param_specs(fn)
    values_per_arg: list[list[str]] = []
    for _name, annotation, default, _keyword_only in specs:
        values = _values_for(_annotation_name(annotation), default, generic=True)
        if values is None:
            return []
        values_per_arg.append(values)

    if not specs:
        return [f"{fn.name}()"]

    def render(values: list[str]) -> str:
        parts = [
            f"{spec[0]}={value}" if spec[3] else value
            for spec, value in zip(specs, values, strict=True)
        ]
        return f"{fn.name}({', '.join(parts)})"

    base = [values[0] for values in values_per_arg]
    cases = [render(base)]
    for position, values in enumerate(values_per_arg):
        for value in values[1:]:
            args_copy = list(base)
            args_copy[position] = value
            call = render(args_copy)
            if call not in cases:
                cases.append(call)
            if len(cases) >= max_cases:
                return cases
    return cases


def probe_module(
    module_path: str | Path,
    max_cases: int = 6,
    timeout: int = 30,
    trust: bool = False,
) -> ProbeReport:
    """Call every probeable function in *module_path* with edge-case arguments."""
    path = Path(module_path).resolve()
    report = ProbeReport(module=str(path))
    if not trust:
        report.ok = False
        report.error = "probing executes the module; re-run with --trust (or LMTRUST_TRUST_CODE=1)"
        return report
    if not path.exists():
        report.ok = False
        report.error = f"not found: {path}"
        return report
    if path.is_dir():
        # read_source on a directory raised PermissionError on Windows and
        # IsADirectoryError on Linux, escaping as an unhandled crash.
        report.ok = False
        report.error = f"is a directory, not a module: {path}"
        return report

    source = strip_bom(read_source(path))
    try:
        tree = ast.parse(source, filename=str(path))
    except SyntaxError as exc:
        report.ok = False
        report.error = f"cannot parse: {exc.msg}"
        return report

    planned: list[tuple[ast.FunctionDef | ast.AsyncFunctionDef, list[str], set[str], bool]] = []
    for fn in _public_functions(tree):
        cases = build_cases(fn, max_cases=max_cases)
        if not cases:
            continue
        # Fully typed signatures make every call type-correct by construction, so
        # anything it raises is the code's doing. Otherwise the argument type is
        # our guess and only type-independent failures count.
        args = fn.args.args + fn.args.kwonlyargs
        fully_typed = all(arg.annotation is not None for arg in args)
        planned.append((fn, cases, declared_raises(ast.get_docstring(fn)), fully_typed))
    report.functions = len(planned)
    if not planned:
        return report

    flat: list[str] = [call for _fn, cases, _raises, _typed in planned for call in cases]
    report.cases = len(flat)

    runner_args = json.dumps(flat)
    # Inherit the environment: Python on Windows needs SYSTEMROOT, and the module
    # under test may need its own variables.
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    try:
        completed = subprocess.run(
            [sys.executable, "-c", _RUNNER, str(path), runner_args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            env=env,
        )
    except subprocess.TimeoutExpired:
        report.ok = False
        report.error = f"probing exceeded {timeout}s (infinite loop in the probed code?)"
        return report
    except OSError as exc:  # pragma: no cover - environment failure
        report.ok = False
        report.error = str(exc)
        return report

    payload = (completed.stdout or "").strip()
    if not payload:
        report.ok = False
        detail = (completed.stderr or "").strip().splitlines()
        report.error = f"probe process produced no result: {detail[-1][:200] if detail else 'no output'}"
        return report

    try:
        results = json.loads(payload.splitlines()[-1])
    except json.JSONDecodeError:
        report.ok = False
        report.error = "probe process returned malformed output"
        return report
    if isinstance(results, dict) and "load_error" in results:
        report.ok = False
        report.error = f"module failed to import: {results['load_error']}"
        return report

    by_name = {
        fn.name: (fn, raises, typed) for fn, _c, raises, typed in planned
    }
    for item in results:
        call = item["call"]
        name = call.split("(", 1)[0]
        fn, raises, typed = by_name[name]
        if item["outcome"] == "exited":
            continue
        if item["outcome"] == "raised":
            if item["error_type"] in raises:
                continue
            if item.get("environmental") or item["error_type"] in _ENVIRONMENT_TYPES:
                # A missing file, an absent API key or an unreachable network is the
                # world we invented, not a defect in the code.
                continue
            if not typed and item["error_type"] not in _GENUINE_TYPES:
                # The argument was a guess; TypeError/AttributeError here means we
                # passed the wrong kind of value, not that the code is broken.
                continue
            report.findings.append(
                ProbeFinding(
                    function=name,
                    line=fn.lineno,
                    kind="crash",
                    call=call,
                    error_type=item["error_type"],
                    message=item["message"],
                )
            )
        elif item.get("contract_ok") is False:
            expected = item.get("expected") or "the annotated type"
            report.findings.append(
                ProbeFinding(
                    function=name,
                    line=fn.lineno,
                    kind="contract",
                    call=call,
                    error_type="WrongReturnType",
                    message=f"annotated -> {expected}, returned {item['value_type']}",
                )
            )

    return report


def probe_path(
    target: str | Path,
    max_cases: int = 6,
    timeout: int = 30,
    trust: bool = False,
) -> list[ProbeReport]:
    """Probe one file, or every ``.py`` file under a directory.

    `audit` and `gate` take a directory and this did not, so an agent following
    the skill would have hit "is a directory". Each file is probed in its own
    child process, so one hang costs one timeout rather than the whole run.
    """
    path = Path(target)
    if not path.name:
        # `Path("")` and `Path(".")` are the current directory, and Path("") is the
        # argument this very module generates for a `str | Path` parameter. Probing
        # it walked the whole working tree, including vendored .venv code: measured
        # at over 300 seconds before the run was killed.
        return []
    if not path.is_dir():
        return [probe_module(path, max_cases=max_cases, timeout=timeout, trust=trust)]
    # Skip anything inside a dotted directory (.git, .venv, .argent ...): the old
    # filter only looked at the file's own name, so every vendored package under
    # .venv was probed as if it were project code.
    def is_project_code(candidate: Path) -> bool:
        parts = candidate.relative_to(path).parts
        return not any(part.startswith(".") or part == "__pycache__" for part in parts)

    return [
        probe_module(file_path, max_cases=max_cases, timeout=timeout, trust=trust)
        for file_path in sorted(path.rglob("*.py"))
        if is_project_code(file_path)
    ]


def format_probe_report(report: ProbeReport) -> str:
    """Terminal rendering, including what this tool cannot see."""
    lines = [
        "══════════════════════════════════════════════════════════════════════════════",
        f"  LMTrust probe — {Path(report.module).name}",
        f"  {report.summary()}",
        "══════════════════════════════════════════════════════════════════════════════",
        "",
    ]
    if not report.ok:
        lines.append(f"  {report.error}")
        return "\n".join(lines)
    if not report.findings:
        lines.append("  Every call returned without raising and matched its annotation.")
        lines.append("")
        lines.append("  Not covered by this check: a function that returns a plausible but")
        lines.append("  wrong value. Nothing exercises that but a real assertion.")
        return "\n".join(lines)
    for finding in report.findings:
        lines.append(finding.format())
    lines.append("")
    lines.append(
        f"  Scope: {report.cases} call(s) with type-correct edge arguments. "
        "Crashes and contract breaks only —"
    )
    lines.append("  a wrong-but-valid result is invisible to this check.")
    return "\n".join(lines)
