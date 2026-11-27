"""diff.py — Git diff utilities for incremental analysis.

Provides functions to identify which files and functions changed between
a git reference and the current working tree.  Used by the ``--diff`` flag
in the CLI to limit LLM analysis to only the changed parts of a file.

Does NOT extract or cut code — the full source is always sent to the LLM.
The caller uses the returned function names to instruct the LLM to focus
only on those functions.
"""

from __future__ import annotations

import ast
import re
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover - import cycle guard, typing only
    from lmtrust.profile import LanguageProfile


# ── Public API ────────────────────────────────────────────────────────────────


def get_changed_files(
    ref: str = "HEAD",
    repo_dir: str | Path = ".",
    profile: LanguageProfile | None = None,
) -> list[Path]:
    """Return a list of changed source files since *ref*.

    Uses ``git diff --name-only --diff-filter=AM`` to find files that were
    added or modified.

    Args:
        ref: Git reference to compare against (e.g. ``"HEAD"``, ``"origin/main"``).
        repo_dir: Repository root directory.
        profile: Optional LanguageProfile. When provided, filters by
            ``profile.file_extension`` instead of hardcoded ``.py``.

    Returns:
        List of ``Path`` objects for changed source files (relative to *repo_dir*).
        Empty list if no changes or if git is unavailable.
    """
    file_ext = profile.file_extension if profile is not None else ".py"

    # Compare ref against the *working tree*, not against HEAD. `ref...HEAD` made
    # `lmtrust review` blind to every edit that had not been committed yet — the
    # normal state of a file while someone is working on it. `--against HEAD` now
    # means "what is different from the last commit", committed or not.
    try:
        result = _run_git(
            ["diff", "--name-only", "--diff-filter=AM", f"{ref}"],
            repo_dir,
        )
    except (FileNotFoundError, subprocess.CalledProcessError):
        try:
            result = _run_git(
                ["diff", "--name-only", "--diff-filter=AM", "4b825dc642cb6eb9a060e54bf8d69288fbee4904"],
                repo_dir,
            )
        except (FileNotFoundError, subprocess.CalledProcessError):
            return []

    files: list[Path] = []
    for line in result.stdout.strip().splitlines():
        line = line.strip()
        if line and line.endswith(file_ext):
            files.append(Path(line))

    # Also include untracked source files (not yet committed)
    try:
        untracked = _run_git(
            ["ls-files", "--others", "--exclude-standard", f"*{file_ext}"],
            repo_dir,
        )
        for line in untracked.stdout.strip().splitlines():
            line = line.strip()
            if line and line.endswith(file_ext):
                p = Path(line)
                if p not in files:
                    files.append(p)
    except (FileNotFoundError, subprocess.CalledProcessError):
        # Untracked files are a bonus on top of the committed diff above; if git
        # cannot list them, the committed changes are still a valid answer.
        pass

    return files


def get_changed_functions(
    file_path: str | Path,
    ref: str = "HEAD",
    repo_dir: str | Path | None = None,
    profile: LanguageProfile | None = None,
) -> list[str]:
    """Return names of functions/methods changed in *file_path* since *ref*.

    Algorithm:
      1. ``git diff <ref> -- <file>`` → unified diff
      2. Parse hunk headers (``@@ -old,count +new,count @@``) to get
         changed line numbers in the **new** version.
      3. Parse the current file (via profile or AST).
      4. For each changed line number, find which function/method contains it.
      5. Return unique function names.

    Edge cases:
      - New file (not in *ref*) → all functions returned.
      - File not tracked by git → all functions returned.
      - *ref* doesn't exist → all functions returned.
      - No changes → empty list.

    Args:
        file_path: Path to the source file.
        ref: Git reference to diff against.
        repo_dir: Repository root (auto-detected from *file_path* if None).
        profile: Optional LanguageProfile. When provided, uses
            ``profile.all_function_names()`` and
            ``profile.functions_containing_lines()`` instead of AST.

    Returns:
        Sorted list of unique function/method names.
    """
    file_path = Path(file_path)
    if repo_dir is None:
        repo_dir = _find_git_root(file_path)
    else:
        repo_dir = Path(repo_dir)

    # Helper: get all function names via profile or built-in
    def _all_names() -> list[str]:
        if profile is not None:
            source = file_path.read_text(encoding="utf-8-sig")
            return profile.all_function_names(source)
        return _all_function_names(file_path)

    # Helper: find functions containing lines via profile or built-in
    def _funcs_with_lines(lines: list[int]) -> list[str]:
        if profile is not None:
            source = file_path.read_text(encoding="utf-8-sig")
            return profile.functions_containing_lines(source, lines)
        return _functions_containing_lines(file_path, lines)

    # Get the diff
    try:
        result = _run_git(
            ["diff", "--unified=0", ref, "--", str(file_path)],
            repo_dir,
        )
    except (FileNotFoundError, subprocess.CalledProcessError):
        return _all_names()

    diff_text = result.stdout
    if not diff_text.strip():
        if not _is_git_tracked(file_path, repo_dir):
            return _all_names()
        return []

    if _is_new_file_diff(diff_text):
        return _all_names()

    changed_lines = _parse_hunk_new_lines(diff_text)
    if not changed_lines:
        return []

    return _funcs_with_lines(changed_lines)


# ── Internal helpers ─────────────────────────────────────────────────────────


def _run_git(args: list[str], cwd: str | Path) -> subprocess.CompletedProcess:
    """Run a git command and return the result."""
    return subprocess.run(
        ["git"] + args,
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=True,
    )


def _find_git_root(file_path: Path) -> Path:
    """Walk up from *file_path* to find the nearest ``.git`` directory."""
    current = file_path.resolve().parent if file_path.is_file() else file_path.resolve()
    for parent in [current] + list(current.parents):
        if (parent / ".git").exists():
            return parent
    return file_path.resolve().parent


def _is_git_tracked(file_path: Path, repo_dir: Path) -> bool:
    """Check if *file_path* is tracked by git in *repo_dir*.

    Uses ``git ls-files --error-unmatch`` to determine if the file is known
    to git. Returns False for untracked or new files.
    """
    try:
        result = subprocess.run(
            ["git", "ls-files", "--error-unmatch", str(file_path)],
            cwd=str(repo_dir),
            capture_output=True,
            text=True,
        )
        return result.returncode == 0
    except (FileNotFoundError, OSError):
        return False


def _is_new_file_diff(diff_text: str) -> bool:
    """Check if a diff represents a newly created file."""
    return bool(re.search(r"^new file mode", diff_text, re.MULTILINE))


def _parse_hunk_new_lines(diff_text: str) -> list[int]:
    """Parse unified diff hunk headers and return new-version line numbers.

    Hunk header format: ``@@ -old_start,old_count +new_start,new_count @@``

    With ``--unified=0``, each changed line appears as its own hunk, so
    we get precise line numbers without context lines.
    """
    lines: list[int] = []
    # Match: @@ -10,5 +12,3 @@  or  @@ -10 +12 @@
    hunk_re = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", re.MULTILINE)

    for match in hunk_re.finditer(diff_text):
        new_start = int(match.group(1))
        new_count = int(match.group(2)) if match.group(2) is not None else 1
        if new_count == 0:
            lines.append(max(1, new_start))
        else:
            for i in range(new_start, new_start + new_count):
                lines.append(i)

    return lines


def _all_function_names(file_path: Path) -> list[str]:
    """Return all top-level and method function names in a Python file."""
    try:
        source = file_path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return []

    try:
        tree = ast.parse(source, filename=str(file_path))
    except SyntaxError:
        return []

    return _collect_function_names(tree.body)


def _collect_function_names(
    body: list[ast.stmt],
    parent_name: str | None = None,
) -> list[str]:
    """Recursively collect function/method names from AST body.

    Methods inside classes are qualified as ``ClassName.method_name``.
    """
    names: list[str] = []
    for node in body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            name = f"{parent_name}.{node.name}" if parent_name else node.name
            names.append(name)
            # Recurse with the *qualified* name: using node.name dropped the outer
            # path, so a method of Outer.Inner was reported as `Inner.method`.
            names.extend(_collect_function_names(node.body, name))
        elif isinstance(node, ast.ClassDef):
            qualified = f"{parent_name}.{node.name}" if parent_name else node.name
            names.extend(_collect_function_names(node.body, qualified))
    return names


def _functions_containing_lines(file_path: Path, line_numbers: list[int]) -> list[str]:
    """Find which functions/methods contain the given line numbers.

    A function "contains" a line if the line falls within
    ``node.lineno`` and ``node.end_lineno`` (Python 3.8+).
    """
    try:
        source = file_path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return []

    try:
        tree = ast.parse(source, filename=str(file_path))
    except SyntaxError:
        return []

    line_set = set(line_numbers)
    found: set[str] = set()

    def _walk(body: list[ast.stmt], parent_name: str | None = None) -> None:
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                start = node.lineno
                end = getattr(node, "end_lineno", node.lineno)
                # Use qualified name if inside a class
                name = f"{parent_name}.{node.name}" if parent_name else node.name
                # Check if any changed line falls within this function
                if any(start <= ln <= end for ln in line_set):
                    found.add(name)
                # Recurse with the qualified name, or Outer.Inner.method collapses
                # to Inner.method.
                _walk(node.body, name)
            elif isinstance(node, ast.ClassDef):
                # Recurse into class body
                qualified = f"{parent_name}.{node.name}" if parent_name else node.name
                _walk(node.body, qualified)

    _walk(tree.body)
    return sorted(found)