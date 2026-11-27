"""taint.py — one-level interprocedural taint analysis for Python.

The rules in :mod:`lmtrust.heuristics` match a source and a sink on the same
line. That misses the shape most real vulnerabilities take: input enters in one
function, is passed to another, and reaches the sink there.

This pass tracks taint through assignments, f-strings, concatenation and
formatting, and across **one** level of function boundary by summarising which
parameters of a locally defined function reach a sink, then checking call sites
that pass tainted values into those parameters.

It is still not CodeQL. Limits, stated plainly: one level of inlining, one file,
no aliasing or field sensitivity, no sanitizer recognition beyond a small
allow-list, and no analysis of dynamic attribute access. It raises the floor
from "same-line pattern" to "it follows the value", and it says so rather than
claiming dataflow analysis it does not do.
"""

from __future__ import annotations

import ast
import warnings

from lmtrust._source import strip_bom
from lmtrust.analyze import DiagnosticFinding, DiagnosticKind

# Calls that produce attacker-influenced data.
_SOURCE_CALLS = frozenset({"input"})

# Dotted prefixes that carry external input.
_SOURCE_PREFIXES = ("sys.argv", "os.environ")

# Request attributes that hold user-controlled values.
_REQUEST_ATTRS = frozenset(
    {
        "args",
        "form",
        "json",
        "values",
        "data",
        "query_string",
        "headers",
        "cookies",
        "files",
        "get_json",
        "get_data",
    }
)

# Functions that merely re-wrap a value and therefore propagate taint.
_PROPAGATORS = frozenset({"str", "repr", "format", "bytes", "list", "dict"})

# Local names that mean "we sanitised this" — deliberately small.
_SANITIZERS = frozenset({"shlex_quote", "quote", "escape", "escape_string", "html_escape"})


def _dotted(node: ast.AST) -> str:
    """Return ``a.b.c`` for a Name/Attribute chain, else an empty string."""
    parts: list[str] = []
    current: ast.AST | None = node
    while isinstance(current, ast.Attribute):
        parts.append(current.attr)
        current = current.value
    if isinstance(current, ast.Name):
        parts.append(current.id)
        return ".".join(reversed(parts))
    return ""


def _is_source(node: ast.AST | None) -> bool:
    """True if the expression introduces external input."""
    if node is None:
        return False
    if isinstance(node, ast.Name) and node.id in _SOURCE_CALLS:
        return True
    if isinstance(node, ast.Call):
        dotted = _dotted(node.func)
        if dotted in _SOURCE_CALLS:
            return True
        if dotted == "os.environ.get":
            return True
    dotted = _dotted(node)
    if dotted.startswith(_SOURCE_PREFIXES):
        return True
    if "request" in dotted:
        tail = dotted.rsplit(".", 1)[-1]
        if tail in _REQUEST_ATTRS:
            return True
    if isinstance(node, ast.Subscript):
        return _is_source(node.value)
    return False


def _is_sanitized(node: ast.AST) -> bool:
    """True if the expression is wrapped in an allow-listed sanitiser."""
    if not isinstance(node, ast.Call):
        return False
    dotted = _dotted(node.func)
    return dotted.rsplit(".", 1)[-1] in _SANITIZERS


def _sink_label(call: ast.Call) -> str | None:
    """Return a human label if *call* is a dangerous sink, else ``None``."""
    name = _dotted(call.func)
    if not name:
        return None

    if name in {"eval", "exec", "compile"}:
        return f"{name}()"
    if name in {"os.system", "os.popen"}:
        return f"{name}()"
    if name.startswith("subprocess.") and any(
        kw.arg == "shell"
        and isinstance(kw.value, ast.Constant)
        and kw.value.value is True
        for kw in call.keywords
    ):
        return f"{name}(shell=True)"
    if name.endswith(".execute") or name == "execute" or name.endswith(".executemany"):
        return f"{name}()"
    if name == "open":
        return "open()"
    if name in {"pickle.load", "pickle.loads"}:
        return f"{name}()"
    return None


def _kw_text(call: ast.Call) -> str:
    return ", ".join(f"{kw.arg}={ast.unparse(kw.value)}" for kw in call.keywords if kw.arg)


class _TaintAnalyser:
    """Tracks tainted values and reports source → sink flows."""

    def __init__(self) -> None:
        self.findings: list[DiagnosticFinding] = []
        self._reported: set[tuple[int, str]] = set()
        self._scopes: list[str] = ["<module>"]
        # callee name -> positional parameter indices that reach a sink inside it
        self._tainted_param_indices: dict[str, set[int]] = {}
        # callee name -> parameter names that reach a sink inside it
        self._tainted_param_names: dict[str, set[str]] = {}

    # ── reporting ────────────────────────────────────────────────────────
    @property
    def _fn(self) -> str:
        return self._scopes[-1]

    def _report(self, sink: str, call: ast.Call, path: str, tainted_expr: str) -> None:
        key = (call.lineno, sink)
        if key in self._reported:
            return
        self._reported.add(key)
        self.findings.append(
            DiagnosticFinding(
                kind=DiagnosticKind.VULNERABILITY,
                title=f"Untrusted input reaches '{sink}'",
                function=self._fn,
                line=call.lineno,
                description=(
                    f"External input flows into {sink} without validation: {path}. "
                    f"The value carries data the caller does not control, so it can "
                    f"change the meaning of the operation, not just its data."
                ),
                poc_scenario=f"{sink} receives a crafted value via {tainted_expr}",
                suggested_layer="L4",
                suggested_direction="D8",
                severity="HIGH",
                suggested_action="patch",
            )
        )

    # ── taint evaluation ─────────────────────────────────────────────────
    def _expr_tainted(self, node: ast.AST | None, tainted: set[str]) -> bool:
        if node is None or _is_sanitized(node):
            return False
        if _is_source(node):
            return True
        if isinstance(node, ast.Name):
            return node.id in tainted
        if isinstance(node, ast.JoinedStr):
            return any(
                self._expr_tainted(value.value, tainted)
                for value in node.values
                if isinstance(value, ast.FormattedValue)
            )
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Mod, ast.Mult)):
            return self._expr_tainted(node.left, tainted) or self._expr_tainted(
                node.right, tainted
            )
        if isinstance(node, ast.Call):
            dotted = _dotted(node.func)
            # `_dotted` cannot name a method on a literal ('x'.format), so the
            # attribute name is checked separately.
            attr = node.func.attr if isinstance(node.func, ast.Attribute) else ""
            propagates = (
                dotted in _PROPAGATORS
                or attr in _PROPAGATORS
                or attr in {"format", "join", "replace", "strip", "lower", "upper"}
            )
            if not propagates:
                return False
            # A tainted receiver propagates too: tainted_str.format(x).
            receiver = node.func.value if isinstance(node.func, ast.Attribute) else None
            if receiver is not None and self._expr_tainted(receiver, tainted):
                return True
            return any(self._expr_tainted(arg, tainted) for arg in node.args)
        if isinstance(node, ast.Subscript):
            return self._expr_tainted(node.value, tainted)
        if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            return any(self._expr_tainted(element, tainted) for element in node.elts)
        return False

    def _bind(self, target: ast.AST, tainted_value: bool, tainted: set[str]) -> None:
        if isinstance(target, ast.Name):
            if tainted_value:
                tainted.add(target.id)
            else:
                tainted.discard(target.id)
        elif isinstance(target, (ast.Tuple, ast.List)):
            for element in target.elts:
                self._bind(element, tainted_value, tainted)

    # ── call inspection ──────────────────────────────────────────────────
    def _inspect_expression(self, node: ast.AST, tainted: set[str]) -> None:
        for sub in ast.walk(node):
            if not isinstance(sub, ast.Call):
                continue
            sink = _sink_label(sub)
            if sink is not None:
                tainted_args = [
                    arg for arg in sub.args if self._expr_tainted(arg, tainted)
                ]
                tainted_kw = [
                    kw.value
                    for kw in sub.keywords
                    if self._expr_tainted(kw.value, tainted)
                ]
                if tainted_args or tainted_kw:
                    source_text = ast.unparse((tainted_args or tainted_kw)[0])
                    self._report(
                        sink, sub, f"{source_text} is passed in unvalidated", sink
                    )

            # Every call is checked for forwarding: the interesting callee is
            # usually not itself a sink, it just passes the value to one.
            self._inspect_forwarding(sub, tainted)

    def _inspect_forwarding(self, call: ast.Call, tainted: set[str]) -> None:
        """Report a tainted value passed into a function that forwards it to a sink."""
        callee = _dotted(call.func)
        indices = self._tainted_param_indices.get(callee)
        names = self._tainted_param_names.get(callee, set())
        if (not indices and not names) or callee == self._fn:
            return

        # Check positional arguments
        if indices:
            for index in sorted(indices):
                if index >= len(call.args):
                    continue
                argument = call.args[index]
                if not self._expr_tainted(argument, tainted):
                    continue
                key = (call.lineno, f"{callee}->sink")
                if key in self._reported:
                    return
                self._reported.add(key)
                self.findings.append(
                    DiagnosticFinding(
                        kind=DiagnosticKind.VULNERABILITY,
                        title=f"Untrusted input reaches a sink through '{callee}()'",
                        function=self._fn,
                        line=call.lineno,
                        description=(
                            f"External input is passed to {callee}() at argument {index + 1}, "
                            f"and {callee}() forwards that parameter into a dangerous sink. "
                            f"The flow crosses a function boundary, so a same-line pattern "
                            f"scan cannot see it."
                        ),
                        poc_scenario=(
                            f"{callee}({ast.unparse(argument)}) with attacker-controlled input"
                        ),
                        suggested_layer="L6",
                        suggested_direction="D8",
                        severity="HIGH",
                        suggested_action="patch",
                    )
                )
                return

        # Check keyword arguments
        if names:
            for kw in call.keywords:
                if kw.arg and kw.arg in names:
                    if not self._expr_tainted(kw.value, tainted):
                        continue
                    key = (call.lineno, f"{callee}->sink")
                    if key in self._reported:
                        return
                    self._reported.add(key)
                    self.findings.append(
                        DiagnosticFinding(
                            kind=DiagnosticKind.VULNERABILITY,
                            title=f"Untrusted input reaches a sink through '{callee}()'",
                            function=self._fn,
                            line=call.lineno,
                            description=(
                                f"External input is passed to {callee}({kw.arg}=...), "
                                f"and {callee}() forwards that parameter into a dangerous sink. "
                                f"The flow crosses a function boundary, so a same-line pattern "
                                f"scan cannot see it."
                            ),
                            poc_scenario=(
                                f"{callee}({kw.arg}={ast.unparse(kw.value)}) with attacker-controlled input"
                            ),
                            suggested_layer="L6",
                            suggested_direction="D8",
                            severity="HIGH",
                            suggested_action="patch",
                        )
                    )
                    return

    # ── statement walking ────────────────────────────────────────────────
    def _walk_body(self, body: list[ast.stmt], tainted: set[str]) -> set[str]:
        for stmt in body:
            self._handle(stmt, tainted)
        return tainted

    def _handle(self, stmt: ast.stmt, tainted: set[str]) -> None:
        if isinstance(stmt, ast.Assign):
            is_tainted = self._expr_tainted(stmt.value, tainted)
            self._inspect_expression(stmt.value, tainted)
            for target in stmt.targets:
                self._bind(target, is_tainted, tainted)
        elif isinstance(stmt, ast.AnnAssign):
            if stmt.value is not None:
                is_tainted = self._expr_tainted(stmt.value, tainted)
                self._inspect_expression(stmt.value, tainted)
                self._bind(stmt.target, is_tainted, tainted)
        elif isinstance(stmt, ast.AugAssign):
            is_tainted = self._expr_tainted(stmt.value, tainted)
            self._inspect_expression(stmt.value, tainted)
            if is_tainted:
                self._bind(stmt.target, True, tainted)
        elif isinstance(stmt, ast.Expr):
            self._inspect_expression(stmt.value, tainted)
        elif isinstance(stmt, ast.Return):
            if stmt.value is not None:
                self._inspect_expression(stmt.value, tainted)
        elif isinstance(stmt, (ast.If, ast.While)):
            self._inspect_expression(stmt.test, tainted)
            body_tainted = self._walk_body(stmt.body, set(tainted))
            else_tainted = self._walk_body(stmt.orelse, set(tainted))
            tainted.update(body_tainted)
            tainted.update(else_tainted)
        elif isinstance(stmt, (ast.For, ast.AsyncFor)):
            self._inspect_expression(stmt.iter, tainted)
            loop_tainted = set(tainted)
            if self._expr_tainted(stmt.iter, tainted):
                self._bind(stmt.target, True, loop_tainted)
            body_tainted = self._walk_body(stmt.body, loop_tainted)
            else_tainted = self._walk_body(stmt.orelse, set(tainted))
            tainted.update(body_tainted)
            tainted.update(else_tainted)
        elif isinstance(stmt, (ast.With, ast.AsyncWith)):
            for item in stmt.items:
                self._inspect_expression(item.context_expr, tainted)
            body_tainted = self._walk_body(stmt.body, set(tainted))
            tainted.update(body_tainted)
        elif isinstance(stmt, ast.Try):
            body_tainted = self._walk_body(stmt.body, set(tainted))
            tainted.update(body_tainted)
            for handler in stmt.handlers:
                h_tainted = self._walk_body(handler.body, set(tainted))
                tainted.update(h_tainted)
            else_tainted = self._walk_body(stmt.orelse, set(tainted))
            tainted.update(else_tainted)
            final_tainted = self._walk_body(stmt.finalbody, set(tainted))
            tainted.update(final_tainted)
        else:
            for child in ast.iter_child_nodes(stmt):
                if isinstance(child, ast.expr):
                    self._inspect_expression(child, tainted)

    # ── function / module driving ────────────────────────────────────────
    def _param_flow(self, func: ast.FunctionDef | ast.AsyncFunctionDef) -> tuple[set[int], set[str]]:
        """Return positional parameter indices and parameter names of *func* that reach a sink.

        This is the one level of interprocedural summary: run the intra-function
        analysis with every parameter treated as tainted, and see whether any
        sink fires. If it does, any caller passing attacker data into those
        positions is a real flow.
        """
        all_args = list(func.args.posonlyargs) + list(func.args.args)
        params = [arg.arg for arg in all_args]
        if not params:
            return set(), set()

        saved = (self.findings, self._reported, self._scopes)
        self.findings, self._reported = [], set()
        self._scopes = ["<module>", func.name]
        try:
            self._walk_body(func.body, set(params))
            reached = bool(self.findings)
        finally:
            self.findings, self._reported, self._scopes = saved

        if not reached:
            return set(), set()
        # Re-run per parameter to attribute the flow to specific positions.
        tainted_indices: set[int] = set()
        tainted_names: set[str] = set()
        for index, param in enumerate(params):
            saved_inner = (self.findings, self._reported)
            self.findings, self._reported = [], set()
            try:
                self._walk_body(func.body, {param})
                if self.findings:
                    tainted_indices.add(index)
                    tainted_names.add(param)
            finally:
                self.findings, self._reported = saved_inner
        return tainted_indices, tainted_names

    def visit(self, tree: ast.Module) -> list[DiagnosticFinding]:
        # Pass 1: which local functions forward a parameter into a sink?
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                indices, names = self._param_flow(node)
                if indices:
                    self._tainted_param_indices[node.name] = indices
                if names:
                    self._tainted_param_names[node.name] = names

        # Pass 2: intra-function flows plus call sites of the summarised functions.
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                self._scopes = ["<module>", node.name]
                self._walk_body(node.body, set())
            else:
                self._scopes = ["<module>"]
                self._handle(node, set())
        return self.findings


def taint_audit(source: str, filename: str = "<unknown>") -> list[DiagnosticFinding]:
    """Return findings for external input reaching a dangerous sink.

    Safe to call on anything: source that does not parse yields no findings
    (the parse error itself is reported by :mod:`lmtrust.heuristics`).
    """
    if not isinstance(source, str):
        raise TypeError(f"source must be a string, got {type(source).__name__}")
    if not source.strip():
        return []
    source = strip_bom(source)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", SyntaxWarning)
            tree = ast.parse(source, filename=filename)
    except SyntaxError:
        return []
    return _TaintAnalyser().visit(tree)
