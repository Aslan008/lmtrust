"""Tests for lmtrust.generate covering blind spots found in audit.

Covers:
- B23 (HIGH): _count_test_functions misses async def test_* (fixed)
- B24 (HIGH): _runtime_heal_loop NameError on write failure (fixed)
- L0: _count_test_functions with mixed sync/async tests
- L1: blind_spots_covered = len(uncovered) regardless of test_count
- L2: _extract_markers with multi-line decorator
- L0: _parse_generated_code with None -> GenerateError
- L9: _count_test_functions with no tests -> 0 (regression)
"""

import os
import tempfile
from unittest.mock import patch

import pytest

from lmtrust.analyze import Assumption, CallableProvider
from lmtrust.generate import (
    GenerateError,
    _count_test_functions,
    _extract_markers,
    _parse_generated_code,
    _runtime_heal_loop,
    generate_tests,
)
from lmtrust.map import BlindSpot


def _make_blind_spot(layer="L4", direction="D1", covered=False):
    return BlindSpot(
        assumption=Assumption(
            type="range", function="f", line=1,
            description="d", violation="v",
            suggested_layer=layer, suggested_direction=direction,
            severity="HIGH",
        ),
        covered=covered,
        suggested_test="v",
    )


# -- B23: _count_test_functions misses async tests ----------------------------


class TestCountAsyncTests:
    """B23: async def test_* should be counted."""

    def test_async_test_counted(self):
        """async def test_foo() is a valid pytest test."""
        code = (
            "import pytest\n"
            "import asyncio\n\n"
            "class TestX:\n"
            "    @pytest.mark.asyncio\n"
            "    async def test_async_thing(self):\n"
            "        assert True\n"
        )
        assert _count_test_functions(code) == 1

    def test_mixed_sync_and_async(self):
        """Both sync and async tests should be counted."""
        code = (
            "import pytest\n\n"
            "class TestX:\n"
            "    def test_sync(self):\n"
            "        assert True\n\n"
            "    async def test_async(self):\n"
            "        assert True\n"
        )
        assert _count_test_functions(code) == 2

    def test_only_async_tests(self):
        """Multiple async tests all counted."""
        code = (
            "class TestX:\n"
            "    async def test_a(self):\n"
            "        assert True\n\n"
            "    async def test_b(self):\n"
            "        assert True\n\n"
            "    async def test_c(self):\n"
            "        assert True\n"
        )
        assert _count_test_functions(code) == 3

    def test_sync_only_regression(self):
        """L9: sync tests still counted (regression check)."""
        code = "def test_a():\n    assert True\ndef test_b():\n    assert True\n"
        assert _count_test_functions(code) == 2

    def test_async_non_test_not_counted(self):
        """async def helper() should not be counted."""
        code = "async def helper():\n    pass\nasync def test_real():\n    assert True\n"
        assert _count_test_functions(code) == 1


# -- B24: _runtime_heal_loop NameError on write failure -----------------------


class TestRuntimeHealNameError:
    """B24: If os.fdopen or f.write fails, temp_path is undefined in finally.
    Fix: use temp_name (always defined) instead of temp_path.
    """

    def test_no_name_error_on_write_failure(self, tmp_path):
        """If os.fdopen raises, finally should not raise NameError."""
        real_mkstemp = tempfile.mkstemp

        def fake_mkstemp(*args, **kwargs):
            fd, name = real_mkstemp(dir=str(tmp_path), suffix=".py")
            os.close(fd)
            return fd, name

        provider = CallableProvider(lambda s, u: "assert True\n")

        # tempfile is imported inside the function, patch it globally
        with patch("tempfile.mkstemp", side_effect=fake_mkstemp):
            with patch("os.fdopen", side_effect=OSError("fake write failure")):
                # Should NOT raise NameError; should raise OSError (the original error)
                with pytest.raises(OSError, match="fake write failure"):
                    _runtime_heal_loop(
                        "assert True\n",
                        provider,
                        "original prompt",
                        max_retries=1,
                        sandbox_dir=str(tmp_path),
                    )

    def test_temp_file_cleaned_up_on_write_failure(self, tmp_path):
        """Temp file should be cleaned up even when write fails."""
        created_files = []
        real_mkstemp = tempfile.mkstemp

        def fake_mkstemp(*args, **kwargs):
            fd, name = real_mkstemp(dir=str(tmp_path), suffix=".py")
            os.close(fd)
            created_files.append(name)
            return fd, name

        provider = CallableProvider(lambda s, u: "assert True\n")

        with patch("tempfile.mkstemp", side_effect=fake_mkstemp):
            with patch("os.fdopen", side_effect=OSError("fail")):
                try:
                    _runtime_heal_loop(
                        "assert True\n", provider, "prompt",
                        max_retries=1, sandbox_dir=str(tmp_path),
                    )
                except OSError:
                    pass

        # All created temp files should be cleaned up
        for f in created_files:
            assert not os.path.exists(f), f"Temp file {f} was not cleaned up"


# -- L1: blind_spots_covered semantics ----------------------------------------


class TestBlindSpotsCoveredSemantics:
    """L1: blind_spots_covered = len(uncovered) regardless of test_count."""

    def test_covered_equals_uncovered_count(self):
        """blind_spots_covered is always len(uncovered), not test_count."""
        spots = [_make_blind_spot(), _make_blind_spot(layer="L2", direction="D3")]
        provider = CallableProvider(lambda s, u: "def test_one():\n    assert True\n")
        result = generate_tests(spots, "source code", provider)
        # 2 blind spots sent, only 1 test generated
        assert result.test_count == 1
        assert result.blind_spots_covered == 2  # equals len(uncovered), not test_count

    def test_covered_zero_when_no_uncovered(self):
        """All covered -> blind_spots_covered = 0."""
        spots = [_make_blind_spot(covered=True)]
        provider = CallableProvider(lambda s, u: "assert True\n")
        result = generate_tests(spots, "source", provider)
        assert result.blind_spots_covered == 0


# -- L2: _extract_markers multi-line ------------------------------------------


class TestExtractMarkersMultiLine:
    """L2: Markers spanning multiple lines should be extracted."""

    def test_multiline_decorator(self):
        code = (
            "class TestX:\n"
            "    @pytest.mark.lmtrust(\n"
            "        layer=\"L4\",\n"
            "        direction=\"D1\"\n"
            "    )\n"
            "    def test_foo(self):\n"
            "        assert True\n"
        )
        markers = _extract_markers(code)
        assert len(markers) == 1
        assert markers[0] == ("L4", "D1")

    def test_multiline_with_extra_whitespace(self):
        code = (
            '@pytest.mark.lmtrust(  layer  =  "L2"  ,  direction  =  "D4"  )\n'
            "def test_bar():\n    assert True\n"
        )
        markers = _extract_markers(code)
        assert len(markers) == 1
        assert markers[0] == ("L2", "D4")


# -- L0: _parse_generated_code with None --------------------------------------


class TestParseGeneratedCodeNone:
    """L0: None response should raise GenerateError."""

    def test_none_raises_generate_error(self):
        with pytest.raises(GenerateError, match="None"):
            _parse_generated_code(None)