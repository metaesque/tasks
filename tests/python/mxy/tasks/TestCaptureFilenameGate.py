"""Unit tests for mxy.tasks.CaptureFilenameGate Mode B '_and_' filename gating."""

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

from mxy.tasks.CaptureFilenameGate import CaptureFilenameGate  # noqa: E402
from mxy.tasks.CaptureParser import CaptureParser  # noqa: E402
from mxy.tasks.CodeValidator import CodeValidator  # noqa: E402
from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class TestCaptureFilenameGate(unittest.TestCase):
    """Verifies '_and_' new-file rejection, on-disk exemption, and parser wiring."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
            (self.root / "alpha" / sub).mkdir(parents=True, exist_ok=True)
            (self.root / "tasks" / sub).mkdir(parents=True, exist_ok=True)
        self.paths = WorkspacePaths(projects_root=self.root)
        self.paths.ensure_dirs()
        self.parser = CaptureParser(self.paths, CodeValidator())

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_hasConjunctionStem(self) -> None:
        """Detects '_and_' in basename stem case-insensitively without false positives."""
        self.assertTrue(CaptureFilenameGate.hasConjunctionStem("alpha/lib/foo_and_bar.py"))
        self.assertTrue(CaptureFilenameGate.hasConjunctionStem("alpha/lib/Foo_AND_Bar.js"))
        self.assertFalse(CaptureFilenameGate.hasConjunctionStem("alpha/lib/band_aid.py"))
        self.assertFalse(CaptureFilenameGate.hasConjunctionStem("alpha/lib/sand_box.py"))
        self.assertFalse(CaptureFilenameGate.hasConjunctionStem("alpha/lib/and_gate.py"))
        self.assertFalse(CaptureFilenameGate.hasConjunctionStem("alpha/foo_and_bar/clean.py"))

    def test_validateNewFilePath_existing(self) -> None:
        """Exempts existing on-disk '_and_' files while rejecting new ones."""
        new_rel = "alpha/lib/sync_and_pack.py"
        new_path = self.root / new_rel
        err = CaptureFilenameGate.validateNewFilePath(new_rel, new_path)
        self.assertIsNotNone(err)
        self.assertTrue("single-concept filename" in (err or ""))

        new_path.parent.mkdir(parents=True, exist_ok=True)
        new_path.write_text("X = 1\n", encoding="utf-8")
        self.assertIsNone(CaptureFilenameGate.validateNewFilePath(new_rel, new_path))

    def test_reconcileParseResult_parser(self) -> None:
        """Rejects new '_and_' FILE and FILE PART captures while allowing existing files."""
        new_capture = (
            "[FILE:alpha/lib/parse_and_route.py]\n"
            "X = 1\n"
            "[/FILE:alpha/lib/parse_and_route.py]\n"
        )
        _blocks, err = self.parser.parse_strict(new_capture)
        self.assertIsNotNone(err)
        self.assertTrue(
            "basename stem contains '_and_'" in (err or ""),
            f"Unexpected FILE error: {err!r}",
        )

        part_capture = (
            "[FILE:alpha/lib/Split_AND_Merge.py PART=1/2]\n"
            "X = 1\n"
            "[/FILE:alpha/lib/Split_AND_Merge.py]\n"
        )
        _pblocks, perr = self.parser.parse_strict(part_capture)
        self.assertIsNotNone(perr)
        self.assertTrue(
            "basename stem contains '_and_'" in (perr or ""),
            f"Unexpected FILE_PART error: {perr!r}",
        )

        clean_capture = (
            "[FILE:alpha/lib/band_aid.py]\n"
            "X = 1\n"
            "[/FILE:alpha/lib/band_aid.py]\n"
        )
        _cblocks, cerr = self.parser.parse_strict(clean_capture)
        self.assertIsNone(cerr)

        existing_p = self.root / "alpha" / "lib" / "legacy_and_keep.py"
        existing_p.parent.mkdir(parents=True, exist_ok=True)
        existing_p.write_text("X = 0\n", encoding="utf-8")
        existing_capture = (
            "[FILE:alpha/lib/legacy_and_keep.py]\n"
            "X = 2\n"
            "[/FILE:alpha/lib/legacy_and_keep.py]\n"
        )
        _eblocks, eerr = self.parser.parse_strict(existing_capture)
        self.assertIsNone(eerr)

    def test_flow_ooBounds(self) -> None:
        """Verifies CaptureFilenameGate passes OoGranularityVerifier."""
        rel = "tasks/lib/python/mxy/tasks/CaptureFilenameGate.py"
        src = (PROJECTS_ROOT / rel).read_text(encoding="utf-8")
        self.assertEqual(OoGranularityVerifier(PROJECTS_ROOT).inspect_python_file(rel, src), [])


if __name__ == "__main__":
    unittest.main()
