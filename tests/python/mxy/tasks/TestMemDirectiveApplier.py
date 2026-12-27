#!/usr/bin/env python3
"""Unit tests for mxy.tasks.MemDirectiveApplier and Mode B [MEM] wiring."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
for _cand in (
    PROJECT_ROOT / "lib" / "python",
    PROJECTS_ROOT / "core" / "lib" / "python",
):
    if _cand.is_dir() and str(_cand) not in sys.path:
        sys.path.insert(0, str(_cand))

from mxy.tasks.CaptureDirectiveValidator import CaptureDirectiveValidator  # noqa: E402
from mxy.tasks.CaptureParser import CaptureParser  # noqa: E402
from mxy.tasks.CodeValidator import CodeValidator  # noqa: E402
from mxy.tasks.LedgerApplier import LedgerApplier  # noqa: E402
from mxy.tasks.MemDirectiveApplier import MemDirectiveApplier  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class TestMemDirectiveApplier(unittest.TestCase):
    """Verify decoupled [MEM] validation, coexistence, quarantine, and idempotent apply."""

    @staticmethod
    def _make_workspace(tmp: str) -> Tuple[WorkspacePaths, Dict[str, Path]]:
        """Create an isolated temporary projects root with zero mxy.qs dependencies."""
        root = (Path(tmp) / "projects").resolve()
        (root / "tasks" / "data").mkdir(parents=True, exist_ok=True)
        (root / "hcip" / "data").mkdir(parents=True, exist_ok=True)
        paths = WorkspacePaths(projects_root=root, domain_project="hcip")
        targets = {
            "TODO": root / "hcip" / "data" / "todo_v11.md",
            "REM": root / "hcip" / "data" / "playbook_v11.md",
            "ADD": root / "hcip" / "data" / "addendum_v11.md",
            "JSON": root / "hcip" / "data" / "mail" / "draft_output.json",
        }
        return paths, targets

    def test_validate_record_and_do_not_ingest(self) -> None:
        """Verify backtick/em-dash sanitization, name rules, and DO-NOT-INGEST rejection."""
        rec = MemDirectiveApplier.validate_record(
            {
                "slug": "meta_x_notation",
                "category": "notation",
                "summary": "Wade Martin Holst authors \x60Meta(X)\x60\u2014parameterized systems.",
                "details": "Reviewed with Paige Fletcher.",
            },
            default_recorded_at="2026-12-05T20:00:00Z",
            default_source_ref="chat_turn_1",
        )
        self.assertEqual(rec["kind"], "MEM")
        self.assertEqual(rec["scope"], "user")
        self.assertNotIn("\x60", rec["summary"])
        self.assertNotIn("\u2014", rec["summary"])
        self.assertIn("Wade Holst", rec["summary"])
        self.assertIn("Paige Holst", rec["details"])

        with self.assertRaises(ValueError):
            MemDirectiveApplier.validate_record(
                {
                    "slug": "rumor_item",
                    "summary": "[DO-NOT-INGEST-PERSONAL-OR-THIRD-PARTY] private rumor",
                }
            )

    def test_validate_mem_directive_formats(self) -> None:
        """Verify JSON object, JSON array, and JSONL parsing via CaptureDirectiveValidator."""
        validator = CodeValidator()
        obj_recs, obj_err = CaptureDirectiveValidator.validate_mem_directive(
            validator,
            '{\n  "slug": "flat_fee",\n  "category": "preference",\n  "summary": "Prefers flat-fee retainers."\n}',
        )
        self.assertIsNone(obj_err)
        assert obj_recs is not None
        self.assertEqual(len(obj_recs), 1)

        arr_recs, arr_err = CaptureDirectiveValidator.validate_mem_directive(
            validator,
            '[{"slug":"a","summary":"One"},{"kind":"STORY","story_slug":"b","summary":"Two"}]',
        )
        self.assertIsNone(arr_err)
        assert arr_recs is not None
        self.assertEqual([r["kind"] for r in arr_recs], ["MEM", "STORY"])
        self.assertEqual(arr_recs[1]["story_slug"], "b")

        jsonl_recs, jsonl_err = CaptureDirectiveValidator.validate_mem_directive(
            validator,
            '{"slug":"m1","summary":"First line"}\n{"slug":"m2","summary":"Second line"}',
        )
        self.assertIsNone(jsonl_err)
        assert jsonl_recs is not None
        self.assertEqual(len(jsonl_recs), 2)

        bad_recs, bad_err = CaptureDirectiveValidator.validate_mem_directive(
            validator,
            '{"slug":"ok","summary":"Good"}\n{"slug":"broken",',
        )
        self.assertIsNone(bad_recs)
        self.assertIn("line 2", bad_err or "")

    def test_reconcile_coexistence_and_file_ignore(self) -> None:
        """Verify standalone [MEM], [FILE] literal immunity, and READ/PROBE/SPRINT blocks."""
        with tempfile.TemporaryDirectory() as tmp:
            paths, _ = self._make_workspace(tmp)
            parser = CaptureParser(paths)

            tag_kind, tag_name, tag_arg = parser.match_tag_line("[MEM]")
            self.assertEqual((tag_kind, tag_name, tag_arg), ("OPEN", "MEM", None))

            mixed_ok = parser.parse_with_quarantine(
                "[FILE:hcip/docs/guide.md]\n"
                "Example syntax:\n"
                "[MEM]\n"
                "not json inside file body\n"
                "[/MEM]\n"
                "[/FILE:hcip/docs/guide.md]\n\n"
                "[MEM]\n"
                '{"slug":"async_docs","category":"preference","summary":"Prefers async docs."}\n'
                "[/MEM]\n"
            )
            self.assertTrue(mixed_ok["ok"], mixed_ok["error_summary"])
            self.assertEqual(len(mixed_ok["blocks"]["FILE"]), 1)
            self.assertEqual(len(mixed_ok["blocks"]["MEM"]), 1)

            mixed_read = parser.parse_with_quarantine(
                "[READ]\nhcip/docs/guide.md\n[/READ]\n"
                '[MEM]\n{"slug":"x","summary":"y"}\n[/MEM]\n'
            )
            self.assertFalse(mixed_read["ok"])
            self.assertIn("[READ]", mixed_read["error_summary"] or "")

            mixed_probe = parser.parse_with_quarantine(
                "[PROBE]\ncmd: ls\n[/PROBE]\n"
                '[MEM]\n{"slug":"x","summary":"y"}\n[/MEM]\n'
            )
            self.assertFalse(mixed_probe["ok"])
            self.assertIn("[PROBE]", mixed_probe["error_summary"] or "")

    def test_apply_blocks_idempotent_and_decoupled(self) -> None:
        """Verify LedgerApplier writes memories.jsonl, MEMORY.md, and STORIES_INDEX.md."""
        with tempfile.TemporaryDirectory() as tmp:
            paths, targets = self._make_workspace(tmp)
            parser = CaptureParser(paths)
            applier = LedgerApplier(paths)
            state = applier.load_state()

            capture = (
                "[MEM]\n"
                '{"kind":"MEM","scope":"workspace","category":"notation","slug":"meta_x","summary":"Meta(X) parameterized abstraction family."}\n'
                '{"kind":"STORY","scope":"user","category":"biography","story_slug":"kodiak_camping","summary":"Sleeps in 10x14 Kodiak tent on stays.","recorded_at":"2026-06-15","source_ref":"@chat:c1"}\n'
                "[/MEM]\n"
            )
            parsed = parser.parse_with_quarantine(capture)
            self.assertTrue(parsed["ok"], parsed["error_summary"])

            counts1, rels1, err1 = applier.apply_blocks(
                parsed["blocks"], targets, state, "unit_test_turn_1"
            )
            self.assertIsNone(err1)
            self.assertEqual(counts1["MEM"], 2)
            self.assertIn("qs/data/memory/memories.jsonl", rels1)
            self.assertIn("qs/data/memory/MEMORY.md", rels1)
            self.assertIn("qs/data/memory/STORIES_INDEX.md", rels1)

            jsonl_path = paths.projects_root / "qs" / "data" / "memory" / "memories.jsonl"
            first_bytes = jsonl_path.read_text(encoding="utf-8")
            self.assertEqual(len(first_bytes.splitlines()), 2)

            counts2, _rels2, err2 = applier.apply_blocks(
                parsed["blocks"], targets, state, "unit_test_turn_1"
            )
            self.assertIsNone(err2)
            self.assertEqual(counts2["MEM"], 2)
            self.assertEqual(jsonl_path.read_text(encoding="utf-8"), first_bytes)

            src_code = (PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "MemDirectiveApplier.py").read_text(
                encoding="utf-8"
            )
            self.assertNotIn("from mxy.qs", src_code)
            self.assertNotIn("import mxy.qs", src_code)


if __name__ == "__main__":
    unittest.main()
