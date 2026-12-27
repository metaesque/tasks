"""Unit tests for mxy.tasks.SprintSteerQueue two-phase settlement and .dynamic.md drain."""

from __future__ import annotations

import argparse
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
for _lib in (PROJECT_ROOT / "lib" / "python", PROJECTS_ROOT / "core" / "lib" / "python"):
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy import tasks  # OoGranularityVerifier, OrwStyleVerifier, SprintStateLedger, SprintSteerQueue, WorkspacePaths  # noqa: E402


class TestSprintSteerQueue(unittest.TestCase):
    """Verifies per-sprint steer.jsonl persistence, atomic .dynamic.md drain, and CLI ops."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for sub in ("bin", "data", "docs", "lib", "tests"):
            (self.root / "tasks" / sub).mkdir(parents=True, exist_ok=True)
        self.paths = tasks.WorkspacePaths(projects_root=self.root, domain_project="tasks")
        self.paths.sprints_dir.mkdir(parents=True, exist_ok=True)
        self._now = 1765980000.0
        self.queue = tasks.SprintSteerQueue(self.paths, clock_fn=lambda: self._now)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_enqueue_persists(self) -> None:
        """Appends PENDING entries to gitignored steer.jsonl and rejects blank text."""
        rec = self.queue.enqueue("SP-1", "Prefer collaborator extraction", source="cli")
        self.assertEqual(rec["id"], "st_0001")
        self.assertEqual(rec["status"], tasks.SprintSteerQueue.STATUS_PENDING)
        self.assertTrue(self.queue.steerPath("SP-1").is_file())
        loaded = self.queue.loadEntries("SP-1")
        self.assertEqual(len(loaded), 1)
        self.assertEqual(loaded[0]["text"], "Prefer collaborator extraction")
        with self.assertRaises(ValueError):
            self.queue.enqueue("SP-1", "   ")
        with self.assertRaises(ValueError):
            self.queue.enqueue("../bad", "note")

    def test_drainDynamicFile_atomic(self) -> None:
        """Atomically renames, ingests, and unlinks <sprint_id>.dynamic.md without duplicates."""
        dyn = self.queue.dynamicPath("SP-2")
        dyn.write_text("Keep net line growth <= 0 on monoliths.\n", encoding="utf-8")
        entry = self.queue.drainDynamicFile("SP-2")
        self.assertIsNotNone(entry)
        assert entry is not None
        self.assertEqual(entry["source"], "dynamic_md")
        self.assertEqual(entry["status"], tasks.SprintSteerQueue.STATUS_PENDING)
        self.assertFalse(dyn.exists())
        leftover_tmps = list(self.paths.sprints_dir.glob("SP-2.dynamic.draining.*.tmp"))
        self.assertEqual(leftover_tmps, [])
        self.assertIsNone(self.queue.drainDynamicFile("SP-2"))

    def test_drainDynamicFile_empty(self) -> None:
        """Unlinks whitespace-only .dynamic.md without creating an empty steering entry."""
        dyn = self.queue.dynamicPath("SP-3")
        dyn.write_text("   \n\t\n", encoding="utf-8")
        self.assertIsNone(self.queue.drainDynamicFile("SP-3"))
        self.assertFalse(dyn.exists())
        self.assertEqual(self.queue.loadEntries("SP-3"), [])

    def test_stageForBatch_idempotent(self) -> None:
        """Stages PENDING notes on batch start and re-delivers identically on same-batch retry."""
        self.queue.dynamicPath("SP-4").write_text("Add regression test for flush.", encoding="utf-8")
        first = self.queue.stageForBatch("SP-4", "b1")
        self.assertTrue(first["drained_dynamic"])
        self.assertEqual(first["staged_count"], 1)
        self.assertEqual(first["pending_count"], 0)
        self.assertEqual(len(first["staged_entries"]), 1)

        retry = self.queue.stageForBatch("SP-4", "b1")
        self.assertFalse(retry["drained_dynamic"])
        self.assertEqual(retry["settled_count"], 0)
        self.assertEqual(retry["staged_count"], 1)
        self.assertEqual(retry["delivered_count"], 0)

    def test_stageForBatch_advances(self) -> None:
        """Settles prior batch STAGED entries to DELIVERED when preflight advances to next batch."""
        self.queue.enqueue("SP-5", "First batch guidance")
        self.queue.stageForBatch("SP-5", "b1")
        self._now += 60.0
        self.queue.enqueue("SP-5", "Second batch guidance")
        res = self.queue.stageForBatch("SP-5", "b2")
        self.assertEqual(res["settled_count"], 1)
        self.assertEqual(res["delivered_count"], 1)
        self.assertEqual(res["staged_count"], 1)
        self.assertEqual(res["staged_entries"][0]["text"], "Second batch guidance")

    def test_reconcileLedger_settles(self) -> None:
        """Transitions STAGED entries to DELIVERED when ledger marks their batch DONE."""
        self.queue.enqueue("SP-6", "Check headers")
        self.queue.stageForBatch("SP-6", "b2")
        ledger = {
            "sprint_id": "SP-6",
            "status": "RUNNING",
            "batches": [{"id": "b1", "status": "DONE"}, {"id": "b2", "status": "DONE"}],
        }
        settled = self.queue.reconcileLedger("SP-6", ledger=ledger)
        self.assertEqual(settled, 1)
        entries = self.queue.loadEntries("SP-6")
        self.assertEqual(entries[0]["status"], tasks.SprintSteerQueue.STATUS_DELIVERED)
        self.assertEqual(entries[0]["delivered_batch_id"], "b2")

    def test_clear_pending(self) -> None:
        """Clears PENDING/STAGED entries while preserving DELIVERED history unless --all."""
        self.queue.enqueue("SP-7", "Old done note")
        self.queue.stageForBatch("SP-7", "b1")
        self.queue.reconcileLedger("SP-7", completed_batch_ids=["b1"])
        self.queue.enqueue("SP-7", "New pending note")
        removed = self.queue.clear("SP-7", include_delivered=False)
        self.assertEqual(removed, 1)
        rem_entries = self.queue.loadEntries("SP-7")
        self.assertEqual(len(rem_entries), 1)
        self.assertEqual(rem_entries[0]["status"], tasks.SprintSteerQueue.STATUS_DELIVERED)
        self.assertEqual(self.queue.clear("SP-7", include_delivered=True), 1)
        self.assertEqual(self.queue.loadEntries("SP-7"), [])

    def test_getStatusSummary_drains(self) -> None:
        """Drains .dynamic.md and reports active previews and counts for /status polls."""
        self.queue.dynamicPath("SP-8").write_text("Watch 750L headroom closely.", encoding="utf-8")
        summary = self.queue.getStatusSummary("SP-8", drain_dynamic=True)
        self.assertTrue(summary["drained_dynamic"])
        self.assertEqual(summary["pending_count"], 1)
        self.assertEqual(summary["staged_count"], 0)
        self.assertEqual(len(summary["previews"]), 1)
        self.assertTrue("Watch 750L headroom" in summary["previews"][0])

    def test_formatPreflightBanner_clean(self) -> None:
        """Formats prominent backtick-free Markdown banner for active steering entries."""
        self.assertEqual(tasks.SprintSteerQueue.formatPreflightBanner([]), "")
        banner = tasks.SprintSteerQueue.formatPreflightBanner(
            [{"id": "st_0001", "source": "dynamic_md", "text": "Use `flush=True`.\nKeep small."}],
            sprint_id="SP-9",
            batch_id="b3",
        )
        self.assertTrue("OPERATOR MID-SPRINT STEERING INTERJECTIONS" in banner)
        self.assertTrue("sprint=SP-9, batch=b3" in banner)
        self.assertTrue("[st_0001 | dynamic_md]" in banner)
        self.assertTrue("`" not in banner)

    def test_executeCliSteer_add(self) -> None:
        """Queues note via registerCliParser and executeCliSteer add in JSON and text modes."""
        store = tasks.SprintStateLedger(self.paths)
        shared = argparse.ArgumentParser(add_help=False)
        parser = argparse.ArgumentParser(prog="chatx_sprint.py")
        sub = parser.add_subparsers(dest="command")
        tasks.SprintSteerQueue.registerCliParser(sub, shared)

        ns = parser.parse_args(["steer", "add", "SP-10", "Keep", "zero", "growth"])
        out, err = io.StringIO(), io.StringIO()
        rc = tasks.SprintSteerQueue.executeCliSteer(
            ns, store, lambda _s, sprint_id=None, **_k: sprint_id or "SP-10", True, out, err
        )
        self.assertEqual(rc, 0, err.getvalue())
        payload = json.loads(out.getvalue())
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["entry"]["text"], "Keep zero growth")

    def test_executeCliSteer_list(self) -> None:
        """Renders status/list summary and drains .dynamic.md through CLI helper."""
        store = tasks.SprintStateLedger(self.paths)
        self.queue.dynamicPath("SP-11").write_text("Drop note from editor.", encoding="utf-8")
        shared = argparse.ArgumentParser(add_help=False)
        parser = argparse.ArgumentParser(prog="chatx_sprint.py")
        sub = parser.add_subparsers(dest="command")
        tasks.SprintSteerQueue.registerCliParser(sub, shared)

        ns = parser.parse_args(["steer", "list", "SP-11"])
        out, err = io.StringIO(), io.StringIO()
        rc = tasks.SprintSteerQueue.executeCliSteer(
            ns, store, lambda _s, sprint_id=None, **_k: sprint_id, False, out, err
        )
        self.assertEqual(rc, 0, err.getvalue())
        txt = out.getvalue()
        self.assertTrue("[STEER] SP-11 pending=1" in txt)
        self.assertTrue("Drop note from editor." in txt)

    def test_executeCliSteer_clear(self) -> None:
        """Clears pending notes through executeCliSteer clear subcommand."""
        store = tasks.SprintStateLedger(self.paths)
        self.queue.enqueue("SP-12", "Temporary guidance")
        shared = argparse.ArgumentParser(add_help=False)
        parser = argparse.ArgumentParser(prog="chatx_sprint.py")
        sub = parser.add_subparsers(dest="command")
        tasks.SprintSteerQueue.registerCliParser(sub, shared)

        ns = parser.parse_args(["steer", "clear", "SP-12"])
        out, err = io.StringIO(), io.StringIO()
        rc = tasks.SprintSteerQueue.executeCliSteer(
            ns, store, lambda _s, sprint_id=None, **_k: sprint_id, False, out, err
        )
        self.assertEqual(rc, 0, err.getvalue())
        self.assertTrue("[STEER CLEARED] SP-12 count=1" in out.getvalue())

    def test_flow_ooGranularity(self) -> None:
        """Verifies SprintSteerQueue satisfies OoGranularityVerifier and OrwStyleVerifier."""
        src_path = PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "SprintSteerQueue.py"
        oo = tasks.OoGranularityVerifier(PROJECTS_ROOT)
        self.assertEqual(oo.verify_file(src_path), [])
        style = tasks.OrwStyleVerifier(PROJECTS_ROOT)
        self.assertEqual(style.verify_file(src_path), [])


if __name__ == "__main__":
    unittest.main()
