"""A small stale-while-revalidate cache for slow loaders (headline pages take seconds to build).

    cache = SWRCache(ttl=600, max_stale=7200)
    entry = cache.get(key, loader)      # entry.value, entry.fetched_at, entry.refreshing

- Fresh (younger than `ttl`): returned as is.
- Stale (younger than `max_stale`): returned at once, and ONE background thread reloads it.
  Readers never wait for a refresh, and a failed refresh keeps the old value.
- Missing or too old: loaded in the caller's thread. Concurrent callers for the same key wait for
  that one load instead of all hitting the network.
- A failed foreground load raises to the caller and caches nothing, so the next call retries.

No Streamlit imports: the app keeps one instance per server (st.cache_resource), shared by all
readers, and it can be tested on its own.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Hashable


@dataclass(frozen=True)
class Entry:
    value: Any
    fetched_at: datetime        # UTC
    refreshing: bool = False    # a background reload is running

    def age_s(self, now: datetime | None = None) -> float:
        return ((now or datetime.now(timezone.utc)) - self.fetched_at).total_seconds()


class SWRCache:
    def __init__(self, ttl: float = 600, max_stale: float = 7200, wait_s: float = 120,
                 clock: Callable[[], datetime] | None = None):
        self.ttl, self.max_stale, self.wait_s = ttl, max_stale, wait_s
        self._now = clock or (lambda: datetime.now(timezone.utc))
        self._lock = threading.Lock()
        self._entries: dict[Hashable, Entry] = {}
        self._loading: dict[Hashable, threading.Event] = {}
        self.last_error: dict[Hashable, str] = {}

    def peek(self, key: Hashable) -> Entry | None:
        with self._lock:
            e = self._entries.get(key)
            return Entry(e.value, e.fetched_at, key in self._loading) if e else None

    def get(self, key: Hashable, loader: Callable[[], Any]) -> Entry:
        with self._lock:
            e = self._entries.get(key)
            age = (self._now() - e.fetched_at).total_seconds() if e else None
            if e is not None and age < self.ttl:
                return e
            if e is not None and age < self.max_stale:
                if key not in self._loading:
                    self._loading[key] = threading.Event()
                    threading.Thread(target=self._refresh, args=(key, loader), daemon=True,
                                     name=f"swr-refresh-{key}").start()
                return Entry(e.value, e.fetched_at, True)
            waiting = self._loading.get(key)
            if waiting is None:
                self._loading[key] = threading.Event()
        if waiting is not None:          # someone else is loading this key: wait for them
            waiting.wait(self.wait_s)
            with self._lock:
                e = self._entries.get(key)
            if e is not None and (self._now() - e.fetched_at).total_seconds() < self.max_stale:
                return e
            return self._store(key, loader())   # their load failed or timed out: try ourselves
        try:
            return self._store(key, loader())
        finally:
            self._done(key)

    def warm(self, key: Hashable, loader: Callable[[], Any]) -> bool:
        """Load `key` in the background if it isn't cached or loading yet. True if a load started."""
        with self._lock:
            if key in self._entries or key in self._loading:
                return False
            self._loading[key] = threading.Event()
        threading.Thread(target=self._refresh, args=(key, loader), daemon=True, name=f"swr-warm-{key}").start()
        return True

    def invalidate(self, key: Hashable) -> None:
        with self._lock:
            self._entries.pop(key, None)

    # ---------------- internals ----------------
    def _store(self, key: Hashable, value: Any) -> Entry:
        e = Entry(value, self._now())
        with self._lock:
            self._entries[key] = e
            self.last_error.pop(key, None)
        return e

    def _done(self, key: Hashable) -> None:
        with self._lock:
            ev = self._loading.pop(key, None)
        if ev is not None:
            ev.set()

    def _refresh(self, key: Hashable, loader: Callable[[], Any]) -> None:
        try:
            self._store(key, loader())
        except Exception as e:  # keep serving the stale value; remember why the refresh failed
            with self._lock:
                self.last_error[key] = f"{e.__class__.__name__}: {e}"
        finally:
            self._done(key)
