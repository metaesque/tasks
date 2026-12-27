"""Offline unit tests for tasks/bin/mxy_git.py and tasks/bin/chatx_git.py."""

from __future__ import annotations

import importlib.util
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

ANCHOR_ROOT = Path(__file__).resolve().parents[5]
for _rel in ("tasks/lib/python", "core/lib/python"):
    _p = str(ANCHOR_ROOT / _rel)
    if _p not in sys.path:
        sys.path.insert(0, _p)

from mxy.tasks.FileAttributionLedger import FileAttributionLedger  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


def _loadCliModule(name: str, rel_path: str) -> Any:
    """Load a tasks/bin CLI script by workspace-relative path."""
    target = ANCHOR_ROOT / rel_path
    spec = importlib.util.spec_from_file_location(name, target)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestMxyGitCli(unittest.TestCase):
    """Verify mxy_git.py and chatx_git.py CLI flows offline."""

    def setUp(self) -> None:
        if shutil.which("git") is None:
            self.skipTest("git binary unavailable")
        self.wmc_git = _loadCliModule("test_wmc_git_mod", "tasks/bin/mxy_git.py")
        self.chelax_git = _loadCliModule("test_chelax_git_mod", "tasks/bin/chatx_git.py")
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve() / "ws"
        self.bare = Path(self.tmp.name).resolve() / "origin.git"
        self.root.mkdir(parents=True, exist_ok=True)
        for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
            (self.root / "tasks" / sub).mkdir(parents=True, exist_ok=True)
        (self.root / "config").mkdir(parents=True, exist_ok=True)
        (self.root / ".gitignore").write_text(
            ".env\n*.bak\ntasks/data/.vcs_sealer.lock\ntasks/data/vcs_seals.json\n"
            "tasks/data/file_attributions.json\ntasks/data/sprints/\n",
            encoding="utf-8",
        )
        self.git_env = {
            "PATH": "/usr/bin:/bin:/opt/homebrew/bin:/usr/local/bin",
            "HOME": str(self.root),
            "GIT_AUTHOR_NAME": "CLI Tester",
            "GIT_AUTHOR_EMAIL": "cli@localhost",
            "GIT_COMMITTER_NAME": "CLI Tester",
            "GIT_COMMITTER_EMAIL": "cli@localhost",
        }
        subprocess.run(["git", "-C", str(self.root), "init", "-b", "main"], env=self.git_env, check=True, capture_output=True)
        (self.root / "tasks" / "lib" / "Init.py").write_text("INIT = 1\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.root), "add", ".gitignore", "tasks/lib/Init.py"], env=self.git_env, check=True, capture_output=True)
        subprocess.run(["git", "-C", str(self.root), "commit", "-m", "init"], env=self.git_env, check=True, capture_output=True)
        subprocess.run(["git", "init", "--bare", str(self.bare)], env=self.git_env, check=True, capture_output=True)
        subprocess.run(["git", "-C", str(self.root), "remote", "add", "origin", str(self.bare)], env=self.git_env, check=True, capture_output=True)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_build_parser(self) -> None:
        """Verify parser prog names and subcommand wiring on both CLIs."""
        self.assertEqual(self.wmc_git.build_parser().prog, "mxy_git.py")
        self.assertEqual(self.chelax_git.build_parser().prog, "chatx_git.py")

    def test_main_status(self) -> None:
        """Verify status subcommand returns JSON and text repository metadata."""
        out_json, err = io.StringIO(), io.StringIO()
        rc = self.wmc_git.main(
            ["--projects-root", str(self.root), "status", "--json"],
            stdout=out_json,
            stderr=err,
        )
        self.assertEqual(rc, 0, err.getvalue())
        payload = json.loads(out_json.getvalue())
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["active_branch"], "main")
        self.assertEqual(payload["provider"], "github")

    def test_main_nested(self) -> None:
        """Render multi-worktree counts in JSON and text status output."""
        gem_dir = self.root / "chatx"
        for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
            (gem_dir / sub).mkdir(parents=True, exist_ok=True)
        subprocess.run(
            ["git", "-C", str(gem_dir), "init", "-b", "main"],
            env=self.git_env, check=True, capture_output=True,
        )
        (gem_dir / "lib" / "Mod.js").write_text("export const M = 1;\n", encoding="utf-8")
        subprocess.run(
            ["git", "-C", str(gem_dir), "add", "lib/Mod.js"],
            env=self.git_env, check=True, capture_output=True,
        )
        subprocess.run(
            ["git", "-C", str(gem_dir), "commit", "-m", "init"],
            env=self.git_env, check=True, capture_output=True,
        )
        (gem_dir / "lib" / "Mod.js").write_text("export const M = 2;\n", encoding="utf-8")

        out_json, out_txt, err = io.StringIO(), io.StringIO(), io.StringIO()
        self.assertEqual(
            self.wmc_git.main(["--projects-root", str(self.root), "status", "--json"], stdout=out_json, stderr=err),
            0,
        )
        payload = json.loads(out_json.getvalue())
        self.assertEqual(payload["worktree_count"], 2)
        self.assertEqual(payload["dirty_worktrees"], ["chatx"])

        self.assertEqual(
            self.wmc_git.main(["--projects-root", str(self.root), "status"], stdout=out_txt, stderr=err),
            0,
        )
        self.assertTrue("worktrees=2 total_dirty=1 dirty_repos=chatx" in out_txt.getvalue())

    def test_main_gitignore(self) -> None:
        """Verify live root .gitignore ignores sealer lock and seals store."""
        from mxy.tasks.GitignoreHygieneVerifier import GitignoreHygieneVerifier

        verifier = GitignoreHygieneVerifier(ANCHOR_ROOT)
        ignored = verifier.check_ignored_paths(
            ["tasks/data/.vcs_sealer.lock", "tasks/data/vcs_seals.json"]
        )
        self.assertIn("tasks/data/.vcs_sealer.lock", ignored)
        self.assertIn("tasks/data/vcs_seals.json", ignored)

    def test_flow_seal_log_push(self) -> None:
        """Verify dry-run seal, real seal, log, confirm gate, and offline push."""
        paths = WorkspacePaths(projects_root=self.root, domain_project="tasks")
        paths.ensure_dirs()
        mod_p = self.root / "tasks" / "lib" / "Feature.py"
        mod_p.write_text("FEATURE = 7\n", encoding="utf-8")
        FileAttributionLedger(paths).record_writes(
            ["tasks/lib/Feature.py"], sprint_id="SP-CLI", batch_id="B1"
        )

        out_dry, err = io.StringIO(), io.StringIO()
        rc_dry = self.wmc_git.main(
            ["--projects-root", str(self.root), "seal", "SP-CLI", "--dry-run", "--json"],
            stdout=out_dry,
            stderr=err,
        )
        self.assertEqual(rc_dry, 0, err.getvalue())
        self.assertTrue(json.loads(out_dry.getvalue())["dry_run"])

        out_seal = io.StringIO()
        rc_seal = self.chelax_git.main(
            ["--projects-root", str(self.root), "seal", "SP-CLI", "--json"],
            stdout=out_seal,
            stderr=err,
        )
        self.assertEqual(rc_seal, 0, err.getvalue())
        seal_data = json.loads(out_seal.getvalue())
        self.assertEqual(seal_data["branch"], "sprint/SP-CLI")

        out_log = io.StringIO()
        rc_log = self.wmc_git.main(
            ["--projects-root", str(self.root), "log", "-n", "5", "--json"],
            stdout=out_log,
            stderr=err,
        )
        self.assertEqual(rc_log, 0)
        seals = json.loads(out_log.getvalue())["seals"]
        self.assertEqual(len(seals), 1)
        self.assertEqual(seals[0]["sprint_id"], "SP-CLI")

        out_gate = io.StringIO()
        rc_gate = self.wmc_git.main(
            ["--projects-root", str(self.root), "push", "SP-CLI", "--json"],
            stdout=out_gate,
            stderr=err,
        )
        self.assertEqual(rc_gate, 2)
        self.assertTrue(json.loads(out_gate.getvalue())["gated"])

        out_push = io.StringIO()
        rc_push = self.chelax_git.main(
            ["--projects-root", str(self.root), "push", "SP-CLI", "--confirm", "--json"],
            stdout=out_push,
            stderr=err,
        )
        self.assertEqual(rc_push, 0, err.getvalue())
        self.assertTrue(json.loads(out_push.getvalue())["ok"])


if __name__ == "__main__":
    unittest.main()
