"""test_cache_robustness.py — the cache must never break the call it caches.

Found by running the concurrent dogfood test repeatedly: on Windows, deleting a
cache file that another thread has open raises PermissionError, and that error
escaped `CacheProvider.complete()`, aborting a real LLM call. With
`lmtrust batch --max-workers N` several threads do race on the same key, so this
was a live defect, not a theoretical one.
"""

from __future__ import annotations

import json

from lmtrust.analyze import CallableProvider
from lmtrust.cache import CacheProvider


def _counting_provider(response: str = '{"ok": true}'):
    calls = [0]

    def fn(_system, _user):
        calls[0] += 1
        return response

    return CallableProvider(fn), calls


def test_a_corrupt_entry_is_replaced_without_failing_the_call(tmp_path):
    provider, calls = _counting_provider()
    cache = CacheProvider(provider, cache_dir=tmp_path)
    key = CacheProvider._cache_key("sys", "usr")
    (tmp_path / f"{key}.json").write_text("{not json", encoding="utf-8")

    assert cache.complete("sys", "usr") == '{"ok": true}'
    assert calls[0] == 1


def test_an_undeletable_entry_does_not_abort_the_call(tmp_path, monkeypatch):
    """Windows refuses to delete a file another thread holds open."""
    provider, calls = _counting_provider()
    cache = CacheProvider(provider, cache_dir=tmp_path)
    key = CacheProvider._cache_key("sys", "usr")
    (tmp_path / f"{key}.json").write_text("{not json", encoding="utf-8")

    real_unlink = type(tmp_path).unlink

    def locked_unlink(self, *args, **kwargs):
        if self.name.endswith(".json"):
            raise PermissionError(13, "file is in use by another process")
        return real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(type(tmp_path), "unlink", locked_unlink)

    assert cache.complete("sys", "usr") == '{"ok": true}', "the call must still succeed"
    assert calls[0] == 1


def test_a_failed_write_still_returns_the_response(tmp_path, monkeypatch):
    provider, _calls = _counting_provider("answer")
    cache = CacheProvider(provider, cache_dir=tmp_path)

    def locked_replace(self, target):
        raise PermissionError(13, "cannot replace an open file")

    monkeypatch.setattr(type(tmp_path), "replace", locked_replace, raising=False)

    assert cache.complete("sys", "usr") == "answer"


def test_statistics_still_account_for_every_call(tmp_path, monkeypatch):
    """A failure in the cache layer must not silently drop a counted call."""
    provider, _calls = _counting_provider()
    cache = CacheProvider(provider, cache_dir=tmp_path)
    key = CacheProvider._cache_key("sys", "usr")
    (tmp_path / f"{key}.json").write_text("{not json", encoding="utf-8")

    real_unlink = type(tmp_path).unlink

    def locked_unlink(self, *args, **kwargs):
        if self.name.endswith(".json"):
            raise PermissionError(13, "file is in use")
        return real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(type(tmp_path), "unlink", locked_unlink)

    cache.complete("sys", "usr")

    assert cache.stats["total"] == 1
    assert cache.stats["misses"] == 1


def test_a_cached_entry_is_served_without_calling_the_provider(tmp_path):
    provider, calls = _counting_provider()
    cache = CacheProvider(provider, cache_dir=tmp_path)

    first = cache.complete("sys", "usr")
    second = cache.complete("sys", "usr")

    assert first == second
    assert calls[0] == 1
    assert cache.stats == {"hits": 1, "misses": 1, "total": 2}


def test_disabled_cache_always_calls_the_provider(tmp_path):
    provider, calls = _counting_provider()
    cache = CacheProvider(provider, cache_dir=tmp_path, enabled=False)

    cache.complete("sys", "usr")
    cache.complete("sys", "usr")

    assert calls[0] == 2
    assert not list(tmp_path.glob("*.json"))


def test_clear_removes_entries(tmp_path):
    provider, _calls = _counting_provider()
    cache = CacheProvider(provider, cache_dir=tmp_path)
    cache.complete("sys", "usr")
    assert list(tmp_path.glob("*.json"))

    assert cache.clear() == 1
    assert not list(tmp_path.glob("*.json"))


def test_invalidate_removes_one_entry(tmp_path):
    provider, calls = _counting_provider()
    cache = CacheProvider(provider, cache_dir=tmp_path)
    cache.complete("sys", "usr")

    assert cache.invalidate("sys", "usr") is True
    assert cache.invalidate("sys", "usr") is False

    cache.complete("sys", "usr")
    assert calls[0] == 2


def test_entries_are_json_with_a_response_field(tmp_path):
    provider, _calls = _counting_provider("hello")
    cache = CacheProvider(provider, cache_dir=tmp_path)
    cache.complete("sys", "usr")

    (entry,) = tmp_path.glob("*.json")
    payload = json.loads(entry.read_text(encoding="utf-8"))
    assert payload["response"] == "hello"
    assert "timestamp" in payload
