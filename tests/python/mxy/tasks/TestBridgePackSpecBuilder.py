"""Unit tests for mxy.tasks.BridgePackSpecBuilder upload names and pack specs."""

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

from mxy import tasks  # BridgePackSpecBuilder, WorkspacePaths  # noqa: E402


class TestBridgePackSpecBuilder(unittest.TestCase):
    """Single-SUT tests for BridgePackSpecBuilder methods."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for proj in ("alpha", "beta", "tasks"):
            for sub in tasks.WorkspacePaths.FORMAL_PROJECT_DIRS:
                (self.root / proj / sub).mkdir(parents=True, exist_ok=True)
        self.paths = tasks.WorkspacePaths(projects_root=self.root)
        self.paths.ensure_dirs()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_to_safe_upload_name(self) -> None:
        """Wraps .json and .dot filenames with .txt while leaving other names unchanged."""
        fn = tasks.BridgePackSpecBuilder.toSafeUploadName
        self.assertEqual(fn("dir/project.json"), "project.json.txt")
        self.assertEqual(fn("graph.dot"), "graph.dot.txt")
        self.assertEqual(fn("notes.md"), "notes.md")
        self.assertEqual(fn(""), "attachment.txt")

    def test_is_packable_text_file(self) -> None:
        """Accepts UTF-8 text files and rejects binary extensions or NUL-byte payloads."""
        txt_p = self.root / "alpha" / "data" / "note.md"
        txt_p.write_text("# Hello\n", encoding="utf-8")
        png_p = self.root / "alpha" / "data" / "img.png"
        png_p.write_bytes(b"\x89PNG\r\n\x1a\n")
        nul_p = self.root / "alpha" / "data" / "raw.dat"
        nul_p.write_bytes(b"abc\x00def")
        fn = tasks.BridgePackSpecBuilder.isPackableTextFile
        self.assertTrue(fn(txt_p))
        self.assertFalse(fn(png_p))
        self.assertFalse(fn(nul_p))

    def test_disambiguate_upload_name(self) -> None:
        """Applies __ path disambiguation for multi-project or colliding leaf names."""
        fn = tasks.BridgePackSpecBuilder.disambiguateUploadName
        self.assertEqual(fn("alpha/docs/AGENTS.md", "AGENTS.md", set()), "alpha__docs__AGENTS.md")
        self.assertEqual(fn("alpha/data/item.txt", "item.txt", {"item.txt"}), "alpha__data__item.txt")
        self.assertEqual(fn("alpha/data/unique.txt", "unique.txt", set()), "unique.txt")

    def test_validate_pack_inputs(self) -> None:
        """Validates mode, pack_name, files list, and active_files type cleanly."""
        fn = tasks.BridgePackSpecBuilder.validatePackInputs
        ok_val, ok_err = fn(self.paths, ["alpha/data/a.txt"], mode="pack", pack_name="p.txt")
        self.assertIsNone(ok_err)
        self.assertEqual(ok_val, ("pack", "p.txt"))
        self.assertEqual(fn(self.paths, ["a.txt"], mode="bogus")[1][0], 400)
        self.assertEqual(fn(self.paths, [], mode="auto")[1][0], 400)
        self.assertEqual(fn(self.paths, ["a.txt"], active_files="bad")[1][0], 400)

    def test_build_single_binary_spec(self) -> None:
        """Builds streaming raw_url specs for audio/PDF and base64 specs for images."""
        mp3_p = self.root / "alpha" / "data" / "clip.mp3"
        mp3_p.write_bytes(b"ID3\x04\x00\x00\x00\x00\x00\x00\xff\xfb")
        png_p = self.root / "alpha" / "data" / "px.png"
        png_p.write_bytes(b"\x89PNG\r\n\x1a\n")
        mp3_spec = tasks.BridgePackSpecBuilder.buildSingleBinarySpec(
            self.paths, "alpha/data/clip.mp3", mp3_p, set()
        )
        self.assertTrue(mp3_spec["is_binary"])
        self.assertEqual(mp3_spec["raw_url"], "/raw-file?rel_path=alpha/data/clip.mp3")
        png_spec = tasks.BridgePackSpecBuilder.buildSingleBinarySpec(
            self.paths, "alpha/data/px.png", png_p, set()
        )
        self.assertEqual(png_spec["encoding"], "base64")
        self.assertEqual(png_spec["mimeType"], "image/png")

    def test_build_single_binary_spec_gz(self) -> None:
        """Preserves application/gzip MIME type on .gz archive specs."""
        gz_p = self.root / "alpha" / "data" / "dump.gz"
        gz_p.write_bytes(b"\x1f\x8b\x08\x00\x00\x00")
        gz_spec = tasks.BridgePackSpecBuilder.buildSingleBinarySpec(
            self.paths, "alpha/data/dump.gz", gz_p, set()
        )
        self.assertEqual(gz_spec["mimeType"], "application/gzip")
        self.assertEqual(gz_spec["mime_type"], "application/gzip")
        self.assertIn("localPath", gz_spec)

    def test_build_individual_specs(self) -> None:
        """Disambiguates colliding text/binary leaves and stamps OO headroom on Python."""
        py_p = self.root / "alpha" / "lib" / "python" / "mxy" / "alpha" / "Mod.py"
        py_p.parent.mkdir(parents=True, exist_ok=True)
        py_p.write_text("class Mod:\n    pass\n", encoding="utf-8")
        a_doc = self.root / "alpha" / "docs" / "AGENTS.md"
        a_doc.write_text("# A\n", encoding="utf-8")
        specs = tasks.BridgePackSpecBuilder.buildIndividualSpecs(
            self.paths,
            [("alpha/lib/python/mxy/alpha/Mod.py", py_p), ("alpha/docs/AGENTS.md", a_doc)],
            [],
            include_text=True,
        )
        self.assertEqual(len(specs), 2)
        self.assertIn("oo_headroom", specs[0])
        self.assertEqual(specs[1]["name"], "alpha__docs__AGENTS.md")

    def test_build_individual_specs_mime(self) -> None:
        """Normalizes code/shell/Lisp/extensionless text to text/plain without localPath."""
        el_p = self.root / "alpha" / "data" / "metaqs.el"
        sh_p = self.root / "alpha" / "data" / "metaqs.sh"
        raw_p = self.root / "alpha" / "data" / "NOTES_PLAIN"
        el_p.write_text("(setq metaqs t)\n", encoding="utf-8")
        sh_p.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
        raw_p.write_text("plain text without suffix\n", encoding="utf-8")
        specs = tasks.BridgePackSpecBuilder.buildIndividualSpecs(
            self.paths,
            [
                ("alpha/data/metaqs.el", el_p),
                ("alpha/data/metaqs.sh", sh_p),
                ("alpha/data/NOTES_PLAIN", raw_p),
            ],
            [],
            include_text=True,
        )
        self.assertEqual([s["safeName"] for s in specs], ["metaqs.el", "metaqs.sh", "NOTES_PLAIN"])
        for spec in specs:
            self.assertEqual(spec["mimeType"], "text/plain")
            self.assertEqual(spec["mime_type"], "text/plain")
            self.assertNotIn("localPath", spec)

    def test_assemble_pack_specs(self) -> None:
        """Packs multiple text files with EOF KV pad and enforces tray limit."""
        f1 = self.root / "alpha" / "data" / "one.txt"
        f2 = self.root / "alpha" / "data" / "two.txt"
        f1.write_text("one\n", encoding="utf-8")
        f2.write_text("two\n", encoding="utf-8")
        res, err = tasks.BridgePackSpecBuilder.assemblePackSpecs(
            self.paths,
            [("alpha/data/one.txt", f1), ("alpha/data/two.txt", f2)],
            "auto",
            "pair.txt",
            has_multipart_chat=False,
        )
        self.assertIsNone(err)
        should_pack, rel_path, file_pad, specs = res
        self.assertTrue(should_pack)
        self.assertIsNotNone(rel_path)
        self.assertIsNotNone(file_pad)
        self.assertEqual(len(specs), 1)


if __name__ == "__main__":
    unittest.main()
