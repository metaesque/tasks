"""Unit tests for mxy.tasks.BridgeConcurrencyCoordinator locks, status, & catalog cache."""

import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Any, Dict, List

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB_PYTHON = PROJECTS_ROOT / "core" / "lib" / "python"
for _lib in (LIB_PYTHON, COMMON_LIB_PYTHON):
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy.tasks.BridgeConcurrencyCoordinator import (  # noqa: E402
    BridgeConcurrencyCoordinator,
)
from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class TestBridgeConcurrencyCoordinator(unittest.TestCase):
    """Verifies per-project FIFO RW locks, APPEND scopes, multi-op status, and catalog cache."""

    def setUp(self) -> None:
        """Reset default coordinator state before each test."""
        BridgeConcurrencyCoordinator.reset_state()

    def tearDown(self) -> None:
        """Clean up coordinator state after each test."""
        BridgeConcurrencyCoordinator.reset_state()

    def test_acquire_locks_disjoint_and_fifo(self) -> None:
        """Proves /run-tests on alpha never blocks /ingest on beta while alpha waits FIFO."""
        events: List[str] = []
        ev_lock = threading.Lock()
        alpha_test_acquired = threading.Event()
        release_alpha_test = threading.Event()
        alpha_write_queued = threading.Event()

        def record(tag: str) -> None:
            with ev_lock:
                events.append(tag)

        def run_alpha_test_1() -> None:
            tok, _ = BridgeConcurrencyCoordinator.acquire_locks(
                "/run-tests", BridgeConcurrencyCoordinator.MODE_TEST, ["alpha"], "gemx:1"
            )
            record("test1_alpha_start")
            alpha_test_acquired.set()
            release_alpha_test.wait(timeout=5.0)
            record("test1_alpha_end")
            BridgeConcurrencyCoordinator.release_locks(tok)

        def run_alpha_write() -> None:
            alpha_test_acquired.wait(timeout=5.0)
            alpha_write_queued.set()
            tok, q_ms = BridgeConcurrencyCoordinator.acquire_locks(
                "/ingest", BridgeConcurrencyCoordinator.MODE_WRITE, ["alpha"], "gemx:2"
            )
            self.assertGreaterEqual(q_ms, 20)
            record("write_alpha_acquired")
            BridgeConcurrencyCoordinator.release_locks(tok)

        def run_alpha_test_2_behind_writer() -> None:
            alpha_write_queued.wait(timeout=5.0)
            time.sleep(0.015)
            tok, _ = BridgeConcurrencyCoordinator.acquire_locks(
                "/run-tests", BridgeConcurrencyCoordinator.MODE_TEST, ["alpha"], "gemx:3"
            )
            record("test2_alpha_after_writer")
            BridgeConcurrencyCoordinator.release_locks(tok)

        t1 = threading.Thread(target=run_alpha_test_1)
        t_w_alpha = threading.Thread(target=run_alpha_write)
        t_r2_alpha = threading.Thread(target=run_alpha_test_2_behind_writer)
        t1.start()
        t_w_alpha.start()
        t_r2_alpha.start()

        self.assertTrue(alpha_write_queued.wait(timeout=5.0))
        time.sleep(0.02)

        t0 = time.monotonic()
        tok_beta, beta_q_ms = BridgeConcurrencyCoordinator.acquire_locks(
            "/ingest", BridgeConcurrencyCoordinator.MODE_WRITE, ["beta"], "gemx:4"
        )
        beta_elapsed_ms = (time.monotonic() - t0) * 1000.0
        self.assertLess(beta_elapsed_ms, 40.0)
        self.assertEqual(beta_q_ms, 0)
        record("write_beta_completed_while_alpha_busy")
        BridgeConcurrencyCoordinator.release_locks(tok_beta)

        time.sleep(0.02)
        release_alpha_test.set()
        t1.join(timeout=5.0)
        t_w_alpha.join(timeout=5.0)
        t_r2_alpha.join(timeout=5.0)

        self.assertEqual(
            events,
            [
                "test1_alpha_start",
                "write_beta_completed_while_alpha_busy",
                "test1_alpha_end",
                "write_alpha_acquired",
                "test2_alpha_after_writer",
            ],
        )

    def test_expand_write_scopes_and_shared_test(self) -> None:
        """Grants concurrent TEST locks on the same project and expands common/config scopes."""
        tok_a, _ = BridgeConcurrencyCoordinator.acquire_locks(
            "/run-tests", BridgeConcurrencyCoordinator.MODE_TEST, ["todo"], "gemx:10"
        )
        tok_b, q_b = BridgeConcurrencyCoordinator.acquire_locks(
            "/run-tests", BridgeConcurrencyCoordinator.MODE_TEST, ["todo"], "gemx:11"
        )
        self.assertEqual(q_b, 0)
        BridgeConcurrencyCoordinator.release_locks(tok_a)
        BridgeConcurrencyCoordinator.release_locks(tok_b)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            for proj in ("core", "audio", "chatx", "tasks"):
                for sub in ("bin", "data", "docs", "lib", "tests"):
                    (root / proj / sub).mkdir(parents=True, exist_ok=True)
            paths = WorkspacePaths(projects_root=root)

            common_scopes = BridgeConcurrencyCoordinator.expand_write_scopes(
                paths, ["core/lib/javascript/mxy/core/chromex/WorkerTimer.js"]
            )
            self.assertEqual(common_scopes, ["audio", "chatx", "core"])

            root_scopes = BridgeConcurrencyCoordinator.expand_write_scopes(
                paths, ["AGENTS.md", "config/prompts/sprint_plan.md"]
            )
            self.assertEqual(
                root_scopes, [BridgeConcurrencyCoordinator.ROOT_SCOPE]
            )

            ingest_scopes = BridgeConcurrencyCoordinator.infer_ingest_write_scopes(
                paths, "[FILE:tasks/lib/python/mxy/tasks/TaskItem.py]\nx = 1\n[/FILE]\n[RFQ:hcip]\n{}\n[/RFQ]"
            )
            self.assertEqual(ingest_scopes, ["hcip", "tasks"])

    def test_infer_ingest_write_scopes_append(self) -> None:
        """Infers exclusive WRITE scopes for [APPEND:rel/path] targets across projects."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            for proj in ("chatx", "hcip", "tasks"):
                for sub in ("bin", "data", "docs", "lib", "tests"):
                    (root / proj / sub).mkdir(parents=True, exist_ok=True)
            paths = WorkspacePaths(projects_root=root)

            scopes = BridgeConcurrencyCoordinator.infer_ingest_write_scopes(
                paths,
                "[APPEND:chatx/docs/CHANGELOG.md]\n## v1.13.11\n[/APPEND:chatx/docs/CHANGELOG.md]\n"
                "[append:./hcip/data/events.jsonl]\n{\"ok\":true}\n[/append]\n",
            )
            self.assertEqual(scopes, ["chatx", "hcip"])

            root_app = BridgeConcurrencyCoordinator.infer_ingest_write_scopes(
                paths, "[APPEND:AGENTS.md]\n## Tail\n[/APPEND:AGENTS.md]"
            )
            self.assertEqual(root_app, [BridgeConcurrencyCoordinator.ROOT_SCOPE])

    def test_get_active_operation_multi_thread(self) -> None:
        """Tracks concurrent operations per thread and resolves caller session_id/tab_id."""
        ready_ev = threading.Event()
        done_ev = threading.Event()

        def worker_b() -> None:
            BridgeConcurrencyCoordinator.set_operation(
                route="/run-tests", phase="testing", session_id="gemx:202", tab_id=202, scopes=["qs"]
            )
            ready_ev.set()
            done_ev.wait(timeout=5.0)
            BridgeConcurrencyCoordinator.clear_operation()

        thr = threading.Thread(target=worker_b)
        thr.start()
        self.assertTrue(ready_ev.wait(timeout=5.0))

        BridgeConcurrencyCoordinator.set_operation(
            route="/ingest", phase="validating", session_id="gemx:101", tab_id=101, scopes=["todo"]
        )
        ops = BridgeConcurrencyCoordinator.get_active_operations()
        self.assertEqual(len(ops), 2)
        self.assertEqual([o["session_id"] for o in ops], ["gemx:202", "gemx:101"])

        match_101 = BridgeConcurrencyCoordinator.get_active_operation(session_id="gemx:101")
        match_202 = BridgeConcurrencyCoordinator.get_active_operation(tab_id="202")
        fallback = BridgeConcurrencyCoordinator.get_active_operation(session_id="gemx:999")
        assert match_101 is not None and match_202 is not None and fallback is not None
        self.assertEqual(match_101["route"], "/ingest")
        self.assertEqual(match_202["route"], "/run-tests")
        self.assertEqual(fallback["session_id"], "gemx:202")

        BridgeConcurrencyCoordinator.clear_operation()
        still_running = BridgeConcurrencyCoordinator.get_active_operations()
        self.assertEqual(len(still_running), 1)
        self.assertEqual(still_running[0]["session_id"], "gemx:202")

        done_ev.set()
        thr.join(timeout=5.0)
        self.assertEqual(BridgeConcurrencyCoordinator.get_active_operations(), [])
        self.assertIsNone(BridgeConcurrencyCoordinator.get_active_operation())

    def test_cached_list_workspace_files_stamp(self) -> None:
        """Serves warm SWR snapshot immediately and refreshes in background on drift."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            for sub in ("bin", "data", "docs", "lib", "tests"):
                (root / "alpha" / sub).mkdir(parents=True, exist_ok=True)
            src_f = root / "alpha" / "lib" / "mod.py"
            src_f.write_text("x = 1\n", encoding="utf-8")
            paths = WorkspacePaths(projects_root=root)

            calls = 0

            def compute() -> List[Dict[str, Any]]:
                nonlocal calls
                calls += 1
                return [{"rel_path": "alpha/lib/mod.py", "bytes": src_f.stat().st_size}]

            first = BridgeConcurrencyCoordinator.cached_list_workspace_files(
                paths, None, compute
            )
            self.assertEqual(calls, 1)
            first[0]["mutated_by_caller"] = True

            t0 = time.monotonic()
            warm = BridgeConcurrencyCoordinator.cached_list_workspace_files(
                paths, None, compute
            )
            self.assertLess((time.monotonic() - t0) * 1000.0, 50.0)
            self.assertEqual(calls, 1)
            self.assertNotIn("mutated_by_caller", warm[0])

            src_f.write_text("x = 222\n", encoding="utf-8")
            stale_after_edit = BridgeConcurrencyCoordinator.cached_list_workspace_files(
                paths, None, compute
            )
            self.assertEqual(stale_after_edit[0]["bytes"], len("x = 1\n"))
            self.assertTrue(BridgeConcurrencyCoordinator.wait_workspace_refresh(timeout_sec=3.0))
            self.assertEqual(calls, 2)

            refreshed = BridgeConcurrencyCoordinator.cached_list_workspace_files(
                paths, None, compute
            )
            self.assertEqual(refreshed[0]["bytes"], len("x = 222\n"))

            BridgeConcurrencyCoordinator.bump_workspace_generation()
            BridgeConcurrencyCoordinator.cached_list_workspace_files(paths, None, compute)
            self.assertTrue(BridgeConcurrencyCoordinator.wait_workspace_refresh(timeout_sec=3.0))
            self.assertEqual(calls, 3)

    def test_cached_list_workspace_files_swr(self) -> None:
        """Serves stale RAM snapshot in <5ms during background worker and never falls through."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            for sub in ("bin", "data", "docs", "lib", "tests"):
                (root / "alpha" / sub).mkdir(parents=True, exist_ok=True)
            src_f = root / "alpha" / "lib" / "mod.py"
            src_f.write_text("v = 1\n", encoding="utf-8")
            paths = WorkspacePaths(projects_root=root)

            in_reval = threading.Event()
            release_reval = threading.Event()
            calls = 0

            def slow_compute() -> List[Dict[str, Any]]:
                nonlocal calls
                calls += 1
                if calls >= 2:
                    in_reval.set()
                    release_reval.wait(timeout=5.0)
                return [{"rel_path": "alpha/lib/mod.py", "bytes": src_f.stat().st_size}]

            seed = BridgeConcurrencyCoordinator.cached_list_workspace_files(
                paths, None, slow_compute
            )
            self.assertEqual(seed[0]["bytes"], 6)

            src_f.write_text("v = 2000\n", encoding="utf-8")
            BridgeConcurrencyCoordinator.bump_workspace_generation()

            t0 = time.monotonic()
            first_stale = BridgeConcurrencyCoordinator.cached_list_workspace_files(
                paths, None, slow_compute
            )
            first_ms = (time.monotonic() - t0) * 1000.0
            self.assertLess(first_ms, 25.0)
            self.assertEqual(first_stale[0]["bytes"], 6)
            self.assertTrue(in_reval.wait(timeout=3.0))

            t1 = time.monotonic()
            second_stale = BridgeConcurrencyCoordinator.cached_list_workspace_files(
                paths, None, slow_compute
            )
            self.assertLess((time.monotonic() - t1) * 1000.0, 10.0)
            self.assertEqual(second_stale[0]["bytes"], 6)
            self.assertEqual(calls, 2)

            release_reval.set()
            self.assertTrue(BridgeConcurrencyCoordinator.wait_workspace_refresh(timeout_sec=3.0))
            updated = BridgeConcurrencyCoordinator.cached_list_workspace_files(
                paths, None, slow_compute
            )
            self.assertEqual(updated[0]["bytes"], 9)

    def test_cached_list_workspace_files_burst(self) -> None:
        """Coalesces 20-thread cold, timeout, and warm SWR bursts to 1 compute_fn scan."""

        class _BurstBridge:
            _BRIDGE_RUNTIME_BOX: Dict[str, Any] = {}
            COLD_CACHE_LOCK_TIMEOUT_SEC = 3.0

        class _ShortTimeoutBridge:
            _BRIDGE_RUNTIME_BOX: Dict[str, Any] = {}
            COLD_CACHE_LOCK_TIMEOUT_SEC = 0.03

        BridgeConcurrencyCoordinator.reset_state(_BurstBridge)
        BridgeConcurrencyCoordinator.reset_state(_ShortTimeoutBridge)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            for sub in ("bin", "data", "docs", "lib", "tests"):
                (root / "alpha" / sub).mkdir(parents=True, exist_ok=True)
            src_f = root / "alpha" / "lib" / "mod.py"
            src_f.write_text("k = 1\n", encoding="utf-8")
            paths = WorkspacePaths(projects_root=root)

            guard = threading.Lock()
            calls = 0
            active = 0
            max_active = 0
            barrier = threading.Barrier(20)

            def burst_compute() -> List[Dict[str, Any]]:
                nonlocal calls, active, max_active
                with guard:
                    calls += 1
                    active += 1
                    max_active = max(max_active, active)
                try:
                    time.sleep(0.03)
                    return [{"rel_path": "alpha/lib/mod.py", "bytes": src_f.stat().st_size}]
                finally:
                    with guard:
                        active -= 1

            cold_results: List[List[Dict[str, Any]]] = []

            def cold_worker() -> None:
                barrier.wait(timeout=3.0)
                res = BridgeConcurrencyCoordinator.cached_list_workspace_files(
                    paths, None, burst_compute, bridge_cls=_BurstBridge
                )
                with guard:
                    cold_results.append(res)

            threads = [threading.Thread(target=cold_worker) for _ in range(20)]
            for thr in threads:
                thr.start()
            for thr in threads:
                thr.join(timeout=5.0)

            self.assertEqual(calls, 1)
            self.assertEqual(max_active, 1)
            self.assertEqual(len(cold_results), 20)
            self.assertTrue(all(len(r) == 1 and r[0]["bytes"] == 6 for r in cold_results))

            src_f.write_text("k = 9999\n", encoding="utf-8")
            BridgeConcurrencyCoordinator.bump_workspace_generation(_BurstBridge)
            warm_barrier = threading.Barrier(20)
            warm_results: List[List[Dict[str, Any]]] = []

            def warm_worker() -> None:
                warm_barrier.wait(timeout=3.0)
                res = BridgeConcurrencyCoordinator.cached_list_workspace_files(
                    paths, None, burst_compute, bridge_cls=_BurstBridge
                )
                with guard:
                    warm_results.append(res)

            w_threads = [threading.Thread(target=warm_worker) for _ in range(20)]
            for thr in w_threads:
                thr.start()
            for thr in w_threads:
                thr.join(timeout=5.0)
            self.assertTrue(
                BridgeConcurrencyCoordinator.wait_workspace_refresh(_BurstBridge, timeout_sec=3.0)
            )
            self.assertEqual(calls, 2)
            self.assertEqual(max_active, 1)
            self.assertTrue(all(r[0]["bytes"] == 6 for r in warm_results))

            leader_started = threading.Event()
            release_leader = threading.Event()
            timeout_calls = 0

            def hung_compute() -> List[Dict[str, Any]]:
                nonlocal timeout_calls
                with guard:
                    timeout_calls += 1
                leader_started.set()
                release_leader.wait(timeout=5.0)
                return [{"rel_path": "alpha/lib/mod.py", "bytes": 9}]

            leader_thr = threading.Thread(
                target=lambda: BridgeConcurrencyCoordinator.cached_list_workspace_files(
                paths, None, hung_compute, bridge_cls=_ShortTimeoutBridge )
            )
            leader_thr.start()
            self.assertTrue(leader_started.wait(timeout=3.0))
            followers = [
                threading.Thread(
                    target=lambda: BridgeConcurrencyCoordinator.cached_list_workspace_files(
                    paths, None, hung_compute, bridge_cls=_ShortTimeoutBridge )
                )
                for _ in range(10)
            ]
            for thr in followers:
                thr.start()
            for thr in followers:
                thr.join(timeout=3.0)
            self.assertEqual(timeout_calls, 1)
            release_leader.set()
            leader_thr.join(timeout=3.0)

    def test_oo_granularity_bounds(self) -> None:
        """Verifies BridgeConcurrencyCoordinator passes OoGranularityVerifier."""
        mod_path = (
            PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "BridgeConcurrencyCoordinator.py"
        )
        verifier = OoGranularityVerifier(PROJECTS_ROOT)
        violations = verifier.verify_file(mod_path)
        self.assertEqual(violations, [])


if __name__ == "__main__":
    unittest.main()
