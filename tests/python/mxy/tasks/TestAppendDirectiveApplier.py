"""Unit tests for mxy.tasks.AppendDirectiveApplier validation, redirects, & tail dedup."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Set

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB_PYTHON = PROJECTS_ROOT / "core" / "lib" / "python"
for _lib in (LIB_PYTHON, COMMON_LIB_PYTHON):
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy.tasks.AppendDirectiveApplier import AppendDirectiveApplier  # noqa: E402
from mxy.tasks.CodeValidator import CodeValidator  # noqa: E402
from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class TestAppendDirectiveApplier(unittest.TestCase):
    """Verify [APPEND:rel/path] extension gating, .jsonl validation, & tail-hash dedup."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for proj in ("tasks", "chatx", "hcip"):
            for req in WorkspacePaths.FORMAL_PROJECT_DIRS:
                (self.root / proj / req).mkdir(parents=True, exist_ok=True)
        self.paths = WorkspacePaths(projects_root=self.root)
        self.paths.ensure_dirs()
        self.validator = CodeValidator()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_validate_append_directive_allowed(self) -> None:
        for rel_p, body in (
            ("tasks/docs/CHANGELOG.md", "## v1.13.11\n\n- Added lock-safe APPEND."),
            ("tasks/docs/NOTES.markdown", "### Decision\n\nApproved."),
            ("tasks/data/events.jsonl", '{"seq":1,"ok":true}\n{"seq":2,"ok":true}'),
            ("tasks/data/audit.txt", "2026-12-03 line 1"),
            ("hcip/data/quotes.csv", "vendor,amount_cad\nSimson-Maxwell,125000"),
        ):
            parsed, err = AppendDirectiveApplier.validate_append_directive(
                self.paths, self.validator, rel_p, body
            )
            self.assertIsNone(err, msg=f"Unexpected error for {rel_p}: {err}")
            assert parsed is not None
            self.assertEqual(parsed[0], rel_p)
            self.assertTrue(parsed[2].endswith("\n"))

        bad_jsonl, j_err = AppendDirectiveApplier.validate_append_directive(
            self.paths, self.validator, "tasks/data/events.jsonl", '{"ok":true}\n{bad_json}'
        )
        self.assertIsNone(bad_jsonl)
        self.assertIn("line 2", j_err or "")
        self.assertIn(".jsonl", j_err or "")

    def test_validate_append_directive_redirects(self) -> None:
        for code_rel in (
            "tasks/lib/python/mxy/tasks/Mod.py",
            "chatx/lib/javascript/mxy/chatx/View.js",
            "chatx/lib/javascript/mxy/chatx/Util.mjs",
            "chatx/manifest.json",
        ):
            parsed, err = AppendDirectiveApplier.validate_append_directive(
                self.paths, self.validator, code_rel, "x = 1\n"
            )
            self.assertIsNone(parsed)
            self.assertIn(f"[PATCH:{code_rel}]", err or "")

        part_res, part_err = AppendDirectiveApplier.validate_append_directive(
            self.paths, self.validator, "tasks/docs/NOTES.md PART=1/2", "Chunk"
        )
        self.assertIsNone(part_res)
        self.assertIn("PART=k/N is not supported", part_err or "")

        html_res, html_err = AppendDirectiveApplier.validate_append_directive(
            self.paths, self.validator, "hcip/data/site.html", "<p>Hi</p>"
        )
        self.assertIsNone(html_res)
        self.assertIn("Unsupported extension", html_err or "")

    def test_validate_append_directive_containment(self) -> None:
        for unsafe_rel in ("../escape.txt", "/etc/passwd", "tasks/docs/a.md.bak", ""):
            parsed, err = AppendDirectiveApplier.validate_append_directive(
                self.paths, self.validator, unsafe_rel, "data"
            )
            self.assertIsNone(parsed)
            self.assertIsNotNone(err)

        empty_res, empty_err = AppendDirectiveApplier.validate_append_directive(
            self.paths, self.validator, "tasks/data/log.txt", "   \n\n  "
        )
        self.assertIsNone(empty_res)
        self.assertIn("Empty", empty_err or "")

    def test_validate_append_directive_overlay(self) -> None:
        """Permits overlay APPEND targets and rejects external symlink escapes."""
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as td:
            base = Path(td).resolve()
            ov_root = base / "vault" / "local"
            outside = base / "outside"
            (ov_root / "config").mkdir(parents=True)
            (ov_root / "tasks" / "data").mkdir(parents=True)
            outside.mkdir(parents=True)
            (self.root / "config").mkdir(parents=True, exist_ok=True)
            (self.root / "config" / "local").symlink_to(
                ov_root / "config", target_is_directory=True
            )
            (self.root / "tasks" / "data" / "local").symlink_to(
                ov_root / "tasks" / "data", target_is_directory=True
            )
            (ov_root / "config" / "escape.txt").symlink_to(outside / "leak.txt")

            with patch.dict("os.environ", {"METAXY_ROOT": str(base / "vault")}, clear=False):
                parsed_cfg, err_cfg = AppendDirectiveApplier.validate_append_directive(
                    self.paths, self.validator, "config/local/notes.md", "## Note\n"
                )
                self.assertIsNone(err_cfg)
                assert parsed_cfg is not None
                self.assertEqual(parsed_cfg[0], "config/local/notes.md")
                self.assertEqual(parsed_cfg[1], ov_root / "config" / "notes.md")

                parsed_dat, err_dat = AppendDirectiveApplier.validate_append_directive(
                    self.paths, self.validator, "tasks/data/local/events.jsonl", '{"ok":true}\n'
                )
                self.assertIsNone(err_dat)
                assert parsed_dat is not None
                self.assertEqual(parsed_dat[0], "tasks/data/local/events.jsonl")

                bad, bad_err = AppendDirectiveApplier.validate_append_directive(
                    self.paths, self.validator, "config/local/escape.txt", "leak\n"
                )
                self.assertIsNone(bad)
                self.assertIsNotNone(bad_err)

    def test_apply_append_entries_deduplicates_tail(self) -> None:
        md_p = self.root / "tasks" / "docs" / "CHANGELOG.md"
        md_p.write_text("# Changelog\n\n## v1.13.10\n\n- Prior entry.\n", encoding="utf-8")
        jsonl_p = self.root / "tasks" / "data" / "ledger.jsonl"
        jsonl_p.write_text('{"id": 1, "owner": "Wade Holst"}\n', encoding="utf-8")

        seen: Set[str] = set()
        entries = [
            ("tasks/docs/CHANGELOG.md", md_p, "## v1.13.11\n\n- Lock-safe append.\n"),
            ("tasks/data/ledger.jsonl", jsonl_p, '{"owner":"Wade Holst","id":2}\n'),
        ]
        cnt1, rels1, err1 = AppendDirectiveApplier.apply_append_entries(
            self.paths, entries, seen, source_label="test-b5"
        )
        self.assertIsNone(err1)
        self.assertEqual(cnt1, 2)
        self.assertEqual(rels1, ["tasks/docs/CHANGELOG.md", "tasks/data/ledger.jsonl"])
        md_after_1 = md_p.read_text(encoding="utf-8")
        self.assertIn("- Prior entry.\n\n## v1.13.11\n\n- Lock-safe append.\n", md_after_1)
        self.assertEqual(len(jsonl_p.read_text(encoding="utf-8").splitlines()), 2)

        reordered_jsonl = [
            ("tasks/docs/CHANGELOG.md", md_p, "## v1.13.11\n\n- Lock-safe append.\n"),
            ("tasks/data/ledger.jsonl", jsonl_p, '{"id": 2, "owner": "Wade Holst"}\n'),
        ]
        cnt2, rels2, err2 = AppendDirectiveApplier.apply_append_entries(
            self.paths, reordered_jsonl, set(), source_label="test-b5-retry"
        )
        self.assertIsNone(err2)
        self.assertEqual(cnt2, 0)
        self.assertEqual(rels2, [])
        self.assertEqual(md_p.read_text(encoding="utf-8"), md_after_1)
        self.assertEqual(len(jsonl_p.read_text(encoding="utf-8").splitlines()), 2)

    def test_supports_path_and_isolated_import(self) -> None:
        self.assertTrue(AppendDirectiveApplier.supports_path("tasks/docs/CHANGELOG.md"))
        self.assertFalse(AppendDirectiveApplier.supports_path("tasks/lib/Mod.py"))
        env = dict(os.environ)
        env["PYTHONPATH"] = str(LIB_PYTHON)
        proc = subprocess.run(
            [
                sys.executable,
                "-c",
                "import mxy.tasks; assert hasattr(mxy.tasks, 'AppendDirectiveApplier')",
            ],
            env=env,
            capture_output=True,
            text=True,
            timeout=10.0,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)

    def test_oo_granularity_bounds(self) -> None:
        verifier = OoGranularityVerifier(PROJECTS_ROOT)
        src_path = PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "AppendDirectiveApplier.py"
        violations = verifier.inspect_python_file(
            "tasks/lib/python/mxy/tasks/AppendDirectiveApplier.py",
            src_path.read_text(encoding="utf-8"),
        )
        self.assertEqual(violations, [])


if __name__ == "__main__":
    unittest.main()
