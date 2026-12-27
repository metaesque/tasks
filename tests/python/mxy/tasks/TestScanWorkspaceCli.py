"""Unit tests for tasks/bin/scan_workspace.py --unpack, --dry-run, and --verify-only."""

import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
CLI_PATH = PROJECT_ROOT / "bin" / "scan_workspace.py"
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB_PYTHON = PROJECTS_ROOT / "core" / "lib" / "python"
for _lib in (LIB_PYTHON, COMMON_LIB_PYTHON):
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy import tasks  # PackCodec  # noqa: E402


def _load_cli_module():
    spec = importlib.util.spec_from_file_location("scan_workspace_cli_mod", CLI_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestScanWorkspaceCli(unittest.TestCase):
    """Verifies scan_workspace.py CLI unpacking, dry-run, verification, and guards."""

    def _run_cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(CLI_PATH), *args],
            capture_output=True,
            text=True,
            check=False,
        )

    def test_build_parser_unpack(self) -> None:
        """Parses --unpack, -o/--output, --dry-run, and --verify-only flags."""
        cli = _load_cli_module()
        ns = cli.build_parser().parse_args(
            ["--unpack", "pack.txt", "-o", "out_dir", "--dry-run", "--verify-only"]
        )
        self.assertEqual(ns.unpack, "pack.txt")
        self.assertEqual(ns.output, "out_dir")
        self.assertTrue(ns.dry_run)
        self.assertTrue(ns.verify_only)

    def test_main_unpack(self) -> None:
        """Round-trips pack and --unpack -o verbatim via CLI subprocess."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            src = root / "src"
            dst = root / "dst"
            (src / "etc").mkdir(parents=True)
            (src / "etc" / "metaqs.el").write_text("(provide 'metaqs)  \n\n", encoding="utf-8")
            (src / "etc" / "metaqs.sh").write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
            pack_p = root / "roundtrip.txt"

            p_res = self._run_cli(
                "-r", str(src), "--pack", str(pack_p), "etc/metaqs.el", "etc/metaqs.sh"
            )
            self.assertEqual(p_res.returncode, 0, msg=p_res.stderr)

            u_res = self._run_cli("--unpack", str(pack_p), "-o", str(dst))
            self.assertEqual(u_res.returncode, 0, msg=u_res.stderr)
            self.assertTrue("unpack" in u_res.stdout)
            self.assertEqual(
                (dst / "etc" / "metaqs.el").read_text(encoding="utf-8"),
                "(provide 'metaqs)  \n\n",
            )
            self.assertEqual(
                (dst / "etc" / "metaqs.sh").read_text(encoding="utf-8"),
                "#!/bin/sh\necho ok\n",
            )

    def test_main_verify(self) -> None:
        """Verifies pack with --verify-only without requiring -o/--output."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            src = root / "src"
            src.mkdir()
            (src / "note.org").write_text("* Heading\n", encoding="utf-8")
            pack_p = root / "verify.txt"
            tasks.PackCodec.packFiles(src, ["note.org"], pack_p)

            res = self._run_cli("--unpack", str(pack_p), "--verify-only")
            self.assertEqual(res.returncode, 0, msg=res.stderr)
            self.assertTrue("verify" in res.stdout)

    def test_main_dryrun(self) -> None:
        """Verifies pack under --dry-run without creating destination files."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            src = root / "src"
            dst = root / "dst_dry"
            src.mkdir()
            (src / "app.conf").write_text("port=7707\n", encoding="utf-8")
            pack_p = root / "dry.txt"
            tasks.PackCodec.packFiles(src, ["app.conf"], pack_p)

            res = self._run_cli("--unpack", str(pack_p), "-o", str(dst), "--dry-run")
            self.assertEqual(res.returncode, 0, msg=res.stderr)
            self.assertTrue("dry-run" in res.stdout)
            self.assertFalse(dst.exists())

    def test_main_mismatch(self) -> None:
        """Exits non-zero with clear error on tampered SHA-256 digest."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            src = root / "src"
            dst = root / "dst_bad"
            src.mkdir()
            (src / "a.sh").write_text("echo safe\n", encoding="utf-8")
            pack_p = root / "bad.txt"
            tasks.PackCodec.packFiles(src, ["a.sh"], pack_p)
            pack_p.write_text(
                pack_p.read_text(encoding="utf-8").replace("echo safe", "echo hack"),
                encoding="utf-8",
            )

            res = self._run_cli("--unpack", str(pack_p), "-o", str(dst))
            self.assertNotEqual(res.returncode, 0)
            self.assertTrue("Digest/size mismatch" in res.stderr)
            self.assertFalse(dst.exists())

    def test_main_traversal(self) -> None:
        """Exits non-zero on path-traversal manifest entries without writing."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            dst = root / "dst_trav"
            sep = "=" * 88
            body = "evil\n"
            import hashlib

            sha = hashlib.sha256(body.encode("utf-8")).hexdigest()[:12]
            pack_p = root / "trav.txt"
            pack_p.write_text(
                f"# METACLAW MULTI-FILE PACK\n# Manifest  :\n"
                f"  - ../escape.txt |     1 lines |        5 B | sha256:{sha}\n\n"
                f"{sep}\nFILE: ../escape.txt (1 lines, 5 bytes)\n{sep}\n{body}",
                encoding="utf-8",
            )

            res = self._run_cli("--unpack", str(pack_p), "-o", str(dst))
            self.assertNotEqual(res.returncode, 0)
            self.assertTrue("Unsafe" in res.stderr)
            self.assertFalse((root / "escape.txt").exists())

    def test_main_missing_out(self) -> None:
        """Exits non-zero when --unpack omits both -o and --verify-only."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            src = root / "src"
            src.mkdir()
            (src / "Makefile").write_text("all:\n\t@true\n", encoding="utf-8")
            pack_p = root / "mk.txt"
            tasks.PackCodec.packFiles(src, ["Makefile"], pack_p)

            res = self._run_cli("--unpack", str(pack_p))
            self.assertNotEqual(res.returncode, 0)
            self.assertTrue("-o/--output" in res.stderr)


if __name__ == "__main__":
    unittest.main()
