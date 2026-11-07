"""LLM response cache for analyze/generate calls.

Caches LLM responses by SHA256(system_prompt + user_prompt) to avoid
repeated expensive LLM calls during development and testing.

Cache is stored as JSON files in ``.lmtrust_cache/`` directory.
Each cache entry contains the prompt hash, timestamp, and response text.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

DEFAULT_CACHE_DIR = ".lmtrust_cache"


@runtime_checkable
class _LLMProtocol(Protocol):
    """Minimal protocol for LLM providers that can be cached."""

    def complete(self, system_prompt: str, user_prompt: str) -> str: ...


class CacheProvider:
    """Wraps an LLM provider with thread-safe disk-based caching.

    Args:
        provider: The underlying LLM provider (OpenAIProvider, CallableProvider, etc.)
        cache_dir: Directory for cache files. Defaults to ``.lmtrust_cache``.
        enabled: If True, cache hits return stored responses.
                 If False, always calls the underlying provider (but still writes to cache).
    """

    def __init__(
        self,
        provider: Any,
        cache_dir: str | Path = DEFAULT_CACHE_DIR,
        enabled: bool = True,
    ) -> None:
        self._provider = provider
        self._cache_dir = Path(cache_dir)
        self._enabled = enabled
        self._hits = 0
        self._misses = 0
        self._lock = threading.Lock()

        if self._enabled:
            self._cache_dir.mkdir(parents=True, exist_ok=True)

    def complete(self, system_prompt: str, user_prompt: str) -> str:
        """Query the LLM, returning cached response if available."""
        key = self._cache_key(system_prompt, user_prompt)
        cache_file = self._cache_dir / f"{key}.json"

        if self._enabled and cache_file.exists():
            try:
                entry = json.loads(cache_file.read_text(encoding="utf-8-sig"))
                with self._lock:
                    self._hits += 1
                return entry["response"]
            except (json.JSONDecodeError, KeyError, OSError):
                # Corrupted or half-written entry (two threads racing on the same
                # key produce this constantly). Deleting it is best effort: on
                # Windows another thread may hold the file open, and an unlink
                # then raises PermissionError. Letting that escape aborted the
                # LLM call — the cache is an optimisation and must never fail it.
                try:
                    cache_file.unlink(missing_ok=True)
                except OSError:
                    # Best effort: another thread may hold it open on Windows.
                    pass

        # Cache miss — call the underlying provider
        with self._lock:
            self._misses += 1

        response = self._provider.complete(system_prompt, user_prompt)

        # Write to cache
        if self._enabled and response:
            self._write_entry(cache_file, key, system_prompt, user_prompt, response)

        return response

    def clear(self) -> int:
        """Remove all cache files. Returns count of files removed."""
        if not self._cache_dir.exists():
            return 0
        count = 0
        with self._lock:
            for f in list(self._cache_dir.glob("*.json")):
                try:
                    f.unlink(missing_ok=True)
                    count += 1
                except OSError:
                    # Best effort: one locked file must not abort clearing the rest.
                    pass
        return count

    def invalidate(self, system_prompt: str, user_prompt: str) -> bool:
        """Remove a specific cache entry by prompt pair.

        Used by self-healing retry loops to evict broken LLM responses
        so they are not served on subsequent runs.

        Returns True if the entry was found and removed, False otherwise.
        """
        key = self._cache_key(system_prompt, user_prompt)
        cache_file = self._cache_dir / f"{key}.json"
        with self._lock:
            if cache_file.exists():
                cache_file.unlink(missing_ok=True)
                return True
        return False

    @property
    def stats(self) -> dict[str, int]:
        """Return cache statistics: hits, misses, total calls."""
        with self._lock:
            return {"hits": self._hits, "misses": self._misses, "total": self._hits + self._misses}

    @staticmethod
    def _cache_key(system_prompt: str, user_prompt: str) -> str:
        """Generate SHA256 hash of system+user prompt."""
        combined = system_prompt + "\n---\n" + user_prompt
        return hashlib.sha256(combined.encode("utf-8")).hexdigest()

    def _write_entry(
        self,
        path: Path,
        key: str,
        system_prompt: str,
        user_prompt: str,
        response: str,
    ) -> None:
        """Write a cache entry to disk atomically."""
        entry = {
            "key": key,
            "timestamp": time.time(),
            "system_prompt_hash": hashlib.sha256(system_prompt.encode()).hexdigest(),
            "user_prompt_hash": hashlib.sha256(user_prompt.encode()).hexdigest(),
            "response": response,
        }
        temp_file = path.with_suffix(f".tmp.{os.getpid()}.{threading.get_ident()}")
        try:
            temp_file.write_text(json.dumps(entry, indent=2, ensure_ascii=False), encoding="utf-8")
            temp_file.replace(path)
        except OSError:
            try:
                temp_file.unlink(missing_ok=True)
            except OSError:
                # Cleanup is best effort; never mask the caller's real work.
                pass