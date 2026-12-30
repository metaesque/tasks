"""Unit tests for QuarantineBatchLedger turn-scoped IDs and lifecycle state."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
if str(LIB_PYTHON) not in sys.path:
    sys.path.insert(0, str(LIB_PYTHON))

from mxy.tasks.QuarantineBatchLedger import QuarantineBatchLedger  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class TestQuarantineBatchLedger(unittest.TestCase):
    """Tests turn-scoped batch IDs, supersession, promotion, and lookups."""

    def setUp(self) -> None:
        """Create isolated temporary workspace directories."""
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        (self.root / "tasks" / "data").mkdir(parents=True, exist_ok=True)
        self.paths = WorkspacePaths(projects_root=self.root, domain_project="tasks")
        self.paths.ensure_dirs()

    def tearDown(self) -> None:
        """Clean up temporary test workspace."""
        self.tmp.cleanup()

    def _writeShard(
        self,
        scope_id: str,
        raw_text: str,
        staged_summary: list,
        *,
        chat_scope: str = "/app/abc123def456",
        session_id: str = "gemx:705989253",
        tab_id: int = 705989253,
        turn_index: int = 9,
        status: str = QuarantineBatchLedger.STATUS_PENDING,
    ) -> tuple:
        """Write a test quarantine shard manifest and return (q_dir, manifest)."""
        scoped = self.paths.with_scope(scope_id)
        q_dir = scoped.quarantine_dir
        q_dir.mkdir(parents=True, exist_ok=True)
        meta = QuarantineBatchLedger.buildManifestMeta(
            raw_text=raw_text,
            staged_summary=staged_summary,
            scope_id=scope_id,
            chat_scope=chat_scope,
            session_id=session_id,
            tab_id=tab_id,
            turn_index=turn_index,
            status=status,
        )
        manifest = {
            "schema_version": 1,
            "scope_id": scope_id,
            "files": [rel for rel, _ in staged_summary],
            "errors": [{"rel_path": rel} for rel, bad in staged_summary if bad],
            "updated_at": QuarantineBatchLedger.utcNowIso(),
            **meta,
        }
        (q_dir / "manifest.json").write_text(
            json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
        )
        return q_dir, manifest

    def test_mintBatchId(self) -> None:
        """Mints deterministic scope_t{turn}_{sha6} quarantine IDs."""
        cap_hash = QuarantineBatchLedger.computeCaptureHash("hello\r\nworld")
        qid = QuarantineBatchLedger.mintBatchId(
            scope_id="gemx_705989253",
            turn_index=9,
            raw_text="hello\nworld",
        )
        self.assertEqual(qid, f"gemx_705989253_t9_{cap_hash[:6]}")

    def test_mintBatchId_tab(self) -> None:
        """Mints gemx_{tab} prefix when explicit scope_id is omitted."""
        qid = QuarantineBatchLedger.mintBatchId(
            tab_id=705989253,
            turn_index=21,
            capture_hash="abcdef123456",
        )
        self.assertEqual(qid, "gemx_705989253_t21_abcdef")

    def test_mintBatchId_fallback(self) -> None:
        """Falls back to local_t0 prefix when scope and turn are absent."""
        qid = QuarantineBatchLedger.mintBatchId(
            raw_text="payload", turn_index=-3
        )
        self.assertTrue(qid.startswith("local_t0_"))
        self.assertEqual(len(qid.split("_")[-1]), 6)

    def test_extractChatId(self) -> None:
        """Extracts lowercase chat_id from /u/N/app URLs and bare IDs."""
        self.assertEqual(
            QuarantineBatchLedger.extractChatId(
                "https://gemini.google.com/u/1/app/AbC123DeF456?hl=en"
            ),
            "abc123def456",
        )
        self.assertEqual(
            QuarantineBatchLedger.extractChatId("feedface0123"),
            "feedface0123",
        )
        self.assertEqual(QuarantineBatchLedger.extractChatId("/app"), "")

    def test_buildManifestMeta(self) -> None:
        """Populates turn-scoped metadata separating clean staged vs broken files."""
        meta = QuarantineBatchLedger.buildManifestMeta(
            raw_text="[FILE:a.py]\nx=1\n[/FILE:a.py]\n",
            staged_summary=[("a.py", False), ("b.py", True)],
            scope_id="gemx_705989253",
            chat_scope="/app/chat999999",
            session_id="gemx:705989253",
            tab_id=705989253,
            turn_index=11,
        )
        self.assertEqual(meta["status"], QuarantineBatchLedger.STATUS_PENDING)
        self.assertEqual(meta["chat_id"], "chat999999")
        self.assertEqual(meta["turn_index"], 11)
        self.assertEqual(meta["staged_files"], ["a.py"])
        self.assertEqual(meta["broken_files"], ["b.py"])
        self.assertTrue(meta["quarantine_id"].startswith("gemx_705989253_t11_"))

    def test_supersedeActiveManifest(self) -> None:
        """Marks existing pending manifest superseded and archives history."""
        q_dir, m1 = self._writeShard(
            "gemx_705989253", "turn 9 raw", [("a.py", False)], turn_index=9
        )
        sup = QuarantineBatchLedger.supersedeActiveManifest(
            self.paths, q_dir, "gemx_705989253_t21_deadbe"
        )
        self.assertIsNotNone(sup)
        self.assertEqual(sup["status"], QuarantineBatchLedger.STATUS_SUPERSEDED)
        self.assertEqual(sup["superseded_by"], "gemx_705989253_t21_deadbe")
        hist = QuarantineBatchLedger.loadBatchRecord(
            self.paths, m1["quarantine_id"]
        )
        self.assertIsNotNone(hist)
        self.assertEqual(hist["status"], QuarantineBatchLedger.STATUS_SUPERSEDED)

    def test_markManifestPromoted(self) -> None:
        """Marks active manifest status=promoted with promoted_files list."""
        q_dir, m1 = self._writeShard(
            "gemx_705989253", "turn 9 raw", [("a.py", False), ("b.py", False)]
        )
        prom = QuarantineBatchLedger.markManifestPromoted(
            self.paths, q_dir, promoted_files=["b.py", "a.py"]
        )
        self.assertIsNotNone(prom)
        self.assertEqual(prom["status"], QuarantineBatchLedger.STATUS_PROMOTED)
        self.assertEqual(prom["promoted_files"], ["a.py", "b.py"])
        self.assertTrue(bool(prom.get("promoted_at")))
        hist = QuarantineBatchLedger.loadBatchRecord(
            self.paths, m1["quarantine_id"]
        )
        self.assertEqual(hist["status"], QuarantineBatchLedger.STATUS_PROMOTED)

    def test_findPendingBatch_scope(self) -> None:
        """Finds active pending quarantine batch matching tab/scope provenance."""
        _, m1 = self._writeShard(
            "gemx_705989253",
            "turn 9 capture",
            [("a.py", False), ("bad.py", True)],
            turn_index=9,
        )
        found = QuarantineBatchLedger.findPendingBatch(
            self.paths, scope_id="gemx_705989253", chat_scope="/app/abc123def456"
        )
        self.assertIsNotNone(found)
        self.assertEqual(found["quarantine_id"], m1["quarantine_id"])
        self.assertEqual(found["staged_files"], ["a.py"])
        self.assertEqual(found["broken_files"], ["bad.py"])

    def test_findPendingBatch_chat(self) -> None:
        """Prevents cross-chat leakage when another chat_id queries same tab."""
        self._writeShard(
            "gemx_705989253",
            "chat A capture",
            [("a.py", False)],
            chat_scope="/app/chataaaaaa",
        )
        other = QuarantineBatchLedger.findPendingBatch(
            self.paths,
            scope_id="gemx_705989253",
            chat_scope="/app/chatbbbbbb",
        )
        self.assertIsNone(other)

    def test_findPendingBatch_promoted(self) -> None:
        """Excludes promoted manifests from pending batch discovery."""
        q_dir, _ = self._writeShard(
            "gemx_705989253", "turn 9 raw", [("a.py", False)], turn_index=9
        )
        QuarantineBatchLedger.markManifestPromoted(self.paths, q_dir, ["a.py"])
        found = QuarantineBatchLedger.findPendingBatch(
            self.paths, scope_id="gemx_705989253"
        )
        self.assertIsNone(found)

    def test_validateMergeTarget_stale(self) -> None:
        """Rejects explicit merge against promoted or superseded quarantine_id."""
        q_dir, m1 = self._writeShard(
            "gemx_705989253", "turn 9 raw", [("a.py", False)], turn_index=9
        )
        rec_ok, err_ok = QuarantineBatchLedger.validateMergeTarget(
            self.paths, quarantine_id=m1["quarantine_id"]
        )
        self.assertIsNone(err_ok)
        self.assertEqual(rec_ok["quarantine_id"], m1["quarantine_id"])

        QuarantineBatchLedger.markManifestPromoted(self.paths, q_dir, ["a.py"])
        rec_stale, err_stale = QuarantineBatchLedger.validateMergeTarget(
            self.paths, quarantine_id=m1["quarantine_id"]
        )
        self.assertIsNotNone(rec_stale)
        self.assertTrue("already promoted" in (err_stale or ""))

    def test_flow_turnLifecycle(self) -> None:
        """Verifies Turn 9 -> supersede -> Turn 21 -> promote lifecycle end-to-end."""
        q_dir, m9 = self._writeShard(
            "gemx_705989253",
            "turn 9 capture",
            [("turn9.py", False)],
            turn_index=9,
        )
        qid21 = QuarantineBatchLedger.mintBatchId(
            scope_id="gemx_705989253", turn_index=21, raw_text="turn 21 capture"
        )
        self.assertNotEqual(m9["quarantine_id"], qid21)
        QuarantineBatchLedger.supersedeActiveManifest(self.paths, q_dir, qid21)
        self._writeShard(
            "gemx_705989253",
            "turn 21 capture",
            [("turn21.py", False)],
            turn_index=21,
        )
        active = QuarantineBatchLedger.findPendingBatch(
            self.paths, scope_id="gemx_705989253"
        )
        self.assertEqual(active["quarantine_id"], qid21)
        self.assertEqual(active["staged_files"], ["turn21.py"])

        _, stale_err = QuarantineBatchLedger.validateMergeTarget(
            self.paths, quarantine_id=m9["quarantine_id"]
        )
        self.assertTrue("already superseded" in (stale_err or ""))

        QuarantineBatchLedger.markManifestPromoted(
            self.paths, q_dir, promoted_files=["turn21.py"]
        )
        self.assertIsNone(
            QuarantineBatchLedger.findPendingBatch(
                self.paths, scope_id="gemx_705989253"
            )
        )
