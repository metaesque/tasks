"""Offline temporary-git unit tests for mxy.tasks.WorkspaceMultiRepoCommitter."""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
for _rel in ("tasks/lib/python", "core/lib/python"):
    _p = str(PROJECTS_ROOT / _rel)
    if _p not in sys.path:
        sys.path.insert(0, _p)

from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.OrwStyleVerifier import OrwStyleVerifier  # noqa: E402
from mxy.tasks.WorkspaceMultiRepoCommitter import WorkspaceMultiRepoCommitter  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class TestWorkspaceMultiRepoCommitter(unittest.TestCase):
    """Verify topological commits, trailers, and fail-closed hygiene gates."""

    def setUp(self) -> None:
        if shutil.which("git") is None:
            self.skipTest("git binary unavailable")
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve() / "ws"
        self.root.mkdir(parents=True, exist_ok=True)
        for proj in ("core", "tasks"):
            for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                (self.root / proj / sub).mkdir(parents=True, exist_ok=True)
        self.git_env = {
            "PATH": "/usr/bin:/bin:/opt/homebrew/bin:/usr/local/bin",
            "HOME": str(self.root),
            "GIT_AUTHOR_NAME": "Test User",
            "GIT_AUTHOR_EMAIL": "test@localhost",
            "GIT_COMMITTER_NAME": "Test User",
            "GIT_COMMITTER_EMAIL": "test@localhost",
        }
        (self.root / ".gitignore").write_text(
            ".env\n*.bak\n/metaxy\n/metaxy/\nconfig/local/\nconfig/work/\ntasks/\n",
            encoding="utf-8",
        )
        (self.root / "core" / "README.md").write_text("# Core\n", encoding="utf-8")
        self._git(self.root, ["init", "-b", "main"])
        self._git(self.root, ["add", ".gitignore", "core/README.md"])
        self._git(self.root, ["commit", "-m", "root initial"])

        self.tasks_dir = self.root / "tasks"
        (self.tasks_dir / ".gitignore").write_text("*.bak\n", encoding="utf-8")
        (self.tasks_dir / "README.md").write_text("# Tasks\n", encoding="utf-8")
        self._git(self.tasks_dir, ["init", "-b", "main"])
        self._git(self.tasks_dir, ["add", ".gitignore", "README.md"])
        self._git(self.tasks_dir, ["commit", "-m", "tasks initial"])

        self.committer = WorkspaceMultiRepoCommitter(
            projects_root=self.root,
            clock_fn=lambda: "2027-01-01T18:00:00Z",
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _git(self, repo: Path, args: list[str]) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", "-C", str(repo), *args],
            env=self.git_env,
            check=True,
            capture_output=True,
            text=True,
        )

    def test_commitAll_topological(self) -> None:
        """Commit root first and dirty sibling second with Change-Id and Core-Commit."""
        (self.root / "core" / "README.md").write_text("# Core v2\n", encoding="utf-8")
        (self.tasks_dir / "README.md").write_text("# Tasks v2\n", encoding="utf-8")

        dry = self.committer.commitAll(message="feat: sync wave", dry_run=True)
        self.assertTrue(dry["ok"], dry)
        self.assertEqual([r["repo"] for r in dry["repos"]], [".", "tasks"])
        self.assertEqual(dry["commits"], [])

        res = self.committer.commitAll(message="feat: sync wave", dry_run=False)
        self.assertTrue(res["ok"], res)
        self.assertEqual([c["repo"] for c in res["commits"]], [".", "tasks"])
        cid = res["change_id"]
        root_sha = res["commits"][0]["commit_sha"]

        root_msg = self._git(self.root, ["log", "-1", "--pretty=%B"]).stdout
        tasks_msg = self._git(self.tasks_dir, ["log", "-1", "--pretty=%B"]).stdout
        self.assertTrue(f"Change-Id: {cid}" in root_msg)
        self.assertFalse("Core-Commit:" in root_msg)
        self.assertTrue(f"Change-Id: {cid}" in tasks_msg)
        self.assertTrue(f"Core-Commit: {root_sha}" in tasks_msg)

    def test_discoverRepos_rootSymlink(self) -> None:
        """Skip root metaxy -> . symlink duplicates and strip root metaxy/ prefix."""
        (self.root / "metaxy").symlink_to(self.root)
        (self.root / "core" / "README.md").write_text("# Core v2\n", encoding="utf-8")

        repos = self.committer.discoverRepos()
        self.assertEqual([r[0] for r in repos], [".", "tasks"])
        only_root = self.committer.discoverRepos(["metaxy"])
        self.assertEqual([r[0] for r in only_root], ["."])

        info = self.committer.inspectRepoDirty(".", self.root, "metaxy/")
        self.assertTrue(info["ok"], info)
        self.assertEqual(info["ws_staged"], ["core/README.md"])
        self.assertFalse(any(p.startswith("metaxy/") for p in info["ws_staged"]))

    def test_commitAll_rootSymlink(self) -> None:
        """Commit root cleanly with zero GITIGNORE_VIOLATION when metaxy -> . exists."""
        (self.root / "metaxy").symlink_to(self.root)
        (self.root / "core" / "README.md").write_text("# Core v3\n", encoding="utf-8")
        (self.tasks_dir / "README.md").write_text("# Tasks v3\n", encoding="utf-8")

        res = self.committer.commitAll(message="feat: root symlink safe")
        self.assertTrue(res["ok"], res)
        self.assertEqual([c["repo"] for c in res["commits"]], [".", "tasks"])
        self.assertEqual(res["commits"][0]["staged_count"], 1)

    def test_commitAll_overlays(self) -> None:
        """Exclude index-tracked and symlinked gitignored config/work and local paths."""
        work_card = self.root / "config" / "work" / "active" / "CARD-1.md"
        work_old = self.root / "config" / "work" / "active" / "OLD.md"
        work_gone = self.root / "config" / "work" / "retired" / "GONE.md"
        work_card.parent.mkdir(parents=True, exist_ok=True)
        work_gone.parent.mkdir(parents=True, exist_ok=True)
        work_card.write_text("# v1\n", encoding="utf-8")
        work_old.write_text("# old\n", encoding="utf-8")
        work_gone.write_text("# gone\n", encoding="utf-8")
        self._git(
            self.root,
            [
                "add",
                "-f",
                "config/work/active/CARD-1.md",
                "config/work/active/OLD.md",
                "config/work/retired/GONE.md",
            ],
        )
        self._git(self.root, ["commit", "-m", "legacy tracked overlay"])

        ext_local = Path(self.tmp.name).resolve() / "ext_local"
        ext_local.mkdir(parents=True, exist_ok=True)
        (ext_local / "secret.md").write_text("local overlay\n", encoding="utf-8")
        (self.root / "config" / "local").symlink_to(ext_local)

        work_card.write_text("# v2 modified in ignored overlay\n", encoding="utf-8")
        work_old.unlink()
        work_gone.unlink()
        work_gone.parent.rmdir()
        (self.root / "core" / "README.md").write_text("# Core v4\n", encoding="utf-8")

        dry = self.committer.commitAll(message="feat: overlay filter", dry_run=True)
        self.assertTrue(dry["ok"], dry)
        self.assertEqual(len(dry["repos"]), 1)
        self.assertEqual(dry["repos"][0]["staged_paths"], ["core/README.md"])
        self.assertEqual(dry["repos"][0]["deleted_paths"], [])

        res = self.committer.commitAll(message="feat: overlay filter", dry_run=False)
        self.assertTrue(res["ok"], res)
        self.assertEqual(len(res["commits"]), 1)
        changed = (
            self._git(self.root, ["show", "--name-only", "--format=", "HEAD"])
            .stdout.strip()
            .splitlines()
        )
        self.assertEqual(changed, ["core/README.md"])

    def test_commitAll_abortBak(self) -> None:
        """Abort fail-closed before any commit when sibling has untracked .bak file."""
        (self.root / "core" / "README.md").write_text("# Core v2\n", encoding="utf-8")
        (self.tasks_dir / ".gitignore").write_text("", encoding="utf-8")
        (self.tasks_dir / "stray.bak").write_text("backup\n", encoding="utf-8")
        root_head = self._git(self.root, ["rev-parse", "HEAD"]).stdout.strip()
        tasks_head = self._git(self.tasks_dir, ["rev-parse", "HEAD"]).stdout.strip()

        res = self.committer.commitAll(message="should abort")
        self.assertFalse(res["ok"])
        self.assertEqual(res["reason"], "hygiene_blocked")
        codes = {v["code"] for v in res["violations"]}
        self.assertIn("STRAY_ARTIFACT", codes)
        self.assertEqual(
            self._git(self.root, ["rev-parse", "HEAD"]).stdout.strip(), root_head
        )
        self.assertEqual(
            self._git(self.tasks_dir, ["rev-parse", "HEAD"]).stdout.strip(),
            tasks_head,
        )

    def test_commitAll_abortLeak(self) -> None:
        """Abort fail-closed on private overlay path or secret leak before committing."""
        (self.root / ".gitignore").write_text("tasks/\n", encoding="utf-8")
        priv = self.root / "config" / "local" / "secret_note.md"
        priv.parent.mkdir(parents=True, exist_ok=True)
        priv.write_text("private\n", encoding="utf-8")
        (self.tasks_dir / "leak.py").write_text(
            "TOK = 'ghp_" + "Z" * 30 + "'\n", encoding="utf-8"
        )
        root_head = self._git(self.root, ["rev-parse", "HEAD"]).stdout.strip()

        res = self.committer.commitAll(message="leak test")
        self.assertFalse(res["ok"])
        codes = {v["code"] for v in res["violations"]}
        self.assertIn("PRIVATE_OVERLAY_LEAK", codes)
        self.assertIn("OPSEC_GITHUB_TOKEN", codes)
        self.assertEqual(
            self._git(self.root, ["rev-parse", "HEAD"]).stdout.strip(), root_head
        )

    def test_formatCommitReport(self) -> None:
        """Format zero-backtick ASCII summary for commits and violations."""
        txt = WorkspaceMultiRepoCommitter.formatCommitReport(
            {
                "ok": True,
                "dry_run": False,
                "change_id": "I" + "a" * 40,
                "commits": [
                    {
                        "repo": ".",
                        "branch": "main",
                        "commit_sha12": "1234567890ab",
                        "staged_count": 2,
                        "deleted_count": 0,
                        "pushed": False,
                    }
                ],
            }
        )
        self.assertFalse("`" in txt)
        self.assertTrue("Multi-repo commit" in txt)
        self.assertTrue("1234567890ab" in txt)

    def test_flow_ooStyleHygiene(self) -> None:
        """Verify WorkspaceMultiRepoCommitter passes OO and OrwStyle verifiers."""
        src = (
            PROJECT_ROOT
            / "lib"
            / "python"
            / "mxy"
            / "tasks"
            / "WorkspaceMultiRepoCommitter.py"
        )
        self.assertEqual(OoGranularityVerifier(PROJECTS_ROOT).verify_file(src), [])
        self.assertEqual(OrwStyleVerifier(PROJECTS_ROOT).verify_file(src), [])


if __name__ == "__main__":
    unittest.main()
