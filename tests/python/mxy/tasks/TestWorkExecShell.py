"""Unit tests for mxy.tasks.WorkExecShell interactive /exec-queue REPL."""

from __future__ import annotations

import argparse
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List, Mapping, Tuple

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
for _rel in ("tasks/lib/python", "core/lib/python"):
    _p = str(PROJECTS_ROOT / _rel)
    if _p not in sys.path:
        sys.path.insert(0, _p)

from mxy.tasks.ExecQueueStore import ExecQueueStore  # noqa: E402
from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.OrwStyleVerifier import OrwStyleVerifier  # noqa: E402
from mxy.tasks.WorkExecShell import WorkExecShell  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class TestWorkExecShell(unittest.TestCase):
    """Verify shell/sh parser, bridge auth headers, local runner, and REPL."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
            (self.root / "tasks" / sub).mkdir(parents=True, exist_ok=True)
        self.paths = WorkspacePaths(projects_root=self.root)
        self.paths.ensure_dirs()
        self.store = ExecQueueStore(self.paths)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_registerParser(self) -> None:
        """Register both shell and sh alias with bridge, local, once, and json."""
        root_p = argparse.ArgumentParser(prog="mxy work")
        sub = root_p.add_subparsers(dest="subcommand", required=True)
        WorkExecShell.registerParser(sub)

        sh_args = root_p.parse_args(
            ["sh", "--bridge-url", "http://127.0.0.1:9999", "--once", "--all", "--json"]
        )
        self.assertEqual(sh_args.subcommand, "sh")
        self.assertEqual(sh_args.bridge_url, "http://127.0.0.1:9999")
        self.assertTrue(sh_args.once)
        self.assertTrue(sh_args.include_terminal)
        self.assertTrue(sh_args.json)

        full_args = root_p.parse_args(["shell", "--local"])
        self.assertEqual(full_args.subcommand, "shell")
        self.assertTrue(full_args.local)

    def test_dispatchAction_http(self) -> None:
        """Attach X-Wmc-Exec-Token and X-Chatx-Client headers on HTTP bridge calls."""
        calls: List[Tuple[str, Dict[str, Any], Dict[str, str]]] = []
        sample_item = {
            "seq": 1,
            "selector": "#1",
            "exec_id": "exec-0001-abc123",
            "status": "PENDING",
            "mode": "send",
            "cwd": "tasks",
            "command": "echo hi",
            "preview": "echo hi",
            "chat_scope": "/app/chat1",
        }

        def fakePost(
            url: str, body: Mapping[str, Any], headers: Mapping[str, str]
        ) -> Tuple[int, Dict[str, Any]]:
            calls.append((url, dict(body), dict(headers)))
            act = body.get("action")
            if act == "list":
                return 200, {"ok": True, "items": [sample_item]}
            return 200, {"ok": True, "item": sample_item, "exit_code": 0}

        shell = WorkExecShell(
            projects_root=self.root,
            bridge_url="http://127.0.0.1:8766/",
            http_post_fn=fakePost,
            store=self.store,
        )
        expected_tok = self.store.ensure_auth_token()

        res_list = shell.dispatchAction("list")
        self.assertTrue(res_list["ok"])
        self.assertEqual(calls[0][0], "http://127.0.0.1:8766/exec-queue")
        self.assertEqual(calls[0][2]["X-Chatx-Client"], "mxy-work-shell")
        self.assertEqual(calls[0][2][ExecQueueStore.EXEC_TOKEN_HEADER], expected_tok)

        res_insp = shell.dispatchAction("inspect", selector="#1")
        self.assertTrue(res_insp["ok"])
        self.assertEqual(res_insp["item"]["chat_scope"], "/app/chat1")

        res_send = shell.dispatchAction("send", selector="#1")
        self.assertTrue(res_send["ok"])
        self.assertEqual(calls[-1][1], {"action": "send", "selector": "#1"})

        res_skip = shell.dispatchAction("skip", selector="#1", reason="defer")
        self.assertTrue(res_skip["ok"])
        self.assertEqual(
            calls[-1][1], {"action": "skip", "selector": "#1", "reason": "defer"}
        )

    def test_dispatchAction_local(self) -> None:
        """Execute inspect, send with chat_scope receipt, and skip in local mode."""
        self.store.enqueue_block(
            f"{sys.executable} -c \"print('hello-shell')\"",
            chat_scope="/app/scope_a",
            tab_id=42,
        )
        self.store.enqueue_block("echo skip-me", chat_scope="/app/scope_b")

        shell = WorkExecShell(
            projects_root=self.root, local_mode=True, store=self.store
        )
        insp = shell.dispatchAction("inspect", selector="#1")
        self.assertTrue(insp["ok"])
        self.assertEqual(insp["item"]["chat_scope"], "/app/scope_a")

        sent = shell.dispatchAction("send", selector="#1", stdout=io.StringIO())
        self.assertTrue(sent["ok"], sent)
        self.assertEqual(sent["exit_code"], 0)
        self.assertTrue("hello-shell" in sent["output"])
        self.assertEqual(sent["composer_item"]["chat_scope"], "/app/scope_a")
        self.assertTrue(sent["composer_item"]["should_send"])

        skipped = shell.dispatchAction("skip", selector="#2", reason="not needed")
        self.assertTrue(skipped["ok"])
        self.assertEqual(skipped["item"]["status"], ExecQueueStore.STATUS_SKIPPED)

    def test_handleLine_commands(self) -> None:
        """Handle one-keystroke ?, l, i, k, unknown, and q REPL commands."""
        self.store.enqueue_block("echo item-one", chat_scope="/app/c1")
        shell = WorkExecShell(
            projects_root=self.root, local_mode=True, store=self.store
        )
        out = io.StringIO()
        err = io.StringIO()

        keep, rc = shell.handleLine("?", stdout=out, stderr=err)
        self.assertTrue(keep)
        self.assertEqual(rc, 0)
        self.assertTrue("approve" in out.getvalue())

        keep, rc = shell.handleLine("i #1", stdout=out, stderr=err)
        self.assertTrue(keep)
        self.assertEqual(rc, 0)
        self.assertTrue("/app/c1" in out.getvalue())

        keep, rc = shell.handleLine("k #1 deferred", stdout=out, stderr=err)
        self.assertTrue(keep)
        self.assertEqual(rc, 0)
        self.assertTrue("SKIPPED" in out.getvalue())

        keep, rc = shell.handleLine("bogus", stdout=out, stderr=err)
        self.assertTrue(keep)
        self.assertEqual(rc, 1)
        self.assertTrue("Unknown shell command" in err.getvalue())

        keep, rc = shell.handleLine("q", stdout=out, stderr=err)
        self.assertFalse(keep)
        self.assertEqual(rc, 0)

    def test_runShell_once(self) -> None:
        """Support --once snapshot in human and --json modes without stdin read."""
        self.store.enqueue_block("echo once-check", chat_scope="/app/once")
        shell = WorkExecShell(
            projects_root=self.root, local_mode=True, store=self.store
        )
        out_txt = io.StringIO()
        rc_txt = shell.runShell(stdin=io.StringIO(""), stdout=out_txt, once=True)
        self.assertEqual(rc_txt, 0)
        self.assertTrue("#1" in out_txt.getvalue())
        self.assertTrue("/app/once" in out_txt.getvalue())

        out_json = io.StringIO()
        rc_json = shell.runShell(
            stdin=io.StringIO(""), stdout=out_json, once=True, as_json=True
        )
        self.assertEqual(rc_json, 0)
        parsed = json.loads(out_json.getvalue())
        self.assertTrue(parsed["ok"])
        self.assertEqual(len(parsed["items"]), 1)

    def test_runShell_repl(self) -> None:
        """Stream structured receipt on approve and exit cleanly on quit."""
        self.store.enqueue_block(
            f"{sys.executable} -c \"print('repl-ok')\"",
            chat_scope="/app/repl",
        )
        shell = WorkExecShell(
            projects_root=self.root, local_mode=True, store=self.store
        )
        script = io.StringIO("i #1\na #1\nq\n")
        out = io.StringIO()
        err = io.StringIO()
        rc = shell.runShell(stdin=script, stdout=out, stderr=err)
        self.assertEqual(rc, 0, err.getvalue())
        rendered = out.getvalue()
        self.assertTrue("[EXEC #1]" in rendered)
        self.assertTrue("COMPLETED exit=0" in rendered)
        self.assertTrue("chat_scope : /app/repl" in rendered)
        self.assertTrue("repl-ok" in rendered)

    def test_formatReceiptLines(self) -> None:
        """Render receipt lines without backticks including scope and preview."""
        lines = WorkExecShell.formatReceiptLines(
            {
                "ok": True,
                "exit_code": 0,
                "duration_sec": 0.42,
                "output_bytes": 12,
                "output": "line-a\nline-b\n",
                "changed_files": ["tasks/README.md"],
                "item": {
                    "selector": "#3",
                    "status": "COMPLETED",
                    "chat_scope": "/app/chat3",
                },
                "composer_item": {"item_id": "cq_99", "chat_scope": "/app/chat3"},
            }
        )
        joined = "\n".join(lines)
        self.assertFalse("`" in joined)
        self.assertTrue("[OK] [EXEC #3] COMPLETED exit=0" in joined)
        self.assertTrue("chat_scope : /app/chat3" in joined)
        self.assertTrue("receipt_id : cq_99" in joined)
        self.assertTrue("1 file(s)" in joined)

    def test_flow_ooStyleHygiene(self) -> None:
        """Verify WorkExecShell passes OO and OrwStyle verifiers."""
        src = (
            PROJECT_ROOT
            / "lib"
            / "python"
            / "mxy"
            / "tasks"
            / "WorkExecShell.py"
        )
        self.assertEqual(OoGranularityVerifier(PROJECTS_ROOT).verify_file(src), [])
        self.assertEqual(OrwStyleVerifier(PROJECTS_ROOT).verify_file(src), [])


if __name__ == "__main__":
    unittest.main()
