"""Unit tests for mxy.tasks.BridgeVendorAndIndexSyncer vendor & index sync."""

import json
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

from mxy import tasks  # BridgeVendorAndIndexSyncer, InterfaceGenerator, SprintStateLedger, WorkspacePaths  # noqa: E402
from mxy.core import workspace  # VendorSyncEngine  # noqa: E402


class TestBridgeVendorAndIndexSyncer(unittest.TestCase):
    """Single-SUT tests for BridgeVendorAndIndexSyncer methods."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for proj in ("core", "alpha", "chatx", "audio", "compactorx", "tasks"):
            for sub in tasks.WorkspacePaths.FORMAL_PROJECT_DIRS:
                (self.root / proj / sub).mkdir(parents=True, exist_ok=True)
        self.paths = tasks.WorkspacePaths(projects_root=self.root)
        self.paths.ensure_dirs()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_resolve_vendor_engine_cls(self) -> None:
        """Defaults to workspace.VendorSyncEngine when no bridge override exists."""
        cls_out = tasks.BridgeVendorAndIndexSyncer.resolveVendorEngineCls(None)
        self.assertIs(cls_out, workspace.VendorSyncEngine)

    def test_collect_projects_to_sync(self) -> None:
        """Selects all downstream targets on common edits or pinned subset when present."""
        src_dir = self.root / "core" / "lib" / "javascript" / "mxy" / "core"
        src_dir.mkdir(parents=True, exist_ok=True)
        (src_dir / "Util.js").write_text("export const V = 1;\n", encoding="utf-8")
        for proj in ("chatx", "audio"):
            dest_mod = self.root / proj / "lib" / "javascript" / "mxy" / "core" / "Util.js"
            dest_mod.parent.mkdir(parents=True, exist_ok=True)
            dest_mod.write_text("export const V = 0;\n", encoding="utf-8")
        cfg = {
            "targets": [
                {"project": p, "destDir": f"{p}/lib/javascript/mxy/core", "modules": ["Util.js"]}
                for p in ("chatx", "audio")
            ]
        }
        all_sel = tasks.BridgeVendorAndIndexSyncer.collectProjectsToSync(
            self.paths, src_dir, cfg, ["core/lib/javascript/mxy/core/Util.js"], None
        )
        self.assertEqual(all_sel, ["chatx", "audio"])
        pin_sel = tasks.BridgeVendorAndIndexSyncer.collectProjectsToSync(
            self.paths, src_dir, cfg, ["core/lib/javascript/mxy/core/Util.js"], ["chatx"]
        )
        self.assertEqual(pin_sel, ["chatx"])
        (self.root / "audio" / "lib" / "javascript" / "mxy" / "core" / "Util.js").unlink()
        missing_sel = tasks.BridgeVendorAndIndexSyncer.collectProjectsToSync(
            self.paths, src_dir, cfg, ["core/lib/javascript/mxy/core/Util.js"], ["chatx"]
        )
        self.assertEqual(missing_sel, ["chatx", "audio"])

    def test_auto_sync_common_vendors(self) -> None:
        """Syncs @mxy/core JS modules into downstream targets and stamps attribution."""
        src_dir = self.root / "core" / "lib" / "javascript" / "mxy" / "core"
        src_dir.mkdir(parents=True, exist_ok=True)
        (src_dir / "Util.js").write_text("export const V = 9;\n", encoding="utf-8")
        cfg = {
            "sourceDir": "core/lib/javascript/mxy/core",
            "targets": [
                {"project": "chatx", "destDir": "chatx/lib/javascript/mxy/core", "modules": ["Util.js"]}
            ],
        }
        (self.root / "core" / "data" / "vendor_targets.json").write_text(
            json.dumps(cfg), encoding="utf-8"
        )
        synced = tasks.BridgeVendorAndIndexSyncer.autoSyncCommonVendors(
            self.paths, ["core/lib/javascript/mxy/core/Util.js"]
        )
        self.assertEqual(synced, ["chatx/lib/javascript/mxy/core/Util.js"])
        attr = tasks.FileAttributionLedger(self.paths).get_attribution(synced[0])
        self.assertIsNotNone(attr)
        self.assertEqual(attr["writer_kind"], "sync_vendor")

    def test_autoSyncCommonVendors_autobump(self) -> None:
        """Auto-bumps MV3 patch SemVer strictly when common JS digests change."""
        src_dir = self.root / "core" / "lib" / "javascript" / "mxy" / "core"
        src_dir.mkdir(parents=True, exist_ok=True)
        (src_dir / "Util.js").write_text("export const V = 1;\n", encoding="utf-8")
        for rel in ("chatx/project.json", "chatx/manifest.json", "chatx/package.json", "chatx/data/gemx_defaults.json"):
            fp = self.root / rel
            fp.parent.mkdir(parents=True, exist_ok=True)
            fp.write_text(json.dumps({"name": "chatx", "version": "1.13.49"}) + "\n", encoding="utf-8")
        gemx_cfg = self.root / "chatx/lib/javascript/mxy/chatx/GemxConfig.js"
        gemx_cfg.parent.mkdir(parents=True, exist_ok=True)
        gemx_cfg.write_text('export class GemxConfig {\n  static FALLBACK_VERSION = "1.13.49";\n}\n', encoding="utf-8")
        for rel in ("compactorx/project.json", "compactorx/manifest.json"):
            (self.root / rel).write_text(json.dumps({"name": "compactorx", "version": "1.2.0"}) + "\n", encoding="utf-8")
        (self.root / "tasks/project.json").write_text(json.dumps({"name": "todo", "version": "1.13.49"}) + "\n", encoding="utf-8")
        cfg = {
            "sourceDir": "core/lib/javascript/mxy/core",
            "targets": [
                {"project": "chatx", "destDir": "chatx/lib/javascript/mxy/core", "modules": ["Util.js"]},
                {"project": "compactorx", "destDir": "compactorx/lib/javascript/mxy/core", "modules": ["Util.js"]},
            ],
        }
        cfg_path = self.root / "core" / "data" / "vendor_targets.json"
        cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
        # Seed compactorx via VendorSyncEngine so its vendored header & digest already match.
        workspace.VendorSyncEngine(
            projects_root=self.root, config_path=cfg_path
        ).sync_targets(only_projects=["compactorx"], dry_run=False, prune_stale=True)

        synced1 = tasks.BridgeVendorAndIndexSyncer.autoSyncCommonVendors(
            self.paths, ["core/lib/javascript/mxy/core/Util.js"]
        )
        self.assertEqual(synced1, ["chatx/lib/javascript/mxy/core/Util.js"])
        self.assertEqual(json.loads((self.root / "chatx/manifest.json").read_text(encoding="utf-8"))["version"], "1.13.50")
        self.assertEqual(json.loads((self.root / "chatx/project.json").read_text(encoding="utf-8"))["version"], "1.13.50")
        self.assertTrue('FALLBACK_VERSION = "1.13.50"' in gemx_cfg.read_text(encoding="utf-8"))
        self.assertEqual(json.loads((self.root / "compactorx/manifest.json").read_text(encoding="utf-8"))["version"], "1.2.0")
        self.assertEqual(json.loads((self.root / "tasks/project.json").read_text(encoding="utf-8"))["version"], "1.13.49")
        attr = tasks.FileAttributionLedger(self.paths).get_attribution("chatx/manifest.json")
        self.assertIsNotNone(attr)
        self.assertEqual(attr["writer_kind"], "semver_autobump")

        # Repeat sync with unchanged Util.js digest must not bump versions.
        synced2 = tasks.BridgeVendorAndIndexSyncer.autoSyncCommonVendors(
            self.paths, ["core/lib/javascript/mxy/core/Util.js"]
        )
        self.assertEqual(synced2, [])
        self.assertEqual(json.loads((self.root / "chatx/manifest.json").read_text(encoding="utf-8"))["version"], "1.13.50")
        self.assertEqual(json.loads((self.root / "compactorx/manifest.json").read_text(encoding="utf-8"))["version"], "1.2.0")

        # Mutate Util.js digest and verify both MV3 extensions auto-bump cleanly.
        (src_dir / "Util.js").write_text("export const V = 2;\n", encoding="utf-8")
        synced3 = tasks.BridgeVendorAndIndexSyncer.autoSyncCommonVendors(
            self.paths, ["core/lib/javascript/mxy/core/Util.js"]
        )
        self.assertEqual(len(synced3), 2)
        self.assertEqual(json.loads((self.root / "chatx/manifest.json").read_text(encoding="utf-8"))["version"], "1.13.51")
        self.assertEqual(json.loads((self.root / "compactorx/manifest.json").read_text(encoding="utf-8"))["version"], "1.2.1")

    def test_auto_sync_prompt_catalogs(self) -> None:
        """Compiles prompts_catalog.json and prunes .bak clutter in config/prompts."""
        p_dir = self.root / "config" / "prompts"
        prof_dir = p_dir / "profiles"
        prof_dir.mkdir(parents=True, exist_ok=True)
        (p_dir / "hello_flow.md").write_text("# Hello\n\nBody.\n", encoding="utf-8")
        self.assertEqual(
            tasks.BridgeVendorAndIndexSyncer.autoSyncPromptCatalogs(
                self.paths, ["alpha/lib/a.py"]
            ),
            [],
        )
        bak_file = prof_dir / "local_farm.md.bak"
        bak_file.write_text("stale backup\n", encoding="utf-8")
        written = tasks.BridgeVendorAndIndexSyncer.autoSyncPromptCatalogs(
            self.paths, ["config/prompts/hello_flow.md"]
        )
        self.assertIn("chatx/data/prompts_catalog.json", written)
        self.assertFalse(bak_file.exists())

        # Also sweeps residual prompt backups even when written_rels targets code
        bak_file.write_text("residual backup\n", encoding="utf-8")
        tasks.BridgeVendorAndIndexSyncer.autoSyncPromptCatalogs(
            self.paths, ["alpha/lib/a.py"]
        )
        self.assertFalse(bak_file.exists())

    def test_should_defer_workspace_interface(self) -> None:
        """Defers during active intermediate batches and flushes at Stage-4 or non-sprint."""
        self.assertTrue(
            tasks.BridgeVendorAndIndexSyncer.shouldDeferWorkspaceInterface(
                self.paths, pending_parts=[{"rel_path": "a.py"}]
            )
        )
        self.assertFalse(
            tasks.BridgeVendorAndIndexSyncer.shouldDeferWorkspaceInterface(
                self.paths, batch_id="stage4", sprint_id="S1"
            )
        )
        store = tasks.SprintStateLedger(self.paths)
        store.register_or_update_sprint(
            {
                "sprint_id": "SYNC-DEF",
                "title": "Sync Defer",
                "target_projects": ["alpha"],
                "batches": [
                    {"id": "B1", "title": "One", "gear": "MED", "expected_files": ["alpha/a.py"], "prompt": "P1"}
                ],
            },
            session_id="gemx:33",
            tab_id=33,
            chat_scope="/app/sync33",
        )
        self.assertTrue(
            tasks.BridgeVendorAndIndexSyncer.shouldDeferWorkspaceInterface(
                self.paths, origin_chat_scope="/app/sync33"
            )
        )
        store.mutate_batch("SYNC-DEF", "mark_done", "B1")
        self.assertFalse(
            tasks.BridgeVendorAndIndexSyncer.shouldDeferWorkspaceInterface(
                self.paths, origin_chat_scope="/app/sync33"
            )
        )

    def test_refresh_indexes_after_write(self) -> None:
        """Regenerates project INTERFACE.md/INVENTORY.md and records auto_indexer attribution."""
        alpha_mod = self.root / "alpha" / "lib" / "python" / "mxy" / "alpha" / "Item.py"
        alpha_mod.parent.mkdir(parents=True, exist_ok=True)
        alpha_mod.write_text("class Item:\n    def val(self) -> int:\n        return 1\n", encoding="utf-8")
        indexer = tasks.InterfaceGenerator(self.root)
        idx_ms, bun_ms = tasks.BridgeVendorAndIndexSyncer.refreshIndexesAfterWrite(
            self.paths, indexer, 11, ["alpha"], ["alpha/lib/python/mxy/alpha/Item.py"],
            "/ingest", None, None, defer_workspace_interface=True,
        )
        self.assertGreaterEqual(idx_ms, 0)
        self.assertEqual(bun_ms, 0)
        self.assertTrue((self.root / "alpha" / "docs" / "INTERFACE.md").is_file())
        attr = tasks.FileAttributionLedger(self.paths).get_attribution("alpha/docs/INTERFACE.md")
        self.assertIsNotNone(attr)
        self.assertEqual(attr["writer_kind"], "auto_indexer")

    def test_refreshIndexesAfterWrite_symlink(self) -> None:
        """Skips generating docs/INTERFACE.md inside symlinked metaxy mount."""
        with tempfile.TemporaryDirectory() as ext_td:
            ext_root = Path(ext_td).resolve()
            (ext_root / "bin").mkdir(parents=True, exist_ok=True)
            (ext_root / "bin" / "tool.py").write_text("X = 1\n", encoding="utf-8")
            (self.root / "metaxy").symlink_to(ext_root, target_is_directory=True)
            indexer = tasks.InterfaceGenerator(self.root)
            tasks.BridgeVendorAndIndexSyncer.refreshIndexesAfterWrite(
                self.paths, indexer, 11, ["metaxy"], ["metaxy/bin/tool.py"],
                "/ingest", None, None, defer_workspace_interface=True,
            )
            self.assertFalse((ext_root / "docs" / "INTERFACE.md").exists())

    def test_refreshIndexesAfterWrite_private(self) -> None:
        """Excludes local private repos from auto-indexed root WORKSPACE_* files."""
        for sub in tasks.WorkspacePaths.FORMAL_PROJECT_DIRS:
            (self.root / "privx" / sub).mkdir(parents=True, exist_ok=True)
        (self.root / "privx" / "bin" / "priv_cli.py").write_text("X = 1\n", encoding="utf-8")
        (self.root / "alpha" / "bin" / "pub_cli.py").write_text("Y = 2\n", encoding="utf-8")
        for ws_doc in ("WORKSPACE_INTERFACE.md", "WORKSPACE_CLI.md", "WORKSPACE_INVENTORY.md"):
            (self.root / ws_doc).write_text("# Seed\n", encoding="utf-8")
        workspace.RepoManifest(projects_root=self.root).registerRepo(
            {"id": "privx", "dir": "privx", "owner": "privowner", "visibility": "private"}
        )

        indexer = tasks.InterfaceGenerator(self.root)
        tasks.BridgeVendorAndIndexSyncer.refreshIndexesAfterWrite(
            self.paths, indexer, 11, ["alpha", "privx"],
            ["alpha/bin/pub_cli.py", "privx/bin/priv_cli.py"],
            "/ingest", None, None, defer_workspace_interface=False,
        )
        inv_txt = (self.root / "WORKSPACE_INVENTORY.md").read_text(encoding="utf-8")
        cli_txt = (self.root / "WORKSPACE_CLI.md").read_text(encoding="utf-8")
        first_ln = inv_txt.splitlines()[0]
        self.assertEqual(first_ln, f"# WORKSPACE INVENTORY: {self.root.name}")
        self.assertFalse("/Users/" in first_ln or "/home/" in first_ln)
        self.assertTrue("pub_cli.py" in cli_txt)
        self.assertFalse("priv_cli.py" in cli_txt)
        self.assertFalse("privx/" in inv_txt)


if __name__ == "__main__":
    unittest.main()
