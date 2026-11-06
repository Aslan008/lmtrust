"""test_json_mode.py — Tests for OpenAI JSON mode (Phase 3).

Tests that json_mode flag is correctly passed to the OpenAI API,
that it defaults to False, and that _parse_response still works
with JSON mode output (backward compatibility).
"""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import pytest

from lmtrust.analyze import OpenAIProvider, _parse_response, analyze_source


# ── L0: Smoke ────────────────────────────────────────────────────────────────


class TestSmoke:
    """L0: Basic functionality."""

    def test_json_mode_default_false(self):
        """OpenAIProvider defaults json_mode to False."""
        provider = OpenAIProvider(api_key="test")
        assert provider.json_mode is False

    def test_json_mode_can_be_enabled(self):
        """OpenAIProvider accepts json_mode=True."""
        provider = OpenAIProvider(api_key="test", json_mode=True)
        assert provider.json_mode is True


# ── L1: Contract ────────────────────────────────────────────────────────────


class TestContract:
    """L1: Does it do what it promises?"""

    def test_json_mode_adds_response_format(self):
        """json_mode=True → response_format passed to API call."""
        provider = OpenAIProvider(api_key="test", json_mode=True)

        with patch("openai.OpenAI") as mock_openai:
            mock_client = MagicMock()
            mock_openai.return_value = mock_client
            mock_response = MagicMock()
            mock_response.choices = [MagicMock()]
            mock_response.choices[0].message.content = '{"assumptions": [], "invariants": []}'
            mock_client.chat.completions.create.return_value = mock_response

            provider.complete("system", "user")

            call_kwargs = mock_client.chat.completions.create.call_args[1]
            assert "response_format" in call_kwargs
            assert call_kwargs["response_format"] == {"type": "json_object"}

    def test_json_mode_disabled_no_response_format(self):
        """json_mode=False → response_format NOT passed to API call."""
        provider = OpenAIProvider(api_key="test", json_mode=False)

        with patch("openai.OpenAI") as mock_openai:
            mock_client = MagicMock()
            mock_openai.return_value = mock_client
            mock_response = MagicMock()
            mock_response.choices = [MagicMock()]
            mock_response.choices[0].message.content = '{"assumptions": [], "invariants": []}'
            mock_client.chat.completions.create.return_value = mock_response

            provider.complete("system", "user")

            call_kwargs = mock_client.chat.completions.create.call_args[1]
            assert "response_format" not in call_kwargs

    def test_json_mode_preserves_other_kwargs(self):
        """json_mode=True still passes model, messages, temperature."""
        provider = OpenAIProvider(
            api_key="test", model="gpt-4o", temperature=0.5, json_mode=True,
        )

        with patch("openai.OpenAI") as mock_openai:
            mock_client = MagicMock()
            mock_openai.return_value = mock_client
            mock_response = MagicMock()
            mock_response.choices = [MagicMock()]
            mock_response.choices[0].message.content = '{"assumptions": [], "invariants": []}'
            mock_client.chat.completions.create.return_value = mock_response

            provider.complete("sys", "usr")

            call_kwargs = mock_client.chat.completions.create.call_args[1]
            assert call_kwargs["model"] == "gpt-4o"
            assert call_kwargs["temperature"] == 0.5
            assert len(call_kwargs["messages"]) == 2
            assert call_kwargs["response_format"] == {"type": "json_object"}


# ── L2: Boundary ────────────────────────────────────────────────────────────


class TestBoundary:
    """L2: Edge cases."""

    def test_parse_response_with_clean_json(self):
        """_parse_response works with clean JSON (what JSON mode returns)."""
        clean_json = '{"assumptions": [], "invariants": []}'
        assumptions, invariants = _parse_response(clean_json)
        assert assumptions == []
        assert invariants == []

    def test_parse_response_with_json_containing_data(self):
        """_parse_response works with JSON containing actual data."""
        json_str = json.dumps({
            "assumptions": [
                {
                    "type": "range",
                    "function": "divide",
                    "line": 5,
                    "description": "divisor != 0",
                    "violation": "divisor = 0",
                    "suggested_layer": "L4",
                    "suggested_direction": "D1",
                    "severity": "HIGH",
                }
            ],
            "invariants": [],
        })
        assumptions, invariants = _parse_response(json_str)
        assert len(assumptions) == 1
        assert assumptions[0].function == "divide"
        assert assumptions[0].severity == "HIGH"

    def test_json_mode_with_base_url(self):
        """json_mode works with custom base_url (Ollama, LM Studio)."""
        provider = OpenAIProvider(
            api_key="test",
            base_url="http://localhost:11434/v1",
            json_mode=True,
        )

        with patch("openai.OpenAI") as mock_openai:
            mock_client = MagicMock()
            mock_openai.return_value = mock_client
            mock_response = MagicMock()
            mock_response.choices = [MagicMock()]
            mock_response.choices[0].message.content = '{"assumptions": [], "invariants": []}'
            mock_client.chat.completions.create.return_value = mock_response

            provider.complete("system", "user")

            # Verify base_url was passed to client
            client_kwargs = mock_openai.call_args[1]
            assert client_kwargs["base_url"] == "http://localhost:11434/v1"
            # Verify response_format was passed
            call_kwargs = mock_client.chat.completions.create.call_args[1]
            assert call_kwargs["response_format"] == {"type": "json_object"}


# ── L9: Negative Space ──────────────────────────────────────────────────────


class TestNegativeSpace:
    """L9: What should NOT happen?"""

    def test_json_mode_does_not_break_parse_response(self):
        """JSON mode output (clean JSON without fences) is parsed correctly."""
        # JSON mode guarantees clean JSON — no markdown fences
        clean_json = '{"assumptions": [{"type": "test", "function": "foo", "line": 1, "description": "x", "violation": "y", "suggested_layer": "L0", "suggested_direction": "D1", "severity": "LOW"}], "invariants": []}'
        assumptions, invariants = _parse_response(clean_json)
        assert len(assumptions) == 1
        assert assumptions[0].function == "foo"

    def test_json_mode_false_does_not_add_response_format(self):
        """json_mode=False should NOT add response_format to kwargs."""
        provider = OpenAIProvider(api_key="test")

        with patch("openai.OpenAI") as mock_openai:
            mock_client = MagicMock()
            mock_openai.return_value = mock_client
            mock_response = MagicMock()
            mock_response.choices = [MagicMock()]
            mock_response.choices[0].message.content = '{}'
            mock_client.chat.completions.create.return_value = mock_response

            provider.complete("system", "user")

            call_kwargs = mock_client.chat.completions.create.call_args[1]
            assert "response_format" not in call_kwargs