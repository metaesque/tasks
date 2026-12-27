"""Unit tests for mxy.tasks.BridgeTestStatusStore sharded reads, seq stamps, & acks."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, Optional

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB_PYTHON = PROJECTS_ROOT / "core" / "lib" / "python"
for _lib in (LIB_PYTHON, COMMON_LIB_PYTHON):
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy import tasks  # BridgeTestStatusStore, FileAttributionLedger, WorkspacePaths  # noqa: E402


class TestBridgeTestStatusStore(unittest.TestCase):
    """Single-SUT tests for BridgeTestStatusStore sharded status, stamps, & acks."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for sub in tasks.WorkspacePaths.FORMAL_PROJECT_DIRS:
            (self.root / "alpha" / sub).mkdir(parents=True, exist_ok=True)
            (self.root / "tasks" / sub).mkdir(parents=True, exist_ok=True)
        self.paths = tasks.WorkspacePaths(projects_root=self.root)
        self.paths.ensure_dirs()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _write_shard(
        self,
        scope_id: Optional[str],
        meta: Dict[str, Any],
        output_text: str = "OK\n",
    ) -> Any:
        scoped = self.paths.with_scope(scope_id)
        scoped.scoped_test_runs_dir().mkdir(parents=True, exist_ok=True)
        scoped.last_test_output_path.write_text(output_text, encoding="utf-8")
        scoped.last_test_run_path.write_text(json.dumps(meta), encoding="utf-8")
        return scoped

    def test_ensure_test_seq_stamps(self) -> None:
        """Allocates monotonic test_run_id and syncs ingest_seq onto payload and meta."""
        attr = tasks.FileAttributionLedger(self.paths)
        self.assertEqual(attr.next_ingest_seq(), 1)
        payload: Dict[str, Any] = {"ok": True, "meta": {}}
        tid, iseq = tasks.BridgeTestStatusStore.ensureTestSeqStamps(
            self.paths, payload, allocate_if_missing=True
        )
        self.assertEqual((tid, iseq), (1, 1))
        self.assertEqual(payload["test_run_id"], 1)
        self.assertEqual(payload["meta"]["ingest_seq"], 1)

    def test_extract_traceback_slices(self) -> None:
        """Skips extraction on passing logs and delegates custom bridge_cls hooks."""
        empty = tasks.BridgeTestStatusStore.extractTracebackSlices(
            self.paths, True, "AssertionError: boom"
        )
        self.assertEqual(empty, [])

        class _HookBridge:
            @staticmethod
            def _extract_traceback_slices(_p: Any, _ok: bool, raw: str, **_kw: Any) -> Any:
                return [{"symbol": "Hook.sym", "raw_len": len(raw)}]

        slices = tasks.BridgeTestStatusStore.extractTracebackSlices(
            self.paths, False, "FAIL: err", bridge_cls=_HookBridge
        )
        self.assertEqual(slices[0]["symbol"], "Hook.sym")

    def test_find_matching_test_shard(self) -> None:
        """Selects newest .test_runs shard matching session_id or tab_id."""
        self._write_shard(
            "app_old",
            {"ok": True, "mtime": 100.0, "origin_session_id": "gemx:55", "origin_tab_id": 55},
        )
        self._write_shard(
            "app_new",
            {"ok": True, "mtime": 200.0, "origin_session_id": "gemx:55", "origin_tab_id": 55},
        )
        hit = tasks.BridgeTestStatusStore.findMatchingTestShard(self.paths, "gemx:55", "55")
        self.assertIsNotNone(hit)
        self.assertEqual(hit.scope_id, "app_new")

    def test_resolve_isolated_test_paths(self) -> None:
        """Resolves explicit CLI tokens to unscoped root and chats to isolated shards."""
        cli_p, cli_iso, _, _ = tasks.BridgeTestStatusStore.resolveIsolatedTestPaths(
            self.paths, None, "cli:local", None
        )
        self.assertFalse(cli_iso)
        self.assertIsNone(cli_p.scope_id)

        chat_p, chat_iso, eff_chat, _ = tasks.BridgeTestStatusStore.resolveIsolatedTestPaths(
            self.paths, "/app/chat_9", "gemx:9", 9
        )
        self.assertTrue(chat_iso)
        self.assertEqual(eff_chat, "/app/chat_9")
        self.assertEqual(chat_p.scope_id, "app_chat_9")

    def test_read_last_test_status(self) -> None:
        """Reads sharded status with output and omits traceback extraction when passing."""
        self._write_shard(
            "app_chat_1",
            {"ok": True, "mtime": 50.0, "test_run_id": 4, "ingest_seq": 2, "origin_chat_scope": "/app/chat_1"},
            output_text="Ran 2 tests\nOK\n",
        )
        res = tasks.BridgeTestStatusStore.readLastTestStatus(
            self.paths, include_output=True, chat_scope="/app/chat_1"
        )
        self.assertTrue(res["exists"])
        self.assertEqual(res["test_run_id"], 4)
        self.assertEqual(res["ingest_seq"], 2)
        self.assertIn("Ran 2 tests", res["output"])

    def test_read_last_test_status_isolated(self) -> None:
        """Never falls back to global root logs for an isolated chat scope."""
        self._write_shard(None, {"ok": True, "mtime": 99.0}, output_text="GLOBAL\n")
        res = tasks.BridgeTestStatusStore.readLastTestStatus(
            self.paths, include_output=True, chat_scope="/app/other_chat"
        )
        self.assertFalse(res["exists"])
        self.assertIsNone(res["meta"])
        self.assertEqual(res["output"], "")

    def test_execute_ack_test_run(self) -> None:
        """Marks matching sharded run acknowledged and persists acknowledged_by."""
        scoped = self._write_shard(
            "app_ack_1",
            {"ok": True, "mtime": 123.0, "test_run_id": 7, "ingest_seq": 3, "origin_chat_scope": "/app/ack_1"},
        )
        code, body = tasks.BridgeTestStatusStore.executeAckTestRun(
            self.paths, mtime=123.0, session_id="gemx:12", tab_id=12, chat_scope="/app/ack_1", test_run_id=7
        )
        self.assertEqual(code, 200)
        self.assertTrue(body["updated"])
        saved = json.loads(scoped.last_test_run_path.read_text(encoding="utf-8"))
        self.assertTrue(saved["acknowledged"])
        self.assertEqual(saved["acknowledged_by"], "gemx:12")

    def test_execute_ack_test_run_mismatch(self) -> None:
        """Declines acknowledgement when test_run_id or mtime does not match."""
        self._write_shard(
            "app_ack_2",
            {"ok": True, "mtime": 500.0, "test_run_id": 8, "ingest_seq": 1, "origin_chat_scope": "/app/ack_2"},
        )
        code, body = tasks.BridgeTestStatusStore.executeAckTestRun(
            self.paths, chat_scope="/app/ack_2", test_run_id=999
        )
        self.assertEqual(code, 200)
        self.assertFalse(body["updated"])


if __name__ == "__main__":
    unittest.main()
