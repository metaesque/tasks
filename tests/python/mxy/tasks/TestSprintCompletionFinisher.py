"""Offline temporary-git unit tests for mxy.tasks.SprintCompletionFinisher."""

from __future__ import annotations

import json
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
from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.OrwStyleVerifier import OrwStyleVerifier  # noqa: E402
from mxy.tasks.SprintCompletionFinisher import SprintCompletionFinisher  # noqa: E402
from mxy.tasks.SprintStateLedger import SprintStateLedger  # noqa: E402
from mxy.tasks.WorkCardCodec import WorkCardCodec  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class TestSprintCompletionFinisher(unittest.TestCase):
    """Verify Stage-4 .bak pruning, direct main seal/push, fallback, & cards."""

    def setUp(self) -> None:
        if shutil.which("git") is None:
            self.skipTest("git binary unavailable")
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve() / "ws"
        self.remote_bare = Path(self.tmp.name).resolve() / "origin.git"
        self.root.mkdir(parents=True, exist_ok=True)
        for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
            (self.root / "tasks" / sub).mkdir(parents=True, exist_ok=True)
        (self.root / "config" / "prompts").mkdir(parents=True, exist_ok=True)
        self.work_dir = self.root / "config" / "local" / "work"
        self.work_dir.mkdir(parents=True, exist_ok=True)
        (self.root / ".gitignore").write_text(
            ".env\n*.bak\ntasks/data/\nconfig/local/\n",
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
        (self.root / "tasks" / "project.json").write_text('{"version": "1.0.0"}\n', encoding="utf-8")
        (self.root / "tasks" / "docs" / "INTERFACE.md").write_text("# Old\n", encoding="utf-8")
        (self.root / "tasks" / "lib" / "Base.py").write_text("BASE = 1\n", encoding="utf-8")
        self._git(["add", ".gitignore", "tasks/project.json", "tasks/docs/INTERFACE.md", "tasks/lib/Base.py"])
        self._git(["commit", "-m", "initial"])
        subprocess.run(
            ["git", "init", "--bare", str(self.remote_bare)],
            env=self.git_env,
            check=True,
            capture_output=True,
        )
        self._git(["remote", "add", "origin", str(self.remote_bare)])
        self.paths = WorkspacePaths(projects_root=self.root, domain_project="tasks")
        self.paths.ensure_dirs()
        self.finisher = SprintCompletionFinisher(
            self.paths,
            clock_fn=lambda: "2027-01-01T12:00:00Z",
            work_dir=self.work_dir,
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

    def _seedSprint(
        self,
        sprint_id: str,
        autonomy_mode: str = "yolo",
        manual_actions: list[dict[str, str]] | None = None,
    ) -> None:
        """Register a completed sprint ledger and record synthetic writes."""
        s_led = SprintStateLedger(self.paths)
        manifest = {
            "sprint_id": sprint_id,
            "title": "Auto Seal Test",
            "target_projects": ["tasks"],
            "autonomy_mode": autonomy_mode,
            "batches": [
                {
                    "id": "B1",
                    "title": "Update Base",
                    "expected_files": ["tasks/lib/Base.py", "tasks/lib/NewMod.py"],
                }
            ],
        }
        if manual_actions is not None:
            manifest["manual_actions"] = manual_actions
        s_led.register_or_update_sprint(manifest)
        s_led.mark_completed(sprint_id)
        (self.root / "tasks" / "lib" / "Base.py").write_text("BASE = 2\n", encoding="utf-8")
        (self.root / "tasks" / "lib" / "NewMod.py").write_text("NEW = 1\n", encoding="utf-8")
        (self.root / "tasks" / "project.json").write_text('{"version": "1.0.1"}\n', encoding="utf-8")
        (self.root / "tasks" / "docs" / "INTERFACE.md").write_text("# Refreshed\n", encoding="utf-8")
        FileAttributionLedger(self.paths).record_writes(
            ["tasks/lib/Base.py", "tasks/lib/NewMod.py"],
            sprint_id=sprint_id,
            batch_id="B1",
        )

    def test_finishSprint_cleanMain(self) -> None:
        """Prune .bak, commit sprint + SemVer + docs on main (dirty=0), & archive card."""
        self._seedSprint("SP-CLEAN")
        proj_bak = self.root / "tasks" / "lib" / "Base.py.bak"
        proj_bak.write_text("BASE = 1\n", encoding="utf-8")
        prompt_bak = self.root / "config" / "prompts" / "keep.md.bak"
        prompt_bak.write_text("keep\n", encoding="utf-8")
        card_p = self.work_dir / "active" / "tasks" / "SP-CLEAN.md"
        card_p.parent.mkdir(parents=True, exist_ok=True)
        card_p.write_text(
            WorkCardCodec.renderCard(
                {"id": "SP-CLEAN", "title": "Clean Seal", "status": "ready", "target_projects": ["tasks"]},
                "### Work Item SP-CLEAN\nBody.\n",
            ),
            encoding="utf-8",
        )

        res = self.finisher.finishSprint(
            "SP-CLEAN",
            title="Clean Seal",
            version_bumps={"updated_files": ["tasks/project.json"]},
        )
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["bak_cleanup"]["removed"], ["tasks/lib/Base.py.bak"])
        self.assertFalse(proj_bak.exists())
        self.assertTrue(prompt_bak.is_file())

        seal = res["vcs_seal"]
        self.assertTrue(seal["ok"], seal)
        self.assertEqual(seal["branch"], "main")
        self.assertTrue(seal["ff_main_applied"])
        self.assertFalse(seal["pushed"])
        self.assertIn("tasks/project.json", seal["staged_paths"])
        self.assertIn("tasks/docs/INTERFACE.md", seal["staged_paths"])
        self.assertEqual(self._git(["status", "--porcelain"]).stdout.strip(), "")

        self.assertEqual(res["work_reconcile"]["moved_count"], 1)
        self.assertFalse(card_p.exists())
        self.assertTrue((self.work_dir / "WORK_INDEX.md").is_file())

    def test_finishSprint_push(self) -> None:
        """Push committed main HEAD to origin when auto_push_on_complete is True."""
        (self.root / "config" / "vcs.json").write_text(
            json.dumps({"auto_push_on_complete": True}),
            encoding="utf-8",
        )
        self._git(["add", "config/vcs.json"])
        self._git(["commit", "-m", "enable auto push"])
        self._seedSprint("SP-PUSH")
        res = self.finisher.finishSprint(
            "SP-PUSH", version_bumps={"updated_files": ["tasks/project.json"]}
        )
        seal = res["vcs_seal"]
        self.assertTrue(seal["ok"], seal)
        self.assertTrue(seal["pushed"])
        self.assertEqual(seal["pushed_at"], "2027-01-01T12:00:00Z")
        remote_sha = subprocess.run(
            ["git", "--git-dir", str(self.remote_bare), "rev-parse", "refs/heads/main"],
            env=self.git_env,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        self.assertEqual(remote_sha, seal["commit_sha"])

    def test_finishSprint_foreign(self) -> None:
        """Commit strictly sprint paths and derived docs while leaving foreign dirty files untouched."""
        self._seedSprint("SP-FOREIGN")
        (self.root / "WORKSPACE_INTERFACE.md").write_text("# Root Interface\n", encoding="utf-8")
        foreign_unstaged = self.root / "tasks" / "lib" / "Unrelated.py"
        foreign_unstaged.write_text("UNRELATED = True\n", encoding="utf-8")
        foreign_staged = self.root / "tasks" / "lib" / "StagedForeign.py"
        foreign_staged.write_text("PRE_STAGED = True\n", encoding="utf-8")
        self._git(["add", "tasks/lib/StagedForeign.py"])
        head_before = self._git(["rev-parse", "HEAD"]).stdout.strip()

        res = self.finisher.finishSprint("SP-FOREIGN")
        seal = res["vcs_seal"]
        self.assertTrue(seal["ok"], seal)
        self.assertNotEqual(seal["commit_sha"], head_before)
        self.assertIn("tasks/project.json", seal["staged_paths"])
        self.assertIn("tasks/docs/INTERFACE.md", seal["staged_paths"])
        self.assertIn("WORKSPACE_INTERFACE.md", seal["staged_paths"])
        self.assertIn("tasks/lib/Unrelated.py", seal["foreign_files"])
        self.assertIn("tasks/lib/StagedForeign.py", seal["foreign_files"])
        self.assertEqual(res["appended_actions"], [])

        committed_files = set(
            self._git(["show", "--pretty=format:", "--name-only", "HEAD"]).stdout.splitlines()
        )
        self.assertIn("tasks/lib/Base.py", committed_files)
        self.assertIn("tasks/lib/NewMod.py", committed_files)
        self.assertIn("tasks/project.json", committed_files)
        self.assertIn("tasks/docs/INTERFACE.md", committed_files)
        self.assertIn("WORKSPACE_INTERFACE.md", committed_files)
        self.assertNotIn("tasks/lib/Unrelated.py", committed_files)
        self.assertNotIn("tasks/lib/StagedForeign.py", committed_files)

        porcelain = self._git(["status", "--porcelain"]).stdout
        self.assertTrue("?? tasks/lib/Unrelated.py" in porcelain, porcelain)
        self.assertTrue("A  tasks/lib/StagedForeign.py" in porcelain, porcelain)

    def test_finishSprint_manual(self) -> None:
        """Defer auto-commit and append manual_action when autonomy_mode is manual."""
        self._seedSprint("SP-MANUAL", autonomy_mode="manual")
        head_before = self._git(["rev-parse", "HEAD"]).stdout.strip()

        res = self.finisher.finishSprint(
            "SP-MANUAL", version_bumps={"updated_files": ["tasks/project.json"]}
        )
        self.assertFalse(res["vcs_seal"]["ok"])
        self.assertEqual(res["vcs_seal"]["reason"], "manual_autonomy_mode")
        self.assertEqual(self._git(["rev-parse", "HEAD"]).stdout.strip(), head_before)
        self.assertEqual(len(res["appended_actions"]), 1)

    def test_finishSprint_opsec(self) -> None:
        """Block direct main commit and push when a sprint file leaks a secret."""
        self._seedSprint("SP-LEAK")
        (self.root / "tasks" / "lib" / "NewMod.py").write_text(
            "TOKEN = 'ghp_" + "Q" * 30 + "'\n",
            encoding="utf-8",
        )
        head_before = self._git(["rev-parse", "HEAD"]).stdout.strip()

        res = self.finisher.finishSprint(
            "SP-LEAK",
            version_bumps={"updated_files": ["tasks/project.json"]},
            auto_push=True,
        )
        self.assertFalse(res["vcs_seal"]["ok"])
        self.assertFalse(res["vcs_seal"]["opsec_ok"])
        self.assertEqual(res["vcs_seal"]["reason"], "opsec_blocked")
        self.assertEqual(self._git(["rev-parse", "HEAD"]).stdout.strip(), head_before)
        self.assertEqual(len(res["appended_actions"]), 1)

    def test_finishSprint_actions(self) -> None:
        """Persist explicit manual_actions to LAST_SPRINT_ACTIONS.md on clean seal."""
        self._seedSprint("SP-ACTS")
        actions = [
            {
                "title": "Inspect operator runbook",
                "command": "python3 tasks/bin/chatx_sprint.py actions --pending",
                "note": "Verify persisted Stage-4 commands.",
            },
            {
                "title": "Run tasks unit suite",
                "command": "python3 tasks/bin/run_tests.py --project tasks",
                "note": "Confirm green suite.",
            },
        ]
        res = self.finisher.finishSprint(
            "SP-ACTS",
            title="Actions Seal",
            manual_actions=actions,
            completed_batches=["B1"],
            version_bumps={"updated_files": ["tasks/project.json"]},
        )
        self.assertTrue(res["ok"], res)
        self.assertTrue(res["vcs_seal"]["ok"], res["vcs_seal"])
        self.assertEqual(res["appended_actions"], [])
        self.assertTrue(res["actions_persisted"])
        self.assertEqual(
            res["last_sprint_actions_path"], "tasks/data/LAST_SPRINT_ACTIONS.md"
        )
        self.assertEqual(len(res["manual_actions"]), 2)
        last_p = self.paths.last_sprint_actions_path
        self.assertTrue(last_p.is_file())
        last_txt = last_p.read_text(encoding="utf-8")
        self.assertTrue("Inspect operator runbook" in last_txt, last_txt[:160])
        self.assertTrue("chatx_sprint.py actions --pending" in last_txt, last_txt[:240])
        rows = self.finisher.runbook_store.list_sprints(sprint_id="SP-ACTS")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["action_count"], 2)

    def test_finishSprint_ledgerActions(self) -> None:
        """Merge and deduplicate ledger and explicit manual_actions on clean seal."""
        self._seedSprint(
            "SP-LEDGER-ACTS",
            manual_actions=[
                {
                    "title": "Inspect runbook",
                    "command": "python3 tasks/bin/chatx_sprint.py actions",
                    "note": "From ledger.",
                },
                {
                    "title": "Check model drift",
                    "command": "python3 tasks/bin/chatx_sprint.py models --check",
                    "note": "Verify tiers.",
                },
            ],
        )
        res = self.finisher.finishSprint(
            "SP-LEDGER-ACTS",
            manual_actions=[
                {
                    "title": "Inspect runbook",
                    "command": "python3 tasks/bin/chatx_sprint.py actions",
                    "note": "Duplicate from arg.",
                },
            ],
            version_bumps={"updated_files": ["tasks/project.json"]},
        )
        self.assertTrue(res["vcs_seal"]["ok"], res["vcs_seal"])
        self.assertTrue(res["actions_persisted"])
        self.assertEqual(len(res["manual_actions"]), 2)
        last_txt = self.paths.last_sprint_actions_path.read_text(encoding="utf-8")
        self.assertTrue("Check model drift" in last_txt, last_txt[:240])

        self._seedSprint("SP-EMPTY-ACTS")
        empty_res = self.finisher.finishSprint("SP-EMPTY-ACTS")
        self.assertTrue(empty_res["vcs_seal"]["ok"])
        self.assertFalse(empty_res["actions_persisted"])
        self.assertIsNone(empty_res["last_sprint_actions_path"])

    def test_collectOwnedPaths_derived(self) -> None:
        """Include project.json, project docs, root WORKSPACE_*.md, and verify vcs.json."""
        (self.root / "WORKSPACE_CUSTOM.md").write_text("# Custom\n", encoding="utf-8")
        self._seedSprint("SP-OWN")
        owned, projects = self.finisher.collectOwnedPaths("SP-OWN")
        self.assertEqual(projects, ["tasks"])
        for expected in (
            "tasks/project.json",
            "tasks/docs/INTERFACE.md",
            "tasks/docs/INVENTORY.md",
            "tasks/docs/CLI.md",
            "WORKSPACE_INTERFACE.md",
            "WORKSPACE_INVENTORY.md",
            "WORKSPACE_CLI.md",
            "WORKSPACE_CUSTOM.md",
        ):
            self.assertIn(expected, owned)

        vcs_cfg = json.loads((ANCHOR_ROOT / "config" / "vcs.json").read_text(encoding="utf-8"))
        self.assertTrue(vcs_cfg["auto_seal_on_complete"])
        self.assertTrue(vcs_cfg["auto_ff_main"])
        self.assertTrue(vcs_cfg["auto_push_on_complete"])
        self.assertTrue(vcs_cfg["opsec"]["require_gitignore_hygiene"])
        self.assertTrue(vcs_cfg["opsec"]["scan_secrets"])

    def test_flow_ooStyleHygiene(self) -> None:
        """Verify SprintCompletionFinisher passes OO and OrwStyle verifiers."""
        src = ANCHOR_ROOT / "tasks" / "lib" / "python" / "mxy" / "tasks" / "SprintCompletionFinisher.py"
        self.assertEqual(OoGranularityVerifier(ANCHOR_ROOT).verify_file(src), [])
        self.assertEqual(OrwStyleVerifier(ANCHOR_ROOT).verify_file(src), [])


if __name__ == "__main__":
    unittest.main()
