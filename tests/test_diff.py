"""test_diff.py — Tests for incremental analysis (diff.py).

Tests use a real temporary git repository to verify git diff parsing,
function detection, and edge cases (new files, no changes, syntax errors).
"""

from __future__ import annotations

import subprocess
import textwrap
from pathlib import Path

import pytest

from lmtrust.analyze import _build_user_prompt, analyze_source
from lmtrust.diff import (
    _all_function_names,
    _functions_containing_lines,
    _is_new_file_diff,
    _parse_hunk_new_lines,
    get_changed_files,
    get_changed_functions,
)

# ── Fixtures ───────────────────────────────────────────────────────────────


@pytest.fixture
def git_repo(tmp_path):
    """Create a temporary git repository with an initial commit."""
    repo = tmp_path / "repo"
    repo.mkdir()

    # Initialize git
    subprocess.run(["git", "init"], cwd=str(repo), capture_output=True, check=True)
    subprocess.run(
        ["git", "config", "user.email", "test@test.com"],
        cwd=str(repo), capture_output=True, check=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Test"],
        cwd=str(repo), capture_output=True, check=True,
    )

    # Create an initial Python file
    src = repo / "src"
    src.mkdir()
    module = src / "module.py"
    module.write_text(textwrap.dedent("""\
        def foo(x):
            return x + 1

        def bar(y):
            return y * 2

        class Calculator:
            def add(self, a, b):
                return a + b

            def multiply(self, a, b):
                return a * b
        """), encoding="utf-8")

    # Initial commit
    subprocess.run(["git", "add", "."], cwd=str(repo), capture_output=True, check=True)
    subprocess.run(
        ["git", "commit", "-m", "initial"],
        cwd=str(repo), capture_output=True, check=True,
    )

    return repo


def _modify_and_commit(repo: Path, filename: str, content: str, msg: str = "change"):
    """Write content to a file and commit it."""
    path = repo / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=str(repo), capture_output=True, check=True)
    subprocess.run(
        ["git", "commit", "-m", msg],
        cwd=str(repo), capture_output=True, check=True,
    )


# ── L0: Smoke ────────────────────────────────────────────────────────────────


class TestSmoke:
    """L0: Basic functionality — does it run at all?"""

    def test_get_changed_files_returns_list(self, git_repo):
        """get_changed_files should return a list (possibly empty)."""
        result = get_changed_files(ref="HEAD", repo_dir=git_repo)
        assert isinstance(result, list)

    def test_get_changed_functions_returns_list(self, git_repo):
        """get_changed_functions should return a list."""
        result = get_changed_functions(
            git_repo / "src" / "module.py", ref="HEAD", repo_dir=git_repo,
        )
        assert isinstance(result, list)


# ── L1: Contract ────────────────────────────────────────────────────────────


class TestContract:
    """L1: Does it return what it promises?"""

    def test_no_changes_returns_empty(self, git_repo):
        """No changes since HEAD → empty list."""
        result = get_changed_functions(
            git_repo / "src" / "module.py", ref="HEAD", repo_dir=git_repo,
        )
        assert result == []

    def test_changed_function_detected(self, git_repo):
        """Modify foo() → get_changed_functions returns ['foo']."""
        module = git_repo / "src" / "module.py"
        module.write_text(textwrap.dedent("""\
            def foo(x):
                return x + 10  # changed line

            def bar(y):
                return y * 2

            class Calculator:
                def add(self, a, b):
                    return a + b

                def multiply(self, a, b):
                    return a * b
            """), encoding="utf-8")

        result = get_changed_functions(
            module, ref="HEAD", repo_dir=git_repo,
        )
        assert "foo" in result
        # bar should NOT be in the result — it wasn't changed
        assert "bar" not in result

    def test_changed_method_in_class_detected(self, git_repo):
        """Modify Calculator.add → get_changed_functions returns ['Calculator.add']."""
        module = git_repo / "src" / "module.py"
        module.write_text(textwrap.dedent("""\
            def foo(x):
                return x + 1

            def bar(y):
                return y * 2

            class Calculator:
                def add(self, a, b):
                    return a + b + 100  # changed line

                def multiply(self, a, b):
                    return a * b
            """), encoding="utf-8")

        result = get_changed_functions(
            module, ref="HEAD", repo_dir=git_repo,
        )
        assert "Calculator.add" in result
        assert "Calculator.multiply" not in result

    def test_multiple_functions_changed(self, git_repo):
        """Modify both foo and bar → both detected."""
        module = git_repo / "src" / "module.py"
        module.write_text(textwrap.dedent("""\
            def foo(x):
                return x + 10  # changed

            def bar(y):
                return y * 20  # changed

            class Calculator:
                def add(self, a, b):
                    return a + b

                def multiply(self, a, b):
                    return a * b
            """), encoding="utf-8")

        result = get_changed_functions(
            module, ref="HEAD", repo_dir=git_repo,
        )
        assert "foo" in result
        assert "bar" in result
        assert "Calculator.add" not in result

    def test_new_file_returns_all_functions(self, git_repo):
        """Add a new file → all functions returned."""
        new_file = git_repo / "src" / "new_module.py"
        new_file.write_text(textwrap.dedent("""\
            def alpha():
                return 1

            def beta():
                return 2

            class MyClass:
                def method(self):
                    return 3
            """), encoding="utf-8")

        result = get_changed_functions(
            new_file, ref="HEAD", repo_dir=git_repo,
        )
        assert "alpha" in result
        assert "beta" in result
        assert "MyClass.method" in result

    def test_committed_new_file_diff_returns_all_functions(self, git_repo):
        """Committed new file diff against parent commit triggers _is_new_file_diff."""
        new_file = git_repo / "src" / "staged_module.py"
        new_file.write_text(textwrap.dedent("""\
            def staged_one():
                return 10
            def staged_two():
                return 20
        """), encoding="utf-8")
        subprocess.run(["git", "add", "."], cwd=str(git_repo), capture_output=True, check=True)
        subprocess.run(["git", "commit", "-m", "add staged_module"], cwd=str(git_repo), capture_output=True, check=True)

        result = get_changed_functions(new_file, ref="HEAD~1", repo_dir=git_repo)
        assert isinstance(result, list)
        assert result == ["staged_one", "staged_two"]

    def test_get_changed_files_detects_py_files(self, git_repo):
        """get_changed_files returns only .py files."""
        # Add a new Python file and a text file
        (git_repo / "src" / "new.py").write_text("x = 1\n", encoding="utf-8")
        (git_repo / "README.md").write_text("# Test\n", encoding="utf-8")

        result = get_changed_files(ref="HEAD", repo_dir=git_repo)
        py_files = [f for f in result if f.suffix == ".py"]
        assert len(py_files) >= 1
        # No .md files
        assert all(f.suffix == ".py" for f in result)


# ── L2: Boundary ────────────────────────────────────────────────────────────


class TestBoundary:
    """L2: Edge cases and boundary conditions."""

    def test_empty_file(self, git_repo):
        """Replace file with empty content → functions detected (all removed)."""
        module = git_repo / "src" / "module.py"
        module.write_text("", encoding="utf-8")

        result = get_changed_functions(
            module, ref="HEAD", repo_dir=git_repo,
        )
        # Empty file has no functions
        assert result == []

    def test_file_with_syntax_error(self, git_repo):
        """File with syntax error → _all_function_names returns empty."""
        module = git_repo / "src" / "module.py"
        module.write_text("def broken(:\n", encoding="utf-8")

        # Should not raise — returns empty list
        result = get_changed_functions(
            module, ref="HEAD", repo_dir=git_repo,
        )
        assert isinstance(result, list)

    def test_nonexistent_ref_returns_all_functions(self, git_repo):
        """Nonexistent ref → fallback to all functions."""
        module = git_repo / "src" / "module.py"
        result = get_changed_functions(
            module, ref="nonexistent-ref-xyz", repo_dir=git_repo,
        )
        # Should return all function names (fallback behavior)
        assert "foo" in result
        assert "bar" in result

    def test_nonexistent_file(self, tmp_path):
        """Nonexistent file → empty list, no crash."""
        result = get_changed_functions(tmp_path / "does_not_exist.py")
        assert result == []

    def test_no_git_repo(self, tmp_path):
        """File outside git repo → empty list (git command fails)."""
        module = tmp_path / "standalone.py"
        module.write_text("def foo():\n    return 1\n", encoding="utf-8")
        result = get_changed_functions(module)
        # No git → returns all functions as fallback
        assert "foo" in result


# ── L4: Adversarial ─────────────────────────────────────────────────────────


class TestAdversarial:
    """L4: Adversarial tests — corruption, injection, unusual inputs."""

    def test_untracked_file_returns_all_functions(self, git_repo):
        """Untracked file (never committed) → all functions returned."""
        new_file = git_repo / "src" / "untracked.py"
        new_file.write_text(textwrap.dedent("""\
            def untracked_func():
                return 42
            """), encoding="utf-8")

        result = get_changed_functions(
            new_file, ref="HEAD", repo_dir=git_repo,
        )
        assert "untracked_func" in result

    def test_hunk_parser_handles_single_line_hunks(self):
        """--unified=0 produces single-line hunks: @@ -10 +10 @@."""
        diff = "--- a/file.py\n+++ b/file.py\n@@ -10 +10 @@\n-def foo():\n+def foo():\n"
        lines = _parse_hunk_new_lines(diff)
        assert 10 in lines

    def test_hunk_parser_handles_multi_line_hunks(self):
        """Hunks with count: @@ -10,3 +12,3 @@."""
        diff = "--- a/file.py\n+++ b/file.py\n@@ -10,3 +12,3 @@\n context\n-old\n+new\n context\n"
        lines = _parse_hunk_new_lines(diff)
        assert 12 in lines
        assert 13 in lines
        assert 14 in lines

    def test_hunk_parser_handles_deletion_hunk(self):
        """Hunk with +N,0 maps to line N."""
        diff = "@@ -25,5 +20,0 @@\n-line\n"
        lines = _parse_hunk_new_lines(diff)
        assert lines == [20]

    def test_hunk_parser_handles_start_deletion(self):
        """Deletion at line 0 maps to line 1."""
        diff = "@@ -1,5 +0,0 @@\n-line\n"
        lines = _parse_hunk_new_lines(diff)
        assert lines == [1]

    def test_get_changed_functions_returns_empty_list_on_unmatched_diff(self, git_repo):
        """When diff has no hunk lines, return empty list []."""
        module = git_repo / "src" / "module.py"
        # Monkeypatch git diff output to have header without valid hunks
        import lmtrust.diff as diff_mod
        orig = diff_mod._run_git
        try:
            class DummyResult:
                stdout = "diff --git a/src/module.py b/src/module.py\nindex 1234..5678 100644\n"
            diff_mod._run_git = lambda *a, **k: DummyResult()
            res = get_changed_functions(module, ref="HEAD", repo_dir=git_repo)
            assert res == []
            assert isinstance(res, list)
        finally:
            diff_mod._run_git = orig

    def test_is_new_file_diff_detects_new_file(self):
        """Diff with 'new file mode' is detected as new file."""
        diff = "diff --git a/file.py b/file.py\nnew file mode 100644\n--- /dev/null\n+++ b/file.py\n"
        assert _is_new_file_diff(diff) is True

    def test_is_new_file_diff_rejects_modified_file(self):
        """Diff without 'new file mode' is NOT a new file."""
        diff = "diff --git a/file.py b/file.py\n--- a/file.py\n+++ b/file.py\n"
        assert _is_new_file_diff(diff) is False


# ── L9: Negative Space ──────────────────────────────────────────────────────


class TestNegativeSpace:
    """L9: What should NOT happen?"""

    def test_deleted_function_not_in_result(self, git_repo):
        """If a function is deleted, it should NOT appear in results."""
        module = git_repo / "src" / "module.py"
        module.write_text(textwrap.dedent("""\
            def foo(x):
                return x + 1

            class Calculator:
                def add(self, a, b):
                    return a + b

                def multiply(self, a, b):
                    return a * b
            """), encoding="utf-8")
        # bar was deleted
        result = get_changed_functions(
            module, ref="HEAD", repo_dir=git_repo,
        )
        assert "bar" not in result

    def test_all_function_names_on_empty_file(self, tmp_path):
        """Empty file → no function names."""
        f = tmp_path / "empty.py"
        f.write_text("", encoding="utf-8")
        assert _all_function_names(f) == []

    def test_all_function_names_on_syntax_error(self, tmp_path):
        """Syntax error → empty list, no exception."""
        f = tmp_path / "broken.py"
        f.write_text("def broken(:\n", encoding="utf-8")
        assert _all_function_names(f) == []

    def test_functions_containing_lines_empty_file(self, tmp_path):
        """Empty file with line numbers → empty list."""
        f = tmp_path / "empty.py"
        f.write_text("", encoding="utf-8")
        assert _functions_containing_lines(f, [1, 2, 3]) == []


# ── _build_user_prompt with functions parameter ─────────────────────────────


class TestBuildUserPrompt:
    """Tests for the functions parameter in _build_user_prompt and analyze_source."""

    def test_prompt_without_functions(self):
        """Without functions parameter — no focus instruction."""
        prompt = _build_user_prompt("x = 1", "test.py")
        assert "IMPORTANT" not in prompt
        assert "Analyze ONLY" not in prompt

    def test_prompt_with_functions(self):
        """With functions parameter — focus instruction present."""
        prompt = _build_user_prompt("x = 1", "test.py", functions=["foo", "bar"])
        assert "IMPORTANT" in prompt
        assert "foo" in prompt
        assert "bar" in prompt
        assert "Analyze ONLY" in prompt

    def test_prompt_with_empty_functions_list(self):
        """Empty functions list — no focus instruction (falsy)."""
        prompt = _build_user_prompt("x = 1", "test.py", functions=[])
        assert "IMPORTANT" not in prompt

    def test_analyze_source_passes_functions_to_prompt(self):
        """analyze_source with functions= passes the instruction to the provider."""
        captured_prompt = []

        def fake_provider(system_prompt, user_prompt):
            captured_prompt.append(user_prompt)
            return '{"assumptions": [], "invariants": []}'

        from lmtrust.analyze import CallableProvider
        provider = CallableProvider(fake_provider)

        analyze_source("x = 1", filename="test.py", provider=provider,
                       functions=["calculate_damage"])

        assert len(captured_prompt) == 1
        assert "calculate_damage" in captured_prompt[0]
        assert "Analyze ONLY" in captured_prompt[0]

    def test_analyze_source_without_functions_no_instruction(self):
        """analyze_source without functions — no focus instruction."""
        captured_prompt = []

        def fake_provider(system_prompt, user_prompt):
            captured_prompt.append(user_prompt)
            return '{"assumptions": [], "invariants": []}'

        from lmtrust.analyze import CallableProvider
        provider = CallableProvider(fake_provider)

        analyze_source("x = 1", filename="test.py", provider=provider)

        assert len(captured_prompt) == 1
        assert "Analyze ONLY" not in captured_prompt[0]

    def test_analyze_file_passes_functions(self, tmp_path):
        """analyze_file with functions= passes through to analyze_source."""
        f = tmp_path / "module.py"
        f.write_text("def foo():\n    return 1\n", encoding="utf-8")

        captured_prompt = []

        def fake_provider(system_prompt, user_prompt):
            captured_prompt.append(user_prompt)
            return '{"assumptions": [], "invariants": []}'

        from lmtrust.analyze import CallableProvider
        provider = CallableProvider(fake_provider)

        from lmtrust.analyze import analyze_file
        analyze_file(f, provider=provider, functions=["foo"])

        assert "foo" in captured_prompt[0]
        assert "Analyze ONLY" in captured_prompt[0]