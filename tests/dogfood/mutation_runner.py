"""tests/dogfood/mutation_runner.py — AST-based Python Mutation Testing Engine.

Used for rigorous dogfooding of LMTrust on its own codebase.
Generates systematic mutations across Python AST nodes (comparison, arithmetic,
boolean, unary, boundary, return value, branch conditions) and verifies if
LMTrust test suites kill the mutants.
"""

from __future__ import annotations

import ast
import copy
import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Generator


# ── Mutation definition ───────────────────────────────────────────────────────


@dataclass
class Mutant:
    id: int
    module_path: str
    lineno: int
    col_offset: int
    operator_type: str
    original_snippet: str
    mutated_snippet: str
    mutated_code: str
    status: str = "PENDING"  # KILLED, SURVIVED, TIMEOUT, ERROR
    failure_message: str = ""
    duration_s: float = 0.0


@dataclass
class MutationReport:
    module: str
    total: int = 0
    killed: int = 0
    survived: int = 0
    timeout: int = 0
    error: int = 0
    kill_score: float = 0.0
    mutants: list[Mutant] = field(default_factory=list)
    duration_s: float = 0.0

    def __post_init__(self):
        self.recompute()

    def recompute(self):
        self.total = len(self.mutants)
        self.killed = sum(1 for m in self.mutants if m.status == "KILLED")
        self.survived = sum(1 for m in self.mutants if m.status == "SURVIVED")
        self.timeout = sum(1 for m in self.mutants if m.status == "TIMEOUT")
        self.error = sum(1 for m in self.mutants if m.status == "ERROR")
        effective_total = self.killed + self.survived + self.timeout
        if effective_total > 0:
            # Timeouts are considered killed (infinite loops caught by timeout)
            self.kill_score = (self.killed + self.timeout) / effective_total
        else:
            self.kill_score = 0.0

    @property
    def rating(self) -> str:
        if self.kill_score >= 0.85:
            return "excellent"
        elif self.kill_score >= 0.65:
            return "good"
        elif self.kill_score >= 0.50:
            return "acceptable"
        return "weak"

    def summary(self) -> str:
        pct = self.kill_score * 100
        return (
            f"Module: {self.module} | Total: {self.total} | Killed: {self.killed} | "
            f"Survived: {self.survived} | Timeout: {self.timeout} | "
            f"Kill Score: {pct:.1f}% ({self.rating})"
        )


# ── AST Mutation Operators ────────────────────────────────────────────────────


# Comparison operators: swap with complementary/boundary operators
_CMP_OPS_MAP: dict[type[ast.cmpop], list[type[ast.cmpop]]] = {
    ast.Eq: [ast.NotEq],
    ast.NotEq: [ast.Eq],
    ast.Lt: [ast.LtE, ast.GtE],
    ast.LtE: [ast.Lt, ast.Gt],
    ast.Gt: [ast.GtE, ast.LtE],
    ast.GtE: [ast.Gt, ast.Lt],
    ast.In: [ast.NotIn],
    ast.NotIn: [ast.In],
    ast.Is: [ast.IsNot],
    ast.IsNot: [ast.Is],
}

# Binary arithmetic operators
_BIN_OPS_MAP: dict[type[ast.operator], list[type[ast.operator]]] = {
    ast.Add: [ast.Sub],
    ast.Sub: [ast.Add],
    ast.Mult: [ast.FloorDiv],
    ast.Div: [ast.Mult],
    ast.FloorDiv: [ast.Mult],
    ast.Mod: [ast.Add],
}

# Boolean operators
_BOOL_OPS_MAP: dict[type[ast.boolop], list[type[ast.boolop]]] = {
    ast.And: [ast.Or],
    ast.Or: [ast.And],
}


class MutationCollector(ast.NodeVisitor):
    """Scans an AST and yields AST mutation candidates."""

    def __init__(self, source_code: str, module_path: str):
        self.source_code = source_code
        self.module_path = module_path
        self.mutations: list[Mutant] = []
        self._counter = 0

    def collect(self) -> list[Mutant]:
        try:
            tree = ast.parse(self.source_code)
        except SyntaxError:
            return []
        self._generate_mutations(tree)
        return self.mutations

    def _generate_mutations(self, tree: ast.AST):
        # Walk and collect all mutations
        for node in ast.walk(tree):
            # 1. Compare mutations (e.g. == -> !=, < -> <=)
            if isinstance(node, ast.Compare):
                for i, op in enumerate(node.ops):
                    op_type = type(op)
                    if op_type in _CMP_OPS_MAP:
                        for repl_op_cls in _CMP_OPS_MAP[op_type]:
                            self._record_compare_mutation(tree, node, i, repl_op_cls)

            # 2. BinOp mutations (e.g. + -> -, * -> /)
            elif isinstance(node, ast.BinOp):
                op_type = type(node.op)
                if op_type in _BIN_OPS_MAP:
                    for repl_op_cls in _BIN_OPS_MAP[op_type]:
                        self._record_binop_mutation(tree, node, repl_op_cls)

            # 3. BoolOp mutations (e.g. and -> or)
            elif isinstance(node, ast.BoolOp):
                op_type = type(node.op)
                if op_type in _BOOL_OPS_MAP:
                    for repl_op_cls in _BOOL_OPS_MAP[op_type]:
                        self._record_boolop_mutation(tree, node, repl_op_cls)

            # 4. UnaryOp mutations (not x -> x)
            elif isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
                self._record_unary_not_mutation(tree, node)

            # 5. Constant mutations (True <-> False, numbers 0 <-> 1)
            elif isinstance(node, ast.Constant):
                if isinstance(node.value, bool):
                    self._record_bool_const_mutation(tree, node)
                elif isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
                    if node.value == 0:
                        self._record_const_num_mutation(tree, node, 1)
                    elif node.value == 1:
                        self._record_const_num_mutation(tree, node, 0)

            # 6. Return mutations (return x -> return None / not x)
            elif isinstance(node, ast.Return) and node.value is not None:
                self._record_return_none_mutation(tree, node)

            # 7. If test inversion: if x: -> if not (x):
            elif isinstance(node, ast.If):
                self._record_if_test_mutation(tree, node)

    def _clone_tree(self, tree: ast.AST) -> ast.AST:
        return copy.deepcopy(tree)

    def _find_matching_node(self, tree: ast.AST, target: ast.AST) -> ast.AST | None:
        target_line = getattr(target, "lineno", None)
        target_col = getattr(target, "col_offset", None)
        target_type = type(target)

        for node in ast.walk(tree):
            if type(node) is target_type:
                if (
                    getattr(node, "lineno", None) == target_line
                    and getattr(node, "col_offset", None) == target_col
                ):
                    return node
        return None

    def _record_compare_mutation(
        self, root: ast.AST, node: ast.Compare, idx: int, repl_cls: type[ast.cmpop]
    ):
        cloned = self._clone_tree(root)
        target = self._find_matching_node(cloned, node)
        if target and isinstance(target, ast.Compare) and idx < len(target.ops):
            orig_snippet = ast.unparse(target)
            target.ops[idx] = repl_cls()
            ast.fix_missing_locations(cloned)
            mut_code = ast.unparse(cloned)
            mut_snippet = ast.unparse(target)
            self._add_mutant(
                node,
                f"Compare {type(node.ops[idx]).__name__} -> {repl_cls.__name__}",
                orig_snippet,
                mut_snippet,
                mut_code,
            )

    def _record_binop_mutation(
        self, root: ast.AST, node: ast.BinOp, repl_cls: type[ast.operator]
    ):
        cloned = self._clone_tree(root)
        target = self._find_matching_node(cloned, node)
        if target and isinstance(target, ast.BinOp):
            orig_snippet = ast.unparse(target)
            target.op = repl_cls()
            ast.fix_missing_locations(cloned)
            mut_code = ast.unparse(cloned)
            mut_snippet = ast.unparse(target)
            self._add_mutant(
                node,
                f"BinOp {type(node.op).__name__} -> {repl_cls.__name__}",
                orig_snippet,
                mut_snippet,
                mut_code,
            )

    def _record_boolop_mutation(
        self, root: ast.AST, node: ast.BoolOp, repl_cls: type[ast.boolop]
    ):
        cloned = self._clone_tree(root)
        target = self._find_matching_node(cloned, node)
        if target and isinstance(target, ast.BoolOp):
            orig_snippet = ast.unparse(target)
            target.op = repl_cls()
            ast.fix_missing_locations(cloned)
            mut_code = ast.unparse(cloned)
            mut_snippet = ast.unparse(target)
            self._add_mutant(
                node,
                f"BoolOp {type(node.op).__name__} -> {repl_cls.__name__}",
                orig_snippet,
                mut_snippet,
                mut_code,
            )

    def _record_unary_not_mutation(self, root: ast.AST, node: ast.UnaryOp):
        cloned = self._clone_tree(root)
        target = self._find_matching_node(cloned, node)
        if target and isinstance(target, ast.UnaryOp):
            orig_snippet = ast.unparse(target)
            # Replace UnaryOp(Not, operand) with operand
            parent_and_field = self._find_parent(cloned, target)
            if parent_and_field:
                parent, field_name, idx = parent_and_field
                self._replace_child(parent, field_name, idx, target.operand)
                ast.fix_missing_locations(cloned)
                mut_code = ast.unparse(cloned)
                mut_snippet = ast.unparse(target.operand)
                self._add_mutant(
                    node,
                    "Remove 'not' operator",
                    orig_snippet,
                    mut_snippet,
                    mut_code,
                )

    def _record_bool_const_mutation(self, root: ast.AST, node: ast.Constant):
        cloned = self._clone_tree(root)
        target = self._find_matching_node(cloned, node)
        if target and isinstance(target, ast.Constant):
            orig_snippet = ast.unparse(target)
            target.value = not target.value
            ast.fix_missing_locations(cloned)
            mut_code = ast.unparse(cloned)
            mut_snippet = ast.unparse(target)
            self._add_mutant(
                node,
                f"Constant {orig_snippet} -> {mut_snippet}",
                orig_snippet,
                mut_snippet,
                mut_code,
            )

    def _record_const_num_mutation(self, root: ast.AST, node: ast.Constant, new_val: int):
        cloned = self._clone_tree(root)
        target = self._find_matching_node(cloned, node)
        if target and isinstance(target, ast.Constant):
            orig_snippet = ast.unparse(target)
            target.value = new_val
            ast.fix_missing_locations(cloned)
            mut_code = ast.unparse(cloned)
            mut_snippet = ast.unparse(target)
            self._add_mutant(
                node,
                f"Constant Number {orig_snippet} -> {new_val}",
                orig_snippet,
                mut_snippet,
                mut_code,
            )

    def _record_return_none_mutation(self, root: ast.AST, node: ast.Return):
        cloned = self._clone_tree(root)
        target = self._find_matching_node(cloned, node)
        if target and isinstance(target, ast.Return):
            orig_snippet = ast.unparse(target)
            target.value = ast.Constant(value=None)
            ast.fix_missing_locations(cloned)
            mut_code = ast.unparse(cloned)
            mut_snippet = ast.unparse(target)
            self._add_mutant(
                node,
                "Return value -> None",
                orig_snippet,
                mut_snippet,
                mut_code,
            )

    def _record_if_test_mutation(self, root: ast.AST, node: ast.If):
        cloned = self._clone_tree(root)
        target = self._find_matching_node(cloned, node)
        if target and isinstance(target, ast.If):
            orig_snippet = f"if {ast.unparse(target.test)}:"
            # Invert: test -> not (test)
            target.test = ast.UnaryOp(op=ast.Not(), operand=target.test)
            ast.fix_missing_locations(cloned)
            mut_code = ast.unparse(cloned)
            mut_snippet = f"if {ast.unparse(target.test)}:"
            self._add_mutant(
                node,
                "Invert If condition",
                orig_snippet,
                mut_snippet,
                mut_code,
            )

    def _find_parent(
        self, root: ast.AST, target: ast.AST
    ) -> tuple[ast.AST, str, int | None] | None:
        for node in ast.walk(root):
            for field_name, value in ast.iter_fields(node):
                if isinstance(value, list):
                    for i, item in enumerate(value):
                        if item is target:
                            return node, field_name, i
                elif value is target:
                    return node, field_name, None
        return None

    def _replace_child(
        self, parent: ast.AST, field_name: str, idx: int | None, new_child: ast.AST
    ):
        if idx is not None:
            getattr(parent, field_name)[idx] = new_child
        else:
            setattr(parent, field_name, new_child)

    def _add_mutant(
        self,
        node: ast.AST,
        operator_type: str,
        orig_snippet: str,
        mut_snippet: str,
        mutated_code: str,
    ):
        self._counter += 1
        lineno = getattr(node, "lineno", 1)
        col = getattr(node, "col_offset", 0)
        self.mutations.append(
            Mutant(
                id=self._counter,
                module_path=self.module_path,
                lineno=lineno,
                col_offset=col,
                operator_type=operator_type,
                original_snippet=orig_snippet,
                mutated_snippet=mut_snippet,
                mutated_code=mutated_code,
            )
        )


def collect_mutations_for_file(file_path: str | Path) -> list[Mutant]:
    """Parse a file and generate all possible AST mutants."""
    p = Path(file_path)
    source = p.read_text(encoding="utf-8")
    collector = MutationCollector(source, str(p))
    return collector.collect()


# ── Execution Harness ────────────────────────────────────────────────────────


def run_mutation_test(
    module_path: str | Path,
    test_paths: list[str | Path],
    timeout_s: float = 15.0,
    max_mutants: int | None = None,
    verbose: bool = False,
) -> MutationReport:
    """Run mutation testing on a given module against specified test files.

    Safely swaps file content in place, runs pytest, and restores original.
    """
    mod_path = Path(module_path).resolve()
    original_code = mod_path.read_text(encoding="utf-8")
    mutants = collect_mutations_for_file(mod_path)

    if max_mutants and len(mutants) > max_mutants:
        # Sample evenly across lines
        step = max(1, len(mutants) // max_mutants)
        mutants = mutants[::step][:max_mutants]

    report = MutationReport(module=mod_path.name, mutants=mutants)
    start_total = time.time()

    # Find project root (directory containing pyproject.toml or src/)
    project_root = mod_path.parent
    while project_root.parent != project_root:
        if (project_root / "pyproject.toml").exists() or (project_root / "src").is_dir():
            break
        project_root = project_root.parent

    # Resolve test paths
    abs_test_paths = []
    for p in test_paths:
        t_path = Path(p)
        if not t_path.is_absolute():
            t_path = (project_root / t_path).resolve()
        abs_test_paths.append(str(t_path))

    # Pre-test on original to ensure baseline passes
    test_args = [sys.executable, "-m", "pytest", "-q", "-o", "addopts="] + abs_test_paths
    baseline = subprocess.run(
        test_args,
        capture_output=True,
        text=True,
        cwd=str(project_root),
        timeout=30.0,
    )
    if baseline.returncode != 0:
        # Baseline tests are failing!
        report.error = len(mutants)
        for m in mutants:
            m.status = "ERROR"
            m.failure_message = f"Baseline tests failed before mutation: {baseline.stderr or baseline.stdout}"
        report.recompute()
        return report

    try:
        for idx, mutant in enumerate(mutants, 1):
            t0 = time.time()
            # 1. Write mutated code to module
            mod_path.write_text(mutant.mutated_code, encoding="utf-8")

            # 2. Run pytest on mutated module
            try:
                res = subprocess.run(
                    test_args,
                    capture_output=True,
                    text=True,
                    timeout=timeout_s,
                    cwd=str(project_root),
                )
                dur = time.time() - t0
                mutant.duration_s = dur

                # If pytest returned non-zero (tests failed or errored out) -> KILLED!
                if res.returncode != 0:
                    mutant.status = "KILLED"
                else:
                    # Tests passed -> SURVIVED!
                    mutant.status = "SURVIVED"
                    if verbose:
                        print(
                            f"  [SURVIVED #{mutant.id}] L{mutant.lineno}: "
                            f"{mutant.original_snippet} -> {mutant.mutated_snippet}"
                        )
            except subprocess.TimeoutExpired:
                dur = time.time() - t0
                mutant.duration_s = dur
                mutant.status = "TIMEOUT"
            except Exception as ex:
                dur = time.time() - t0
                mutant.duration_s = dur
                mutant.status = "ERROR"
                mutant.failure_message = str(ex)

    finally:
        # Always restore original file!
        mod_path.write_text(original_code, encoding="utf-8")

    report.duration_s = time.time() - start_total
    report.recompute()
    return report
