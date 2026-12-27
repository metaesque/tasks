"""Unit tests for mxy.tasks.LeaseRegistry (90s TTL, progressive release, PAUSED downgrade)."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
if str(LIB_PYTHON) not in sys.path:
    sys.path.insert(0, str(LIB_PYTHON))

from mxy.tasks.LeaseRegistry import LeaseRegistry  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class TestLeaseRegistry(unittest.TestCase):
    """Verify 90s TTL expiry, vendor expansion, progressive batch release, & PAUSED downgrade."""

    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp_dir.name).resolve()
        for proj in ("core", "tasks", "chatx"):
            for sub in ("bin", "data", "docs", "lib", "tests"):
                (self.root / proj / sub).mkdir(parents=True, exist_ok=True)
        (self.root / "core" / "data" / "vendor_targets.json").write_text(
            json.dumps(
                {
                    "schemaVersion": 2,
                    "sourceDir": "core/lib/javascript/mxy/core",
                    "targets": [
                        {
                            "project": "chatx",
                            "destDir": "chatx/lib/javascript/mxy/core",
                            "modules": ["chromex/WorkerTimer.js"],
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        self.paths = WorkspacePaths(projects_root=self.root)
        self.fake_now = 1000.0
        self.registry = LeaseRegistry(
            self.paths, default_ttl_sec=90.0, clock_fn=lambda: self.fake_now
        )

    def tearDown(self) -> None:
        self.tmp_dir.cleanup()

    def test_exclusive_collision_vendor_expansion_progressive_release_and_paused_downgrade(
        self,
    ) -> None:
        v0 = self.registry.get_status_summary()["lease_version"]
        acq1 = self.registry.acquire_or_renew(
            session_id="gemx:10",
            expected_files=[
                "core/lib/javascript/mxy/core/chromex/WorkerTimer.js",
                "tasks/lib/python/mxy/tasks/Alpha.py",
            ],
            sprint_id="sprint-a",
            batch_id="1",
            status="RUNNING",
        )
        self.assertTrue(acq1["ok"])
        self.assertIn(
            "chatx/lib/javascript/mxy/core/chromex/WorkerTimer.js",
            acq1["leased_files"],
        )
        self.assertGreater(acq1["lease_version"], v0)

        # Colliding reservation on vendored copy from openclaw:agent-2 is blocked!
        blocked = self.registry.acquire_or_renew(
            session_id="openclaw:agent-2",
            expected_files=["chatx/lib/javascript/mxy/core/chromex/WorkerTimer.js"],
            sprint_id="sprint-b",
            batch_id="1",
            status="RUNNING",
        )
        self.assertFalse(blocked["ok"])
        self.assertEqual(len(blocked["conflicts"]), 1)
        self.assertEqual(blocked["conflicts"][0]["holder_sprint_id"], "sprint-a")

        # Disjoint reservation from openclaw:agent-2 succeeds cleanly
        disjoint = self.registry.acquire_or_renew(
            session_id="openclaw:agent-2",
            expected_files=["tasks/lib/python/mxy/tasks/Beta.py"],
            sprint_id="sprint-b",
            batch_id="1",
            status="RUNNING",
        )
        self.assertTrue(disjoint["ok"])

        # Progressive release of WorkerTimer.js unblocks vendored copy while keeping Alpha.py
        rel_res = self.registry.release_files(
            "gemx:10", ["core/lib/javascript/mxy/core/chromex/WorkerTimer.js"]
        )
        self.assertEqual(rel_res["remaining_files"], ["tasks/lib/python/mxy/tasks/Alpha.py"])
        self.assertEqual(
            self.registry.check_write_collisions(
                "openclaw:agent-2",
                ["chatx/lib/javascript/mxy/core/chromex/WorkerTimer.js"],
            ),
            [],
        )

        # Downgrading gemx:10 to PAUSED makes Alpha.py ADVISORY so another session can proceed
        down = self.registry.set_session_status("gemx:10", "PAUSED_QUOTA")
        self.assertEqual(down["mode"], LeaseRegistry.MODE_ADVISORY)
        self.assertEqual(
            self.registry.check_write_collisions(
                "openclaw:agent-2", ["tasks/lib/python/mxy/tasks/Alpha.py"]
            ),
            [],
        )
        override_acq = self.registry.acquire_or_renew(
            session_id="openclaw:agent-3",
            expected_files=["tasks/lib/python/mxy/tasks/Alpha.py"],
            sprint_id="sprint-c",
            status="RUNNING",
        )
        self.assertTrue(override_acq["ok"])
        self.assertEqual(len(override_acq["advisory_overlaps"]), 1)

        # Trying to restore gemx:10 back to RUNNING while openclaw:agent-3 holds EXCLUSIVE fails
        restore_fail = self.registry.set_session_status("gemx:10", "RUNNING")
        self.assertFalse(restore_fail["ok"])

    def test_heartbeat_ttl_expiry_and_tab_close_release(self) -> None:
        self.registry.acquire_or_renew(
            session_id=None,
            tab_id=77,
            expected_files=["tasks/lib/python/mxy/tasks/Gamma.py"],
            sprint_id="sprint-ttl",
        )
        self.assertEqual(self.registry.get_status_summary()["active_lease_sessions"], 1)

        # Renew at +60s -> extends to 1150.0
        self.fake_now = 1060.0
        self.registry.acquire_or_renew(
            session_id="gemx:77",
            expected_files=["tasks/lib/python/mxy/tasks/Gamma.py"],
            sprint_id="sprint-ttl",
        )
        self.fake_now = 1120.0
        self.assertEqual(self.registry.get_status_summary()["active_lease_sessions"], 1)

        # Advance past 1150.0 -> auto-reaped!
        self.fake_now = 1151.0
        self.assertEqual(self.registry.get_status_summary()["active_lease_sessions"], 0)

        # Explicit tab-close release frees leases immediately
        self.registry.acquire_or_renew(
            session_id="gemx:88",
            expected_files=["tasks/lib/python/mxy/tasks/Delta.py"],
        )
        closed = self.registry.release_session(session_id=None, tab_id=88, reason="tab_closed")
        self.assertEqual(closed["released_count"], 1)
        self.assertEqual(self.registry.get_status_summary()["active_lease_sessions"], 0)


if __name__ == "__main__":
    unittest.main()
