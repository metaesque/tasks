"""Unit tests for mxy.tasks.ProjectSemverBumper."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ANCHOR_ROOT = Path(__file__).resolve().parents[5]
for _rel in ("tasks/lib/python", "core/lib/python"):
    _p = str(ANCHOR_ROOT / _rel)
    if _p not in sys.path:
        sys.path.insert(0, _p)

from mxy.tasks.FileAttributionLedger import FileAttributionLedger  # noqa: E402
from mxy.tasks.ProjectSemverBumper import ProjectSemverBumper  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class TestProjectSemverBumper(unittest.TestCase):
    """Verify independent per-project SemVer parity, bumping, and auto-bumps."""

    def _scaffold(self, root: Path, todo_ver: str = "1.13.49", gemx_ver: str = "1.13.49") -> WorkspacePaths:
        """Create isolated todo, gemx, and compactorx workspace fixtures."""
        for proj in ("tasks", "chatx", "compactorx", "core"):
            for sub in ("bin", "data", "docs", "lib", "tests"):
                (root / proj / sub).mkdir(parents=True, exist_ok=True)
        (root / "tasks" / "project.json").write_text(
            json.dumps({
                "schema_version": 1,
                "name": "tasks",
                "version": todo_ver,
                "lockstep_group": "",
                "version_targets": [
                    {"path": "tasks/lib/python/mxy/tasks/HodoBridgeHandler.py", "kind": "bridge_version"}
                ],
            }, indent=2) + "\n",
            encoding="utf-8",
        )
        bridge_p = root / "tasks/lib/python/mxy/tasks/HodoBridgeHandler.py"
        bridge_p.parent.mkdir(parents=True, exist_ok=True)
        bridge_p.write_text(
            f'class HodoBridgeHandler:\n    BRIDGE_VERSION = "{todo_ver}"\n',
            encoding="utf-8",
        )
        # Keep legacy cross-project entry in chatx/project.json to prove strict filtering.
        (root / "chatx" / "project.json").write_text(
            json.dumps({
                "schema_version": 1,
                "name": "chatx",
                "version": gemx_ver,
                "lockstep_group": "metaclaw_core",
                "version_targets": [
                    {"path": "tasks/lib/python/mxy/tasks/HodoBridgeHandler.py", "kind": "bridge_version"},
                    {"path": "chatx/lib/javascript/mxy/chatx/GemxConfig.js", "kind": "gemx_fallback"},
                    {"path": "chatx/manifest.json", "kind": "json_version"},
                    {"path": "chatx/package.json", "kind": "json_version"},
                    {"path": "chatx/data/gemx_defaults.json", "kind": "json_version"},
                ],
            }, indent=2) + "\n",
            encoding="utf-8",
        )
        gemx_cfg = root / "chatx/lib/javascript/mxy/chatx/GemxConfig.js"
        gemx_cfg.parent.mkdir(parents=True, exist_ok=True)
        gemx_cfg.write_text(
            "export class GemxConfig {\n"
            f'  static FALLBACK_VERSION = "{gemx_ver}";\n'
            f'  static syncVersion1132() {{ GemxConfig.FALLBACK_VERSION = "{gemx_ver}"; }}\n'
            "}\n",
            encoding="utf-8",
        )
        for rel in ("chatx/manifest.json", "chatx/package.json", "chatx/data/gemx_defaults.json"):
            p = root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps({"name": rel, "version": gemx_ver}, indent=2) + "\n", encoding="utf-8")
        (root / "compactorx/manifest.json").write_text(
            json.dumps({"name": "compactorx", "version": "1.2.0"}, indent=2) + "\n",
            encoding="utf-8",
        )
        (root / "compactorx/project.json").write_text(
            json.dumps({"name": "compactorx", "version": "1.2.0"}, indent=2) + "\n",
            encoding="utf-8",
        )
        return WorkspacePaths(projects_root=root, domain_project="tasks")

    def test_incrementSemver(self) -> None:
        """Verify patch and minor SemVer increments and invalid input rejection."""
        self.assertEqual(ProjectSemverBumper.incrementSemver("1.13.49", "patch"), "1.13.50")
        self.assertEqual(ProjectSemverBumper.incrementSemver("v1.13.49", "minor"), "1.14.0")
        with self.assertRaises(ValueError):
            ProjectSemverBumper.incrementSemver("bad-ver", "patch")
        with self.assertRaises(ValueError):
            ProjectSemverBumper.incrementSemver("1.2.3", "major")

    def test_resolveProjectTargets_isolated(self) -> None:
        """Verify gemx target resolution strips cross-project HodoBridgeHandler.py."""
        with tempfile.TemporaryDirectory() as td:
            paths = self._scaffold(Path(td).resolve())
            bumper = ProjectSemverBumper(paths)
            todo_rels = [t["path"] for t in bumper.resolveProjectTargets("tasks")]
            gemx_rels = [t["path"] for t in bumper.resolveProjectTargets("chatx")]
            self.assertEqual(
                todo_rels,
                ["tasks/project.json", "tasks/lib/python/mxy/tasks/HodoBridgeHandler.py"],
            )
            self.assertNotIn("tasks/lib/python/mxy/tasks/HodoBridgeHandler.py", gemx_rels)
            self.assertEqual(len(gemx_rels), 5)

    def test_checkWorkspaceParity_decoupled(self) -> None:
        """Verify independent todo and gemx versions pass while intra-project drift fails."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            paths = self._scaffold(root, todo_ver="1.13.50", gemx_ver="1.13.49")
            bumper = ProjectSemverBumper(paths)
            ok_res = bumper.checkWorkspaceParity(include_optional_mv3=True)
            self.assertTrue(ok_res["ok"])
            self.assertEqual(ok_res["projects"]["tasks"]["version"], "1.13.50")
            self.assertEqual(ok_res["projects"]["chatx"]["version"], "1.13.49")
            self.assertEqual(ok_res["projects"]["compactorx"]["version"], "1.2.0")

            (root / "chatx/manifest.json").write_text('{"version": "1.13.48"}\n', encoding="utf-8")
            bad_res = bumper.checkWorkspaceParity()
            self.assertFalse(bad_res["ok"])
            self.assertEqual(bad_res["failed_projects"], ["chatx"])
            self.assertTrue(bad_res["projects"]["tasks"]["ok"])

    def test_bumpProject_isolated(self) -> None:
        """Verify bumping todo patch leaves gemx untouched and vice versa."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            paths = self._scaffold(root, todo_ver="1.13.49", gemx_ver="1.13.49")
            bumper = ProjectSemverBumper(paths)
            t_res = bumper.bumpProject("tasks", bump_part="patch")
            self.assertEqual(t_res["version"], "1.13.50")
            self.assertEqual(len(t_res["updated_files"]), 2)
            self.assertEqual(bumper.checkProjectParity("tasks")["version"], "1.13.50")
            self.assertEqual(bumper.checkProjectParity("chatx")["version"], "1.13.49")

            g_res = bumper.bumpProject("chatx", bump_part="minor")
            self.assertEqual(g_res["version"], "1.14.0")
            self.assertEqual(len(g_res["updated_files"]), 5)
            self.assertEqual(bumper.checkProjectParity("chatx")["version"], "1.14.0")
            self.assertEqual(bumper.checkProjectParity("tasks")["version"], "1.13.50")

    def test_classifyBumpableProjects(self) -> None:
        """Verify only substantive code, CLI, web, and manifest paths trigger bumps."""
        with tempfile.TemporaryDirectory() as td:
            paths = self._scaffold(Path(td).resolve())
            bumper = ProjectSemverBumper(paths)
            self.assertEqual(
                bumper.classifyBumpableProjects([
                    "tasks/docs/DESIGN.md",
                    "tasks/tests/python/mxy/tasks/TestFoo.py",
                    "tasks/docs/INTERFACE.md",
                    "chatx/project.json",
                ]),
                [],
            )
            self.assertEqual(
                bumper.classifyBumpableProjects([
                    "tasks/bin/bump_version.py",
                    "chatx/ext/content.js",
                    "compactorx/manifest.json",
                ]),
                ["chatx", "compactorx", "tasks"],
            )

    def test_autoBumpSprintProjects_impl(self) -> None:
        """Verify Stage-4 impl auto-bump increments touched project once with attribution."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            paths = self._scaffold(root, todo_ver="1.13.49", gemx_ver="1.13.49")
            attr = FileAttributionLedger(paths, clock_fn=lambda: "2026-12-22T23:55:00Z")
            mod_p = root / "tasks/lib/python/mxy/tasks/NewMod.py"
            mod_p.parent.mkdir(parents=True, exist_ok=True)
            mod_p.write_text("X = 1\n", encoding="utf-8")
            attr.record_writes(["tasks/lib/python/mxy/tasks/NewMod.py"], sprint_id="SP-IMPL-1")

            bumper = ProjectSemverBumper(paths)
            first = bumper.autoBumpSprintProjects(
                "SP-IMPL-1", ledger={"kind": "impl"}, attr_ledger=attr
            )
            self.assertFalse(first["skipped"])
            self.assertEqual(len(first["bumped"]), 1)
            self.assertEqual(first["bumped"][0]["project"], "tasks")
            self.assertEqual(first["bumped"][0]["version"], "1.13.50")
            self.assertEqual(bumper.checkProjectParity("chatx")["version"], "1.13.49")
            rec = attr.get_attribution("tasks/project.json")
            assert rec is not None
            self.assertEqual(rec["writer_kind"], FileAttributionLedger.WRITER_SEMVER_AUTOBUMP)
            self.assertEqual(rec["sprint_id"], "SP-IMPL-1")

            second = bumper.autoBumpSprintProjects(
                "SP-IMPL-1", ledger={"kind": "impl"}, attr_ledger=attr
            )
            self.assertTrue(second["skipped"])
            self.assertEqual(second["reason"], "already_bumped")
            self.assertEqual(bumper.checkProjectParity("tasks")["version"], "1.13.50")

    def test_autoBumpSprintProjects_skip(self) -> None:
        """Verify non-impl and docs-only sprints skip Stage-4 patch auto-bumping."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            paths = self._scaffold(root, todo_ver="1.13.49", gemx_ver="1.13.49")
            attr = FileAttributionLedger(paths)
            doc_p = root / "tasks/docs/DESIGN.md"
            doc_p.write_text("# Design\n", encoding="utf-8")
            attr.record_writes(["tasks/docs/DESIGN.md"], sprint_id="SP-DOCS")

            bumper = ProjectSemverBumper(paths)
            res_docs = bumper.autoBumpSprintProjects(
                "SP-DOCS", ledger={"kind": "impl"}, attr_ledger=attr
            )
            self.assertTrue(res_docs["skipped"])
            self.assertEqual(res_docs["reason"], "no_substantive_paths")

            res_design = bumper.autoBumpSprintProjects(
                "SP-DESIGN", ledger={"kind": "design"}, attr_ledger=attr
            )
            self.assertTrue(res_design["skipped"])
            self.assertEqual(res_design["reason"], "non_impl_sprint")
            self.assertEqual(bumper.checkProjectParity("tasks")["version"], "1.13.49")

    def test_bumpVendorSyncedProjects(self) -> None:
        """Verify MV3 vendor sync bumps only mutated extensions and records attribution."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            paths = self._scaffold(root, todo_ver="1.13.49", gemx_ver="1.13.49")
            attr = FileAttributionLedger(paths)
            bumper = ProjectSemverBumper(paths)

            noop = bumper.bumpVendorSyncedProjects([], attr_ledger=attr)
            self.assertEqual(noop["bumped"], [])

            res = bumper.bumpVendorSyncedProjects(
                ["chatx/lib/javascript/mxy/core/Util.js"], attr_ledger=attr
            )
            self.assertEqual(len(res["bumped"]), 1)
            self.assertEqual(res["bumped"][0]["project"], "chatx")
            self.assertEqual(res["bumped"][0]["version"], "1.13.50")
            self.assertEqual(bumper.checkProjectParity("tasks")["version"], "1.13.49")
            self.assertEqual(bumper.checkProjectParity("compactorx")["version"], "1.2.0")
            rec = attr.get_attribution("chatx/manifest.json")
            assert rec is not None
            self.assertEqual(rec["writer_kind"], FileAttributionLedger.WRITER_SEMVER_AUTOBUMP)


if __name__ == "__main__":
    unittest.main()
