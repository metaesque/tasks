"""Unit tests for IssueBundleRecorder, UI snapshot sanitization, and sync_todos.py --issue."""

import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB_PYTHON = PROJECT_ROOT.parent / "core" / "lib" / "python"
for _p in (LIB_PYTHON, COMMON_LIB_PYTHON):
    if _p.is_dir() and str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from mxy.tasks.IssueBundleRecorder import IssueBundleRecorder  # noqa: E402
from mxy.tasks.SprintStateLedger import SprintStateLedger  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class TestIssueBundleRecorder(unittest.TestCase):
    """Verifies UI snapshot size/secret guards, issue bundle sections, and CLI --issue."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for proj in ("hcip", "tasks", "chatx"):
            for req in WorkspacePaths.FORMAL_PROJECT_DIRS:
                (self.root / proj / req).mkdir(parents=True, exist_ok=True)
        self.paths = WorkspacePaths(projects_root=self.root)
        self.paths.ensure_dirs()
        self.recorder = IssueBundleRecorder(self.paths)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_ui_snapshot_and_issue_bundle_redact_secrets_and_resolve_issue_latest(self) -> None:
        SprintStateLedger(self.paths).register_or_update_sprint(
            {
                "sprint_id": "sprint-diag",
                "title": "Diag Sprint",
                "batches": [
                    {
                        "id": "1",
                        "title": "Batch 1",
                        "expected_files": ["tasks/bin/sync_todos.py"],
                    }
                ],
            },
            session_id="gemx:77",
            tab_id=77,
            chat_scope="/app/c123",
        )
        self.paths.last_test_run_path.write_text(
            json.dumps({"ok": False, "failed_projects": ["chatx"], "origin_tab_id": 77}),
            encoding="utf-8",
        )
        self.paths.last_test_output_path.write_text(
            'AssertionError: picker mismatch\nGMAIL_APP_PASSWORD = "abcd efgh ijkl mnop"\n',
            encoding="utf-8",
        )

        noisy_nodes = [
            {"tag": "button", "label": f"Node {i} owner@private-domain.ca " + ("Z" * 100)}
            for i in range(180)
        ]
        with contextlib.redirect_stderr(io.StringIO()):
            res = self.recorder.record_issue_bundle(
                note="Picker unverified for wade@hq.example.com",
                source="gemx-hud",
                session_id="gemx:77",
                tab_id=77,
                chat_scope="/app/c123",
                page_state="IDLE",
                ui_snapshot={"reason": "picker_slip", "nodes": noisy_nodes},
                flight_events=[{"seq": i, "kind": "tick", "detail": f"ev_{i}"} for i in range(65)],
                console_errors=["TypeError: undefined mode button"],
            )

        self.assertTrue(res["ok"])
        self.assertEqual(res["shorthand"], "@issue:latest")
        self.assertTrue(res["ui_snapshot"]["truncated"])
        self.assertLessEqual(res["ui_snapshot"]["bytes"], IssueBundleRecorder.MAX_UI_SNAPSHOT_BYTES)

        bundle_txt = self.paths.latest_issue_bundle_path.read_text(encoding="utf-8")
        self.assertIn("# METACLAW BLACK-BOX DIAGNOSTIC ISSUE BUNDLE", bundle_txt)
        self.assertIn("sprint-diag", bundle_txt)
        self.assertIn("AssertionError: picker mismatch", bundle_txt)
        self.assertNotIn("abcd efgh ijkl mnop", bundle_txt)
        self.assertNotIn("wade@hq.example.com", bundle_txt)
        self.assertNotIn("owner@private-domain.ca", bundle_txt)
        self.assertIn("[redacted-email]", bundle_txt)

        exp_rel, exp_proj, exp_err = self.paths.expand_attach_shorthand("@issue:latest")
        self.assertIsNone(exp_err)
        self.assertIsNone(exp_proj)
        self.assertEqual(exp_rel, "tasks/data/issues/LATEST_ISSUE.txt")

    def test_sync_todos_cli_issue_flag_records_bundle(self) -> None:
        cli = PROJECT_ROOT / "bin" / "sync_todos.py"
        proc = subprocess.run(
            [
                sys.executable,
                str(cli),
                "--projects-root",
                str(self.root),
                "--issue",
                "CLI smoke issue capture",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=f"{proc.stdout}\n{proc.stderr}")
        self.assertIn("@issue:latest", proc.stdout)
        self.assertTrue(self.paths.latest_issue_bundle_path.is_file())
        self.assertIn(
            "CLI smoke issue capture",
            self.paths.latest_issue_bundle_path.read_text(encoding="utf-8"),
        )


if __name__ == "__main__":
    unittest.main()
