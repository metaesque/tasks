"""Offline unit tests for mxy.tasks.ContinuousTestScheduler."""

import io
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB_PYTHON = PROJECTS_ROOT / "core" / "lib" / "python"
for _lib in (LIB_PYTHON, COMMON_LIB_PYTHON):
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy.tasks.ContinuousTestScheduler import ContinuousTestScheduler  # noqa: E402
from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.TestHealthLedger import TestHealthLedger  # noqa: E402


class TestContinuousTestScheduler(unittest.TestCase):
    """Verifies ProgressTable sweeps, canary subprocess parsing, & loop control."""

    @staticmethod
    def _seedWorkspace(root: Path) -> None:
        """Create isolated formal todo and metamedia trees in temp dir."""
        for proj in ("core", "tasks", "media"):
            for sub in ("bin", "data", "docs", "lib", "tests"):
                (root / proj / sub).mkdir(parents=True, exist_ok=True)
        (root / "tasks" / "bin" / "run_tests.py").write_text("pass\n", encoding="utf-8")
        adapter = (
            root
            / "media"
            / "lib"
            / "python"
            / "mxy"
            / "media"
            / "sites"
            / "CanaryHealthAdapter.py"
        )
        adapter.parent.mkdir(parents=True, exist_ok=True)
        adapter.write_text("pass\n", encoding="utf-8")

    def test_discoverProjects(self) -> None:
        """Discovers formal sibling projects and honors explicit project filters."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self._seedWorkspace(root)
            sched = ContinuousTestScheduler(projects_root=root)
            self.assertEqual(sched.discoverProjects(), ["core", "media", "tasks"])
            self.assertEqual(sched.discoverProjects(["tasks", "missing"]), ["tasks"])
            self.assertEqual(sched.discoverProjects(["all"]), ["core", "media", "tasks"])

    def test_runProjectTests(self) -> None:
        """Invokes run_tests.py with --no-banner --no-log and parses test counts."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self._seedWorkspace(root)
            cmds: List[List[str]] = []

            def fake_cmd(
                cmd: Sequence[str], _env: Optional[Dict[str, str]]
            ) -> Tuple[int, str, str]:
                cmds.append([str(c) for c in cmd])
                if "media" in cmd:
                    return 1, "mxy.media : 12 tests in 0.400 seconds: FAILED\n", "AssertionError"
                return 0, "mxy.tasks : 35 tests in 0.900 seconds: OK\n", ""

            sched = ContinuousTestScheduler(projects_root=root, run_cmd_fn=fake_cmd)
            ok_res = sched.runProjectTests("tasks")
            self.assertTrue(ok_res["ok"])
            self.assertEqual(ok_res["status"], "PASS")
            self.assertEqual(ok_res["test_count"], 35)

            fail_res = sched.runProjectTests("media")
            self.assertFalse(fail_res["ok"])
            self.assertEqual(fail_res["status"], "FAIL")
            self.assertEqual(fail_res["test_count"], 12)
            self.assertTrue(any("--no-log" in c for c in cmds))

    def test_runCanaries(self) -> None:
        """Executes CanaryHealthAdapter.py subprocess and parses JSON verdicts."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self._seedWorkspace(root)
            seen_envs: List[Optional[Dict[str, str]]] = []

            def fake_cmd(
                _cmd: Sequence[str], env: Optional[Dict[str, str]]
            ) -> Tuple[int, str, str]:
                seen_envs.append(env)
                payload = {
                    "ok": True,
                    "mode": "offline",
                    "domains": [
                        {"domain": "vimeo", "verdict": "HEALTHY", "passed": 3, "failed": 0, "total": 3},
                        {"domain": "dailymotion", "verdict": "UPSTREAM_REMOVED", "passed": 2, "failed": 1, "total": 3},
                    ],
                }
                return 0, json.dumps(payload), ""

            sched = ContinuousTestScheduler(projects_root=root, run_cmd_fn=fake_cmd)
            res = sched.runCanaries(mode="offline")
            self.assertTrue(res["ok"])
            self.assertEqual(len(res["domains"]), 2)
            self.assertTrue("media/lib/python" in (seen_envs[0] or {}).get("PYTHONPATH", ""))

    def test_runOnce(self) -> None:
        """Streams ProgressTable rows and appends sweep record to TestHealthLedger."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self._seedWorkspace(root)
            stream = io.StringIO()
            ledger = TestHealthLedger(
                projects_root=root,
                clock_fn=lambda: 1_766_000_000.0,
                git_sha_fn=lambda _r: "beef00112233",
            )

            def fake_cmd(
                cmd: Sequence[str], _env: Optional[Dict[str, str]]
            ) -> Tuple[int, str, str]:
                joined = " ".join(cmd)
                if "CanaryHealthAdapter.py" in joined:
                    return 0, json.dumps(
                        {
                            "ok": True,
                            "mode": "offline",
                            "domains": [
                                {"domain": "vimeo", "verdict": "HEALTHY", "passed": 3, "failed": 0, "total": 3}
                            ],
                        }
                    ), ""
                return 0, "mxy.tasks : 18 tests in 0.250 seconds: OK\n", ""

            sched = ContinuousTestScheduler(
                projects_root=root,
                ledger=ledger,
                run_cmd_fn=fake_cmd,
                stream=stream,
            )
            out = sched.runOnce(projects=["tasks"], include_canaries=True, canary_mode="offline")
            self.assertTrue(out["ok"])
            table_txt = stream.getvalue()
            self.assertTrue("Workspace Health Sweep" in table_txt)
            self.assertTrue("tasks" in table_txt)
            self.assertTrue("media" in table_txt)
            self.assertEqual(len(ledger.loadRecords()), 1)

    def test_runLoop(self) -> None:
        """Executes bounded cycles and honors sleep_fn and stop_event cancellation."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self._seedWorkspace(root)
            sleeps: List[float] = []
            sched = ContinuousTestScheduler(
                projects_root=root,
                run_cmd_fn=lambda _c, _e: (0, "mxy.tasks : 5 tests in 0.100 seconds: OK\n", ""),
                sleep_fn=lambda s: sleeps.append(s),
                quiet=True,
            )
            runs = sched.runLoop(
                interval_sec=30.0,
                max_cycles=2,
                projects=["tasks"],
                include_canaries=False,
                record_ledger=False,
            )
            self.assertEqual(len(runs), 2)
            self.assertEqual(sleeps, [30.0])

            stop_ev = threading.Event()
            stop_ev.set()
            stopped_runs = sched.runLoop(
                interval_sec=30.0,
                max_cycles=5,
                stop_event=stop_ev,
                projects=["tasks"],
                include_canaries=False,
                record_ledger=False,
            )
            self.assertEqual(stopped_runs, [])

    def test_flow_oo_granularity(self) -> None:
        """Verifies ContinuousTestScheduler satisfies OoGranularityVerifier."""
        mod_path = (
            PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "ContinuousTestScheduler.py"
        )
        verifier = OoGranularityVerifier(PROJECTS_ROOT)
        self.assertEqual(verifier.verify_file(mod_path), [])


if __name__ == "__main__":
    unittest.main()
