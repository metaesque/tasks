"""Unit tests for mxy.tasks.WorkspaceTreeScanner hygiene, caps, shard collapsing, and packs."""

import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[4]
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
if str(LIB_PYTHON) not in sys.path:
    sys.path.insert(0, str(LIB_PYTHON))

from mxy.tasks.ProjectBundler import ProjectBundler  # noqa: E402
from mxy.tasks.WorkspaceTreeScanner import WorkspaceTreeScanner  # noqa: E402


class TestWorkspaceTreeScanner(unittest.TestCase):
    """Verifies <=2 MB cap, collapsed shard/high-cardinality dirs, zero backticks/hashes, and packs."""

    def test_scan_extracts_symbols_parity_legacy_and_skips_bundles(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lib_dir = root / "demo" / "lib" / "python" / "mxy" / "demo"
            test_dir = root / "demo" / "tests" / "python" / "mxy" / "demo"
            demo_data = root / "demo" / "data"
            lib_dir.mkdir(parents=True)
            test_dir.mkdir(parents=True)
            demo_data.mkdir(parents=True)
            (lib_dir / "Alpha.py").write_text(
                "class Alpha:\n    def run(self):\n        return 1\n", encoding="utf-8"
            )
            (test_dir / "TestAlpha.py").write_text("class TestAlpha: pass\n", encoding="utf-8")
            (lib_dir / "Beta.py").write_text(
                "class Beta:\n    def helper(self):\n        return 2\n", encoding="utf-8"
            )
            (root / "demo" / "demo_bundle.txt").write_text("slim bundle\n", encoding="utf-8")
            (root / "demo" / "demo_bundle_all.txt").write_text("full bundle\n", encoding="utf-8")
            (demo_data / "demo_pack.txt").write_text("pack\n", encoding="utf-8")

            data_dir = root / "hcip" / "data"
            cache_dir = data_dir / "out_rfqs"
            cache_dir.mkdir(parents=True)
            old_gantt = data_dir / "hcip_gantt.py"
            old_gantt.write_text("def legacy(): pass\n", encoding="utf-8")
            old_ts = time.time() - 3600
            os.utime(old_gantt, (old_ts, old_ts))

            v10_gantt = data_dir / "hcip_gantt_v10.py"
            v10_gantt.write_text(
                'def render(): pass\nif __name__ == "__main__":\n    render()\n',
                encoding="utf-8",
            )
            (cache_dir / "preview1.txt").write_text("cached", encoding="utf-8")
            (data_dir / "stale.py.bak").write_text("backup", encoding="utf-8")

            scanner = WorkspaceTreeScanner()
            report = scanner.scan(root, focus_subdirs=["demo", "hcip"])

            self.assertIn("Alpha.py", report)
            self.assertIn("✓test", report)
            self.assertIn("cls:Alpha(1m)", report)
            self.assertIn("Beta.py", report)
            self.assertIn("!no-test", report)
            self.assertIn("older<v10", report)
            self.assertIn("hcip_gantt_v10.py", report)
            self.assertIn("cli; fn:render", report)
            self.assertIn("[cache/archive] out_rfqs/ | 1 files", report)
            self.assertNotIn("stale.py.bak", report)
            self.assertNotIn("demo_bundle.txt", report)
            self.assertNotIn("demo_bundle_all.txt", report)
            self.assertNotIn("demo_pack.txt", report)
            self.assertNotIn("`", report)
            self.assertNotIn("sha256:", report)

    def test_caps_large_file_line_counts_without_reading_and_collapses_shards_and_caches(
        self,
    ) -> None:
        required_collapsed = {
            "account",
            "intermediary",
            "stream_cas",
            "bundles",
            "meetings",
            "out_rfqs",
            "vendor_threads",
            "_legacy_archive",
            "ui_snapshots",
            "issues",
            "sprints",
        }
        self.assertTrue(required_collapsed.issubset(WorkspaceTreeScanner.COLLAPSED_CACHE_DIRS))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            data_dir = root / "qs" / "data"
            data_dir.mkdir(parents=True)

            # 1. Oversized > 2 MB text file MUST be labeled 'large' without calling open/read_text
            big_txt = data_dir / "huge_export.json"
            big_txt.write_bytes(b"x" * (2 * 1024 * 1024 + 64))

            # 2. Named cache dirs (account, stream_cas, sprints, issues, ui_snapshots)
            for cname in ("account", "stream_cas", "sprints", "issues", "ui_snapshots"):
                cdir = data_dir / cname
                cdir.mkdir(parents=True)
                (cdir / "item1.json").write_text("{}\n", encoding="utf-8")

            # 3. Auto-collapsed > 25 direct files inside <proj>/data/<subdir>
            many_dir = data_dir / "daily_logs"
            many_dir.mkdir(parents=True)
            for idx in range(27):
                (many_dir / f"log_{idx:02d}.json").write_text("{}\n", encoding="utf-8")

            # 4. Auto-collapsed 2-hex shard subdirectory inside <proj>/data/<subdir>
            cas_dir = data_dir / "custom_blobs"
            shard_a = cas_dir / "0a"
            shard_b = cas_dir / "ff"
            shard_a.mkdir(parents=True)
            shard_b.mkdir(parents=True)
            (shard_a / "blob1.txt").write_text("payload1\n", encoding="utf-8")
            (shard_b / "blob2.txt").write_text("payload2\n", encoding="utf-8")

            scanner = WorkspaceTreeScanner()
            orig_open = Path.open

            def guarded_open(self_path: Path, *args: object, **kwargs: object):  # type: ignore[no-untyped-def]
                if self_path.name == "huge_export.json":
                    raise AssertionError("Must NEVER open/stream files > 2 MB!")
                return orig_open(self_path, *args, **kwargs)

            with mock.patch.object(Path, "open", guarded_open):
                report = scanner.scan(root, focus_subdirs=["qs"])

            self.assertIn("huge_export.json | 2.00M large ", report)
            self.assertIn("- [cache/archive] account/ | 1 files,", report)
            self.assertIn("- [cache/archive] stream_cas/ | 1 files,", report)
            self.assertIn("- [cache/archive] sprints/ | 1 files,", report)
            self.assertIn("- [cache/archive] issues/ | 1 files,", report)
            self.assertIn("- [cache/archive] ui_snapshots/ | 1 files,", report)
            self.assertIn("- [cache/archive] daily_logs/ | 27 files,", report)
            self.assertIn("- [cache/archive] custom_blobs/ | 2 files,", report)
            self.assertNotIn("log_05.json", report)
            self.assertNotIn("blob1.txt", report)
            self.assertNotIn("`", report)
            self.assertNotIn("sha256:", report)

    def test_scan_counts_lines_for_makefiles_tracked_dotfiles_cjs_markdown_dart_and_skips_transients(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            docs_dir = root / "tasks" / "docs"
            data_dir = root / "tasks" / "data"
            lib_dir = root / "tasks" / "lib"
            docs_dir.mkdir(parents=True)
            data_dir.mkdir(parents=True)
            lib_dir.mkdir(parents=True)

            (root / "Makefile").write_text("all:\n\t@echo ok\n", encoding="utf-8")
            (root / ".Makefile.inherit").write_text("SHELL := /bin/sh\n", encoding="utf-8")
            (root / "Dockerfile").write_text("FROM python:3.12\nWORKDIR /app\n", encoding="utf-8")
            (root / ".gitignore").write_text("__pycache__/\n*.pyc\n.DS_Store\n", encoding="utf-8")
            (root / ".secret_dotfile").write_text("hidden\n", encoding="utf-8")

            (lib_dir / "helper.cjs").write_text(
                "export class CjsHelper {}\nexport function runCjs() {}\n",
                encoding="utf-8",
            )
            (docs_dir / "GUIDE.markdown").write_text("# Guide\nLine 2\n", encoding="utf-8")
            (lib_dir / "model.dart").write_text("class Item {\n  final int id;\n}\n", encoding="utf-8")

            (root / "WORKSPACE_INVENTORY.md").write_text("# Stale WS Inv\n", encoding="utf-8")
            (docs_dir / "INVENTORY.md").write_text("# Stale Proj Inv\n", encoding="utf-8")
            (docs_dir / "DESIGN.md").write_text("# Design\n", encoding="utf-8")

            for transient_name in (
                "last_test_output.txt",
                "last_test_output.json",
                "last_test_run.json",
                "rfq_dispatch_state.json",
                "pending_sprint_launch.json",
                "LAST_SPRINT_ACTIONS.md",
                "active_sprint.json",
                ".sync_todos_state.json",
                ".quarantine_meta.json",
            ):
                (data_dir / transient_name).write_text("transient\n", encoding="utf-8")

            for transient_dir in (".quarantine", ".quarantine.prev", ".packs", ".partial_files"):
                t_dir = data_dir / transient_dir
                t_dir.mkdir(parents=True)
                (t_dir / "staged.txt").write_text("temp\n", encoding="utf-8")

            default_report = WorkspaceTreeScanner().scan(root)
            self.assertIn("- Makefile | ", default_report)
            self.assertIn(" 2L ", default_report)
            self.assertIn("- .Makefile.inherit | ", default_report)
            self.assertIn(" 1L ", default_report)
            self.assertIn("- Dockerfile | ", default_report)
            self.assertIn("- .gitignore | ", default_report)
            self.assertIn(" 3L ", default_report)
            self.assertNotIn(".secret_dotfile", default_report)
            self.assertIn("- helper.cjs | ", default_report)
            self.assertIn("cls:CjsHelper; fn:runCjs", default_report)
            self.assertIn("- GUIDE.markdown | ", default_report)
            self.assertIn("- model.dart | ", default_report)
            self.assertNotIn(" bin ", default_report)
            self.assertNotIn("`", default_report)

            for rep in (
                default_report,
                WorkspaceTreeScanner(expand_caches=True, include_backups=True).scan(root),
            ):
                self.assertNotIn("WORKSPACE_INVENTORY.md", rep)
                self.assertNotIn("- INVENTORY.md", rep)
                self.assertNotIn("last_test_output", rep)
                self.assertNotIn("last_test_run.json", rep)
                self.assertNotIn("rfq_dispatch_state.json", rep)
                self.assertNotIn("pending_sprint_launch.json", rep)
                self.assertNotIn("LAST_SPRINT_ACTIONS.md", rep)
                self.assertNotIn("active_sprint.json", rep)
                self.assertNotIn(".sync_todos_state.json", rep)
                self.assertNotIn(".quarantine", rep)
                self.assertNotIn(".packs", rep)
                self.assertNotIn(".partial_files", rep)
                self.assertNotIn("staged.txt", rep)

    def test_pack_files_flattens_nested_bundles_emits_sha256_and_avoids_collisions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            proj = root / "demo"
            for sub in ("bin", "data", "docs", "lib", "tests"):
                (proj / sub).mkdir(parents=True)
            (proj / "bin" / "app.py").write_text("VALUE = 10\n", encoding="utf-8")
            (proj / "tests" / "TestApp.py").write_text("assert True\n", encoding="utf-8")

            bundler = ProjectBundler(root)
            _, all_bundle = bundler.bundle_project_pair("demo")

            tricky = root / "Makefile"
            inner_sep = "=" * 88
            tricky.write_text(
                f"# Root Makefile\n# Example:\n{inner_sep}\nFILE: fake/inner.py\n{inner_sep}\n",
                encoding="utf-8",
            )
            listfile = root / "pack_list.txt"
            listfile.write_text(
                "# Handoff manifest\n\ndemo/demo_bundle_all.txt\nmissing_optional.md\n",
                encoding="utf-8",
            )
            out_p = root / "handoff_pack.txt"

            cli = PROJECT_ROOT / "bin" / "scan_workspace.py"
            res = subprocess.run(
                [
                    sys.executable,
                    str(cli),
                    "-r",
                    str(root),
                    "--ignore-missing",
                    "--pack",
                    str(out_p),
                    "-l",
                    str(listfile),
                    "Makefile",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res.returncode, 0, msg=f"{res.stdout}\n{res.stderr}")

            packed_txt = out_p.read_text(encoding="utf-8")
            self.assertIn("# LLM Unpacking & Mode B Capture Guide:", packed_txt)
            self.assertIn("[FILE:<rel_path>]", packed_txt)
            self.assertIn("sha256:", packed_txt)
            self.assertNotIn("# METACLAW SINGLE-FILE PROJECT BUNDLE", packed_txt)
            self.assertIn("FILE: demo/bin/app.py (", packed_txt)
            self.assertIn("FILE: demo/tests/TestApp.py (", packed_txt)
            self.assertIn("FILE: Makefile (", packed_txt)
            self.assertIn("=" * 92, packed_txt)

            roundtrip = WorkspaceTreeScanner.unwrap_metaclaw_bundle(packed_txt)
            self.assertIsNotNone(roundtrip)
            rt_map = dict(roundtrip or [])
            self.assertEqual(rt_map["demo/bin/app.py"], "VALUE = 10\n")
            self.assertIn("FILE: fake/inner.py", rt_map["Makefile"])

            with self.assertRaises(FileNotFoundError):
                WorkspaceTreeScanner.pack_files(
                    root, ["Makefile", "missing_optional.md"], out_p, ignore_missing=False
                )
            self.assertTrue(all_bundle.is_file())

    def test_pack_files_loads_header_guide(self) -> None:
        """Loads pack_header_guide.md via PromptLoader with zero backticks."""
        guide_path = PROJECT_ROOT.parent / "config" / "prompts" / "pack_header_guide.md"
        self.assertTrue(guide_path.is_file())
        guide_raw = guide_path.read_text(encoding="utf-8")
        self.assertTrue("`" not in guide_raw and "\u2014" not in guide_raw)
        self.assertTrue(all(len(ln) <= 80 for ln in guide_raw.splitlines()))
        for req in ("[PATCH:<rel_path>]", "[FILE:<rel_path>]", ">= 12 KB", "< 12 KB"):
            self.assertTrue(req in guide_raw, f"Missing {req!r} in pack_header_guide.md")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "sample.py").write_text("X = 1\n", encoding="utf-8")
            default_out = root / "default_pack.txt"
            WorkspaceTreeScanner.pack_files(root, ["sample.py"], default_out)
            default_hdr = default_out.read_text(encoding="utf-8").split("# Manifest  :", 1)[0]
            self.assertTrue("# LLM Unpacking & Mode B Capture Guide:" in default_hdr)
            self.assertTrue("[PATCH:<rel_path>]" in default_hdr)
            self.assertTrue("`" not in default_hdr)

            prompts_dir = root / "config" / "prompts"
            prompts_dir.mkdir(parents=True, exist_ok=True)
            (prompts_dir / "pack_header_guide.md").write_text(
                "Custom Pack Guide:\n1. **Rule:** Use PATCH >= 12 KB.\n",
                encoding="utf-8",
            )
            custom_out = root / "custom_pack.txt"
            WorkspaceTreeScanner.pack_files(root, ["sample.py"], custom_out)
            custom_hdr = custom_out.read_text(encoding="utf-8").split("# Manifest  :", 1)[0]
            self.assertTrue("# Custom Pack Guide:" in custom_hdr)
            self.assertTrue("#   1. **Rule:** Use PATCH >= 12 KB." in custom_hdr)

    def test_pack_files_selfdoc(self) -> None:
        """Emits self-documenting unpack instructions that round-trip via PackCodec."""
        from mxy import tasks  # PackCodec

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "metaqs.el").write_text("(setq x 1)  \n\n", encoding="utf-8")
            out_p = root / "selfdoc.txt"
            WorkspaceTreeScanner.pack_files(root, ["metaqs.el"], out_p)
            raw = out_p.read_text(encoding="utf-8")
            self.assertTrue(tasks.PackCodec.WMC_UNPACK_CMD in raw)
            self.assertTrue("python3 -c '" in raw)
            self.assertFalse("`" in raw)
            ver = tasks.PackCodec.unpackPack(out_p, verify_only=True)
            self.assertEqual(ver["verified_files"], ["metaqs.el"])

    def test_is_text_file_extended(self) -> None:
        """Recognizes code, shell, Lisp, Org, config, and log suffixes as text."""
        scanner = WorkspaceTreeScanner()
        for name in (
            "metaqs.el", "metaqs.sh", "notes.org", "run.jsonl",
            "rules.mk", "app.conf", "Makefile", ".gitignore",
        ):
            self.assertTrue(scanner.is_text_file(Path(name)), f"Expected text: {name}")
        self.assertFalse(scanner.is_text_file(Path("archive.zip")))

    def test_scan_skips_external_symlinks(self) -> None:
        """Skips external directory and file symlinks across scan and focus_subdirs."""
        from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier

        with (
            tempfile.TemporaryDirectory() as ws_td,
            tempfile.TemporaryDirectory() as ext_td,
        ):
            root = Path(ws_td).resolve()
            ext_root = Path(ext_td).resolve()

            ext_cas = ext_root / "cas_archive"
            (ext_cas / "0a").mkdir(parents=True)
            (ext_cas / "0a" / "cas_blob.json").write_text("{}\n", encoding="utf-8")
            ext_wmx = ext_root / "wmx_media"
            ext_wmx.mkdir(parents=True)
            for idx in range(30):
                (ext_wmx / f"clip_{idx:02d}.json").write_text("{}\n", encoding="utf-8")
            ext_doc = ext_root / "outside_note.md"
            ext_doc.write_text("# External\n", encoding="utf-8")

            qs_data = root / "qs" / "data"
            mm_data = root / "media" / "data"
            qs_data.mkdir(parents=True)
            mm_data.mkdir(parents=True)
            (qs_data / "local_qs.json").write_text('{"ok": 1}\n', encoding="utf-8")
            (mm_data / "local_mm.json").write_text('{"ok": 2}\n', encoding="utf-8")

            (qs_data / "archive").symlink_to(ext_cas, target_is_directory=True)
            (mm_data / "wmx").symlink_to(ext_wmx, target_is_directory=True)
            (mm_data / "outside_note.md").symlink_to(ext_doc)
            (mm_data / "unmounted").symlink_to(ext_root / "missing_drive")

            scanner = WorkspaceTreeScanner()
            full_rep = scanner.scan(root)
            self.assertTrue("local_qs.json" in full_rep)
            self.assertTrue("local_mm.json" in full_rep)
            for forbidden in ("cas_blob.json", "clip_00.json", "outside_note.md", "wmx/", "archive/"):
                self.assertFalse(forbidden in full_rep, f"Leaked {forbidden!r} in scan")

            focused_rep = scanner.scan(
                root,
                focus_subdirs=[
                    "qs/data/archive",
                    "qs/data/archive/0a",
                    "media/data/wmx",
                    "media/data/outside_note.md",
                    "media/data/unmounted",
                    "media",
                ],
            )
            self.assertTrue("Listed Files: 1 " in focused_rep)
            self.assertTrue("- local_mm.json |" in focused_rep)
            self.assertFalse("clip_00.json" in focused_rep)
            self.assertFalse("cas_blob.json" in focused_rep)
            self.assertFalse("- outside_note.md" in focused_rep)

            self.assertFalse(
                scanner.should_auto_collapse_data_subdir(mm_data / "wmx", root)
            )
            shard_wrap = mm_data / "hex_links"
            shard_wrap.mkdir(parents=True)
            (shard_wrap / "0a").symlink_to(ext_cas / "0a", target_is_directory=True)
            self.assertFalse(scanner.should_auto_collapse_data_subdir(shard_wrap, root))

        scanner_file = (
            PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "WorkspaceTreeScanner.py"
        )
        self.assertEqual(
            OoGranularityVerifier(PROJECT_ROOT.parent).verify_file(scanner_file), []
        )

    def test_summarize_collapsed_dir_ext_symlinks(self) -> None:
        """Skips external directory and file symlinks inside collapsed cache directories."""
        with (
            tempfile.TemporaryDirectory() as ws_td,
            tempfile.TemporaryDirectory() as ext_td,
        ):
            root = Path(ws_td).resolve()
            ext_root = Path(ext_td).resolve()
            (ext_root / "cas_store").mkdir(parents=True)
            (ext_root / "cas_store" / "huge.json").write_text('{"x": 1}\n', encoding="utf-8")
            ext_file = ext_root / "leaked_turn.json"
            ext_file.write_text('{"turn": 9}\n', encoding="utf-8")

            qs_data = root / "qs" / "data"
            inter_dir = qs_data / "intermediary"
            inter_dir.mkdir(parents=True)
            real_chat = inter_dir / "chat_local.json"
            real_chat.write_text('{"id": "c1"}\n', encoding="utf-8")
            (inter_dir / "ext_cas").symlink_to(
                ext_root / "cas_store", target_is_directory=True
            )
            (inter_dir / "leaked_turn.json").symlink_to(ext_file)
            (qs_data / "archive").symlink_to(
                ext_root / "cas_store", target_is_directory=True
            )

            scanner = WorkspaceTreeScanner()
            self.assertEqual(
                scanner.summarize_collapsed_dir(qs_data / "archive", root), (0, 0)
            )
            c_cnt, c_bytes = scanner.summarize_collapsed_dir(inter_dir, root)
            self.assertEqual(c_cnt, 1)
            self.assertEqual(c_bytes, real_chat.stat().st_size)

            rep = scanner.scan(root, focus_subdirs=["qs"])
            self.assertTrue("- [cache/archive] intermediary/ | 1 files," in rep)
            self.assertFalse("archive/" in rep)

    def test_scan_header(self) -> None:
        """Omits absolute host home paths from WORKSPACE INVENTORY headers."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "demo" / "bin").mkdir(parents=True)
            (root / "demo" / "bin" / "cli.py").write_text("X = 1\n", encoding="utf-8")
            rep = WorkspaceTreeScanner().scan(root, focus_subdirs=["demo"])
            first_line = rep.splitlines()[0]
            self.assertEqual(first_line, f"# WORKSPACE INVENTORY: {root.name}")
            self.assertFalse("/Users/" in first_line or "/home/" in first_line)


if __name__ == "__main__":
    unittest.main()
