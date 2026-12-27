"""Unit tests for mxy.tasks.SprintQueueScheduler 80%-cap drain admission."""

import json
from pathlib import Path
import sys
import tempfile
import unittest

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
for _rel in ("tasks/lib/python", "core/lib/python"):
    _p = str(PROJECTS_ROOT / _rel)
    if _p not in sys.path:
        sys.path.insert(0, _p)

from mxy.tasks.GitignoreHygieneVerifier import GitignoreHygieneVerifier  # noqa: E402
from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.OrwStyleVerifier import OrwStyleVerifier  # noqa: E402
from mxy.tasks.SprintQueueScheduler import SprintQueueScheduler  # noqa: E402
from mxy.tasks.SprintStateLedger import SprintStateLedger  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class TestSprintQueueScheduler(unittest.TestCase):
    """Verifies FIFO persistence, lock-disjoint skips, calibration, and 80% cap."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for proj in ("core", "chatx", "tasks", "qs"):
            for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                (self.root / proj / sub).mkdir(parents=True, exist_ok=True)
        self.paths = WorkspacePaths(projects_root=self.root, domain_project="tasks")
        self.paths.ensure_dirs()
        self.ledger = SprintStateLedger(self.paths)
        self.now = 1_765_800_000.0
        self.sched = SprintQueueScheduler(
            self.paths,
            ledger_store=self.ledger,
            pct_per_batch=2.0,
            clock_fn=lambda: self.now,
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_enqueue_listQueue_remove_and_clear(self) -> None:
        seed_entry = self.sched.enqueue(
            payload={
                "sprint_id": "QS-SEED-1",
                "title": "QS Catalog Audit",
                "target_projects": ["qs"],
                "objective": "Inspect takeout catalog.",
            }
        )
        self.assertEqual(seed_entry["kind"], "seed")
        self.assertEqual(seed_entry["estimated_batches"], 4)
        self.assertEqual(seed_entry["estimated_5h_pct"], 8.0)
        self.assertTrue(self.sched.queuePath().is_file())

        updated = self.sched.enqueue(
            raw_text=(
                "[SPRINT]\n"
                '{"sprint_id":"QS-SEED-1","title":"QS Updated","target_projects":["qs"],'
                '"batches":[{"id":"b1","title":"B1","expected_files":["qs/lib/A.py"],"prompt":"Do A"}]}\n'
                "[/SPRINT]"
            )
        )
        self.assertEqual(updated["kind"], "manifest")
        self.assertEqual(updated["estimated_batches"], 1)
        self.assertEqual(updated["estimated_5h_pct"], 2.0)

        self.sched.enqueue(
            payload={
                "sprint_id": "TODO-NEXT",
                "title": "Todo Cleanup",
                "target_projects": ["tasks"],
                "prompt": "Clean todo helpers.",
            }
        )
        listed = self.sched.listQueue(current_5h_pct=40.0)
        self.assertEqual(listed["queued_count"], 2)
        self.assertEqual(
            [it["sprint_id"] for it in listed["items"]], ["QS-SEED-1", "TODO-NEXT"]
        )

        removed = self.sched.remove("QS-SEED-1")
        self.assertIsNotNone(removed)
        self.assertEqual(self.sched.listQueue(current_5h_pct=40.0)["queued_count"], 1)
        self.assertEqual(self.sched.clear(), 1)
        self.assertEqual(self.sched.listQueue(current_5h_pct=40.0)["queued_count"], 0)

    def test_admitNext_enforces75CurrentAnd80Projected(self) -> None:
        self.ledger.register_or_update_sprint(
            {
                "sprint_id": "ACTIVE-TODO",
                "title": "Active Todo Sprint",
                "target_projects": ["tasks"],
                "batches": [
                    {"id": "b1", "title": "B1", "expected_files": ["tasks/lib/A.py"], "prompt": "A"},
                    {"id": "b2", "title": "B2", "expected_files": ["tasks/lib/B.py"], "prompt": "B"},
                    {"id": "b3", "title": "B3", "expected_files": ["tasks/lib/C.py"], "prompt": "C"},
                ],
            },
            session_id="gemx:1",
            chat_scope="/app/c1",
        )
        self.ledger.record_batch_test_result("ACTIVE-TODO", passed=True, batch_selector="b1")

        self.sched.enqueue(
            payload={
                "sprint_id": "QS-DRAIN",
                "title": "QS Drain Check",
                "target_projects": ["qs"],
                "batches": [
                    {"id": "q1", "title": "Q1", "expected_files": ["qs/lib/Q1.py"], "prompt": "1"},
                    {"id": "q2", "title": "Q2", "expected_files": ["qs/lib/Q2.py"], "prompt": "2"},
                    {"id": "q3", "title": "Q3", "expected_files": ["qs/lib/Q3.py"], "prompt": "3"},
                ],
            }
        )

        unsampled = self.sched.admitNext(current_5h_pct=None)
        self.assertFalse(unsampled["admitted"])
        self.assertEqual(unsampled["reason"], "quota_unsampled")

        at_75 = self.sched.admitNext(current_5h_pct=75.0)
        self.assertFalse(at_75["admitted"])
        self.assertEqual(at_75["reason"], "current_5h_cap_reached")

        over_80 = self.sched.admitNext(current_5h_pct=72.0)
        self.assertFalse(over_80["admitted"])
        self.assertEqual(over_80["reason"], "projected_5h_exceeds_80_cap")
        self.assertEqual(over_80["projected_5h_pct"], 82.0)

        exact_80 = self.sched.admitNext(current_5h_pct=70.0, session_id="gemx:9")
        self.assertTrue(exact_80["admitted"])
        self.assertEqual(exact_80["projected_5h_pct"], 80.0)
        self.assertEqual(exact_80["item"]["sprint_id"], "QS-DRAIN")
        self.assertEqual(exact_80["queued_count"], 0)

    def test_admitNext_lockDisjointAndCommonVendor(self) -> None:
        self.ledger.register_or_update_sprint(
            {
                "sprint_id": "COMMON-ACT",
                "title": "Active Common Sprint",
                "target_projects": ["core"],
                "batches": [
                    {"id": "c1", "title": "C1", "expected_files": ["core/lib/X.js"], "prompt": "X"}
                ],
            },
            session_id="gemx:2",
            chat_scope="/app/c2",
        )
        self.sched.enqueue(
            payload={
                "sprint_id": "GEMX-BLOCKED",
                "title": "Blocked GemX",
                "target_projects": ["chatx"],
                "prompt": "Wait for common.",
            },
            estimated_5h_pct=4.0,
        )
        self.sched.enqueue(
            payload={
                "sprint_id": "QS-FREE",
                "title": "Disjoint QS",
                "target_projects": ["qs"],
                "prompt": "Run immediately.",
            },
            estimated_5h_pct=4.0,
        )

        first_admit = self.sched.admitNext(current_5h_pct=50.0)
        self.assertTrue(first_admit["admitted"])
        self.assertEqual(first_admit["item"]["sprint_id"], "QS-FREE")

        still_blocked = self.sched.admitNext(current_5h_pct=50.0)
        self.assertFalse(still_blocked["admitted"])
        self.assertEqual(still_blocked["reason"], "lock_conflict")

        self.ledger.mark_completed("COMMON-ACT")
        unblocked = self.sched.admitNext(current_5h_pct=52.0)
        self.assertTrue(unblocked["admitted"])
        self.assertEqual(unblocked["item"]["sprint_id"], "GEMX-BLOCKED")

    def test_estimatePayloadCost_calibration(self) -> None:
        calib = {
            "schema_version": 1,
            "by_slug_gear": {
                "4-neon:MED": {"usage_pct_per_batch": 1.1},
                "4-neon:HIGH": {"usage_pct_per_batch": 1.75},
                "4-carbon:HIGH": {"usage_pct_per_batch": 3.5},
            },
        }
        b_cnt, seed_med = SprintQueueScheduler.estimatePayloadCost(
            "seed",
            {"sprint_id": "S-MED", "target_projects": ["qs"], "objective": "Routine"},
            pct_per_batch=2.5,
            calibration=calib,
        )
        self.assertEqual((b_cnt, seed_med), (4, 4.4))

        _, seed_hi = SprintQueueScheduler.estimatePayloadCost(
            "seed",
            {"sprint_id": "S-HI", "gear": "HIGH", "target_projects": ["qs"]},
            pct_per_batch=2.5,
            calibration=calib,
        )
        self.assertEqual(seed_hi, 7.0)

        m_cnt, m_pct = SprintQueueScheduler.estimatePayloadCost(
            "manifest",
            {
                "sprint_id": "M-MIX",
                "batches": [
                    {"id": "b1", "gear": "HIGH"},
                    {"id": "b2", "gear": "MED"},
                    {"id": "b3", "tier": "frontier", "gear": "HIGH"},
                    {"id": "b4", "tier": "fast", "gear": "LOW"},
                ],
            },
            pct_per_batch=2.5,
            calibration=calib,
        )
        self.assertEqual(m_cnt, 4)
        self.assertEqual(m_pct, 8.85)

    def test_admitNext_calibratedSlugGear80Cap(self) -> None:
        cal_file = self.root / "custom_calib.json"
        cal_sched = SprintQueueScheduler(
            self.paths,
            ledger_store=self.ledger,
            pct_per_batch=2.5,
            clock_fn=lambda: self.now,
            calibration_path=cal_file,
        )
        self.assertEqual(cal_sched.calibrationPath(), cal_file)
        self.assertIsNone(cal_sched.loadCalibration())

        pre_item = cal_sched.enqueue(
            payload={
                "sprint_id": "QS-NEON",
                "title": "Routine Neon Seed",
                "target_projects": ["qs"],
                "objective": "Run routine Neon batches.",
            }
        )
        self.assertEqual(pre_item["estimated_5h_pct"], 10.0)
        blocked_uncal = cal_sched.admitNext(current_5h_pct=71.0, dry_run=True)
        self.assertFalse(blocked_uncal["admitted"])
        self.assertEqual(blocked_uncal["reason"], "projected_5h_exceeds_80_cap")

        cal_file.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "by_slug_gear": {
                        "4-neon:MED": {"usage_pct_per_batch": 1.0},
                        "4-neon:HIGH": {"usage_pct_per_batch": 1.8},
                        "4-carbon:HIGH": {"usage_pct_per_batch": 4.0},
                    },
                }
            ),
            encoding="utf-8",
        )
        self.ledger.register_or_update_sprint(
            {
                "sprint_id": "TODO-ACT",
                "title": "Active Neon Todo",
                "target_projects": ["tasks"],
                "batches": [
                    {"id": "t1", "title": "T1", "gear": "HIGH", "expected_files": ["tasks/lib/A.py"], "prompt": "A"},
                    {"id": "t2", "title": "T2", "gear": "MED", "expected_files": ["tasks/lib/B.py"], "prompt": "B"},
                ],
            },
            session_id="gemx:3",
            chat_scope="/app/c3",
        )
        front_item = cal_sched.enqueue(
            payload={
                "sprint_id": "GEMX-CARBON",
                "title": "Frontier Carbon",
                "tier": "frontier",
                "target_projects": ["chatx"],
                "batches": [
                    {"id": "g1", "title": "G1", "gear": "HIGH", "expected_files": ["chatx/lib/A.js"], "prompt": "A"},
                    {"id": "g2", "title": "G2", "gear": "HIGH", "expected_files": ["chatx/lib/B.js"], "prompt": "B"},
                ],
            }
        )
        self.assertEqual(front_item["estimated_5h_pct"], 8.0)

        snap = cal_sched.listQueue(current_5h_pct=72.0)
        self.assertTrue(snap["calibration_loaded"])
        self.assertEqual(snap["inflight_remaining_pct"], 2.8)
        self.assertEqual(snap["items"][0]["estimated_5h_pct"], 4.0)
        self.assertTrue(snap["items"][0]["admission"]["eligible"])
        self.assertEqual(snap["items"][0]["admission"]["projected_5h_pct"], 78.8)
        self.assertFalse(snap["items"][1]["admission"]["eligible"])
        self.assertEqual(snap["items"][1]["admission"]["projected_5h_pct"], 82.8)

        admitted = cal_sched.admitNext(current_5h_pct=72.0)
        self.assertTrue(admitted["admitted"])
        self.assertEqual(admitted["item"]["sprint_id"], "QS-NEON")
        self.assertEqual(admitted["projected_5h_pct"], 78.8)

        denied_carbon = cal_sched.admitNext(current_5h_pct=72.0)
        self.assertFalse(denied_carbon["admitted"])
        self.assertEqual(denied_carbon["reason"], "projected_5h_exceeds_80_cap")

    def test_gitignore_and_oo_style_hygiene(self) -> None:
        gi = GitignoreHygieneVerifier(PROJECTS_ROOT)
        ignored = gi.check_ignored_paths(
            ["tasks/data/index_mtime_cache.json", "tasks/data/sprint_queue.json"]
        )
        self.assertEqual(
            ignored,
            {"tasks/data/index_mtime_cache.json", "tasks/data/sprint_queue.json"},
        )
        src_path = PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "SprintQueueScheduler.py"
        oo = OoGranularityVerifier(PROJECTS_ROOT)
        self.assertEqual(oo.verify_file(src_path), [])
        orw = OrwStyleVerifier(PROJECTS_ROOT)
        self.assertEqual(orw.verify_file(src_path), [])


if __name__ == "__main__":
    unittest.main()
