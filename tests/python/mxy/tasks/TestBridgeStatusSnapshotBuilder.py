"""Unit tests for mxy.tasks.BridgeStatusSnapshotBuilder quota, telemetry, & /status."""

import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from typing import Any, Dict, Optional

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB_PYTHON = PROJECTS_ROOT / "core" / "lib" / "python"
for _lib in (LIB_PYTHON, COMMON_LIB_PYTHON):
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy import tasks  # BridgeStatusSnapshotBuilder, BridgeRuntimeCoordinator, WorkspacePaths  # noqa: E402


class _FakeSnapHandler:
    """Minimal handler double for BridgeStatusSnapshotBuilder tests."""

    BRIDGE_VERSION = "1.13.46"
    verbose = False
    STARTED_AT_NS = 1_765_000_000_111_222_333
    _BRIDGE_RUNTIME_BOX: Dict[str, Any] = {}

    def __init__(self, paths: Any) -> None:
        self.paths = paths

    @staticmethod
    def read_last_test_status(_paths: Any, include_output: bool = False) -> Dict[str, Any]:
        _ = include_output
        return {"ok": True, "meta": {"ok": True}}

    @staticmethod
    def peek_pending_sprint_launch(_paths: Any) -> Optional[Dict[str, Any]]:
        return None


class TestBridgeStatusSnapshotBuilder(unittest.TestCase):
    """Single-SUT tests for BridgeStatusSnapshotBuilder methods."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for sub in tasks.WorkspacePaths.FORMAL_PROJECT_DIRS:
            (self.root / "tasks" / sub).mkdir(parents=True, exist_ok=True)
        (self.root / "hcip" / "data" / "tasks").mkdir(parents=True, exist_ok=True)
        (self.root / "config").mkdir(parents=True, exist_ok=True)
        shutil.copy2(
            PROJECTS_ROOT / "config" / "model_tiers.json",
            self.root / "config" / "model_tiers.json",
        )
        self.paths = tasks.WorkspacePaths(projects_root=self.root)
        self.paths.ensure_dirs()
        _FakeSnapHandler._BRIDGE_RUNTIME_BOX.clear()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_normalize_account_slot(self) -> None:
        """Extracts /u/{N} slot from explicit integer, URL string, or chat_scope."""
        fn = tasks.BridgeStatusSnapshotBuilder.normalizeAccountSlot
        self.assertEqual(fn(2), "2")
        self.assertEqual(fn("https://gemini.google.com/u/3/app/abc"), "3")
        self.assertEqual(fn(None, "/u/4/app/xyz"), "4")
        self.assertIsNone(fn(True, "/app/no_slot"))

    def test_coerce_optional_pct(self) -> None:
        """Validates percentages in [0, 100] and rejects booleans or out-of-range values."""
        fn = tasks.BridgeStatusSnapshotBuilder.coerceOptionalPct
        self.assertEqual(fn(42.56, "fiveHourPct"), (42.6, None))
        self.assertEqual(fn(None, "fiveHourPct"), (None, None))
        self.assertIsNotNone(fn(105, "fiveHourPct")[1])
        self.assertIsNotNone(fn(True, "fiveHourPct")[1])

    def test_coerce_optional_epoch_ms(self) -> None:
        """Converts seconds to milliseconds and rejects non-positive timestamps."""
        fn = tasks.BridgeStatusSnapshotBuilder.coerceOptionalEpochMs
        self.assertEqual(fn(1765110000, "resetAt"), (1765110000000, None))
        self.assertEqual(fn(1765110000123, "resetAt"), (1765110000123, None))
        self.assertIsNotNone(fn(-1, "resetAt")[1])

    def test_update_quota_status(self) -> None:
        """Stores validated per-slot quota snapshot and returns updated summary."""
        lock, box = threading.Lock(), {}
        code, body = tasks.BridgeStatusSnapshotBuilder.updateQuotaStatus(
            {"accountSlot": 1, "fiveHourPct": 35.0, "weeklyPct": 10.0}, lock, box
        )
        self.assertEqual(code, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(body["account_slot"], 1)
        self.assertEqual(box["latest_quota_slot"], "1")

    def test_get_quota_status(self) -> None:
        """Selects matching slot or falls back to latest stored account slot."""
        lock, box = threading.Lock(), {}
        tasks.BridgeStatusSnapshotBuilder.updateQuotaStatus(
            {"accountSlot": 2, "fiveHourPct": 88.0}, lock, box
        )
        res_latest = tasks.BridgeStatusSnapshotBuilder.getQuotaStatus(lock, box)
        self.assertEqual(res_latest["account_slot"], 2)
        self.assertEqual(res_latest["primary"]["fiveHourPct"], 88.0)
        res_miss = tasks.BridgeStatusSnapshotBuilder.getQuotaStatus(lock, box, account_slot=5)
        self.assertEqual(res_miss["account_slot"], 5)
        self.assertIsNone(res_miss["primary"])

    def test_collect_daemon_telemetry(self) -> None:
        """Extracts started_at_ns and watchdog status snapshot without locking."""
        class _FakeDog:
            @staticmethod
            def status() -> Dict[str, Any]:
                return {"watching": True}

        handler = _FakeSnapHandler(self.paths)
        tele = tasks.BridgeStatusSnapshotBuilder.collectDaemonTelemetry(
            handler, _FakeSnapHandler, {}, _FakeDog()
        )
        self.assertEqual(tele["started_at_ns"], _FakeSnapHandler.STARTED_AT_NS)
        self.assertTrue(tele["watchdog"]["watching"])

    def test_collect_sprint_steer_status(self) -> None:
        """Drains .dynamic.md for active sprint and returns steering counts."""
        ledger = tasks.SprintStateLedger(self.paths)
        ledger.register_or_update_sprint(
            {
                "sprint_id": "SNAP-ST1",
                "title": "Snap Steer",
                "target_projects": ["tasks"],
                "batches": [{"id": "B1", "title": "One", "gear": "MED", "expected_files": ["tasks/data/a.txt"], "run_tests": False, "prompt": "A"}],
            },
            session_id="gemx:10",
            tab_id=10,
            chat_scope="/u/0/app/s10",
            status="RUNNING",
        )
        sq = tasks.SprintSteerQueue(self.paths)
        sq.dynamicPath("SNAP-ST1").write_text("Focus on tests.\n", encoding="utf-8")
        res = tasks.BridgeStatusSnapshotBuilder.collectSprintSteerStatus(
            self.paths, ledger, ledger.load_active_index(), "gemx:10", "/u/0/app/s10"
        )
        self.assertIsNotNone(res)
        self.assertTrue(res["drained_dynamic"])
        self.assertEqual(res["pending_count"], 1)

    def test_build_uncached(self) -> None:
        """Assembles complete GET /status snapshot with queues, versions, and targets."""
        handler = _FakeSnapHandler(self.paths)
        snap = tasks.BridgeStatusSnapshotBuilder.buildUncached(
            handler, self.paths, _FakeSnapHandler, tasks.BridgeRuntimeCoordinator,
            None, None, None, None, None, None, None, 11,
        )
        self.assertTrue(snap["ok"])
        self.assertEqual(snap["version"], "1.13.46")
        self.assertIn("sprint_queue", snap)
        self.assertIn("composer_queue", snap)
        self.assertIn("exec_queue", snap)

    def test_buildUncached_archive(self) -> None:
        """Includes O(1) archived_turns, saving_turns, and archive_status on /status."""
        from unittest import mock

        handler = _FakeSnapHandler(self.paths)
        root_snap = tasks.BridgeStatusSnapshotBuilder.buildUncached(
            handler, self.paths, _FakeSnapHandler, tasks.BridgeRuntimeCoordinator,
            None, None, "/u/0/app", None, None, None, None, 11,
        )
        self.assertEqual(root_snap["archived_turns"], [])
        self.assertEqual(root_snap["saving_turns"], [])
        self.assertIsNone(root_snap["archive_status"]["chat_id"])

        no_qs_snap = tasks.BridgeStatusSnapshotBuilder.buildUncached(
            handler, self.paths, _FakeSnapHandler, tasks.BridgeRuntimeCoordinator,
            None, None, "/u/0/app/chat42", None, None, None, None, 11,
        )
        self.assertEqual(no_qs_snap["archive_status"]["chat_id"], "chat42")
        self.assertEqual(no_qs_snap["archived_turns"], [])

        fake_status = {
            "chat_id": "chat42",
            "archived_turns": [1, 2, 18],
            "saving_turns": [19],
            "archived_count": 3,
        }
        with mock.patch.object(
            tasks.ArchiveTurnStatusLookup, "lookupStatus", return_value=fake_status
        ):
            scoped_snap = tasks.BridgeStatusSnapshotBuilder.buildUncached(
                handler, self.paths, _FakeSnapHandler, tasks.BridgeRuntimeCoordinator,
                None, None, "/u/0/app/chat42", None, None, None, None, 11,
            )
        self.assertEqual(scoped_snap["archived_turns"], [1, 2, 18])
        self.assertEqual(scoped_snap["saving_turns"], [19])
        self.assertEqual(scoped_snap["archive_status"], fake_status)

    def test_apply_live_overlay(self) -> None:
        """Overlays active operations, quota, telemetry, and in_flight onto snapshot."""
        handler = _FakeSnapHandler(self.paths)
        cache = tasks.StatusSnapshotCache(ttl_sec=1.0)
        tok = cache.beginActivity("run-tests")
        snap: Dict[str, Any] = {"ok": True}
        try:
            tasks.BridgeStatusSnapshotBuilder.applyLiveOverlay(
                snap, handler, _FakeSnapHandler, tasks.BridgeRuntimeCoordinator,
                cache, None, None, None, None,
            )
        finally:
            cache.endActivity(tok)
        self.assertEqual(snap["started_at_ns"], _FakeSnapHandler.STARTED_AT_NS)
        self.assertEqual(snap["in_flight"]["active_count"], 1)
        self.assertIn("active_operations", snap)

    def test_applyLiveOverlay_telemetry(self) -> None:
        """Attach compact caller tab_telemetry onto GET /status live overlay."""
        handler = _FakeSnapHandler(self.paths)
        reg = tasks.BridgeRuntimeCoordinator.get_tab_registry(
            self.paths, bridge_cls=_FakeSnapHandler
        )
        reg.update_heartbeat(
            {"tab_id": 62, "title": "Overlay Tab", "sprint_id": "CHELAX-TABS", "heap_mb": 110.2}
        )
        reg.record_request("POST", "/probe", wall_ms=65.0, cpu_ms=9.0, tab_id=62)
        reg.record_request("GET", "/status", wall_ms=1.2, cpu_ms=0.2, tab_id=62)

        cache = tasks.StatusSnapshotCache(ttl_sec=1.0)
        snap: Dict[str, Any] = {"ok": True}
        tasks.BridgeStatusSnapshotBuilder.applyLiveOverlay(
            snap, handler, _FakeSnapHandler, tasks.BridgeRuntimeCoordinator,
            cache, "gemx:62", "62", None, "/app/c62",
        )
        telem = snap["tab_telemetry"]
        self.assertEqual(telem["tab_count"], 1)
        self.assertEqual(telem["tab"]["title"], "Overlay Tab")
        self.assertAlmostEqual(telem["tab"]["js_heap_used_mb"], 110.2, places=1)
        self.assertEqual(telem["tab"]["windows"]["1m"]["commands"]["count"], 1)
        self.assertEqual(telem["tab"]["windows"]["1m"]["polls"]["count"], 1)

    def test_beginHttpTiming_dispatch(self) -> None:
        """Capture /status query heartbeats, POST timing, and GET /tabs dispatch."""
        sent: list[tuple[int, Dict[str, Any], str]] = []

        class _TimingHandler(_FakeSnapHandler):
            _BRIDGE_RUNTIME_BOX: Dict[str, Any] = {}

            def _send_json(
                self, status: int, payload: Dict[str, Any], allow_origin: str = ""
            ) -> None:
                sent.append((status, payload, allow_origin))

        handler = _TimingHandler(self.paths)
        route, qs, _sc = tasks.BridgeStatusSnapshotBuilder.beginHttpTiming(
            handler,
            "GET",
            "/status?tab_id=81&title=Timed+Tab&sprint_id=CHELAX-TABS&heap_mb=77.5",
            tasks.BridgeRuntimeCoordinator,
        )
        self.assertEqual(route, "/status")
        res_poll = tasks.BridgeStatusSnapshotBuilder.finishHttpTiming(
            handler, 200, tasks.BridgeRuntimeCoordinator
        )
        self.assertIsNotNone(res_poll)
        self.assertTrue(res_poll["is_poll"])

        tasks.BridgeStatusSnapshotBuilder.beginHttpTiming(
            handler, "POST", "/ingest", tasks.BridgeRuntimeCoordinator
        )
        sess, tab, scope, _bs = tasks.BridgeStatusSnapshotBuilder.bindPostTimingBody(
            handler,
            {"tab_id": 81, "session_id": "gemx:81", "chat_scope": "/app/t81"},
        )
        self.assertEqual((sess, tab, scope), ("gemx:81", 81, "/app/t81"))
        res_cmd = tasks.BridgeStatusSnapshotBuilder.finishHttpTiming(
            handler, 200, tasks.BridgeRuntimeCoordinator
        )
        self.assertIsNotNone(res_cmd)
        self.assertFalse(res_cmd["is_poll"])

        matched = tasks.BridgeStatusSnapshotBuilder.dispatchGetTabs(
            handler, "/tabs", {}, "https://gemini.google.com", tasks.BridgeRuntimeCoordinator
        )
        self.assertTrue(matched)
        self.assertEqual(sent[-1][0], 200)
        tab_row = sent[-1][1]["tabs"][0]
        self.assertEqual(tab_row["tab_id"], 81)
        self.assertEqual(tab_row["title"], "Timed Tab")
        self.assertEqual(tab_row["windows"]["1m"]["commands"]["count"], 1)
        self.assertEqual(tab_row["windows"]["1m"]["polls"]["count"], 1)

    def test_collectDaemonTelemetry_blocked(self) -> None:
        """Surfaces watchdog.reload_blocked_reason on GET /status telemetry."""
        class _BlockedDog:
            @staticmethod
            def status() -> Dict[str, Any]:
                return {
                    "watching": True,
                    "reload_blocked_reason": "Self-check failed: SyntaxError",
                }

        handler = _FakeSnapHandler(self.paths)
        tele = tasks.BridgeStatusSnapshotBuilder.collectDaemonTelemetry(
            handler, _FakeSnapHandler, {}, _BlockedDog()
        )
        self.assertTrue(tele["watchdog"]["reload_blocked"])
        self.assertEqual(
            tele["watchdog"]["reload_blocked_reason"],
            "Self-check failed: SyntaxError",
        )

    def test_flow_self_check_clis(self) -> None:
        """Verifies both chelax_server and gemx_bridge --self-check run zero-bind."""
        import importlib.util
        import io
        import json

        for mod_name, rel_cli, expect_ep in (
            ("wmc_test_gemx_bridge_cli", "tasks/bin/chatx_bridge.py", None),
            ("wmc_test_chelax_server_cli", "tasks/bin/chatx_server.py", "chelax_server"),
        ):
            cli_path = PROJECTS_ROOT / rel_cli
            spec = importlib.util.spec_from_file_location(mod_name, cli_path)
            self.assertIsNotNone(spec)
            assert spec is not None and spec.loader is not None
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            out_buf = io.StringIO()
            err_buf = io.StringIO()
            rc = mod.main(
                ["--projects-root", self.root.as_posix(), "--self-check"],
                stdout=out_buf,
                stderr=err_buf,
            )
            self.assertEqual(rc, 0, f"{rel_cli} stderr={err_buf.getvalue()!r}")
            payload = json.loads(out_buf.getvalue())
            self.assertTrue(payload["ok"])
            self.assertGreaterEqual(int(payload["routes_checked"]), 15)
            self.assertGreater(int(payload["started_at_ns"]), 0)
            self.assertGreaterEqual(float(payload["elapsed_ms"]), 0.0)
            if expect_ep is not None:
                self.assertEqual(payload.get("entrypoint"), expect_ep)


if __name__ == "__main__":
    unittest.main()
