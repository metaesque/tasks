"""Unit tests for mxy.tasks.QuarantineShardInspector shard validation, sync, & OO bounds."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB_PYTHON = PROJECTS_ROOT / "core" / "lib" / "python"
for _lib in (LIB_PYTHON, COMMON_LIB_PYTHON):
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy.tasks.CaptureParser import CaptureParser  # noqa: E402
from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.QuarantineManager import QuarantineManager  # noqa: E402
from mxy.tasks.QuarantineShardInspector import QuarantineShardInspector  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class TestQuarantineShardInspector(unittest.TestCase):
    """Verifies broken-to-clean shard inspection, raw_capture sync, channels, and OO bounds."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
            (self.root / "alpha" / sub).mkdir(parents=True, exist_ok=True)
            (self.root / "tasks" / sub).mkdir(parents=True, exist_ok=True)
        (self.root / "hcip" / "data" / "tasks").mkdir(parents=True, exist_ok=True)
        self.paths = WorkspacePaths(projects_root=self.root)
        self.paths.ensure_dirs()
        self.parser = CaptureParser(self.paths)
        self.mgr = QuarantineManager(self.paths, scope_id="gemx_404")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_inspects_broken_shard_syncs_edited_raw_capture_and_validates_channels(self) -> None:
        missing_res = QuarantineShardInspector.inspect_and_validate(self.mgr)
        self.assertFalse(missing_res["exists"])
        self.assertFalse(missing_res["ok"])

        bad_capture = (
            "[FILE:alpha/lib/mod.py]\ndef broken(:\n[/FILE:alpha/lib/mod.py]\n"
            "[TODO]\n- [ ] **[T-1]** Verify shard\n[/TODO]\n"
        )
        parsed_bad = self.parser.parse_with_quarantine(bad_capture)
        q_info = self.mgr.save_quarantine(bad_capture, parsed_bad, source_label="unit-test")
        self.assertEqual(q_info["broken_file_count"], 1)

        insp_bad = QuarantineShardInspector.inspect_and_validate(self.mgr)
        self.assertTrue(insp_bad["exists"])
        self.assertFalse(insp_bad["ok"])
        self.assertIn("BROKEN", self.mgr.paths.quarantine_errors_path.read_text(encoding="utf-8"))

        raw_cap = self.mgr.paths.quarantine_raw_capture_path
        fixed_capture = (
            "[FILE:alpha/lib/mod.py]\ndef fixed() -> int:\n    return 9\n[/FILE:alpha/lib/mod.py]\n"
            "[TODO]\n- [ ] **[T-1]** Verify shard\n[/TODO]\n"
        )
        raw_cap.write_text(fixed_capture, encoding="utf-8")
        bumped = raw_cap.stat().st_mtime + 5.0
        os.utime(raw_cap, (bumped, bumped))

        insp_fixed = QuarantineShardInspector.inspect_and_validate(self.mgr)
        self.assertTrue(insp_fixed["ok"], msg=str(insp_fixed.get("errors")))
        self.assertEqual(insp_fixed["file_count"], 1)
        self.assertEqual(len(insp_fixed["blocks"]["TODO"]), 1)
        self.assertFalse(self.mgr.paths.quarantine_prev_dir.exists())

        manifest = json.loads(
            (self.mgr.paths.quarantine_dir / QuarantineManager.MANIFEST_FILENAME).read_text(
                encoding="utf-8"
            )
        )
        self.assertEqual(manifest["broken_file_count"], 0)
        self.assertEqual(manifest["scope_id"], "gemx_404")

    def test_validates_and_promotes_quarantined_markdown_patch_block(self) -> None:
        md_rel = "alpha/docs/SPEC.md"
        md_abs = self.root / md_rel
        md_abs.parent.mkdir(parents=True, exist_ok=True)
        md_abs.write_text("# Spec\n\nIntro.\n\n## Goals\n\nOld goals.\n", encoding="utf-8")

        q_dir = self.mgr.paths.quarantine_dir
        pb_dir = q_dir / self.mgr.PATCH_BLOCKS_DIRNAME
        pb_dir.mkdir(parents=True, exist_ok=True)
        pb_file = pb_dir / "01_SPEC_md.json"
        pb_file.write_text(
            '{\n  "rel_path": "alpha/docs/SPEC.md",\n'
            '  "content": "@@ replace Spec >> Missing\\n## Missing\\n\\nNope.\\n"\n}\n',
            encoding="utf-8",
        )
        bad_check = QuarantineShardInspector.inspect_and_validate(self.mgr)
        self.assertFalse(bad_check["ok"])

        pb_file.write_text(
            '{\n  "rel_path": "alpha/docs/SPEC.md",\n'
            '  "content": "@@ replace Spec >> Goals\\n## Goals\\n\\nVerified Markdown goals.\\n"\n}\n',
            encoding="utf-8",
        )
        ok_check = QuarantineShardInspector.inspect_and_validate(self.mgr)
        self.assertTrue(ok_check["ok"], msg=ok_check.get("error_summary"))
        self.assertEqual(ok_check["blocks"].get("RESOLVED_PATCH_COUNT"), 1)

        promoted, promo_res = self.mgr.apply_quarantine(
            self.paths.resolve_targets(), self.mgr.applier.load_state(), "q-md-test"
        )
        self.assertTrue(promoted, msg=str(promo_res))
        self.assertIn("Verified Markdown goals.", md_abs.read_text(encoding="utf-8"))

    def test_rejects_mixed_turn0_sprint_and_file_in_quarantine(self) -> None:
        mixed_capture = (
            "[SPRINT]\n"
            + json.dumps({
                "sprint_id": "sp-mix",
                "title": "Mixed",
                "target_projects": ["alpha"],
                "batches": [{
                    "id": "1",
                    "title": "B1",
                    "gear": "MED",
                    "expected_files": ["alpha/lib/x.py"],
                    "run_tests": True,
                    "prompt": "Write x.py",
                }],
            })
            + "\n[/SPRINT]\n"
            "[FILE:alpha/lib/x.py]\nx = 1\n[/FILE:alpha/lib/x.py]\n"
        )
        parsed = self.parser.parse_with_quarantine(mixed_capture)
        self.mgr.save_quarantine(mixed_capture, parsed, source_label="mix-test")
        insp = QuarantineShardInspector.inspect_and_validate(self.mgr)
        self.assertFalse(insp["ok"])
        self.assertTrue(any(e["channel"] == "SPRINT" for e in insp["errors"]))

    def test_satisfies_oo_granularity_verifier_bounds(self) -> None:
        verifier = OoGranularityVerifier(PROJECTS_ROOT)
        src_path = (
            PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "QuarantineShardInspector.py"
        )
        violations = verifier.inspect_python_file(
            "tasks/lib/python/mxy/tasks/QuarantineShardInspector.py",
            src_path.read_text(encoding="utf-8"),
        )
        self.assertEqual(violations, [])


if __name__ == "__main__":
    unittest.main()
