"""Unit tests for mxy.tasks.ProjectBundler code, test, data, and external-symlink guards."""

import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
if str(LIB_PYTHON) not in sys.path:
    sys.path.insert(0, str(LIB_PYTHON))

from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.ProjectBundler import ProjectBundler  # noqa: E402


class TestProjectBundler(unittest.TestCase):
    """Verify project-root bundle placement, curated data bundling, secrets, and symlinks."""

    def test_bundle_pair_places_at_project_root_prunes_data_and_redacts_secrets(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            dl_dir = root / "_downloads"
            dl_dir.mkdir(parents=True)

            proj = root / "demo"
            (proj / "bin").mkdir(parents=True)
            (proj / "data").mkdir(parents=True)
            (proj / "docs").mkdir(parents=True)
            (proj / "lib" / "python" / "mxy" / "demo").mkdir(parents=True)
            (proj / "tests" / "python" / "mxy" / "demo").mkdir(parents=True)

            (proj / "bin" / "run.py").write_text("print('hi')\n", encoding="utf-8")
            (proj / "bin" / "run.py.bak").write_text("old\n", encoding="utf-8")
            fake_pw = " ".join(("abcd", "efgh", "ijkl", "mnop"))
            env_key = "GMAIL_APP_" + "PASSWORD"
            (proj / "docs" / "CHANGELOG.md").write_text(
                f'export {env_key}="{fake_pw}"\n', encoding="utf-8"
            )
            (proj / "lib" / "python" / "mxy" / "demo" / "Widget.py").write_text(
                "class Widget:\n    pass\n", encoding="utf-8"
            )
            (proj / "tests" / "python" / "mxy" / "demo" / "TestWidget.py").write_text(
                "class TestWidget:\n    pass\n", encoding="utf-8"
            )
            (proj / "data" / "huge_cache.json").write_text('{"big": true}\n', encoding="utf-8")
            stale_slim = proj / "data" / "demo_bundle.txt"
            stale_all = proj / "data" / "demo_bundle_all.txt"
            stale_slim.write_text("stale slim\n", encoding="utf-8")
            stale_all.write_text("stale all\n", encoding="utf-8")

            bundler = ProjectBundler(root)
            err_buf = io.StringIO()
            with contextlib.redirect_stderr(err_buf):
                slim_path, all_path = bundler.bundle_project_pair(
                    "demo", copy_to_downloads=True, downloads_dir=dl_dir
                )
            self.assertIn("[SECURITY WARN]", err_buf.getvalue())

            self.assertEqual(slim_path, proj / "demo_bundle.txt")
            self.assertEqual(all_path, proj / "demo_bundle_all.txt")
            self.assertFalse(stale_slim.exists())
            self.assertFalse(stale_all.exists())
            self.assertTrue((dl_dir / "demo_bundle.txt").is_file())
            self.assertTrue((dl_dir / "demo_bundle_all.txt").is_file())

            slim_txt = slim_path.read_text(encoding="utf-8")
            all_txt = all_path.read_text(encoding="utf-8")

            self.assertIn("# Tests Incl: False", slim_txt)
            self.assertIn("FILE: demo/docs/INTERFACE.md", slim_txt)
            self.assertIn("FILE: demo/bin/run.py", slim_txt)
            self.assertIn("FILE: demo/lib/python/mxy/demo/Widget.py", slim_txt)
            self.assertIn("<REDACTED_APP_PASSWORD>", slim_txt)
            self.assertNotIn(fake_pw, slim_txt)
            self.assertNotIn("FILE: demo/tests/python/mxy/demo/TestWidget.py", slim_txt)
            self.assertNotIn("run.py.bak", slim_txt)
            self.assertNotIn("huge_cache.json", slim_txt)

            self.assertIn("# Tests Incl: True", all_txt)
            self.assertIn("FILE: demo/lib/python/mxy/demo/Widget.py", all_txt)
            self.assertIn("FILE: demo/tests/python/mxy/demo/TestWidget.py", all_txt)
            self.assertNotIn("demo_bundle.txt (", all_txt)
            self.assertNotIn("demo_bundle_all.txt (", all_txt)

            data_path = bundler.bundle_project_data("demo")
            self.assertEqual(data_path, proj / "demo_data.txt")
            assert data_path is not None
            data_txt = data_path.read_text(encoding="utf-8")
            self.assertIn("# METACLAW SINGLE-FILE PROJECT DATA BUNDLE: demo", data_txt)
            self.assertIn("FILE: demo/data/huge_cache.json", data_txt)

            with contextlib.redirect_stderr(io.StringIO()):
                _, all_2 = bundler.bundle_project_pair("demo")
            self.assertNotIn("demo_data.txt", all_2.read_text(encoding="utf-8"))

    def test_bundle_project_data_skips_caches_superseded_versions_and_compiled_html(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            proj = root / "hcip"
            (proj / "data" / "mail" / "out_rfqs").mkdir(parents=True)
            (proj / "data" / "audio" / "moonshots" / "20261101-ep1").mkdir(parents=True)

            (proj / "data" / "hcip_llm_v10.md").write_text("# Old v10\n", encoding="utf-8")
            (proj / "data" / "hcip_llm_v11.md").write_text("# Active v11\n", encoding="utf-8")
            (proj / "data" / "hcip_webapp_v11.html").write_text("<html></html>\n", encoding="utf-8")
            (proj / "data" / "mail" / "rfq_config.json").write_text(
                '{"project_slug":"hcip"}\n', encoding="utf-8"
            )
            (proj / "data" / "mail" / "rfq_dispatch_state.json").write_text("{}\n", encoding="utf-8")
            (proj / "data" / "mail" / "out_rfqs" / "preview.txt").write_text(
                "preview\n", encoding="utf-8"
            )
            (proj / "data" / "audio" / "channels.json").write_text("[]\n", encoding="utf-8")
            (proj / "data" / "audio" / "moonshots" / "20261101-ep1" / "transcript.md").write_text(
                "huge transcript\n", encoding="utf-8"
            )

            bundler = ProjectBundler(root)
            data_bundle = bundler.bundle_project_data("hcip")
            self.assertIsNotNone(data_bundle)
            assert data_bundle is not None
            txt = data_bundle.read_text(encoding="utf-8")
            self.assertIn("FILE: hcip/data/hcip_llm_v11.md", txt)
            self.assertIn("FILE: hcip/data/mail/rfq_config.json", txt)
            self.assertIn("FILE: hcip/data/audio/channels.json", txt)
            self.assertNotIn("hcip_llm_v10.md", txt)
            self.assertNotIn("hcip_webapp_v11.html", txt)
            self.assertNotIn("rfq_dispatch_state.json", txt)
            self.assertNotIn("out_rfqs/preview.txt", txt)
            self.assertNotIn("transcript.md", txt)

    def test_collect_project_data_files_symlinks(self) -> None:
        """Skips external directory and file symlinks in <project>/data without ValueError."""
        with (
            tempfile.TemporaryDirectory() as ws_td,
            tempfile.TemporaryDirectory() as ext_td,
        ):
            root = Path(ws_td).resolve()
            ext_root = Path(ext_td).resolve()

            (ext_root / "cas_archive" / "0a").mkdir(parents=True)
            (ext_root / "cas_archive" / "0a" / "blob.json").write_text(
                '{"external": "cas"}\n', encoding="utf-8"
            )
            (ext_root / "wmx_store").mkdir(parents=True)
            (ext_root / "wmx_store" / "media.json").write_text(
                '{"external": "wmx"}\n', encoding="utf-8"
            )
            ext_secret = ext_root / "outside_secret.json"
            ext_secret.write_text('{"secret": 1}\n', encoding="utf-8")

            mm_data = root / "media" / "data"
            (mm_data / "nested").mkdir(parents=True)
            (mm_data / "local_catalog.json").write_text('{"ok": true}\n', encoding="utf-8")
            (mm_data / "wmx").symlink_to(ext_root / "wmx_store", target_is_directory=True)
            (mm_data / "archive").symlink_to(ext_root / "cas_archive", target_is_directory=True)
            (mm_data / "nested" / "ext_sub").symlink_to(
                ext_root / "wmx_store", target_is_directory=True
            )
            (mm_data / "leaked.json").symlink_to(ext_secret)
            (mm_data / "broken_vol").symlink_to(ext_root / "unmounted_drive")

            bundler = ProjectBundler(root)
            data_files = bundler.collect_project_data_files("media")
            self.assertEqual([p.name for p in data_files], ["local_catalog.json"])

            bundle_p = bundler.bundle_project_data("media")
            self.assertIsNotNone(bundle_p)
            assert bundle_p is not None
            bundle_txt = bundle_p.read_text(encoding="utf-8")
            self.assertTrue("local_catalog.json" in bundle_txt)
            self.assertFalse("media.json" in bundle_txt)
            self.assertFalse("blob.json" in bundle_txt)
            self.assertFalse("outside_secret.json" in bundle_txt)

    def test_collect_project_files_ext_symlinks(self) -> None:
        """Skips external symlinks across code/test trees without relative_to crashes."""
        with (
            tempfile.TemporaryDirectory() as ws_td,
            tempfile.TemporaryDirectory() as ext_td,
        ):
            root = Path(ws_td).resolve()
            ext_root = Path(ext_td).resolve()
            (ext_root / "ext_pkg").mkdir(parents=True)
            (ext_root / "ext_pkg" / "Foreign.py").write_text("X = 1\n", encoding="utf-8")
            ext_py = ext_root / "OutsideMod.py"
            ext_py.write_text("OUTSIDE = 1\n", encoding="utf-8")

            proj = root / "qs"
            lib_dir = proj / "lib" / "python" / "mxy" / "qs"
            test_dir = proj / "tests" / "python" / "mxy" / "qs"
            for folder in (proj / "bin", proj / "data", proj / "docs", lib_dir, test_dir):
                folder.mkdir(parents=True, exist_ok=True)
            (lib_dir / "LocalMod.py").write_text("class LocalMod:\n    pass\n", encoding="utf-8")
            (lib_dir / "ext_link_dir").symlink_to(ext_root / "ext_pkg", target_is_directory=True)
            (lib_dir / "OutsideMod.py").symlink_to(ext_py)
            (lib_dir / "BrokenMod.py").symlink_to(ext_root / "MissingMod.py")

            bundler = ProjectBundler(root)
            self.assertFalse(bundler._is_bundlable_file(lib_dir / "OutsideMod.py", proj))
            collected = bundler.collect_project_files("qs", include_tests=True)
            names = [p.name for p in collected]
            self.assertIn("LocalMod.py", names)
            self.assertNotIn("Foreign.py", names)
            self.assertNotIn("OutsideMod.py", names)
            self.assertNotIn("BrokenMod.py", names)

        src_file = PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "ProjectBundler.py"
        self.assertEqual(OoGranularityVerifier(PROJECT_ROOT.parent).verify_file(src_file), [])


class TestProjectBundlerSkipsRetiredMom(unittest.TestCase):
    """Verify retired hcip/data/meta_operations_manual.md is excluded from data bundles."""

    def test_collect_project_data_files_excludes_meta_operations_manual(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            hcip_data = root / "hcip" / "data"
            hcip_data.mkdir(parents=True, exist_ok=True)
            (hcip_data / "meta_operations_manual.md").write_text(
                "# Retired MOM stub\n", encoding="utf-8"
            )
            (hcip_data / "hcip_names.md").write_text("# Active names\n", encoding="utf-8")

            bundler = ProjectBundler(root)
            collected_names = [p.name for p in bundler.collect_project_data_files("hcip")]
            self.assertIn("hcip_names.md", collected_names)
            self.assertNotIn("meta_operations_manual.md", collected_names)


if __name__ == "__main__":
    unittest.main()
