"""Unit tests for mxy.tasks.BridgeWorkspaceCatalog caching, bundles, stitching, & SWR."""

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB_PYTHON = PROJECTS_ROOT / "core" / "lib" / "python"
for _lib in (LIB_PYTHON, COMMON_LIB_PYTHON):
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy.tasks.BridgeConcurrencyCoordinator import BridgeConcurrencyCoordinator  # noqa: E402
from mxy.tasks.BridgeWorkspaceCatalog import BridgeWorkspaceCatalog  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402
from mxy.tasks.WorkspaceTreeScanner import WorkspaceTreeScanner  # noqa: E402


class TestBridgeWorkspaceCatalog(unittest.TestCase):
    """Verifies SHA-12 caching, manifest parsing, lazy bundle listing, and SWR refresh."""

    def setUp(self) -> None:
        BridgeConcurrencyCoordinator.reset_state()
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for proj in ("alpha", "tasks"):
            for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                (self.root / proj / sub).mkdir(parents=True, exist_ok=True)
        (self.root / "AGENTS.md").write_text("# Root Agents\n", encoding="utf-8")
        (self.root / "config" / "prompts").mkdir(parents=True, exist_ok=True)
        (self.root / "config" / "prompts" / "sample_prompt.md").write_text(
            "Sample prompt body.\n", encoding="utf-8"
        )
        (self.root / "hcip" / "data" / "tasks").mkdir(parents=True, exist_ok=True)
        (self.root / "hcip" / "data" / "hcip_llm_v11.md").write_text(
            "# HCIP v11\n", encoding="utf-8"
        )
        self.paths = WorkspacePaths(projects_root=self.root)
        self.paths.ensure_dirs()

    def tearDown(self) -> None:
        BridgeConcurrencyCoordinator.wait_workspace_refresh(timeout_sec=3.0)
        BridgeConcurrencyCoordinator.reset_state()
        self.tmp.cleanup()

    def test_cached_file_sha12_and_manifest_drift(self) -> None:
        mod_file = self.root / "alpha" / "lib" / "python" / "mxy" / "alpha" / "Widget.py"
        mod_file.parent.mkdir(parents=True, exist_ok=True)
        mod_file.write_text('"""Widget."""\nclass Widget:\n    pass\n', encoding="utf-8")

        sha_v1 = BridgeWorkspaceCatalog.cached_file_sha12(mod_file)
        self.assertIsNotNone(sha_v1)
        self.assertEqual(len(sha_v1 or ""), 12)

        pack_path = self.paths.packs_dir / "alpha_pack.txt"
        WorkspaceTreeScanner.pack_files(
            self.root,
            ["alpha/lib/python/mxy/alpha/Widget.py"],
            pack_path,
        )
        pack_txt = pack_path.read_text(encoding="utf-8")
        rows_initial = BridgeWorkspaceCatalog.parse_bundle_manifest_entries(
            pack_txt, paths=self.paths
        )
        self.assertEqual(len(rows_initial), 1)
        self.assertEqual(rows_initial[0]["sha256_12"], sha_v1)
        self.assertEqual(rows_initial[0]["live_disk_sha12"], sha_v1)

        mod_file.write_text(
            '"""Widget v2."""\nclass Widget:\n    x = 2\n', encoding="utf-8"
        )
        bumped = mod_file.stat().st_mtime + 2.0
        os.utime(mod_file, (bumped, bumped))

        sha_v2 = BridgeWorkspaceCatalog.cached_file_sha12(mod_file)
        self.assertNotEqual(sha_v1, sha_v2)
        rows_drifted = BridgeWorkspaceCatalog.parse_bundle_manifest_entries(
            pack_txt, paths=self.paths
        )
        self.assertEqual(rows_drifted[0]["sha256_12"], sha_v1)
        self.assertEqual(rows_drifted[0]["live_disk_sha12"], sha_v2)

    def test_ensure_fresh_project_bundles_list(self) -> None:
        mod_file = self.root / "alpha" / "lib" / "python" / "mxy" / "alpha" / "Service.py"
        mod_file.parent.mkdir(parents=True, exist_ok=True)
        mod_file.write_text(
            '"""Service."""\nclass Service:\n    """Svc."""\n'
            '    def ping(self) -> str:\n        """Ping."""\n        return "ok"\n',
            encoding="utf-8",
        )
        test_file = self.root / "alpha" / "tests" / "python" / "mxy" / "alpha" / "TestService.py"
        test_file.parent.mkdir(parents=True, exist_ok=True)
        test_file.write_text("class TestService:\n    pass\n", encoding="utf-8")

        rebuilt = BridgeWorkspaceCatalog.ensure_fresh_project_bundles(self.paths, ["alpha"])
        self.assertIn("alpha", rebuilt)
        self.assertTrue((self.root / "alpha" / "alpha_bundle.txt").is_file())
        self.assertTrue((self.root / "alpha" / "alpha_bundle_all.txt").is_file())

        ws_iface = BridgeWorkspaceCatalog.stitch_workspace_interface(self.paths)
        ws_inv = BridgeWorkspaceCatalog.stitch_workspace_inventory(self.paths)
        self.assertTrue(ws_iface.is_file())
        self.assertTrue(ws_inv.is_file())

        prompts = BridgeWorkspaceCatalog.load_canonical_prompts(self.paths)
        self.assertTrue(prompts.get("ok"))
        self.assertIn("sample_prompt", prompts.get("prompts", {}))

        dl_dir = self.root / "_downloads"
        dl_dir.mkdir(parents=True, exist_ok=True)
        ext_pack = dl_dir / "external_pack.txt"
        ext_pack.write_text("# METACLAW MULTI-FILE PACK\nBody\n", encoding="utf-8")
        (dl_dir / "ignored.txt.done").write_text("# METACLAW OLD\n", encoding="utf-8")

        entries = BridgeWorkspaceCatalog.list_workspace_files(self.paths, downloads_dir=dl_dir)
        names = {e["name"] for e in entries}
        self.assertIn("AGENTS.md", names)
        self.assertIn("alpha_bundle.txt", names)
        self.assertIn("hcip_llm_v11.md", names)
        self.assertIn("external_pack.txt", names)
        ext_entries = [e for e in entries if e.get("external_only")]
        self.assertEqual(len(ext_entries), 1)
        self.assertIsNone(ext_entries[0]["rel_path"])

    def test_list_workspace_files_lazy_and_swr(self) -> None:
        """Skips synchronous bundle rebuilds and refreshes warm catalog asynchronously."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            for proj in ("tasks", "hcip", "alpha"):
                for sub in ("bin", "data", "docs", "lib", "tests"):
                    (root / proj / sub).mkdir(parents=True, exist_ok=True)
            (root / "AGENTS.md").write_text("# Agents\n", encoding="utf-8")
            (root / "alpha" / "lib" / "mod.py").write_text('"""Mod."""\nVAL = 1\n', encoding="utf-8")
            paths = WorkspacePaths(projects_root=root)
            paths.ensure_dirs()

            ensure_calls = 0

            class _LazyBridge:
                _BRIDGE_RUNTIME_BOX: dict = {}

                @staticmethod
                def ensure_fresh_project_bundles(*_args: object) -> list:
                    nonlocal ensure_calls
                    ensure_calls += 1
                    return []

            BridgeConcurrencyCoordinator.reset_state(_LazyBridge)
            cold = BridgeWorkspaceCatalog.list_workspace_files(paths, bridge_cls=_LazyBridge)
            self.assertEqual(ensure_calls, 0)
            self.assertFalse((root / "alpha" / "alpha_bundle.txt").exists())
            self.assertTrue(any(e["rel_path"] == "AGENTS.md" for e in cold))

            t0 = time.monotonic()
            warm = BridgeWorkspaceCatalog.list_workspace_files(paths, bridge_cls=_LazyBridge)
            self.assertLess((time.monotonic() - t0) * 1000.0, 50.0)
            self.assertEqual(ensure_calls, 0)
            self.assertEqual(len(warm), len(cold))

            (root / "AGENTS.md").write_text("# Agents Updated\n", encoding="utf-8")
            BridgeConcurrencyCoordinator.bump_workspace_generation(_LazyBridge)
            stale_hit = BridgeWorkspaceCatalog.list_workspace_files(paths, bridge_cls=_LazyBridge)
            stale_agents = next(e for e in stale_hit if e["rel_path"] == "AGENTS.md")
            self.assertEqual(stale_agents["bytes"], len("# Agents\n"))

            self.assertTrue(
                BridgeConcurrencyCoordinator.wait_workspace_refresh(_LazyBridge, timeout_sec=3.0)
            )
            refreshed = BridgeWorkspaceCatalog.list_workspace_files(paths, bridge_cls=_LazyBridge)
            self.assertEqual(ensure_calls, 0)
            fresh_agents = next(e for e in refreshed if e["rel_path"] == "AGENTS.md")
            self.assertEqual(fresh_agents["bytes"], len("# Agents Updated\n"))

    def test_stitch_workspace_inventory_private(self) -> None:
        """Excludes local private repos and omits absolute host paths on stitch."""
        from mxy.core import workspace

        for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
            (self.root / "privx" / sub).mkdir(parents=True, exist_ok=True)
        priv_mod = self.root / "privx" / "lib" / "python" / "mxy" / "privx" / "Secret.py"
        priv_mod.parent.mkdir(parents=True, exist_ok=True)
        priv_mod.write_text('class Secret:\n    """Secret."""\n    pass\n', encoding="utf-8")
        pub_mod = self.root / "alpha" / "lib" / "python" / "mxy" / "alpha" / "Open.py"
        pub_mod.parent.mkdir(parents=True, exist_ok=True)
        pub_mod.write_text('class Open:\n    """Open."""\n    pass\n', encoding="utf-8")

        workspace.RepoManifest(projects_root=self.root).registerRepo(
            {"id": "privx", "dir": "privx", "owner": "privowner", "visibility": "private"}
        )
        ws_iface = BridgeWorkspaceCatalog.stitch_workspace_interface(self.paths)
        ws_inv = BridgeWorkspaceCatalog.stitch_workspace_inventory(self.paths)
        iface_txt = ws_iface.read_text(encoding="utf-8")
        inv_txt = ws_inv.read_text(encoding="utf-8")
        first_ln = inv_txt.splitlines()[0]

        self.assertEqual(first_ln, f"# WORKSPACE INVENTORY: {self.root.name}")
        self.assertFalse("/Users/" in first_ln or "/home/" in first_ln)
        self.assertTrue("Open.py" in iface_txt)
        self.assertFalse("Secret.py" in iface_txt)
        self.assertFalse("privx/" in inv_txt)


if __name__ == "__main__":
    unittest.main()
