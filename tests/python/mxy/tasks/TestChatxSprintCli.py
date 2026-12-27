"""Unit tests for the zero-CWD tasks/bin/chatx_sprint.py CLI."""

from __future__ import annotations

import importlib.util
import io
import json
import os
import tempfile
import unittest
from pathlib import Path

from mxy.tasks.OperatorRunbookStore import OperatorRunbookStore
from mxy.tasks.SprintStateLedger import SprintStateLedger
from mxy.tasks.WorkspacePaths import WorkspacePaths

PROJECTS_ROOT = Path(__file__).resolve().parents[5]
CLI_PATH = PROJECTS_ROOT / "tasks" / "bin" / "chatx_sprint.py"


def _load_cli_module():
    """Load tasks/bin/chatx_sprint.py dynamically via __file__ without Path.cwd()."""
    spec = importlib.util.spec_from_file_location("gemx_sprint_cli_mod", CLI_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestChatxSprintCli(unittest.TestCase):
    """Verifies tabular <=80-col list, date filters, pause/complete, and zero-CWD invariants."""

    def setUp(self) -> None:
        """Create an isolated temporary workspace root with todo, common, and gemx dirs."""
        self._tmp = tempfile.TemporaryDirectory()
        self.ws_root = Path(self._tmp.name)
        for proj in ("tasks", "core", "chatx"):
            for sub in ("bin", "data", "docs", "lib", "tests"):
                (self.ws_root / proj / sub).mkdir(parents=True, exist_ok=True)
        self.paths = WorkspacePaths(projects_root=self.ws_root, domain_project="tasks")
        self.store = SprintStateLedger(self.paths)
        self.cli = _load_cli_module()

    def tearDown(self) -> None:
        """Clean up temporary workspace directory."""
        self._tmp.cleanup()

    @staticmethod
    def _manifest(sprint_id: str, title: str = "CLI Test Sprint") -> dict:
        return {
            "sprint_id": sprint_id,
            "title": title,
            "target_projects": ["tasks", "chatx"],
            "batches": [
                {
                    "id": "B1",
                    "title": "First batch",
                    "gear": "HIGH",
                    "expected_files": ["tasks/data/a.txt"],
                    "run_tests": False,
                    "prompt": "Write a.txt",
                },
                {
                    "id": "B2",
                    "title": "Second batch",
                    "gear": "MED",
                    "expected_files": ["tasks/data/b.txt"],
                    "run_tests": False,
                    "prompt": "Write b.txt",
                },
            ],
        }

    def _seed_completed_sprint(
        self,
        sprint_id: str,
        completed_iso: str,
        epoch: float,
        chat_scope: str,
        title: str,
    ) -> None:
        """Register a sprint and stamp deterministic completed_at and updated_epoch fields."""
        self.store.register_or_update_sprint(
            self._manifest(sprint_id, title),
            session_id=f"sess_{sprint_id}",
            tab_id=11,
            chat_scope=chat_scope,
            status="RUNNING",
        )
        led = self.store.load_ledger(sprint_id)
        assert led is not None
        for b in led["batches"]:
            b["status"] = "DONE"
            b["completed_at"] = completed_iso
        led["status"] = "COMPLETED"
        led["completed_at"] = completed_iso
        led["updated_at"] = completed_iso
        led["updated_epoch"] = epoch
        self.store.save_ledger(led)

    def test_main_list_and_status_zero_cwd(self) -> None:
        """Verify zero-CWD execution, zero inline backticks in help/source, and status view."""
        src = CLI_PATH.read_text(encoding="utf-8")
        self.assertNotIn("Path.cwd(", src)
        self.assertNotIn("os.getcwd(", src)
        self.assertNotIn("`", src)

        help_txt = self.cli.build_parser().format_help()
        self.assertNotIn("`", help_txt)

        self.store.register_or_update_sprint(
            self._manifest("sprint-cli-alpha", "Alpha Title"),
            session_id="sess_1",
            tab_id=101,
            chat_scope="/u/1/app/0123456789abcdef",
            status="RUNNING",
        )

        prev_cwd = Path.cwd()
        with tempfile.TemporaryDirectory() as unrelated_dir:
            os.chdir(unrelated_dir)
            try:
                out_list = io.StringIO()
                rc_list = self.cli.main(
                    ["--projects-root", str(self.ws_root), "--json", "list"],
                    stdout=out_list,
                )
                self.assertEqual(rc_list, 0)
                parsed_list = json.loads(out_list.getvalue())
                self.assertEqual(parsed_list["ok"], True)
                self.assertEqual(len(parsed_list["sprints"]), 1)
                self.assertEqual(parsed_list["sprints"][0]["sprint_id"], "sprint-cli-alpha")
                self.assertEqual(parsed_list["sprints"][0]["chat_suffix"], "89abcdef")

                out_status = io.StringIO()
                rc_status = self.cli.main(
                    ["status", "--projects-root", str(self.ws_root)],
                    stdout=out_status,
                )
                self.assertEqual(rc_status, 0)
                self.assertIn("sprint-cli-alpha [RUNNING]", out_status.getvalue())
                self.assertIn("[0] B1 (IN_PROGRESS)", out_status.getvalue())
            finally:
                os.chdir(prev_cwd)

    def test_format_sprint_list_table_80col_wide(self) -> None:
        """Render aligned <=80-col table with MM-DD date, dollar elision, & --wide."""
        long_title = (
            "Sub-Millisecond Emacs Overlay Typing Fix, Composer Draft Removal, "
            "and Ultra-Compact GemX Actions Rail"
        )
        self._seed_completed_sprint(
            "sprint-legacy-very-long-slug-v1",
            "2026-12-03T22:15:00Z",
            100.0,
            "/u/1/app/deadbeefcafebabe",
            long_title,
        )
        self.store.register_or_update_sprint(
            self._manifest("P1B", "Active Sprint Running Now"),
            session_id="sess_p1b",
            tab_id=22,
            chat_scope="/app",
            status="RUNNING",
        )
        led_p1b = self.store.load_ledger("P1B")
        assert led_p1b is not None
        led_p1b["updated_epoch"] = 200.0
        self.store.save_ledger(led_p1b)

        out_default = io.StringIO()
        rc = self.cli.main(["--projects-root", str(self.ws_root), "list"], stdout=out_default)
        self.assertEqual(rc, 0)
        lines = out_default.getvalue().splitlines()
        self.assertEqual(len(lines), 3)
        for ln in lines:
            self.assertLessEqual(len(ln), 80, f"Exceeded 80 columns ({len(ln)}): {ln!r}")
        self.assertTrue("STATE   " in lines[0], f"Missing 8-char STATE header in {lines[0]!r}")
        self.assertFalse("STATE/DONE" in lines[0], f"Unexpected STATE/DONE in {lines[0]!r}")
        self.assertTrue("RUNNING " in lines[1], f"Missing RUNNING in {lines[1]!r}")
        self.assertTrue(" 0/ 2" in lines[1], f"Missing right-aligned BAT in {lines[1]!r}")
        self.assertTrue("12-03   " in lines[2], f"Missing MM-DD date in {lines[2]!r}")
        self.assertFalse("2026-12-03" in lines[2], f"Unexpected full ISO date in {lines[2]!r}")
        self.assertFalse("COMPLETED" in lines[2], f"Unexpected COMPLETED in {lines[2]!r}")
        self.assertTrue(" 2/ 2" in lines[2], f"Missing right-aligned BAT in {lines[2]!r}")
        self.assertTrue("cafebabe" in lines[2], f"Missing chat suffix in {lines[2]!r}")
        self.assertTrue("sprint-legacy-v$" in lines[2], f"Missing 16-char $ ID in {lines[2]!r}")
        self.assertFalse("..." in lines[2], f"Unexpected ellipsis in {lines[2]!r}")
        self.assertTrue(lines[2].endswith("$"), f"Expected trailing $ on truncated title: {lines[2]!r}")

        out_full_id = io.StringIO()
        self.cli.main(
            ["--projects-root", str(self.ws_root), "list", "--full-id"],
            stdout=out_full_id,
        )
        self.assertTrue("sprint-legacy-very-long-slug-v1" in out_full_id.getvalue())

        out_wide = io.StringIO()
        self.cli.main(
            ["--projects-root", str(self.ws_root), "list", "--wide"],
            stdout=out_wide,
        )
        self.assertTrue("sprint-legacy-very-long-slug-v1" in out_wide.getvalue())
        self.assertTrue(long_title in out_wide.getvalue())

    def test__truncate_cell_dollar(self) -> None:
        """Verify _truncate_cell uses single trailing $ and handles edge widths."""
        self.assertEqual(self.cli._truncate_cell("exact16chars0000", 16), "exact16chars0000")
        self.assertEqual(self.cli._truncate_cell("seventeen_chars_x", 16), "seventeen_chars$")
        self.assertEqual(self.cli._truncate_cell("SUPERSEDED", 8), "SUPERSE$")
        self.assertEqual(self.cli._truncate_cell("  a   b  ", 5), "a b")
        self.assertEqual(self.cli._truncate_cell("abcd", 1), "a")
        self.assertEqual(self.cli._truncate_cell("abcd", 0), "")

    def test_format_sprint_list_table_compact(self) -> None:
        """Verify 16-char ID fit, 8-char STATE dollar elision, and %2d/%2d BAT."""
        rows = [
            {
                "sprint_id": "PREFLIGHT-LIST16",
                "status": "COMPLETED",
                "completed_date": "2026-12-17",
                "done_batches": 7,
                "total_batches": 7,
                "chat_suffix": "a1b2c3d4",
                "title": "Short title",
            },
            {
                "sprint_id": "SUP-1",
                "status": "SUPERSEDED",
                "completed_date": None,
                "done_batches": 19,
                "total_batches": 34,
                "chat_suffix": "deadbeef",
                "title": "Paused or superseded sprint with a very long descriptive title here",
            },
            {
                "sprint_id": "PAUSE-1",
                "status": "PAUSED",
                "completed_date": None,
                "done_batches": 1,
                "total_batches": 12,
                "chat_suffix": "-",
                "title": "Paused check",
            },
        ]
        rendered = self.cli.format_sprint_list_table(rows)
        lines = rendered.splitlines()
        self.assertEqual(len(lines), 4)
        self.assertEqual(lines[0], "ID                STATE     BAT    CHAT      TITLE")
        for ln in lines:
            self.assertLessEqual(len(ln), 80, f"Line exceeded 80 cols: {ln!r}")
        self.assertTrue(lines[1].startswith("PREFLIGHT-LIST16  12-17      7/ 7  a1b2c3d4  "))
        self.assertTrue(lines[2].startswith("SUP-1             SUPERSE$  19/34  deadbeef  "))
        self.assertTrue(lines[2].endswith("$"))
        self.assertFalse("..." in rendered)
        self.assertTrue(lines[3].startswith("PAUSE-1           PAUSED     1/12  -         "))

    def test_format_sprint_list_table_texttable(self) -> None:
        """Delegate format_sprint_list_table to mxy.core.log.TextTable with exact parity."""
        real_cls = self.cli.log.TextTable
        seen_calls: list[dict] = []

        class _SpyTextTable(real_cls):
            def __init__(self, columns, **kwargs):
                seen_calls.append({"col_keys": [c.key for c in columns], **kwargs})
                super().__init__(columns, **kwargs)

        rows = [
            {
                "sprint_id": "LOCAL-CAP-TRIM",
                "status": "COMPLETED",
                "completed_date": "2026-12-17",
                "done_batches": 5,
                "total_batches": 5,
                "chat_suffix": "deadbeef",
                "title": "Project-Local AST Cliff Auto-Compaction and TextTable Cutover",
            },
        ]
        orig_cls = self.cli.log.TextTable
        self.cli.log.TextTable = _SpyTextTable
        try:
            rendered = self.cli.format_sprint_list_table(rows)
        finally:
            self.cli.log.TextTable = orig_cls

        self.assertEqual(len(seen_calls), 1)
        self.assertEqual(seen_calls[0]["col_keys"], ["id", "state", "bat", "chat", "title"])
        self.assertFalse(seen_calls[0]["show_divider"])
        self.assertEqual(seen_calls[0]["sep"], "  ")
        self.assertEqual(seen_calls[0]["truncate_marker"], "$")
        lines = rendered.splitlines()
        self.assertEqual(lines[0], "ID                STATE     BAT    CHAT      TITLE")
        self.assertTrue(lines[1].startswith("LOCAL-CAP-TRIM    12-17      5/ 5  deadbeef  "))
        self.assertLessEqual(len(lines[1]), 80)
        self.assertTrue(lines[1].endswith("$"))

    def test_list_sprints_payload_date_filters(self) -> None:
        """Filter completed sprints via --completed-on, --since, and --until YYYY-MM-DD."""
        self._seed_completed_sprint("S-DEC01", "2026-12-01T10:00:00Z", 10.0, "/app/11112222aaaa3333", "Dec 1")
        self._seed_completed_sprint("S-DEC03", "2026-12-03T15:30:00Z", 20.0, "/app/44445555bbbb6666", "Dec 3")
        self._seed_completed_sprint("S-DEC04", "2026-12-04T02:00:00Z", 30.0, "/app/77778888cccc9999", "Dec 4")
        self.store.register_or_update_sprint(
            self._manifest("S-ACTIVE", "Still Running"),
            session_id="sess_act",
            tab_id=9,
            chat_scope="/app/00001111dddd2222",
            status="RUNNING",
        )

        def run_ids(*extra_flags: str) -> list[str]:
            buf = io.StringIO()
            rc_f = self.cli.main(
                ["--projects-root", str(self.ws_root), "--json", "list", *extra_flags],
                stdout=buf,
            )
            self.assertEqual(rc_f, 0)
            return [r["sprint_id"] for r in json.loads(buf.getvalue())["sprints"]]

        self.assertEqual(run_ids("--completed-on", "2026-12-03"), ["S-DEC03"])
        self.assertEqual(run_ids("--since", "2026-12-03"), ["S-DEC04", "S-DEC03"])
        self.assertEqual(run_ids("--until", "2026-12-03"), ["S-DEC03", "S-DEC01"])
        self.assertEqual(
            run_ids("--since", "2026-12-02", "--until", "2026-12-03"),
            ["S-DEC03"],
        )

        with self.assertRaises(SystemExit) as bad_dt:
            self.cli.main(["--projects-root", str(self.ws_root), "list", "--since", "2026-99-99"])
        self.assertNotEqual(bad_dt.exception.code, 0)

    def test_list_sprints_start_and_end_aliases(self) -> None:
        """Verify --start and --end alias --since and --until on top-level and list parsers."""
        self._seed_completed_sprint("S-DEC01", "2026-12-01T10:00:00Z", 10.0, "/app/11112222aaaa3333", "Dec 1")
        self._seed_completed_sprint("S-DEC03", "2026-12-03T15:30:00Z", 20.0, "/app/44445555bbbb6666", "Dec 3")
        self._seed_completed_sprint("S-DEC04", "2026-12-04T02:00:00Z", 30.0, "/app/77778888cccc9999", "Dec 4")

        def run_cli(*argv: str) -> list[str]:
            buf = io.StringIO()
            rc = self.cli.main(["--projects-root", str(self.ws_root), "--json", *argv], stdout=buf)
            self.assertEqual(rc, 0)
            return [r["sprint_id"] for r in json.loads(buf.getvalue())["sprints"]]

        self.assertEqual(run_cli("list", "--start", "2026-12-03"), ["S-DEC04", "S-DEC03"])
        self.assertEqual(run_cli("list", "--end", "2026-12-03"), ["S-DEC03", "S-DEC01"])
        self.assertEqual(run_cli("list", "--start", "2026-12-02", "--end", "2026-12-03"), ["S-DEC03"])
        self.assertEqual(run_cli("--start", "2026-12-03"), ["S-DEC04", "S-DEC03"])
        self.assertEqual(run_cli("--end", "2026-12-03"), ["S-DEC03", "S-DEC01"])
        self.assertEqual(run_cli("--start", "2026-12-02", "--end", "2026-12-03"), ["S-DEC03"])

        direct = self.cli.list_sprints_payload(self.store, start="2026-12-03", end="2026-12-04")
        self.assertEqual([r["sprint_id"] for r in direct["sprints"]], ["S-DEC04", "S-DEC03"])

    def test_list_sprints_limit_flag(self) -> None:
        """Slices newest N matching sprints via -n and --limit across table and JSON."""
        self._seed_completed_sprint("S-DEC01", "2026-12-01T10:00:00Z", 10.0, "/app/11112222aaaa3333", "Dec 1")
        self._seed_completed_sprint("S-DEC02", "2026-12-02T10:00:00Z", 20.0, "/app/22223333bbbb4444", "Dec 2")
        self._seed_completed_sprint("S-DEC03", "2026-12-03T15:30:00Z", 30.0, "/app/44445555cccc6666", "Dec 3")
        self._seed_completed_sprint("S-DEC04", "2026-12-04T02:00:00Z", 40.0, "/app/77778888dddd9999", "Dec 4")

        out_json = io.StringIO()
        rc_j = self.cli.main(
            ["--projects-root", str(self.ws_root), "--json", "list", "-n", "2"],
            stdout=out_json,
        )
        self.assertEqual(rc_j, 0)
        ids_n2 = [r["sprint_id"] for r in json.loads(out_json.getvalue())["sprints"]]
        self.assertEqual(ids_n2, ["S-DEC04", "S-DEC03"])

        out_top = io.StringIO()
        rc_top = self.cli.main(
            ["--projects-root", str(self.ws_root), "--json", "--limit", "1"],
            stdout=out_top,
        )
        self.assertEqual(rc_top, 0)
        ids_top = [r["sprint_id"] for r in json.loads(out_top.getvalue())["sprints"]]
        self.assertEqual(ids_top, ["S-DEC04"])

        out_filtered = io.StringIO()
        rc_flt = self.cli.main(
            [
                "--projects-root",
                str(self.ws_root),
                "--json",
                "list",
                "--until",
                "2026-12-03",
                "--limit",
                "2",
            ],
            stdout=out_filtered,
        )
        self.assertEqual(rc_flt, 0)
        ids_flt = [r["sprint_id"] for r in json.loads(out_filtered.getvalue())["sprints"]]
        self.assertEqual(ids_flt, ["S-DEC03", "S-DEC02"])

        out_tbl = io.StringIO()
        rc_tbl = self.cli.main(
            ["--projects-root", str(self.ws_root), "list", "-n", "2"],
            stdout=out_tbl,
        )
        self.assertEqual(rc_tbl, 0)
        tbl_lines = out_tbl.getvalue().splitlines()
        self.assertEqual(len(tbl_lines), 3)
        self.assertTrue("S-DEC04" in tbl_lines[1])
        self.assertTrue("S-DEC03" in tbl_lines[2])

        for bad_arg in ("0", "-2", "abc"):
            with self.assertRaises(SystemExit) as bad_lim:
                self.cli.main(
                    ["--projects-root", str(self.ws_root), "list", "-n", bad_arg],
                    stderr=io.StringIO(),
                )
            self.assertNotEqual(bad_lim.exception.code, 0)

        with self.assertRaises(ValueError):
            self.cli.list_sprints_payload(self.store, limit=0)

    def test_parse_iso_date_arg_top_level_bounds(self) -> None:
        """Reject malformed --start/--end ISO dates and inverted start-after-end ranges."""
        list_help = self.cli.build_parser().parse_args(["list"]).since
        self.assertIsNone(list_help)

        with self.assertRaises(SystemExit) as bad_start:
            self.cli.main(["--projects-root", str(self.ws_root), "--start", "2026-02-30"])
        self.assertNotEqual(bad_start.exception.code, 0)

        with self.assertRaises(SystemExit) as bad_end:
            self.cli.main(["--projects-root", str(self.ws_root), "list", "--end", "not-a-date"])
        self.assertNotEqual(bad_end.exception.code, 0)

        with self.assertRaises(SystemExit) as inverted_bounds:
            self.cli.main(
                [
                    "--projects-root",
                    str(self.ws_root),
                    "list",
                    "--start",
                    "2026-12-05",
                    "--end",
                    "2026-12-01",
                ]
            )
        self.assertNotEqual(inverted_bounds.exception.code, 0)

    def test_pause_and_complete_sync_scopes(self) -> None:
        """Verify pause and complete update both ledger files and active_sprint.json scopes."""
        self.store.register_or_update_sprint(
            self._manifest("sp-lifecycle", "Lifecycle Sprint"),
            session_id="sess_life",
            tab_id=42,
            chat_scope="/u/2/app/chat_life",
            status="RUNNING",
        )

        out_pause = io.StringIO()
        rc_pause = self.cli.main(
            [
                "--projects-root",
                str(self.ws_root),
                "pause",
                "sp-lifecycle",
                "--reason",
                "Operator inspection",
                "--json",
            ],
            stdout=out_pause,
        )
        self.assertEqual(rc_pause, 0)
        pause_data = json.loads(out_pause.getvalue())
        self.assertEqual(pause_data["ledger"]["status"], "PAUSED")
        self.assertEqual(pause_data["ledger"]["paused_reason"], "Operator inspection")

        out_done = io.StringIO()
        rc_done = self.cli.main(
            [
                "--projects-root",
                str(self.ws_root),
                "complete",
                "sp-lifecycle",
                "--mark-batches-done",
                "--json",
            ],
            stdout=out_done,
        )
        self.assertEqual(rc_done, 0)
        done_data = json.loads(out_done.getvalue())
        self.assertEqual(done_data["ledger"]["status"], "COMPLETED")
        self.assertTrue(all(b["status"] == "DONE" for b in done_data["ledger"]["batches"]))

    def test_sync_active_scopes_flag_and_cmd(self) -> None:
        """Reconcile stale and missing chat_scopes pointers via --sync-scopes."""
        self.store.register_or_update_sprint(
            self._manifest("sprint-stale-1", "Stale Scope Test"),
            session_id="sess_stale",
            tab_id=7,
            chat_scope="/u/1/app/chat_stale",
            status="RUNNING",
        )
        led = self.store.load_ledger("sprint-stale-1")
        assert led is not None
        led["status"] = "COMPLETED"
        self.store.save_ledger(led)
        self.paths.active_sprint_path.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "latest_sprint_id": None,
                    "sessions": {"sess_stale": {"sprint_id": "sprint-stale-1", "status": "RUNNING"}},
                    "chat_scopes": {},
                }
            ),
            encoding="utf-8",
        )

        out = io.StringIO()
        rc = self.cli.main(
            ["--projects-root", str(self.ws_root), "--sync-scopes", "--json"],
            stdout=out,
        )
        self.assertEqual(rc, 0)
        res = json.loads(out.getvalue())
        self.assertEqual(res["ok"], True)
        self.assertEqual(res["latest_sprint_id"], "sprint-stale-1")

    def test_main_missing_sprint_nonzero(self) -> None:
        """Return exit code 1 when querying or mutating an unknown sprint_id."""
        err = io.StringIO()
        rc = self.cli.main(
            ["--projects-root", str(self.ws_root), "status", "nonexistent-sprint-id"],
            stdout=io.StringIO(),
            stderr=err,
        )
        self.assertEqual(rc, 1)
        self.assertIn("Sprint not found", err.getvalue())

    def test_actions_list_and_done_subcommand(self) -> None:
        """Verify chatx_sprint.py actions list and done <sprint_id> commands."""
        rb = OperatorRunbookStore(self.paths, clock_fn=lambda: "2026-12-14T21:15:00Z")
        rb.upsert_sprint_actions(
            sprint_id="SP-ACT-1",
            title="Action Sprint One",
            manual_actions=[
                {"title": "Sync vendor copies", "command": "python3 core/bin/sync_vendor.py --apply"},
            ],
        )
        rb.upsert_sprint_actions(
            sprint_id="SP-ACT-2",
            title="Action Sprint Two",
            manual_actions=[
                {"title": "Check lockstep versions", "command": "python3 tasks/bin/bump_version.py --check"},
            ],
        )

        out_default = io.StringIO()
        rc_def = self.cli.main(
            ["--projects-root", str(self.ws_root), "actions"],
            stdout=out_default,
        )
        self.assertEqual(rc_def, 0)
        self.assertIn("[PENDING] SP-ACT-2 (0/1 done)", out_default.getvalue())
        self.assertIn("[PENDING] SP-ACT-1 (0/1 done)", out_default.getvalue())

        out_done = io.StringIO()
        rc_done = self.cli.main(
            ["--projects-root", str(self.ws_root), "--json", "actions", "done", "SP-ACT-1"],
            stdout=out_done,
        )
        self.assertEqual(rc_done, 0)
        done_payload = json.loads(out_done.getvalue())
        self.assertTrue(done_payload["ok"])
        self.assertEqual(done_payload["sprint"]["status"], "DONE")

        out_pend = io.StringIO()
        rc_pend = self.cli.main(
            ["--projects-root", str(self.ws_root), "--json", "actions", "list", "--pending"],
            stdout=out_pend,
        )
        self.assertEqual(rc_pend, 0)
        pend_ids = [r["sprint_id"] for r in json.loads(out_pend.getvalue())["sprints"]]
        self.assertEqual(pend_ids, ["SP-ACT-2"])

        err_unknown = io.StringIO()
        rc_unk = self.cli.main(
            ["--projects-root", str(self.ws_root), "actions", "done", "SP-MISSING"],
            stdout=io.StringIO(),
            stderr=err_unknown,
        )
        self.assertEqual(rc_unk, 1)
        self.assertIn("Sprint not found in operator runbook", err_unknown.getvalue())

    def test_queue_subcommand_lifecycle(self) -> None:
        """Verify chatx_sprint.py queue add/enqueue, list, admit (80-pct cap), remove, & clear."""
        parser = self.cli.build_parser()
        self.assertTrue("queue" in parser.format_help())
        with self.assertRaises(SystemExit) as q_help:
            parser.parse_args(["queue", "--help"])
        self.assertEqual(q_help.exception.code, 0)

        root = self.ws_root.resolve()
        self.store.register_or_update_sprint(
            self._manifest("ACT-TODO", "Active Todo"),
            session_id="sess_q1",
            tab_id=10,
            chat_scope="/app/c_q1",
            status="RUNNING",
        )
        seed_a = root / "seed_common.json"
        seed_a.write_text(
            json.dumps(
                {
                    "sprint_id": "Q-COMMON",
                    "title": "Common Seed",
                    "target_projects": ["core"],
                    "prompt": "Inspect common.",
                }
            ),
            encoding="utf-8",
        )
        for sub in ("bin", "data", "docs", "lib", "tests"):
            (root / "qs" / sub).mkdir(parents=True, exist_ok=True)
        seed_b = root / "seed_qs.json"
        seed_b.write_text(
            json.dumps(
                {
                    "sprint_id": "Q-QS",
                    "title": "Disjoint QS Seed",
                    "target_projects": ["qs"],
                    "prompt": "Inspect qs.",
                }
            ),
            encoding="utf-8",
        )

        out_add1 = io.StringIO()
        self.assertEqual(
            self.cli.main(
                ["--projects-root", str(root), "queue", "add", str(seed_a), "--estimated-5h-pct", "6.0"],
                stdout=out_add1,
            ),
            0,
        )
        self.assertTrue("QUEUE ENQUEUED" in out_add1.getvalue())

        out_add2 = io.StringIO()
        self.assertEqual(
            self.cli.main(
                ["--projects-root", str(root), "--json", "queue", "enqueue", "-f", str(seed_b), "--estimated-5h-pct", "6.0"],
                stdout=out_add2,
            ),
            0,
        )
        self.assertEqual(json.loads(out_add2.getvalue())["item"]["sprint_id"], "Q-QS")

        out_hold = io.StringIO()
        self.assertEqual(
            self.cli.main(
                ["--projects-root", str(root), "--json", "queue", "admit", "--current-5h-pct", "72.0"],
                stdout=out_hold,
            ),
            0,
        )
        hold_data = json.loads(out_hold.getvalue())
        self.assertFalse(hold_data["admitted"])

        out_adm = io.StringIO()
        self.assertEqual(
            self.cli.main(
                ["--projects-root", str(root), "--json", "queue", "admit", "--current-5h-pct", "70.0", "--stage-launch"],
                stdout=out_adm,
            ),
            0,
        )
        adm_data = json.loads(out_adm.getvalue())
        self.assertTrue(adm_data["admitted"])
        self.assertEqual(adm_data["item"]["sprint_id"], "Q-QS")
        self.assertTrue((root / "tasks" / "data" / "pending_sprint_launch.json").is_file())

        out_ls = io.StringIO()
        self.assertEqual(
            self.cli.main(["--projects-root", str(root), "queue", "list", "--current-5h-pct", "70.0"], stdout=out_ls),
            0,
        )
        self.assertTrue("Q-COMMON" in out_ls.getvalue())

        out_rm = io.StringIO()
        self.assertEqual(
            self.cli.main(["--projects-root", str(root), "queue", "remove", "Q-COMMON"], stdout=out_rm),
            0,
        )
        self.assertTrue("QUEUE REMOVED" in out_rm.getvalue())

        out_clr = io.StringIO()
        self.assertEqual(
            self.cli.main(["--projects-root", str(root), "--json", "queue", "clear"], stdout=out_clr),
            0,
        )
        self.assertEqual(json.loads(out_clr.getvalue())["cleared_count"], 0)

    def test_main_steer(self) -> None:
        """Queues, drains .dynamic.md, lists, and clears steering notes via steer subcommand."""
        from mxy import tasks

        help_txt = self.cli.build_parser().format_help()
        self.assertTrue("steer" in help_txt and "`" not in help_txt)
        root = self.ws_root.resolve()
        self.store.register_or_update_sprint(
            self._manifest("STR-CLI", "Steer CLI Sprint"),
            session_id="sess_str",
            tab_id=31,
            chat_scope="/u/1/app/strcli",
            status="RUNNING",
        )
        out_add = io.StringIO()
        rc_add = self.cli.main(
            ["--projects-root", str(root), "--json", "steer", "add", "STR-CLI", "Keep", "patches", "tight"],
            stdout=out_add,
        )
        self.assertEqual(rc_add, 0)
        self.assertEqual(json.loads(out_add.getvalue())["entry"]["text"], "Keep patches tight")

        tasks.SprintSteerQueue(self.paths).dynamicPath("STR-CLI").write_text(
            "Also check flush behavior.\n", encoding="utf-8"
        )
        out_ls = io.StringIO()
        rc_ls = self.cli.main(["--projects-root", str(root), "steer", "list", "STR-CLI"], stdout=out_ls)
        self.assertEqual(rc_ls, 0)
        ls_txt = out_ls.getvalue()
        self.assertTrue("[STEER] STR-CLI pending=2" in ls_txt)
        self.assertTrue("Also check flush behavior." in ls_txt)

        out_clr = io.StringIO()
        rc_clr = self.cli.main(["--projects-root", str(root), "--json", "steer", "clear", "STR-CLI"], stdout=out_clr)
        self.assertEqual(rc_clr, 0)
        self.assertEqual(json.loads(out_clr.getvalue())["cleared_count"], 2)
