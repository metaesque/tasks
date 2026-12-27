"""Unit tests for mxy.tasks.RuntimeVersionInspector and zero-CWD bump_version.py CLI."""

import ast
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
if str(LIB_PYTHON) not in sys.path:
    sys.path.insert(0, str(LIB_PYTHON))

from mxy.tasks.RuntimeVersionInspector import RuntimeVersionInspector  # noqa: E402


class TestRuntimeVersionInspector(unittest.TestCase):
    """Verify AST version parsing, dynamic chatx/manifest.json parity, and bump_version.py."""

    def test_inspect_versions_missing_and_corrupt(self) -> None:
        """Verify missing, valid, and corrupt bridge, todo, and gemx manifests."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            inspector = RuntimeVersionInspector(root)
            self.assertEqual(
                inspector.inspect_versions("1.11.0"),
                {
                    "running_bridge_version": "1.11.0",
                    "disk_bridge_version": None,
                    "disk_todo_version": None,
                    "disk_gemx_version": None,
                },
            )
            self.assertIsNone(inspector.read_disk_project_version("../escape"))

            bridge_file = root / RuntimeVersionInspector.BRIDGE_REL_PATH
            bridge_file.parent.mkdir(parents=True, exist_ok=True)
            bridge_file.write_text(
                "from typing import Final\n"
                'BRIDGE_VERSION = "0.9.0"\n'
                "class HodoBridgeHandler:\n"
                '    BRIDGE_VERSION = "1.9.0"\n'
                "    def ping(self) -> str:\n"
                "        return self.BRIDGE_VERSION\n"
                '    BRIDGE_VERSION: Final[str] = "1.13.6"\n',
                encoding="utf-8",
            )
            todo_proj = root / RuntimeVersionInspector.TODO_MANIFEST_REL_PATH
            todo_proj.parent.mkdir(parents=True, exist_ok=True)
            todo_proj.write_text(json.dumps({"name": "todo", "version": "1.13.6"}), encoding="utf-8")

            manifest_file = root / RuntimeVersionInspector.GEMX_MANIFEST_REL_PATH
            manifest_file.parent.mkdir(parents=True, exist_ok=True)
            manifest_file.write_text(
                json.dumps({"manifest_version": 3, "name": "GemX", "version": "1.13.5"}),
                encoding="utf-8",
            )

            snap = inspector.inspect_versions("1.11.0")
            self.assertEqual(snap["running_bridge_version"], "1.11.0")
            self.assertEqual(snap["disk_bridge_version"], "1.13.6")
            self.assertEqual(snap["disk_todo_version"], "1.13.6")
            self.assertEqual(snap["disk_gemx_version"], "1.13.5")

            self.assertEqual(
                RuntimeVersionInspector.extract_bridge_version_from_source(
                    'BRIDGE_VERSION = "1.10.0"\nBRIDGE_VERSION: str = "1.13.6"\n'
                ),
                "1.13.6",
            )
            self.assertIsNone(RuntimeVersionInspector.extract_bridge_version_from_source(""))

            manifest_file.write_text("{broken json", encoding="utf-8")
            self.assertIsNone(inspector.read_disk_gemx_version())

            bridge_file.write_text(
                "class HodoBridgeHandler:\n"
                '    BRIDGE_VERSION = "1.12.0"\n'
                '    BRIDGE_VERSION: Final[str] = "1.13.6"\n'
                "    def bad(:\n",
                encoding="utf-8",
            )
            self.assertEqual(inspector.read_disk_bridge_version(), "1.13.6")

    def test_inspect_versions_live_lockstep(self) -> None:
        """Verify live intra-project parity for todo and valid SemVer for gemx."""
        from mxy.tasks.HodoBridgeHandler import HodoBridgeHandler

        expected_todo = str(
            json.loads(
                (PROJECTS_ROOT / RuntimeVersionInspector.TODO_MANIFEST_REL_PATH).read_text(
                    encoding="utf-8"
                )
            )["version"]
        )
        expected_gemx = str(
            json.loads(
                (PROJECTS_ROOT / RuntimeVersionInspector.GEMX_MANIFEST_REL_PATH).read_text(
                    encoding="utf-8"
                )
            )["version"]
        )
        self.assertRegex(expected_todo, re.compile(r"^\d+\.\d+\.\d+$"))
        self.assertRegex(expected_gemx, re.compile(r"^\d+\.\d+\.\d+$"))

        bridge_path = PROJECTS_ROOT / RuntimeVersionInspector.BRIDGE_REL_PATH
        bridge_src = bridge_path.read_text(encoding="utf-8")
        tree = ast.parse(bridge_src)
        cls_nodes = [
            n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "HodoBridgeHandler"
        ]
        self.assertEqual(len(cls_nodes), 1)
        assigned_versions = RuntimeVersionInspector._collect_ast_version_values(cls_nodes[0].body)
        self.assertEqual(assigned_versions, [expected_todo])

        live = RuntimeVersionInspector(PROJECTS_ROOT).inspect_versions(HodoBridgeHandler.BRIDGE_VERSION)
        self.assertEqual(live["running_bridge_version"], HodoBridgeHandler.BRIDGE_VERSION)
        self.assertEqual(HodoBridgeHandler.BRIDGE_VERSION, expected_todo)
        self.assertEqual(live["disk_bridge_version"], expected_todo)
        self.assertEqual(live["disk_todo_version"], expected_todo)
        self.assertEqual(live["disk_gemx_version"], expected_gemx)

    def test_flow_bump_version_zero_cwd(self) -> None:
        bump_cli = PROJECT_ROOT / "bin" / "bump_version.py"
        cli_src = bump_cli.read_text(encoding="utf-8")
        self.assertNotIn("Path.cwd", cli_src)
        self.assertNotIn("os.getcwd", cli_src)

        with tempfile.TemporaryDirectory() as td, tempfile.TemporaryDirectory() as other_cwd:
            root = Path(td).resolve()
            (root / "tasks/lib/python/mxy/tasks").mkdir(parents=True, exist_ok=True)
            (root / "chatx/lib/javascript/mxy/chatx").mkdir(parents=True, exist_ok=True)
            (root / "chatx/data").mkdir(parents=True, exist_ok=True)

            (root / "tasks/lib/python/mxy/tasks/HodoBridgeHandler.py").write_text(
                'class HodoBridgeHandler:\n    BRIDGE_VERSION = "1.13.12"\n',
                encoding="utf-8",
            )
            (root / "chatx/lib/javascript/mxy/chatx/GemxConfig.js").write_text(
                'export class GemxConfig {\n  static init() { GemxConfig.FALLBACK_VERSION = "1.13.12"; }\n}\n',
                encoding="utf-8",
            )
            for j_rel in ("chatx/manifest.json", "chatx/package.json", "chatx/data/gemx_defaults.json"):
                (root / j_rel).write_text(json.dumps({"version": "1.13.12"}) + "\n", encoding="utf-8")

            res_bump = subprocess.run(
                [sys.executable, str(bump_cli), "--projects-root", str(root), "1.13.99"],
                cwd=other_cwd,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res_bump.returncode, 0, msg=res_bump.stderr)

            res_chk = subprocess.run(
                [sys.executable, str(bump_cli), "--projects-root", str(root), "--check", "1.13.99"],
                cwd=other_cwd,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res_chk.returncode, 0, msg=res_chk.stderr)

            snap = RuntimeVersionInspector(root).inspect_versions("1.13.99")
            self.assertEqual(snap["disk_bridge_version"], "1.13.99")
            self.assertEqual(snap["disk_gemx_version"], "1.13.99")
            self.assertIn(
                '"1.13.99"',
                (root / "chatx/lib/javascript/mxy/chatx/GemxConfig.js").read_text(encoding="utf-8"),
            )

    def test_flow_bump_check_highest_semver(self) -> None:
        """Verify --check detects intra-project lag while allowing independent projects."""
        bump_cli = PROJECT_ROOT / "bin" / "bump_version.py"
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            (root / "tasks/lib/python/mxy/tasks").mkdir(parents=True, exist_ok=True)
            (root / "chatx/lib/javascript/mxy/chatx").mkdir(parents=True, exist_ok=True)
            (root / "chatx/data").mkdir(parents=True, exist_ok=True)

            (root / "tasks/lib/python/mxy/tasks/HodoBridgeHandler.py").write_text(
                'class HodoBridgeHandler:\n    BRIDGE_VERSION = "1.13.31"\n',
                encoding="utf-8",
            )
            (root / "tasks/project.json").write_text(
                json.dumps({"version": "1.13.31"}) + "\n", encoding="utf-8"
            )
            (root / "chatx/lib/javascript/mxy/chatx/GemxConfig.js").write_text(
                'export class GemxConfig {\n  static FALLBACK_VERSION = "1.13.20";\n}\n',
                encoding="utf-8",
            )
            for j_rel in ("chatx/manifest.json", "chatx/data/gemx_defaults.json", "chatx/project.json"):
                (root / j_rel).write_text(json.dumps({"version": "1.13.20"}) + "\n", encoding="utf-8")
            (root / "chatx/package.json").write_text(
                json.dumps({"version": "1.13.19"}) + "\n",
                encoding="utf-8",
            )

            lag_res = subprocess.run(
                [sys.executable, str(bump_cli), "--projects-root", str(root), "--check"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(lag_res.returncode, 1)
            self.assertIn("chatx/package.json=1.13.19", lag_res.stderr)

            (root / "chatx/package.json").write_text(
                json.dumps({"version": "1.13.20"}) + "\n",
                encoding="utf-8",
            )
            ok_indep = subprocess.run(
                [sys.executable, str(bump_cli), "--projects-root", str(root), "--check"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(ok_indep.returncode, 0, msg=ok_indep.stderr)

        live_res = subprocess.run(
            [sys.executable, str(bump_cli), "--projects-root", str(PROJECTS_ROOT), "--check"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(live_res.returncode, 0, msg=live_res.stderr)

    def test_flow_bump_version_optional_mv3(self) -> None:
        """Verify bump_version.py updates present optional MV3 manifests and skips absent ones."""
        bump_cli = PROJECT_ROOT / "bin" / "bump_version.py"
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            (root / "tasks/lib/python/mxy/tasks").mkdir(parents=True, exist_ok=True)
            (root / "chatx/lib/javascript/mxy/chatx").mkdir(parents=True, exist_ok=True)
            (root / "chatx/data").mkdir(parents=True, exist_ok=True)
            (root / "compactorx").mkdir(parents=True, exist_ok=True)

            (root / "tasks/lib/python/mxy/tasks/HodoBridgeHandler.py").write_text(
                'class HodoBridgeHandler:\n    BRIDGE_VERSION = "1.13.38"\n',
                encoding="utf-8",
            )
            (root / "chatx/lib/javascript/mxy/chatx/GemxConfig.js").write_text(
                'export class GemxConfig {\n  static FALLBACK_VERSION = "1.13.38";\n}\n',
                encoding="utf-8",
            )
            for j_rel in (
                "chatx/manifest.json",
                "chatx/package.json",
                "chatx/data/gemx_defaults.json",
                "compactorx/manifest.json",
            ):
                (root / j_rel).write_text(json.dumps({"version": "1.13.38"}) + "\n", encoding="utf-8")

            res_bump = subprocess.run(
                [sys.executable, str(bump_cli), "--projects-root", str(root), "1.13.39"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res_bump.returncode, 0, msg=res_bump.stderr)
            comp_ver = json.loads((root / "compactorx/manifest.json").read_text(encoding="utf-8"))["version"]
            self.assertEqual(comp_ver, "1.13.39")
            self.assertFalse((root / "audio/manifest.json").exists())

            res_chk = subprocess.run(
                [sys.executable, str(bump_cli), "--projects-root", str(root), "--check", "--all-mv3", "1.13.39"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res_chk.returncode, 0, msg=res_chk.stderr)

    def test_flow_bump_project_flag(self) -> None:
        """Verify --project SLUG and --bump patch|minor isolate todo and gemx."""
        bump_cli = PROJECT_ROOT / "bin" / "bump_version.py"
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            (root / "tasks/lib/python/mxy/tasks").mkdir(parents=True, exist_ok=True)
            (root / "chatx/lib/javascript/mxy/chatx").mkdir(parents=True, exist_ok=True)
            (root / "chatx/data").mkdir(parents=True, exist_ok=True)

            (root / "tasks/lib/python/mxy/tasks/HodoBridgeHandler.py").write_text(
                'class HodoBridgeHandler:\n    BRIDGE_VERSION = "1.13.49"\n',
                encoding="utf-8",
            )
            (root / "tasks/project.json").write_text(
                json.dumps({"name": "todo", "version": "1.13.49"}) + "\n", encoding="utf-8"
            )
            (root / "chatx/lib/javascript/mxy/chatx/GemxConfig.js").write_text(
                'export class GemxConfig {\n  static FALLBACK_VERSION = "1.13.49";\n}\n',
                encoding="utf-8",
            )
            for j_rel in ("chatx/project.json", "chatx/manifest.json", "chatx/package.json", "chatx/data/gemx_defaults.json"):
                (root / j_rel).write_text(json.dumps({"version": "1.13.49"}) + "\n", encoding="utf-8")

            res_todo = subprocess.run(
                [sys.executable, str(bump_cli), "--projects-root", str(root), "--project", "tasks", "--bump", "patch"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res_todo.returncode, 0, msg=res_todo.stderr)

            res_gemx = subprocess.run(
                [sys.executable, str(bump_cli), "--projects-root", str(root), "--project", "chatx", "--bump", "minor"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res_gemx.returncode, 0, msg=res_gemx.stderr)

            snap = RuntimeVersionInspector(root).inspect_versions("1.13.50")
            self.assertEqual(snap["disk_todo_version"], "1.13.50")
            self.assertEqual(snap["disk_bridge_version"], "1.13.50")
            self.assertEqual(snap["disk_gemx_version"], "1.14.0")

            res_chk = subprocess.run(
                [sys.executable, str(bump_cli), "--projects-root", str(root), "--check"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res_chk.returncode, 0, msg=res_chk.stderr)


if __name__ == "__main__":
    unittest.main()
