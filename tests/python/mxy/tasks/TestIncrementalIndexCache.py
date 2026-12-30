"""Unit tests for mxy.tasks.IncrementalIndexCache mtime signatures and stitching."""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
for _rel in ("tasks/lib/python", "core/lib/python"):
    _p = str(PROJECTS_ROOT / _rel)
    if _p not in sys.path:
        sys.path.insert(0, _p)

from mxy.tasks.IncrementalIndexCache import IncrementalIndexCache  # noqa: E402
from mxy.tasks.InterfaceGenerator import InterfaceGenerator  # noqa: E402


class TestIncrementalIndexCache(unittest.TestCase):
    """Verifies mtime_ns signature invalidation, warm skip, and section stitching."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for proj in ("alpha", "tasks"):
            for sub in InterfaceGenerator.FORMAL_PROJECT_DIRS:
                (self.root / proj / sub).mkdir(parents=True, exist_ok=True)
            (self.root / proj / "lib" / "python" / "mxy" / proj).mkdir(
                parents=True, exist_ok=True
            )
            (self.root / proj / "tests" / "python" / "mxy" / proj).mkdir(
                parents=True, exist_ok=True
            )
        (self.root / "Makefile").write_text(
            ".PHONY: index\nindex: ## Build workspace indexes\n\t@true\n",
            encoding="utf-8",
        )
        (self.root / "AGENTS.md").write_text("# Agents\n", encoding="utf-8")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_computeProjectSignature_invalidation(self) -> None:
        mod = self.root / "alpha" / "lib" / "python" / "mxy" / "alpha" / "Core.py"
        mod.write_text("class Core:\n    def ping(self) -> int:\n        return 1\n", encoding="utf-8")
        mk = self.root / "alpha" / "Makefile"
        mk.write_text(".PHONY: test\ntest: ## Run tests\n\t@true\n", encoding="utf-8")

        cache = IncrementalIndexCache(self.root)
        sig1 = cache.computeProjectSignature("alpha")
        self.assertTrue(len(sig1) >= 16)

        # Generated index docs and cache JSON must never self-invalidate project signatures.
        (self.root / "alpha" / "docs" / "INTERFACE.md").write_text("# gen\n", encoding="utf-8")
        (self.root / "tasks" / "data" / "index_mtime_cache.json").write_text("{}\n", encoding="utf-8")
        self.assertEqual(cache.computeProjectSignature("alpha"), sig1)

        mk.write_text(".PHONY: test build\ntest: ## Run tests\n\t@true\n", encoding="utf-8")
        sig2 = cache.computeProjectSignature("alpha")
        self.assertNotEqual(sig1, sig2)

    def test_syncProject_skipsWarmAndRestitches(self) -> None:
        alpha_mod = self.root / "alpha" / "lib" / "python" / "mxy" / "alpha" / "Worker.py"
        alpha_mod.write_text(
            'class Worker:\n    """Alpha worker."""\n    def run(self, n: int = 1) -> int:\n        """Run worker."""\n        return n\n',
            encoding="utf-8",
        )
        (self.root / "alpha" / "bin" / "alpha_cli.py").write_text(
            '"""Alpha CLI."""\nimport argparse\ndef build_parser():\n    p = argparse.ArgumentParser(prog="alpha_cli.py")\n    p.add_argument("--fast", action="store_true", help="Fast mode.")\n    return p\n',
            encoding="utf-8",
        )
        todo_mod = self.root / "tasks" / "lib" / "python" / "mxy" / "tasks" / "Store.py"
        todo_mod.write_text(
            'class Store:\n    """Todo store."""\n    def load(self) -> bool:\n        """Load state."""\n        return True\n',
            encoding="utf-8",
        )

        indexer = InterfaceGenerator(self.root)
        cache = IncrementalIndexCache(self.root)
        cold = cache.syncWorkspaceIndexes(indexer)
        self.assertEqual(cold["refreshed_projects"], ["alpha", "tasks"])
        self.assertEqual(cold["skipped_projects"], [])
        self.assertTrue(cache.cache_path.is_file())

        ws_iface = cold["workspace_interface"].read_text(encoding="utf-8")
        ws_cli = cold["workspace_cli"].read_text(encoding="utf-8")
        ws_inv = cold["workspace_inventory"].read_text(encoding="utf-8")
        self.assertTrue("Legend (full types" in ws_iface)
        self.assertTrue("- run(n=1): Run worker" in ws_iface)
        self.assertTrue("- load(): Load state" in ws_iface)
        self.assertTrue("--fast" in ws_cli and "alpha/docs/CLI.md" in ws_cli)
        self.assertTrue("Scope: ALL |" in ws_inv and "## alpha/bin" in ws_inv)

        # Warm pass in a fresh cache instance must skip 100% of per-project generators.
        warm_cache = IncrementalIndexCache(self.root)
        with patch.object(
            indexer, "generate_project_interface", wraps=indexer.generate_project_interface
        ) as spy_iface:
            warm = warm_cache.syncWorkspaceIndexes(indexer)
            self.assertEqual(spy_iface.call_count, 0)
            self.assertEqual(warm["refreshed_projects"], [])
            self.assertEqual(warm["skipped_projects"], ["alpha", "tasks"])

        # Mutating only alpha refreshes alpha while keeping todo cached.
        alpha_mod.write_text(
            'class Worker:\n    """Alpha worker."""\n    def run_v2(self, k: int = 3) -> int:\n        """Run v2."""\n        return k\n',
            encoding="utf-8",
        )
        inc_cache = IncrementalIndexCache(self.root)
        inc = inc_cache.syncWorkspaceIndexes(indexer)
        self.assertEqual(inc["refreshed_projects"], ["alpha"])
        self.assertEqual(inc["skipped_projects"], ["tasks"])
        next_iface = inc["workspace_interface"].read_text(encoding="utf-8")
        self.assertTrue("- run_v2(k=3): Run v2" in next_iface)
        self.assertTrue("- load(): Load state" in next_iface)

    def test_stitchWorkspaceInventory_compacts4m(self) -> None:
        raw_body = (
            "# WORKSPACE INVENTORY: /tmp/ws\n"
            "Scope: alpha | Listed Files: 4 (12.0K) | Collapsed Cache Dirs: 1 (9 files)\n\n"
            "## alpha/lib (1 files, 4.0K)\n"
            "- Svc.py | 4.0K 90L 12-14 | cls:Svc(6m:m1,m2,m3,m4,m5,m6)\n"
        )
        body, stats = IncrementalIndexCache._parseInventoryBodyAndStats(raw_body)
        self.assertEqual(stats["files"], 4)
        self.assertEqual(stats["cdirs"], 1)
        self.assertEqual(stats["cfiles"], 9)
        compacted = IncrementalIndexCache._compactInventoryMethods(body, max_methods=4)
        self.assertTrue("cls:Svc(6m:m1,m2,m3,m4,+2)" in compacted)
        stripped = IncrementalIndexCache._compactInventoryMethods(compacted, max_methods=0)
        self.assertTrue("cls:Svc\n" in stripped + "\n")

    def test_syncWorkspaceIndexes_callback(self) -> None:
        """Invokes on_project_done immediately per project prior to stitching."""
        indexer = InterfaceGenerator(self.root)
        cache = IncrementalIndexCache(self.root)
        events = []
        orig_stitch = cache.stitchWorkspaceInterface

        def _spy_stitch(*args, **kwargs):
            events.append("stitch")
            return orig_stitch(*args, **kwargs)

        with patch.object(cache, "stitchWorkspaceInterface", side_effect=_spy_stitch):
            cache.syncWorkspaceIndexes(
                indexer,
                project_names=["alpha", "tasks"],
                on_project_done=lambda res: events.append((res["project"], bool(res["skipped"]))),
            )
        self.assertEqual(events, [("alpha", False), ("tasks", False), "stitch"])

        warm_events = []
        IncrementalIndexCache(self.root).syncWorkspaceIndexes(
            indexer,
            project_names=["alpha", "tasks"],
            on_project_done=lambda res: warm_events.append((res["project"], bool(res["skipped"]))),
        )
        self.assertEqual(warm_events, [("alpha", True), ("tasks", True)])

    def test_syncWorkspaceIndexes_private(self) -> None:
        """Excludes local private repos from root indexes even with explicit names."""
        from mxy.core import workspace

        for sub in InterfaceGenerator.FORMAL_PROJECT_DIRS:
            (self.root / "privx" / sub).mkdir(parents=True, exist_ok=True)
        priv_pkg = self.root / "privx" / "lib" / "python" / "mxy" / "privx"
        priv_pkg.mkdir(parents=True, exist_ok=True)
        (priv_pkg / "Vault.py").write_text(
            'class Vault:\n    """Private vault."""\n    def open(self) -> int:\n        """Open."""\n        return 1\n',
            encoding="utf-8",
        )
        (self.root / "alpha" / "lib" / "python" / "mxy" / "alpha" / "Pub.py").write_text(
            'class Pub:\n    """Public unit."""\n    def ping(self) -> int:\n        """Ping."""\n        return 2\n',
            encoding="utf-8",
        )
        workspace.RepoManifest(projects_root=self.root).registerRepo(
            {"id": "privx", "dir": "privx", "owner": "privowner", "visibility": "private"}
        )

        indexer = InterfaceGenerator(self.root)
        explicit = indexer.discover_formal_projects()
        res = IncrementalIndexCache(self.root).syncWorkspaceIndexes(
            indexer, project_names=explicit
        )
        self.assertIn("privx", res["refreshed_projects"])
        self.assertTrue((self.root / "privx" / "docs" / "INTERFACE.md").is_file())

        ws_iface = res["workspace_interface"].read_text(encoding="utf-8")
        ws_inv = res["workspace_inventory"].read_text(encoding="utf-8")
        self.assertTrue("Pub.py" in ws_iface)
        self.assertFalse("Vault.py" in ws_iface)
        self.assertFalse("privx/" in ws_inv)
        first_ln = ws_inv.splitlines()[0]
        self.assertEqual(first_ln, f"# WORKSPACE INVENTORY: {self.root.name}")
        self.assertFalse("/Users/" in first_ln or "/home/" in first_ln)


if __name__ == "__main__":
    unittest.main()
