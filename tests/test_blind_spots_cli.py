"""Tests for lmtrust.cli covering blind spots found in audit.

Covers:
- L0: _derive_module_import with src/ in path -> correct dotted import
- L0: _derive_module_import without src/ -> fallback import {stem}
- L1: _derive_module_import with __init__.py -> contains __init__ in import
- L2: _derive_module_import with nested src dirs -> uses first src
- L9: _derive_module_import with Windows-style path -> works with Path
"""

import pytest

from lmtrust.cli import _derive_module_import


# -- L0: Basic import derivation ----------------------------------------------


class TestDeriveModuleImportBasic:
    """L0: Basic cases for _derive_module_import."""

    def test_with_src_in_path(self):
        result = _derive_module_import("src/lmtrust/coverage.py")
        assert "lmtrust.coverage" in result
        assert "import" in result

    def test_without_src_fallback(self):
        result = _derive_module_import("my_module.py")
        assert result == "import my_module"

    def test_with_src_returns_from_import(self):
        result = _derive_module_import("src/lmtrust/coverage.py")
        assert result.startswith("from ")
        assert result.endswith(" import *")


# -- L1: __init__.py handling -------------------------------------------------


class TestDeriveModuleInitFile:
    """L1: __init__.py produces unusual but technically valid import."""

    def test_init_py_contains_dunder_init(self):
        """__init__.py -> from package.__init__ import * (unusual but valid)."""
        result = _derive_module_import("src/lmtrust/__init__.py")
        assert "lmtrust" in result
        assert "__init__" in result

    def test_init_py_still_valid_import_syntax(self):
        result = _derive_module_import("src/lmtrust/__init__.py")
        assert result.startswith("from ")
        assert result.endswith(" import *")


# -- L2: Nested src directories -----------------------------------------------


class TestDeriveModuleNestedSrc:
    """L2: Nested src/ dirs -- uses first src (known limitation)."""

    def test_nested_src_uses_first(self):
        """When multiple 'src' dirs exist, first one is used."""
        result = _derive_module_import("project/src/utils/src/helper.py")
        # First src -> module_parts = (utils, src, helper)
        assert "utils" in result
        assert "helper" in result

    def test_deep_nested_path(self):
        result = _derive_module_import("a/b/src/c/d/e.py")
        assert "c.d.e" in result


# -- L9: Windows-style paths --------------------------------------------------


class TestDeriveModuleWindowsPath:
    """L9: Windows-style paths with backslashes should work via Path."""

    def test_windows_path_with_src(self):
        result = _derive_module_import("C:/project/src/lmtrust/coverage.py")
        assert "lmtrust.coverage" in result

    def test_windows_path_no_src(self):
        result = _derive_module_import("C:/project/my_module.py")
        # On Windows, Path parts include drive letter
        # The fallback uses p.stem which is 'my_module'
        assert "my_module" in result

    def test_relative_path_with_subdir_no_src(self):
        """Relative path with subdirectory but no src/ -> uses stem only."""
        result = _derive_module_import("tests/test_foo.py")
        assert result == "import test_foo"