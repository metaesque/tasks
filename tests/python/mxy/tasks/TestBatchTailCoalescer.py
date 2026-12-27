"""Unit tests for mxy.tasks.BatchTailCoalescer tail micro-batch folding."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
for _lib in (PROJECT_ROOT / "lib" / "python", PROJECTS_ROOT / "core" / "lib" / "python"):
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy import tasks  # BatchTailCoalescer, OoGranularityVerifier, OrwStyleVerifier  # noqa: E402


class TestBatchTailCoalescer(unittest.TestCase):
    """Verify < 8 KB changelog/version tail coalescing and file-cap guards."""

    def setUp(self) -> None:
        """Create temporary workspace root for disk-backed byte estimation."""
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for proj in ("tasks", "audio", "chatx"):
            for sub in tasks.WorkspacePaths.FORMAL_PROJECT_DIRS:
                (self.root / proj / sub).mkdir(parents=True, exist_ok=True)
        self.paths = tasks.WorkspacePaths(projects_root=self.root, domain_project="tasks")
        self.paths.ensure_dirs()

    def tearDown(self) -> None:
        """Clean up temporary workspace directory."""
        self.tmp.cleanup()

    def test_isTrivialMetadataFile(self) -> None:
        """Classify CHANGELOG, project, manifest, and version metadata files."""
        coal = tasks.BatchTailCoalescer
        for rel in (
            "tasks/docs/CHANGELOG.md",
            "audio/docs/CHANGELOG.md",
            "tasks/project.json",
            "chatx/manifest.json",
            "chatx/package.json",
            "todo/VERSION.txt",
            "core/data/app_version.json",
        ):
            self.assertTrue(coal.isTrivialMetadataFile(rel), rel)
        for rel in (
            "tasks/lib/python/mxy/tasks/BatchTailCoalescer.py",
            "tasks/tests/python/mxy/tasks/TestBatchTailCoalescer.py",
            "tasks/Makefile",
            "AGENTS.md",
        ):
            self.assertFalse(coal.isTrivialMetadataFile(rel), rel)

    def test_coalesceTailBatches_folds(self) -> None:
        """Fold trailing < 8 KB changelog and version batches into prior code batch."""
        coal = tasks.BatchTailCoalescer
        (self.root / "tasks/docs/CHANGELOG.md").write_text("# todo\n" * 120, encoding="utf-8")
        (self.root / "tasks/project.json").write_text('{"version": "1.13.44"}\n', encoding="utf-8")
        batches = [
            {
                "id": "b1-code",
                "title": "Core implementation",
                "gear": "MED",
                "expected_files": [
                    "tasks/lib/python/mxy/tasks/Alpha.py",
                    "tasks/tests/python/mxy/tasks/TestAlpha.py",
                ],
                "run_tests": True,
                "prompt": "Implement Alpha.",
            },
            {
                "id": "b2-ver",
                "title": "Bump version",
                "gear": "MED",
                "expected_files": ["tasks/project.json", "chatx/manifest.json"],
                "run_tests": False,
                "prompt": "Bump version metadata.",
            },
            {
                "id": "b3-changelog",
                "title": "Update changelog",
                "gear": "MED",
                "expected_files": ["tasks/docs/CHANGELOG.md"],
                "run_tests": False,
                "prompt": "Append changelog entry.",
            },
        ]
        out, did = coal.coalesceTailBatches(batches, paths=self.paths)
        self.assertTrue(did)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["id"], "b1-code")
        self.assertEqual(
            out[0]["expected_files"],
            [
                "tasks/lib/python/mxy/tasks/Alpha.py",
                "tasks/tests/python/mxy/tasks/TestAlpha.py",
                "tasks/project.json",
                "chatx/manifest.json",
                "tasks/docs/CHANGELOG.md",
            ],
        )
        self.assertTrue("Bump version metadata." in out[0]["prompt"])
        self.assertTrue("Append changelog entry." in out[0]["prompt"])

    def test_canCoalesceTail_limits(self) -> None:
        """Skip coalescing when tail >= 8 KB, exceeds file cap, or touches code."""
        coal = tasks.BatchTailCoalescer
        code_batch = {
            "id": "b1",
            "expected_files": [
                "tasks/lib/python/mxy/tasks/A.py",
                "tasks/tests/python/mxy/tasks/TestA.py",
            ],
            "prompt": "A.",
        }
        over_bytes_tail = {
            "id": "b2",
            "expected_files": ["tasks/docs/CHANGELOG.md"],
            "estimated_output_bytes": 9_000,
            "prompt": "Large changelog.",
        }
        ok_bytes, why_bytes = coal.canCoalesceTail(code_batch, over_bytes_tail)
        self.assertFalse(ok_bytes)
        self.assertEqual(why_bytes, "tail_over_byte_limit")

        full_code_batch = {
            "id": "b1",
            "expected_files": [
                "tasks/lib/python/mxy/tasks/A.py",
                "tasks/tests/python/mxy/tasks/TestA.py",
                "tasks/lib/python/mxy/tasks/B.py",
                "tasks/tests/python/mxy/tasks/TestB.py",
                "tasks/lib/python/mxy/tasks/C.py",
                "tasks/tests/python/mxy/tasks/TestC.py",
            ],
            "prompt": "Six code files.",
        }
        small_tail = {
            "id": "b2",
            "expected_files": ["tasks/docs/CHANGELOG.md"],
            "prompt": "Changelog.",
        }
        ok_cap, why_cap = coal.canCoalesceTail(full_code_batch, small_tail)
        self.assertFalse(ok_cap)
        self.assertEqual(why_cap, "file_cap_exceeded")

        five_code_batch = {
            "id": "b1",
            "expected_files": full_code_batch["expected_files"][:5],
            "prompt": "Five code files.",
        }
        three_cfg_tail = {
            "id": "b2",
            "expected_files": [
                "tasks/project.json",
                "chatx/manifest.json",
                "tasks/docs/CHANGELOG.md",
            ],
            "prompt": "Three config/doc files unlock 8-file cap.",
        }
        ok_bonus, _ = coal.canCoalesceTail(five_code_batch, three_cfg_tail)
        self.assertTrue(ok_bonus)

    def test_flow_oo_bounds(self) -> None:
        """Verify BatchTailCoalescer passes OO granularity and ORW style checks."""
        mod_p = PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "BatchTailCoalescer.py"
        tst_p = Path(__file__).resolve()
        self.assertEqual(tasks.OoGranularityVerifier(PROJECTS_ROOT).verify_file(mod_p), [])
        self.assertEqual(tasks.OrwStyleVerifier(PROJECTS_ROOT).verify_file(mod_p), [])
        self.assertEqual(tasks.OrwStyleVerifier(PROJECTS_ROOT).verify_file(tst_p), [])


if __name__ == "__main__":
    unittest.main()
