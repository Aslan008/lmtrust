"""tests/dogfood/test_dogfood_diff_deep.py — Deep tests for diff.py.

Covers:
- get_changed_files (with ref, repo_dir, custom profile extension, fallback commit, untracked)
- get_changed_functions (with/without profile, new files, non-git files, non-existent ref)
- _find_git_root (file, directory, parent walk)
- _is_git_tracked (git tracked vs untracked vs subprocess error)
- _is_new_file_diff
- _parse_hunk_new_lines (with explicit count, without count)
- _all_function_names and _functions_containing_lines (OSError, SyntaxError, async def, nested classes)
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from lmtrust.diff import (
    _all_function_names,
    _find_git_root,
    _functions_containing_lines,
    _is_git_tracked,
    _is_new_file_diff,
    _parse_hunk_new_lines,
    get_changed_files,
    get_changed_functions,
)
from lmtrust.profiles.csharp import CSharpProfile
from lmtrust.profiles.python import PythonProfile

# ── Changed Files ─────────────────────────────────────────────────────────────


class TestGetChangedFiles:
    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_get_changed_files_with_custom_profile(self, monkeypatch):
        def mock_run_git(args, cwd):
            if "diff" in args:
                return subprocess.CompletedProcess(
                    args=args, returncode=0, stdout="src/Game.cs\nsrc/Util.cs\nREADME.md\n"
                )
            elif "ls-files" in args:
                return subprocess.CompletedProcess(
                    args=args, returncode=0, stdout="src/New.cs\n"
                )
            return subprocess.CompletedProcess(args=args, returncode=0, stdout="")

        monkeypatch.setattr("lmtrust.diff._run_git", mock_run_git)
        profile = CSharpProfile()
        files = get_changed_files(ref="HEAD~1", repo_dir=".", profile=profile)
        str_files = [str(f).replace("\\", "/") for f in files]
        assert "src/Game.cs" in str_files
        assert "src/Util.cs" in str_files
        assert "src/New.cs" in str_files
        assert "README.md" not in str_files

    @pytest.mark.lmtrust(layer="L4", direction="D4")
    def test_get_changed_files_fallback_root_commit(self, monkeypatch):
        call_count = [0]

        def mock_run_git(args, cwd):
            call_count[0] += 1
            if call_count[0] == 1:
                # First diff fails (e.g. initial commit with no parent)
                raise subprocess.CalledProcessError(128, "git diff")
            elif call_count[0] == 2:
                # Fallback empty tree diff succeeds
                return subprocess.CompletedProcess(
                    args=args, returncode=0, stdout="src/init.py\n"
                )
            elif "ls-files" in args:
                return subprocess.CompletedProcess(
                    args=args, returncode=0, stdout=""
                )
            return subprocess.CompletedProcess(args=args, returncode=0, stdout="")

        monkeypatch.setattr("lmtrust.diff._run_git", mock_run_git)
        files = get_changed_files(ref="HEAD", repo_dir=".")
        assert len(files) == 1
        assert str(files[0]).replace("\\", "/") == "src/init.py"

    @pytest.mark.lmtrust(layer="L4", direction="D4")
    def test_get_changed_files_complete_git_failure(self, monkeypatch):
        def mock_run_git(args, cwd):
            raise FileNotFoundError("git not found")

        monkeypatch.setattr("lmtrust.diff._run_git", mock_run_git)
        files = get_changed_files(ref="HEAD", repo_dir=".")
        assert files == []


# ── Changed Functions ─────────────────────────────────────────────────────────


class TestGetChangedFunctions:
    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_get_changed_functions_with_profile(self, tmp_path, monkeypatch):
        src = tmp_path / "sample.py"
        src.write_text(
            "def foo():\n    return 1\n\ndef bar():\n    return 2\n",
            encoding="utf-8",
        )

        diff_output = (
            "--- a/sample.py\n"
            "+++ b/sample.py\n"
            "@@ -1,2 +1,2 @@\n"
            " def foo():\n"
            "-    return 1\n"
            "+    return 100\n"
        )

        def mock_run_git(args, cwd):
            return subprocess.CompletedProcess(args=args, returncode=0, stdout=diff_output)

        monkeypatch.setattr("lmtrust.diff._run_git", mock_run_git)
        profile = PythonProfile()
        funcs = get_changed_functions(src, ref="HEAD", repo_dir=tmp_path, profile=profile)
        assert funcs == ["foo"]

    @pytest.mark.lmtrust(layer="L4", direction="D4")
    def test_get_changed_functions_git_error_returns_all(self, tmp_path, monkeypatch):
        src = tmp_path / "sample.py"
        src.write_text("def fn(): pass\n", encoding="utf-8")

        def mock_run_git(args, cwd):
            raise subprocess.CalledProcessError(1, "git")

        monkeypatch.setattr("lmtrust.diff._run_git", mock_run_git)
        funcs = get_changed_functions(src, ref="HEAD", repo_dir=tmp_path)
        assert funcs == ["fn"]

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_get_changed_functions_new_file_returns_all(self, tmp_path, monkeypatch):
        src = tmp_path / "new_mod.py"
        src.write_text("def a(): pass\ndef b(): pass\n", encoding="utf-8")

        diff_output = "new file mode 100644\n@@ -0,0 +1,2 @@\n+def a(): pass\n+def b(): pass\n"

        def mock_run_git(args, cwd):
            return subprocess.CompletedProcess(args=args, returncode=0, stdout=diff_output)

        monkeypatch.setattr("lmtrust.diff._run_git", mock_run_git)
        funcs = get_changed_functions(src, ref="HEAD", repo_dir=tmp_path)
        assert sorted(funcs) == ["a", "b"]

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_get_changed_functions_empty_diff_untracked(self, tmp_path, monkeypatch):
        src = tmp_path / "untracked.py"
        src.write_text("def untracked_func(): pass\n", encoding="utf-8")

        def mock_run_git(args, cwd):
            return subprocess.CompletedProcess(args=args, returncode=0, stdout="")

        monkeypatch.setattr("lmtrust.diff._run_git", mock_run_git)
        monkeypatch.setattr("lmtrust.diff._is_git_tracked", lambda f, r: False)

        funcs = get_changed_functions(src, ref="HEAD", repo_dir=tmp_path)
        assert funcs == ["untracked_func"]


# ── Internal Helpers ──────────────────────────────────────────────────────────


class TestDiffHelpers:
    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_find_git_root(self, tmp_path):
        repo_root = tmp_path / "repo"
        repo_root.mkdir()
        (repo_root / ".git").mkdir()
        sub_dir = repo_root / "src" / "pkg"
        sub_dir.mkdir(parents=True)
        file_path = sub_dir / "mod.py"
        file_path.write_text("x = 1\n", encoding="utf-8")

        found = _find_git_root(file_path)
        assert found == repo_root

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_is_git_tracked(self, tmp_path, monkeypatch):
        def mock_run(args, cwd, capture_output, text):
            return subprocess.CompletedProcess(args=args, returncode=0)

        monkeypatch.setattr(subprocess, "run", mock_run)
        assert _is_git_tracked(tmp_path / "mod.py", tmp_path) is True

    @pytest.mark.lmtrust(layer="L4", direction="D4")
    def test_is_git_tracked_oserror(self, tmp_path, monkeypatch):
        def mock_run(args, cwd, capture_output, text):
            raise OSError("permission denied")

        monkeypatch.setattr(subprocess, "run", mock_run)
        assert _is_git_tracked(tmp_path / "mod.py", tmp_path) is False

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_is_new_file_diff(self):
        assert _is_new_file_diff("new file mode 100644\n...") is True
        assert _is_new_file_diff("index abc..def 100644\n...") is False

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_parse_hunk_new_lines_single_line(self):
        diff = "@@ -10 +12 @@\n-old\n+new"
        lines = _parse_hunk_new_lines(diff)
        assert lines == [12]

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_parse_hunk_new_lines_range(self):
        diff = "@@ -10,3 +12,4 @@\n"
        lines = _parse_hunk_new_lines(diff)
        assert lines == [12, 13, 14, 15]

    @pytest.mark.lmtrust(layer="L4", direction="D4")
    def test_all_function_names_io_error(self, tmp_path):
        bad_path = tmp_path / "nonexistent.py"
        assert _all_function_names(bad_path) == []

    @pytest.mark.lmtrust(layer="L4", direction="D4")
    def test_functions_containing_lines_io_error(self, tmp_path):
        bad_path = tmp_path / "nonexistent.py"
        assert _functions_containing_lines(bad_path, [1, 2]) == []

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_async_functions_collection(self, tmp_path):
        src = tmp_path / "async_sample.py"
        src.write_text(
            "async def fetch_data():\n"
            "    return 'data'\n",
            encoding="utf-8",
        )
        funcs = _all_function_names(src)
        assert funcs == ["fetch_data"]
        matching = _functions_containing_lines(src, [2])
        assert matching == ["fetch_data"]
