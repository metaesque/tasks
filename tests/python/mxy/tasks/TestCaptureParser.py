"""Unit tests for mxy.tasks.CaptureParser including [PATCH], #Symbol [READ], [SPRINT_SEED], & CLI."""

import ast
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
if str(LIB_PYTHON) not in sys.path:
    sys.path.insert(0, str(LIB_PYTHON))

from mxy.tasks.CaptureParser import CaptureParser  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class TestCaptureParser(unittest.TestCase):
    """Verify 5-backtick parsing, PART=k/N, [PATCH], [READ]#Symbol, [ATTACH], [PROBE], & [SPRINT]."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for proj in ("hcip", "tasks", "mail", "chatx"):
            (self.root / proj / "data").mkdir(parents=True, exist_ok=True)
        self.paths = WorkspacePaths(projects_root=self.root)
        self.parser = CaptureParser(self.paths)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_parses_file_part_and_todo(self) -> None:
        payload = (
            "`````text\n"
            "[FILE:tasks/bin/demo.py PART=1/2]\n"
            "x = '[/FILE] inside string'\n"
            "[/FILE:tasks/bin/demo.py]\n\n"
            "[TODO]\n"
            "- [ ] **[T-01]** Test task\n"
            "[/TODO]\n"
            "`````\n"
        )
        blocks, err = self.parser.parse_strict(payload)
        self.assertIsNone(err)
        self.assertEqual(len(blocks["FILE_PART"]), 1)
        self.assertEqual(blocks["FILE_PART"][0][2 : 4], (1, 2))
        self.assertEqual(len(blocks["TODO"]), 1)

    def test_parses_patch_blocks_coexistence_collisions_and_mutual_exclusions(self) -> None:
        ticks5 = chr(96) * 5
        pipe_esc = chr(92) + "vert{}"
        sprint_upd = {"op": "append_manual_actions", "append_manual_actions": ["Restart hodo-serve"]}
        attach_spec = {"target": "new", "files": ["WORKSPACE_INVENTORY.md"], "prompt": "[MED] Next sprint"}
        write_body = (
            "[SPRINT_UPDATE]\n"
            f"{json.dumps(sprint_upd)}\n"
            "[/SPRINT_UPDATE]\n\n"
            "[PATCH:./tasks/lib/python/mxy/tasks/Sample.py]\n"
            "@@ replace Sample.compute\n"
            "def compute(self, x: int " + pipe_esc + " None) -> int:\n"
            "    return (x or 0) + 1\n"
            "[/PATCH:./tasks/lib/python/mxy/tasks/Sample.py]\n\n"
            "[PATCH:chatx/lib/javascript/mxy/chatx/Widget.js]\n"
            "@@ insert_after Widget.mount\n"
            "unmount() {\n  return true;\n}\n"
            "[/PATCH]\n\n"
            "[PATCH:hcip/data/mail/rfq_config.json]\n"
            '{"operations": [{"op": "set", "path": "currency", "value": "CAD"}]}\n'
            "[/PATCH:hcip/data/mail/rfq_config.json]\n\n"
            "[PATCH:tasks/docs/ROADMAP.md]\n"
            "@@ replace Roadmap >> #preamble\n"
            "Updated roadmap preamble.\n\n"
            "@@ replace Roadmap >> Phase 1\n"
            "## Phase 1\n\nUpdated phase 1 body.\n"
            "[/PATCH:tasks/docs/ROADMAP.md]\n\n"
            "[FILE:tasks/tests/python/mxy/tasks/TestNewHelper.py]\n"
            "X = 1\n"
            "[/FILE:tasks/tests/python/mxy/tasks/TestNewHelper.py]\n\n"
            "[TODO]\n- [ ] **[P-01]** Verify surgical patch\n[/TODO]\n"
        )
        res = self.parser.parse_with_quarantine(f"{ticks5}text\n{write_body}{ticks5}\n")
        self.assertTrue(res["ok"], msg=res["error_summary"])
        self.assertEqual(res["fence_category"], "write")
        blocks = res["blocks"]
        self.assertEqual(len(blocks["PATCH"]), 4)
        self.assertEqual(blocks["PATCH"][0][0], "tasks/lib/python/mxy/tasks/Sample.py")
        self.assertIn("int | None", blocks["PATCH"][0][2])
        self.assertEqual(blocks["PATCH"][1][0], "chatx/lib/javascript/mxy/chatx/Widget.js")
        self.assertEqual(blocks["PATCH"][2][0], "hcip/data/mail/rfq_config.json")
        self.assertEqual(blocks["PATCH"][3][0], "tasks/docs/ROADMAP.md")
        self.assertEqual((len(blocks["FILE"]), len(blocks["SPRINT_UPDATE"]), len(blocks["TODO"])), (1, 1, 1))

        legacy_mix = f"{ticks5}text\n{write_body}\n[ATTACH]\n{json.dumps(attach_spec)}\n[/ATTACH]\n{ticks5}\n"
        self.assertFalse(self.parser.parse_with_quarantine(legacy_mix)["ok"])
        hist_res = self.parser.parse_with_quarantine(legacy_mix, allow_historical_replay=True)
        self.assertTrue(hist_res["ok"], msg=hist_res["error_summary"])
        self.assertEqual(len(hist_res["blocks"]["ATTACH"]), 1)

        _, part_err = self.parser.parse_strict(
            f"{ticks5}text\n[PATCH:tasks/lib/a.py PART=1/2]\n@@ replace f\ndef f():\n    pass\n[/PATCH:tasks/lib/a.py]\n{ticks5}"
        )
        self.assertIn("PART=k/N is not supported", part_err or "")
        _, txt_err = self.parser.parse_strict(
            f"{ticks5}text\n[PATCH:tasks/docs/ROADMAP.txt]\n@@ replace Sec\n# Hi\n[/PATCH:tasks/docs/ROADMAP.txt]\n{ticks5}"
        )
        self.assertIn("Unsupported file extension", txt_err or "")
        _, bad_md_err = self.parser.parse_strict(
            f"{ticks5}text\n[PATCH:tasks/docs/ROADMAP.md]\n@@ replace #preamble\nBad root preamble\n[/PATCH:tasks/docs/ROADMAP.md]\n{ticks5}"
        )
        self.assertIn("Invalid Markdown section hunks", bad_md_err or "")

        bad_hunk_res = self.parser.parse_with_quarantine(
            f"{ticks5}text\n[PATCH:tasks/lib/a.py]\n@@ bogus_op Foo\ndef Foo():\n    pass\n[/PATCH:tasks/lib/a.py]\n{ticks5}"
        )
        self.assertFalse(bad_hunk_res["ok"])
        self.assertIsNotNone(bad_hunk_res["raw_patch_blocks"][0]["error"])
        _, bad_json_patch_err = self.parser.parse_strict(
            f'{ticks5}text\n[PATCH:hcip/data/cfg.json]\n{{"not_operations": []}}\n[/PATCH:hcip/data/cfg.json]\n{ticks5}'
        )
        self.assertIsNotNone(bad_json_patch_err)

        _, coll_err = self.parser.parse_strict(
            f"{ticks5}text\n[FILE:tasks/lib/a.py]\ndef f():\n    return 1\n[/FILE:tasks/lib/a.py]\n"
            f"[PATCH:./tasks/lib/a.py]\n@@ replace f\ndef f():\n    return 2\n[/PATCH:./tasks/lib/a.py]\n{ticks5}"
        )
        self.assertIn("same file", coll_err or "")

        valid_single_patch = "[PATCH:tasks/lib/a.py]\n@@ replace f\ndef f():\n    return 2\n[/PATCH:tasks/lib/a.py]"
        for forbidden_companion in (
            "[PROBE]\ncmd: git status -sb\n[/PROBE]",
            "[READ]\nMakefile\n[/READ]",
            '[SPRINT]\n{"sprint_id":"s1","title":"T","target_projects":["tasks"],"objective":"Go"}\n[/SPRINT]',
        ):
            _, mix_err = self.parser.parse_strict(f"{ticks5}text\n{forbidden_companion}\n\n{valid_single_patch}\n{ticks5}")
            self.assertIsNotNone(mix_err)

        _, _, cli_mix_err = self.parser.parse_sprint_launch_text(
            f'{ticks5}text\n[SPRINT]\n{{"sprint_id":"s1","title":"T","target_projects":["tasks"],"objective":"Go"}}\n[/SPRINT]\n{valid_single_patch}\n{ticks5}'
        )
        self.assertIsNotNone(cli_mix_err)

    def test_parse_strict_append_and_collisions(self) -> None:
        ticks5 = "\x60" * 5
        valid_append = (
            f"{ticks5}text\n" "[APPEND:tasks/docs/CHANGELOG.md]\n" "## v1.13.11\n\n"
            "- Added lock-safe APPEND channel.\n" "[/APPEND:tasks/docs/CHANGELOG.md]\n\n"
            "[APPEND:tasks/data/events.jsonl]\n" '{"seq": 1, "status": "ok"}\n' "[/APPEND]\n\n"
            "[FILE:tasks/tests/python/mxy/tasks/TestLiteralAppendInCode.py]\n"
            'SAMPLE = "[APPEND:tasks/lib/python/mxy/tasks/Fake.py]\\nx=1\\n[/APPEND]"\n'
            "[/FILE:tasks/tests/python/mxy/tasks/TestLiteralAppendInCode.py]\n" f"{ticks5}\n"
        )
        blocks, err = self.parser.parse_strict(valid_append)
        self.assertIsNone(err)
        self.assertEqual(len(blocks["APPEND"]), 2)
        self.assertEqual(blocks["APPEND"][0][0], "tasks/docs/CHANGELOG.md")
        self.assertEqual(blocks["APPEND"][1][0], "tasks/data/events.jsonl")
        self.assertEqual(len(blocks["FILE"]), 1)

        for disallowed_rel in (
            "tasks/lib/python/mxy/tasks/Foo.py",
            "chatx/lib/javascript/mxy/chatx/Bar.js",
            "hcip/data/cfg.json",
        ):
            _, redir_err = self.parser.parse_strict(
                f"{ticks5}text\n[APPEND:{disallowed_rel}]\nx = 1\n[/APPEND:{disallowed_rel}]\n{ticks5}"
            )
            self.assertIsNotNone(redir_err)
            self.assertIn(f"[PATCH:{disallowed_rel}]", redir_err or "")

        _, file_coll_err = self.parser.parse_strict(
            f"{ticks5}text\n" "[FILE:tasks/docs/NOTES.md]\n# Notes\n[/FILE:tasks/docs/NOTES.md]\n"
            "[APPEND:./tasks/docs/NOTES.md]\n## Tail\n[/APPEND:./tasks/docs/NOTES.md]\n" f"{ticks5}"
        )
        self.assertIsNotNone(file_coll_err)
        self.assertIn("same file", file_coll_err or "")

        _, patch_coll_err = self.parser.parse_strict(
            f"{ticks5}text\n"
            "[PATCH:tasks/docs/NOTES.md]\n@@ replace Notes\n# Notes\n\nBody.\n[/PATCH:tasks/docs/NOTES.md]\n"
            "[APPEND:tasks/docs/NOTES.md]\n## Tail\n[/APPEND:tasks/docs/NOTES.md]\n" f"{ticks5}"
        )
        self.assertIsNotNone(patch_coll_err)
        self.assertIn("same file", patch_coll_err or "")

        _, unclosed_err = self.parser.parse_strict(
            f"{ticks5}text\n[APPEND:tasks/docs/NOTES.md]\n## Tail\n{ticks5}"
        )
        self.assertIsNotNone(unclosed_err)
        self.assertIn("Unclosed [APPEND:tasks/docs/NOTES.md]", unclosed_err or "")

    def test_parse_strict_append_mixing_guards(self) -> None:
        ticks5 = "\x60" * 5
        append_blk = "[APPEND:tasks/data/log.txt]\nentry 1\n[/APPEND:tasks/data/log.txt]"
        for companion in (
            "[PROBE]\ncmd: git status -sb\n[/PROBE]",
            "[READ]\nAGENTS.md\n[/READ]",
            '[SPRINT]\n{"sprint_id":"s1","title":"T","target_projects":["tasks"],"objective":"Go"}\n[/SPRINT]',
        ):
            _, mix_err = self.parser.parse_strict(
                f"{ticks5}text\n{companion}\n\n{append_blk}\n{ticks5}"
            )
            self.assertIsNotNone(mix_err, msg=f"Expected mixing error for {companion}")

    def test_parses_probe_and_enforces_mutual_exclusion_with_file_json_and_attach(self) -> None:
        probe_only = (
            "`````text\n"
            "[PROBE]\n"
            "# H1: Check listening port\n"
            "cwd: tasks\n"
            "cmd: lsof -nP -iTCP:8766\n"
            "ask: Confirm whether the HUD dot is green\n"
            "[/PROBE]\n"
            "`````\n"
        )
        blocks, err = self.parser.parse_strict(probe_only)
        self.assertIsNone(err)
        self.assertEqual(len(blocks["PROBE"]), 1)
        self.assertIn("cmd: lsof", blocks["PROBE"][0])

        mixed_payload = (
            "`````text\n"
            "[PROBE]\n"
            "cmd: git status -sb\n"
            "[/PROBE]\n\n"
            "[FILE:tasks/bin/demo.py]\n"
            "x = 1\n"
            "[/FILE:tasks/bin/demo.py]\n"
            "`````\n"
        )
        _, mix_err = self.parser.parse_strict(mixed_payload)
        self.assertIsNotNone(mix_err)
        self.assertIn("Zero Blind Patching", mix_err or "")

        mixed_attach = (
            "`````text\n"
            "[PROBE]\n"
            "cmd: git status -sb\n"
            "[/PROBE]\n\n"
            "[ATTACH]\n"
            '{"target": "new", "files": ["@bundle:tasks"], "prompt": "[MED] Next"}\n'
            "[/ATTACH]\n"
            "`````\n"
        )
        _, attach_mix_err = self.parser.parse_strict(mixed_attach)
        self.assertIsNotNone(attach_mix_err)

    def test_parse_strict_exec_and_exclusions(self) -> None:
        ticks5 = chr(96) * 5
        exec_only = (
            f"{ticks5}text\n[EXEC]\n# Human-triggered smoke check\ncwd: tasks\n"
            f"python3 bin/demo_exec.py | head -n 5\n[/EXEC]\n{ticks5}\n"
        )
        blocks_e, err_e = self.parser.parse_strict(exec_only)
        self.assertIsNone(err_e)
        self.assertEqual(blocks_e["EXEC"][0]["cwd"], "tasks")
        self.assertEqual(blocks_e["EXEC"][0]["command"], "python3 bin/demo_exec.py | head -n 5")

        exec_with_file = (
            f"{ticks5}text\n[FILE:tasks/bin/demo_exec.py]\nVAL = 7\n[/FILE:tasks/bin/demo_exec.py]\n\n"
            '[RFQ:hcip]\n{"replies_to_stage": []}\n[/RFQ:hcip]\n\n'
            f"[EXEC]\ncwd: tasks\npython3 bin/demo_exec.py | head -n 5\n[/EXEC]\n{ticks5}\n"
        )
        _, live_mix_err = self.parser.parse_strict(exec_with_file)
        self.assertTrue("Single-category Mode B fence" in (live_mix_err or ""))
        blocks_h, err_h = self.parser.parse_strict(exec_with_file, allow_historical_replay=True)
        self.assertIsNone(err_h)
        self.assertEqual((len(blocks_h["FILE"]), len(blocks_h["RFQ"]), len(blocks_h["EXEC"])), (1, 1, 1))

        for forbidden_companion in (
            "[READ]\nAGENTS.md\n[/READ]",
            "[PROBE]\ncmd: git status -sb\n[/PROBE]",
            '[SPRINT]\n{"sprint_id":"s-ex","title":"Ex","target_projects":["tasks"],"objective":"Go"}\n[/SPRINT]',
        ):
            _, mix_err = self.parser.parse_strict(
                f"{ticks5}text\n{forbidden_companion}\n\n[EXEC]\necho hi\n[/EXEC]\n{ticks5}",
                allow_historical_replay=True,
            )
            self.assertIsNotNone(mix_err, msg=f"Expected rejection for {forbidden_companion}")

        _, empty_exec_err = self.parser.parse_strict(f"{ticks5}text\n[EXEC]\n# comment only\n[/EXEC]\n{ticks5}")
        self.assertIsNotNone(empty_exec_err)
        _, escape_cwd_err = self.parser.parse_strict(f"{ticks5}text\n[EXEC]\ncwd: ../outside\nls\n[/EXEC]\n{ticks5}")
        self.assertIsNotNone(escape_cwd_err)

    def test_parses_read_channel_symbol_slices_formats_caps_traversal_and_probe_coexistence(
        self,
    ) -> None:
        ticks5 = "\x60" * 5
        read_and_probe = (
            f"{ticks5}text\n"
            "[READ]\n"
            "# Inspect root inventory, code symbols, and Markdown subsections\n"
            "- `./WORKSPACE_INVENTORY.md`\n"
            "* tasks/lib/python/mxy/tasks/CaptureParser.py#CaptureParser.parse_strict\n"
            "1. `./chatx/lib/javascript/mxy/chatx/SprintController.js#SprintController.resume`\n"
            "- config/SPRINTS_BACKLOG.md#MetaClaw Backlog >>  3. Active Roadmap >> Sprint 6\n"
            "- config/SPRINTS_BACKLOG.md#MetaClaw Backlog >> #preamble\n"
            "Makefile\n"
            "Makefile\n"
            "[/READ]\n\n"
            "[PROBE]\n"
            "cmd: git status -sb\n"
            "[/PROBE]\n"
            f"{ticks5}\n"
        )
        blocks, err = self.parser.parse_strict(read_and_probe)
        self.assertIsNone(err)
        self.assertEqual(
            blocks["READ"], [ "WORKSPACE_INVENTORY.md",
            "tasks/lib/python/mxy/tasks/CaptureParser.py#CaptureParser.parse_strict",
            "chatx/lib/javascript/mxy/chatx/SprintController.js#SprintController.resume",
            "config/SPRINTS_BACKLOG.md#MetaClaw Backlog >> 3. Active Roadmap >> Sprint 6",
            "config/SPRINTS_BACKLOG.md#MetaClaw Backlog >> #preamble", "Makefile", ]
        )
        self.assertEqual(len(blocks["PROBE"]), 1)

        json_list_read = (
            f"{ticks5}text\n[READ]\n" '["AGENTS.md", "./tasks/bin/sync_todos.py#build_parser"]\n'
            f"[/READ]\n{ticks5}\n"
        )
        blocks_jl, err_jl = self.parser.parse_strict(json_list_read)
        self.assertIsNone(err_jl)
        self.assertEqual(blocks_jl["READ"], ["AGENTS.md", "tasks/bin/sync_todos.py#build_parser"])

        json_obj_read = (
            f"{ticks5}text\n[READ]\n"
            '{"files": ["hcip/data/meta_operations_manual.md", "hcip/docs/AGENTS.md"]}\n'
            f"[/READ]\n{ticks5}\n"
        )
        blocks_jo, err_jo = self.parser.parse_strict(json_obj_read)
        self.assertIsNone(err_jo)
        self.assertEqual(blocks_jo["READ"], ["AGENTS.md", "hcip/docs/AGENTS.md"])

        for bad_sym_read in (
            "tasks/docs/ROADMAP.txt#SomeHeading",
            "tasks/docs/INTERFACE.md##preamble",
            "hcip/data/cfg.json#operations",
            "tasks/lib/a.py#bad..sym",
            "tasks/lib/a.py#A#B",
            "tasks/lib/a.py#",
        ):
            _, sym_err = self.parser.parse_strict(
                f"{ticks5}text\n[READ]\n{bad_sym_read}\n[/READ]\n{ticks5}"
            )
            self.assertIsNotNone(sym_err, msg=f"Expected error for {bad_sym_read!r}")

        twenty_four_lines = "\n".join(f"tasks/lib/mod_{i}.py" for i in range(24))
        b_24, err_24 = self.parser.parse_strict(
            f"{ticks5}text\n[READ]\n{twenty_four_lines}\n[/READ]\n{ticks5}"
        )
        self.assertIsNone(err_24)
        self.assertEqual(len(b_24["READ"]), 24)

        twenty_five_lines = "\n".join(f"tasks/lib/mod_{i}.py" for i in range(25))
        _, err_25 = self.parser.parse_strict(
            f"{ticks5}text\n[READ]\n{twenty_five_lines}\n[/READ]\n{ticks5}"
        )
        self.assertIsNotNone(err_25)
        self.assertIn("24", err_25 or "")

        _, empty_err = self.parser.parse_strict(
            f"{ticks5}text\n[READ]\n# only comment\n[/READ]\n{ticks5}"
        )
        self.assertIsNotNone(empty_err)

        _, trav_err = self.parser.parse_strict(
            f"{ticks5}text\n[READ]\n../outside.py#secret_fn\n[/READ]\n{ticks5}"
        )
        self.assertIsNotNone(trav_err)

        _, mix_file_err = self.parser.parse_strict(
            f"{ticks5}text\n[READ]\nMakefile\n[/READ]\n"
            f"[FILE:tasks/bin/demo.py]\nx = 1\n[/FILE:tasks/bin/demo.py]\n{ticks5}"
        )
        self.assertIsNotNone(mix_file_err)
        self.assertIn("Zero Blind Patching", mix_file_err or "")

    def test_split_read_spec_line_ranges(self) -> None:
        from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier

        ticks5 = "\x60" * 5
        payload = (
            f"{ticks5}text\n" "[READ:./hcip/data/cfg.json#L3-12]\n" "[READ]\n"
            "- tasks/docs/ROADMAP.txt#L1-L20\n" "- tasks/docs/ROADMAP.txt#L1-20\n" "- Makefile#L5-5\n"
            "- tasks/lib/python/mxy/tasks/CaptureParser.py#L10-25\n" "- AGENTS.md#L2-L8\n" "[/READ]\n"
            f"{ticks5}\n"
        )
        blocks, err = self.parser.parse_strict(payload)
        self.assertIsNone(err)
        self.assertEqual(
            blocks["READ"], [ "hcip/data/cfg.json#L3-L12", "tasks/docs/ROADMAP.txt#L1-L20",
            "Makefile#L5-L5", "tasks/lib/python/mxy/tasks/CaptureParser.py#L10-L25",
            "AGENTS.md#L2-L8", ]
        )

        for bad_range in (
            "tasks/docs/ROADMAP.txt#L0-L5",
            "tasks/docs/ROADMAP.txt#L9-L4",
            "AGENTS.md#L12-L4",
            "AGENTS.md#L4-bad",
            "chatx/data/icon.png#L1-L5",
        ):
            _, r_err = self.parser.parse_strict(
                f"{ticks5}text\n[READ]\n{bad_range}\n[/READ]\n{ticks5}"
            )
            self.assertIsNotNone(r_err, msg=f"Expected rejection for {bad_range}")

        verifier = OoGranularityVerifier(PROJECT_ROOT.parent)
        parser_src = PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "CaptureParser.py"
        self.assertEqual(verifier.verify_file(parser_src), [])

    def test_parse_strict_markers(self) -> None:
        """Allow 0-byte [FILE:...] payloads on .gitkeep and __init__.py while rejecting others."""
        ok_raw = (
            "[FILE:tasks/data/keep_dir/.gitkeep]\n" "[/FILE:tasks/data/keep_dir/.gitkeep]\n"
            "[FILE:tasks/lib/python/mxy/tasks/pkg/__init__.py]\n"
            "[/FILE:tasks/lib/python/mxy/tasks/pkg/__init__.py]\n"
        )
        blocks, err = self.parser.parse_strict(ok_raw)
        self.assertIsNone(err)
        self.assertEqual(len(blocks["FILE"]), 2)
        self.assertEqual(blocks["FILE"][0][0], "tasks/data/keep_dir/.gitkeep")
        self.assertEqual(blocks["FILE"][0][2], "")
        self.assertEqual(blocks["FILE"][1][0], "tasks/lib/python/mxy/tasks/pkg/__init__.py")
        self.assertEqual(blocks["FILE"][1][2], "")

        bad_raw = "[FILE:tasks/lib/python/mxy/tasks/EmptyMod.py]\n[/FILE:tasks/lib/python/mxy/tasks/EmptyMod.py]\n"
        _, bad_err = self.parser.parse_strict(bad_raw)
        self.assertIsNotNone(bad_err)
        self.assertTrue("Empty file payload" in (bad_err or ""))

    def test_parse_strict_email(self) -> None:
        """Verify EMAIL_READ discovery coexistence and human-gated EMAIL_DRAFT isolation."""
        t5 = chr(96) * 5
        read_blk = '[EMAIL_READ]\n{"query": "from:alice@example.com", "max_messages": 5}\n[/EMAIL_READ]'
        draft_blk = '[EMAIL_DRAFT]\n{"to": ["a@example.com"], "subject": "Re: Hi", "body_md": "Thanks."}\n[/EMAIL_DRAFT]'

        res_r = self.parser.parse_with_quarantine(f"{t5}text\n{read_blk}\n{t5}\n")
        self.assertTrue(res_r["ok"], msg=res_r["error_summary"])
        self.assertEqual(res_r["fence_category"], "discovery")
        self.assertEqual(len(res_r["blocks"]["EMAIL_READ"]), 1)

        res_co = self.parser.parse_with_quarantine(f"{t5}text\n[READ]\nMakefile\n[/READ]\n{read_blk}\n{t5}\n")
        self.assertTrue(res_co["ok"], msg=res_co["error_summary"])
        self.assertEqual(res_co["fence_category"], "discovery")
        self.assertEqual((len(res_co["blocks"]["READ"]), len(res_co["blocks"]["EMAIL_READ"])), (1, 1))

        res_d = self.parser.parse_with_quarantine(f"{t5}text\n{draft_blk}\n{t5}\n")
        self.assertTrue(res_d["ok"], msg=res_d["error_summary"])
        self.assertEqual(res_d["fence_category"], "email_draft")
        self.assertEqual(len(res_d["blocks"]["EMAIL_DRAFT"]), 1)

        res_df = self.parser.parse_with_quarantine(
            f"{t5}text\n[FILE:tasks/data/x.txt]\nhi\n[/FILE:tasks/data/x.txt]\n{draft_blk}\n{t5}\n"
        )
        self.assertFalse(res_df["ok"])
        self.assertTrue("Human-gated email staging" in (res_df["error_summary"] or ""))

        res_dr = self.parser.parse_with_quarantine(f"{t5}text\n{read_blk}\n{draft_blk}\n{t5}\n")
        self.assertFalse(res_dr["ok"])
        self.assertTrue("Zero Blind Patching" in (res_dr["error_summary"] or ""))

    def test_parses_attach_alongside_file_and_rejects_traversal_or_bad_shorthand(self) -> None:
        ticks5 = chr(96) * 5
        attach_spec = {
            "target": "new", "mode": "auto", "pack_name": "next_task_pack.txt",
            "gear": "med", "auto_send": False,
            "files": ["WORKSPACE_INTERFACE.md", "@bundle_all:mail", "@data:hcip", "hcip/data/mail/rfq_config.json"],
            "prompt": "[MED]\nExecute Batch 1...",
        }
        standalone_attach = f"{ticks5}text\n[ATTACH]\n{json.dumps(attach_spec, indent=2)}\n[/ATTACH]\n{ticks5}\n"
        b_only, err_only = self.parser.parse_strict(standalone_attach)
        self.assertIsNone(err_only)
        self.assertEqual(len(b_only["ATTACH"]), 1)

        combined = (
            f"{ticks5}text\n[FILE:hcip/data/mail/rfq_config.json]\n"
            '{"project_slug": "hcip"}\n[/FILE:hcip/data/mail/rfq_config.json]\n\n'
            "[TODO]\n- [ ] **[ATT-01]** Verify attach pipeline\n[/TODO]\n\n"
            f"[ATTACH]\n{json.dumps(attach_spec, indent=2)}\n[/ATTACH]\n{ticks5}\n"
        )
        _, live_err = self.parser.parse_strict(combined)
        self.assertTrue("Single-category Mode B fence" in (live_err or ""))
        blocks, err = self.parser.parse_strict(combined, allow_historical_replay=True)
        self.assertIsNone(err)
        self.assertEqual((len(blocks["FILE"]), len(blocks["TODO"]), len(blocks["ATTACH"])), (1, 1, 1))

        for bad_attach in (
            '{"files": ["../escape.txt"], "prompt": "hi"}',
            '{"files": ["@bundle:nonexistent_proj"], "prompt": "hi"}',
            '{"pack_name": "../bad.txt", "files": ["@bundle:tasks"]}',
            '{"mode": "individual", "files": ["hcip/a1.md","hcip/a2.md","hcip/a3.md","hcip/a4.md","hcip/a5.md","hcip/a6.md","hcip/a7.md","hcip/a8.md","hcip/a9.md","hcip/a10.md"]}',
        ):
            _, bad_err = self.parser.parse_strict(f"{ticks5}text\n[ATTACH]\n{bad_attach}\n[/ATTACH]\n{ticks5}")
            self.assertIsNotNone(bad_err)

    def test_collects_all_syntax_errors_across_multiple_files_and_extracts_quarantine_candidates(
        self,
    ) -> None:
        multi_bad = (
            "`````text\n"
            "[FILE:mail/lib/python/mxy/mail/CleanMod.py]\n"
            "CLEAN_CONST = 42\n"
            "[/FILE:mail/lib/python/mxy/mail/CleanMod.py]\n\n"
            "[FILE:hcip/data/mail/rfq_config.json]\n"
            "{\n"
            '  "project_slug": "hcip",\n'
            '  "bad_rule": "contains unescaped "Ph.D." quotes"\n'
            "}\n"
            "[/FILE:hcip/data/mail/rfq_config.json]\n\n"
            "[FILE:tasks/lib/python/mxy/tasks/BrokenMod.py]\n"
            "x = 1\n"
            "def broken(:\n"
            "    return x\n"
            "[/FILE:tasks/lib/python/mxy/tasks/BrokenMod.py]\n\n"
            "[TODO]\n"
            "- [ ] **[Q-01]** Preserve companion TODO\n"
            "[/TODO]\n"
            "`````\n"
        )
        res = self.parser.parse_with_quarantine(multi_bad)
        self.assertFalse(res["ok"])
        self.assertEqual(len(res["errors"]), 2)
        self.assertEqual(res["errors"][0]["rel_path"], "hcip/data/mail/rfq_config.json")
        self.assertEqual(res["errors"][0]["line"], 3)
        self.assertEqual(res["errors"][1]["rel_path"], "tasks/lib/python/mxy/tasks/BrokenMod.py")
        self.assertEqual(res["errors"][1]["line"], 2)
        self.assertEqual(len(res["quarantine_files"]), 3)
        self.assertEqual(len(res["blocks"]["TODO"]), 1)
        self.assertIn("2 validation errors found", res["error_summary"] or "")
        self.assertFalse(self.parser.is_candidate_download("gemini-code (4).txt.quarantined"))

    def test_parses_sprint_manifest_seed_context_manual_actions_and_turn0_mutual_exclusion(
        self,
    ) -> None:
        self.assertEqual(CaptureParser.DEFAULT_MAX_DISCOVERY_TURNS, 1)
        manifest = {
            "sprint_id": "sprint-demo-1",
            "title": "Demo Safe-Branch Sprint",
            "target_projects": ["core", "tasks", "core"],
            "max_discovery_turns": 8,
            "context_files": ["./WORKSPACE_INVENTORY.md", "tasks/bin/sync_todos.py"],
            "manual_actions": [
                "Restart hodo-serve", { "label": "Rebuild bundles",
                "cmd": "python3 tasks/bin/bundle_project.py --all", "details": "Refresh inventories",
                }
            ],
            "batches": [
                {
                    "id": "1A",
                    "title": "Common Loader",
                    "gear": "[med]",
                    "expected_files": [
                        "./core/package.json",
                        "core/lib/python/mxy/core/workspace/PromptLoader.py",
                    ],
                    "run_tests": True,
                    "prompt": "Implement PromptLoader and unit tests.",
                },
                {
                    "id": "1B",
                    "title": "Todo Parser",
                    "gear": "HIGH",
                    "expected_files": ["tasks/lib/python/mxy/tasks/CaptureParser.py"],
                    "prompt": "Implement CaptureParser extensions.",
                },
            ],
        }
        turn0_payload = f"`````text\n[SPRINT]\n{json.dumps(manifest, indent=2)}\n[/SPRINT]\n`````\n"
        blocks, err = self.parser.parse_strict(turn0_payload)
        self.assertIsNone(err)
        self.assertEqual(len(blocks["SPRINT"]), 1)
        parsed_m = blocks["SPRINT"][0]
        self.assertEqual(parsed_m["target_projects"], ["core", "tasks"])
        self.assertEqual(parsed_m["max_discovery_turns"], 3)
        self.assertEqual(
            parsed_m["context_files"], ["WORKSPACE_INVENTORY.md", "tasks/bin/sync_todos.py"]
        )
        self.assertEqual(len(parsed_m["manual_actions"]), 2)
        self.assertEqual(parsed_m["batches"][0]["gear"], "MED")
        self.assertEqual(parsed_m["batches"][0]["expected_files"][0], "core/package.json")

        default_disc_manifest = dict(manifest)
        default_disc_manifest.pop("max_discovery_turns", None)
        def_m, def_err = self.parser.validate_sprint_manifest(json.dumps(default_disc_manifest))
        self.assertIsNone(def_err)
        self.assertIsNotNone(def_m)
        self.assertEqual((def_m or {})["max_discovery_turns"], 1)

        seed_obj = {
            "sprint_id": "sprint-seed-2", "title": "Stage-0 Seed Sprint",
            "target_projects": ["tasks", "chatx"],
            "objective": "Inspect inventories via [READ] and emit [SPRINT].",
            "autonomy_mode": "MANUAL", "context_files": ["WORKSPACE_INVENTORY.md"],
            "manual_actions": ["Reload unpacked GemX extension"]
        }
        seed_blocks, seed_err = self.parser.parse_strict(
            f"`````text\n[SPRINT]\n{json.dumps(seed_obj)}\n[/SPRINT]\n`````"
        )
        self.assertIsNone(seed_err)
        self.assertEqual(len(seed_blocks["SPRINT"]), 0)
        self.assertEqual(len(seed_blocks["SPRINT_SEED"]), 1)
        self.assertEqual(seed_blocks["SPRINT_SEED"][0]["gear"], "HIGH")
        self.assertEqual(seed_blocks["SPRINT_SEED"][0]["autonomy_mode"], "manual")
        self.assertEqual(seed_blocks["SPRINT_SEED"][0]["max_discovery_turns"], 1)

        mixed_code = (
            f"`````text\n[SPRINT]\n{json.dumps(manifest)}\n[/SPRINT]\n\n"
            "[FILE:tasks/bin/demo.py]\nx = 1\n[/FILE:tasks/bin/demo.py]\n`````\n"
        )
        _, mix_err = self.parser.parse_strict(mixed_code)
        self.assertIsNotNone(mix_err)
        self.assertIn("Turn-0 Zero-Code Planning", mix_err or "")

        _, mix_read_err = self.parser.parse_strict(
            f"`````text\n[SPRINT]\n{json.dumps(seed_obj)}\n[/SPRINT]\n[READ]\nMakefile\n[/READ]\n`````"
        )
        self.assertIsNotNone(mix_read_err)

        dup_m = json.loads(json.dumps(manifest))
        dup_m["batches"][1]["id"] = "1a"
        _, dup_err = self.parser.parse_strict(
            f"`````text\n[SPRINT]\n{json.dumps(dup_m)}\n[/SPRINT]\n`````"
        )
        self.assertIsNotNone(dup_err)

        bad_gear_m = json.loads(json.dumps(manifest))
        bad_gear_m["batches"][0]["gear"] = "NONE"
        _, gear_err = self.parser.parse_strict(
            f"`````text\n[SPRINT]\n{json.dumps(bad_gear_m)}\n[/SPRINT]\n`````"
        )
        self.assertIsNotNone(gear_err)

        bad_path_m = json.loads(json.dumps(manifest))
        bad_path_m["batches"][0]["expected_files"] = ["../outside.py"]
        _, path_err = self.parser.parse_strict(
            f"`````text\n[SPRINT]\n{json.dumps(bad_path_m)}\n[/SPRINT]\n`````"
        )
        self.assertIsNotNone(path_err)

        bad_ctx_m = json.loads(json.dumps(manifest))
        bad_ctx_m["context_files"] = ["../escape.md"]
        _, ctx_err = self.parser.parse_strict(
            f"`````text\n[SPRINT]\n{json.dumps(bad_ctx_m)}\n[/SPRINT]\n`````"
        )
        self.assertIsNotNone(ctx_err)

        bad_disc_m = json.loads(json.dumps(manifest))
        bad_disc_m["max_discovery_turns"] = True
        _, disc_err = self.parser.parse_strict(
            f"`````text\n[SPRINT]\n{json.dumps(bad_disc_m)}\n[/SPRINT]\n`````"
        )
        self.assertIsNotNone(disc_err)

    def test_rejects_invalid_batch_ids_and_guards_compiled_regex_method_calls(self) -> None:
        bad_batch_manifest = {
            "sprint_id": "sprint-bad-batch", "title": "Invalid Batch ID",
            "target_projects": ["tasks"], "batches": [ { "id": "bad batch/id!", "title": "Bad",
            "gear": "MED", "expected_files": ["tasks/bin/sync_todos.py"], "prompt": "Fix", } ]
        }
        parsed, err = self.parser.validate_sprint_manifest(json.dumps(bad_batch_manifest))
        self.assertIsNone(parsed)
        self.assertIn("'id' must match", err or "")

        valid_re_methods = set(dir(re.compile("")))
        src_path = PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "CaptureParser.py"
        tree = ast.parse(src_path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                owner = node.func.value
                if isinstance(owner, ast.Attribute) and owner.attr.endswith("_RE"):
                    self.assertIn(
                        node.func.attr, valid_re_methods, msg=(
                        f"Invalid re.Pattern method {owner.attr}.{node.func.attr}() "
                        f"at line {node.lineno}" )
                    )

    def test_parses_sprint_update_alongside_files_and_standalone_append_manual_actions(
        self,
    ) -> None:
        split_upd = {
            "op": "split_current",
            "reason": "Keep turn output below 85 KB",
            "current_batch": {
                "id": "3A", "title": "Controller Only",
                "expected_files": ["./chatx/lib/javascript/mxy/chatx/SprintController.js"]
            },
            "insert_batches": [
                { "id": "3B", "title": "Renderer Only", "gear": "MED",
                "expected_files": ["chatx/lib/javascript/mxy/chatx/SprintHudRenderer.js"],
                "run_tests": True, "prompt": "Implement SprintHudRenderer and unit tests.", }
            ],
            "append_manual_actions": [{"title": "Reload GemX", "command": "chrome://extensions"}],
        }
        batch_turn = (
            "`````text\n"
            "[SPRINT_UPDATE]\n"
            f"{json.dumps(split_upd, indent=2)}\n"
            "[/SPRINT_UPDATE]\n\n"
            "[FILE:chatx/lib/javascript/mxy/chatx/SprintController.js]\n"
            "export class SprintController {}\n"
            "[/FILE:chatx/lib/javascript/mxy/chatx/SprintController.js]\n"
            "`````\n"
        )
        blocks, err = self.parser.parse_strict(batch_turn)
        self.assertIsNone(err)
        self.assertEqual(len(blocks["SPRINT_UPDATE"]), 1)
        self.assertEqual(len(blocks["FILE"]), 1)
        self.assertEqual(
            blocks["SPRINT_UPDATE"][0]["current_batch"]["expected_files"],
            ["chatx/lib/javascript/mxy/chatx/SprintController.js"],
        )
        self.assertEqual(len(blocks["SPRINT_UPDATE"][0]["append_manual_actions"]), 1)

        standalone_upd = {
            "reason": "Post-sprint restart reminder",
            "append_manual_actions": ["Restart hodo-serve daemon"],
        }
        b_sa, err_sa = self.parser.parse_strict(
            f"`````text\n[SPRINT_UPDATE]\n{json.dumps(standalone_upd)}\n[/SPRINT_UPDATE]\n`````"
        )
        self.assertIsNone(err_sa)
        self.assertEqual(b_sa["SPRINT_UPDATE"][0]["op"], "append_manual_actions")

        _, probe_mix_err = self.parser.parse_strict(
            f"`````text\n[PROBE]\ncmd: ls\n[/PROBE]\n[SPRINT_UPDATE]\n{json.dumps(split_upd)}\n[/SPRINT_UPDATE]\n`````"
        )
        self.assertIsNotNone(probe_mix_err)

        self_repeat_split = json.loads(json.dumps(split_upd))
        self_repeat_split["insert_batches"][0]["id"] = "3a"
        b_self, self_err = self.parser.parse_strict(
            f"`````text\n[SPRINT_UPDATE]\n{json.dumps(self_repeat_split)}\n[/SPRINT_UPDATE]\n`````"
        )
        self.assertIsNone(self_err)
        self.assertEqual(b_self["SPRINT_UPDATE"][0]["insert_batches"], [])
        self.assertEqual(
            b_self["SPRINT_UPDATE"][0]["current_batch"]["expected_files"], [
            "chatx/lib/javascript/mxy/chatx/SprintController.js",
            "chatx/lib/javascript/mxy/chatx/SprintHudRenderer.js", ]
        )

        empty_split = json.loads(json.dumps(split_upd))
        empty_split["insert_batches"] = []
        _, empty_split_err = self.parser.parse_strict(
            f"`````text\n[SPRINT_UPDATE]\n{json.dumps(empty_split)}\n[/SPRINT_UPDATE]\n`````"
        )
        self.assertIsNotNone(empty_split_err)

    def test_sync_todos_cli_sprint_queue_and_no_ingest_inventory_refresh(self) -> None:
        """Verify CLI --sprint seed/manifest launch queueing and --no-ingest refresh."""
        for proj in ("tasks", "hcip"):
            for req in WorkspacePaths.FORMAL_PROJECT_DIRS:
                (self.root / proj / req).mkdir(parents=True, exist_ok=True)
        (self.root / "Makefile").write_text("all:\n\t@true\n", encoding="utf-8")
        (self.root / "tasks" / "bin" / "mini.py").write_text("X = 1\n", encoding="utf-8")
        cli = PROJECT_ROOT / "bin" / "sync_todos.py"

        def run_cli(*args: str) -> subprocess.CompletedProcess[str]:
            return subprocess.run(
                [sys.executable, str(cli), "--projects-root", str(self.root), *args],
                capture_output=True, text=True, check=False,
            )

        seed_file = self.root / "hcip" / "data" / "sprint2_seed.md"
        seed_payload = {
            "sprint_id": "sprint-2-cli", "title": "CLI Queued Seed Sprint",
            "target_projects": ["tasks"],
            "objective": "Verify --sprint launch queue and inventory refresh."
        }
        seed_file.write_text(f"`````text\n[SPRINT]\n{json.dumps(seed_payload, indent=2)}\n[/SPRINT]\n`````\n", encoding="utf-8")
        res_seed = run_cli("--sprint", str(seed_file))
        self.assertEqual(res_seed.returncode, 0, msg=f"{res_seed.stdout}\n{res_seed.stderr}")
        self.assertTrue(self.paths.pending_sprint_launch_path.is_file())
        queued = json.loads(self.paths.pending_sprint_launch_path.read_text(encoding="utf-8"))
        self.assertEqual((queued["kind"], queued["sprint_id"]), ("seed", "sprint-2-cli"))
        self.assertTrue(queued["launch_id"].startswith("launch-sprint-2-cli-"))
        self.assertTrue(self.paths.workspace_inventory_path.is_file())
        self.assertTrue((self.root / "tasks" / "docs" / "INVENTORY.md").is_file())

        manifest_file = self.root / "hcip" / "data" / "full_manifest.json"
        manifest_payload = {
            "sprint_id": "sprint-full-cli", "title": "Full Manifest Launch",
            "target_projects": ["tasks"], "batches": [ { "id": "1", "title": "Mini", "gear": "MED",
            "expected_files": ["tasks/bin/mini.py"], "prompt": "Update mini.py", } ]
        }
        manifest_file.write_text(json.dumps(manifest_payload), encoding="utf-8")
        res_man = run_cli("--sprint", str(manifest_file))
        self.assertEqual(res_man.returncode, 0, msg=f"{res_man.stdout}\n{res_man.stderr}")
        queued_man = json.loads(self.paths.pending_sprint_launch_path.read_text(encoding="utf-8"))
        self.assertEqual((queued_man["kind"], queued_man["sprint_id"]), ("manifest", "sprint-full-cli"))

        (self.root / "tasks" / "bin" / "added_later.py").write_text("Y = 2\n", encoding="utf-8")
        res_no_ing = run_cli("--no-ingest")
        self.assertEqual(res_no_ing.returncode, 0, msg=f"{res_no_ing.stdout}\n{res_no_ing.stderr}")
        self.assertTrue("added_later.py" in self.paths.workspace_inventory_path.read_text(encoding="utf-8"))


class TestCaptureParserRfqDirective(unittest.TestCase):
    """Verify [RFQ] and [RFQ:<project>] promotion plus [JSON] backward compatibility."""

    def test_parses_rfq_bare_and_project_scoped_and_preserves_json_alias(self) -> None:
        import json as _json
        import tempfile as _tempfile
        from pathlib import Path as _Path

        with _tempfile.TemporaryDirectory() as td:
            root = _Path(td).resolve()
            for p in ("hcip", "hays", "tasks"):
                for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                    (root / p / sub).mkdir(parents=True, exist_ok=True)
            parser = CaptureParser(WorkspacePaths(projects_root=root, domain_project="hcip"))

            blocks, err = parser.parse_strict(
                "`````text\n[RFQ:hays]\n"
                '{"replies_to_stage": [], "quotes_extracted": []}\n'
                "[/RFQ]\n`````\n"
            )
            self.assertIsNone(err)
            self.assertEqual(len(blocks["RFQ"]), 1)
            self.assertEqual(blocks["RFQ"], blocks["JSON"])
            self.assertEqual(_json.loads(blocks["RFQ"][0])["project_slug"], "hays")

            b_legacy, err_legacy = parser.parse_strict(
                '`````text\n[JSON]\n{"replies_to_stage": []}\n[/JSON]\n`````\n'
            )
            self.assertIsNone(err_legacy)
            self.assertEqual(len(b_legacy["JSON"]), 1)
            self.assertEqual(b_legacy["RFQ"], b_legacy["JSON"])

            _, mix_err = parser.parse_strict(
                '`````text\n[PROBE]\ncmd: ls\n[/PROBE]\n[RFQ]\n{"a": 1}\n[/RFQ]\n`````'
            )
            self.assertIsNotNone(mix_err)


if __name__ == "__main__":
    unittest.main()
