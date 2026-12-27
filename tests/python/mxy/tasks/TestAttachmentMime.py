"""Unit tests for mxy.tasks.AttachmentMime MIME normalization and text checks."""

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

from mxy import tasks  # AttachmentMime  # noqa: E402


class TestAttachmentMime(unittest.TestCase):
    """Single-SUT unit tests for AttachmentMime classification and normalization."""

    def test_normalize_mime_type_code(self) -> None:
        """Normalizes all required code, shell, Lisp, Org, config, and log suffixes."""
        samples = (
            "metaqs.el", "metaqs.sh", "env.bash", "rc.zsh", "notes.org",
            "entry.meta", "daemon.log", "events.jsonl", "pyproject.toml",
            "config.yaml", "ci.yml", "schema.sql", "rpc.proto", "rules.mk",
            "nginx.conf", "app.ini", "Makefile", ".gitignore", "mod.py", "a.txt",
        )
        for name in samples:
            self.assertEqual(
                tasks.AttachmentMime.normalizeMimeType(name),
                "text/plain",
                f"Expected text/plain for {name}",
            )

    def test_normalize_mime_type_plain(self) -> None:
        """Normalizes extensionless UTF-8 text files to text/plain."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            plain_p = root / "README_LOCAL"
            plain_p.write_text("hello utf-8 \u2713\n", encoding="utf-8")
            self.assertEqual(
                tasks.AttachmentMime.normalizeMimeType(plain_p), "text/plain"
            )
            self.assertEqual(
                tasks.AttachmentMime.normalizeMimeType("README_LOCAL"), "text/plain"
            )

    def test_normalize_mime_type_binary(self) -> None:
        """Preserves true binary MIME types for pdf, images, archives, and audio."""
        cases = {
            "spec.pdf": "application/pdf",
            "diagram.png": "image/png",
            "photo.jpg": "image/jpeg",
            "archive.zip": "application/zip",
            "dump.gz": "application/gzip",
            "clip.m4a": "audio/mp4",
        }
        for name, expected in cases.items():
            self.assertEqual(tasks.AttachmentMime.normalizeMimeType(name), expected)

    def test_binary_mime_for_path(self) -> None:
        """Returns canonical binary MIME for binary extensions and None for text."""
        self.assertEqual(
            tasks.AttachmentMime.binaryMimeForPath("dir/report.PDF"), "application/pdf"
        )
        self.assertEqual(
            tasks.AttachmentMime.binaryMimeForPath("backup.tar.gz"), "application/gzip"
        )
        self.assertIsNone(tasks.AttachmentMime.binaryMimeForPath("metaqs.el"))

    def test_is_binary_path(self) -> None:
        """Distinguishes binary suffixes from UTF-8 text and extensionless paths."""
        self.assertTrue(tasks.AttachmentMime.isBinaryPath("doc.pdf"))
        self.assertTrue(tasks.AttachmentMime.isBinaryPath("bundle.gz"))
        self.assertFalse(tasks.AttachmentMime.isBinaryPath("metaqs.sh"))
        self.assertFalse(tasks.AttachmentMime.isBinaryPath("Makefile"))

    def test_is_text_path(self) -> None:
        """Recognizes known code, shell, Lisp, Org, log, and Makefile names."""
        self.assertTrue(tasks.AttachmentMime.isTextPath("lisp/metaqs.el"))
        self.assertTrue(tasks.AttachmentMime.isTextPath("Makefile"))
        self.assertTrue(tasks.AttachmentMime.isTextPath(".gitignore"))
        self.assertFalse(tasks.AttachmentMime.isTextPath("photo.png"))

    def test_is_utf8_text_sample(self) -> None:
        """Accepts valid UTF-8 and rejects NUL bytes or invalid binary sequences."""
        self.assertTrue(tasks.AttachmentMime.isUtf8TextSample(b"(defun qs () t)\n"))
        self.assertTrue(tasks.AttachmentMime.isUtf8TextSample(b""))
        self.assertFalse(tasks.AttachmentMime.isUtf8TextSample(b"abc\x00def"))
        self.assertFalse(tasks.AttachmentMime.isUtf8TextSample(b"\xff\xfe\xfd\xfc\xfb"))

    def test_is_utf8_text_file(self) -> None:
        """Checks on-disk files for non-binary UTF-8 content."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            el_p = root / "metaqs.el"
            el_p.write_text("(provide 'metaqs)\n", encoding="utf-8")
            nul_p = root / "blob"
            nul_p.write_bytes(b"hdr\x00body")
            gz_p = root / "pack.gz"
            gz_p.write_bytes(b"\x1f\x8b\x08\x00")
            self.assertTrue(tasks.AttachmentMime.isUtf8TextFile(el_p))
            self.assertFalse(tasks.AttachmentMime.isUtf8TextFile(nul_p))
            self.assertFalse(tasks.AttachmentMime.isUtf8TextFile(gz_p))

    def test_allows_local_path_upload(self) -> None:
        """Allows localPath only for binaries and universally inline text suffixes."""
        self.assertTrue(tasks.AttachmentMime.allowsLocalPathUpload("script.py"))
        self.assertTrue(tasks.AttachmentMime.allowsLocalPathUpload("notes.txt"))
        self.assertTrue(tasks.AttachmentMime.allowsLocalPathUpload("README.md"))
        self.assertTrue(tasks.AttachmentMime.allowsLocalPathUpload("doc.pdf"))
        self.assertFalse(tasks.AttachmentMime.allowsLocalPathUpload("metaqs.el"))
        self.assertFalse(tasks.AttachmentMime.allowsLocalPathUpload("metaqs.sh"))
        self.assertFalse(tasks.AttachmentMime.allowsLocalPathUpload("Makefile"))
        self.assertFalse(tasks.AttachmentMime.allowsLocalPathUpload(".gitignore"))
        self.assertFalse(tasks.AttachmentMime.allowsLocalPathUpload("EXTENSIONLESS"))


if __name__ == "__main__":
    unittest.main()
