"""Unit tests for mxy.tasks.WorkspaceDocStitcher."""

import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
for _lib in (PROJECT_ROOT / "lib" / "python", PROJECTS_ROOT / "core" / "lib" / "python"):
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy import tasks  # IncrementalIndexCache, InterfaceGenerator, WorkspaceDocStitcher  # noqa: E402


class TestWorkspaceDocStitcher(unittest.TestCase):
    """Tests O(Projects) concatenation, target-only refresh, and --force behavior."""

    def _seedProject(self, root: Path, name: str, with_docs: bool = True) -> None:
        """Create a formal sibling project tree with optional persisted docs."""
        for sub in tasks.WorkspaceDocStitcher.FORMAL_PROJECT_DIRS:
            (root / name / sub).mkdir(parents=True, exist_ok=True)
        mod = root / name / "lib" / "python" / "mxy" / name / "Widget.py"
        mod.parent.mkdir(parents=True, exist_ok=True)
        mod.write_text(
            '"""Widget module."""\n\nclass Widget:\n    """Sample widget."""\n\n'
            '    def ping(self) -> str:\n        """Return pong."""\n        return "pong"\n',
            encoding="utf-8",
        )
        if with_docs:
            (root / name / "docs" / "INTERFACE.md").write_text(
                f"# {name} Project Interface Index\n\n"
                "Auto-generated on 2026-12-20 00:00:00. Attach alongside CLI scripts.\n"
                "so AI collaborators can pinpoint exact class files.\n\n"
                f"### {name}/lib/python/mxy/{name}/Widget.py (8 lines)\n"
                "- Class Widget - Sample widget `sha256:abcdef123456`\n",
                encoding="utf-8",
            )
            (root / name / "docs" / "INVENTORY.md").write_text(
                f"# WORKSPACE INVENTORY: {root}\n"
                f"Scope: {name} | Listed Files: 3 (1.2K)\n\n"
                f"## {name} (1 files, 512B)\n"
                "- Widget.py | 512B 8L 12-20\n",
                encoding="utf-8",
            )

    def test_sanitizeMarkdown_clean(self) -> None:
        """Strips inline backticks, CRLF endings, and hash tokens."""
        raw = "Line `code` sha256:0123456789ab\r\nmd5:abcdef012345 end\r\n"
        clean = tasks.WorkspaceDocStitcher.sanitizeMarkdown(raw)
        self.assertFalse("`" in clean)
        self.assertFalse("sha256:" in clean)
        self.assertFalse("md5:" in clean)
        self.assertFalse("\r" in clean)

    def test_stitchWorkspaceInterface_concat(self) -> None:
        """Concatenates persisted project INTERFACE.md files under TOC and banners."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self._seedProject(root, "alpha", with_docs=True)
            self._seedProject(root, "beta", with_docs=True)
            self._seedProject(root, "gamma", with_docs=False)

            stitcher = tasks.WorkspaceDocStitcher(root)
            t0 = time.monotonic()
            out_path = stitcher.stitchWorkspaceInterface()
            elapsed = time.monotonic() - t0

            self.assertLess(elapsed, 0.5)
            text = out_path.read_text(encoding="utf-8")
            for needle in (
                "# Workspace Interface Index",
                "## Table of Contents",
                "## Project: alpha",
                "## Project: beta",
                "## Project: gamma",
                "Source: alpha/docs/INTERFACE.md",
                "Class Widget",
                "Missing persisted gamma/docs/INTERFACE.md",
            ):
                self.assertTrue(needle in text, f"Missing {needle!r} in {len(text)}B")
            self.assertFalse("`" in text)
            self.assertFalse("sha256:" in text)

    def test_stitchWorkspaceInventory_concat(self) -> None:
        """Concatenates persisted INVENTORY.md files and sums Listed Files."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "AGENTS.md").write_text("# Agents\n", encoding="utf-8")
            self._seedProject(root, "alpha", with_docs=True)
            self._seedProject(root, "beta", with_docs=True)

            stitcher = tasks.WorkspaceDocStitcher(root)
            out_path = stitcher.stitchWorkspaceInventory()
            text = out_path.read_text(encoding="utf-8")
            for needle in (
                "Projects: 2 | Listed Files: 7",
                "## Table of Contents",
                "- AGENTS.md |",
                "## Project: alpha",
                "## Project: beta",
                "- Widget.py | 512B 8L 12-20",
            ):
                self.assertTrue(needle in text, f"Missing {needle!r} in {len(text)}B")

    def test_refreshAndStitch_targetOnly(self) -> None:
        """Refreshes only target project and never re-parses sibling source trees."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self._seedProject(root, "alpha", with_docs=True)
            self._seedProject(root, "beta", with_docs=True)
            sentinel = "# beta Project Interface Index\n\n### SENTINEL_BETA_DOC\n"
            (root / "beta" / "docs" / "INTERFACE.md").write_text(sentinel, encoding="utf-8")

            indexer = tasks.InterfaceGenerator(root)
            stitcher = tasks.WorkspaceDocStitcher(root)
            parsed_projects = []
            orig_gen = indexer.generate_project_interface

            def _spy_gen(proj_name: str) -> Path:
                parsed_projects.append(proj_name)
                return orig_gen(proj_name)

            with patch.object(indexer, "generate_project_interface", side_effect=_spy_gen):
                res = stitcher.refreshAndStitch(
                    targets=["alpha"],
                    force=False,
                    all_formal=False,
                    indexer=indexer,
                )

            self.assertEqual(parsed_projects, ["alpha"])
            ws_text = res["workspace_interface"].read_text(encoding="utf-8")
            self.assertTrue("SENTINEL_BETA_DOC" in ws_text)
            self.assertTrue("alpha/lib/python/mxy/alpha/Widget.py" in ws_text)

    def test_refreshAndStitch_force(self) -> None:
        """Skips unchanged project on second pass and regenerates when force=True."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "tasks" / "data").mkdir(parents=True, exist_ok=True)
            self._seedProject(root, "alpha", with_docs=False)
            stitcher = tasks.WorkspaceDocStitcher(root)
            indexer = tasks.InterfaceGenerator(root)

            r1 = stitcher.refreshAndStitch(targets=["alpha"], force=False, indexer=indexer)
            self.assertFalse(r1["projects"][0]["skipped"])

            r2 = stitcher.refreshAndStitch(targets=["alpha"], force=False, indexer=indexer)
            self.assertTrue(r2["projects"][0]["skipped"])

            r3 = stitcher.refreshAndStitch(targets=["alpha"], force=True, indexer=indexer)
            self.assertFalse(r3["projects"][0]["skipped"])

    def test_refreshAndStitch_cliWrappers(self) -> None:
        """Stitches WORKSPACE_CLI.md with top env/bin/metaxy CLI wrapper summary."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "tasks" / "data").mkdir(parents=True, exist_ok=True)
            self._seedProject(root, "alpha", with_docs=False)
            stitcher = tasks.WorkspaceDocStitcher(root)
            indexer = tasks.InterfaceGenerator(root)

            res = stitcher.refreshAndStitch(targets=["alpha"], force=False, indexer=indexer)
            cli_text = res["workspace_cli"].read_text(encoding="utf-8")
            for needle in (
                "## 1. Installed CLI Wrappers (env/bin/metaxy & bin/)",
                "- **chatx:**",
                "status=tasks/bin/mxy_services.py (prepends: diagnose)",
            ):
                self.assertTrue(
                    needle in cli_text,
                    f"Missing {needle!r} in {len(cli_text)}B (head={cli_text[:120]!r})",
                )
            self.assertTrue(chr(96) not in cli_text)

    def test_writeIfChanged_idempotent(self) -> None:
        """Avoids rewriting disk file when normalized content is identical."""
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp).resolve() / "WORKSPACE_INTERFACE.md"
            tasks.WorkspaceDocStitcher.writeIfChanged(target, "hello\r\nworld\r\n")
            self.assertEqual(target.read_bytes(), b"hello\nworld\n")
            mtime_before = target.stat().st_mtime_ns
            tasks.WorkspaceDocStitcher.writeIfChanged(target, "hello\nworld\n")
            self.assertEqual(target.stat().st_mtime_ns, mtime_before)

    def test_refreshAndStitch_private(self) -> None:
        """Excludes local private repos from root routers and omits host paths."""
        from mxy.core import workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "tasks" / "data").mkdir(parents=True, exist_ok=True)
            self._seedProject(root, "alpha", with_docs=True)
            self._seedProject(root, "privx", with_docs=True)
            workspace.RepoManifest(projects_root=root).registerRepo(
                {"id": "privx", "dir": "privx", "owner": "privowner", "visibility": "private"}
            )

            stitcher = tasks.WorkspaceDocStitcher(root)
            res = stitcher.refreshAndStitch(targets=["alpha", "privx"], force=True)
            iface_txt = res["workspace_interface"].read_text(encoding="utf-8")
            inv_txt = res["workspace_inventory"].read_text(encoding="utf-8")
            first_ln = inv_txt.splitlines()[0]

            self.assertEqual(first_ln, f"# WORKSPACE INVENTORY: {root.name}")
            self.assertFalse("/Users/" in first_ln or "/home/" in first_ln)
            self.assertTrue("## Project: alpha" in iface_txt)
            self.assertFalse("privx" in iface_txt)
            self.assertFalse("privx" in inv_txt)


if __name__ == "__main__":
    unittest.main()
