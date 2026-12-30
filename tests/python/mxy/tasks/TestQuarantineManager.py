"""Unit tests for mxy.tasks.QuarantineManager unpacking, [PATCH] diagnostics, overlay, & promote."""

import contextlib
import io
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
TODO_BIN = PROJECT_ROOT / "bin"
for p in (LIB_PYTHON, TODO_BIN):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import sync_todos  # noqa: E402
from mxy.tasks.CaptureParser import CaptureParser  # noqa: E402
from mxy.tasks.LedgerApplier import LedgerApplier  # noqa: E402
from mxy.tasks.QuarantineBatchLedger import QuarantineBatchLedger  # noqa: E402
from mxy.tasks.QuarantineManager import QuarantineManager  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class TestQuarantineManager(unittest.TestCase):
    """Verifies full-subpath quarantine unpacking, [PATCH] repair overlay, and promotion."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for proj in ("hcip", "tasks", "mail", "chatx"):
            for req in WorkspacePaths.FORMAL_PROJECT_DIRS:
                (self.root / proj / req).mkdir(parents=True, exist_ok=True)
        self.paths = WorkspacePaths(projects_root=self.root, domain_project="hcip")
        self.paths.ensure_dirs()
        self.parser = CaptureParser(self.paths)
        self.applier = LedgerApplier(self.paths)
        self.mgr = QuarantineManager(self.paths, applier=self.applier)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_unpacks_full_subpaths_reports_all_errors_ignores_emacs_backups_and_promotes(
        self,
    ) -> None:
        raw_bad_capture = (
            "`````text\n"
            "[FILE:mail/docs/CHANGELOG.md]\n"
            "# RFQ Changelog\n"
            "[/FILE:mail/docs/CHANGELOG.md]\n\n"
            "[FILE:tasks/docs/CHANGELOG.md]\n"
            "# TODO Changelog\n"
            "[/FILE:tasks/docs/CHANGELOG.md]\n\n"
            "[FILE:hcip/data/mail/rfq_config.json]\n"
            "{\n"
            '  "project_slug": "hcip",\n'
            '  "bad": "unescaped "Ph.D." token"\n'
            "}\n"
            "[/FILE:hcip/data/mail/rfq_config.json]\n\n"
            "[FILE:mail/lib/python/mxy/mail/SampleMod.py]\n"
            "def broken_fn(:\n"
            "    return 1\n"
            "[/FILE:mail/lib/python/mxy/mail/SampleMod.py]\n\n"
            "[JSON]\n"
            '{"replies_to_stage": [broken_json]}\n'
            "[/JSON]\n\n"
            "[TODO]\n"
            "- [ ] **[QUAR-01]** Promote companion task after repair\n"
            "[/TODO]\n"
            "`````\n"
        )

        parse_res = self.parser.parse_with_quarantine(raw_bad_capture)
        self.assertFalse(parse_res["ok"])
        self.assertEqual(len(parse_res["errors"]), 3)

        q_info = self.mgr.save_quarantine(raw_bad_capture, parse_res, source_label="turn-2-bad")
        self.assertEqual(q_info["file_count"], 4)
        self.assertEqual(q_info["broken_file_count"], 2)
        self.assertEqual(q_info["error_count"], 3)

        q_files = self.paths.quarantine_files_dir
        self.assertTrue((q_files / "mail" / "docs" / "CHANGELOG.md").is_file())
        self.assertTrue((q_files / "tasks" / "docs" / "CHANGELOG.md").is_file())
        self.assertFalse((self.root / "hcip" / "data" / "mail" / "rfq_config.json").exists())

        errors_txt = self.paths.quarantine_errors_path.read_text(encoding="utf-8")
        self.assertIn(
            "tasks/data/.quarantine/files/hcip/data/mail/rfq_config.json:3:",
            errors_txt,
        )
        self.assertIn(
            "tasks/data/.quarantine/files/mail/lib/python/mxy/mail/SampleMod.py:1:",
            errors_txt,
        )
        self.assertIn(
            "tasks/data/.quarantine/json_blocks/json_01.json:1:",
            errors_txt,
        )

        q_cfg = q_files / "hcip" / "data" / "mail" / "rfq_config.json"
        q_cfg.write_text(
            '{\n  "project_slug": "hcip",\n  "fixed": "escaped \'Ph.D.\' token"\n}\n',
            encoding="utf-8",
        )
        (q_files / "hcip" / "data" / "mail" / "rfq_config.json~").write_text(
            "{corrupt emacs backup", encoding="utf-8"
        )
        (q_files / "hcip" / "data" / "mail" / ".#rfq_config.json").write_text(
            "lock", encoding="utf-8"
        )

        mid_check = self.mgr.inspect_and_validate_quarantine()
        self.assertFalse(mid_check["ok"])
        self.assertEqual(len(mid_check["errors"]), 2)
        self.assertEqual(mid_check["file_count"], 4)

        (q_files / "mail" / "lib" / "python" / "mxy" / "mail" / "SampleMod.py").write_text(
            "def broken_fn() -> int:\n    return 1\n",
            encoding="utf-8",
        )
        (self.paths.quarantine_dir / "json_blocks" / "json_01.json").write_text(
            '{"replies_to_stage": [], "quotes_extracted": []}\n',
            encoding="utf-8",
        )

        clean_check = self.mgr.inspect_and_validate_quarantine()
        self.assertTrue(clean_check["ok"])
        self.assertEqual(len(clean_check["errors"]), 0)

        targets = self.paths.resolve_targets()
        state = self.applier.load_state()
        with contextlib.redirect_stdout(io.StringIO()):
            ok_prom, prom_res = self.mgr.apply_quarantine(targets, state)
        self.assertTrue(ok_prom)
        self.assertEqual(prom_res["counts"]["FILE"], 4)
        self.assertEqual(prom_res["counts"]["JSON"], 1)
        self.assertEqual(prom_res["counts"]["TODO"], 1)

        self.assertTrue((self.root / "mail" / "docs" / "CHANGELOG.md").is_file())
        self.assertTrue((self.root / "tasks" / "docs" / "CHANGELOG.md").is_file())
        self.assertTrue((self.root / "hcip" / "data" / "mail" / "rfq_config.json").is_file())
        self.assertFalse(
            (self.root / "hcip" / "data" / "mail" / "rfq_config.json~").exists()
        )
        self.assertTrue(
            (self.root / "mail" / "lib" / "python" / "mxy" / "mail" / "SampleMod.py").is_file()
        )
        self.assertIn("QUAR-01", targets["TODO"].read_text(encoding="utf-8"))
        self.assertFalse(self.paths.quarantine_dir.exists())
        self.assertTrue(self.paths.quarantine_prev_dir.is_dir())

    def test_cli_end_to_end_quarantine_and_promote(self) -> None:
        dl_dir = self.root / "_dl"
        dl_dir.mkdir()
        bad_dl = dl_dir / "gemini-code (7).txt"
        bad_dl.write_text(
            "`````text\n"
            "[FILE:tasks/lib/python/mxy/tasks/CliRepair.py]\n"
            "VAL =\n"
            "[/FILE:tasks/lib/python/mxy/tasks/CliRepair.py]\n"
            "`````\n",
            encoding="utf-8",
        )

        old_argv = sys.argv
        try:
            sys.argv = [
                "sync_todos.py",
                "--projects-root",
                str(self.root),
                "--downloads-dir",
                str(dl_dir),
            ]
            with (
                contextlib.redirect_stdout(io.StringIO()),
                contextlib.redirect_stderr(io.StringIO()) as err_buf,
            ):
                sync_todos.main()
            self.assertIn("CliRepair.py:1:", err_buf.getvalue())
            self.assertTrue((dl_dir / "gemini-code (7).txt.quarantined").is_file())

            q_py = (
                self.paths.quarantine_files_dir
                / "tasks"
                / "lib"
                / "python"
                / "mxy"
/ "tasks"
                / "CliRepair.py"
            )
            self.assertTrue(q_py.is_file())
            q_py.write_text("VAL = 99\n", encoding="utf-8")

            sys.argv = [
                "sync_todos.py",
                "--projects-root",
                str(self.root),
                "-Q",
            ]
            with contextlib.redirect_stdout(io.StringIO()) as out_buf:
                sync_todos.main()
            self.assertIn("Promoted quarantine", out_buf.getvalue())
            live_py = self.root / "tasks" / "lib" / "python" / "mxy" / "tasks" / "CliRepair.py"
            self.assertEqual(live_py.read_text(encoding="utf-8"), "VAL = 99\n")
        finally:
            sys.argv = old_argv

    def test_overlay_quarantine_files_repairs_single_file_and_preserves_sprint_updates(
        self,
    ) -> None:
        sprint_upd = {
            "op": "append",
            "reason": "Add doc polish batch",
            "batches": [
                {
                    "id": "5",
                    "title": "Docs Polish",
                    "gear": "LOW",
                    "expected_files": ["tasks/docs/ROADMAP.md"],
                    "run_tests": False,
                    "prompt": "Update ROADMAP.md.",
                }
            ],
        }
        initial_bad = (
            "`````text\n"
            "[SPRINT_UPDATE]\n"
            f"{json.dumps(sprint_upd, indent=2)}\n"
            "[/SPRINT_UPDATE]\n\n"
            "[FILE:tasks/lib/python/mxy/tasks/KeepCleanA.py]\n"
            "A_CONST = 10\n"
            "[/FILE:tasks/lib/python/mxy/tasks/KeepCleanA.py]\n\n"
            "[FILE:tasks/lib/python/mxy/tasks/KeepCleanB.py]\n"
            "B_CONST = 20\n"
            "[/FILE:tasks/lib/python/mxy/tasks/KeepCleanB.py]\n\n"
            "[FILE:tasks/lib/python/mxy/tasks/BrokenOnlyC.py]\n"
            "def bad_fn(:\n"
            "    return 30\n"
            "[/FILE:tasks/lib/python/mxy/tasks/BrokenOnlyC.py]\n\n"
            "[TODO]\n"
            "- [ ] **[OVL-01]** Preserve TODO across single-file syntax overlay\n"
            "[/TODO]\n"
            "`````\n"
        )
        p0 = self.parser.parse_with_quarantine(initial_bad)
        self.assertFalse(p0["ok"])
        self.mgr.save_quarantine(initial_bad, p0, source_label="batch-turn")

        empty_overlay = self.mgr.overlay_quarantine_files("no capture tags here")
        self.assertFalse(empty_overlay["ok"])
        self.assertEqual(empty_overlay["file_count"], 3)

        still_broken_c = (
            "`````text\n"
            "[FILE:tasks/lib/python/mxy/tasks/BrokenOnlyC.py]\n"
            "x = 1\n"
            "y =\n"
            "[/FILE:tasks/lib/python/mxy/tasks/BrokenOnlyC.py]\n"
            "`````\n"
        )
        ovl_1 = self.mgr.overlay_quarantine_files(still_broken_c, source_label="repair-1")
        self.assertFalse(ovl_1["ok"])
        self.assertEqual(len(ovl_1["errors"]), 1)
        self.assertEqual(ovl_1["errors"][0]["line"], 2)
        self.assertEqual(ovl_1["file_count"], 3)

        fixed_only_c = (
            "`````text\n"
            "[FILE:tasks/lib/python/mxy/tasks/BrokenOnlyC.py]\n"
            "def fixed_fn() -> int:\n"
            "    return 30\n"
            "[/FILE:tasks/lib/python/mxy/tasks/BrokenOnlyC.py]\n"
            "`````\n"
        )
        ovl_2 = self.mgr.overlay_quarantine_files(fixed_only_c, source_label="repair-2")
        self.assertTrue(ovl_2["ok"])
        self.assertEqual(ovl_2["file_count"], 3)

        targets = self.paths.resolve_targets()
        state = self.applier.load_state()
        with contextlib.redirect_stdout(io.StringIO()):
            ok_prom, prom_res = self.mgr.apply_quarantine(targets, state)
        self.assertTrue(ok_prom)
        self.assertEqual(
            prom_res["written_files"],
            [
                "tasks/lib/python/mxy/tasks/BrokenOnlyC.py",
                "tasks/lib/python/mxy/tasks/KeepCleanA.py",
                "tasks/lib/python/mxy/tasks/KeepCleanB.py",
            ],
        )
        self.assertEqual(len(prom_res["sprint_updates"]), 1)
        self.assertEqual(prom_res["sprint_updates"][0]["op"], "append")
        self.assertIn("OVL-01", targets["TODO"].read_text(encoding="utf-8"))

    def test_patch_quarantine_post_splice_syntax_edit_and_lookup_overlay_repairs(
        self,
    ) -> None:
        live_svc = self.root / "tasks" / "lib" / "python" / "mxy" / "tasks" / "LiveSvc.py"
        live_svc.parent.mkdir(parents=True, exist_ok=True)
        original_src = (
            "class LiveSvc:\n"
            "    def keep_me(self) -> str:\n"
            "        return 'untouched'\n\n"
            "    def calc(self, x: int) -> int:\n"
            "        return x + 1\n"
        )
        live_svc.write_text(original_src, encoding="utf-8")

        # Case A: [PATCH:...] splices cleanly by span, then fails CodeValidator AST syntax check ->
        # unpacked into .quarantine/files/tasks/lib/python/mxy/tasks/LiveSvc.py, edited manually, promoted via apply_quarantine!
        bad_post_splice = (
            "`````text\n"
            "[PATCH:tasks/lib/python/mxy/tasks/LiveSvc.py]\n"
            "@@ replace LiveSvc.calc\n"
            "def calc(self, x: int) -> int:\n"
            "    return x +\n"
            "[/PATCH:tasks/lib/python/mxy/tasks/LiveSvc.py]\n"
            "`````\n"
        )
        p_a = self.parser.parse_with_quarantine(bad_post_splice)
        self.assertTrue(p_a["ok"])
        _, p_errs_a = self.applier.resolve_patches(p_a["blocks"]["PATCH"])
        self.assertEqual(len(p_errs_a), 1)
        q_info_a = self.mgr.save_quarantine(
            bad_post_splice,
            p_a,
            source_label="bad-post-splice",
            extra_error=p_errs_a[0]["message"],
        )
        self.assertEqual(q_info_a["file_count"], 1)
        self.assertEqual(q_info_a["broken_file_count"], 1)
        self.assertEqual(
            q_info_a["patch_origins"], ["tasks/lib/python/mxy/tasks/LiveSvc.py"]
        )
        self.assertEqual(live_svc.read_text(encoding="utf-8"), original_src)

        unpacked_svc = (
            self.paths.quarantine_files_dir
            / "tasks"
            / "lib"
            / "python"
            / "mxy"
/ "tasks"
            / "LiveSvc.py"
        )
        self.assertTrue(unpacked_svc.is_file())
        self.assertIn("def keep_me(self)", unpacked_svc.read_text(encoding="utf-8"))
        unpacked_svc.write_text(
            unpacked_svc.read_text(encoding="utf-8").replace("return x +", "return x + 10"),
            encoding="utf-8",
        )
        targets = self.paths.resolve_targets()
        state = self.applier.load_state()
        with contextlib.redirect_stdout(io.StringIO()):
            ok_a, res_a = self.mgr.apply_quarantine(targets, state)
        self.assertTrue(ok_a)
        self.assertEqual(res_a["counts"]["PATCH"], 1)
        self.assertIn("return x + 10", live_svc.read_text(encoding="utf-8"))
        self.assertIn("return 'untouched'", live_svc.read_text(encoding="utf-8"))

        # Case B: Symbol-lookup failure saved in patch_blocks/patch_01.json alongside companion [FILE] + [TODO],
        # then repaired cleanly by a follow-up [PATCH:...] overlay turn!
        lookup_miss_turn = (
            "`````text\n"
            "[FILE:tasks/lib/python/mxy/tasks/CompanionHelper.py]\n"
            "HELPER_OK = True\n"
            "[/FILE:tasks/lib/python/mxy/tasks/CompanionHelper.py]\n\n"
            "[PATCH:tasks/lib/python/mxy/tasks/LiveSvc.py]\n"
            "@@ replace LiveSvc.nonexistent_method\n"
            "def nonexistent_method(self) -> int:\n"
            "    return 42\n"
            "[/PATCH:tasks/lib/python/mxy/tasks/LiveSvc.py]\n\n"
            "[TODO]\n"
            "- [ ] **[PTCH-Q1]** Keep TODO across patch lookup repair\n"
            "[/TODO]\n"
            "`````\n"
        )
        p_b = self.parser.parse_with_quarantine(lookup_miss_turn)
        _, p_errs_b = self.applier.resolve_patches(p_b["blocks"]["PATCH"])
        q_info_b = self.mgr.save_quarantine(
            lookup_miss_turn,
            p_b,
            source_label="lookup-miss",
            extra_error=p_errs_b[0]["message"],
        )
        self.assertEqual(q_info_b["patch_block_count"], 1)
        self.assertTrue(
            (self.paths.quarantine_dir / "patch_blocks" / "patch_01.json").is_file()
        )
        self.assertIn(
            "tasks/data/.quarantine/patch_blocks/patch_01.json:1:",
            self.paths.quarantine_errors_path.read_text(encoding="utf-8"),
        )

        repair_via_patch = (
            "`````text\n"
            "[PATCH:tasks/lib/python/mxy/tasks/LiveSvc.py]\n"
            "@@ replace LiveSvc.calc\n"
            "def calc(self, x: int) -> int:\n"
            "    return x * 5\n"
            "[/PATCH:tasks/lib/python/mxy/tasks/LiveSvc.py]\n"
            "`````\n"
        )
        ovl_b = self.mgr.overlay_quarantine_files(repair_via_patch, source_label="patch-ovl")
        self.assertTrue(ovl_b["ok"], msg=ovl_b["error_summary"])
        self.assertEqual(ovl_b["patch_block_count"], 0)
        with contextlib.redirect_stdout(io.StringIO()):
            ok_b, res_b = self.mgr.apply_quarantine(targets, state)
        self.assertTrue(ok_b)
        self.assertEqual(
            sorted(res_b["written_files"]),
            [
                "tasks/lib/python/mxy/tasks/CompanionHelper.py",
                "tasks/lib/python/mxy/tasks/LiveSvc.py",
            ],
        )
        self.assertIn("return x * 5", live_svc.read_text(encoding="utf-8"))
        self.assertIn("PTCH-Q1", targets["TODO"].read_text(encoding="utf-8"))

        # Case C: Symbol-lookup failure repaired by a follow-up full [FILE:...] overlay turn + SPRINT_UPDATE preserved
        upd_c = {
            "op": "append_manual_actions",
            "append_manual_actions": ["Reload GemX"],
        }
        miss_with_upd = (
            "`````text\n"
            "[SPRINT_UPDATE]\n"
            f"{json.dumps(upd_c)}\n"
            "[/SPRINT_UPDATE]\n\n"
            "[PATCH:tasks/lib/python/mxy/tasks/LiveSvc.py]\n"
            "@@ replace LiveSvc.still_missing\n"
            "def still_missing(self) -> int:\n"
            "    return 0\n"
            "[/PATCH:tasks/lib/python/mxy/tasks/LiveSvc.py]\n"
            "`````\n"
        )
        p_c = self.parser.parse_with_quarantine(miss_with_upd)
        _, p_errs_c = self.applier.resolve_patches(p_c["blocks"]["PATCH"])
        self.mgr.save_quarantine(
            miss_with_upd, p_c, source_label="miss-c", extra_error=p_errs_c[0]["message"]
        )

        repair_via_full_file = (
            "`````text\n"
            "[FILE:tasks/lib/python/mxy/tasks/LiveSvc.py]\n"
            "class LiveSvc:\n"
            "    def calc(self, x: int) -> int:\n"
            "        return x + 999\n"
            "[/FILE:tasks/lib/python/mxy/tasks/LiveSvc.py]\n"
            "`````\n"
        )
        ovl_c = self.mgr.overlay_quarantine_files(repair_via_full_file, source_label="file-ovl")
        self.assertTrue(ovl_c["ok"], msg=ovl_c["error_summary"])
        with contextlib.redirect_stdout(io.StringIO()):
            ok_c, res_c = self.mgr.apply_quarantine(targets, state)
        self.assertTrue(ok_c)
        self.assertEqual(len(res_c["sprint_updates"]), 1)
        self.assertIn("return x + 999", live_svc.read_text(encoding="utf-8"))

    def test_gemx_quar_01_raw_capture_reparse_in_place_without_prev_rotation(
        self,
    ) -> None:
        prev_dir = self.paths.quarantine_prev_dir
        prev_dir.mkdir(parents=True, exist_ok=True)
        prev_sentinel = prev_dir / "keep_prev_sentinel.txt"

        truncated_raw = (
            "`````text\n"
            "[FILE:tasks/lib/python/mxy/tasks/StaleRemoved.py]\n"
            "OLD_FLAG = 1\n"
            "[/FILE:tasks/lib/python/mxy/tasks/StaleRemoved.py]\n\n"
            "[FILE:tasks/lib/python/mxy/tasks/TruncatedMod.py]\n"
            "def compute_total(a: int, b: int) -> int:\n"
            "    return a +\n"
        )
        p_trunc = self.parser.parse_with_quarantine(truncated_raw)
        self.assertFalse(p_trunc["ok"])

        self.mgr.save_quarantine(truncated_raw, p_trunc, source_label="truncated-turn")
        prev_dir.mkdir(parents=True, exist_ok=True)
        prev_sentinel.write_text("prior-quarantine-history\n", encoding="utf-8")

        stale_unpacked = (
            self.paths.quarantine_files_dir
            / "tasks"
            / "lib"
            / "python"
            / "mxy"
/ "tasks"
            / "StaleRemoved.py"
        )
        self.assertTrue(stale_unpacked.is_file())

        raw_cap_p = self.paths.quarantine_raw_capture_path
        manifest_p = self.paths.quarantine_dir / QuarantineManager.MANIFEST_FILENAME

        still_unclosed = (
            "`````text\n"
            "[FILE:tasks/lib/python/mxy/tasks/TruncatedMod.py]\n"
            "def compute_total(a: int, b: int) -> int:\n"
            "    return a + b\n"
        )
        raw_cap_p.write_text(still_unclosed, encoding="utf-8")
        bump_ts_1 = manifest_p.stat().st_mtime + 2.0
        os.utime(raw_cap_p, (bump_ts_1, bump_ts_1))

        still_bad = self.mgr.inspect_and_validate_quarantine()
        self.assertFalse(still_bad["ok"])
        self.assertTrue(prev_sentinel.is_file())
        self.assertFalse(stale_unpacked.exists())

        repaired_raw = (
            "`````text\n"
            "[FILE:tasks/lib/python/mxy/tasks/TruncatedMod.py]\n"
            "def compute_total(a: int, b: int) -> int:\n"
            "    return a + b\n"
            "[/FILE:tasks/lib/python/mxy/tasks/TruncatedMod.py]\n\n"
            "[TODO]\n"
            "- [ ] **[QUAR-RAW-01]** Recovered from edited raw_capture.txt\n"
            "[/TODO]\n"
            "`````\n"
        )
        raw_cap_p.write_text(repaired_raw, encoding="utf-8")
        bump_ts_2 = max(time.time(), manifest_p.stat().st_mtime) + 4.0
        os.utime(raw_cap_p, (bump_ts_2, bump_ts_2))

        clean_inspect = self.mgr.inspect_and_validate_quarantine()
        self.assertTrue(clean_inspect["ok"])
        self.assertEqual(clean_inspect["errors"], [])
        self.assertEqual(clean_inspect["file_count"], 1)
        self.assertTrue(prev_sentinel.is_file())

        updated_manifest = json.loads(manifest_p.read_text(encoding="utf-8"))
        self.assertEqual(updated_manifest["errors"], [])
        self.assertEqual(updated_manifest["broken_file_count"], 0)
        self.assertGreater(manifest_p.stat().st_mtime, raw_cap_p.stat().st_mtime)

        targets = self.paths.resolve_targets()
        state = self.applier.load_state()
        with contextlib.redirect_stdout(io.StringIO()):
            ok_prom, prom_res = self.mgr.apply_quarantine(targets, state)
        self.assertTrue(ok_prom)
        self.assertEqual(
            prom_res["written_files"],
            ["tasks/lib/python/mxy/tasks/TruncatedMod.py"],
        )
        self.assertTrue(
            (self.root / "tasks" / "lib" / "python" / "mxy" / "tasks" / "TruncatedMod.py").is_file()
        )
        self.assertFalse(
            (self.root / "tasks" / "lib" / "python" / "mxy" / "tasks" / "StaleRemoved.py").exists()
        )
        self.assertIn("QUAR-RAW-01", targets["TODO"].read_text(encoding="utf-8"))

    def test_gemx_quar_01_clears_stale_unclosed_and_mixed_sprint_file_framing_errors(
        self,
    ) -> None:
        unclosed_capture = (
            "`````text\n"
            "[FILE:tasks/lib/python/mxy/tasks/GoodCompanion.py]\n"
            "GOOD_CONST = 7\n"
            "[/FILE:tasks/lib/python/mxy/tasks/GoodCompanion.py]\n\n"
            "[FILE:tasks/lib/python/mxy/tasks/UnclosedDirect.py]\n"
            "DIRECT_CONST = 42\n"
        )
        p_unc = self.parser.parse_with_quarantine(unclosed_capture)
        self.assertFalse(p_unc["ok"])
        self.mgr.save_quarantine(unclosed_capture, p_unc, source_label="unclosed-direct")

        self.assertTrue(
            (
                self.paths.quarantine_files_dir
                / "tasks"
                / "lib"
                / "python"
                / "mxy"
/ "tasks"
                / "GoodCompanion.py"
            ).is_file()
        )
        manifest_p = self.paths.quarantine_dir / QuarantineManager.MANIFEST_FILENAME
        init_manifest = json.loads(manifest_p.read_text(encoding="utf-8"))
        self.assertGreaterEqual(len(init_manifest["errors"]), 1)

        direct_target = (
            self.paths.quarantine_files_dir
            / "tasks"
            / "lib"
            / "python"
            / "mxy"
/ "tasks"
            / "UnclosedDirect.py"
        )
        direct_target.parent.mkdir(parents=True, exist_ok=True)
        direct_target.write_text("DIRECT_CONST = 42\n", encoding="utf-8")

        check_unc = self.mgr.inspect_and_validate_quarantine()
        self.assertTrue(check_unc["ok"])
        self.assertEqual(check_unc["errors"], [])
        cleared_manifest = json.loads(manifest_p.read_text(encoding="utf-8"))
        self.assertEqual(cleared_manifest["errors"], [])

        targets = self.paths.resolve_targets()
        state = self.applier.load_state()
        with contextlib.redirect_stdout(io.StringIO()):
            ok_a, res_a = self.mgr.apply_quarantine(targets, state)
        self.assertTrue(ok_a)
        self.assertEqual(
            sorted(res_a["written_files"]),
            [
                "tasks/lib/python/mxy/tasks/GoodCompanion.py",
                "tasks/lib/python/mxy/tasks/UnclosedDirect.py",
            ],
        )

        gemx_wrapped_unclosed = (
            "`````text\n"
            "[FILE:tasks/lib/python/mxy/tasks/WrappedGood.py]\n"
            "WRAPPED_GOOD = 11\n"
            "[/FILE:tasks/lib/python/mxy/tasks/WrappedGood.py]\n\n"
            "[FILE:tasks/lib/python/mxy/tasks/WrappedUnclosed.py]\n"
            "WRAPPED_TAIL = 22\n"
            "`````\n"
        )
        p_wrap = self.parser.parse_with_quarantine(gemx_wrapped_unclosed)
        self.assertFalse(p_wrap["ok"])
        self.mgr.save_quarantine(gemx_wrapped_unclosed, p_wrap, source_label="gemx-wrapped")

        wrapped_tail_p = (
            self.paths.quarantine_files_dir
            / "tasks"
            / "lib"
            / "python"
            / "mxy"
/ "tasks"
            / "WrappedUnclosed.py"
        )
        wrapped_tail_p.parent.mkdir(parents=True, exist_ok=True)
        wrapped_tail_p.write_text("WRAPPED_TAIL = 22\n", encoding="utf-8")

        with contextlib.redirect_stdout(io.StringIO()):
            ok_wrap, res_wrap = self.mgr.apply_quarantine(targets, state)
        self.assertTrue(ok_wrap)
        self.assertEqual(
            sorted(res_wrap["written_files"]),
            [
                "tasks/lib/python/mxy/tasks/WrappedGood.py",
                "tasks/lib/python/mxy/tasks/WrappedUnclosed.py",
            ],
        )

        sprint_manifest = {
            "sprint_id": "mixed-turn0-test",
            "title": "Mixed Turn-0 Test",
            "target_projects": ["tasks"],
            "batches": [
                {
                    "id": "1",
                    "title": "Batch 1",
                    "gear": "MED",
                    "expected_files": ["tasks/lib/python/mxy/tasks/MixedKeep.py"],
                    "run_tests": True,
                    "prompt": "Implement MixedKeep.",
                }
            ],
        }
        mixed_raw = (
            "`````text\n"
            "[SPRINT]\n"
            f"{json.dumps(sprint_manifest, indent=2)}\n"
            "[/SPRINT]\n\n"
            "[FILE:tasks/lib/python/mxy/tasks/MixedKeep.py]\n"
            "MIXED_OK = True\n"
            "[/FILE:tasks/lib/python/mxy/tasks/MixedKeep.py]\n"
            "`````\n"
        )
        p_mixed = self.parser.parse_with_quarantine(mixed_raw)
        self.assertFalse(p_mixed["ok"])
        self.mgr.save_quarantine(mixed_raw, p_mixed, source_label="mixed-sprint-file")

        still_mixed = self.mgr.inspect_and_validate_quarantine()
        self.assertFalse(still_mixed["ok"])
        self.assertTrue(
            any("Cannot mix Turn-0" in e["message"] for e in still_mixed["errors"])
        )

        sprint_blk_file = (
            self.paths.quarantine_dir
            / QuarantineManager.SPRINT_BLOCKS_DIRNAME
            / "sprint_01.json"
        )
        self.assertTrue(sprint_blk_file.is_file())
        sprint_blk_file.unlink()

        resolved_mixed = self.mgr.inspect_and_validate_quarantine()
        self.assertTrue(resolved_mixed["ok"])
        self.assertEqual(resolved_mixed["errors"], [])
        manifest_b = json.loads(
            (self.paths.quarantine_dir / QuarantineManager.MANIFEST_FILENAME).read_text(
                encoding="utf-8"
            )
        )
        self.assertEqual(manifest_b["errors"], [])

        with contextlib.redirect_stdout(io.StringIO()):
            ok_b, res_b = self.mgr.apply_quarantine(targets, state)
        self.assertTrue(ok_b)
        self.assertEqual(res_b["written_files"], ["tasks/lib/python/mxy/tasks/MixedKeep.py"])
        self.assertTrue(
            (self.root / "tasks" / "lib" / "python" / "mxy" / "tasks" / "MixedKeep.py").is_file()
        )

    def test_apply_quarantine_updates_active_sprint_ledger_for_test_only_resume(self) -> None:
        from mxy.tasks.SprintStateLedger import SprintStateLedger

        ledger_mgr = SprintStateLedger(self.paths)
        ledger_mgr.register_or_update_sprint(
            {
                "sprint_id": "sprint-quar-sync",
                "title": "Quarantine Ledger Sync",
                "batches": [
                    {
                        "id": "1",
                        "title": "Repair QuarFile",
                        "expected_files": ["tasks/lib/python/mxy/tasks/QuarFile.py"],
                        "run_tests": True,
                    }
                ],
            },
            session_id="gemx:88",
        )

        broken_raw = (
            "`````text\n"
            "[FILE:tasks/lib/python/mxy/tasks/QuarFile.py]\n"
            "def broken(:\n"
            "[/FILE:tasks/lib/python/mxy/tasks/QuarFile.py]\n"
            "`````\n"
        )
        parsed = self.parser.parse_with_quarantine(broken_raw)
        self.assertFalse(parsed["ok"])
        self.mgr.save_quarantine(broken_raw, parsed, source_label="gemx-sprint")

        unpacked_file = (
            self.paths.quarantine_files_dir / "tasks/lib/python/mxy/tasks/QuarFile.py"
        )
        unpacked_file.write_text("def fixed() -> int:\n    return 42\n", encoding="utf-8")

        targets = self.paths.resolve_targets()
        state = self.applier.load_state()
        with contextlib.redirect_stdout(io.StringIO()):
            ok_q, _res_q = self.mgr.apply_quarantine(targets, state)
        self.assertTrue(ok_q)

        rec = ledger_mgr.reconcile(sprint_id="sprint-quar-sync")
        self.assertTrue(rec["all_expected_verified"])
        self.assertTrue(rec["skip_reprompt_run_tests"])

    def test_sharded_quarantine_isolates_concurrent_sessions_and_zero_arg_cli_promotes_latest(
        self,
    ) -> None:
        mgr_a = QuarantineManager(self.paths, applier=self.applier, scope_id="gemx:10")
        mgr_b = QuarantineManager(
            self.paths, applier=self.applier, scope_id="openclaw:bot-2"
        )

        bad_a = (
            "`````text\n"
            "[FILE:tasks/lib/python/mxy/tasks/ShardA.py]\n"
            "def broken_a(:\n"
            "[/FILE:tasks/lib/python/mxy/tasks/ShardA.py]\n"
            "`````\n"
        )
        bad_b = (
            "`````text\n"
            "[FILE:tasks/lib/python/mxy/tasks/ShardB.py]\n"
            "def broken_b(:\n"
            "[/FILE:tasks/lib/python/mxy/tasks/ShardB.py]\n"
            "`````\n"
        )
        info_a = mgr_a.save_quarantine(bad_a, self.parser.parse_with_quarantine(bad_a), "sess-a")
        info_b = mgr_b.save_quarantine(bad_b, self.parser.parse_with_quarantine(bad_b), "sess-b")

        self.assertEqual(info_a["quarantine_dir"], "tasks/data/.quarantine/gemx_10")
        self.assertEqual(info_b["quarantine_dir"], "tasks/data/.quarantine/openclaw_bot-2")
        self.assertEqual(self.paths.resolve_latest_quarantine_scope(), "openclaw_bot-2")

        shard_b_file = (
            self.paths.quarantine_root_dir
            / "openclaw_bot-2"
            / "files"
            / "tasks/lib/python/mxy/tasks/ShardB.py"
        )
        shard_b_file.write_text("def fixed_b() -> int:\n    return 2\n", encoding="utf-8")

        cli_mgr = QuarantineManager(self.paths, applier=self.applier)
        targets = self.paths.resolve_targets()
        state = self.applier.load_state()
        with contextlib.redirect_stdout(io.StringIO()):
            ok_b, res_b = cli_mgr.apply_quarantine(targets, state)
        self.assertTrue(ok_b)
        self.assertEqual(res_b["scope_id"], "openclaw_bot-2")
        self.assertEqual(res_b["written_files"], ["tasks/lib/python/mxy/tasks/ShardB.py"])

        self.assertEqual(self.paths.resolve_latest_quarantine_scope(), "gemx_10")
        self.assertTrue(self.paths.has_active_quarantine("gemx:10"))
        self.assertFalse(self.paths.has_active_quarantine("openclaw:bot-2"))

        good_a = (
            "`````text\n"
            "[FILE:tasks/lib/python/mxy/tasks/ShardA.py]\n"
            "def fixed_a() -> int:\n"
            "    return 1\n"
            "[/FILE:tasks/lib/python/mxy/tasks/ShardA.py]\n"
            "`````\n"
        )
        rep_a = mgr_a.overlay_quarantine_files(good_a)
        self.assertTrue(rep_a["ok"])
        with contextlib.redirect_stdout(io.StringIO()):
            ok_a, res_a = cli_mgr.apply_quarantine(targets, state)
        self.assertTrue(ok_a)
        self.assertEqual(res_a["scope_id"], "gemx_10")
        self.assertFalse(self.paths.has_active_quarantine())
        self.assertFalse(self.paths.quarantine_root_dir.exists())

    def test_save_quarantine_lifecycle(self) -> None:
        """Mints turn-scoped quarantine IDs and supersedes prior pending batches."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "tasks" / "data").mkdir(parents=True, exist_ok=True)
            (root / "tasks" / "lib").mkdir(parents=True, exist_ok=True)
            paths = WorkspacePaths(projects_root=root, domain_project="tasks")
            mgr = QuarantineManager(paths, scope_id="gemx_705989253")
            parser = CaptureParser(paths)

            raw_t9 = (
                "[FILE:tasks/lib/t9_ok.py]\nVALUE = 9\n[/FILE:tasks/lib/t9_ok.py]\n"
                "[FILE:tasks/lib/t9_bad.py]\ndef broken(:\n[/FILE:tasks/lib/t9_bad.py]\n"
            )
            q9 = mgr.save_quarantine(
                raw_t9, parser.parse_with_quarantine(raw_t9),
                chat_scope="/app/chat999999", session_id="gemx:705989253",
                tab_id=705989253, turn_index=9,
            )
            self.assertTrue(q9["quarantine_id"].startswith("gemx_705989253_t9_"))
            self.assertEqual(q9["staged_files"], ["tasks/lib/t9_ok.py"])
            self.assertEqual(q9["broken_files"], ["tasks/lib/t9_bad.py"])

            raw_t21 = (
                "[FILE:tasks/lib/t21_ok.py]\nVALUE = 21\n[/FILE:tasks/lib/t21_ok.py]\n"
                "[FILE:tasks/lib/t21_bad.py]\ndef broken(:\n[/FILE:tasks/lib/t21_bad.py]\n"
            )
            q21 = mgr.save_quarantine(
                raw_t21, parser.parse_with_quarantine(raw_t21),
                chat_scope="/app/chat999999", session_id="gemx:705989253",
                tab_id=705989253, turn_index=21,
            )
            self.assertTrue(q21["quarantine_id"].startswith("gemx_705989253_t21_"))
            self.assertNotEqual(q9["quarantine_id"], q21["quarantine_id"])
            self.assertEqual(q21["staged_files"], ["tasks/lib/t21_ok.py"])

            hist9 = QuarantineBatchLedger.loadBatchRecord(paths, q9["quarantine_id"])
            self.assertEqual(hist9["status"], QuarantineBatchLedger.STATUS_SUPERSEDED)
            self.assertEqual(hist9["superseded_by"], q21["quarantine_id"])

    def test_overlay_quarantine_files_mem(self) -> None:
        """Promotes staged files alongside delta-only fixed MEM and marks promoted."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "tasks" / "data").mkdir(parents=True, exist_ok=True)
            (root / "tasks" / "lib").mkdir(parents=True, exist_ok=True)
            (root / "qs" / "data" / "memory").mkdir(parents=True, exist_ok=True)
            paths = WorkspacePaths(projects_root=root, domain_project="tasks")
            mgr = QuarantineManager(paths, scope_id="gemx_705989253")
            parser = CaptureParser(paths)

            raw_bad = (
                "[FILE:tasks/lib/staged_ok.py]\nANSWER = 42\n[/FILE:tasks/lib/staged_ok.py]\n"
                '[MEM]\n{"kind":"MEM","scope":"workspace","slug":"x","summary":"[DO-NOT-INGEST-PERSONAL-OR-THIRD-PARTY] bad"}\n[/MEM]\n'
            )
            q_info = mgr.save_quarantine(
                raw_bad, parser.parse_with_quarantine(raw_bad),
                chat_scope="/app/chat705989", tab_id=705989253, turn_index=9,
            )
            self.assertEqual(q_info["staged_files"], ["tasks/lib/staged_ok.py"])
            pre_chk = mgr.inspect_and_validate_quarantine()
            self.assertFalse(pre_chk["ok"])

            raw_fix = (
                '[MEM]\n{"kind":"MEM","scope":"workspace","category":"preference",'
                '"slug":"quar-heal","summary":"Promote staged files with MEM delta"}\n[/MEM]\n'
            )
            ov = mgr.overlay_quarantine_files(raw_fix)
            self.assertTrue(ov["ok"], ov.get("error_summary"))
            self.assertEqual(len(ov["blocks"].get("MEM") or []), 1)

            ok, res = mgr.apply_quarantine(paths.resolve_targets(), mgr.applier.load_state())
            self.assertTrue(ok, res)
            self.assertEqual(res["status"], QuarantineBatchLedger.STATUS_PROMOTED)
            self.assertEqual(res["quarantine_id"], q_info["quarantine_id"])
            self.assertTrue((root / "tasks" / "lib" / "staged_ok.py").is_file())
            self.assertTrue((root / "qs" / "data" / "memory" / "memories.jsonl").is_file())
            self.assertIsNone(QuarantineBatchLedger.findPendingBatch(paths, scope_id="gemx_705989253"))
            hist = QuarantineBatchLedger.loadBatchRecord(paths, q_info["quarantine_id"])
            self.assertEqual(hist["status"], QuarantineBatchLedger.STATUS_PROMOTED)

class TestQuarantineManagerRfqPromotion(unittest.TestCase):
    """Verify broken [RFQ:<project>] captures quarantine cleanly and promote once repaired."""

    def test_quarantines_broken_rfq_block_and_promotes_to_project_draft_output(self) -> None:
        import json as _json
        import tempfile as _tempfile
        from pathlib import Path as _Path
        from mxy.tasks.CaptureParser import CaptureParser

        with _tempfile.TemporaryDirectory() as td:
            root = _Path(td).resolve()
            for proj in ("hcip", "hays", "tasks"):
                for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                    (root / proj / sub).mkdir(parents=True, exist_ok=True)
                (root / proj / "data" / "mail").mkdir(parents=True, exist_ok=True)

            paths = WorkspacePaths(projects_root=root, domain_project="hcip")
            paths.ensure_dirs()
            parser = CaptureParser(paths)
            qm = QuarantineManager(paths)

            broken = '`````text\n[RFQ:hays]\n{"replies_to_stage": [\n[/RFQ:hays]\n`````\n'
            p_res = parser.parse_with_quarantine(broken)
            self.assertFalse(p_res["ok"])
            qm.save_quarantine(broken, p_res, source_label="broken-rfq")

            jb_file = paths.quarantine_dir / "json_blocks" / "json_01.json"
            self.assertTrue(jb_file.is_file())
            jb_file.write_text(
                '{"project_slug": "hays", "replies_to_stage": []}\n',
                encoding="utf-8",
            )
            with contextlib.redirect_stdout(io.StringIO()):
                ok, prom = qm.apply_quarantine(paths.resolve_targets(), {})
            self.assertTrue(ok, msg=str(prom))
            self.assertEqual(prom["counts"]["RFQ"], 1)
            out_p = root / "hays" / "data" / "mail" / "draft_output.json"
            self.assertTrue(out_p.is_file())
            self.assertEqual(
                _json.loads(out_p.read_text(encoding="utf-8"))["project_slug"], "hays"
            )


if __name__ == "__main__":
    unittest.main()
