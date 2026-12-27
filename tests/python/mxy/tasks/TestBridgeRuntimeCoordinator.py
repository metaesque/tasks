"""Unit tests for mxy.tasks.BridgeRuntimeCoordinator FIFO mutex, quota, & /status."""

import importlib.util
import io
import json
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB_PYTHON = PROJECTS_ROOT / "core" / "lib" / "python"
for _lib in (LIB_PYTHON, COMMON_LIB_PYTHON):
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy.tasks.BridgeRequestRouter import BridgeRequestRouter  # noqa: E402
from mxy.tasks.BridgeRuntimeCoordinator import BridgeRuntimeCoordinator  # noqa: E402
from mxy.tasks.BridgeSprintAndSessionRoutes import BridgeSprintAndSessionRoutes  # noqa: E402
from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


def _load_gemx_sprint_cli() -> Any:
    """Load tasks/bin/chatx_sprint.py dynamically via __file__."""
    cli_path = PROJECT_ROOT / "bin" / "chatx_sprint.py"
    spec = importlib.util.spec_from_file_location("gemx_sprint_cli_mod", cli_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _FakeStatusHandler:
    """Minimal HodoBridgeHandler double exercising build_status_payload and routes."""

    BRIDGE_VERSION = "1.13.25"
    verbose = False
    _CACHE_LOCK = threading.Lock()
    _FIFO_GUARD = threading.Lock()
    _FIFO_WAITERS: List[threading.Event] = []
    _BRIDGE_RUNTIME_BOX: Dict[str, Any] = {"fifo_busy": False, "active_op": None}
    _PROBE_RUNNERS: Dict[str, Any] = {}

    def __init__(self, paths: WorkspacePaths) -> None:
        self.paths = paths
        self.sent_responses: List[Tuple[int, Dict[str, Any], str]] = []

    def _send_json(self, status_code: int, payload: Dict[str, Any], origin: str = "") -> None:
        self.sent_responses.append((status_code, payload, origin))

    @staticmethod
    def read_last_test_status(
        _paths: WorkspacePaths, include_output: bool = False
    ) -> Dict[str, Any]:
        _ = include_output
        return {"ok": True, "meta": {"ok": True}}

    @staticmethod
    def peek_pending_sprint_launch(_paths: WorkspacePaths) -> Optional[Dict[str, Any]]:
        return None


class TestBridgeRuntimeCoordinator(unittest.TestCase):
    """Verifies FIFO mutex queuing, active_operation lifecycle, quota_status, and /status."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
            (self.root / "tasks" / sub).mkdir(parents=True, exist_ok=True)
        (self.root / "hcip" / "data" / "tasks").mkdir(parents=True, exist_ok=True)
        (self.root / "config").mkdir(parents=True, exist_ok=True)
        shutil.copy2(
            PROJECTS_ROOT / "config" / "model_tiers.json",
            self.root / "config" / "model_tiers.json",
        )
        self.paths = WorkspacePaths(projects_root=self.root)
        self.paths.ensure_dirs()
        _FakeStatusHandler._BRIDGE_RUNTIME_BOX.clear()
        _FakeStatusHandler._BRIDGE_RUNTIME_BOX.update({"fifo_busy": False, "active_op": None})

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_enter_mutation_fifo_and_status(self) -> None:
        order: List[str] = []
        BridgeRuntimeCoordinator.enter_mutation_fifo("/ingest", "gemx:1", _FakeStatusHandler)

        def second_worker() -> None:
            BridgeRuntimeCoordinator.enter_mutation_fifo(
                "/run-tests", "gemx:2", _FakeStatusHandler
            )
            order.append("second")
            BridgeRuntimeCoordinator.exit_mutation_fifo(_FakeStatusHandler)

        t = threading.Thread(target=second_worker)
        t.start()
        time.sleep(0.02)
        order.append("first")
        BridgeRuntimeCoordinator.exit_mutation_fifo(_FakeStatusHandler)
        t.join(timeout=3.0)
        self.assertEqual(order, ["first", "second"])

        BridgeRuntimeCoordinator.set_active_operation(
            route="/ingest", phase="writing", tab_id=88, bridge_cls=_FakeStatusHandler
        )
        handler = _FakeStatusHandler(self.paths)
        status = BridgeRuntimeCoordinator.build_status_payload(
            handler, {"tab_id": ["88"]}, active_ver=11
        )
        self.assertTrue(status["ok"])
        self.assertEqual(status["version"], "1.13.25")
        self.assertEqual(status["active_operation"]["phase"], "writing")
        self.assertEqual(status["active_operation"]["session_id"], "gemx:88")

        BridgeRuntimeCoordinator.clear_active_operation(_FakeStatusHandler)
        self.assertIsNone(BridgeRuntimeCoordinator.get_active_operation(_FakeStatusHandler))

    def test_get_active_operations_matching(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            for sub in ("bin", "data", "docs", "lib", "tests"):
                (root / "tasks" / sub).mkdir(parents=True, exist_ok=True)
                (root / "hcip" / sub).mkdir(parents=True, exist_ok=True)
            paths = WorkspacePaths(projects_root=root)
            handler = _FakeStatusHandler(paths)
            b_cls = type(handler)

            ev_ready = threading.Event()
            ev_done = threading.Event()

            def bg_runner() -> None:
                BridgeRuntimeCoordinator.set_active_operation(
                    "/run-tests", "testing", session_id="gemx:55", tab_id=55, bridge_cls=b_cls
                )
                ev_ready.set()
                ev_done.wait(timeout=5.0)
                BridgeRuntimeCoordinator.clear_active_operation(bridge_cls=b_cls)

            worker = threading.Thread(target=bg_runner)
            worker.start()
            self.assertTrue(ev_ready.wait(timeout=5.0))

            BridgeRuntimeCoordinator.set_active_operation(
                "/ingest", "validating", session_id="gemx:88", tab_id=88, bridge_cls=b_cls
            )
            try:
                st_88 = BridgeRuntimeCoordinator.build_status_payload(
                    handler, {"tab_id": ["88"]}, active_ver=11
                )
                st_55 = BridgeRuntimeCoordinator.build_status_payload(
                    handler, {"session_id": ["gemx:55"]}, active_ver=11
                )
                self.assertEqual(len(st_88["active_operations"]), 2)
                self.assertEqual(st_88["active_operation"]["route"], "/ingest")
                self.assertEqual(st_55["active_operation"]["route"], "/run-tests")
            finally:
                BridgeRuntimeCoordinator.clear_active_operation(bridge_cls=b_cls)
                ev_done.set()
                worker.join(timeout=5.0)

    def test_build_status_payload_queue_peeks(self) -> None:
        from mxy.tasks.BridgeComposerQueueService import BridgeComposerQueueService
        from mxy.tasks.ExecQueueStore import ExecQueueStore
        from mxy.tasks.SprintQueueScheduler import SprintQueueScheduler

        BridgeComposerQueueService(self.paths).enqueue_item(
            prompt="Check composer peek", emit_stdout=False
        )
        ExecQueueStore(self.paths).enqueue_block("cwd: tasks\necho peek")
        SprintQueueScheduler(self.paths).enqueue(
            payload={
                "sprint_id": "Q-STATUS-1",
                "title": "Status Queue Peek",
                "target_projects": ["tasks"],
                "prompt": "Peek status.",
            },
            estimated_5h_pct=4.0,
        )
        BridgeRuntimeCoordinator.update_quota_status(
            {"accountSlot": 0, "fiveHourPct": 40.0},
            bridge_cls=_FakeStatusHandler,
        )

        handler = _FakeStatusHandler(self.paths)
        status = BridgeRuntimeCoordinator.build_status_payload(handler, {}, active_ver=11)
        self.assertEqual(status["composer_queue"]["pending_count"], 1)
        self.assertEqual(status["exec_queue"]["pending_count"], 1)
        self.assertEqual(status["exec_queue"]["next_pending"]["selector"], "#1")
        self.assertEqual(status["sprint_queue"]["queued_count"], 1)
        self.assertEqual(status["sprint_queue"]["current_5h_pct"], 40.0)
        self.assertTrue(status["sprint_queue"]["can_admit_any"])

    def test_update_quota_status_and_route(self) -> None:
        handler = _FakeStatusHandler(self.paths)
        handled = BridgeSprintAndSessionRoutes.handle_post_route(
            handler,
            "/quota-status",
            {
                "accountSlot": 0,
                "fiveHourPct": 42.0,
                "fiveHourResetAt": 1765110000000,
                "weeklyPct": 12.5,
                "weeklyResetAt": 1765450000000,
            },
            "https://gemini.google.com",
        )
        self.assertTrue(handled)
        self.assertEqual(handler.sent_responses[-1][0], 200)

        code_2, _ = BridgeRuntimeCoordinator.update_quota_status(
            {
                "url": "https://gemini.google.com/u/2/usage",
                "fiveHourPct": 93.0,
                "fiveHourResetAt": 1765120000000,
                "weeklyPct": 68.0,
                "weeklyResetAt": 1765500000000,
            },
            bridge_cls=_FakeStatusHandler,
        )
        self.assertEqual(code_2, 200)

        st_u0 = BridgeRuntimeCoordinator.build_status_payload(
            handler, {"chat_scope": ["/u/0/app/chat_a"]}, active_ver=11
        )
        self.assertEqual(st_u0["quota_status"]["account_slot"], 0)
        self.assertEqual(st_u0["quota_status"]["primary"]["fiveHourPct"], 42.0)
        self.assertEqual(st_u0["quota_status"]["primary"]["weeklyPct"], 12.5)

        st_u2 = BridgeRuntimeCoordinator.build_status_payload(
            handler, {"chat_scope": ["/u/2/app/chat_b"]}, active_ver=11
        )
        self.assertEqual(st_u2["quota_status"]["account_slot"], 2)
        self.assertEqual(st_u2["quota_status"]["primary"]["fiveHourPct"], 93.0)
        self.assertIn("0", st_u2["quota_status"]["accounts"])
        self.assertIn("2", st_u2["quota_status"]["accounts"])

        st_missing_slot = BridgeRuntimeCoordinator.build_status_payload(
            handler, {"chat_scope": ["/u/5/app/chat_c"]}, active_ver=11
        )
        self.assertEqual(st_missing_slot["quota_status"]["account_slot"], 5)
        self.assertIsNone(st_missing_slot["quota_status"]["primary"])

    def test_update_quota_status_validation(self) -> None:
        self.assertEqual(
            BridgeRuntimeCoordinator._normalize_account_slot(None, "/u/2/app/chat_x"),
            "2",
        )
        bad_pct, resp_pct = BridgeRuntimeCoordinator.update_quota_status(
            {"accountSlot": 0, "fiveHourPct": 112}, bridge_cls=_FakeStatusHandler
        )
        self.assertEqual(bad_pct, 400)
        self.assertFalse(resp_pct["ok"])

        bad_ts, resp_ts = BridgeRuntimeCoordinator.update_quota_status(
            {"accountSlot": 0, "fiveHourPct": 50, "fiveHourResetAt": -5},
            bridge_cls=_FakeStatusHandler,
        )
        self.assertEqual(bad_ts, 400)
        self.assertFalse(resp_ts["ok"])

    def test_model_catalog_routes_status_and_cli_check(self) -> None:
        handler = _FakeStatusHandler(self.paths)
        posted = BridgeRequestRouter.handle_post_route(
            handler,
            "/model-catalog",
            {
                "accountSlot": 1,
                "triggerLabel": "4 Neon Extra High",
                "models": [
                    {"slug": "4-carbon", "label": "4 Carbon", "thinkingLevels": ["LOW", "MED", "HIGH"]},
                    {"slug": "4-argon", "label": "4 Argon", "thinkingLevels": ["LOW", "MED", "HIGH"]},
                    {"slug": "4-neon", "label": "4 Neon", "thinkingLevels": ["LOW", "MED", "HIGH"]},
                    {"slug": "4-hydrogen", "label": "4 Hydrogen", "thinkingLevels": ["NONE"]},
                    {"slug": "4-hydrogen-thinking", "label": "4 Hydrogen Thinking", "thinkingLevels": ["LOW", "MED", "HIGH"]},
                ],
            },
            "https://gemini.google.com",
        )
        self.assertTrue(posted)
        code, resp = handler.sent_responses[-1][0], handler.sent_responses[-1][1]
        self.assertEqual(code, 200)
        self.assertTrue(resp["catalog_drift"]["has_drift"])

        fetched = BridgeRequestRouter.handle_get_route(
            handler, "/model-catalog", {"account_slot": ["1"]}, "https://gemini.google.com"
        )
        self.assertTrue(fetched)
        self.assertEqual(handler.sent_responses[-1][1]["account_slot"], 1)

        status = BridgeRuntimeCoordinator.build_status_payload(handler, {}, active_ver=11)
        self.assertIn("1", status["discovered_catalog"]["slots"])
        self.assertTrue(status["catalog_drift"]["has_drift"])
        self.assertEqual(status["catalog_drift"]["severity"], "warn")

        cli = _load_gemx_sprint_cli()
        out_json = io.StringIO()
        err_buf = io.StringIO()
        rc = cli.main(
            ["models", "--check", "--projects-root", str(self.root), "--json"],
            stdout=out_json,
            stderr=err_buf,
        )
        self.assertEqual(rc, 0)
        cli_data = json.loads(out_json.getvalue())
        self.assertTrue(cli_data["has_drift"])
        self.assertTrue("config/model_tiers.json" in cli_data["review_files"])

        out_txt = io.StringIO()
        rc_txt = cli.main(
            ["models", "--check", "--projects-root", str(self.root)],
            stdout=out_txt,
            stderr=err_buf,
        )
        self.assertEqual(rc_txt, 0)
        rendered = out_txt.getvalue()
        self.assertTrue("MODELS WARN (DRIFT)" in rendered, f"Missing banner in {rendered!r}")

    def test_build_status_payload_skips_cache_lock(self) -> None:
        from mxy.tasks.BridgeWorkspaceCatalog import BridgeWorkspaceCatalog

        locks_held = threading.Event()
        release_locks = threading.Event()

        def hold_catalog_locks() -> None:
            _FakeStatusHandler._CACHE_LOCK.acquire()
            BridgeRuntimeCoordinator._CACHE_LOCK.acquire()
            BridgeWorkspaceCatalog._CACHE_LOCK.acquire()
            try:
                locks_held.set()
                release_locks.wait(timeout=5.0)
            finally:
                BridgeWorkspaceCatalog._CACHE_LOCK.release()
                BridgeRuntimeCoordinator._CACHE_LOCK.release()
                _FakeStatusHandler._CACHE_LOCK.release()

        holder = threading.Thread(target=hold_catalog_locks)
        holder.start()
        self.assertTrue(locks_held.wait(timeout=3.0))
        try:
            done_box: List[Dict[str, Any]] = []

            def run_poll() -> None:
                BridgeRuntimeCoordinator.update_quota_status(
                    {"accountSlot": 0, "fiveHourPct": 15.0},
                    bridge_cls=_FakeStatusHandler,
                )
                handler = _FakeStatusHandler(self.paths)
                done_box.append(
                    BridgeRuntimeCoordinator.build_status_payload(
                        handler, {"chat_scope": ["/u/0/app/c1"]}, active_ver=11
                    )
                )

            poller = threading.Thread(target=run_poll)
            poller.start()
            poller.join(timeout=1.5)
            self.assertFalse(poller.is_alive(), "build_status_payload blocked on _CACHE_LOCK")
            self.assertEqual(len(done_box), 1)
            self.assertTrue(done_box[0]["ok"])
            self.assertEqual(done_box[0]["quota_status"]["primary"]["fiveHourPct"], 15.0)
        finally:
            release_locks.set()
            holder.join(timeout=3.0)

    def test_build_status_payload_scope_and_daemon(self) -> None:
        captured: List[Dict[str, Any]] = []

        class _FakeWatchdog:
            @staticmethod
            def status() -> Dict[str, Any]:
                return {
                    "watching": True,
                    "baseline_latest_mtime_ns": 1_765_000_000_000_000_000,
                    "reload_blocked_reason": "SyntaxError in broken.py",
                }

        class _ScopedDaemonHandler(_FakeStatusHandler):
            STARTED_AT_NS = 1_765_000_000_123_456_789
            _CODE_WATCHDOG = _FakeWatchdog()
            _BRIDGE_RUNTIME_BOX: Dict[str, Any] = {"fifo_busy": False, "active_op": None}

            @staticmethod
            def read_last_test_status(
                _paths: WorkspacePaths,
                include_output: bool = False,
                session_id: Optional[str] = None,
                tab_id: Optional[Any] = None,
                chat_scope: Optional[str] = None,
            ) -> Dict[str, Any]:
                captured.append(
                    {
                        "include_output": include_output,
                        "session_id": session_id,
                        "tab_id": tab_id,
                        "chat_scope": chat_scope,
                    }
                )
                return {"ok": True, "meta": {"ok": False, "origin_chat_scope": chat_scope}}

        handler = _ScopedDaemonHandler(self.paths)
        status = BridgeRuntimeCoordinator.build_status_payload(
            handler,
            {
                "session_id": ["gemx:77"],
                "tab_id": ["77"],
                "chat_scope": ["/u/1/app/chat_z"],
            },
            active_ver=11,
        )
        self.assertEqual(
            captured,
            [
                {
                    "include_output": False,
                    "session_id": "gemx:77",
                    "tab_id": "77",
                    "chat_scope": "/u/1/app/chat_z",
                }
            ],
        )
        self.assertEqual(status["started_at_ns"], 1_765_000_000_123_456_789)
        self.assertEqual(
            status["watchdog"]["reload_blocked_reason"], "SyntaxError in broken.py"
        )
        self.assertEqual(
            status["last_test_run"]["origin_chat_scope"], "/u/1/app/chat_z"
        )

    def test_build_status_payload_steer(self) -> None:
        """Drains .dynamic.md and reconciles DELIVERED notes on GET /status polls."""
        from mxy import tasks

        store = tasks.SprintStateLedger(self.paths)
        store.register_or_update_sprint(
            {
                "sprint_id": "STR-ST",
                "title": "Status Steer Sprint",
                "target_projects": ["tasks"],
                "batches": [
                    {"id": "B1", "title": "First", "gear": "MED", "expected_files": ["tasks/data/a.txt"], "run_tests": False, "prompt": "A"},
                    {"id": "B2", "title": "Second", "gear": "MED", "expected_files": ["tasks/data/b.txt"], "run_tests": False, "prompt": "B"},
                ],
            },
            session_id="gemx:91",
            tab_id=91,
            chat_scope="/u/1/app/steer91",
            status="RUNNING",
        )
        sq = tasks.SprintSteerQueue(self.paths)
        sq.dynamicPath("STR-ST").write_text("Add single-SUT test coverage.\n", encoding="utf-8")

        handler = _FakeStatusHandler(self.paths)
        st1 = BridgeRuntimeCoordinator.build_status_payload(
            handler, {"chat_scope": ["/u/1/app/steer91"]}, active_ver=11
        )
        self.assertIsNotNone(st1["sprint_steer"])
        self.assertTrue(st1["sprint_steer"]["drained_dynamic"])
        self.assertEqual(st1["sprint_steer"]["pending_count"], 1)
        self.assertFalse(sq.dynamicPath("STR-ST").exists())

        sq.stageForBatch("STR-ST", "B1", drain_dynamic=False)
        store.record_batch_test_result("STR-ST", passed=True, batch_selector="B1")
        st2 = BridgeRuntimeCoordinator.build_status_payload(
            handler, {"chat_scope": ["/u/1/app/steer91"]}, active_ver=11
        )
        self.assertEqual(st2["sprint_steer"]["settled_count"], 1)
        self.assertEqual(st2["sprint_steer"]["delivered_count"], 1)
        self.assertEqual(st2["sprint_steer"]["staged_count"], 0)

    def test_build_status_payload_lockfree(self) -> None:
        """Serve cached GET /status in <5ms during active test runs with live overlay."""
        from unittest import mock

        handler = _FakeStatusHandler(self.paths)
        build_calls = [0]
        orig_uncached = BridgeRuntimeCoordinator._build_status_payload_uncached

        def counting_build(*args: Any, **kwargs: Any) -> Dict[str, Any]:
            build_calls[0] += 1
            return orig_uncached(*args, **kwargs)

        with mock.patch.object(
            BridgeRuntimeCoordinator, "_build_status_payload_uncached", side_effect=counting_build
        ):
            warm = BridgeRuntimeCoordinator.build_status_payload(
                handler, {"tab_id": ["700"]}, active_ver=11
            )
            self.assertTrue(warm["ok"])
            self.assertEqual(build_calls[0], 1)

            BridgeRuntimeCoordinator.set_active_operation(
                route="/run-tests", phase="testing", tab_id=700, bridge_cls=_FakeStatusHandler
            )
            try:
                t0 = time.monotonic()
                for _ in range(5):
                    fast = BridgeRuntimeCoordinator.build_status_payload(
                        handler, {"tab_id": ["700"]}, active_ver=11
                    )
                avg_ms = ((time.monotonic() - t0) * 1000.0) / 5.0
                self.assertEqual(build_calls[0], 1)
                self.assertLess(avg_ms, 5.0)
                self.assertEqual(fast["active_operation"]["route"], "/run-tests")
                self.assertEqual(fast["active_operation"]["phase"], "testing")
                self.assertGreaterEqual(fast["in_flight"]["active_count"], 1)
            finally:
                BridgeRuntimeCoordinator.clear_active_operation(_FakeStatusHandler)

            after = BridgeRuntimeCoordinator.build_status_payload(
                handler, {"tab_id": ["700"]}, active_ver=11
            )
            self.assertEqual(build_calls[0], 2)
            self.assertIsNone(after["active_operation"])
            self.assertEqual(after["in_flight"]["active_count"], 0)

    def test_build_status_payload_refresh(self) -> None:
        """Refresh disk state after direct BridgeConcurrencyCoordinator.clear_operation."""
        from mxy.tasks.BridgeConcurrencyCoordinator import BridgeConcurrencyCoordinator

        handler = _FakeStatusHandler(self.paths)
        BridgeRuntimeCoordinator.set_active_operation(
            route="/ingest", phase="writing", tab_id=901, bridge_cls=_FakeStatusHandler
        )
        st_busy = BridgeRuntimeCoordinator.build_status_payload(
            handler, {}, active_ver=11
        )
        self.assertIsNone(st_busy["disk_bridge_version"])
        self.assertGreaterEqual(st_busy["in_flight"]["active_count"], 1)

        BridgeConcurrencyCoordinator.clear_operation(bridge_cls=_FakeStatusHandler)
        disk_handler = self.root / "tasks/lib/python/mxy/tasks/HodoBridgeHandler.py"
        disk_handler.parent.mkdir(parents=True, exist_ok=True)
        disk_handler.write_text(
            'class HodoBridgeHandler:\n    BRIDGE_VERSION = "1.13.44"\n',
            encoding="utf-8",
        )
        st_fresh = BridgeRuntimeCoordinator.build_status_payload(
            handler, {}, active_ver=11
        )
        self.assertEqual(st_fresh["disk_bridge_version"], "1.13.44")
        self.assertEqual(st_fresh["in_flight"]["active_count"], 0)

    def test_set_active_operation_watchdog(self) -> None:
        """Defer DaemonCodeWatchdog hot-reload while /run-tests or /ingest is mid-flight."""
        import os
        from mxy.tasks.DaemonCodeWatchdog import DaemonCodeWatchdog

        watched_py = self.root / "tasks" / "lib" / "WatchTarget.py"
        watched_py.parent.mkdir(parents=True, exist_ok=True)
        watched_py.write_text("X = 1\n", encoding="utf-8")
        dog = DaemonCodeWatchdog([watched_py], debounce_sec=0.0)

        class _WatchHandler(_FakeStatusHandler):
            _CODE_WATCHDOG = dog
            _BRIDGE_RUNTIME_BOX: Dict[str, Any] = {"fifo_busy": False, "active_op": None}

        BridgeRuntimeCoordinator._bind_status_cache(_WatchHandler, self.paths)
        watched_py.write_text("X = 2\n", encoding="utf-8")
        st = watched_py.stat()
        os.utime(watched_py, ns=(st.st_atime_ns, st.st_mtime_ns + 20_000_000))

        seen_deferred: List[bool] = []

        def during_test() -> str:
            self.assertFalse(dog.pollOnce())
            seen_deferred.append(bool(dog.status()["deferred_in_flight"]))
            return "ok"

        res = BridgeRuntimeCoordinator._run_tracked_activity(
            _WatchHandler, "run-tests", during_test
        )
        self.assertEqual(res, "ok")
        self.assertEqual(seen_deferred, [True])
        self.assertTrue(dog.pollOnce())
        self.assertFalse(dog.status()["deferred_in_flight"])

    def test_oo_granularity_bounds(self) -> None:
        verifier = OoGranularityVerifier(PROJECTS_ROOT)
        for rel in (
            "tasks/lib/python/mxy/tasks/BridgeRuntimeCoordinator.py",
            "tasks/lib/python/mxy/tasks/BridgeStatusSnapshotBuilder.py",
            "tasks/lib/python/mxy/tasks/BridgeRequestRouter.py",
        ):
            src_path = PROJECTS_ROOT / rel
            violations = verifier.inspect_python_file(
                rel, src_path.read_text(encoding="utf-8")
            )
            self.assertEqual(violations, [])

    def test_get_tab_registry(self) -> None:
        """Return per-root BridgeTabRegistry singleton and expose /status telemetry."""
        reg1 = BridgeRuntimeCoordinator.get_tab_registry(
            self.paths, bridge_cls=_FakeStatusHandler
        )
        reg2 = BridgeRuntimeCoordinator.get_tab_registry(
            self.paths, bridge_cls=_FakeStatusHandler
        )
        self.assertIs(reg1, reg2)
        reg1.update_heartbeat(
            {"tab_id": 44, "title": "Coord Tab", "sprint_id": "CHELAX-TABS", "heap_mb": 95.0}
        )
        reg1.record_request("POST", "/ingest", wall_ms=42.0, cpu_ms=8.0, tab_id=44)
        handler = _FakeStatusHandler(self.paths)
        status = BridgeRuntimeCoordinator.build_status_payload(
            handler, {"tab_id": ["44"]}, active_ver=11
        )
        telem = status.get("tab_telemetry")
        self.assertIsNotNone(telem)
        self.assertEqual(telem["tab_count"], 1)
        self.assertEqual(telem["tab"]["title"], "Coord Tab")
        self.assertEqual(telem["tab"]["windows"]["1m"]["commands"]["count"], 1)


if __name__ == "__main__":
    unittest.main()
