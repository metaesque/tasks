"""Unit tests for mxy.tasks.CaptureFenceCategoryValidator and style bounds."""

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

from mxy import tasks  # noqa: E402


class TestCaptureFenceCategoryValidator(unittest.TestCase):
    """Verify single-category Mode B validation and historical replay mode."""

    def test_classifyChannel_all_categories(self) -> None:
        """Map all canonical Mode B tags onto the 7 execution categories."""
        v_cls = tasks.CaptureFenceCategoryValidator
        for ch in ("FILE", "FILE_PART", "PATCH", "APPEND", "SPRINT_UPDATE", "MEM", "RFQ", "JSON", "TODO", "REM", "ADD"):
            self.assertEqual(v_cls.classifyChannel(ch), "write")
        self.assertEqual(v_cls.classifyChannel("read"), "discovery")
        self.assertEqual(v_cls.classifyChannel("PROBE"), "discovery")
        self.assertEqual(v_cls.classifyChannel("EMAIL_READ"), "discovery")
        self.assertEqual(v_cls.classifyChannel("EXEC"), "exec")
        self.assertEqual(v_cls.classifyChannel("ATTACH"), "attach")
        self.assertEqual(v_cls.classifyChannel("SPRINT"), "sprint")
        self.assertEqual(v_cls.classifyChannel("SPRINT_SEED"), "sprint")
        self.assertEqual(v_cls.classifyChannel("FORM"), "form")
        self.assertEqual(v_cls.classifyChannel("EMAIL_DRAFT"), "email_draft")
        self.assertIsNone(v_cls.classifyChannel("UNKNOWN"))

    def test_validateParseResult_single_and_mixed(self) -> None:
        """Allow intra-category sets and reject live cross-category mixing."""
        v_cls = tasks.CaptureFenceCategoryValidator
        cat_w, err_w = v_cls.validateParseResult({
            "FILE": [("a.py", Path("a.py"), "x=1\n")],
            "PATCH": [("b.py", Path("b.py"), "@@ replace f\ndef f():\n    pass\n")],
            "APPEND": [("c.md", Path("c.md"), "note\n")],
            "SPRINT_UPDATE": [{"op": "append_manual_actions"}],
            "TODO": ["- [ ] task"],
        })
        self.assertEqual(cat_w, "write")
        self.assertIsNone(err_w)

        cat_d, err_d = v_cls.validateParseResult({
            "READ": ["AGENTS.md"],
            "PROBE": ["cmd: ls"],
            "EMAIL_READ": [{"query": "from:alice@example.com"}],
        })
        self.assertEqual(cat_d, "discovery")
        self.assertIsNone(err_d)

        cat_ed, err_ed = v_cls.validateParseResult({
            "EMAIL_DRAFT": [{"to": ["a@example.com"], "subject": "Hi", "body_md": "ok"}],
        })
        self.assertEqual(cat_ed, "email_draft")
        self.assertIsNone(err_ed)

        cat_f, err_f = v_cls.validateParseResult({"FORM": [{"fields": [{"field_id": "a", "value": "1"}]}]})
        self.assertEqual(cat_f, "form")
        self.assertIsNone(err_f)

        for bad_blocks, needle in (
            ({"FILE": [("a.py", Path("a.py"), "x=1")], "EXEC": [{"command": "ls"}]}, "Single-category"),
            ({"PATCH": [("a.py", Path("a.py"), "h")], "ATTACH": [{"target": "new"}]}, "Single-category"),
            ({"EXEC": [{"command": "ls"}], "ATTACH": [{"target": "new"}]}, "Single-category"),
            ({"MEM": [{"slug": "m1"}], "READ": ["AGENTS.md"]}, "Zero Blind Patching"),
            ({"FILE": [("a.py", Path("a.py"), "x=1")], "EMAIL_READ": [{"query": "a"}]}, "Zero Blind Patching"),
            ({"EMAIL_READ": [{"query": "a"}], "EMAIL_DRAFT": [{"to": ["a@b.com"]}]}, "Zero Blind Patching"),
            ({"FILE": [("a.py", Path("a.py"), "x=1")], "EMAIL_DRAFT": [{"to": ["a@b.com"]}]}, "Human-gated email staging"),
            ({"TODO": ["- [ ] t"], "SPRINT": [{"sprint_id": "S1"}]}, "Turn-0 Zero-Code Planning"),
            ({"FORM": [{"fields": []}], "FILE": [("a.py", Path("a.py"), "x=1")]}, "Single-category"),
            ({"FORM": [{"fields": []}], "EXEC": [{"command": "ls"}]}, "Single-category"),
        ):
            cat_bad, err_bad = v_cls.validateParseResult(bad_blocks)
            self.assertIsNone(cat_bad)
            self.assertTrue(
                needle in (err_bad or ""),
                f"Missing {needle!r} in {err_bad!r}",
            )

    def test_validateParseResult_historical_replay(self) -> None:
        """Allow legacy write/attach/exec companion blocks on historical replay."""
        v_cls = tasks.CaptureFenceCategoryValidator
        legacy_mix = {
            "blocks": {"FILE": [("a.py", Path("a.py"), "x=1")], "ATTACH": [{"target": "new"}], "EXEC": [{"command": "ls"}]},
            "errors": [],
        }
        cat_live, err_live = v_cls.validateParseResult(legacy_mix, allow_historical_replay=False)
        self.assertIsNone(cat_live)
        self.assertIsNotNone(err_live)

        cat_hist, err_hist = v_cls.validateParseResult(legacy_mix, allow_historical_replay=True)
        self.assertEqual(cat_hist, "write")
        self.assertIsNone(err_hist)

        cat_blind, err_blind = v_cls.validateParseResult(
            {"FILE": [("a.py", Path("a.py"), "x=1")], "PROBE": ["cmd: ls"]},
            allow_historical_replay=True,
        )
        self.assertIsNone(cat_blind)
        self.assertTrue("Zero Blind Patching" in (err_blind or ""))

        cat_sp, err_sp = v_cls.validateParseResult(
            {"FILE": [("a.py", Path("a.py"), "x=1")], "SPRINT_SEED": [{"sprint_id": "S1"}]},
            allow_historical_replay=True,
        )
        self.assertIsNone(cat_sp)
        self.assertTrue("Turn-0 Zero-Code Planning" in (err_sp or ""))

        cat_fm, err_fm = v_cls.validateParseResult(
            {"FILE": [("a.py", Path("a.py"), "x=1")], "FORM": [{"fields": []}]},
            allow_historical_replay=True,
        )
        self.assertIsNone(cat_fm)
        self.assertTrue("Single-category" in (err_fm or ""))

    def test_validateRawFence_ignores_code_literals(self) -> None:
        """Ignore embedded code literals and classify EMAIL_READ and EMAIL_DRAFT."""
        v_cls = tasks.CaptureFenceCategoryValidator
        ticks5 = chr(96) * 5
        code_with_literals = (
            f"{ticks5}text\n"
            "A prose comment line outside tags.\n"
            "[FILE:tasks/tests/Sample.py]\n"
            'RAW = "[EXEC]\\necho spoof\\n[/EXEC]\\n[EMAIL_DRAFT]\\n{}\\n[/EMAIL_DRAFT]"\n'
            "[/FILE:tasks/tests/Sample.py]\n"
            f"{ticks5}\n"
        )
        self.assertEqual(v_cls.scanRawFenceChannels(code_with_literals), ["FILE"])
        cat, err = v_cls.validateRawFence(code_with_literals)
        self.assertEqual(cat, "write")
        self.assertIsNone(err)

        inline_read = f"{ticks5}text\n[READ] AGENTS.md\n[EMAIL_READ]\n{{\"query\":\"x\"}}\n[/EMAIL_READ]\n{ticks5}\n"
        self.assertEqual(v_cls.validateRawFence(inline_read), ("discovery", None))

        draft_raw = f"{ticks5}text\n[EMAIL_DRAFT]\n{{\"to\":\"a@b.com\"}}\n[/EMAIL_DRAFT]\n{ticks5}\n"
        self.assertEqual(v_cls.validateRawFence(draft_raw), ("email_draft", None))

        form_raw = f"{ticks5}text\n[FORM]\n{{\"fields\":[]}}\n[/FORM]\n{ticks5}\n"
        self.assertEqual(v_cls.validateRawFence(form_raw), ("form", None))

        mixed_raw = (
            f"{ticks5}text\n"
            "[FILE:tasks/lib/a.py]\nx = 1\n[/FILE:tasks/lib/a.py]\n"
            "[EXEC]\necho real\n[/EXEC]\n"
            f"{ticks5}\n"
        )
        cat_m, err_m = v_cls.validateRawFence(mixed_raw)
        self.assertIsNone(cat_m)
        self.assertTrue("write ([FILE]) + exec ([EXEC])" in (err_m or ""))
        cat_mh, err_mh = v_cls.validateRawFence(mixed_raw, allow_historical_replay=True)
        self.assertEqual(cat_mh, "write")
        self.assertIsNone(err_mh)

    def test_flow_reconcile_and_static_verifiers(self) -> None:
        """Verify reconcileParseResult integration, OO bounds, and OrwStyle."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            (root / "tasks" / "data").mkdir(parents=True, exist_ok=True)
            paths = tasks.WorkspacePaths(projects_root=root)
            parser = tasks.CaptureParser(paths)
            res = parser.parse_with_quarantine(
                "[FILE:tasks/data/a.txt]\nhi\n[/FILE:tasks/data/a.txt]\n"
                "[EXEC]\necho run\n[/EXEC]\n"
            )
            self.assertFalse(res["ok"])
            self.assertEqual(res["fence_categories"], ["write", "exec"])
            res_hist = parser.parse_with_quarantine(
                "[FILE:tasks/data/a.txt]\nhi\n[/FILE:tasks/data/a.txt]\n"
                "[EXEC]\necho run\n[/EXEC]\n",
                allow_historical_replay=True,
            )
            self.assertTrue(res_hist["ok"], msg=res_hist["error_summary"])
            self.assertEqual(res_hist["fence_category"], "write")

        oo = tasks.OoGranularityVerifier(PROJECTS_ROOT)
        orw = tasks.OrwStyleVerifier(PROJECTS_ROOT)
        mod_p = PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "CaptureFenceCategoryValidator.py"
        tst_p = PROJECT_ROOT / "tests" / "python" / "mxy" / "tasks" / "TestCaptureFenceCategoryValidator.py"
        self.assertEqual(oo.verify_file(mod_p), [])
        self.assertEqual(orw.verify_file(mod_p), [])
        self.assertEqual(orw.verify_file(tst_p), [])


if __name__ == "__main__":
    unittest.main()
