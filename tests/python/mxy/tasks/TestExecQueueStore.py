"""Unit tests for mxy.tasks.ExecQueueStore human-gated [EXEC] persistence."""

import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
if str(LIB_PYTHON) not in sys.path:
    sys.path.insert(0, str(LIB_PYTHON))

from mxy.tasks.ExecQueueStore import ExecQueueStore  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class TestExecQueueStore(unittest.TestCase):
    """Verify #N selector resolution, status transitions, and <= 78-col peek rows."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for proj in ("tasks", "chatx", "hcip"):
            (self.root / proj / "data").mkdir(parents=True, exist_ok=True)
        self.paths = WorkspacePaths(projects_root=self.root)
        self.store = ExecQueueStore(self.paths)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_enqueue_block_and_get_item(self) -> None:
        rec1 = self.store.enqueue_block(
            "# Check version\ncwd: tasks\npython3 --version",
            source_label="turn-3",
            chat_scope="/app/chat_a",
            tab_id=17,
        )
        rec2 = self.store.enqueue_block(
            {"cwd": "gemx", "command": "node --version", "comment": "Node check"},
            source_label="turn-4",
        )
        self.assertEqual(rec1["seq"], 1)
        self.assertEqual(rec1["selector"], "#1")
        self.assertEqual(rec1["status"], ExecQueueStore.STATUS_PENDING)
        self.assertEqual(rec2["selector"], "#2")

        self.assertEqual((self.store.get_item() or {})["selector"], "#1")
        self.assertEqual((self.store.get_item("#2") or {})["cwd"], "gemx")
        self.assertEqual((self.store.get_item(2) or {})["exec_id"], rec2["exec_id"])
        self.assertEqual(
            (self.store.get_item(rec1["exec_id"]) or {})["chat_scope"], "/app/chat_a"
        )

    def test_update_item_and_mark_skipped(self) -> None:
        self.store.enqueue_block("echo alpha")
        self.store.enqueue_block("echo beta")

        skipped = self.store.mark_skipped("#1", reason="Deferred by Wade Holst.")
        self.assertIsNotNone(skipped)
        self.assertEqual((skipped or {})["status"], ExecQueueStore.STATUS_SKIPPED)
        self.assertIsNone(self.store.mark_skipped("#1"))

        nxt = self.store.get_item("next")
        self.assertEqual((nxt or {})["selector"], "#2")

        running = self.store.update_item("#2", status="RUNNING", pid=4321, pgid=4321)
        self.assertEqual((running or {})["status"], ExecQueueStore.STATUS_RUNNING)
        self.assertEqual((running or {})["pid"], 4321)

        done = self.store.update_item(
            "#2",
            status="COMPLETED",
            exit_code=0,
            output_bytes=128,
            log_rel_path="tasks/data/.exec_logs/exec_0002.log",
        )
        self.assertEqual((done or {})["status"], ExecQueueStore.STATUS_COMPLETED)
        self.assertEqual((done or {})["exit_code"], 0)
        self.assertEqual(len(self.store.list_items(include_terminal=False)), 0)
        self.assertEqual(len(self.store.list_items(include_terminal=True)), 2)

    def test_peek_status_summary_and_list_lines(self) -> None:
        long_cmd = "python3 -c " + ("'x' " * 30)
        self.store.enqueue_block(f"cwd: tasks\n{long_cmd}")
        peek = self.store.peek_status_summary()
        self.assertEqual(peek["pending_count"], 1)
        self.assertEqual(peek["running_count"], 0)
        self.assertEqual(peek["next_pending"]["selector"], "#1")

        rows = self.store.format_list_lines(include_terminal=False, max_cols=78)
        self.assertEqual(len(rows), 1)
        self.assertLessEqual(len(rows[0]), 78)
        self.assertIn("#1", rows[0])

    def test_enqueue_many_rejects_bad_cwd(self) -> None:
        created = self.store.enqueue_many(["echo one", "cwd: chatx\necho two"])
        self.assertEqual(len(created), 2)
        with self.assertRaises(ValueError):
            self.store.enqueue_block("cwd: ../escape\nwhoami")

    def test_ensure_auth_token_and_verify_digest(self) -> None:
        tok1 = self.store.ensure_auth_token()
        tok_path = self.store.auth_token_path()
        self.assertEqual(tok_path, self.root / "tasks" / "data" / ".exec_auth_token")
        self.assertTrue(tok_path.is_file())
        self.assertEqual(len(tok1), 64)
        self.assertTrue(all(ch in "0123456789abcdef" for ch in tok1))
        self.assertEqual(stat.S_IMODE(tok_path.stat().st_mode), 0o600)

        os.chmod(tok_path, 0o644)
        tok2 = self.store.ensure_auth_token()
        self.assertEqual(tok2, tok1)
        self.assertEqual(stat.S_IMODE(tok_path.stat().st_mode), 0o600)

        self.assertTrue(self.store.verify_auth_token(tok1))
        self.assertTrue(self.store.verify_auth_token(f"  {tok1}\n"))
        self.assertFalse(self.store.verify_auth_token("0" * 64))
        self.assertFalse(self.store.verify_auth_token(""))
        self.assertFalse(self.store.verify_auth_token(None))

    def test_enqueue_block_persists_mode(self) -> None:
        r_stage = self.store.enqueue_block("echo stage")
        r_send = self.store.enqueue_block(
            {"cwd": "gemx", "command": "echo send", "mode": "send"}
        )
        self.assertEqual(r_stage["mode"], "stage")
        self.assertEqual(r_send["mode"], "send")
        peek = self.store.peek_status_summary()
        self.assertEqual(peek["pending_items"][0]["mode"], "stage")
        self.assertEqual(peek["pending_items"][1]["mode"], "send")
        with self.assertRaises(ValueError):
            self.store.enqueue_block("echo bad", mode="bogus")


if __name__ == "__main__":
    unittest.main()
