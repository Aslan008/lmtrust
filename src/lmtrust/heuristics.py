"""heuristics.py — offline, LLM-free static audit fallback.

`lmtrust audit` used to abort with ``OPENAI_API_KEY not set`` — the headline
command of the package could not run at all on a fresh install. This module
gives it an honest floor: a deliberately conservative set of AST checks for
Python plus lightweight textual checks for the other supported languages.

Everything here is mechanical and provable from the source alone. It is not a
replacement for the semantic LLM audit — it is what the tool can honestly say
without a model.
"""

from __future__ import annotations

import ast
import io
import re
import tokenize
import warnings

from lmtrust._source import strip_bom
from lmtrust.analyze import DiagnosticFinding, DiagnosticKind

# A pathological file should not produce an unbounded report.
MAX_FINDINGS = 200

_DANGEROUS_BUILTINS = frozenset({"eval", "exec", "compile", "__import__"})
_SUBPROCESS_FUNCS = frozenset(
    {"call", "run", "Popen", "check_output", "check_call", "getoutput", "getstatusoutput"}
)
_MUTABLE_FACTORIES = frozenset({"list", "dict", "set", "bytearray", "defaultdict"})


def _mk(
    kind: str,
    title: str,
    function: str,
    line: int,
    description: str,
    poc: str,
    layer: str,
    direction: str,
    severity: str,
    action: str = "test",
) -> DiagnosticFinding:
    return DiagnosticFinding(
        kind=kind,
        title=title,
        function=function,
        line=line,
        description=description,
        poc_scenario=poc,
        suggested_layer=layer,
        suggested_direction=direction,
        severity=severity,
        suggested_action=action,
    )


def _is_literal_zero(node: ast.AST) -> bool:
    """True for the literal ``0`` / ``0.0`` (but not for ``False``)."""
    if not isinstance(node, ast.Constant):
        return False
    value = node.value
    if isinstance(value, bool) or not isinstance(value, (int, float, complex)):
        return False
    return value == 0


def _function_returns(fn: ast.AST) -> tuple[bool, bool]:
    """Return (has_return_with_value, has_bare_return) for one function scope.

    Nested functions and classes are skipped: their returns are their own.
    """
    has_value = False
    has_bare = False
    stack = list(ast.iter_child_nodes(fn))
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            continue
        if isinstance(node, ast.Return):
            if node.value is None:
                has_bare = True
            else:
                has_value = True
        stack.extend(ast.iter_child_nodes(node))
    return has_value, has_bare


_TEST_PATH_RE = re.compile(r"(^|/)tests?(/|$)")


_SAFE_YAML_LOADERS = frozenset(
    {"SafeLoader", "CSafeLoader", "BaseLoader", "CBaseLoader"}
)


def _yaml_loader_is_safe(node: ast.Call) -> bool:
    """Whether ``yaml.load`` is given a loader that cannot build arbitrary objects.

    ``yaml.load(data, yaml.SafeLoader)`` passes the loader positionally — the
    documented form — and only the keyword form used to be recognised, so a safe
    call was reported as a HIGH vulnerability. A positional second argument is the
    loader in PyYAML's signature, so both spellings count.
    """
    candidates: list[ast.expr] = [kw.value for kw in node.keywords if kw.arg == "Loader"]
    if len(node.args) >= 2:
        candidates.append(node.args[1])
    for candidate in candidates:
        try:
            name = ast.unparse(candidate)
        except Exception:
            continue
        if name.split(".")[-1] in _SAFE_YAML_LOADERS:
            return True
    return False


def _is_test_path(filename: str) -> bool:
    """True for files that are test code by naming convention.

    Rules have to know this. `assert` is the primary assertion mechanism in
    pytest, so flagging it as "used as a runtime guard" is correct in library
    code and a category error in a test file. Dogfooding made this concrete: the
    rule fired 3119 times on this project's own test suite, 135 findings per
    KLOC of pure noise, which is how a tool gets switched off.
    """
    normalised = filename.replace("\\", "/")
    base = normalised.rsplit("/", 1)[-1]
    if base.startswith("test_") or base.endswith("_test.py") or base == "conftest.py":
        return True
    return bool(_TEST_PATH_RE.search(normalised))


class _HeuristicVisitor(ast.NodeVisitor):
    """Collects findings that are unambiguous from the AST alone."""

    def __init__(
        self, is_test_file: bool = False, comment_lines: set[int] | None = None
    ) -> None:
        self.findings: list[DiagnosticFinding] = []
        self._scopes: list[str] = ["<module>"]
        self._param_stack: list[set[str]] = []
        self._is_test_file = is_test_file
        self._comment_lines: set[int] = comment_lines or set()

    # ── helpers ──────────────────────────────────────────────────────────────

    @property
    def _fn(self) -> str:
        return self._scopes[-1]

    def _add(self, *args, **kwargs) -> None:
        if len(self.findings) >= MAX_FINDINGS:
            return
        self.findings.append(_mk(*args, **kwargs))

    # ── scope tracking ───────────────────────────────────────────────────────

    def _enter(self, node) -> None:
        self._scopes.append(getattr(node, "name", "<lambda>"))
        args = getattr(node, "args", None)
        params: set[str] = set()
        if args is not None:
            params = {
                arg.arg
                for arg in list(args.args) + list(args.kwonlyargs) + list(args.posonlyargs)
            }
        # `self`/`cls` are not caller input: without this every method assert
        # (`assert self._value >= 0`) looks like parameter validation.
        params -= {"self", "cls"}
        self._param_stack.append(params)

    def _leave(self) -> None:
        self._scopes.pop()
        if self._param_stack:
            self._param_stack.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._enter(node)
        self._check_mutable_defaults(node)
        self._check_inconsistent_returns(node)
        self.generic_visit(node)
        self._leave()

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self.visit_FunctionDef(node)  # type: ignore[arg-type]

    # ── checks ───────────────────────────────────────────────────────────────

    def _check_mutable_defaults(self, node: ast.FunctionDef) -> None:
        defaults = list(node.args.defaults) + [
            d for d in node.args.kw_defaults if d is not None
        ]
        for default in defaults:
            is_mutable = isinstance(default, (ast.List, ast.Dict, ast.Set))
            if not is_mutable and isinstance(default, ast.Call):
                func = default.func
                is_mutable = isinstance(func, ast.Name) and func.id in _MUTABLE_FACTORIES
            if is_mutable:
                self._add(
                    DiagnosticKind.LOGIC_BUG,
                    "Mutable default argument is shared between calls",
                    self._fn,
                    getattr(default, "lineno", node.lineno),
                    "The default value is created once, at function definition time, "
                    "and reused by every call that omits the argument. Mutating it "
                    "leaks state from one call into the next.",
                    f"{node.name}()  # call twice, mutate the result, observe leakage",
                    "L5",
                    "D2",
                    "HIGH",
                    "patch",
                )

    def _check_inconsistent_returns(self, node: ast.FunctionDef) -> None:
        has_value, has_bare = _function_returns(node)
        if has_value and has_bare:
            self._add(
                DiagnosticKind.INCONSISTENCY,
                "Function returns a value on some paths and None on others",
                self._fn,
                node.lineno,
                "Callers cannot distinguish 'no result' from 'not applicable'. "
                "A missing branch makes the function silently return None.",
                f"result = {node.name}(...)  # trigger the branch without a return",
                "L1",
                "D2",
                "MEDIUM",
            )

    def visit_BinOp(self, node: ast.BinOp) -> None:
        if isinstance(node.op, (ast.Div, ast.FloorDiv, ast.Mod)) and _is_literal_zero(node.right):
            self._add(
                DiagnosticKind.LOGIC_BUG,
                "Division by literal zero",
                self._fn,
                node.lineno,
                "The divisor is a hardcoded zero, so this expression always raises "
                "ZeroDivisionError (or produces inf/nan for floats).",
                "call the enclosing function — it raises ZeroDivisionError",
                "L4",
                "D1",
                "HIGH",
                "patch",
            )
        self.generic_visit(node)

    def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:
        if node.type is None:
            self._add(
                DiagnosticKind.INCONSISTENCY,
                "Bare except swallows every exception",
                self._fn,
                node.lineno,
                "A bare 'except:' also catches KeyboardInterrupt and SystemExit, "
                "hiding shutdown and debugging signals.",
                "press Ctrl+C while the guarded block runs — it is ignored",
                "L4",
                "D4",
                "HIGH",
                "patch",
            )
        elif len(node.body) == 1 and isinstance(node.body[0], ast.Pass):
            # LOW, like Bandit's try_except_pass. Measured on real code this is
            # by far the most common finding (625 of 718 on one 333k-line
            # codebase, 147 of 428 across third-party packages) and it is very
            # often deliberate best-effort cleanup. At MEDIUM it drowned out the
            # 22 os.system and 6 shell=True findings that actually matter.
            #
            # Silence that the author documented with a comment is a decision,
            # not a defect: reporting it anyway trains people to ignore the rule.
            # An undocumented `except: pass` is still reported.
            if _silence_is_documented(node, self._comment_lines):
                self.generic_visit(node)
                return
            self._add(
                DiagnosticKind.CODE_SMELL,
                "Exception silently swallowed by 'pass'",
                self._fn,
                node.lineno,
                "The handler discards the exception without logging or re-raising, "
                "so failures disappear from the operator's view. Often deliberate "
                "for best-effort cleanup — review whether silence is intended here.",
                "force the guarded call to raise — nothing is reported",
                "L9",
                "D4",
                "LOW",
            )
        self.generic_visit(node)

    def visit_Compare(self, node: ast.Compare) -> None:
        for op, comparator in zip(node.ops, node.comparators, strict=True):
            if not isinstance(op, (ast.Eq, ast.NotEq)):
                continue
            rhs_literal = isinstance(comparator, ast.Constant) and (
                comparator.value is None or isinstance(comparator.value, bool)
            )
            lhs_literal = isinstance(node.left, ast.Constant) and (
                node.left.value is None or isinstance(node.left.value, bool)
            )
            if not (rhs_literal or lhs_literal):
                continue
            self._add(
                DiagnosticKind.INCONSISTENCY,
                "Identity compared with '==' instead of 'is'",
                self._fn,
                node.lineno,
                "Comparing against None/True/False with '==' invokes __eq__, which "
                "overloaded types (numpy arrays, ORM proxies) may redefine.",
                "pass an object whose __eq__ returns a non-bool and observe the branch",
                "L1",
                "D7",
                "LOW",
            )

    def visit_Assert(self, node: ast.Assert) -> None:
        # In test code `assert` is the point, not a defect. The exemption is
        # deliberately file-based: keying it on a `test*` function name would
        # also silence a production `test_connection()` helper.
        if not self._is_test_file and self._guards_input(node):
            self._add(
                DiagnosticKind.CODE_SMELL,
                "'assert' used to validate a parameter",
                self._fn,
                node.lineno,
                "Assertions are removed when Python runs with -O, so this guard "
                "silently disappears in optimised deployments — and it validates "
                "a caller-supplied value, which is exactly what must not vanish.",
                "run the module with 'python -O' and pass the invalid value again",
                "L1",
                "D4",
                "MEDIUM",
                "patch",
            )
        self.generic_visit(node)

    def _guards_input(self, node: ast.Assert) -> bool:
        """True when the assertion references a parameter of its function.

        Only that shape is a real problem: an assert on a caller-supplied value
        is validation that vanishes under -O. An assert on internal state
        (`self._value > 0`) is a debugging invariant, which is the idiomatic
        use — flagging it produced 635 findings on 219k lines of well-maintained
        third-party code, 2.9 per KLOC of noise.
        """
        if not self._param_stack:
            return False
        params = self._param_stack[-1]
        if not params:
            return False
        names = {sub.id for sub in ast.walk(node.test) if isinstance(sub, ast.Name)}
        return bool(names & params)

    def visit_While(self, node: ast.While) -> None:
        is_forever = isinstance(node.test, ast.Constant) and node.test.value is True
        if is_forever:
            escapes = any(
                isinstance(n, (ast.Break, ast.Return, ast.Raise)) for n in ast.walk(node)
            )
            if not escapes:
                self._add(
                    DiagnosticKind.CODE_SMELL,
                    "'while True' without any exit path",
                    self._fn,
                    node.lineno,
                    "The loop has no break, return or raise inside it, so the "
                    "enclosing function can never return.",
                    "call the enclosing function — it never returns",
                    "L8",
                    "D2",
                    "MEDIUM",
                )
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        func = node.func
        if isinstance(func, ast.Name) and func.id in _DANGEROUS_BUILTINS:
            # MEDIUM, matching Bandit (B102/B307): the call itself needs review,
            # not automatic alarm. Measured on third-party code, a coverage tool
            # legitimately compiles and execs — rating that HIGH trained readers
            # to ignore the rule. The precise signal is the taint pass, which
            # rates a proven source→sink flow HIGH.
            self._add(
                DiagnosticKind.CODE_SMELL,
                f"Dynamic code execution via '{func.id}()'",
                self._fn,
                node.lineno,
                f"'{func.id}()' evaluates code supplied at runtime. Review what "
                f"can reach this call; if the argument derives from outside input "
                f"it is arbitrary code execution.",
                f"{func.id}('<review what reaches here>')",
                "L4",
                "D8",
                "MEDIUM",
            )
        elif isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
            module = func.value.id
            if module == "os" and func.attr in {"system", "popen"}:
                # A fixed literal command has nothing to inject into. Flagging it
                # is the noise that gets a scanner switched off — the benchmark's
                # clean control caught exactly this.
                is_fixed_literal = (
                    len(node.args) == 1
                    and isinstance(node.args[0], ast.Constant)
                    and isinstance(node.args[0].value, str)
                )
                if not is_fixed_literal:
                    self._add(
                    DiagnosticKind.VULNERABILITY,
                    f"Shell command construction via 'os.{func.attr}()'",
                    self._fn,
                    node.lineno,
                    "The command string goes through the shell, so any interpolated "
                    "input can inject additional commands.",
                    f"os.{func.attr}('ls ' + user_input)",
                    "L4",
                    "D8",
                    "HIGH",
                    "patch",
                )
            elif module == "subprocess" and func.attr in _SUBPROCESS_FUNCS:
                shell_true = any(
                    kw.arg == "shell"
                    and isinstance(kw.value, ast.Constant)
                    and kw.value.value is True
                    for kw in node.keywords
                )
                if shell_true:
                    self._add(
                        DiagnosticKind.VULNERABILITY,
                        "subprocess call with shell=True",
                        self._fn,
                        node.lineno,
                        "Passing shell=True routes arguments through /bin/sh, so "
                        "interpolated input becomes shell syntax.",
                        f"subprocess.{func.attr}(f'git log {{branch}}', shell=True)",
                        "L4",
                        "D8",
                        "HIGH",
                        "patch",
                    )
            elif module == "pickle" and func.attr in {"load", "loads"}:
                self._add(
                    DiagnosticKind.VULNERABILITY,
                    "Unpickling data executes arbitrary code",
                    self._fn,
                    node.lineno,
                    "pickle can call any importable callable while deserialising, "
                    "so it must never process untrusted bytes.",
                    f"pickle.{func.attr}(untrusted_bytes)",
                    "L4",
                    "D8",
                    "HIGH",
                    "refactor",
                )
            elif module == "yaml" and func.attr == "load":
                safe_loader = _yaml_loader_is_safe(node)
                if not safe_loader:
                    self._add(
                        DiagnosticKind.VULNERABILITY,
                        "yaml.load() without an explicit safe Loader",
                        self._fn,
                        node.lineno,
                        "Without SafeLoader, PyYAML honours application-specific "
                        "tags that can instantiate arbitrary Python objects.",
                        "yaml.load(untrusted_yaml)",
                        "L4",
                        "D8",
                        "HIGH",
                        "patch",
                    )
        self.generic_visit(node)

    def generic_visit(self, node: ast.AST) -> None:
        body = getattr(node, "body", None)
        if isinstance(body, list) and body and all(isinstance(s, ast.stmt) for s in body):
            self._check_unreachable(body)
        super().generic_visit(node)

    def _check_unreachable(self, body: list[ast.stmt]) -> None:
        terminated_at: ast.stmt | None = None
        for stmt in body:
            if terminated_at is not None:
                if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    terminated_at = None
                    continue
                self._add(
                    DiagnosticKind.CODE_SMELL,
                    "Unreachable code after a terminating statement",
                    self._fn,
                    stmt.lineno,
                    "Control flow has already left the block, so this statement "
                    "can never execute. It is usually a leftover from an edit.",
                    "run the function — this line is never reached",
                    "L9",
                    "D2",
                    "MEDIUM",
                )
                return
            if isinstance(stmt, (ast.Return, ast.Raise, ast.Continue, ast.Break)):
                terminated_at = stmt


# ── Language-agnostic textual checks ─────────────────────────────────────────

_TODO_RE = re.compile(r"\b(TODO|FIXME|XXX|HACK)\b")
_DIV_ZERO_RE = re.compile(r"/[ \t]*0+(?![0-9.])")
_INLINE_COMMENT_RE = re.compile(r"(//|--|/\*)")


def _todo_finding(marker: str, line: int) -> DiagnosticFinding:
    return _mk(
        DiagnosticKind.CODE_SMELL,
        f"Unresolved {marker} marker",
        "<module>",
        line,
        f"The source still carries a {marker} marker, which usually "
        "means incomplete work was shipped.",
        "grep the file for the marker",
        "L9",
        "D10",
        "LOW",
    )


def _python_todo_findings(source: str) -> list[DiagnosticFinding]:
    """Report TODO markers only where they are comments.

    Scanning raw text would also match the marker *inside* a string literal —
    every file that merely mentions "TODO" (including this module's own regex)
    would report itself as unfinished work.
    """
    findings: list[DiagnosticFinding] = []
    try:
        tokens = tokenize.generate_tokens(io.StringIO(source).readline)
        for token in tokens:
            if token.type != tokenize.COMMENT:
                continue
            for match in _TODO_RE.finditer(token.string):
                findings.append(_todo_finding(match.group(1), token.start[0]))
                if len(findings) >= MAX_FINDINGS:
                    return findings
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return findings
    return findings


def _comment_lines(source: str) -> set[int]:
    """Return the line numbers that carry a ``#`` comment."""
    lines: set[int] = set()
    try:
        for token in tokenize.generate_tokens(io.StringIO(source).readline):
            if token.type == tokenize.COMMENT:
                lines.add(token.start[0])
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return lines
    return lines


def _silence_is_documented(handler: ast.ExceptHandler, comment_lines: set[int]) -> bool:
    """True when an ``except ...: pass`` handler carries an explanatory comment.

    The comment may sit on the ``except`` line, on the ``pass`` line, on the line
    above the ``pass``, or on the line just above the ``except`` — the four
    places an author naturally writes "this failure is expected". A handler with
    no comment in any of them is still reported.
    """
    if not comment_lines:
        return False
    pass_line = handler.body[0].lineno
    nearby = {handler.lineno, handler.lineno - 1, pass_line, pass_line - 1}
    return bool(nearby & comment_lines)


def _strip_strings(line: str) -> str:
    """Blank out quoted segments so marker text inside a string is ignored."""
    return re.sub(r'"[^"]*"|\'[^\']*\'', '""', line)


def _textual_checks(
    source: str, filename: str, include_markers: bool = False
) -> list[DiagnosticFinding]:
    """Very low-noise scan that works for any supported language."""
    findings: list[DiagnosticFinding] = []
    is_python = filename.endswith((".py", ".pyi"))

    # Markers are off by default. Measured on 219k lines of third-party code
    # they contributed 115 findings — TODO/XXX/FIXME/HACK are not defects, and
    # `grep` answers the question better. Opt in when you actually want the list.
    if include_markers:
        if is_python:
            findings.extend(_python_todo_findings(source))
        else:
            for line_no, line in enumerate(source.splitlines(), 1):
                if len(findings) >= MAX_FINDINGS:
                    break
                for match in _TODO_RE.finditer(_strip_strings(line)):
                    findings.append(_todo_finding(match.group(1), line_no))

    if is_python:
        return findings  # the AST pass already covers division by zero

    for line_no, line in enumerate(source.splitlines(), 1):
        if len(findings) >= MAX_FINDINGS:
            break
        comment = _INLINE_COMMENT_RE.search(line)
        code_part = line[: comment.start()] if comment else line
        for match in _DIV_ZERO_RE.finditer(code_part):
            if match.start() > 0 and code_part[match.start() - 1] in "/*":
                continue  # part of // or /* or a path separator
            findings.append(
                _mk(
                    DiagnosticKind.LOGIC_BUG,
                    "Division by literal zero",
                    "<module>",
                    line_no,
                    "The divisor is a hardcoded zero, so this expression cannot "
                    "produce a meaningful value.",
                    "evaluate the expression — it divides by zero",
                    "L4",
                    "D1",
                    "HIGH",
                    "patch",
                )
            )
            break
    return findings


# ── Public API ───────────────────────────────────────────────────────────────


def heuristic_audit(
    source: str,
    filename: str = "<unknown>",
    language: str = "python",
    functions: list[str] | None = None,
    include_markers: bool = False,
) -> list[DiagnosticFinding]:
    """Audit ``source`` without an LLM and return the findings.

    Args:
        source: The code to inspect.
        filename: Used for language detection and reported in fallbacks.
        language: ``"python"`` triggers the AST pass; other languages get the
            textual checks only.
        functions: If given, keep only findings attributed to those functions.
        include_markers: Also report TODO/XXX/FIXME/HACK markers. Off by
            default — they are not defects and dominate the noise on real code.

    Returns:
        A list of ``DiagnosticFinding``, ordered by line number.
    """
    if not isinstance(source, str):
        raise TypeError(f"source must be a string, got {type(source).__name__}")

    findings: list[DiagnosticFinding] = []
    is_python = language == "python" or filename.endswith((".py", ".pyi"))

    if is_python:
        # A UTF-8 BOM is invisible and common on Windows; ast.parse rejects it
        # and the file would be reported as unparseable. See lmtrust/_source.py.
        source = strip_bom(source)
        try:
            # Parsing third-party code surfaces its own SyntaxWarnings (invalid
            # escape sequences in regexes). Analysing a file must not spray the
            # user's terminal with warnings about a file we only read.
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", SyntaxWarning)
                tree = ast.parse(source, filename=filename)
        except SyntaxError as exc:
            return [
                _mk(
                    DiagnosticKind.LOGIC_BUG,
                    "File does not parse",
                    "<module>",
                    exc.lineno or 1,
                    f"The source cannot be parsed as Python: {exc.msg}. No further "
                    "static analysis is possible until this is fixed.",
                    "import the module — it raises SyntaxError",
                    "L0",
                    "D4",
                    "HIGH",
                    "patch",
                )
            ]
        try:
            visitor = _HeuristicVisitor(
                is_test_file=_is_test_path(filename),
                comment_lines=_comment_lines(source),
            )
            visitor.visit(tree)
            findings.extend(visitor.findings)

            # Second pass: follow external input across assignments and one
            # level of function boundary. The rules above answer "is a sink
            # present?"; this answers "does attacker data actually reach it?",
            # which a same-line pattern cannot see. Imported lazily to keep the
            # module graph acyclic.
            from lmtrust.taint import taint_audit

            findings.extend(taint_audit(source, filename))
        except RecursionError:
            # A generated file with a huge nested literal (sympy's
            # resolvent_lookup.py) overflows the recursive AST walk. Crashing the
            # whole scan on one pathological file is not acceptable; say so and
            # carry on.
            findings.append(
                _mk(
                    DiagnosticKind.CODE_SMELL,
                    "File too deeply nested to analyse",
                    "<module>",
                    1,
                    "The syntax tree of this file is nested more deeply than the "
                    "analyser can walk, so no findings are reported for it. This "
                    "is a limit of the tool, not a clean result for the file.",
                    "none",
                    "L0",
                    "D4",
                    "LOW",
                )
            )

    findings.extend(_textual_checks(source, filename, include_markers=include_markers))

    if functions:
        allowed = set(functions)
        findings = [f for f in findings if f.function in allowed]

    # Deduplicate identical (kind, title, line) triples, then order by line.
    seen: set[tuple[str, str, int]] = set()
    unique: list[DiagnosticFinding] = []
    for finding in sorted(findings, key=lambda f: (f.line, f.title)):
        key = (finding.kind, finding.title, finding.line)
        if key in seen:
            continue
        seen.add(key)
        unique.append(finding)
    return unique[:MAX_FINDINGS]
