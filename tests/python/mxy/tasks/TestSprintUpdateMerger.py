"""Unit tests for mxy.tasks.SprintUpdateMerger idempotent ledger updates and OO bounds."""

import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
for _p in (PROJECT_ROOT / "lib" / "python", PROJECTS_ROOT / "core" / "lib" / "python"):
    if _p.is_dir() and str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.SprintStateLedger import SprintStateLedger  # noqa: E402
from mxy.tasks.SprintUpdateMerger import SprintUpdateMerger  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class TestSprintUpdateMerger(unittest.TestCase):
    """Verifies SprintUpdateMerger batch deduplication, K-leaf sizing meta, and OO bounds."""

    def test_apply_to_ledger_split_and_k_leaf_meta(self) -> None:
        """Applies split_current idempotently and stamps k_leaf_count & tail sizing meta."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            for proj in ("core", "tasks"):
                for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                    (root / proj / sub).mkdir(parents=True, exist_ok=True)
            b_rel = "tasks/lib/python/mxy/tasks/B.py"
            b_abs = root / b_rel
            b_abs.parent.mkdir(parents=True, exist_ok=True)
            b_abs.write_text("class B:\n    def run(self) -> int:\n        return 2\n" * 15, encoding="utf-8")

            paths = WorkspacePaths(projects_root=root)
            paths.ensure_dirs()
            mgr = SprintStateLedger(paths)
            ledger = mgr.register_or_update_sprint(
                {
                    "sprint_id": "sp-merger",
                    "title": "Merger Test",
                    "target_projects": ["tasks"],
                    "batches": [
                        {
                            "id": "B1",
                            "title": "Batch 1",
                            "gear": "MED",
                            "expected_files": ["tasks/lib/python/mxy/tasks/A.py"],
                            "run_tests": True,
                            "prompt": "A",
                        }
                    ],
                }
            )
            SprintUpdateMerger.apply_to_ledger(
                mgr,
                ledger,
                {
                    "op": "split_current",
                    "current_batch": {"id": "B1", "expected_files": ["tasks/lib/python/mxy/tasks/A.py"]},
                    "insert_batches": [
                        {"id": "b1", "title": "Self", "expected_files": ["tasks/tests/python/mxy/tasks/TestA.py"]},
                        {"id": "B1B", "title": "Leaf B", "expected_files": ["tasks/lib/python/mxy/tasks/Mid.py"]},
                        {"id": "B1C", "title": "Tail C", "expected_files": [b_rel]},
                    ],
                },
            )
            self.assertEqual([b["id"] for b in ledger["batches"]], ["B1", "B1B", "B1C"])
            self.assertIn("tasks/tests/python/mxy/tasks/TestA.py", ledger["batches"][0]["expected_files"])
            self.assertEqual(ledger["batches"][0]["k_leaf_count"], 3)
            meta = ledger["last_split_meta"]
            self.assertEqual(meta["k_leaf_count"], 3)
            self.assertFalse(meta["degenerate_two_way"])
            self.assertEqual(meta["tail_batch_id"], "B1C")
            self.assertEqual(meta["tail_verified_lines"], 45)
            self.assertGreater(meta["tail_estimated_bytes"], 0)

    def test_compute_split_sizing_meta_degenerate(self) -> None:
        """Flags degenerate_two_way in split sizing telemetry when 1 tail batch stays oversized."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                (root / "tasks" / sub).mkdir(parents=True, exist_ok=True)
            paths = WorkspacePaths(projects_root=root)
            meta = SprintUpdateMerger.compute_split_sizing_meta(
                paths,
                {"id": "B1A", "gear": "MED", "expected_files": ["tasks/lib/A.py", "tasks/tests/TestA.py"]},
                [{
                    "id": "B1B",
                    "gear": "MED",
                    "expected_files": [
                        "tasks/lib/B.py", "tasks/tests/TestB.py",
                        "tasks/lib/C.py", "tasks/tests/TestC.py",
                        "tasks/lib/D.py", "tasks/tests/TestD.py",
                    ],
                }],
            )
            self.assertEqual(meta["k_leaf_count"], 2)
            self.assertTrue(meta["degenerate_two_way"])

    def test_flow_oo_granularity_bounds(self) -> None:
        """Verifies SprintUpdateMerger satisfies OoGranularityVerifier bounds."""
        verifier = OoGranularityVerifier(PROJECTS_ROOT)
        src_p = PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "SprintUpdateMerger.py"
        self.assertEqual(
            verifier.inspect_python_file(
                "tasks/lib/python/mxy/tasks/SprintUpdateMerger.py",
                src_p.read_text(encoding="utf-8"),
            ),
            [],
        )


if __name__ == "__main__":
    unittest.main()
