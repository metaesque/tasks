"""Unit tests for mxy.tasks.ReloadTestGate."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB_PYTHON = PROJECTS_ROOT / "core" / "lib" / "python"
for _lib in (LIB_PYTHON, COMMON_LIB_PYTHON):
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.ReloadTestGate import ReloadTestGate  # noqa: E402


class TestReloadTestGate(unittest.TestCase):
    """Single-SUT tests for ReloadTestGate ledger discovery and gating."""

    @staticmethod
    def _writeRun(path: Path, payload: Dict[str, Any], mtime_ns: int) -> None:
        """Write last_test_run.json payload with deterministic mtime_ns."""
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload), encoding="utf-8")
        os.utime(path, ns=(mtime_ns, mtime_ns))

    def test_discoverRunFiles(self) -> None:
        """Discovers root and sharded last_test_run.json files deterministically."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            gate = ReloadTestGate(root)
            self.assertEqual(gate.discoverRunFiles(), [])

            root_run = root / "tasks" / "data" / "last_test_run.json"
            shard_a = root / "tasks" / "data" / ".test_runs" / "s1" / "last_test_run.json"
            shard_b = root / "tasks" / "data" / ".test_runs" / "s2" / "last_test_run.json"
            self._writeRun(root_run, {"ok": True}, 1_700_000_001_000_000_000)
            self._writeRun(shard_b, {"ok": True}, 1_700_000_002_000_000_000)
            self._writeRun(shard_a, {"ok": True}, 1_700_000_003_000_000_000)

            found = gate.discoverRunFiles()
            self.assertEqual(found, [root_run, shard_a, shard_b])

    def test_stateSignature(self) -> None:
        """Changes signature whenever a watched last_test_run.json updates."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            gate = ReloadTestGate(root)
            self.assertEqual(gate.stateSignature(), ())

            run_p = root / "tasks" / "data" / "last_test_run.json"
            self._writeRun(run_p, {"ok": False, "projects": ["tasks"]}, 1_700_000_010_000_000_000)
            sig1 = gate.stateSignature()
            self.assertEqual(len(sig1), 1)

            self._writeRun(run_p, {"ok": True, "projects": ["tasks"]}, 1_700_000_020_000_000_000)
            sig2 = gate.stateSignature()
            self.assertNotEqual(sig1, sig2)

    def test_evaluate_absent(self) -> None:
        """Stays non-blocking when no todo or common test ledgers exist."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            res = ReloadTestGate(root).evaluate()
            self.assertTrue(res["ok"])
            self.assertEqual(res["reason"], "")
            self.assertEqual(res["failed_projects"], [])

    def test_evaluate_failed(self) -> None:
        """Blocks reload when latest todo or common shard test run failed."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            shard = root / "tasks" / "data" / ".test_runs" / "chat1" / "last_test_run.json"
            self._writeRun(
                shard,
                {
                    "ok": False,
                    "exit_code": 1,
                    "mtime": 1700000100.0,
                    "projects": ["tasks"],
                    "failed_projects": ["tasks"],
                    "summary": "FAIL: 1 test failed in todo",
                },
                1_700_000_100_000_000_000,
            )
            res = ReloadTestGate(root).evaluate()
            self.assertFalse(res["ok"])
            self.assertEqual(res["failed_projects"], ["tasks"])
            self.assertTrue("tasks" in res["reason"], f"Unexpected reason: {res['reason']!r}")
            self.assertTrue("FAIL" in res["reason"], f"Unexpected reason: {res['reason']!r}")

    def test_evaluate_healed(self) -> None:
        """Unblocks once a newer passing run supersedes an older failing shard."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            old_shard = root / "tasks" / "data" / ".test_runs" / "s1" / "last_test_run.json"
            new_root = root / "tasks" / "data" / "last_test_run.json"
            self._writeRun(
                old_shard,
                {
                    "ok": False,
                    "exit_code": 1,
                    "mtime": 1700000100.0,
                    "projects": ["tasks"],
                    "failed_projects": ["tasks"],
                },
                1_700_000_100_000_000_000,
            )
            self._writeRun(
                new_root,
                {
                    "ok": True,
                    "exit_code": 0,
                    "mtime": 1700000200.0,
                    "projects": ["tasks"],
                    "passed_projects": ["tasks"],
                    "failed_projects": [],
                },
                1_700_000_200_000_000_000,
            )
            res = ReloadTestGate(root).evaluate()
            self.assertTrue(res["ok"])
            self.assertEqual(res["failed_projects"], [])

    def test_evaluate_unrelated(self) -> None:
        """Ignores failing runs for unrelated sibling projects like hcip."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            root_run = root / "tasks" / "data" / "last_test_run.json"
            self._writeRun(
                root_run,
                {
                    "ok": False,
                    "exit_code": 1,
                    "mtime": 1700000300.0,
                    "projects": ["hcip"],
                    "failed_projects": ["hcip"],
                },
                1_700_000_300_000_000_000,
            )
            res = ReloadTestGate(root).evaluate()
            self.assertTrue(res["ok"])
            self.assertEqual(res["latest_runs"], {})

    def test_check(self) -> None:
        """Returns (ok, reason) tuple reflecting latest common failure."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            run_p = root / "tasks" / "data" / "last_test_run.json"
            self._writeRun(
                run_p,
                {
                    "ok": False,
                    "exit_code": 1,
                    "mtime": 1700000400.0,
                    "projects": ["core", "tasks"],
                    "passed_projects": ["tasks"],
                    "failed_projects": ["core"],
                    "summary": "FAIL: core broke",
                },
                1_700_000_400_000_000_000,
            )
            ok, reason = ReloadTestGate(root).check()
            self.assertFalse(ok)
            self.assertTrue("core" in reason, f"Unexpected reason: {reason!r}")

    def test_flow_oo_granularity(self) -> None:
        """Verifies ReloadTestGate passes OoGranularityVerifier bounds."""
        mod_path = (
            PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "ReloadTestGate.py"
        )
        verifier = OoGranularityVerifier(PROJECTS_ROOT)
        self.assertEqual(verifier.verify_file(mod_path), [])


if __name__ == "__main__":
    unittest.main()
