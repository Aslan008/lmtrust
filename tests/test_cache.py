"""Tests for CacheProvider — LLM response caching."""
from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from lmtrust.cache import CacheProvider, DEFAULT_CACHE_DIR
from lmtrust.analyze import CallableProvider


class TestCacheSmoke:
    """L0 — Smoke tests."""

    @pytest.mark.lmtrust(layer="L0", direction="D1")
    def test_cache_provider_basic_query(self, tmp_path):
        """CacheProvider should return responses from underlying provider."""
        inner = CallableProvider(lambda s, u: "hello world")
        cache = CacheProvider(inner, cache_dir=tmp_path / "cache")
        result = cache.complete("system", "user")
        assert result == "hello world"

    @pytest.mark.lmtrust(layer="L0", direction="D1")
    def test_cache_hit_on_second_query(self, tmp_path):
        """Second identical query should return cached response."""
        call_count = [0]
        def counting_fn(sys_prompt, usr_prompt):
            call_count[0] += 1
            return f"response {call_count[0]}"

        inner = CallableProvider(counting_fn)
        cache = CacheProvider(inner, cache_dir=tmp_path / "cache")

        first = cache.complete("sys", "usr")
        second = cache.complete("sys", "usr")

        assert first == second
        assert call_count[0] == 1, "Underlying provider should only be called once"


class TestCacheContract:
    """L1 — Contract tests."""

    @pytest.mark.lmtrust(layer="L1", direction="D1")
    def test_different_prompts_no_cache_hit(self, tmp_path):
        """Different prompts should not hit cache."""
        call_count = [0]
        def fn(sys_prompt, usr_prompt):
            call_count[0] += 1
            return f"r{call_count[0]}"

        inner = CallableProvider(fn)
        cache = CacheProvider(inner, cache_dir=tmp_path / "cache")

        cache.complete("sys1", "usr1")
        cache.complete("sys2", "usr2")

        assert call_count[0] == 2

    @pytest.mark.lmtrust(layer="L1", direction="D3")
    def test_cache_files_are_json(self, tmp_path):
        """Cache files should be valid JSON with expected fields."""
        inner = CallableProvider(lambda s, u: "cached response")
        cache_dir = tmp_path / "cache"
        cache = CacheProvider(inner, cache_dir=cache_dir)
        cache.complete("sys", "usr")

        files = list(cache_dir.glob("*.json"))
        assert len(files) == 1
        entry = json.loads(files[0].read_text())
        assert entry["response"] == "cached response"
        assert "key" in entry
        assert "timestamp" in entry

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_stats_track_hits_and_misses(self, tmp_path):
        """Stats should accurately track hits and misses."""
        inner = CallableProvider(lambda s, u: "r")
        cache = CacheProvider(inner, cache_dir=tmp_path / "cache")

        cache.complete("s", "u")  # miss
        cache.complete("s", "u")  # hit
        cache.complete("s", "u2")  # miss

        stats = cache.stats
        assert stats["hits"] == 1
        assert stats["misses"] == 2
        assert stats["total"] == 3


class TestCacheEdgeCases:
    """L2 — Boundary/edge case tests."""

    @pytest.mark.lmtrust(layer="L2", direction="D1")
    def test_disabled_cache_always_calls_provider(self, tmp_path):
        """When disabled, should always call underlying provider."""
        call_count = [0]
        def fn(sys_prompt, usr_prompt):
            call_count[0] += 1
            return "r"

        inner = CallableProvider(fn)
        cache = CacheProvider(inner, cache_dir=tmp_path / "cache", enabled=False)

        cache.complete("s", "u")
        cache.complete("s", "u")

        assert call_count[0] == 2
        assert cache.stats["hits"] == 0

    @pytest.mark.lmtrust(layer="L2", direction="D3")
    def test_clear_removes_all_cache_files(self, tmp_path):
        """clear() should remove all cache files."""
        inner = CallableProvider(lambda s, u: "r")
        cache_dir = tmp_path / "cache"
        cache = CacheProvider(inner, cache_dir=cache_dir)

        cache.complete("s1", "u1")
        cache.complete("s2", "u2")
        assert len(list(cache_dir.glob("*.json"))) == 2

        removed = cache.clear()
        assert removed == 2
        assert len(list(cache_dir.glob("*.json"))) == 0

    @pytest.mark.lmtrust(layer="L2", direction="D4")
    def test_clear_on_nonexistent_dir(self, tmp_path):
        """clear() on non-existent directory should return 0."""
        inner = CallableProvider(lambda s, u: "r")
        cache = CacheProvider(inner, cache_dir=tmp_path / "nocache", enabled=False)
        assert cache.clear() == 0

    @pytest.mark.lmtrust(layer="L2", direction="D1")
    def test_empty_response_not_cached(self, tmp_path):
        """Empty responses should not be cached."""
        inner = CallableProvider(lambda s, u: "")
        cache_dir = tmp_path / "cache"
        cache = CacheProvider(inner, cache_dir=cache_dir)

        result = cache.complete("s", "u")
        assert result == ""
        assert len(list(cache_dir.glob("*.json"))) == 0


class TestCacheAdversarial:
    """L4 — Adversarial tests."""

    @pytest.mark.lmtrust(layer="L4", direction="D3")
    def test_cache_key_collision_resistance(self, tmp_path):
        """Similar but different prompts should have different cache keys."""
        inner = CallableProvider(lambda s, u: "r")
        cache_dir = tmp_path / "cache"
        cache = CacheProvider(inner, cache_dir=cache_dir)

        cache.complete("system prompt", "user prompt")
        cache.complete("system prompt ", "user prompt")
        cache.complete("system prompt", "user prompt ")

        files = list(cache_dir.glob("*.json"))
        assert len(files) == 3, "Each variation should have its own cache entry"

    @pytest.mark.lmtrust(layer="L4", direction="D7")
    def test_cache_survives_new_instance(self, tmp_path):
        """Cache should persist across CacheProvider instances."""
        cache_dir = tmp_path / "cache"
        inner1 = CallableProvider(lambda s, u: "first")
        c1 = CacheProvider(inner1, cache_dir=cache_dir)
        c1.complete("s", "u")

        # New instance, same cache dir
        inner2 = CallableProvider(lambda s, u: "should not be called")
        c2 = CacheProvider(inner2, cache_dir=cache_dir)
        result = c2.complete("s", "u")

        assert result == "first", "Should read from cache, not call new provider"
        assert c2.stats["hits"] == 1

# ── invalidate() tests ──────────────────────────────────────────────────────────


class TestCacheInvalidate:
    """Tests for CacheProvider.invalidate() — surgical cache entry removal."""

    @pytest.mark.lmtrust(layer="L0", direction="D1")
    def test_invalidate_removes_specific_entry(self, tmp_path):
        """invalidate() removes the cache entry for the given prompts."""
        inner = CallableProvider(lambda s, u: "response")
        cache_dir = tmp_path / "cache"
        cache = CacheProvider(inner, cache_dir=cache_dir)

        cache.complete("sys1", "usr1")
        cache.complete("sys2", "usr2")
        assert len(list(cache_dir.glob("*.json"))) == 2

        removed = cache.invalidate("sys1", "usr1")
        assert removed is True
        assert len(list(cache_dir.glob("*.json"))) == 1

    @pytest.mark.lmtrust(layer="L2", direction="D1")
    def test_invalidate_returns_false_for_missing_entry(self, tmp_path):
        """invalidate() returns False when the entry doesn't exist."""
        inner = CallableProvider(lambda s, u: "r")
        cache = CacheProvider(inner, cache_dir=tmp_path / "cache")
        assert cache.invalidate("nonexistent", "entry") is False

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_invalidate_does_not_affect_other_entries(self, tmp_path):
        """invalidate() only removes the specified entry, not others."""
        inner = CallableProvider(lambda s, u: "r")
        cache_dir = tmp_path / "cache"
        cache = CacheProvider(inner, cache_dir=cache_dir)

        cache.complete("sys1", "usr1")
        cache.complete("sys2", "usr2")
        cache.complete("sys3", "usr3")

        cache.invalidate("sys2", "usr2")
        assert len(list(cache_dir.glob("*.json"))) == 2
        # Re-querying the invalidated entry should call the provider again
        cache.complete("sys2", "usr2")
        assert len(list(cache_dir.glob("*.json"))) == 3

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_invalidate_then_query_calls_provider(self, tmp_path):
        """After invalidation, the next query should call the underlying provider."""
        call_count = [0]

        def fn(sys_prompt, usr_prompt):
            call_count[0] += 1
            return f"response_{call_count[0]}"

        inner = CallableProvider(fn)
        cache = CacheProvider(inner, cache_dir=tmp_path / "cache")

        first = cache.complete("s", "u")
        assert call_count[0] == 1

        cache.invalidate("s", "u")
        second = cache.complete("s", "u")
        assert call_count[0] == 2
        assert second != first

    @pytest.mark.lmtrust(layer="L4", direction="D1")
    def test_invalidate_on_disabled_cache(self, tmp_path):
        """invalidate() on disabled cache returns False (no files written)."""
        inner = CallableProvider(lambda s, u: "r")
        cache = CacheProvider(inner, cache_dir=tmp_path / "cache", enabled=False)
        cache.complete("s", "u")
        assert cache.invalidate("s", "u") is False