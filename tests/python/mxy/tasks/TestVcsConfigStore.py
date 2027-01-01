"""Unit tests for mxy.tasks.VcsConfigStore."""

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

from mxy.tasks.VcsConfigStore import VcsConfigStore  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class TestVcsConfigStore(unittest.TestCase):
    """Verify VCS config loading, provider resolution, OPSEC, and commits."""

    def _makeWorkspace(self, tmp_dir: str) -> WorkspacePaths:
        root = Path(tmp_dir).resolve()
        for proj in ("tasks", "chatx", "config"):
            (root / proj).mkdir(parents=True, exist_ok=True)
        for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
            (root / "tasks" / sub).mkdir(parents=True, exist_ok=True)
            (root / "chatx" / sub).mkdir(parents=True, exist_ok=True)
        (root / ".gitignore").write_text(".env\n*.bak\ntasks/data/vcs_seals.json\n", encoding="utf-8")
        return WorkspacePaths(projects_root=root, domain_project="tasks")

    def test_loadConfig(self) -> None:
        """Verify defaults load cleanly and disk overrides merge properly."""
        with tempfile.TemporaryDirectory() as td:
            paths = self._makeWorkspace(td)
            store = VcsConfigStore(paths)
            defaults = store.loadConfig()
            self.assertEqual(defaults["default_provider"], "github")
            self.assertTrue(store.isAutoSealEnabled())
            self.assertTrue(store.isAutoFfMainEnabled())
            self.assertFalse(store.isAutoPushEnabled())

            cfg_p = paths.projects_root / "config" / "vcs.json"
            cfg_p.write_text(
                json.dumps(
                    {
                        "auto_seal_on_complete": False,
                        "auto_ff_main": False,
                        "auto_push_on_complete": True,
                        "branch_prefix": "work",
                    }
                ),
                encoding="utf-8",
            )
            self.assertFalse(store.isAutoSealEnabled())
            self.assertFalse(store.isAutoFfMainEnabled())
            self.assertTrue(store.isAutoPushEnabled())
            self.assertEqual(store.formatBranchName("SP-1"), "work/SP-1")

    def test_resolveProvider(self) -> None:
        """Verify github default, local_metaclaw seam, and unknown errors."""
        with tempfile.TemporaryDirectory() as td:
            paths = self._makeWorkspace(td)
            store = VcsConfigStore(paths)
            gh = store.resolveProvider()
            self.assertEqual(gh["name"], "github")
            self.assertEqual(gh["remote"], "origin")
            self.assertTrue(gh["enabled"])

            local_seam = store.resolveProvider("local_metaclaw", remote_override="lan")
            self.assertEqual(local_seam["kind"], "local_metaclaw")
            self.assertEqual(local_seam["remote"], "lan")
            self.assertFalse(local_seam["enabled"])

            with self.assertRaises(ValueError):
                store.resolveProvider("nonexistent")

    def test_formatBranchName(self) -> None:
        """Verify sprint branch prefixing and invalid token rejection."""
        with tempfile.TemporaryDirectory() as td:
            paths = self._makeWorkspace(td)
            store = VcsConfigStore(paths)
            self.assertEqual(store.formatBranchName("CHELAX-GITHUB-1"), "sprint/CHELAX-GITHUB-1")
            with self.assertRaises(ValueError):
                store.formatBranchName("...")

    def test_verifyStagedPaths_clean(self) -> None:
        """Verify clean tracked source files pass OPSEC and gitignore gates."""
        with tempfile.TemporaryDirectory() as td:
            paths = self._makeWorkspace(td)
            mod_p = paths.projects_root / "tasks" / "lib" / "Clean.py"
            mod_p.write_text("VALUE = 42\n", encoding="utf-8")
            store = VcsConfigStore(paths)
            res = store.verifyStagedPaths(["tasks/lib/Clean.py"])
            self.assertTrue(res["ok"], res)
            self.assertEqual(res["violations"], [])

    def test_verifyStagedPaths_opsec(self) -> None:
        """Verify gitignored files, secret tokens, PII, and size caps fail."""
        with tempfile.TemporaryDirectory() as td:
            paths = self._makeWorkspace(td)
            store = VcsConfigStore(paths)
            secret_token = "ghp_" + "A" * 32
            res = store.verifyStagedPaths(
                ["tasks/data/vcs_seals.json", "tasks/lib/Leak.py", "tasks/lib/Key.pem"],
                content_by_rel={
                    "tasks/data/vcs_seals.json": b"{}\n",
                    "tasks/lib/Leak.py": f"TOK = '{secret_token}'\nSSN = '123-45-6789'\n".encode("utf-8"),
                    "tasks/lib/Key.pem": b"x" * (VcsConfigStore.DEFAULT_MAX_STAGED_BYTES + 10),
                },
            )
            self.assertFalse(res["ok"])
            codes = {v["code"] for v in res["violations"]}
            self.assertIn("GITIGNORE_VIOLATION", codes)
            self.assertIn("OPSEC_GITHUB_TOKEN", codes)
            self.assertIn("OPSEC_SSN_OR_SIN", codes)
            self.assertIn("OPSEC_BLOCKED_EXT", codes)
            self.assertIn("OPSEC_MAX_BYTES", codes)

    def test_buildCommitMessage(self) -> None:
        """Verify structured commit message includes scope, batches, and tests."""
        msg = VcsConfigStore.buildCommitMessage(
            "CHELAX-GITHUB-1",
            ledger={
                "title": "Path-Scoped Sprint Sealer",
                "target_projects": ["tasks", "chatx"],
                "batches": [
                    {"id": "B1", "status": "DONE", "title": "VCS config"},
                    {"id": "B2", "status": "DONE", "title": "SprintGitSealer"},
                ],
            },
            staged_paths=["config/vcs.json", "tasks/lib/python/mxy/tasks/VcsConfigStore.py"],
            deleted_paths=["tasks/lib/Old.py"],
            test_receipt={"ok": True, "ran_projects": ["todo", "gemx"]},
        )
        self.assertTrue("sprint(tasks,chatx): CHELAX-GITHUB-1" in msg, msg)
        self.assertTrue("- B1 [DONE]: VCS config" in msg, msg)
        self.assertTrue("Paths: 2 staged, 1 deleted" in msg, msg)
        self.assertTrue("Tests: PASS (todo, gemx)" in msg, msg)


if __name__ == "__main__":
    unittest.main()
