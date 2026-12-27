"""Unit tests for mxy.tasks.OperatorRunbookStore."""

from __future__ import annotations

import importlib.util
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

ANCHOR_ROOT = Path(__file__).resolve().parents[5]
for _rel in ("tasks/lib/python", "core/lib/python"):
    _p = str(ANCHOR_ROOT / _rel)
    if _p not in sys.path:
        sys.path.insert(0, _p)

from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.OperatorRunbookStore import OperatorRunbookStore  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class TestOperatorRunbookStore(unittest.TestCase):
    """Verify multi-sprint runbook accumulation, ack flags, and CLI actions."""

    def _make_paths(self, tmp_dir: str) -> WorkspacePaths:
        """Create synthetic workspace directories and return WorkspacePaths."""
        root = Path(tmp_dir).resolve()
        for proj in ("tasks", "chatx", "core"):
            for sub in ("bin", "data", "docs", "lib", "tests"):
                (root / proj / sub).mkdir(parents=True, exist_ok=True)
        return WorkspacePaths(projects_root=root, domain_project="tasks")

    @staticmethod
    def _load_gemx_sprint() -> object:
        """Load tasks/bin/chatx_sprint.py directly for in-process CLI tests."""
        script = ANCHOR_ROOT / "tasks" / "bin" / "chatx_sprint.py"
        spec = importlib.util.spec_from_file_location("gemx_sprint_cli", script)
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def test_upsert_accumulates_without_overwriting(self) -> None:
        """Accumulate multiple sprints and preserve prior done state on re-upsert."""
        with tempfile.TemporaryDirectory() as td:
            paths = self._make_paths(td)
            clock_calls = 0

            def step_clock() -> str:
                nonlocal clock_calls
                clock_calls += 1
                return f"2026-12-14T18:{clock_calls:02d}:00Z"

            store = OperatorRunbookStore(paths, clock_fn=step_clock)

            e1 = store.upsert_sprint_actions(
                sprint_id="SP-ONE",
                title="First Sprint",
                manual_actions=[
                    {
                        "title": "Sync vendor JS",
                        "command": "python3 core/bin/sync_vendor.py --apply",
                        "note": "MV3",
                    },
                ],
                completed_batches=["b1", "b2"],
            )
            self.assertEqual(e1["status"], "PENDING")

            e2 = store.upsert_sprint_actions(
                sprint_id="SP-TWO",
                title="Second Sprint",
                manual_actions=[
                    {
                        "title": "Reload GemX in Chrome",
                        "command": "",
                        "note": "chrome://extensions",
                    },
                ],
                completed_batches=["b1"],
            )
            self.assertEqual(e2["status"], "PENDING")

            listed = store.list_sprints()
            self.assertEqual([r["sprint_id"] for r in listed], ["SP-TWO", "SP-ONE"])
            md_txt = store.markdown_path.read_text(encoding="utf-8")
            self.assertTrue("SP-ONE: First Sprint" in md_txt)
            self.assertTrue("SP-TWO: Second Sprint" in md_txt)

            before_miss = clock_calls
            self.assertIsNone(store.mark_done("SP-UNKNOWN"))
            self.assertEqual(clock_calls, before_miss)

            done_one = store.mark_done("sp-one")
            assert done_one is not None
            self.assertEqual(done_one["status"], "DONE")
            self.assertTrue(done_one["actions"][0]["done"])

            merged_one = store.upsert_sprint_actions(
                sprint_id="SP-ONE",
                title="First Sprint Updated",
                manual_actions=[
                    {
                        "title": "Sync vendor JS",
                        "command": "python3 core/bin/sync_vendor.py --apply",
                    },
                    {
                        "title": "Check versions",
                        "command": "python3 tasks/bin/bump_version.py --check",
                    },
                ],
            )
            self.assertEqual(merged_one["status"], "PENDING")
            self.assertTrue(merged_one["actions"][0]["done"])
            self.assertFalse(merged_one["actions"][1]["done"])

            pend_only = store.list_sprints(pending_only=True)
            self.assertEqual({r["sprint_id"] for r in pend_only}, {"SP-ONE", "SP-TWO"})
            done_two = store.mark_done("SP-TWO")
            assert done_two is not None
            self.assertEqual(done_two["status"], "DONE")
            self.assertEqual(done_two["done_at"], "2026-12-14T18:05:00Z")
            self.assertEqual(
                [r["sprint_id"] for r in store.list_sprints(pending_only=True)],
                ["SP-ONE"],
            )

    def test_mark_all_done(self) -> None:
        """Mark all pending sprints done idempotently via mark_all_done."""
        with tempfile.TemporaryDirectory() as td:
            paths = self._make_paths(td)
            store = OperatorRunbookStore(paths, clock_fn=lambda: "2026-12-17T15:00:00Z")
            store.upsert_sprint_actions(
                sprint_id="SP-A",
                title="Sprint A",
                manual_actions=[{"title": "Run repair", "command": "make test"}],
            )
            store.upsert_sprint_actions(
                sprint_id="SP-B",
                title="Sprint B",
                manual_actions=[{"title": "Check logs", "command": ""}],
            )
            updated = store.mark_all_done()
            self.assertEqual(len(updated), 2)
            self.assertEqual(store.list_sprints(pending_only=True), [])
            self.assertEqual(store.mark_all_done(), [])

    def test_execute_cli_actions_ack(self) -> None:
        """Verify actions --ack <sprint_id> and --ack --all via gemx_sprint CLI."""
        cli = self._load_gemx_sprint()
        with tempfile.TemporaryDirectory() as td:
            paths = self._make_paths(td)
            store = OperatorRunbookStore(paths, clock_fn=lambda: "2026-12-17T15:10:00Z")
            for sid in ("AX-1", "AX-2", "AX-3"):
                store.upsert_sprint_actions(
                    sprint_id=sid,
                    title=f"Sprint {sid}",
                    manual_actions=[{"title": f"Verify {sid}", "command": ""}],
                )

            out_missing, err_missing = io.StringIO(), io.StringIO()
            rc_miss = cli.main(
                ["--projects-root", str(paths.projects_root), "actions", "--ack"],
                stdout=out_missing,
                stderr=err_missing,
            )
            self.assertEqual(rc_miss, 1)
            self.assertTrue("requires a target sprint_id or --all" in err_missing.getvalue())

            out_one = io.StringIO()
            rc_one = cli.main(
                [
                    "--projects-root",
                    str(paths.projects_root),
                    "--json",
                    "actions",
                    "--ack",
                    "AX-1",
                ],
                stdout=out_one,
                stderr=io.StringIO(),
            )
            self.assertEqual(rc_one, 0)
            p_one = json.loads(out_one.getvalue())
            self.assertTrue(p_one["ok"])
            self.assertEqual(p_one["op"], "ack")
            self.assertEqual(p_one["sprint"]["sprint_id"], "AX-1")
            self.assertEqual(p_one["sprint"]["status"], "DONE")

            out_all = io.StringIO()
            rc_all = cli.main(
                [
                    "--projects-root",
                    str(paths.projects_root),
                    "actions",
                    "--ack",
                    "--all",
                ],
                stdout=out_all,
                stderr=io.StringIO(),
            )
            self.assertEqual(rc_all, 0)
            self.assertTrue("[RUNBOOK ACK] Marked 2 sprint(s) done." in out_all.getvalue())
            self.assertEqual(store.list_sprints(pending_only=True), [])

    def test_execute_cli_actions_list_and_done(self) -> None:
        """Verify list and done CLI helpers in JSON and plaintext modes."""
        with tempfile.TemporaryDirectory() as td:
            paths = self._make_paths(td)
            store = OperatorRunbookStore(paths, clock_fn=lambda: "2026-12-14T21:00:00Z")
            store.upsert_sprint_actions(
                sprint_id="SPRINT-FIX-UX",
                title="UX & Runbook Sprint",
                manual_actions=[
                    {
                        "title": "Verify versions",
                        "command": "python3 tasks/bin/bump_version.py --check",
                    }
                ],
            )

            out_ls = io.StringIO()
            rc_ls = OperatorRunbookStore.execute_cli_actions(
                paths,
                action_op="list",
                pending_only=True,
                json_output=False,
                out=out_ls,
                err=io.StringIO(),
            )
            self.assertEqual(rc_ls, 0)
            self.assertIn("[PENDING] SPRINT-FIX-UX (0/1 done)", out_ls.getvalue())

            err_missing = io.StringIO()
            self.assertEqual(
                OperatorRunbookStore.execute_cli_actions(
                    paths,
                    action_op="done",
                    sprint_id=None,
                    json_output=False,
                    out=io.StringIO(),
                    err=err_missing,
                ),
                1,
            )
            self.assertIn("requires a target sprint_id", err_missing.getvalue())

            out_done = io.StringIO()
            rc_done = OperatorRunbookStore.execute_cli_actions(
                paths,
                action_op="done",
                sprint_id="SPRINT-FIX-UX",
                json_output=True,
                out=out_done,
                err=io.StringIO(),
            )
            self.assertEqual(rc_done, 0)
            parsed = json.loads(out_done.getvalue())
            self.assertTrue(parsed["ok"])
            self.assertEqual(parsed["sprint"]["status"], "DONE")

        src_p = (
            ANCHOR_ROOT / "tasks" / "lib" / "python" / "mxy" / "tasks" / "OperatorRunbookStore.py"
        )
        self.assertEqual(OoGranularityVerifier(ANCHOR_ROOT).verify_file(src_p), [])


if __name__ == "__main__":
    unittest.main()
