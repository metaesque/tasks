"""Unit tests for mxy.tasks.WorkCardCatalog."""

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

from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.OrwStyleVerifier import OrwStyleVerifier  # noqa: E402
from mxy.tasks.WorkCardCatalog import WorkCardCatalog  # noqa: E402
from mxy.tasks.WorkCardCodec import WorkCardCodec  # noqa: E402


class TestWorkCardCatalog(unittest.TestCase):
    """Verifies card inspection, creation, duplicate checks, and indexing."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.work_dir = self.root / "config" / "local" / "work"
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.catalog = WorkCardCatalog(
            projects_root=self.root, work_dir=self.work_dir
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _seedCompleted(self, work_id: str) -> Path:
        dest = self.work_dir / "completed" / "2026-12" / f"{work_id}.md"
        dest.parent.mkdir(parents=True, exist_ok=True)
        meta = {
            "id": work_id,
            "title": f"Completed {work_id}",
            "status": "completed",
            "priority": "P1",
            "modality": "sprint",
            "target_projects": ["tasks"],
            "after": [],
        }
        dest.write_text(
            WorkCardCodec.renderCard(meta, f"### Done {work_id}\nFinished.\n"),
            encoding="utf-8",
        )
        return dest

    def test_addCard(self) -> None:
        """Create validated active card and recompile WORK_INDEX.md."""
        res = self.catalog.addCard(
            "TASK-NEW-1",
            "Add Direct Launcher",
            target_projects=["todo"],
            priority="P1",
            modality="sprint",
            goal="Launch cards directly from CLI.",
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["rel_path"], "active/tasks/TASK-NEW-1.md")
        self.assertEqual(res["lock_scopes"], ["tasks"])
        self.assertFalse(res["overwritten"])
        card_path = Path(res["file_path"])
        self.assertTrue(card_path.is_file())
        index_path = Path(res["index_output"])
        self.assertTrue(index_path.is_file())
        index_text = index_path.read_text(encoding="utf-8")
        self.assertTrue("TASK-NEW-1" in index_text)

    def test_addCard_general(self) -> None:
        """Route empty target_projects into active/general with global lock."""
        res = self.catalog.addCard(
            "GEN-WIDE-1",
            "Workspace Wide Sweep",
            target_projects=[],
            priority="P0",
            modality="codemod",
        )
        self.assertEqual(res["rel_path"], "active/general/GEN-WIDE-1.md")
        self.assertEqual(res["lock_scopes"], ["workspace-general"])

    def test_addCard_duplicate(self) -> None:
        """Reject duplicate active or completed IDs unless overwrite=True."""
        self.catalog.addCard("DUP-1", "First Card", target_projects=["qs"])
        with self.assertRaises(ValueError):
            self.catalog.addCard("DUP-1", "Second Card", target_projects=["qs"])

        self._seedCompleted("MXY-DONE-1")
        with self.assertRaises(ValueError):
            self.catalog.addCard(
                "METAXY-DONE-1", "Canonical Clash", target_projects=["tasks"]
            )

    def test_addCard_overwrite(self) -> None:
        """Replace existing active card and remove stale bucket file."""
        first = self.catalog.addCard(
            "MOVE-1", "Initial", target_projects=["qs"], priority="P2"
        )
        old_path = Path(first["file_path"])
        self.assertTrue(old_path.is_file())

        second = self.catalog.addCard(
            "MOVE-1",
            "Moved to Tasks",
            target_projects=["tasks"],
            priority="P0",
            modality="local_farm",
            overwrite=True,
        )
        self.assertTrue(second["overwritten"])
        self.assertEqual(second["rel_path"], "active/tasks/MOVE-1.md")
        self.assertEqual(second["removed_old_rel"], "active/qs/MOVE-1.md")
        self.assertFalse(old_path.exists())
        self.assertTrue(Path(second["file_path"]).is_file())

    def test_addCard_invalid(self) -> None:
        """Reject empty title, invalid status, or unsupported modality."""
        with self.assertRaises(ValueError):
            self.catalog.addCard("BAD-1", "   ")
        with self.assertRaises(ValueError):
            self.catalog.addCard("BAD-2", "Bad Status", status="bogus")
        with self.assertRaises(ValueError):
            self.catalog.addCard("BAD-3", "Bad Mod", modality="teleport")

    def test_showCard(self) -> None:
        """Return full metadata, expanded locks, blockers, and verbatim body."""
        self._seedCompleted("DEP-OK")
        self.catalog.addCard(
            "SHOW-1",
            "Inspect Core Work",
            target_projects=["core"],
            priority="P1",
            modality="agy",
            after=["DEP-OK", "DEP-MISSING"],
            body="Line one prose.\nLine two details.",
        )
        detail = self.catalog.showCard("SHOW-1")
        self.assertTrue(detail["ok"])
        self.assertEqual(detail["id"], "SHOW-1")
        self.assertEqual(detail["lock_scopes"], ["audio", "chatx", "core"])
        self.assertEqual(detail["readiness"], "blocked")
        self.assertEqual(detail["unsatisfied_after"], ["DEP-MISSING"])
        self.assertEqual(detail["tree"], "active")
        self.assertTrue("Line two details." in detail["body"])

    def test_showCard_completed(self) -> None:
        """Find completed card via canonical METAXY/MXY prefix matching."""
        self._seedCompleted("MXY-HIST-9")
        detail = self.catalog.showCard("METAXY-HIST-9")
        self.assertEqual(detail["id"], "MXY-HIST-9")
        self.assertEqual(detail["tree"], "completed")
        self.assertEqual(detail["readiness"], "done")
        self.assertTrue("Finished." in detail["body"])

    def test_showCard_missing(self) -> None:
        """Raise FileNotFoundError when card ID does not exist."""
        with self.assertRaises(FileNotFoundError):
            self.catalog.showCard("NO-SUCH-CARD")

    def test_formatShowReport(self) -> None:
        """Format card inspection details cleanly without backticks."""
        report = WorkCardCatalog.formatShowReport(
            {
                "id": "SHOW-2",
                "title": "Demo Card",
                "status": "ready",
                "priority": "P1",
                "weight": 70,
                "modality": "local_farm",
                "target_projects": ["tasks"],
                "lock_scopes": ["tasks"],
                "after": ["BASE-1"],
                "unsatisfied_after": [],
                "readiness": "ready",
                "tree": "active",
                "rel_path": "active/tasks/SHOW-2.md",
                "body": "Body line here.",
            }
        )
        self.assertFalse("`" in report)
        self.assertTrue("Work Card SHOW-2 (ready)" in report)
        self.assertTrue("modality=local_farm" in report)
        self.assertTrue("Body line here." in report)

    def test_formatAddReport(self) -> None:
        """Format creation receipt cleanly without backticks."""
        report = WorkCardCatalog.formatAddReport(
            {
                "id": "NEW-9",
                "rel_path": "active/tasks/NEW-9.md",
                "overwritten": False,
                "lock_scopes": ["tasks"],
                "meta": {
                    "priority": "P1",
                    "modality": "sprint",
                    "status": "ready",
                },
                "index_output": "/tmp/work/WORK_INDEX.md",
            }
        )
        self.assertFalse("`" in report)
        self.assertTrue("Created work card NEW-9" in report)
        self.assertTrue("active/tasks/NEW-9.md" in report)

    def test_flow_ooStyleHygiene(self) -> None:
        """Verify WorkCardCatalog passes OO and OrwStyle verifiers."""
        src = (
            PROJECT_ROOT
            / "lib"
            / "python"
            / "mxy"
            / "tasks"
            / "WorkCardCatalog.py"
        )
        self.assertEqual(OoGranularityVerifier(PROJECTS_ROOT).verify_file(src), [])
        self.assertEqual(OrwStyleVerifier(PROJECTS_ROOT).verify_file(src), [])


if __name__ == "__main__":
    unittest.main()
