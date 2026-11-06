"""test_phase6_polish.py — Tests for HTML report format and rate limiting (Phase 6).

Tests HTML report generation, rate limiting in OpenAIProvider, and
batch CLI command integration.
"""

from __future__ import annotations

import time
from unittest.mock import MagicMock, patch

import pytest

from lmtrust.report import generate_report, ScaffoldInfo
from lmtrust.analyze import OpenAIProvider


# ── L0: Smoke ────────────────────────────────────────────────────────────────


class TestSmoke:
    """L0: Basic functionality."""

    def test_html_report_exists(self):
        """generate_report with fmt='html' returns a string."""
        result = generate_report("test_module", fmt="html")
        assert isinstance(result, str)
        assert len(result) > 0

    def test_html_report_contains_doctype(self):
        """HTML report starts with <!DOCTYPE html>."""
        result = generate_report("test_module", fmt="html")
        assert result.startswith("<!DOCTYPE html>")

    def test_html_report_contains_title(self):
        """HTML report contains the module name in the title."""
        result = generate_report("my_module", fmt="html")
        assert "my_module" in result
        assert "<title>" in result

    def test_rate_limit_default_zero(self):
        """OpenAIProvider defaults rate_limit_rps to 0 (no limit)."""
        provider = OpenAIProvider(api_key="test")
        assert provider.rate_limit_rps == 0.0

    def test_rate_limit_can_be_set(self):
        """OpenAIProvider accepts rate_limit_rps parameter."""
        provider = OpenAIProvider(api_key="test", rate_limit_rps=2.0)
        assert provider.rate_limit_rps == 2.0


# ── L1: Contract ────────────────────────────────────────────────────────────


class TestContract:
    """L1: Does it do what it promises?"""

    def test_html_report_has_styling(self):
        """HTML report contains CSS styling."""
        result = generate_report("test_module", fmt="html")
        assert "<style>" in result
        assert "</style>" in result

    def test_html_report_with_scaffold_info(self):
        """HTML report includes scaffold info when provided."""
        scaffold = ScaffoldInfo(
            source_file="src/module.py",
            functions_found=["foo", "bar"],
            layers_selected=["L0", "L4"],
            output_file="tests/test_module.py",
        )
        result = generate_report("module", scaffold_info=scaffold, fmt="html")
        assert "src/module.py" in result
        assert "Functions found: 2" in result
        assert "L0" in result and "L4" in result

    def test_html_report_has_h1_heading(self):
        """HTML report contains an <h1> heading."""
        result = generate_report("test_module", fmt="html")
        assert "<h1>" in result

    def test_html_report_has_table_for_coverage(self):
        """HTML report contains a table when coverage data is present."""
        from lmtrust.coverage import CoverageMatrix, TestItem
        matrix = CoverageMatrix(items=[
            TestItem(name="test_foo", layer="L0", direction="D1", source="marker",
                     class_name="TestFoo", lineno=1),
        ])
        result = generate_report("module", coverage=matrix, fmt="html")
        assert "<table>" in result
        assert "</table>" in result

    def test_rate_limit_enforces_delay(self):
        """_enforce_rate_limit sleeps when called too quickly."""
        provider = OpenAIProvider(api_key="test", rate_limit_rps=10.0)
        # First call should not sleep (no previous call)
        start = time.monotonic()
        provider._enforce_rate_limit()
        first_elapsed = time.monotonic() - start
        assert first_elapsed < 0.01  # Should be instant

        # Second call immediately after should sleep ~0.1s (1/10 rps)
        start = time.monotonic()
        provider._enforce_rate_limit()
        second_elapsed = time.monotonic() - start
        assert second_elapsed >= 0.05  # At least some delay

    def test_rate_limit_zero_no_sleep(self):
        """_enforce_rate_limit with rps=0 does not sleep."""
        provider = OpenAIProvider(api_key="test", rate_limit_rps=0.0)
        start = time.monotonic()
        provider._enforce_rate_limit()
        provider._enforce_rate_limit()
        elapsed = time.monotonic() - start
        assert elapsed < 0.01  # No delay

    def test_rate_limit_called_before_api(self):
        """complete() calls _enforce_rate_limit before the API call."""
        provider = OpenAIProvider(api_key="test", rate_limit_rps=5.0)

        with patch("openai.OpenAI") as mock_openai:
            mock_client = MagicMock()
            mock_openai.return_value = mock_client
            mock_response = MagicMock()
            mock_response.choices = [MagicMock()]
            mock_response.choices[0].message.content = '{"assumptions": [], "invariants": []}'
            mock_client.chat.completions.create.return_value = mock_response

            # Spy on _enforce_rate_limit
            provider._enforce_rate_limit = MagicMock(wraps=provider._enforce_rate_limit)

            provider.complete("sys", "usr")

            assert provider._enforce_rate_limit.called


# ── L2: Boundary ────────────────────────────────────────────────────────────


class TestBoundary:
    """L2: Edge cases."""

    def test_html_report_empty_module(self):
        """HTML report with empty module name still works."""
        result = generate_report("", fmt="html")
        assert result.startswith("<!DOCTYPE html>")

    def test_html_report_no_data(self):
        """HTML report with no optional data still works."""
        result = generate_report("bare_module", fmt="html")
        assert "<!DOCTYPE html>" in result
        assert "</html>" in result

    def test_html_report_special_chars_in_module(self):
        """HTML report escapes special characters in module name."""
        result = generate_report("<script>alert('xss')</script>", fmt="html")
        # The module name should be escaped in the title
        assert "<script>alert('xss')</script>" not in result or result.count("<script>") == 0

    def test_invalid_format_raises(self):
        """generate_report raises ValueError for unsupported format."""
        with pytest.raises(ValueError, match="Unsupported format"):
            generate_report("module", fmt="xml")

    def test_rate_limit_negative_rps_no_sleep(self):
        """Negative rate_limit_rps is treated as no limit."""
        provider = OpenAIProvider(api_key="test", rate_limit_rps=-1.0)
        start = time.monotonic()
        provider._enforce_rate_limit()
        provider._enforce_rate_limit()
        elapsed = time.monotonic() - start
        assert elapsed < 0.01


# ── L9: Negative Space ──────────────────────────────────────────────────────


class TestNegativeSpace:
    """L9: What should NOT happen?"""

    def test_html_report_not_empty(self):
        """HTML report should never be empty."""
        result = generate_report("module", fmt="html")
        assert len(result) > 100  # At least a minimal HTML document

    def test_html_report_contains_closing_tags(self):
        """HTML report has proper closing tags."""
        result = generate_report("module", fmt="html")
        assert "</body>" in result
        assert "</html>" in result

    def test_rate_limit_does_not_block_indefinitely(self):
        """Rate limiting should not block for more than 1/rps seconds."""
        provider = OpenAIProvider(api_key="test", rate_limit_rps=100.0)
        start = time.monotonic()
        provider._enforce_rate_limit()
        elapsed = time.monotonic() - start
        assert elapsed < 0.1  # 1/100 = 0.01s max delay