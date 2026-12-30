"""Unit tests for IngestReceiptAuditor 4-bucket receipts, logs, and guards."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import List

PROJECT_ROOT = Path(__file__).resolve().parents[4]
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
if str(LIB_PYTHON) not in sys.path:
    sys.path.insert(0, str(LIB_PYTHON))

from mxy.tasks.IngestReceiptAuditor import IngestReceiptAuditor  # noqa: E402
from mxy.tasks.QuarantineBatchLedger import QuarantineBatchLedger  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class TestIngestReceiptAuditor(unittest.TestCase):
    """Tests 4-bucket receipts, INGEST_* audit logs, and pending guards."""

    def setUp(self) -> None:
        """Create an isolated temporary workspace root."""
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for rel in ("tasks/data", "alpha/lib", "qs/data/memory", "hcip/data/tasks"):
            (self.root / rel).mkdir(parents=True, exist_ok=True)
        self.paths = WorkspacePaths(projects_root=self.root, domain_project="hcip")
        self.paths.ensure_dirs()

    def tearDown(self) -> None:
        """Clean up temporary test workspace."""
        self.tmp.cleanup()

    def _seedPendingShard(
        self, scope_id: str, staged_files: List[str], turn_index: int = 9
    ) -> dict:
        """Create a pending quarantine shard manifest on disk."""
        scoped = self.paths.with_scope(scope_id)
        q_dir = scoped.quarantine_dir
        q_dir.mkdir(parents=True, exist_ok=True)
        staged_summary = [(rel, False) for rel in staged_files]
        meta = QuarantineBatchLedger.buildManifestMeta(
            raw_text="raw-capture",
            staged_summary=staged_summary,
            scope_id=scope_id,
            chat_scope="/app/chat705989",
            session_id="gemx:705989253",
            tab_id=705989253,
            turn_index=turn_index,
        )
        manifest = {
            "schema_version": 1,
            "scope_id": scope_id,
            "files": list(staged_files),
            "errors": [{"channel": "MEM", "message": "bad category"}],
            "updated_at": QuarantineBatchLedger.utcNowIso(),
            **meta,
        }
        (q_dir / "manifest.json").write_text(
            json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
        )
        return manifest

    def test_parseMergeOptions(self) -> None:
        """Distinguishes true, false, and omitted merge_quarantine plus ID."""
        self.assertEqual(IngestReceiptAuditor.parseMergeOptions({}), (None, None))
        self.assertEqual(
            IngestReceiptAuditor.parseMergeOptions(
                {"merge_quarantine": True, "quarantine_id": "gemx_1_t9_abcdef"}
            ),
            (True, "gemx_1_t9_abcdef"),
        )
        self.assertEqual(
            IngestReceiptAuditor.parseMergeOptions({"merge_quarantine": False}),
            (False, None),
        )
        self.assertEqual(
            IngestReceiptAuditor.parseMergeOptions(
                {"mergeQuarantine": "false", "quarantineId": "gemx_1_t21_123456"}
            ),
            (False, "gemx_1_t21_123456"),
        )

    def test_evaluatePendingGuard_warn(self) -> None:
        """Emits explicit pending_quarantine warning when merge_quarantine omitted."""
        m = self._seedPendingShard("gemx_705989253", ["alpha/lib/a.py", "alpha/lib/b.py"])
        res = IngestReceiptAuditor.evaluatePendingGuard(
            self.paths,
            merge_quarantine=None,
            scope_id="gemx_705989253",
            chat_scope="/app/chat705989",
        )
        self.assertEqual(res["mode"], "warn_pending")
        self.assertFalse(res["should_merge"])
        self.assertEqual(res["pending_quarantine"]["quarantine_id"], m["quarantine_id"])
        self.assertTrue("2 staged file(s)" in (res["warning"] or ""))

    def test_evaluatePendingGuard_delta(self) -> None:
        """Allows explicit merge_quarantine=false without warning text."""
        m = self._seedPendingShard("gemx_705989253", ["alpha/lib/a.py"])
        res = IngestReceiptAuditor.evaluatePendingGuard(
            self.paths,
            merge_quarantine=False,
            scope_id="gemx_705989253",
            chat_scope="/app/chat705989",
        )
        self.assertEqual(res["mode"], "delta_only")
        self.assertFalse(res["should_merge"])
        self.assertIsNone(res["warning"])
        self.assertEqual(res["pending_quarantine"]["quarantine_id"], m["quarantine_id"])

    def test_evaluatePendingGuard_merge(self) -> None:
        """Binds pending quarantine_id on merge=true and rejects stale IDs."""
        m = self._seedPendingShard("gemx_705989253", ["alpha/lib/a.py"])
        ok_res = IngestReceiptAuditor.evaluatePendingGuard(
            self.paths,
            merge_quarantine=True,
            quarantine_id=m["quarantine_id"],
            scope_id="gemx_705989253",
        )
        self.assertEqual(ok_res["mode"], "merge")
        self.assertTrue(ok_res["should_merge"])
        self.assertEqual(ok_res["quarantine_id"], m["quarantine_id"])

        q_dir = self.paths.with_scope("gemx_705989253").quarantine_dir
        QuarantineBatchLedger.markManifestPromoted(self.paths, q_dir, ["alpha/lib/a.py"])
        stale_res = IngestReceiptAuditor.evaluatePendingGuard(
            self.paths,
            merge_quarantine=True,
            quarantine_id=m["quarantine_id"],
            scope_id="gemx_705989253",
        )
        self.assertEqual(stale_res["mode"], "reject_stale")
        self.assertEqual(stale_res["status_code"], 409)
        self.assertTrue("already promoted" in (stale_res["error"] or ""))

    def test_buildReceipts_reproA(self) -> None:
        """Accounts 6 quarantine-promoted files + 1 MEM delta as 7 total mutations."""
        staged = [f"alpha/lib/f{i}.py" for i in range(1, 7)]
        mem_rel = "qs/data/memory/memories.jsonl"
        pre = IngestReceiptAuditor.snapshotPreState(self.paths)
        for rel in staged:
            (self.root / rel).write_text("X = 1\nY = 2\n", encoding="utf-8")
        (self.root / mem_rel).write_text('{"slug":"k1"}\n', encoding="utf-8")

        receipts = IngestReceiptAuditor.buildReceipts(
            self.paths,
            pre_state=pre,
            counts={"FILE": 6, "MEM": 1},
            written_rels=staged + [mem_rel, "qs/data/memory/MEMORY.md"],
            raw_text='[MEM]\n{"slug":"k1"}\n[/MEM]\n',
            promoted_from_quarantine=True,
            quarantine_id="gemx_705989253_t9_abcdef",
        )
        self.assertEqual(receipts["direct_files_written"], [])
        self.assertEqual(receipts["quarantine_files_promoted"], staged)
        self.assertEqual(receipts["source_quarantine_id"], "gemx_705989253_t9_abcdef")
        self.assertEqual(receipts["structured_records_applied"]["total"], 1)
        self.assertEqual(receipts["structured_records_applied"]["counts"], {"MEM": 1})
        self.assertEqual(receipts["noop_identical_files"], [])
        self.assertEqual(receipts["total_mutations"], 7)
        ops = [r["op"] for r in receipts["op_receipts"]]
        self.assertEqual(ops.count("OVERLAY_PROMOTE"), 6)
        self.assertEqual(ops.count("MEM"), 1)

    def test_buildReceipts_noop(self) -> None:
        """Classifies SHA-identical file writes into noop_identical_files."""
        rel = "alpha/lib/same.py"
        abs_p = self.root / rel
        abs_p.write_text("CONST = 7\n", encoding="utf-8")
        blocks = {"FILE": [(rel, abs_p, "CONST = 7\n")]}
        pre = IngestReceiptAuditor.snapshotPreState(self.paths, blocks)
        receipts = IngestReceiptAuditor.buildReceipts(
            self.paths,
            pre_state=pre,
            counts={"FILE": 1},
            written_rels=[rel],
            direct_blocks=blocks,
        )
        self.assertEqual(receipts["direct_files_written"], [])
        self.assertEqual(receipts["noop_identical_files"], [rel])
        self.assertEqual(receipts["total_mutations"], 0)
        self.assertEqual(receipts["op_receipts"][0]["op"], "NOOP")

    def test_attachReceiptsAndAudit(self) -> None:
        """Emits INGEST_START, INGEST_OP, INGEST_COMMIT, and INGEST_QUARANTINE."""
        logs: List[str] = []
        rel = "alpha/lib/patched.py"
        abs_p = self.root / rel
        abs_p.write_text("A = 1\n", encoding="utf-8")
        blocks = {"PATCH": [(rel, abs_p, "@@ replace A")]}
        pre = IngestReceiptAuditor.snapshotPreState(self.paths, blocks)
        abs_p.write_text("A = 1\nB = 2\nC = 3\n", encoding="utf-8")

        IngestReceiptAuditor.emitStartLog(
            request_id="req-9",
            chat_scope="/app/chat705989",
            turn=11,
            merge_quarantine=True,
            quarantine_id="gemx_705989253_t9_abcdef",
            emit_fn=logs.append,
        )
        payload = IngestReceiptAuditor.attachReceiptsAndAudit(
            self.paths,
            {"ok": True},
            request_id="req-9",
            pre_state=pre,
            counts={"PATCH": 1},
            written_rels=[rel],
            direct_blocks=blocks,
            quarantine_id="gemx_705989253_t9_abcdef",
            emit_fn=logs.append,
        )
        self.assertEqual(payload["total_mutations"], 1)
        self.assertEqual(payload["direct_files_written"], [rel])
        joined = "\n".join(logs)
        self.assertTrue("INGEST_START request_id=req-9 chat_id=chat705989 turn=11" in joined)
        self.assertTrue(
            f"INGEST_OP op=PATCH rel_path={rel}" in joined and "line_delta=+2" in joined
        )
        self.assertTrue("INGEST_COMMIT request_id=req-9 total_mutations=1 direct=1" in joined)

        q_logs: List[str] = []
        q_resp = IngestReceiptAuditor.enrichQuarantineResponse(
            {"ok": False, "quarantine": {}},
            {
                "quarantine_id": "gemx_705989253_t9_abcdef",
                "staged_files": [rel],
                "error_count": 1,
                "turn_index": 9,
            },
            request_id="req-8",
            chat_scope="/app/chat705989",
            emit_fn=q_logs.append,
        )
        self.assertEqual(q_resp["quarantine_id"], "gemx_705989253_t9_abcdef")
        self.assertEqual(q_resp["staged_files"], [rel])
        self.assertTrue("INGEST_QUARANTINE request_id=req-8" in q_logs[0])
