"""Unit tests for mxy.tasks.WorkIndexCompiler."""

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

from mxy.core import workspace  # BacktickPolicy  # noqa: E402
from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.OrwStyleVerifier import OrwStyleVerifier  # noqa: E402
from mxy.tasks.WorkCardCodec import WorkCardCodec  # noqa: E402
from mxy.tasks.WorkIndexCompiler import WorkIndexCompiler  # noqa: E402


class TestWorkIndexCompiler(unittest.TestCase):
    """Verifies card scanning, WORK_INDEX.md compilation, and wave solving."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.work_dir = self.root / "config" / "local" / "work"
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.compiler = WorkIndexCompiler(
            projects_root=self.root, work_dir=self.work_dir
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _writeCard(
        self,
        work_id: str,
        *,
        title: str = "",
        status: str = "ready",
        priority: str = "P2",
        modality: str = "sprint",
        target_projects: list[str] | None = None,
        after: list[str] | None = None,
        subdir: str | None = None,
    ) -> Path:
        meta = {
            "id": work_id,
            "title": title or f"Title for {work_id}",
            "status": status,
            "priority": priority,
            "modality": modality,
            "target_projects": target_projects or [],
            "after": after or [],
        }
        rel = (
            f"{subdir}/{work_id}.md"
            if subdir
            else WorkCardCodec.resolveBucketRelPath(work_id, meta["target_projects"])
        )
        dest = self.work_dir / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        body = f"### Sprint {work_id}: {meta['title']}\nDetails.\n"
        dest.write_text(WorkCardCodec.renderCard(meta, body), encoding="utf-8")
        return dest

    def test_priorityWeight(self) -> None:
        """Map canonical P0..P4 labels, words, and integers to weights."""
        self.assertEqual(WorkIndexCompiler.priorityWeight("P0"), 100)
        self.assertEqual(WorkIndexCompiler.priorityWeight("high"), 70)
        self.assertEqual(WorkIndexCompiler.priorityWeight("P2"), 40)
        self.assertEqual(WorkIndexCompiler.priorityWeight("low"), 20)
        self.assertEqual(WorkIndexCompiler.priorityWeight("85"), 85)
        self.assertEqual(WorkIndexCompiler.priorityWeight("unknown"), 40)

    def test_expandLockScopes(self) -> None:
        """Expand core to MV3 consumers and empty projects to general lock."""
        self.assertEqual(
            WorkIndexCompiler.expandLockScopes(["common"]),
            ["audio", "chatx", "core"],
        )
        self.assertEqual(
            WorkIndexCompiler.expandLockScopes([]),
            ["workspace-general"],
        )
        self.assertEqual(
            WorkIndexCompiler.expandLockScopes(["todo", "qs"]),
            ["qs", "tasks"],
        )

    def test_scanCards(self) -> None:
        """Scan active/ and completed/ directories and resolve after deps."""
        self._writeCard("BASE-0", status="done", subdir="completed")
        self._writeCard(
            "TASK-1", priority="P0", target_projects=["tasks"], after=["BASE-0"]
        )
        self._writeCard(
            "TASK-2", priority="P1", target_projects=["qs"], after=["TASK-1"]
        )
        self._writeCard(
            "TASK-3", status="in_progress", target_projects=["mail"]
        )
        scan = self.compiler.scanCards()
        by_id = {c["id"]: c for c in scan["cards"]}
        self.assertEqual(by_id["TASK-1"]["readiness"], "ready")
        self.assertEqual(by_id["TASK-2"]["readiness"], "blocked")
        self.assertEqual(by_id["TASK-2"]["unsatisfied_after"], ["TASK-1"])
        self.assertEqual(by_id["TASK-3"]["readiness"], "in_progress")
        self.assertEqual(scan["counts"]["ready"], 1)
        self.assertEqual(scan["counts"]["blocked"], 1)
        self.assertEqual(scan["counts"]["completed_total"], 1)

    def test_scanCards_inferred(self) -> None:
        """Infer missing frontmatter and match METAXY/MXY completed deps."""
        self._writeCard(
            "MXY-LOCAL-VAULT", status="completed", subdir="completed/2026-12"
        )
        plain_card = self.work_dir / "active" / "hostmon" / "NODE-CHECK-1.md"
        plain_card.parent.mkdir(parents=True, exist_ok=True)
        plain_card.write_text(
            "- **Goal:** Verify node health monitor.\n"
            "- **After:** METAXY-LOCAL-VAULT\n",
            encoding="utf-8",
        )
        scan = self.compiler.scanCards()
        self.assertEqual(len(scan["cards"]), 1)
        card = scan["cards"][0]
        self.assertEqual(card["id"], "NODE-CHECK-1")
        self.assertEqual(card["title"], "Verify node health monitor")
        self.assertEqual(card["target_projects"], ["node"])
        self.assertEqual(card["lock_scopes"], ["node"])
        self.assertEqual(card["readiness"], "ready")
        self.assertEqual(card["unsatisfied_after"], [])

    def test_solveWave_optimal(self) -> None:
        """Choose higher total weight pair over single P0 core blocker."""
        cards = [
            {
                "id": "CORE-BIG",
                "weight": 100,
                "lock_scopes": ["audio", "chatx", "core"],
                "readiness": "ready",
            },
            {
                "id": "CHATX-A",
                "weight": 70,
                "lock_scopes": ["chatx"],
                "readiness": "ready",
            },
            {
                "id": "AUDIO-B",
                "weight": 70,
                "lock_scopes": ["audio"],
                "readiness": "ready",
            },
            {
                "id": "QS-C",
                "weight": 40,
                "lock_scopes": ["qs"],
                "readiness": "ready",
            },
        ]
        res = WorkIndexCompiler.solveWave(cards, slots=4)
        ids = [c["id"] for c in res["selected"]]
        self.assertEqual(ids, ["AUDIO-B", "CHATX-A", "QS-C"])
        self.assertEqual(res["total_weight"], 180)
        self.assertEqual(res["solver"], "exact")
        self.assertEqual(res["skipped_lock_conflicts"][0]["id"], "CORE-BIG")

    def test_solveWave_disjoint(self) -> None:
        """Enforce N-slot cap, exclude_ids, and global workspace-general mutex."""
        cards = [
            {
                "id": "GEN-1",
                "weight": 100,
                "lock_scopes": ["workspace-general"],
                "readiness": "ready",
            },
            {
                "id": "GEN-2",
                "weight": 70,
                "lock_scopes": ["workspace-general"],
                "readiness": "ready",
            },
            {
                "id": "P-A",
                "weight": 70,
                "lock_scopes": ["tasks"],
                "readiness": "ready",
            },
            {
                "id": "P-B",
                "weight": 40,
                "lock_scopes": ["qs"],
                "readiness": "ready",
            },
            {
                "id": "P-C",
                "weight": 20,
                "lock_scopes": ["mail"],
                "readiness": "ready",
            },
        ]
        res = WorkIndexCompiler.solveWave(cards, slots=3, exclude_ids=["P-A"])
        self.assertEqual([c["id"] for c in res["selected"]], ["GEN-1"])
        self.assertEqual(res["total_weight"], 100)
        skipped_by_id = {
            c["id"]: c["overlap"] for c in res["skipped_lock_conflicts"]
        }
        self.assertEqual(skipped_by_id["GEN-2"], ["workspace-general"])
        self.assertEqual(skipped_by_id["P-B"], ["workspace-general"])
        self.assertEqual(skipped_by_id["P-C"], ["workspace-general"])

    def test_solveWave_general(self) -> None:
        """Block workspace-general with project cards in exact and greedy paths."""
        cards = [
            {
                "id": "GEN-1",
                "weight": 100,
                "lock_scopes": ["workspace-general"],
                "readiness": "ready",
            },
            {
                "id": "P-A",
                "weight": 70,
                "lock_scopes": ["tasks"],
                "readiness": "ready",
            },
            {
                "id": "P-B",
                "weight": 70,
                "lock_scopes": ["qs"],
                "readiness": "ready",
            },
        ]
        res = WorkIndexCompiler.solveWave(cards, slots=4)
        self.assertEqual([c["id"] for c in res["selected"]], ["P-A", "P-B"])
        self.assertEqual(res["total_weight"], 140)
        self.assertEqual(
            res["skipped_lock_conflicts"],
            [{"id": "GEN-1", "overlap": ["workspace-general"]}],
        )

        proj_first = [
            {"id": "P-HIGH", "weight": 100, "lock_scopes": ["tasks"]},
            {"id": "GEN-LOW", "weight": 70, "lock_scopes": ["workspace-general"]},
            {"id": "P-NEXT", "weight": 40, "lock_scopes": ["qs"]},
        ]
        self.assertEqual(
            WorkIndexCompiler._greedyFallback(proj_first, slots=3),
            [0, 2],
        )
        gen_first = [
            {"id": "GEN-HIGH", "weight": 100, "lock_scopes": ["workspace-general"]},
            {"id": "P-LOW", "weight": 70, "lock_scopes": ["tasks"]},
        ]
        self.assertEqual(
            WorkIndexCompiler._greedyFallback(gen_first, slots=3),
            [0],
        )

    def test_solveWave_tiebreak(self) -> None:
        """Break equal-weight ties deterministically by lexicographic ID."""
        cards = [
            {"id": "Z-1", "weight": 70, "lock_scopes": ["tasks"], "readiness": "ready"},
            {"id": "A-1", "weight": 70, "lock_scopes": ["tasks"], "readiness": "ready"},
        ]
        res = WorkIndexCompiler.solveWave(cards, slots=4)
        self.assertEqual([c["id"] for c in res["selected"]], ["A-1"])

    def test_solveWave_projects(self) -> None:
        """Prioritize matching include_projects first and backfill remaining slots."""
        cards = [
            {
                "id": "TASKS-P0",
                "weight": 100,
                "target_projects": ["tasks"],
                "lock_scopes": ["tasks"],
                "readiness": "ready",
            },
            {
                "id": "CORE-P0",
                "weight": 100,
                "target_projects": ["core"],
                "lock_scopes": ["audio", "chatx", "core"],
                "readiness": "ready",
            },
            {
                "id": "SWEEP-FOOD",
                "weight": 20,
                "target_projects": ["food"],
                "lock_scopes": ["food"],
                "readiness": "ready",
            },
            {
                "id": "SWEEP-AUDIO",
                "weight": 20,
                "target_projects": ["audio"],
                "lock_scopes": ["audio"],
                "readiness": "ready",
            },
            {
                "id": "QS-P1",
                "weight": 70,
                "target_projects": ["qs"],
                "lock_scopes": ["qs"],
                "readiness": "ready",
            },
        ]
        res = WorkIndexCompiler.solveWave(
            cards, slots=4, include_projects=["metafood", "audiox"]
        )
        self.assertEqual(
            [c["id"] for c in res["selected"]],
            ["SWEEP-AUDIO", "SWEEP-FOOD", "TASKS-P0", "QS-P1"],
        )
        self.assertEqual(res["total_weight"], 210)
        skipped_ids = {c["id"] for c in res["skipped_lock_conflicts"]}
        self.assertIn("CORE-P0", skipped_ids)

    def test_solveWave_exclusions(self) -> None:
        """Filter out exclude_projects before solving prioritized and backfill waves."""
        cards = [
            {
                "id": "TASKS-1",
                "weight": 100,
                "target_projects": ["tasks"],
                "lock_scopes": ["tasks"],
                "readiness": "ready",
            },
            {
                "id": "QS-1",
                "weight": 70,
                "target_projects": ["qs"],
                "lock_scopes": ["qs"],
                "readiness": "ready",
            },
            {
                "id": "MAIL-1",
                "weight": 40,
                "target_projects": ["mail"],
                "lock_scopes": ["mail"],
                "readiness": "ready",
            },
        ]
        res = WorkIndexCompiler.solveWave(
            cards,
            slots=3,
            include_projects=["mail"],
            exclude_projects=["todo"],
        )
        self.assertEqual([c["id"] for c in res["selected"]], ["MAIL-1", "QS-1"])
        self.assertEqual(res["ready_candidates"], 2)

    def test_selectNextWave_filters(self) -> None:
        """Propagate include_projects and exclude_projects through selectNextWave."""
        self._writeCard("W-TASKS", priority="P0", target_projects=["tasks"])
        self._writeCard("W-QS", priority="P1", target_projects=["qs"])
        self._writeCard("SWEEP-HAYS", priority="P3", target_projects=["hays"])
        self._writeCard("SWEEP-NODE", priority="P3", target_projects=["node"])
        res = self.compiler.selectNextWave(
            slots=3,
            include_projects=["hays75"],
            exclude_projects=["tasks"],
        )
        self.assertEqual(
            [c["id"] for c in res["selected"]],
            ["SWEEP-HAYS", "W-QS", "SWEEP-NODE"],
        )

    def test_compileIndex(self) -> None:
        """Write zero-backtick WORK_INDEX.md with wave summary and blockers."""
        self._writeCard(
            "WP-1",
            title="Core backtick | Pipe Title",
            priority="P0",
            target_projects=["core"],
        )
        self._writeCard(
            "WP-2",
            title="QS Independent",
            priority="P1",
            target_projects=["qs"],
        )
        self._writeCard(
            "WP-3",
            title="Blocked Downstream",
            priority="P0",
            target_projects=["mail"],
            after=["WP-1"],
        )
        res = self.compiler.compileIndex(slots=4)
        out_path = Path(res["output_path"])
        self.assertTrue(out_path.is_file())
        self.assertTrue(res["changed"])
        text = out_path.read_text(encoding="utf-8")
        self.assertFalse("`" in text)
        self.assertEqual(
            workspace.BacktickPolicy.inspectMarkdown("WORK_INDEX.md", text),
            [],
        )
        self.assertTrue("WP-1" in text and "WP-2" in text and "WP-3" in text)
        self.assertEqual(
            [c["id"] for c in res["wave"]["selected"]], ["WP-1", "WP-2"]
        )

    def test_flow_ooStyleHygiene(self) -> None:
        """Verify WorkIndexCompiler passes OO and OrwStyle verifiers."""
        src = (
            PROJECT_ROOT
            / "lib"
            / "python"
            / "mxy"
            / "tasks"
            / "WorkIndexCompiler.py"
        )
        self.assertEqual(OoGranularityVerifier(PROJECTS_ROOT).verify_file(src), [])
        self.assertEqual(OrwStyleVerifier(PROJECTS_ROOT).verify_file(src), [])


if __name__ == "__main__":
    unittest.main()
