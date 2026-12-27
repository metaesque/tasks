"""Unit tests for zero-CWD mxy_release.py CLI and bump_version.py parity."""

import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import ModuleType
from typing import Sequence

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB = PROJECTS_ROOT / "core" / "lib" / "python"
for _p in (LIB_PYTHON, COMMON_LIB):
    if _p.is_dir() and str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from mxy import tasks  # noqa: E402

RELEASE_CLI_PATH = PROJECT_ROOT / "bin" / "mxy_release.py"
BUMP_CLI_PATH = PROJECT_ROOT / "bin" / "bump_version.py"


def _load_script(mod_name: str, path: Path) -> ModuleType:
    """Load a CLI script module directly from its file path."""
    spec = importlib.util.spec_from_file_location(mod_name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestMxyReleaseCli(unittest.TestCase):
    """Verify wmc_release subcommands, --confirm tag gate, and lockstep parity."""

    @classmethod
    def setUpClass(cls) -> None:
        """Load mxy_release.py and bump_version.py once for test methods."""
        cls.release_cli = _load_script("wmc_release_cli_mod", RELEASE_CLI_PATH)
        cls.bump_cli = _load_script("wmc_bump_version_mod", BUMP_CLI_PATH)

    def _scaffold_workspace(self, root: Path) -> None:
        """Create synthetic common, todo, gemx, and alpha formal projects."""
        for proj in ("core", "tasks", "chatx", "alpha"):
            for sub in ("bin", "data", "docs", "lib", "tests"):
                (root / proj / sub).mkdir(parents=True, exist_ok=True)
            (root / proj / "docs" / "AGENTS.md").write_text(
                f"# {proj} directives\n", encoding="utf-8"
            )
        bridge_p = root / "tasks/lib/python/mxy/tasks/HodoBridgeHandler.py"
        bridge_p.parent.mkdir(parents=True, exist_ok=True)
        bridge_p.write_text(
            'class HodoBridgeHandler:\n    BRIDGE_VERSION = "1.13.26"\n',
            encoding="utf-8",
        )
        gemx_p = root / "chatx/lib/javascript/mxy/chatx/GemxConfig.js"
        gemx_p.parent.mkdir(parents=True, exist_ok=True)
        gemx_p.write_text(
            "export class GemxConfig {\n"
            '  static FALLBACK_VERSION = "1.13.26";\n'
            '  static _OLD = (GemxConfig.FALLBACK_VERSION = "1.13.0");\n'
            "  static syncVersion1132() {\n"
            '    GemxConfig.FALLBACK_VERSION = "1.13.26";\n'
            "  }\n"
            "}\n",
            encoding="utf-8",
        )
        for rel in (
            "chatx/manifest.json",
            "chatx/package.json",
            "chatx/data/gemx_defaults.json",
        ):
            fp = root / rel
            fp.parent.mkdir(parents=True, exist_ok=True)
            fp.write_text(
                json.dumps({"name": rel, "version": "1.13.26"}, indent=2) + "\n",
                encoding="utf-8",
            )

    def _git(self, root: Path, args: Sequence[str]) -> None:
        """Execute git command inside temporary root directory."""
        proc = subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=f"{args}: {proc.stderr}")

    def test_init_check_bump_and_preflight_stage(self) -> None:
        """Verify zero-CWD init, check, bump, and preflight --stage receipts."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self._scaffold_workspace(root)
            prev_cwd = Path.cwd()
            os.chdir(root / "core" / "data")
            try:
                out_init = io.StringIO()
                rc_init = self.release_cli.main(
                    ["--projects-root", str(root), "init", "alpha", "--version", "0.3.0"],
                    stdout=out_init,
                )
                self.assertEqual(rc_init, 0)
                self.assertIn("alpha/project.json", out_init.getvalue())

                out_chk = io.StringIO()
                rc_chk = self.release_cli.main(
                    ["--projects-root", str(root), "check", "alpha", "--version", "0.3.0"],
                    stdout=out_chk,
                )
                self.assertEqual(rc_chk, 0)
                self.assertIn("alpha/project.json", out_chk.getvalue())

                err_chk = io.StringIO()
                rc_bad = self.release_cli.main(
                    ["--projects-root", str(root), "check", "alpha", "--version", "0.4.0"],
                    stderr=err_chk,
                )
                self.assertEqual(rc_bad, 1)
                self.assertIn("[FAIL]", err_chk.getvalue())

                out_bump = io.StringIO()
                rc_bump = self.release_cli.main(
                    ["--projects-root", str(root), "bump", "alpha", "0.3.1"],
                    stdout=out_bump,
                )
                self.assertEqual(rc_bump, 0)
                self.assertIn("alpha/project.json", out_bump.getvalue())

                out_pre = io.StringIO()
                rc_pre = self.release_cli.main(
                    ["--projects-root", str(root), "preflight", "alpha", "--stage"],
                    stdout=out_pre,
                )
                self.assertEqual(rc_pre, 0)
                self.assertIn(
                    "[STAGED] tasks/data/.packs/version_preflight_alpha.md",
                    out_pre.getvalue(),
                )
                self.assertNotIn(chr(96), out_pre.getvalue())
            finally:
                os.chdir(prev_cwd)

    def test_tag_human_gate_and_annotated_git_tag(self) -> None:
        """Verify tag subcommand refuses without --confirm and cuts tag with it."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self._scaffold_workspace(root)
            self._git(root, ["init"])
            self._git(root, ["config", "user.email", "dev@example.com"])
            self._git(root, ["config", "user.name", "WMC Test"])

            self.release_cli.main(
                ["--projects-root", str(root), "init", "alpha", "--version", "1.0.0"],
                stdout=io.StringIO(),
            )
            self._git(root, ["add", "."])
            self._git(root, ["commit", "-m", "chore(alpha): v1.0.0"])

            err_gate = io.StringIO()
            rc_gate = self.release_cli.main(
                ["--projects-root", str(root), "tag", "alpha"],
                stderr=err_gate,
            )
            self.assertEqual(rc_gate, 2)
            self.assertIn("[GATED]", err_gate.getvalue())

            out_tag = io.StringIO()
            rc_tag = self.release_cli.main(
                [
                    "--projects-root",
                    str(root),
                    "tag",
                    "alpha",
                    "-m",
                    "Cut alpha v1.0.0",
                    "--confirm",
                ],
                stdout=out_tag,
            )
            self.assertEqual(rc_tag, 0)
            self.assertIn("alpha-v1.0.0", out_tag.getvalue())
            self.assertIn("alpha/project.json", out_tag.getvalue())

    def test_bump_version_manifest_lockstep_parity(self) -> None:
        """Verify bump_version.py enforces independent intra-project SemVer parity."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self._scaffold_workspace(root)

            base_vers = self.bump_cli.read_versions(root)
            self.assertEqual(len(base_vers), 5)

            for proj in ("tasks", "chatx"):
                (root / proj / "project.json").write_text(
                    json.dumps({"name": proj, "version": "1.13.26"}, indent=2) + "\n",
                    encoding="utf-8",
                )

            todo_touched = self.bump_cli.apply_version_bump(
                root, projects=["tasks"], bump_part="patch"
            )
            self.assertEqual(
                todo_touched,
                ["tasks/project.json", "tasks/lib/python/mxy/tasks/HodoBridgeHandler.py"],
            )

            out_chk = io.StringIO()
            with redirect_stdout(out_chk):
                rc_chk = self.bump_cli.main(["--projects-root", str(root), "--check"])
            self.assertEqual(rc_chk, 0)
            self.assertIn("tasks=1.13.27", out_chk.getvalue())
            self.assertIn("chatx=1.13.26", out_chk.getvalue())

            (root / "chatx" / "project.json").write_text(
                json.dumps({"name": "gemx", "version": "1.13.25"}) + "\n",
                encoding="utf-8",
            )
            err_chk = io.StringIO()
            with redirect_stderr(err_chk):
                rc_drift = self.bump_cli.main(
                    ["--projects-root", str(root), "--project", "chatx", "1.13.26", "--check"]
                )
            self.assertEqual(rc_drift, 1)
            self.assertIn("chatx/project.json=1.13.25", err_chk.getvalue())

    def test_orw_style_compliance(self) -> None:
        """Verify Batch-6 CLI and test files pass OrwStyleVerifier."""
        verifier = tasks.OrwStyleVerifier(PROJECTS_ROOT)
        for fp in (RELEASE_CLI_PATH, BUMP_CLI_PATH, Path(__file__).resolve()):
            self.assertEqual(verifier.verify_file(fp), [], msg=str(fp))


if __name__ == "__main__":
    unittest.main()
