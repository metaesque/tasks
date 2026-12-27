"""Lock-free copy-on-write snapshot cache and in-flight activity tracker."""

from __future__ import annotations

import threading
import time
from typing import Any, Callable, Dict, Mapping, Optional, Sequence, Tuple


class StatusSnapshotCache:
    """Serves lock-free <5ms status snapshots and tracks mid-flight work."""

    DEFAULT_TTL_SEC: float = 1.5

    def __init__(
        self,
        ttl_sec: float = DEFAULT_TTL_SEC,
        clock_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        """Initialize snapshot TTL, clock seam, and copy-on-write state."""
        self._ttl_sec = max(0.0, float(ttl_sec))
        self._clock_fn = clock_fn
        self._write_lock = threading.Lock()
        self._refresh_lock = threading.Lock()
        self._snapshots: Dict[str, Tuple[float, Dict[str, Any]]] = {}
        self._activities: Dict[str, Dict[str, Any]] = {}
        self._active_tuple: Tuple[Dict[str, Any], ...] = ()
        self._activity_seq: int = 0
        self._hits: int = 0
        self._misses: int = 0
        self._stale_serves: int = 0

    def beginActivity(
        self,
        kind: str = "op",
        meta: Optional[Mapping[str, Any]] = None,
    ) -> str:
        """Register an active in-flight operation and return its token."""
        clean_kind = str(kind or "op").strip() or "op"
        started = float(self._clock_fn())
        extra = dict(meta) if isinstance(meta, Mapping) else {}
        with self._write_lock:
            self._activity_seq += 1
            token = f"{clean_kind}-{self._activity_seq}"
            rec = {
                "token": token,
                "kind": clean_kind,
                "started_mono": started,
                "meta": extra,
            }
            self._activities[token] = rec
            self._active_tuple = tuple(self._activities.values())
            return token

    def endActivity(self, token: Optional[str]) -> bool:
        """Unregister a completed in-flight operation token."""
        if not token:
            return False
        key = str(token)
        with self._write_lock:
            removed = self._activities.pop(key, None) is not None
            if removed:
                self._active_tuple = tuple(self._activities.values())
            return removed

    def hasActiveWork(self, kinds: Optional[Sequence[str]] = None) -> bool:
        """Return True lock-free when any matching activity is mid-flight."""
        active = self._active_tuple
        if not active:
            return False
        if not kinds:
            return True
        wanted = {str(k).strip().lower() for k in kinds if str(k).strip()}
        if not wanted:
            return True
        return any(str(item.get("kind") or "").lower() in wanted for item in active)

    def activeSummary(self) -> Dict[str, Any]:
        """Return a lock-free snapshot of active mid-flight operations."""
        active = self._active_tuple
        now = float(self._clock_fn())
        items = [
            {
                "token": rec["token"],
                "kind": rec["kind"],
                "elapsed_ms": round(max(0.0, (now - float(rec["started_mono"])) * 1000.0), 1),
                "meta": dict(rec["meta"]),
            }
            for rec in active
        ]
        kinds = sorted({rec["kind"] for rec in active})
        return {
            "active_count": len(items),
            "active_kinds": kinds,
            "in_flight": items,
        }

    def getCached(self, scope_key: str = "") -> Optional[Dict[str, Any]]:
        """Read the latest cached snapshot for scope_key without locks."""
        entry = self._snapshots.get(str(scope_key or ""))
        if entry is None:
            return None
        return dict(entry[1])

    def store(
        self,
        payload: Mapping[str, Any],
        scope_key: str = "",
    ) -> Dict[str, Any]:
        """Atomically publish a copy-on-write snapshot for scope_key."""
        key = str(scope_key or "")
        frozen = dict(payload)
        now = float(self._clock_fn())
        with self._write_lock:
            updated = dict(self._snapshots)
            updated[key] = (now, frozen)
            self._snapshots = updated
        return dict(frozen)

    def invalidate(self, scope_key: Optional[str] = None) -> None:
        """Invalidate one scope_key or all cached snapshots copy-on-write."""
        with self._write_lock:
            if scope_key is None:
                self._snapshots = {}
                return
            key = str(scope_key)
            if key in self._snapshots:
                updated = dict(self._snapshots)
                updated.pop(key, None)
                self._snapshots = updated

    def getOrRefresh(
        self,
        builder_fn: Callable[[], Mapping[str, Any]],
        scope_key: str = "",
        force: bool = False,
        allow_stale_on_busy: bool = True,
    ) -> Dict[str, Any]:
        """Serve fresh cache lock-free, or try-lock refresh without blocking."""
        key = str(scope_key or "")
        now = float(self._clock_fn())
        entry = self._snapshots.get(key)
        if (
            not force
            and entry is not None
            and (self._ttl_sec > 0.0 and (now - entry[0]) < self._ttl_sec)
        ):
            self._hits += 1
            return dict(entry[1])

        acquired = self._refresh_lock.acquire(blocking=False)
        if not acquired:
            if allow_stale_on_busy and entry is not None:
                self._stale_serves += 1
                return dict(entry[1])
            built = dict(builder_fn())
            self._misses += 1
            return self.store(built, scope_key=key)

        try:
            latest = self._snapshots.get(key)
            now_after = float(self._clock_fn())
            if (
                not force
                and latest is not None
                and (self._ttl_sec > 0.0 and (now_after - latest[0]) < self._ttl_sec)
            ):
                self._hits += 1
                return dict(latest[1])
            built = dict(builder_fn())
            self._misses += 1
            return self.store(built, scope_key=key)
        finally:
            self._refresh_lock.release()

    def getFastSnapshot(
        self,
        builder_fn: Callable[[], Mapping[str, Any]],
        scope_key: str = "",
        overlay_fn: Optional[Callable[[Dict[str, Any]], None]] = None,
        defer_refresh_when_active: bool = True,
    ) -> Dict[str, Any]:
        """Serve cached snapshot immediately when busy/active and apply overlay."""
        key = str(scope_key or "")
        entry = self._snapshots.get(key)
        if defer_refresh_when_active and entry is not None and self.hasActiveWork():
            self._stale_serves += 1
            snap = dict(entry[1])
        else:
            snap = self.getOrRefresh(
                builder_fn,
                scope_key=key,
                force=False,
                allow_stale_on_busy=True,
            )
        if overlay_fn is not None:
            overlay_fn(snap)
        return snap

    def stats(self) -> Dict[str, Any]:
        """Return lock-free cache hit, miss, stale-serve, and activity metrics."""
        return {
            "ttl_sec": self._ttl_sec,
            "entry_count": len(self._snapshots),
            "active_count": len(self._active_tuple),
            "hits": self._hits,
            "misses": self._misses,
            "stale_serves": self._stale_serves,
        }
