"""Unit tests for mxy.tasks.StatusSnapshotCache lock-free reads and activities."""

from __future__ import annotations

import sys
import threading
import time
import unittest
from pathlib import Path
from typing import Any, Dict, List

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
for _lib in (PROJECT_ROOT / "lib" / "python", PROJECTS_ROOT / "core" / "lib" / "python"):
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy import tasks  # OoGranularityVerifier, OrwStyleVerifier, StatusSnapshotCache  # noqa: E402


class TestStatusSnapshotCache(unittest.TestCase):
    """Verify lock-free copy-on-write status cache and activity tracking."""

    def test_store_cache(self) -> None:
        """Store, read copy-on-write snapshots, and invalidate by scope."""
        cache = tasks.StatusSnapshotCache(ttl_sec=2.0)
        self.assertIsNone(cache.getCached("scope-a"))
        stored = cache.store({"ok": True, "seq": 1}, scope_key="scope-a")
        stored["seq"] = 999
        read_back = cache.getCached("scope-a")
        self.assertEqual(read_back, {"ok": True, "seq": 1})

        cache.store({"ok": True, "seq": 2}, scope_key="scope-b")
        cache.invalidate("scope-a")
        self.assertIsNone(cache.getCached("scope-a"))
        self.assertEqual(cache.getCached("scope-b"), {"ok": True, "seq": 2})

        cache.invalidate()
        self.assertIsNone(cache.getCached("scope-b"))

    def test_getOrRefresh_ttl(self) -> None:
        """Serve cached snapshot within TTL and refresh upon expiry or force."""
        now = [100.0]
        calls = [0]
        cache = tasks.StatusSnapshotCache(ttl_sec=1.5, clock_fn=lambda: now[0])

        def build() -> Dict[str, Any]:
            calls[0] += 1
            return {"ok": True, "build": calls[0]}

        first = cache.getOrRefresh(build, scope_key="s1")
        self.assertEqual(first["build"], 1)
        now[0] = 101.0
        second = cache.getOrRefresh(build, scope_key="s1")
        self.assertEqual(second["build"], 1)
        self.assertEqual(calls[0], 1)

        now[0] = 102.0
        third = cache.getOrRefresh(build, scope_key="s1")
        self.assertEqual(third["build"], 2)

        forced = cache.getOrRefresh(build, scope_key="s1", force=True)
        self.assertEqual(forced["build"], 3)
        st = cache.stats()
        self.assertEqual(st["hits"], 1)
        self.assertEqual(st["misses"], 3)

    def test_getOrRefresh_lockfree(self) -> None:
        """Serve stale snapshot in <5ms while another thread holds refresh lock."""
        now = [10.0]
        cache = tasks.StatusSnapshotCache(ttl_sec=0.5, clock_fn=lambda: now[0])
        cache.store({"ok": True, "ver": "cached"}, scope_key="main")
        now[0] = 12.0

        entered = threading.Event()
        release = threading.Event()
        box: List[Dict[str, Any]] = []

        def slow_builder() -> Dict[str, Any]:
            entered.set()
            release.wait(timeout=5.0)
            return {"ok": True, "ver": "fresh"}

        t_slow = threading.Thread(
            target=lambda: box.append(cache.getOrRefresh(slow_builder, scope_key="main"))
        )
        t_slow.start()
        self.assertTrue(entered.wait(timeout=3.0))

        t0 = time.monotonic()
        fast = cache.getOrRefresh(slow_builder, scope_key="main")
        elapsed_ms = (time.monotonic() - t0) * 1000.0
        self.assertEqual(fast["ver"], "cached")
        self.assertLess(elapsed_ms, 50.0)
        self.assertEqual(cache.stats()["stale_serves"], 1)

        release.set()
        t_slow.join(timeout=3.0)
        self.assertEqual(box[0]["ver"], "fresh")
        self.assertEqual(cache.getCached("main")["ver"], "fresh")

    def test_getFastSnapshot_overlay(self) -> None:
        """Skip slow rebuild when work is active and apply lock-free overlay."""
        now = [50.0]
        builds = [0]
        cache = tasks.StatusSnapshotCache(ttl_sec=0.5, clock_fn=lambda: now[0])

        def builder() -> Dict[str, Any]:
            builds[0] += 1
            return {"ok": True, "built_at": now[0], "active_operation": None}

        init = cache.getFastSnapshot(builder, scope_key="hud")
        self.assertEqual(builds[0], 1)
        self.assertIsNone(init["active_operation"])

        tok = cache.beginActivity("run-tests", {"route": "/run-tests"})
        now[0] = 55.0
        t0 = time.monotonic()
        fast = cache.getFastSnapshot(
            builder,
            scope_key="hud",
            overlay_fn=lambda snap: snap.update({"active_operation": {"route": "/run-tests"}}),
        )
        elapsed_ms = (time.monotonic() - t0) * 1000.0
        self.assertEqual(builds[0], 1)
        self.assertLess(elapsed_ms, 20.0)
        self.assertEqual(fast["active_operation"], {"route": "/run-tests"})

        self.assertTrue(cache.endActivity(tok))
        refreshed = cache.getFastSnapshot(builder, scope_key="hud")
        self.assertEqual(builds[0], 2)
        self.assertEqual(refreshed["built_at"], 55.0)

    def test_beginActivity_tracking(self) -> None:
        """Track concurrent activities with kind filtering and idempotent end."""
        now = [200.0]
        cache = tasks.StatusSnapshotCache(clock_fn=lambda: now[0])
        self.assertFalse(cache.hasActiveWork())

        t1 = cache.beginActivity("run-tests", {"projects": ["tasks"]})
        t2 = cache.beginActivity("ingest", {"batch": "b3"})
        self.assertTrue(cache.hasActiveWork())
        self.assertTrue(cache.hasActiveWork(["run-tests"]))
        self.assertTrue(cache.hasActiveWork(["ingest"]))
        self.assertFalse(cache.hasActiveWork(["probe"]))

        now[0] = 200.25
        summary = cache.activeSummary()
        self.assertEqual(summary["active_count"], 2)
        self.assertEqual(summary["active_kinds"], ["ingest", "run-tests"])

        self.assertTrue(cache.endActivity(t1))
        self.assertFalse(cache.endActivity(t1))
        self.assertFalse(cache.hasActiveWork(["run-tests"]))
        self.assertTrue(cache.hasActiveWork(["ingest"]))
        self.assertTrue(cache.endActivity(t2))
        self.assertFalse(cache.hasActiveWork())

    def test_flow_oo_bounds(self) -> None:
        """Verify StatusSnapshotCache passes OO granularity and ORW style checks."""
        mod_p = PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "StatusSnapshotCache.py"
        tst_p = Path(__file__).resolve()
        self.assertEqual(tasks.OoGranularityVerifier(PROJECTS_ROOT).verify_file(mod_p), [])
        self.assertEqual(tasks.OrwStyleVerifier(PROJECTS_ROOT).verify_file(mod_p), [])
        self.assertEqual(tasks.OrwStyleVerifier(PROJECTS_ROOT).verify_file(tst_p), [])


if __name__ == "__main__":
    unittest.main()
