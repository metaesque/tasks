"""Unit tests for mxy.tasks.CaptureLaunchAndDownloadHelper launch files & CLI staging."""

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB_PYTHON = PROJECTS_ROOT / "core" / "lib" / "python"
for _lib in (LIB_PYTHON, COMMON_LIB_PYTHON):
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy.tasks.CaptureDirectiveValidator import CaptureDirectiveValidator  # noqa: E402
from mxy.tasks.CaptureLaunchAndDownloadHelper import (  # noqa: E402
    CaptureLaunchAndDownloadHelper,
)
from mxy.tasks.CaptureParser import CaptureParser  # noqa: E402
from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class TestCaptureLaunchAndDownloadHelper(unittest.TestCase):
    """Verifies CLI sprint launch parsing, <=14-char pack slugs, data_only flags, and downloads."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for proj in ("alpha", "hcip", "tasks"):
            for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                (self.root / proj / sub).mkdir(parents=True, exist_ok=True)
        (self.root / "hcip" / "data" / "tasks").mkdir(parents=True, exist_ok=True)
        (self.root / "hcip" / "data" / "tasks" / "hcip_todo_v11.md").write_text(
            "# Tasks\n- [ ] **[T-1]** Task one\n", encoding="utf-8"
        )
        self.paths = WorkspacePaths(projects_root=self.root)
        self.paths.ensure_dirs()
        self.parser = CaptureParser(self.paths)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_parse_sprint_launch_text_and_dl(self) -> None:
        tagged = (
            "[SPRINT]\n"
            + json.dumps({
                "sprint_id": "sp-launch-1",
                "title": "Launch 1",
                "target_projects": ["alpha"],
                "prompt": "Explore alpha",
            })
            + "\n[/SPRINT]"
        )
        kind, payload, err = CaptureLaunchAndDownloadHelper.parse_sprint_launch_text(
            self.parser,
            tagged,
            CaptureDirectiveValidator.validate_sprint_seed_manifest,
            CaptureDirectiveValidator.validate_sprint_manifest,
        )
        self.assertIsNone(err)
        self.assertEqual(kind, "seed")
        assert payload is not None
        rec = CaptureLaunchAndDownloadHelper.write_pending_sprint_launch(
            self.paths, "seed", payload, source_file="test.json"
        )
        self.assertTrue(self.paths.pending_sprint_launch_path.is_file())
        self.assertEqual(rec["sprint_id"], "sp-launch-1")
        self.assertEqual(rec["name"], "Launch 1")
        self.assertLessEqual(len(rec["pack_name"]), 14)

        dl_dir = self.root / "_downloads"
        dl_dir.mkdir(parents=True, exist_ok=True)
        older = dl_dir / "code.txt"
        newer = dl_dir / "gemini-code (3).txt"
        done = dl_dir / "gemini-code (4).txt.done"
        older.write_text("old\n", encoding="utf-8")
        newer.write_text("new\n", encoding="utf-8")
        done.write_text("done\n", encoding="utf-8")
        now = newer.stat().st_mtime
        os.utime(older, (now - 30.0, now - 30.0))
        os.utime(newer, (now + 10.0, now + 10.0))

        found = CaptureLaunchAndDownloadHelper.find_newest_download(
            dl_dir, watermark_mtime=now + 5.0
        )
        self.assertEqual(found, newer)

    def test_parse_sprint_launch_text_name_data(self) -> None:
        raw_seed = json.dumps({
            "sprint_id": "P2.8",
            "name": "Human Sprint Name With Very Long Descriptive Context",
            "data_only": True,
            "target_projects": ["alpha"],
            "objective": "Summarize corpus artifacts.",
        })
        kind, payload, err = CaptureLaunchAndDownloadHelper.parse_sprint_launch_text(
            self.parser,
            raw_seed,
            CaptureDirectiveValidator.validate_sprint_seed_manifest,
            CaptureDirectiveValidator.validate_sprint_manifest,
        )
        self.assertIsNone(err)
        self.assertEqual(kind, "seed")
        assert payload is not None
        self.assertEqual(payload["name"], "Human Sprint Name With Very Long Descriptive Context")
        self.assertEqual(payload["title"], "Human Sprint Name With Very Long Descriptive Context")
        self.assertTrue(payload["data_only"])

        rec = CaptureLaunchAndDownloadHelper.write_pending_sprint_launch(
            self.paths, "seed", payload, source_file="wave.json"
        )
        self.assertEqual(rec["pack_name"], "sp_P2.8.txt")
        self.assertLessEqual(len(rec["pack_name"]), 14)
        self.assertTrue(rec["data_only"])

        bad_flag = json.dumps({
            "sprint_id": "P2.8",
            "name": "Invalid Data Only",
            "data_only": "true",
            "target_projects": ["alpha"],
            "objective": "Reject string data_only.",
        })
        _, _, bad_err = CaptureLaunchAndDownloadHelper.parse_sprint_launch_text(
            self.parser,
            bad_flag,
            CaptureDirectiveValidator.validate_sprint_seed_manifest,
            CaptureDirectiveValidator.validate_sprint_manifest,
        )
        self.assertIsNotNone(bad_err)
        self.assertIn("data_only", bad_err or "")

    def test_format_short_pack_name_and_data_rel(self) -> None:
        self.assertEqual(CaptureLaunchAndDownloadHelper.MAX_PACK_NAME_CHARS, 14)
        self.assertEqual(
            CaptureLaunchAndDownloadHelper.format_short_pack_name(),
            "pack.txt",
        )
        self.assertEqual(
            CaptureLaunchAndDownloadHelper.format_short_pack_name(sprint_id="P2.8"),
            "sp_P2.8.txt",
        )
        self.assertEqual(
            CaptureLaunchAndDownloadHelper.format_short_pack_name(sprint_id="P2.8", batch_id="B1A"),
            "P2.8_B1A.txt",
        )
        capped = CaptureLaunchAndDownloadHelper.format_short_pack_name(
            raw_name="very_long_descriptive_handoff_pack_filename_v12.txt"
        )
        self.assertTrue(capped.endswith(".txt"))
        self.assertLessEqual(len(capped), 14)

        batch_a = CaptureLaunchAndDownloadHelper.format_short_pack_name(
            sprint_id="P0-PICKER-TEST", batch_id="B1-picker-guard"
        )
        batch_b = CaptureLaunchAndDownloadHelper.format_short_pack_name(
            sprint_id="P0-PICKER-TEST", batch_id="B2-single-upload"
        )
        self.assertLessEqual(len(batch_a), 14)
        self.assertLessEqual(len(batch_b), 14)
        self.assertNotEqual(batch_a, batch_b)

        self.assertTrue(
            CaptureLaunchAndDownloadHelper.is_data_only_artifact_path("alpha/data/analysis/c1/summary.md")
        )
        self.assertFalse(
            CaptureLaunchAndDownloadHelper.is_data_only_artifact_path("alpha/data/sim_kernel.js")
        )
        self.assertFalse(
            CaptureLaunchAndDownloadHelper.is_data_only_artifact_path("alpha/lib/Mod.py")
        )

    def test_flow_clipboard_sprint_launch(self) -> None:
        """Verify sync_todos.py --clipboard stages pending_sprint_launch.json on first and repeat runs."""
        cli_path = PROJECT_ROOT / "bin" / "sync_todos.py"
        spec = importlib.util.spec_from_file_location("sync_todos_cli", cli_path)
        assert spec is not None and spec.loader is not None
        cli_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cli_mod)

        b5 = "\x60" * 5
        sprint_block = (
            f"{b5}text\n[SPRINT]\n"
            + json.dumps({
                "sprint_id": "sp-clip-wave-01",
                "title": "Clipboard Wave 01",
                "target_projects": ["alpha"],
                "batches": [
                    {
                        "id": "B1",
                        "title": "Batch 1",
                        "gear": "HIGH",
                        "expected_files": ["alpha/data/out.md"],
                        "run_tests": False,
                        "prompt": "Write out.md.",
                    }
                ],
            })
            + f"\n[/SPRINT]\n{b5}\n"
        )
        fake_cp = subprocess.CompletedProcess(args=["pbpaste"], returncode=0, stdout=sprint_block, stderr="")

        with patch.object(cli_mod.subprocess, "run", return_value=fake_cp):
            with patch.object(
                sys,
                "argv",
                ["sync_todos.py", "--projects-root", str(self.root), "--clipboard", "--no-open"],
            ):
                cli_mod.main()
            self.assertTrue(self.paths.pending_sprint_launch_path.is_file())
            first_obj = json.loads(self.paths.pending_sprint_launch_path.read_text(encoding="utf-8"))
            self.assertEqual(first_obj["kind"], "manifest")
            self.assertEqual(first_obj["sprint_id"], "sp-clip-wave-01")
            self.assertTrue(first_obj["data_only"])
            self.assertLessEqual(len(first_obj["pack_name"]), 14)

            self.paths.pending_sprint_launch_path.unlink()
            with patch.object(
                sys,
                "argv",
                ["sync_todos.py", "--projects-root", str(self.root), "--clipboard", "--no-open"],
            ):
                cli_mod.main()
            self.assertTrue(self.paths.pending_sprint_launch_path.is_file())

    def test_flow_cached_workspace_coalesce(self) -> None:
        """Verify concurrent cold GET /workspace-files calls run compute_fn only once."""
        import threading
        import time
        from mxy.tasks.BridgeConcurrencyCoordinator import BridgeConcurrencyCoordinator

        BridgeConcurrencyCoordinator.reset_state()
        calls = 0
        barrier = threading.Barrier(4)

        def slow_compute():
            nonlocal calls
            calls += 1
            time.sleep(0.04)
            return [{"rel_path": "hcip/data/tasks/hcip_todo_v11.md", "bytes": 30}]

        results = []

        def worker():
            barrier.wait(timeout=2.0)
            results.append(
                BridgeConcurrencyCoordinator.cached_list_workspace_files(
                    self.paths, None, slow_compute
                )
            )

        threads = [threading.Thread(target=worker) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=5.0)

        self.assertEqual(calls, 1)
        self.assertEqual(len(results), 4)

    def test_oo_granularity_bounds(self) -> None:
        verifier = OoGranularityVerifier(PROJECTS_ROOT)
        src_path = (
            PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "CaptureLaunchAndDownloadHelper.py"
        )
        violations = verifier.inspect_python_file(
            "tasks/lib/python/mxy/tasks/CaptureLaunchAndDownloadHelper.py",
            src_path.read_text(encoding="utf-8"),
        )
        self.assertEqual(violations, [])


if __name__ == "__main__":
    unittest.main()
