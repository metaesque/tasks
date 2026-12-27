"""Unit tests for mxy.tasks.PackCodec self-documenting packs and verified unpack."""

import subprocess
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

from mxy import tasks  # KvPadBuilder, PackCodec  # noqa: E402


class TestPackCodec(unittest.TestCase):
    """Single-SUT tests for PackCodec packing, headers, verification, and security."""

    def test_build_pack_header(self) -> None:
        """Emits WMC CLI command, standalone Python 3 snippet, and zero backticks."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            hdr = "\n".join(
                tasks.PackCodec.buildPackHeader(
                    root, [("a/metaqs.el", "(ok)\n", 1, 5, "abcdef012345")], 1, 5
                )
            )
            self.assertTrue(tasks.PackCodec.WMC_UNPACK_CMD in hdr)
            self.assertTrue("python3 -c '" in hdr)
            self.assertTrue("sha256:abcdef012345" in hdr)
            self.assertFalse("`" in hdr)

    def test_pack_files_verbatim(self) -> None:
        """Round-trips trailing spaces, trailing blank lines, empty file, and UTF-8."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            src = root / "src"
            dst = root / "dst"
            (src / "sub").mkdir(parents=True)
            files = {
                "sub/metaqs.el": "(defun ok () t)   \n\n",
                "sub/metaqs.sh": "#!/bin/sh\necho 'caf\u00e9'\n",
                "sub/empty.log": "",
            }
            for rel, body in files.items():
                (src / rel).write_bytes(body.encode("utf-8"))

            pack_p = root / "bundle.txt"
            count, total_b, out_p = tasks.PackCodec.packFiles(
                src, list(files.keys()), pack_p
            )
            self.assertEqual(count, 3)
            self.assertEqual(total_b, sum(len(v.encode("utf-8")) for v in files.values()))
            res = tasks.PackCodec.unpackPack(out_p, dest_dir=dst)
            self.assertEqual(res["mode"], "unpack")
            self.assertEqual(res["written_files"], list(files.keys()))
            for rel, body in files.items():
                self.assertEqual((dst / rel).read_bytes(), body.encode("utf-8"))

    def test_pack_files_standalone(self) -> None:
        """Header standalone Python 3 command extracts packed files cleanly."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            src = root / "src"
            dst = root / "dst_standalone"
            (src / "lisp").mkdir(parents=True)
            (src / "lisp" / "metaqs.el").write_text("(provide 'metaqs)\n\n", encoding="utf-8")
            (src / "run.sh").write_text("#!/bin/bash\necho ok\n", encoding="utf-8")
            pack_p = root / "share_pack.txt"
            tasks.PackCodec.packFiles(src, ["lisp/metaqs.el", "run.sh"], pack_p)

            res = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    tasks.PackCodec.STANDALONE_UNPACK_SCRIPT,
                    str(pack_p),
                    str(dst),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res.returncode, 0, msg=res.stderr)
            self.assertEqual(
                (dst / "lisp" / "metaqs.el").read_text(encoding="utf-8"),
                "(provide 'metaqs)\n\n",
            )
            self.assertEqual(
                (dst / "run.sh").read_text(encoding="utf-8"),
                "#!/bin/bash\necho ok\n",
            )

    def test_unpack_pack_modes(self) -> None:
        """Supports verify_only, dry_run, OO-HEADROOM banners, and WMC-FILE-PAD."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            src = root / "src"
            dst = root / "dst"
            src.mkdir()
            (src / "mod.py").write_text("X = 1\n", encoding="utf-8")
            pack_p = root / "padded.txt"
            tasks.PackCodec.packFiles(src, ["mod.py"], pack_p)
            stamped = pack_p.read_text(encoding="utf-8").replace(
                "FILE: mod.py (1 lines, 6 bytes)",
                "FILE: mod.py (1 lines, 6 bytes) [OO-HEADROOM: 1 / 750L (+749 max net lines)]",
            )
            padded, _pad = tasks.KvPadBuilder.append_eof_pad_to_text(
                stamped, file_id=1, file_name="padded.txt"
            )
            pack_p.write_text(padded, encoding="utf-8")

            ver_res = tasks.PackCodec.unpackPack(pack_p, verify_only=True)
            self.assertEqual(ver_res["mode"], "verify_only")
            self.assertEqual(ver_res["written_files"], [])
            self.assertEqual(ver_res["verified_files"], ["mod.py"])

            dry_res = tasks.PackCodec.unpackPack(pack_p, dest_dir=dst, dry_run=True)
            self.assertEqual(dry_res["mode"], "dry_run")
            self.assertFalse(dst.exists())

            with self.assertRaises(ValueError):
                tasks.PackCodec.unpackPack(pack_p, dest_dir=None)

            real_res = tasks.PackCodec.unpackPack(pack_p, dest_dir=dst)
            self.assertEqual(real_res["written_files"], ["mod.py"])
            self.assertEqual((dst / "mod.py").read_text(encoding="utf-8"), "X = 1\n")

    def test_verify_pack_mismatch(self) -> None:
        """Fails loudly on digest mismatch or truncation without writing any file."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            src = root / "src"
            dst = root / "dst"
            src.mkdir()
            (src / "a.txt").write_text("alpha\n", encoding="utf-8")
            (src / "b.txt").write_text("bravo\n", encoding="utf-8")
            pack_p = root / "pair.txt"
            tasks.PackCodec.packFiles(src, ["a.txt", "b.txt"], pack_p)

            tampered = pack_p.read_text(encoding="utf-8").replace("bravo\n", "bravX\n")
            bad_p = root / "tampered.txt"
            bad_p.write_text(tampered, encoding="utf-8")
            with self.assertRaises(ValueError) as ctx:
                tasks.PackCodec.unpackPack(bad_p, dest_dir=dst)
            self.assertTrue("Digest/size mismatch for b.txt" in str(ctx.exception))
            self.assertFalse((dst / "a.txt").exists())

            trunc = pack_p.read_text(encoding="utf-8").rsplit("FILE: b.txt", 1)[0]
            trunc_p = root / "trunc.txt"
            trunc_p.write_text(trunc, encoding="utf-8")
            with self.assertRaises(ValueError) as t_ctx:
                tasks.PackCodec.verifyPack(trunc_p)
            self.assertTrue("truncation" in str(t_ctx.exception).lower())

    def test_validate_safe_rel_path(self) -> None:
        """Rejects .., leading /, drive prefixes, backslashes, ~, and NUL bytes."""
        self.assertEqual(tasks.PackCodec.validateSafeRelPath("a/b/c.el"), "a/b/c.el")
        bad_paths = (
            "",
            "../escape.txt",
            "a/../../escape.txt",
            "/etc/passwd",
            "C:evil.txt",
            "C:/evil.txt",
            "a\\b.txt",
            "~/secret.txt",
            "a/\x00b.txt",
            "a//b.txt",
            "./a.txt",
        )
        for bad in bad_paths:
            with self.assertRaises(ValueError, msg=f"Expected rejection for {bad!r}"):
                tasks.PackCodec.validateSafeRelPath(bad)

    def test_resolve_safe_dest_path(self) -> None:
        """Rejects pre-existing directory or file symlinks escaping dest_dir."""
        with tempfile.TemporaryDirectory() as d_tmp, tempfile.TemporaryDirectory() as e_tmp:
            dest = Path(d_tmp).resolve()
            ext = Path(e_tmp).resolve()
            (dest / "escape_dir").symlink_to(ext, target_is_directory=True)
            with self.assertRaises(ValueError):
                tasks.PackCodec.resolveSafeDestPath(dest, "escape_dir/pwn.txt")

            (dest / "link.txt").symlink_to(ext / "target.txt")
            with self.assertRaises(ValueError):
                tasks.PackCodec.resolveSafeDestPath(dest, "link.txt")

            rel, target = tasks.PackCodec.resolveSafeDestPath(dest, "safe/ok.el")
            self.assertEqual(rel, "safe/ok.el")
            self.assertEqual(target, dest / "safe" / "ok.el")


if __name__ == "__main__":
    unittest.main()
