"""Unit tests for mxy.tasks.WorkCardReconciler."""

from datetime import datetime, timezone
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

from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.OrwStyleVerifier import OrwStyleVerifier  # noqa: E402
from mxy.tasks.WorkCardCodec import WorkCardCodec  # noqa: E402
from mxy.tasks.WorkCardReconciler import WorkCardReconciler  # noqa: E402


class TestWorkCardReconciler(unittest.TestCase):
    """Verifies completed-card matching, alias parity, and archival moves."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.work_dir = self.root / "config" / "local" / "work"
        self.sprints_dir = self.root / "tasks" / "data" / "sprints"
        self.completed_doc = self.root / "config" / "local" / "WORK_COMPLETED.md"
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.sprints_dir.mkdir(parents=True, exist_ok=True)
        fixed_now = datetime(2026, 12, 31, 12, 0, 0, tzinfo=timezone.utc)
        self.reconciler = WorkCardReconciler(
            projects_root=self.root,
            work_dir=self.work_dir,
            sprints_dir=self.sprints_dir,
            completed_doc=self.completed_doc,
            clock_fn=lambda: fixed_now,
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _writeActiveCard(
        self,
        rel_path: str,
        body: str,
        meta: dict | None = None,
    ) -> Path:
        dest = self.work_dir / rel_path
        dest.parent.mkdir(parents=True, exist_ok=True)
        if meta is None:
            dest.write_text(body, encoding="utf-8")
        else:
            dest.write_text(
                WorkCardCodec.renderCard(meta, body), encoding="utf-8"
            )
        return dest

    def test_collectLedgerEvidence(self) -> None:
        """Index COMPLETED and SUPERSEDED sprint ledgers with canonical keys."""
        (self.sprints_dir / "MXY-LOCAL-VAULT.json").write_text(
            json.dumps(
                {
                    "sprint_id": "MXY-LOCAL-VAULT",
                    "status": "COMPLETED",
                    "completed_at": "2026-11-18T10:00:00Z",
                }
            ),
            encoding="utf-8",
        )
        (self.sprints_dir / "OLD-RUN.json").write_text(
            json.dumps(
                {
                    "sprint_id": "OLD-RUN",
                    "status": "SUPERSEDED",
                    "updated_at": "2026-10-05T08:00:00Z",
                }
            ),
            encoding="utf-8",
        )
        (self.sprints_dir / "ACTIVE-RUN.json").write_text(
            json.dumps({"sprint_id": "ACTIVE-RUN", "status": "RUNNING"}),
            encoding="utf-8",
        )
        ev = self.reconciler.collectLedgerEvidence()
        self.assertTrue("METAXY-LOCAL-VAULT" in ev)
        self.assertEqual(ev["METAXY-LOCAL-VAULT"]["month"], "2026-11")
        self.assertEqual(ev["METAXY-LOCAL-VAULT"]["status"], "completed")
        self.assertEqual(ev["OLD-RUN"]["status"], "superseded")
        self.assertEqual(ev["OLD-RUN"]["month"], "2026-10")
        self.assertFalse("ACTIVE-RUN" in ev)

    def test_parseCompletedDoc(self) -> None:
        """Parse WORK_COMPLETED.md headings, checkboxes, and table rows."""
        doc = (
            "# Completed Work\n\n"
            "## 2026-11 Archive\n\n"
            "### Sprint DOC-HEAD-1: Shipped\n"
            "- Completed: 2026-11-22\n\n"
            "- [x] **CHK-2** Superseded by CHK-3\n\n"
            "| ID | Date | Notes |\n"
            "| --- | --- | --- |\n"
            "| MXY-TABLE-3 | 2026-10-14 | Done |\n\n"
            "```markdown\n"
            "### Sprint FAKE-FENCE-9: Ignored\n"
            "```\n"
        )
        ev = WorkCardReconciler.parseCompletedDoc(doc, fallback_month="2026-12")
        self.assertEqual(ev["DOC-HEAD-1"]["month"], "2026-11")
        self.assertEqual(ev["DOC-HEAD-1"]["status"], "completed")
        self.assertEqual(ev["CHK-2"]["status"], "superseded")
        self.assertEqual(ev["METAXY-TABLE-3"]["month"], "2026-10")
        self.assertFalse("FAKE-FENCE-9" in ev)

    def test_reconcile_dryRun(self) -> None:
        """Preview matched moves without mutating active/ or completed/."""
        card_p = self._writeActiveCard(
            "active/core/METAXY-LOCAL-VAULT.md",
            "### Sprint METAXY-LOCAL-VAULT: Local Vault\nVerbatim prose.\n",
        )
        (self.sprints_dir / "MXY-LOCAL-VAULT.json").write_text(
            json.dumps(
                {
                    "sprint_id": "MXY-LOCAL-VAULT",
                    "status": "COMPLETED",
                    "completed_at": "2026-12-20T00:00:00Z",
                }
            ),
            encoding="utf-8",
        )
        res = self.reconciler.reconcile(mode="dry-run")
        self.assertTrue(res["ok"])
        self.assertEqual(res["matched_count"], 1)
        self.assertEqual(res["moved_count"], 0)
        self.assertEqual(
            res["moves"][0]["dest_rel"],
            "completed/2026-12/METAXY-LOCAL-VAULT.md",
        )
        self.assertTrue(card_p.is_file())
        self.assertFalse((self.work_dir / "completed").exists())

    def test_reconcile_commit(self) -> None:
        """Move ledger, doc, status, and explicit cards into completed/YYYY-MM/."""
        vault_body = (
            "### Sprint METAXY-LOCAL-VAULT: Vault Carve-Out\n"
            "- Goal: Split local overlay safely\n"
            "Keep every byte verbatim.\n"
        )
        p_vault = self._writeActiveCard(
            "active/core/METAXY-LOCAL-VAULT.md", vault_body
        )
        p_doc = self._writeActiveCard(
            "active/tasks/DOC-DONE-1.md",
            "### Work Item DOC-DONE-1: Doc Shipped\nBody 2.\n",
            meta={"id": "DOC-DONE-1", "title": "Doc Shipped", "target_projects": ["tasks"]},
        )
        p_exp = self._writeActiveCard(
            "active/qs/EXP-3.md",
            "### Sprint EXP-3: Explicit Complete\nBody 3.\n",
            meta={"id": "EXP-3", "title": "Explicit Complete", "target_projects": ["qs"]},
        )
        p_keep = self._writeActiveCard(
            "active/mail/KEEP-OPEN.md",
            "### Sprint KEEP-OPEN: Still Open\nBody 4.\n",
            meta={"id": "KEEP-OPEN", "title": "Still Open", "target_projects": ["mail"]},
        )
        (self.sprints_dir / "MXY-LOCAL-VAULT.json").write_text(
            json.dumps(
                {
                    "sprint_id": "MXY-LOCAL-VAULT",
                    "status": "COMPLETED",
                    "completed_at": "2026-11-30T15:00:00Z",
                }
            ),
            encoding="utf-8",
        )
        self.completed_doc.write_text(
            "## 2026-12\n- [x] **DOC-DONE-1** Completed 2026-12-09\n",
            encoding="utf-8",
        )

        res = self.reconciler.reconcile(
            mode="commit", complete_ids=["EXP-3", "MISSING-99"]
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["moved_count"], 3)
        self.assertEqual(res["unmatched_explicit"], ["MISSING-99"])
        self.assertFalse(p_vault.exists())
        self.assertFalse(p_doc.exists())
        self.assertFalse(p_exp.exists())
        self.assertTrue(p_keep.is_file())

        archived_vault = (
            self.work_dir / "completed" / "2026-11" / "METAXY-LOCAL-VAULT.md"
        )
        self.assertTrue(archived_vault.is_file())
        meta, body = WorkCardCodec.parseCard(
            archived_vault.read_text(encoding="utf-8")
        )
        self.assertEqual(meta["id"], "METAXY-LOCAL-VAULT")
        self.assertEqual(meta["status"], "completed")
        self.assertEqual(meta["target_projects"], ["core"])
        self.assertEqual(body, vault_body)

    def test_flow_ooStyleHygiene(self) -> None:
        """Verify WorkCardReconciler passes OO and OrwStyle verifiers."""
        src = (
            PROJECT_ROOT
            / "lib"
            / "python"
            / "mxy"
            / "tasks"
            / "WorkCardReconciler.py"
        )
        self.assertEqual(OoGranularityVerifier(PROJECTS_ROOT).verify_file(src), [])
        self.assertEqual(OrwStyleVerifier(PROJECTS_ROOT).verify_file(src), [])


if __name__ == "__main__":
    unittest.main()
