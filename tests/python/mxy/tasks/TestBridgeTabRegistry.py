"""Unit tests for mxy.tasks.BridgeTabRegistry."""

from __future__ import annotations

from pathlib import Path
import sys
import threading
import unittest
from typing import Any, Dict, List

_PROJECTS_ROOT = Path(__file__).resolve().parents[5]
for _rel in ("core/lib/python", "tasks/lib/python"):
    _lib = _PROJECTS_ROOT / _rel
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy import tasks  # BridgeTabRegistry  # noqa: E402


class _FakeClock:
    """Deterministic injectable monotonic, wall, and CPU clock helper."""

    def __init__(self, mono: float = 1000.0, wall: float = 1766570400.0) -> None:
        """Initialize deterministic monotonic, wall, and CPU clock counters."""
        self.mono = mono
        self.wall = wall
        self.cpu = 10.0

    def advance(self, sec: float, cpu_sec: float = 0.0) -> None:
        """Advance monotonic, wall, and thread-CPU clocks simultaneously."""
        self.mono += sec
        self.wall += sec
        self.cpu += cpu_sec


class _FakeHandler:
    """Minimal HTTP handler stub capturing _send_json responses."""

    def __init__(self, registry: Any = None) -> None:
        """Bind optional server.tab_registry and response capture buffer."""
        self.server = type("Srv", (), {"tab_registry": registry})()
        self.calls: List[Dict[str, Any]] = []

    def _send_json(self, status: int, payload: Dict[str, Any], origin: str = "") -> None:
        """Record status, payload, and CORS origin for assertions."""
        self.calls.append({"status": status, "payload": payload, "origin": origin})


class TestBridgeTabRegistry(unittest.TestCase):
    """Tests for BridgeTabRegistry rolling windows, CPU timing, and heartbeats."""

    def _make_registry(
        self, stale_sec: float = 120.0
    ) -> tuple[Any, _FakeClock]:
        """Construct an isolated BridgeTabRegistry with deterministic clocks."""
        clk = _FakeClock()
        reg = tasks.BridgeTabRegistry(
            stale_sec=stale_sec,
            mono_clock=lambda: clk.mono,
            wall_clock=lambda: clk.wall,
            cpu_clock=lambda: clk.cpu,
        )
        return reg, clk

    def test_classify_request(self) -> None:
        """Separate /status, /ping, /tabs, and OPTIONS polls from commands."""
        cls = tasks.BridgeTabRegistry
        self.assertTrue(cls.classify_request("GET", "/status"))
        self.assertTrue(cls.classify_request("GET", "/status?tab_id=7"))
        self.assertTrue(cls.classify_request("GET", "/ping"))
        self.assertTrue(cls.classify_request("GET", "/tabs"))
        self.assertTrue(cls.classify_request("OPTIONS", "/ingest"))
        self.assertFalse(cls.classify_request("POST", "/ingest"))
        self.assertFalse(cls.classify_request("POST", "/run-tests"))
        self.assertFalse(cls.classify_request("GET", "/workspace-files"))

    def test_extract_heartbeat_from_query(self) -> None:
        """Extract sanitized title, sprint, turn, and JS-heap fields from query."""
        parsed = tasks.BridgeTabRegistry.extract_heartbeat_from_query(
            {
                "title": ["  Sprint   CHELAX-TABS  "],
                "sprint_id": ["CHELAX-TABS"],
                "sprint_status": ["RUNNING"],
                "batch_id": ["B1"],
                "turn_count": ["12"],
                "kv_tokens": ["42000"],
                "heap_used_bytes": ["104857600"],
                "heap_limit_mb": ["4096.5"],
            }
        )
        self.assertEqual(parsed["title"], "Sprint CHELAX-TABS")
        self.assertEqual(parsed["sprint_id"], "CHELAX-TABS")
        self.assertEqual(parsed["batch_id"], "B1")
        self.assertEqual(parsed["turn_count"], 12)
        self.assertEqual(parsed["kv_tokens"], 42000)
        self.assertEqual(parsed["js_heap_used_bytes"], 104857600)
        self.assertEqual(parsed["js_heap_limit_mb"], 4096.5)

    def test_begin_timing(self) -> None:
        """Compute wall_ms and cpu_ms from begin_timing and clock advance."""
        reg, clk = self._make_registry()
        started = reg.begin_timing()
        clk.advance(0.125, cpu_sec=0.035)
        rec = reg.record_request(
            "POST", "/ingest", started_timing=started, tab_id=11
        )
        self.assertEqual(rec["tab_id"], 11)
        self.assertFalse(rec["is_poll"])
        self.assertAlmostEqual(rec["wall_ms"], 125.0, places=2)
        self.assertAlmostEqual(rec["cpu_ms"], 35.0, places=2)

    def test_record_request_windows(self) -> None:
        """Aggregate 1m, 10m, and 60m windows and expire entries older than 60m."""
        reg, clk = self._make_registry(stale_sec=4000.0)
        reg.record_request("POST", "/ingest", wall_ms=100.0, cpu_ms=20.0, tab_id=5)
        clk.advance(3500.0)
        reg.record_request("POST", "/probe", wall_ms=200.0, cpu_ms=40.0, tab_id=5)
        clk.advance(200.0)
        reg.record_request("POST", "/pack", wall_ms=50.0, cpu_ms=10.0, tab_id=5)
        clk.advance(20.0)
        reg.record_request("POST", "/run-tests", wall_ms=150.0, cpu_ms=30.0, tab_id=5)

        pay = reg.build_tabs_payload()
        self.assertEqual(len(pay["tabs"]), 1)
        wins = pay["tabs"][0]["windows"]
        # First event aged 3720s (>3600s) and was pruned.
        self.assertEqual(wins["1m"]["commands"]["count"], 2)
        self.assertAlmostEqual(wins["1m"]["commands"]["avg_wall_ms"], 100.0, places=2)
        self.assertAlmostEqual(wins["1m"]["commands"]["avg_cpu_ms"], 20.0, places=2)
        self.assertEqual(wins["10m"]["commands"]["count"], 3)
        self.assertAlmostEqual(wins["10m"]["commands"]["total_wall_ms"], 400.0, places=2)
        self.assertEqual(wins["60m"]["commands"]["count"], 3)

    def test_record_request_separation(self) -> None:
        """Keep /status poll metrics strictly separate from command metrics."""
        reg, _clk = self._make_registry()
        for _ in range(4):
            reg.record_request("GET", "/status", wall_ms=2.0, cpu_ms=0.5, tab_id=9)
        reg.record_request("POST", "/ingest", wall_ms=120.0, cpu_ms=30.0, tab_id=9)

        wins = reg.build_tabs_payload()["tabs"][0]["windows"]["1m"]
        self.assertEqual(wins["polls"]["count"], 4)
        self.assertAlmostEqual(wins["polls"]["avg_wall_ms"], 2.0, places=2)
        self.assertEqual(wins["commands"]["count"], 1)
        self.assertAlmostEqual(wins["commands"]["avg_wall_ms"], 120.0, places=2)
        self.assertAlmostEqual(wins["commands"]["avg_cpu_ms"], 30.0, places=2)

    def test_record_request_merge(self) -> None:
        """Merge fallback chat_scope history when authoritative tab_id arrives."""
        reg, clk = self._make_registry()
        reg.record_request(
            "POST",
            "/pack",
            wall_ms=40.0,
            cpu_ms=10.0,
            chat_scope="/u/1/app/chat99",
        )
        clk.advance(5.0)
        reg.record_request(
            "POST",
            "/ingest",
            wall_ms=60.0,
            cpu_ms=20.0,
            tab_id=77,
            chat_scope="/u/1/app/chat99",
        )
        tabs = reg.build_tabs_payload()["tabs"]
        self.assertEqual(len(tabs), 1)
        self.assertEqual(tabs[0]["tab_id"], 77)
        self.assertEqual(tabs[0]["account_slot"], "1")
        self.assertEqual(tabs[0]["windows"]["1m"]["commands"]["count"], 2)
        self.assertAlmostEqual(
            tabs[0]["windows"]["1m"]["commands"]["avg_wall_ms"], 50.0, places=2
        )

    def test_update_heartbeat_heap(self) -> None:
        """Store title, sprint metadata, and derive MB from JS heap bytes."""
        reg, _clk = self._make_registry()
        row = reg.update_heartbeat(
            {
                "tab_id": 21,
                "title": "todo: Sprint CHELAX-TABS",
                "url": "https://gemini.google.com/u/0/app/abc123",
                "sprint_id": "CHELAX-TABS",
                "sprint_status": "STREAMING",
                "batch_id": "B1-tab-registry",
                "page_state": "STREAMING",
                "js_heap": {
                    "usedJSHeapSize": 209715200,
                    "totalJSHeapSize": 262144000,
                    "jsHeapSizeLimit": 4294967296,
                },
            }
        )
        self.assertEqual(row["tab_id"], 21)
        self.assertEqual(row["chat_scope"], "/u/0/app/abc123")
        self.assertEqual(row["sprint_id"], "CHELAX-TABS")
        self.assertAlmostEqual(row["js_heap_used_mb"], 200.0, places=2)
        self.assertAlmostEqual(row["js_heap_limit_mb"], 4096.0, places=2)

    def test_sync_open_tabs_prune(self) -> None:
        """Prune closed tabs and mark last_focused_tab_id on authoritative sync."""
        reg, _clk = self._make_registry()
        reg.record_request("POST", "/ingest", wall_ms=50.0, cpu_ms=5.0, tab_id=10)
        reg.record_request("POST", "/ingest", wall_ms=70.0, cpu_ms=7.0, tab_id=20)
        synced = reg.sync_open_tabs(
            [
                {
                    "tab_id": 20,
                    "title": "Active Tab",
                    "url": "https://gemini.google.com/app/live20",
                    "active": True,
                    "sprint_id": "CHELAX-TABS",
                }
            ],
            last_focused_tab_id=20,
        )
        self.assertEqual(len(synced), 1)
        self.assertEqual(synced[0]["tab_id"], 20)
        self.assertTrue(synced[0]["focused"])
        self.assertEqual(synced[0]["title"], "Active Tab")
        pay = reg.build_tabs_payload(include_stale=True)
        self.assertEqual([t["tab_id"] for t in pay["tabs"]], [20])

    def test_build_tabs_payload_stale(self) -> None:
        """Filter stale tabs by default and include them when requested."""
        reg, clk = self._make_registry(stale_sec=60.0)
        reg.record_request("POST", "/pack", wall_ms=30.0, cpu_ms=5.0, tab_id=1)
        clk.advance(75.0)
        reg.record_request("POST", "/pack", wall_ms=90.0, cpu_ms=15.0, tab_id=2)

        live_pay = reg.build_tabs_payload(include_stale=False)
        self.assertEqual(live_pay["tab_count"], 1)
        self.assertEqual(live_pay["stale_tab_count"], 1)
        self.assertEqual([t["tab_id"] for t in live_pay["tabs"]], [2])

        all_pay = reg.build_tabs_payload(include_stale=True)
        self.assertEqual([t["tab_id"] for t in all_pay["tabs"]], [1, 2])
        self.assertTrue(all_pay["tabs"][0]["stale"])
        self.assertEqual(all_pay["totals"]["10m"]["commands"]["count"], 2)

    def test_build_status_telemetry(self) -> None:
        """Return compact caller tab summary and server totals for /status."""
        reg, _clk = self._make_registry()
        reg.update_heartbeat({"tab_id": 33, "title": "Tab 33", "heap_mb": 145.5})
        reg.record_request("POST", "/probe", wall_ms=80.0, cpu_ms=12.0, tab_id=33)
        reg.record_request("GET", "/status", wall_ms=1.5, cpu_ms=0.2, tab_id=33)

        telem = reg.build_status_telemetry(tab_id=33)
        self.assertEqual(telem["tab_count"], 1)
        self.assertEqual(telem["tab"]["tab_id"], 33)
        self.assertEqual(telem["tab"]["title"], "Tab 33")
        self.assertAlmostEqual(telem["tab"]["js_heap_used_mb"], 145.5, places=2)
        self.assertEqual(telem["tab"]["windows"]["1m"]["commands"]["count"], 1)
        self.assertEqual(telem["tab"]["windows"]["1m"]["polls"]["count"], 1)
        self.assertEqual(telem["server_totals"]["1m"]["commands"]["count"], 1)

    def test_handle_get_route(self) -> None:
        """Dispatch GET /tabs with query flags and ignore unrelated routes."""
        reg, clk = self._make_registry(stale_sec=30.0)
        reg.record_request("POST", "/ingest", wall_ms=25.0, cpu_ms=4.0, tab_id=4)
        clk.advance(45.0)
        handler = _FakeHandler(registry=reg)

        self.assertFalse(
            tasks.BridgeTabRegistry.handle_get_route(handler, "/status", {}, "")
        )
        matched = tasks.BridgeTabRegistry.handle_get_route(
            handler, "/tabs", {"include_stale": ["1"]}, "https://gemini.google.com"
        )
        self.assertTrue(matched)
        self.assertEqual(len(handler.calls), 1)
        self.assertEqual(handler.calls[0]["status"], 200)
        self.assertEqual(len(handler.calls[0]["payload"]["tabs"]), 1)

    def test_reset(self) -> None:
        """Clear all tracked tabs and events on reset."""
        reg, _clk = self._make_registry()
        reg.record_request("POST", "/ingest", wall_ms=10.0, cpu_ms=2.0, tab_id=8)
        reg.reset()
        pay = reg.build_tabs_payload(include_stale=True)
        self.assertEqual(pay["tab_count"], 0)
        self.assertEqual(pay["tabs"], [])

    def test_flow_concurrency(self) -> None:
        """Handle concurrent multi-thread writes and reads without exceptions."""
        reg = tasks.BridgeTabRegistry()
        errors: List[Exception] = []

        def _worker(tid: int) -> None:
            try:
                for _ in range(25):
                    started = reg.begin_timing()
                    reg.record_request(
                        "POST", "/probe", started_timing=started, tab_id=tid
                    )
                    reg.record_request("GET", "/status", wall_ms=1.0, cpu_ms=0.1, tab_id=tid)
                    reg.build_status_telemetry(tab_id=tid)
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=_worker, args=(i,)) for i in range(1, 5)]
        for th in threads:
            th.start()
        for th in threads:
            th.join()

        self.assertEqual(errors, [])
        pay = reg.build_tabs_payload()
        self.assertEqual(pay["tab_count"], 4)
        self.assertEqual(pay["totals"]["1m"]["commands"]["count"], 100)
        self.assertEqual(pay["totals"]["1m"]["polls"]["count"], 100)
