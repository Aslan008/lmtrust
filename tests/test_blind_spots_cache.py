"""Tests for lmtrust.cache.CacheProvider covering blind spots and contracts.

Covers:
- B8 (HIGH): complete() with corrupted cache file raises json.JSONDecodeError
- B9 (MEDIUM): complete(None, None) raises AttributeError
- B10 (LOW): __init__ with cache_dir pointing to an existing file raises NotADirectoryError
- L0 smoke: cache miss returns provider response
- L1 contract: cache hit returns cached response without calling provider
- L1 contract: stats after 1 hit + 1 miss
- L2 boundary: enabled=False always calls provider, never reads cache
- L2 boundary: empty string response not written to cache
- L4 adversarial: invalidate on non-existent entry returns False
- L4 adversarial: clear on non-existent cache_dir returns 0
- L9 negative: _cache_key is deterministic
- L9 negative: clear removes all .json files and returns count
"""

import hashlib
import json

import pytest

from lmtrust.cache import CacheProvider


class FakeProvider:
    """Minimal LLM provider for testing."""

    def __init__(self, response: str = "response", call_count: int = 0) -> None:
        self._response = response
        self.call_count = call_count

    def complete(self, system_prompt: str, user_prompt: str) -> str:
        self.call_count += 1
        return self._response


# ---------------------------------------------------------------------------
# L0 smoke
# ---------------------------------------------------------------------------

def test_cache_miss_returns_provider_response(tmp_path):
    """L0: On cache miss, complete() returns the provider's response."""
    provider = FakeProvider("response")
    cache = CacheProvider(provider, cache_dir=tmp_path / "cache")

    result = cache.complete("sys", "user")

    assert result == "response"
    assert provider.call_count == 1


# ---------------------------------------------------------------------------
# L1 contract
# ---------------------------------------------------------------------------

def test_cache_hit_returns_cached_response_without_calling_provider(tmp_path):
    """L1: Second call with same prompts returns cached response; provider not called again."""
    provider = FakeProvider("response")
    cache = CacheProvider(provider, cache_dir=tmp_path / "cache")

    first = cache.complete("sys", "user")
    second = cache.complete("sys", "user")

    assert first == "response"
    assert second == "response"
    assert provider.call_count == 1  # provider called only once (on miss)


def test_stats_after_one_hit_and_one_miss(tmp_path):
    """L1: After 1 hit + 1 miss, stats == {'hits': 1, 'misses': 1, 'total': 2}."""
    provider = FakeProvider("response")
    cache = CacheProvider(provider, cache_dir=tmp_path / "cache")

    cache.complete("sys", "user")  # miss
    cache.complete("sys", "user")  # hit

    stats = cache.stats
    assert stats == {"hits": 1, "misses": 1, "total": 2}


# ---------------------------------------------------------------------------
# L2 boundary
# ---------------------------------------------------------------------------

def test_enabled_false_always_calls_provider(tmp_path):
    """L2: With enabled=False, provider is always called and cache is never read."""
    provider = FakeProvider("response")
    cache = CacheProvider(provider, cache_dir=tmp_path / "cache", enabled=False)

    # First call — would be a miss and write to cache if enabled
    cache.complete("sys", "user")
    # Second call — should still call provider, not read cache
    cache.complete("sys", "user")

    assert provider.call_count == 2
    # No cache directory should have been created
    assert not (tmp_path / "cache").exists()


def test_empty_string_response_not_written_to_cache(tmp_path):
    """L2: When provider returns empty string, the response is NOT cached."""
    provider = FakeProvider("")
    cache = CacheProvider(provider, cache_dir=tmp_path / "cache")

    result = cache.complete("sys", "user")

    assert result == ""
    # No .json files should exist in cache dir
    cache_files = list((tmp_path / "cache").glob("*.json"))
    assert cache_files == []


# ---------------------------------------------------------------------------
# B8 (HIGH): corrupted cache file
# ---------------------------------------------------------------------------

def test_corrupted_cache_file_deleted_and_refetched(tmp_path):
    """B8 (FIXED): A corrupted (non-JSON) cache file is deleted and treated as
    a cache miss — the provider is called again instead of crashing.
    """
    cache = CacheProvider(FakeProvider("response"), cache_dir=tmp_path / "cache")

    # Compute the correct cache key for the prompts we will use
    key = CacheProvider._cache_key("sys", "user")
    cache_file = tmp_path / "cache" / f"{key}.json"
    cache_file.write_text("this is not valid json {{{", encoding="utf-8")

    # Should NOT raise — corrupted file is deleted, provider is called
    result = cache.complete("sys", "user")
    assert result == "response"
    # File should now exist but contain valid JSON (re-written after cache miss)
    assert cache_file.exists()
    entry = json.loads(cache_file.read_text(encoding="utf-8"))
    assert entry["response"] == "response"


# ---------------------------------------------------------------------------
# B9 (MEDIUM): complete(None, None) crashes on .encode()
# ---------------------------------------------------------------------------

def test_complete_with_none_prompts_raises_typeerror(tmp_path):
    """B9: complete(None, None) crashes because None cannot be concatenated/encoded.

    The analysis predicted an AttributeError on ``.encode()``, but the actual
    crash happens earlier at ``system_prompt + "\\n---\\n" + user_prompt``
    which raises TypeError (NoneType + str). We accept either exception type
    to document the unguarded-None blind spot robustly.
    """
    cache = CacheProvider(FakeProvider("response"), cache_dir=tmp_path / "cache")

    with pytest.raises((TypeError, AttributeError)):
        cache.complete(None, None)


# ---------------------------------------------------------------------------
# B10 (LOW): __init__ with cache_dir pointing to an existing file
# ---------------------------------------------------------------------------

def test_init_with_cache_dir_as_existing_file_raises_oserror(tmp_path):
    """B10: If cache_dir points to an existing file, mkdir raises an OSError.

    On POSIX this is NotADirectoryError; on Windows pathlib.mkdir with
    exist_ok=True raises FileExistsError. Both are OSError subclasses, so we
    assert on OSError to be cross-platform while still documenting the crash.
    """
    file_path = tmp_path / "a_file"
    file_path.write_text("hello", encoding="utf-8")

    with pytest.raises(OSError):
        CacheProvider(FakeProvider("response"), cache_dir=file_path)


# ---------------------------------------------------------------------------
# L4 adversarial
# ---------------------------------------------------------------------------

def test_invalidate_nonexistent_entry_returns_false(tmp_path):
    """L4: invalidate() on a non-existent entry returns False."""
    cache = CacheProvider(FakeProvider("response"), cache_dir=tmp_path / "cache")

    result = cache.invalidate("sys", "user")

    assert result is False


def test_clear_on_nonexistent_cache_dir_returns_zero(tmp_path):
    """L4: clear() on a non-existent cache_dir returns 0."""
    cache = CacheProvider(FakeProvider("response"), cache_dir=tmp_path / "cache")

    # Remove the cache dir that __init__ created so it no longer exists
    import shutil

    shutil.rmtree(tmp_path / "cache")

    result = cache.clear()

    assert result == 0


# ---------------------------------------------------------------------------
# L9 negative
# ---------------------------------------------------------------------------

def test_cache_key_is_deterministic():
    """L9: _cache_key produces the same hash for identical prompt pairs."""
    key1 = CacheProvider._cache_key("system", "user")
    key2 = CacheProvider._cache_key("system", "user")

    assert key1 == key2
    # And it matches the expected SHA256 of the combined string
    combined = "system" + "\n---\n" + "user"
    expected = hashlib.sha256(combined.encode("utf-8")).hexdigest()
    assert key1 == expected


def test_cache_key_differs_for_different_prompts():
    """L9: _cache_key produces different hashes for different prompt pairs."""
    key1 = CacheProvider._cache_key("system-a", "user")
    key2 = CacheProvider._cache_key("system-b", "user")

    assert key1 != key2


def test_clear_removes_all_json_files_and_returns_count(tmp_path):
    """L9: clear() removes every .json file in the cache dir and returns the count."""
    provider = FakeProvider("response")
    cache = CacheProvider(provider, cache_dir=tmp_path / "cache")

    # Create 3 distinct cache entries
    cache.complete("sys1", "user1")
    cache.complete("sys2", "user2")
    cache.complete("sys3", "user3")

    files_before = list((tmp_path / "cache").glob("*.json"))
    assert len(files_before) == 3

    removed = cache.clear()

    assert removed == 3
    files_after = list((tmp_path / "cache").glob("*.json"))
    assert files_after == []