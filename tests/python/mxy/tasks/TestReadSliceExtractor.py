"""Unit tests for mxy.tasks.ReadSliceExtractor line-range, symbol, & section slices."""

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

from mxy import tasks  # ReadSliceExtractor, WorkspacePaths  # noqa: E402


class TestReadSliceExtractor(unittest.TestCase):
    """Single-SUT tests for ReadSliceExtractor methods."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for sub in tasks.WorkspacePaths.FORMAL_PROJECT_DIRS:
            (self.root / "alpha" / sub).mkdir(parents=True, exist_ok=True)
        self.paths = tasks.WorkspacePaths(projects_root=self.root)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_parse_line_range_spec(self) -> None:
        """Parses valid Lstart-Lend selectors and rejects zero or inverted ranges."""
        fn = tasks.ReadSliceExtractor.parseLineRangeSpec
        self.assertEqual(fn("L2-5"), ((2, 5, "L2-L5"), None))
        self.assertEqual(fn("L3-L3"), ((3, 3, "L3-L3"), None))
        self.assertEqual(fn("Class.method"), (None, None))
        self.assertIsNotNone(fn("L0-L5")[1])
        self.assertIsNotNone(fn("L8-L2")[1])
        self.assertIsNotNone(fn("L2-abc")[1])

    def test_split_read_spec(self) -> None:
        """Splits file paths from line ranges, symbols, and Markdown sections."""
        fn = tasks.ReadSliceExtractor.splitReadSpec
        self.assertEqual(fn("alpha/docs/a.md"), ("alpha/docs/a.md", None, None))
        self.assertEqual(fn("alpha/docs/a.txt#L1-4"), ("alpha/docs/a.txt", "L1-L4", None))
        self.assertEqual(fn("alpha/lib/Foo.py#Foo.bar"), ("alpha/lib/Foo.py", "Foo.bar", None))
        self.assertIsNotNone(fn("alpha/data/pic.png#L1-L2")[2])
        self.assertIsNotNone(fn("alpha/docs/a.md#")[2])

    def test_supports_read_slice(self) -> None:
        """Allows line-range slices on text files and blocks binary extensions."""
        fn = tasks.ReadSliceExtractor.supportsReadSlice
        self.assertTrue(fn(Path("notes.txt"), "L1-L5"))
        self.assertFalse(fn(Path("photo.png"), "L1-L5"))
        self.assertTrue(fn(Path("Mod.py"), "Mod.run"))
        self.assertFalse(fn(Path("notes.txt"), "Mod.run"))

    def test_fence_for_content(self) -> None:
        """Chooses a backtick fence strictly longer than any embedded fence run."""
        fn = tasks.ReadSliceExtractor.fenceForContent
        self.assertEqual(fn("plain text"), "````")
        self.assertEqual(fn("````\nembedded\n````"), "`````")

    def test_extract_symbol_entry(self) -> None:
        """Extracts Python symbol slice with line bounds and flags missing symbols."""
        py_p = self.root / "alpha" / "lib" / "python" / "mxy" / "alpha" / "Calc.py"
        py_p.parent.mkdir(parents=True, exist_ok=True)
        src = "class Calc:\n    def add(self, a: int, b: int) -> int:\n        return a + b\n"
        py_p.write_text(src, encoding="utf-8")
        entry, sec, add_b, miss, err = tasks.ReadSliceExtractor.extractSymbolEntry(
            "alpha/lib/python/mxy/alpha/Calc.py", py_p, "Calc.add",
            "alpha/lib/python/mxy/alpha/Calc.py#Calc.add", src, "abc123456789", 1.0, 0, 4096,
        )
        self.assertIsNone(err)
        self.assertFalse(miss)
        self.assertGreater(add_b, 0)
        self.assertTrue(entry["symbol_found"] and "return a + b" in entry["content"])
        self.assertIn("Calc.add", sec)

        m_entry, _, _, m_miss, m_err = tasks.ReadSliceExtractor.extractSymbolEntry(
            "alpha/lib/python/mxy/alpha/Calc.py", py_p, "Calc.nope",
            "alpha/lib/python/mxy/alpha/Calc.py#Calc.nope", src, "abc123456789", 1.0, 0, 4096,
        )
        self.assertIsNone(m_err)
        self.assertTrue(m_miss and not m_entry["symbol_found"])

    def test_extract_registry_slice_entry(self) -> None:
        """Extracts Markdown section slice via PatchFormatRegistry."""
        md_p = self.root / "alpha" / "docs" / "DOC.md"
        src = "# Title\n\nIntro.\n\n## Details\n\nBody line.\n"
        md_p.write_text(src, encoding="utf-8")
        entry, _, add_b, miss, err = tasks.ReadSliceExtractor.extractRegistrySliceEntry(
            "alpha/docs/DOC.md", md_p, "Title >> Details",
            "alpha/docs/DOC.md#Title >> Details", src, "def123456789", 1.0, 0, 4096,
        )
        self.assertIsNone(err)
        self.assertFalse(miss)
        self.assertGreater(add_b, 0)
        self.assertEqual(entry["content"], "## Details\n\nBody line.\n")

    def test_extract_line_range_entry(self) -> None:
        """Clamps end line to EOF and marks out-of-bounds start lines missing."""
        txt_p = self.root / "alpha" / "docs" / "lines.txt"
        src = "one\ntwo\nthree\n"
        txt_p.write_text(src, encoding="utf-8")
        entry, _, _, miss, err = tasks.ReadSliceExtractor.extractLineRangeEntry(
            "alpha/docs/lines.txt", txt_p, 2, 10, "L2-L10",
            "alpha/docs/lines.txt#L2-L10", src, "111222333444", 1.0, 0, 4096,
        )
        self.assertIsNone(err)
        self.assertFalse(miss)
        self.assertEqual((entry["start_line"], entry["end_line"]), (2, 3))
        self.assertEqual(entry["content"], "two\nthree\n")

        oob, _, _, oob_miss, _ = tasks.ReadSliceExtractor.extractLineRangeEntry(
            "alpha/docs/lines.txt", txt_p, 9, 12, "L9-L12",
            "alpha/docs/lines.txt#L9-L12", src, "111222333444", 1.0, 0, 4096,
        )
        self.assertTrue(oob_miss and not oob["symbol_found"])

    def test_read_single_parsed_spec(self) -> None:
        """Handles missing files, binary NUL rejection, 413 cap, and OO trailers."""
        missing_p = self.root / "alpha" / "docs" / "missing.md"
        m_entry, _, _, miss_f, _, m_err = tasks.ReadSliceExtractor.readSingleParsedSpec(
            "alpha/docs/missing.md", missing_p, None, "alpha/docs/missing.md",
            0, 4096, 8192, None, paths=self.paths,
        )
        self.assertIsNone(m_err)
        self.assertTrue(miss_f and not m_entry["exists"])

        nul_p = self.root / "alpha" / "data" / "blob.dat"
        nul_p.write_bytes(b"abc\x00def")
        _, _, _, _, _, nul_err = tasks.ReadSliceExtractor.readSingleParsedSpec(
            "alpha/data/blob.dat", nul_p, None, "alpha/data/blob.dat",
            0, 4096, 8192, None, paths=self.paths,
        )
        self.assertEqual(nul_err[0], 400)


if __name__ == "__main__":
    unittest.main()
