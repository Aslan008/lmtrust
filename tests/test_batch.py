"""test_batch.py — Tests for parallel batch generation (Phase 4).

Tests BatchResult dataclass, _merge_imports helper, and generate_batch
function with mocked providers.
"""

from __future__ import annotations

import ast
import textwrap
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from lmtrust.generate import (
    BatchResult,
    GeneratedTests,
    _merge_imports,
    generate_batch,
    generate_tests,
)
from lmtrust.analyze import AnalysisResult, Assumption, CallableProvider, LLMProvider


# ── L0: Smoke ────────────────────────────────────────────────────────────────


class TestSmoke:
    """L0: Basic functionality."""

    def test_batch_result_exists(self):
        """BatchResult can be instantiated."""
        result = BatchResult()
        assert result.results == {}
        assert result.errors == {}
        assert result.total_tests == 0
        assert result.total_blind_spots == 0
        assert result.success_count == 0
        assert result.error_count == 0

    def test_batch_result_with_data(self):
        """BatchResult computes totals correctly."""
        r1 = GeneratedTests(code="def test_a(): pass", test_count=1, blind_spots_covered=2)
        r2 = GeneratedTests(code="def test_b(): pass\ndef test_c(): pass", test_count=2, blind_spots_covered=3)
        batch = BatchResult(results={"file1.py": r1, "file2.py": r2})
        assert batch.total_tests == 3
        assert batch.total_blind_spots == 5
        assert batch.success_count == 2
        assert batch.error_count == 0
        assert batch.all_valid_python is True

    def test_merge_imports_exists(self):
        """_merge_imports is callable."""
        result = _merge_imports(["import pytest\n\ndef test_x(): pass"])
        assert "import pytest" in result
        assert "def test_x" in result

    def test_generate_batch_empty_list(self):
        """generate_batch with empty list returns empty BatchResult."""
        provider = CallableProvider(lambda sys, usr: "")
        result = generate_batch([], provider)
        assert result.success_count == 0
        assert result.error_count == 0


# ── L1: Contract ────────────────────────────────────────────────────────────


class TestContract:
    """L1: Does it do what it promises?"""

    def test_merge_imports_deduplicates(self):
        """_merge_imports removes duplicate import lines."""
        block1 = "import pytest\n\ndef test_a(): pass\n"
        block2 = "import pytest\n\ndef test_b(): pass\n"
        merged = _merge_imports([block1, block2])
        # import pytest should appear only once
        assert merged.count("import pytest") == 1
        assert "def test_a" in merged
        assert "def test_b" in merged

    def test_merge_imports_preserves_different_imports(self):
        """_merge_imports keeps different imports."""
        block1 = "import pytest\n\ndef test_a(): pass\n"
        block2 = "import os\n\ndef test_b(): pass\n"
        merged = _merge_imports([block1, block2])
        assert "import pytest" in merged
        assert "import os" in merged

    def test_merge_imports_from_imports(self):
        """_merge_imports handles 'from x import y' style."""
        block1 = "from pathlib import Path\n\ndef test_a(): pass\n"
        block2 = "from pathlib import Path\n\ndef test_b(): pass\n"
        merged = _merge_imports([block1, block2])
        assert merged.count("from pathlib import Path") == 1

    def test_batch_summary_format(self):
        """BatchResult.summary() returns a descriptive string."""
        r = GeneratedTests(code="def test_x(): pass", test_count=1, blind_spots_covered=2)
        batch = BatchResult(results={"file.py": r})
        summary = batch.summary()
        assert "1 succeeded" in summary
        assert "0 failed" in summary
        assert "1 test" in summary
        assert "2 blind spot" in summary

    def test_batch_to_dict(self):
        """BatchResult.to_dict() returns a serializable dict."""
        r = GeneratedTests(code="def test_x(): pass", test_count=1, blind_spots_covered=1)
        batch = BatchResult(results={"file.py": r}, errors={"bad.py": Exception("oops")})
        d = batch.to_dict()
        assert "results" in d
        assert "errors" in d
        assert d["total_tests"] == 1
        assert d["error_count"] == 1
        assert "file.py" in d["results"]
        assert "bad.py" in d["errors"]

    def test_batch_all_valid_python_false_on_invalid(self):
        """all_valid_python is False if any result has invalid Python."""
        r1 = GeneratedTests(code="def test_a(): pass", test_count=1, blind_spots_covered=1)
        r2 = GeneratedTests(code="def broken(:", test_count=0, blind_spots_covered=0)
        batch = BatchResult(results={"good.py": r1, "bad.py": r2})
        assert batch.all_valid_python is False


# ── L2: Boundary ────────────────────────────────────────────────────────────


class TestBoundary:
    """L2: Edge cases."""

    def test_merge_imports_empty_blocks(self):
        """_merge_imports with empty list returns empty string."""
        result = _merge_imports([])
        assert result == ""

    def test_merge_imports_single_block(self):
        """_merge_imports with one block preserves it."""
        block = "import pytest\n\ndef test_x(): pass\n"
        merged = _merge_imports([block])
        assert "import pytest" in merged
        assert "def test_x" in merged

    def test_merge_imports_unparseable_block(self):
        """_merge_imports keeps unparseable blocks as-is in body."""
        block = "this is not python"
        merged = _merge_imports([block])
        assert "this is not python" in merged

    def test_batch_result_only_errors(self):
        """BatchResult with only errors has correct counts."""
        batch = BatchResult(errors={"file.py": Exception("failed")})
        assert batch.success_count == 0
        assert batch.error_count == 1
        assert batch.total_tests == 0

    def test_batch_result_all_valid_no_results(self):
        """all_valid_python is True when there are no results (vacuous truth)."""
        batch = BatchResult()
        assert batch.all_valid_python is True

    def test_generate_batch_no_provider_raises(self):
        """generate_batch raises ValueError when provider is None."""
        with pytest.raises(ValueError, match="provider is required"):
            generate_batch(["some_file.py"], provider=None)


# ── L4: Adversarial ──────────────────────────────────────────────────────────


class TestAdversarial:
    """L4: Adversarial tests — mutation testing, error injection, corruption."""

    def test_generate_batch_handles_errors(self, tmp_path):
        """generate_batch collects errors instead of crashing."""
        good_file = tmp_path / "good.py"
        good_file.write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")

        nonexistent = str(tmp_path / "does_not_exist.py")

        provider = CallableProvider(lambda sys, usr: '{"assumptions": [], "invariants": []}')

        result = generate_batch(
            [nonexistent, str(good_file)],
            provider,
            output_dir=str(tmp_path / "out"),
            max_workers=2,
        )
        # nonexistent file should be in errors (FileNotFoundError from analyze_file)
        assert nonexistent in result.errors
        assert str(good_file) in result.results

    def test_merge_imports_with_classes(self):
        """_merge_imports correctly handles classes and functions."""
        block1 = textwrap.dedent('''
            import pytest

            class TestA:
                def test_x(self):
                    assert True
        ''').strip()
        block2 = textwrap.dedent('''
            import pytest

            class TestB:
                def test_y(self):
                    assert True
        ''').strip()

        merged = _merge_imports([block1, block2])
        assert merged.count("import pytest") == 1
        assert "class TestA" in merged
        assert "class TestB" in merged
        # Verify merged code is valid Python
        ast.parse(merged)


# ── L9: Negative Space ──────────────────────────────────────────────────────


class TestNegativeSpace:
    """L9: What's missing, edge cases, gaps."""

    def test_batch_result_empty_summary(self):
        """Empty BatchResult summary shows zero counts."""
        batch = BatchResult()
        summary = batch.summary()
        assert "0 succeeded" in summary
        assert "0 failed" in summary

    def test_merge_imports_does_not_add_extra_imports(self):
        """_merge_imports should not add imports that weren't in the source."""
        block = "def test_x(): pass\n"
        merged = _merge_imports([block])
        assert "import" not in merged

    def test_generate_batch_with_mock_provider(self, tmp_path):
        """generate_batch works end-to-end with a mock provider."""
        # Create a simple source file
        src = tmp_path / "module.py"
        src.write_text("def divide(a, b):\n    return a / b\n", encoding="utf-8")

        # Mock provider that returns assumptions and then generates tests
        call_count = [0]

        def mock_complete(system_prompt: str, user_prompt: str) -> str:
            call_count[0] += 1
            if "assumptions" in user_prompt.lower() or "analyze" in system_prompt.lower():
                # Analysis response
                return '{"assumptions": [{"type": "range", "function": "divide", "line": 1, "description": "b != 0", "violation": "b = 0", "suggested_layer": "L4", "suggested_direction": "D1", "severity": "HIGH"}], "invariants": []}'
            else:
                # Generation response
                return textwrap.dedent('''
                    import pytest
                    from module import divide

                    class TestBlindSpots:

                        @pytest.mark.lmtrust(layer="L4", direction="D1")
                        def test_range_division_by_zero(self):
                            result = divide(10, 0)
                ''').strip()

        provider = CallableProvider(mock_complete)

        result = generate_batch(
            [str(src)],
            provider,
            output_dir=str(tmp_path / "out"),
            max_workers=1,
        )

        assert result.success_count == 1
        assert result.error_count == 0
        assert result.total_tests >= 1

    def test_batch_merge_writes_single_file(self, tmp_path):
        """When merge_output=True, a single merged file is written."""
        src1 = tmp_path / "mod1.py"
        src1.write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")

        src2 = tmp_path / "mod2.py"
        src2.write_text("def sub(a, b):\n    return a - b\n", encoding="utf-8")

        def mock_complete(system_prompt: str, user_prompt: str) -> str:
            if "assumptions" in user_prompt.lower() or "blind spot" not in user_prompt.lower():
                # Analysis response — return an assumption so generate_tests produces code
                return '{"assumptions": [{"type": "range", "function": "add", "line": 1, "description": "a and b are numbers", "violation": "a = None", "suggested_layer": "L0", "suggested_direction": "D1", "severity": "LOW"}], "invariants": []}'
            else:
                # Generation response
                return textwrap.dedent('''
                    import pytest

                    class TestBlindSpots:
                        @pytest.mark.lmtrust(layer="L0", direction="D1")
                        def test_placeholder(self):
                            assert True
                ''').strip()

        provider = CallableProvider(mock_complete)

        out_dir = tmp_path / "out"
        result = generate_batch(
            [str(src1), str(src2)],
            provider,
            output_dir=str(out_dir),
            max_workers=2,
            merge_output=True,
            merge_filename="merged_tests.py",
        )

        merged_file = out_dir / "merged_tests.py"
        assert merged_file.exists()
        content = merged_file.read_text(encoding="utf-8")
        assert "import pytest" in content