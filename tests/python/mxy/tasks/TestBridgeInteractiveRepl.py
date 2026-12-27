"""Unit tests for mxy.tasks.BridgeInteractiveRepl a..Z| multiplexing, :tabs, & :tab."""

import io
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import List

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB_PYTHON = PROJECTS_ROOT / "core" / "lib" / "python"
for _lib in (LIB_PYTHON, COMMON_LIB_PYTHON):
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy.tasks.BridgeComposerQueueService import BridgeComposerQueueService  # noqa: E402
from mxy.tasks.BridgeInteractiveRepl import BridgeInteractiveRepl  # noqa: E402
from mxy.tasks.BridgeRequestLogFormatter import BridgeRequestLogFormatter  # noqa: E402
from mxy.tasks.ExecQueueStore import ExecQueueStore  # noqa: E402
from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class TestBridgeInteractiveRepl(unittest.TestCase):
    """Verify :list, :show, :run, :send, :skip, :kill, :tabs, :tab, and !<cmd> in REPL."""

    def setUp(self) -> None:
        BridgeRequestLogFormatter.reset_state(start_seq=0, restore_stdout=True)
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for proj in ("tasks", "chatx", "hcip"):
            for req in WorkspacePaths.FORMAL_PROJECT_DIRS:
                (self.root / proj / req).mkdir(parents=True, exist_ok=True)
        self.paths = WorkspacePaths(projects_root=self.root)
        self.paths.ensure_dirs()
        self.out = io.StringIO()
        self.store = ExecQueueStore(self.paths)

    def tearDown(self) -> None:
        BridgeRequestLogFormatter.reset_state(start_seq=0, restore_stdout=True)
        self.tmp.cleanup()

    def test_handle_line_list_show_skip_run_send(self) -> None:
        self.store.enqueue_block("echo skip_one")
        self.store.enqueue_block("cwd: tasks\necho run_two")
        self.store.enqueue_block("echo send_three")

        repl = BridgeInteractiveRepl(self.paths, stdin=io.StringIO(""), stdout=self.out)
        self.assertTrue(repl.handle_line(":help")["ok"])
        self.assertTrue(repl.handle_line(":list")["ok"])
        self.assertTrue(repl.handle_line(":show #2")["ok"])

        sk = repl.handle_line(":skip #1 not needed")
        self.assertTrue(sk["ok"])
        self.assertEqual(sk["item"]["status"], "SKIPPED")

        r2 = repl.handle_line(":run #2", background_exec=False)
        self.assertTrue(r2["ok"])
        r3 = repl.handle_line(":send #3", background_exec=False)
        self.assertTrue(r3["ok"])

        comp_items = BridgeComposerQueueService(self.paths).list_items()
        self.assertEqual(len(comp_items), 2)
        self.assertFalse(comp_items[0]["should_send"])
        self.assertTrue(comp_items[1]["should_send"])

        rendered = self.out.getvalue()
        self.assertIn("[gemclaw-req #1 a START REPL :help]", rendered)
        self.assertIn("  a|   [gemclaw-repl]", rendered)
        self.assertIn("[gemclaw-req #5 e START REPL :run #2]", rendered)
        self.assertIn("  e| ", rendered)
        for ln in rendered.splitlines():
            if not ln.startswith("[gemclaw-req #"):
                self.assertLessEqual(len(ln), 78)

    def test_handle_line_tabs_and_tab_switch(self) -> None:
        osa_calls: List[List[str]] = []
        svc = BridgeComposerQueueService(self.paths, stdout=io.StringIO())
        svc.record_open_tabs(
            [
                {"tab_id": 11, "active": True, "chat_scope": "/app/one", "title": "First"},
                {"tab_id": 22, "active": False, "chat_scope": "/app/two", "title": "Second"},
            ],
            last_focused_tab_id=11,
        )
        repl = BridgeInteractiveRepl(
            self.paths,
            stdin=io.StringIO(""),
            stdout=self.out,
            osascript_runner=lambda argv: (osa_calls.append(list(argv)) or True),
        )
        tabs_res = repl.handle_line(":tabs")
        self.assertTrue(tabs_res["ok"])
        self.assertEqual(len(tabs_res["tabs"]), 2)

        silent = repl.handle_line(":tab #2")
        self.assertTrue(silent["ok"])
        self.assertEqual(silent["item"]["tab_id"], 22)
        self.assertFalse(silent["item"]["focus_browser"])
        self.assertEqual(len(osa_calls), 0)

        raised = repl.handle_line(":tab /app/one raise")
        self.assertTrue(raised["ok"])
        self.assertEqual(raised["item"]["tab_id"], 11)
        self.assertTrue(raised["item"]["focus_browser"])
        self.assertEqual(len(osa_calls), 1)

        missing = repl.handle_line(":tab")
        self.assertFalse(missing["ok"])
        bad = repl.handle_line(":tab #99")
        self.assertFalse(bad["ok"])

        for ln in self.out.getvalue().splitlines():
            if not ln.startswith("[gemclaw-req #"):
                self.assertLessEqual(len(ln), 78)

    def test_live_repl_bang_and_kill_async(self) -> None:
        self.store.enqueue_block(
            f"{sys.executable} -c \"import time; print('work', flush=True); time.sleep(1.2)\""
        )
        r_fd, w_fd = os.pipe()
        r_file = os.fdopen(r_fd, "r", encoding="utf-8")
        w_file = os.fdopen(w_fd, "w", encoding="utf-8")
        repl = BridgeInteractiveRepl(self.paths, stdin=r_file, stdout=self.out)
        try:
            repl.start()
            w_file.write("!echo repl_bang_ok\n")
            w_file.flush()
            w_file.write(":run #1\n")
            w_file.flush()

            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline:
                cur = self.store.get_item("#1")
                if cur and cur.get("status") == "RUNNING":
                    break
                time.sleep(0.02)

            w_file.write(":kill #1\n")
            w_file.flush()
            w_file.close()
            repl.stop(timeout_sec=3.0)
        finally:
            if not w_file.closed:
                w_file.close()
            r_file.close()

        all_items = self.store.list_items(include_terminal=True)
        statuses = {it["selector"]: it["status"] for it in all_items}
        self.assertEqual(statuses["#1"], "KILLED")
        rendered = self.out.getvalue()
        self.assertIn("repl_bang_ok", rendered)
        self.assertIn("  a| ", rendered)
        self.assertIn("  b| ", rendered)

    def test_satisfies_oo_granularity_bounds(self) -> None:
        verifier = OoGranularityVerifier(PROJECTS_ROOT)
        src_path = (
            PROJECT_ROOT
            / "lib"
            / "python"
            / "mxy"
/ "tasks"
            / "BridgeInteractiveRepl.py"
        )
        violations = verifier.inspect_python_file(
            "tasks/lib/python/mxy/tasks/BridgeInteractiveRepl.py",
            src_path.read_text(encoding="utf-8"),
        )
        self.assertEqual(violations, [])


if __name__ == "__main__":
    unittest.main()
