"""Offline unit tests for mxy.tasks.SprintGitSealer inside temporary git repos."""

from __future__ import annotations

import shutil
import subprocess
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
from mxy.tasks.SprintGitSealer import SprintGitSealer  # noqa: E402
from mxy.tasks.SprintStateLedger import SprintStateLedger  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class TestSprintGitSealer(unittest.TestCase):
    """Verify 4-sprint isolation, deletions, OPSEC blocks, and offline push."""

    def setUp(self) -> None:
        if shutil.which("git") is None:
            self.skipTest("git binary unavailable")
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve() / "ws"
        self.remote_bare = Path(self.tmp.name).resolve() / "origin.git"
        self.root.mkdir(parents=True, exist_ok=True)
        for proj in ("tasks", "chatx"):
            for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                (self.root / proj / sub).mkdir(parents=True, exist_ok=True)
        (self.root / "config").mkdir(parents=True, exist_ok=True)
        (self.root / ".gitignore").write_text(
            ".env\n*.bak\ntasks/data/.vcs_sealer.lock\ntasks/data/vcs_seals.json\n"
            "tasks/data/file_attributions.json\ntasks/data/sprints/\ntasks/data/active_sprint.json\n",
            encoding="utf-8",
        )
        self.git_env = {
            "PATH": "/usr/bin:/bin:/opt/homebrew/bin:/usr/local/bin",
            "HOME": str(self.root),
            "GIT_AUTHOR_NAME": "Test User",
            "GIT_AUTHOR_EMAIL": "test@localhost",
            "GIT_COMMITTER_NAME": "Test User",
            "GIT_COMMITTER_EMAIL": "test@localhost",
        }
        self._git(["init", "-b", "main"])
        (self.root / "tasks" / "lib" / "Base.py").write_text("BASE = 1\n", encoding="utf-8")
        (self.root / "tasks" / "lib" / "Old.py").write_text("OLD = 1\n", encoding="utf-8")
        self._git(["add", ".gitignore", "tasks/lib/Base.py", "tasks/lib/Old.py"])
        self._git(["commit", "-m", "initial commit"])
        subprocess.run(
            ["git", "init", "--bare", str(self.remote_bare)],
            env=self.git_env,
            check=True,
            capture_output=True,
        )
        self._git(["remote", "add", "origin", str(self.remote_bare)])
        self.paths = WorkspacePaths(projects_root=self.root, domain_project="tasks")
        self.paths.ensure_dirs()
        self.sealer = SprintGitSealer(
            self.paths, clock_fn=lambda: "2026-12-18T17:15:00Z"
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _git(self, args: list[str]) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", "-C", str(self.root), *args],
            env=self.git_env,
            check=True,
            capture_output=True,
            text=True,
        )

    def test_sealSprint_isolation(self) -> None:
        """Seal only target sprint paths while 3 sibling sprints leave dirty files."""
        attr = FileAttributionLedger(self.paths)
        s_led = SprintStateLedger(self.paths)
        s_led.register_or_update_sprint({
            "sprint_id": "SP-A",
            "title": "Target Sprint A",
            "target_projects": ["tasks"],
            "batches": [{
                "id": "B1",
                "title": "Add A and delete Old",
                "expected_files": ["tasks/lib/A.py", "tasks/lib/Base.py", "tasks/lib/Old.py"],
            }],
        })
        (self.root / "tasks" / "lib" / "A.py").write_text("A = 10\n", encoding="utf-8")
        (self.root / "tasks" / "lib" / "Base.py").write_text("BASE = 2\n", encoding="utf-8")
        (self.root / "tasks" / "lib" / "Old.py").unlink()
        attr.record_writes(["tasks/lib/A.py", "tasks/lib/Base.py"], sprint_id="SP-A", batch_id="B1")

        for sib in ("B", "C", "D"):
            sib_p = self.root / "chatx" / "lib" / f"Dirty{sib}.js"
            sib_p.write_text(f"export const {sib} = 1;\n", encoding="utf-8")
            attr.record_writes([f"chatx/lib/Dirty{sib}.js"], sprint_id=f"SP-{sib}", batch_id="B1")

        user_staged = self.root / "tasks" / "lib" / "UserStaged.py"
        user_staged.write_text("USER = 1\n", encoding="utf-8")
        self._git(["add", "tasks/lib/UserStaged.py"])
        live_idx_before = (self.root / ".git" / "index").read_bytes()

        res = self.sealer.sealSprint("SP-A", ff_main=True)
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["branch"], "sprint/SP-A")
        self.assertEqual(res["staged_paths"], ["tasks/lib/A.py", "tasks/lib/Base.py"])
        self.assertEqual(res["deleted_paths"], ["tasks/lib/Old.py"])
        self.assertFalse(res["ff_main_applied"])
        self.assertEqual(res["ff_main_reason"], "dirty_worktree")
        self.assertEqual((self.root / ".git" / "index").read_bytes(), live_idx_before)

        tree_files = self._git(["ls-tree", "-r", "--name-only", "sprint/SP-A"]).stdout.splitlines()
        self.assertIn("tasks/lib/A.py", tree_files)
        self.assertNotIn("tasks/lib/Old.py", tree_files)
        self.assertNotIn("tasks/lib/UserStaged.py", tree_files)
        self.assertNotIn("chatx/lib/DirtyB.js", tree_files)
        self.assertEqual(self._git(["show", "sprint/SP-A:tasks/lib/Base.py"]).stdout, "BASE = 2\n")

        loaded = s_led.load_ledger("SP-A")
        assert loaded is not None
        self.assertEqual(loaded["vcs_seal"]["commit_sha12"], res["commit_sha12"])

    def test_sealSprint_opsec(self) -> None:
        """Block sealing when an attributed file contains a secret token."""
        attr = FileAttributionLedger(self.paths)
        leak_p = self.root / "tasks" / "lib" / "Leak.py"
        leak_p.write_text("KEY = 'ghp_" + "Z" * 30 + "'\n", encoding="utf-8")
        attr.record_writes(["tasks/lib/Leak.py"], sprint_id="SP-LEAK")

        res = self.sealer.sealSprint("SP-LEAK")
        self.assertFalse(res["ok"])
        self.assertFalse(res["opsec_ok"])
        self.assertTrue(any(v["code"] == "OPSEC_GITHUB_TOKEN" for v in res["violations"]))

    def test_sealSprint_cleanff(self) -> None:
        """Fast-forward main only when worktree is clean and ff_main is True."""
        attr = FileAttributionLedger(self.paths)
        clean_p = self.root / "tasks" / "lib" / "Clean.py"
        clean_p.write_text("OK = True\n", encoding="utf-8")
        attr.record_writes(["tasks/lib/Clean.py"], sprint_id="SP-FF")

        self._git(["add", "tasks/lib/Clean.py"])
        self._git(["reset"])
        # Seal while Clean.py is untracked: status is dirty so ff_main defers cleanly
        res_dirty = self.sealer.sealSprint("SP-FF", ff_main=True)
        self.assertTrue(res_dirty["ok"], res_dirty)
        self.assertFalse(res_dirty["ff_main_applied"])

        # Remove untracked file so worktree is clean and verify ff_main succeeds
        clean_p.unlink()
        ff_ok, reason = self.sealer._tryFastForwardMain("main", res_dirty["commit_sha"])
        self.assertTrue(ff_ok, reason)
        self.assertEqual(self._git(["rev-parse", "main"]).stdout.strip(), res_dirty["commit_sha"])

    def test_pushSprint_bare(self) -> None:
        """Verify confirm gate and offline push to local bare remote."""
        attr = FileAttributionLedger(self.paths)
        mod_p = self.root / "tasks" / "lib" / "PushMe.py"
        mod_p.write_text("PUSH = 1\n", encoding="utf-8")
        attr.record_writes(["tasks/lib/PushMe.py"], sprint_id="SP-PUSH")

        seal = self.sealer.sealSprint("SP-PUSH")
        self.assertTrue(seal["ok"], seal)

        gated = self.sealer.pushSprint("SP-PUSH", confirm=False)
        self.assertFalse(gated["ok"])
        self.assertTrue(gated["gated"])

        pushed = self.sealer.pushSprint("SP-PUSH", confirm=True)
        self.assertTrue(pushed["ok"], pushed)
        self.assertEqual(pushed["remote"], "origin")
        self.assertEqual(pushed["pushed_at"], "2026-12-18T17:15:00Z")

        remote_sha = subprocess.run(
            ["git", "--git-dir", str(self.remote_bare), "rev-parse", "refs/heads/sprint/SP-PUSH"],
            env=self.git_env,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        self.assertEqual(remote_sha, seal["commit_sha"])

    def test_sealSprint_nestedGit(self) -> None:
        """Seal and push a sprint inside a nested project .git repository."""
        gem_dir = self.root / "chatx"
        gem_remote = Path(self.tmp.name).resolve() / "gemx_origin.git"
        subprocess.run(
            ["git", "-C", str(gem_dir), "init", "-b", "main"], env=self.git_env, check=True,
            capture_output=True
        )
        (gem_dir / ".gitignore").write_text(
            ".env\n*.bak\ndata/local\ndata/local/\n", encoding="utf-8"
        )
        (gem_dir / "lib" / "GemBase.js").write_text("export const V = 1;\n", encoding="utf-8")
        (gem_dir / "lib" / "GemOld.js").write_text("export const OLD = 1;\n", encoding="utf-8")
        subprocess.run(
            [ "git", "-C", str(gem_dir), "add", ".gitignore", "lib/GemBase.js", "lib/GemOld.js", ],
            env=self.git_env, check=True, capture_output=True
        )
        subprocess.run(
            ["git", "-C", str(gem_dir), "commit", "-m", "init gemx"],
            env=self.git_env,
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "init", "--bare", str(gem_remote)],
            env=self.git_env,
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "-C", str(gem_dir), "remote", "add", "origin", str(gem_remote)],
            env=self.git_env,
            check=True,
            capture_output=True,
        )

        attr = FileAttributionLedger(self.paths)
        s_led = SprintStateLedger(self.paths)
        s_led.register_or_update_sprint(
            {
                "sprint_id": "SP-GEM",
                "title": "Nested GemX Sprint",
                "target_projects": ["chatx"],
                "batches": [
                    {
                        "id": "B1",
                        "title": "Update GemX",
                        "expected_files": [
                            "chatx/lib/GemBase.js",
                            "chatx/lib/GemNew.js",
                            "chatx/lib/GemOld.js",
                        ],
                    }
                ],
            }
        )
        (gem_dir / "lib" / "GemBase.js").write_text(
            "export const V = 2;\n", encoding="utf-8"
        )
        (gem_dir / "lib" / "GemNew.js").write_text(
            "export const NEW = 1;\n", encoding="utf-8"
        )
        (gem_dir / "lib" / "GemOld.js").unlink()
        attr.record_writes(
            ["chatx/lib/GemBase.js", "chatx/lib/GemNew.js"],
            sprint_id="SP-GEM",
            batch_id="B1",
        )

        res = self.sealer.sealSprint("SP-GEM")
        self.assertTrue(res["ok"], res)
        self.assertEqual(
            res["staged_paths"], ["chatx/lib/GemBase.js", "chatx/lib/GemNew.js"]
        )
        self.assertEqual(res["deleted_paths"], ["chatx/lib/GemOld.js"])
        self.assertEqual(res["worktree_commits"], {"chatx": res["commit_sha"]})

        root_ref = subprocess.run(
            ["git", "-C", str(self.root), "rev-parse", "--verify", "--quiet", "refs/heads/sprint/SP-GEM"],
            env=self.git_env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(root_ref.returncode, 0)

        gem_tree = subprocess.run(
            ["git", "-C", str(gem_dir), "ls-tree", "-r", "--name-only", "sprint/SP-GEM"],
            env=self.git_env,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.splitlines()
        self.assertIn("lib/GemNew.js", gem_tree)
        self.assertNotIn("lib/GemOld.js", gem_tree)

        pushed = self.sealer.pushSprint("SP-GEM", confirm=True)
        self.assertTrue(pushed["ok"], pushed)
        remote_sha = subprocess.run(
            ["git", "--git-dir", str(gem_remote), "rev-parse", "refs/heads/sprint/SP-GEM"],
            env=self.git_env,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        self.assertEqual(remote_sha, res["commit_sha"])

    def test_getStatus(self) -> None:
        """Verify status reports repo branch, provider, and latest seal."""
        st = self.sealer.getStatus()
        self.assertTrue(st["ok"])
        self.assertEqual(st["active_branch"], "main")
        self.assertEqual(st["provider"], "github")
        self.assertEqual(st["remote"], "origin")
        self.assertTrue(st["auto_seal_on_complete"])
        self.assertTrue(st["auto_ff_main"])
        self.assertFalse(st["auto_push_on_complete"])
        self.assertEqual(st["total_seals"], 0)

    def test_sealSprint_author(self) -> None:
        """Preserve distinct repo-local git user.name and user.email per worktree."""
        gem_dir = self.root / "chatx"
        subprocess.run(
            ["git", "-C", str(gem_dir), "init", "-b", "main"],
            env=self.git_env, check=True, capture_output=True,
        )
        (gem_dir / ".gitignore").write_text(".env\ndata/local\n", encoding="utf-8")
        subprocess.run(
            ["git", "-C", str(gem_dir), "add", ".gitignore"],
            env=self.git_env, check=True, capture_output=True,
        )
        subprocess.run(
            ["git", "-C", str(gem_dir), "commit", "-m", "init nested"],
            env=self.git_env, check=True, capture_output=True,
        )
        self._git(["config", "--local", "user.name", "Public Owner"])
        self._git(["config", "--local", "user.email", "pub@example.com"])
        subprocess.run(
            ["git", "-C", str(gem_dir), "config", "--local", "user.name", "Private Owner"],
            env=self.git_env, check=True, capture_output=True,
        )
        subprocess.run(
            ["git", "-C", str(gem_dir), "config", "--local", "user.email", "priv@example.org"],
            env=self.git_env, check=True, capture_output=True,
        )

        (self.root / "tasks" / "lib" / "Pub.py").write_text("PUB = 1\n", encoding="utf-8")
        (gem_dir / "lib" / "Priv.js").write_text("export const P = 1;\n", encoding="utf-8")
        FileAttributionLedger(self.paths).record_writes(
            ["tasks/lib/Pub.py", "chatx/lib/Priv.js"], sprint_id="SP-AUTH"
        )
        res = self.sealer.sealSprint("SP-AUTH")
        self.assertTrue(res["ok"], res)

        root_au = self._git(["log", "-1", "--format=%an|%ae", "sprint/SP-AUTH"]).stdout.strip()
        gem_au = subprocess.run(
            ["git", "-C", str(gem_dir), "log", "-1", "--format=%an|%ae", "sprint/SP-AUTH"],
            env=self.git_env, check=True, capture_output=True, text=True,
        ).stdout.strip()
        self.assertEqual(root_au, "Public Owner|pub@example.com")
        self.assertEqual(gem_au, "Private Owner|priv@example.org")

    def test_getStatus_nested(self) -> None:
        """Aggregate dirty worktree counts across root and nested git repos."""
        gem_dir = self.root / "chatx"
        subprocess.run(
            ["git", "-C", str(gem_dir), "init", "-b", "main"],
            env=self.git_env, check=True, capture_output=True,
        )
        (gem_dir / "lib" / "Init.js").write_text("export const I = 1;\n", encoding="utf-8")
        subprocess.run(
            ["git", "-C", str(gem_dir), "add", "lib/Init.js"],
            env=self.git_env, check=True, capture_output=True,
        )
        subprocess.run(
            ["git", "-C", str(gem_dir), "commit", "-m", "init"],
            env=self.git_env, check=True, capture_output=True,
        )
        (gem_dir / "lib" / "Dirty.js").write_text("export const D = 2;\n", encoding="utf-8")

        st = self.sealer.getStatus()
        self.assertEqual(st["dirty_count"], 0)
        self.assertEqual(st["worktree_count"], 2)
        self.assertEqual(st["total_dirty_count"], 1)
        self.assertEqual(st["dirty_worktrees"], ["chatx"])


if __name__ == "__main__":
    unittest.main()
