#!/usr/bin/env python3
"""Unit tests for GitignoreHygieneVerifier and workspace .gitignore hygiene."""

import json
import pkgutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB_PYTHON = PROJECTS_ROOT / "core" / "lib" / "python"
for _lib in (LIB_PYTHON, COMMON_LIB_PYTHON):
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

import mxy.tasks  # noqa: E402

mxy.tasks.__path__ = pkgutil.extend_path(mxy.tasks.__path__, mxy.tasks.__name__)

from mxy.tasks.GitignoreHygieneVerifier import (  # noqa: E402
    GitignoreHygieneVerifier,
    main,
)
from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class TestGitignoreHygieneVerifier(unittest.TestCase):
    """Verifies .gitignore coverage, source unmasking, stray prompts, and backups."""

    def test_verify_workspace_live_root_passes(self) -> None:
        """Verify live workspace .gitignore coverage and root Makefile targets."""
        verifier = GitignoreHygieneVerifier(PROJECTS_ROOT)
        ignored_dots = verifier.check_ignored_paths(
            ["./.env", ".env.local", ".DS_Store", "AGENTS.md"]
        )
        self.assertIn(".env", ignored_dots)
        self.assertIn(".env.local", ignored_dots)
        self.assertIn(".DS_Store", ignored_dots)
        self.assertNotIn("AGENTS.md", ignored_dots)
        res = verifier.verify_workspace()
        self.assertTrue(res["ok"], msg=verifier.format_report(res))
        self.assertEqual(res["violations"], [])
        self.assertEqual(
            main(["--projects-root", str(PROJECTS_ROOT), "tasks", "chatx"]), 0
        )

        root_mk = (PROJECTS_ROOT / "Makefile").read_text(encoding="utf-8")
        self.assertTrue("sync-prompts:" in root_mk)
        self.assertTrue("check-prompts:" in root_mk)
        self.assertTrue("verify: check-core check-prompts test" in root_mk)

    def test_check_ignored_paths_work(self) -> None:
        """Ignore /config/WORK_INDEX.md and /config/work/ while unmasking prompts."""
        verifier = GitignoreHygieneVerifier(PROJECTS_ROOT)
        probes = [
            "config/WORK_INDEX.md",
            "config/work/active/tasks/WP-1.md",
            "config/work/completed/2026-12/WP-0.md",
            "config/prompts/sprint_plan.md",
        ]
        ignored = verifier.check_ignored_paths(probes)
        self.assertIn("config/WORK_INDEX.md", ignored)
        self.assertIn("config/work/active/tasks/WP-1.md", ignored)
        self.assertIn("config/work/completed/2026-12/WP-0.md", ignored)
        self.assertNotIn("config/prompts/sprint_plan.md", ignored)

    def test_verify_workspace_detects_missing_secret_rule(self) -> None:
        """Detect unignored secret and transient paths when rules are absent."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            for proj in ("tasks", "chatx"):
                for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                    (root / proj / sub).mkdir(parents=True, exist_ok=True)
            (root / ".gitignore").write_text("*.bak\n", encoding="utf-8")
            (root / "tasks" / ".gitignore").write_text("*.tmp\n", encoding="utf-8")
            (root / "chatx" / ".gitignore").write_text("*.tmp\n", encoding="utf-8")

            verifier = GitignoreHygieneVerifier(root)
            res = verifier.verify_workspace()
            self.assertFalse(res["ok"])
            codes = {v["code"] for v in res["violations"]}
            rels = {v["rel_path"] for v in res["violations"]}
            self.assertIn("UNIGNORED_TRANSIENT_OR_SECRET", codes)
            self.assertIn("tasks/data/.exec_auth_token", rels)
            self.assertIn("qs/data/local_cas_archive/ab/blob.bin", rels)
            self.assertIn("[FAIL]", verifier.format_report(res))

    def test_verify_workspace_detects_masked_source_tree(self) -> None:
        """Detect canonical source directories masked by broad .gitignore rules."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            for proj in ("tasks", "chatx"):
                for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                    (root / proj / sub).mkdir(parents=True, exist_ok=True)
            live_root_gi = (PROJECTS_ROOT / ".gitignore").read_text(encoding="utf-8")
            (root / ".gitignore").write_text(live_root_gi + "\nlib/\n", encoding="utf-8")
            (root / "tasks" / ".gitignore").write_text(
                (PROJECTS_ROOT / "tasks" / ".gitignore").read_text(encoding="utf-8"),
                encoding="utf-8",
            )
            (root / "chatx" / ".gitignore").write_text(
                (PROJECTS_ROOT / "chatx" / ".gitignore").read_text(encoding="utf-8"),
                encoding="utf-8",
            )
            subprocess.run(
                ["git", "init", "-q"],
                cwd=str(root),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                check=False,
            )

            verifier = GitignoreHygieneVerifier(root)
            res = verifier.verify_workspace()
            self.assertFalse(res["ok"])
            masked = [
                v for v in res["violations"] if v["code"] == "MASKED_SOURCE_TREE"
            ]
            self.assertGreaterEqual(len(masked), 2)
            self.assertTrue(any("tasks/lib/" in v["rel_path"] for v in masked))

    def test_verify_workspace_detects_missing_gitignore(self) -> None:
        """Detect missing required project .gitignore files."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                (root / "tasks" / sub).mkdir(parents=True, exist_ok=True)
            (root / ".gitignore").write_text(
                (PROJECTS_ROOT / ".gitignore").read_text(encoding="utf-8"),
                encoding="utf-8",
            )
            verifier = GitignoreHygieneVerifier(root)
            res = verifier.verify_workspace()
            missing = [
                v["rel_path"]
                for v in res["violations"]
                if v["code"] == "MISSING_GITIGNORE_FILE"
            ]
            self.assertIn("tasks/.gitignore", missing)
            self.assertIn("chatx/.gitignore", missing)

    def test_verify_workspace_stray_and_backups(self) -> None:
        """Flag stray <project>/config/prompts paths and config/prompts backups."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            for proj in ("tasks", "chatx", "qs"):
                for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                    (root / proj / sub).mkdir(parents=True, exist_ok=True)
            for rel_gi in (".gitignore", "tasks/.gitignore", "chatx/.gitignore"):
                (root / rel_gi).write_text(
                    (PROJECTS_ROOT / rel_gi).read_text(encoding="utf-8"),
                    encoding="utf-8",
                )

            stray_p = root / "qs" / "config" / "prompts" / "stray_reducer.md"
            stray_p.parent.mkdir(parents=True, exist_ok=True)
            stray_p.write_text("stray prompt\n", encoding="utf-8")
            empty_stray = root / "chatx" / "config" / "prompts"
            empty_stray.mkdir(parents=True, exist_ok=True)

            bak_p = root / "config" / "prompts" / "sprint_plan.md.bak"
            bak_p.parent.mkdir(parents=True, exist_ok=True)
            bak_p.write_text("stale backup\n", encoding="utf-8")
            tilde_p = root / "config" / "prompts" / "snippets" / "rule.md~"
            tilde_p.parent.mkdir(parents=True, exist_ok=True)
            tilde_p.write_text("editor backup\n", encoding="utf-8")

            verifier = GitignoreHygieneVerifier(root)
            res_bad = verifier.verify_workspace()
            self.assertFalse(res_bad["ok"])
            by_rel = {(v["rel_path"], v["code"]) for v in res_bad["violations"]}
            self.assertIn(
                ("qs/config/prompts/stray_reducer.md", "STRAY_PROJECT_PROMPTS"),
                by_rel,
            )
            self.assertIn(("chatx/config/prompts", "STRAY_PROJECT_PROMPTS"), by_rel)
            self.assertIn(
                ("config/prompts/sprint_plan.md.bak", "PROMPT_BACKUP_CLUTTER"),
                by_rel,
            )
            self.assertIn(
                ("config/prompts/snippets/rule.md~", "PROMPT_BACKUP_CLUTTER"),
                by_rel,
            )

            empty_stray.rmdir()
            active_ledger = root / "tasks" / "data" / "active_sprint.json"
            active_ledger.write_text(
                json.dumps({
                    "status": "RUNNING",
                    "manual_actions": [{
                        "title": "Prune backups and stray qs prompt",
                        "command": (
                            "python3 core/bin/sync_prompts.py --apply --prune && "
                            "git rm -f qs/config/prompts/stray_reducer.md"
                        ),
                    }],
                }),
                encoding="utf-8",
            )
            res_pending = verifier.verify_workspace()
            self.assertTrue(res_pending["ok"], verifier.format_report(res_pending))

            active_ledger.write_text(
                json.dumps({"status": "COMPLETED", "manual_actions": []}),
                encoding="utf-8",
            )
            res_post = verifier.verify_workspace()
            self.assertFalse(res_post["ok"])

    def test_verify_workspace_symlink(self) -> None:
        """Skips top-level symlink mounts during unmasked and stray-prompt checks."""
        with tempfile.TemporaryDirectory() as td, tempfile.TemporaryDirectory() as ext_td:
            root = Path(td).resolve()
            ext_root = Path(ext_td).resolve()
            for proj in ("tasks", "chatx"):
                for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                    (root / proj / sub).mkdir(parents=True, exist_ok=True)
            for rel_gi in (".gitignore", "tasks/.gitignore", "chatx/.gitignore"):
                (root / rel_gi).write_text(
                    (PROJECTS_ROOT / rel_gi).read_text(encoding="utf-8"),
                    encoding="utf-8",
                )
            (ext_root / "bin").mkdir(parents=True, exist_ok=True)
            (ext_root / "config" / "prompts").mkdir(parents=True, exist_ok=True)
            (ext_root / "config" / "prompts" / "local.md").write_text("# ok\n", encoding="utf-8")
            (root / "metaxy").symlink_to(ext_root, target_is_directory=True)

            verifier = GitignoreHygieneVerifier(root)
            res = verifier.verify_workspace()
            self.assertTrue(res["ok"], GitignoreHygieneVerifier.format_report(res))
            res_scoped = verifier.verify_workspace(project_names=["tasks", "metaxy"])
            self.assertTrue(
                res_scoped["ok"], GitignoreHygieneVerifier.format_report(res_scoped)
            )

    def test_verify_workspace_scoped(self) -> None:
        """Scope gitignore, probe, stray-prompt, and backup checks to targets."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            for proj in ("tasks", "alpha", "qs"):
                for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                    (root / proj / sub).mkdir(parents=True, exist_ok=True)
            (root / ".gitignore").write_text(
                ".env\n.env.local\n.DS_Store\n*.bak\n*.tmp\n__pycache__/\n",
                encoding="utf-8",
            )
            (root / "tasks" / ".gitignore").write_text(
                (PROJECTS_ROOT / "tasks" / ".gitignore").read_text(encoding="utf-8"),
                encoding="utf-8",
            )
            stray_qs = root / "qs" / "config" / "prompts" / "unrelated.md"
            stray_qs.parent.mkdir(parents=True, exist_ok=True)
            stray_qs.write_text("unrelated sibling stray\n", encoding="utf-8")
            bak_p = root / "config" / "prompts" / "stale.md.bak"
            bak_p.parent.mkdir(parents=True, exist_ok=True)
            bak_p.write_text("backup\n", encoding="utf-8")

            verifier = GitignoreHygieneVerifier(root)
            res_alpha = verifier.verify_workspace(project_names=["alpha"])
            self.assertTrue(res_alpha["ok"], verifier.format_report(res_alpha))

            res_todo = verifier.verify_workspace(project_names=["tasks"])
            self.assertTrue(res_todo["ok"], verifier.format_report(res_todo))

            res_common = verifier.verify_workspace(project_names=["core"])
            self.assertFalse(res_common["ok"])
            self.assertEqual(
                [v["code"] for v in res_common["violations"]],
                ["PROMPT_BACKUP_CLUTTER"],
            )

            res_gemx = verifier.verify_workspace(project_names=["chatx"])
            gemx_codes = {v["code"] for v in res_gemx["violations"]}
            self.assertIn("MISSING_GITIGNORE_FILE", gemx_codes)

            res_full = verifier.verify_workspace(project_names=None)
            self.assertFalse(res_full["ok"])

    def test_verify_workspace_pendingSync(self) -> None:
        """Allow mid-sprint prompt .bak files until active sync_prompts finishes."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            for proj in ("tasks", "chatx", "qs"):
                for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                    (root / proj / sub).mkdir(parents=True, exist_ok=True)
            for rel_gi in (".gitignore", "tasks/.gitignore", "chatx/.gitignore"):
                (root / rel_gi).write_text(
                    (PROJECTS_ROOT / rel_gi).read_text(encoding="utf-8"),
                    encoding="utf-8",
                )
            bak_p = root / "config" / "prompts" / "sprint_plan.md.bak"
            bak_p.parent.mkdir(parents=True, exist_ok=True)
            bak_p.write_text("mid-sprint backup\n", encoding="utf-8")
            sprints_dir = root / "tasks" / "data" / "sprints"
            sprints_dir.mkdir(parents=True, exist_ok=True)
            ledger_p = sprints_dir / "ACTIVE-1.json"
            verifier = GitignoreHygieneVerifier(root)
            for sync_cmd in (
                "python3 core/bin/sync_prompts.py --apply",
                "make sync-prompts",
            ):
                ledger_p.write_text(
                    json.dumps({
                        "sprint_id": "ACTIVE-1",
                        "status": "RUNNING",
                        "manual_actions": [{
                            "title": "Sync prompts",
                            "command": sync_cmd,
                        }],
                    }),
                    encoding="utf-8",
                )
                res_run = verifier.verify_workspace()
                self.assertTrue(res_run["ok"], verifier.format_report(res_run))

            ledger_p.write_text(
                json.dumps({
                    "sprint_id": "ACTIVE-1",
                    "status": "SUPERSEDED",
                    "manual_actions": [{
                        "title": "Sync prompts",
                        "command": "python3 core/bin/sync_prompts.py --apply --prune",
                    }],
                }),
                encoding="utf-8",
            )
            res_sup = verifier.verify_workspace()
            self.assertFalse(res_sup["ok"])

    def test_check_ignored_paths_nestedGit(self) -> None:
        """Route nested {project}/.git probes to the child repo without root masking."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            for proj in ("core", "alpha"):
                for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                    (root / proj / sub).mkdir(parents=True, exist_ok=True)
            (root / ".gitignore").write_text(
                ".env\n.env.local\n.DS_Store\n*.bak\n*.tmp\n__pycache__/\n/alpha/\n",
                encoding="utf-8",
            )
            (root / "alpha" / ".gitignore").write_text(
                ".env\n*.bak\n*.tmp\n__pycache__/\ndata/local\ndata/local/\n*.secret\n",
                encoding="utf-8",
            )
            subprocess.run(
                ["git", "init", "-q"],
                cwd=str(root),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                check=False,
            )
            subprocess.run(
                ["git", "init", "-q"],
                cwd=str(root / "alpha"),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                check=False,
            )

            probes = [
                ".env",
                "AGENTS.md",
                "alpha/data/local/vault.json",
                "alpha/data/key.secret",
                "alpha/lib/python/mxy/Mod.py",
            ]
            for verifier in (
                GitignoreHygieneVerifier(root),
                GitignoreHygieneVerifier(root, git_bin="/nonexistent/git"),
            ):
                ignored = verifier.check_ignored_paths(probes)
                self.assertIn(".env", ignored)
                self.assertIn("alpha/data/local/vault.json", ignored)
                self.assertIn("alpha/data/key.secret", ignored)
                self.assertNotIn("AGENTS.md", ignored)
                self.assertNotIn("alpha/lib/python/mxy/Mod.py", ignored)
                res_alpha = verifier.verify_workspace(project_names=["alpha"])
                self.assertTrue(
                    res_alpha["ok"], verifier.format_report(res_alpha)
                )

    def test_check_ignored_paths_siblings(self) -> None:
        """Delegate anchored root sibling ignores in non-git fallback mode."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            for proj in ("alpha", "beta"):
                for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                    (root / proj / sub).mkdir(parents=True, exist_ok=True)
            (root / ".gitignore").write_text(
                ".env\n.env.local\n.DS_Store\n*.bak\n*.tmp\n"
                "__pycache__/\n/alpha/\n/beta/\n",
                encoding="utf-8",
            )
            (root / "alpha" / ".gitignore").write_text(
                ".env\n*.bak\n*.tmp\n__pycache__/\ndata/local\ndata/local/\n",
                encoding="utf-8",
            )
            verifier = GitignoreHygieneVerifier(root, git_bin="/nonexistent/git")
            ignored = verifier.check_ignored_paths([
                "alpha/data/local/vault.json",
                "alpha/lib/python/mxy/Mod.py",
                "beta/lib/python/mxy/Mod.py",
            ])
            self.assertIn("alpha/data/local/vault.json", ignored)
            self.assertNotIn("alpha/lib/python/mxy/Mod.py", ignored)
            self.assertNotIn("beta/lib/python/mxy/Mod.py", ignored)
            res = verifier.verify_workspace(project_names=["alpha", "beta"])
            self.assertTrue(res["ok"], verifier.format_report(res))

    def test_verify_workspace_presentOnly(self) -> None:
        """Pass 1..N partial checkouts under present_only without absent siblings."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            for proj in ("core", "tasks"):
                for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                    (root / proj / sub).mkdir(parents=True, exist_ok=True)
            (root / ".gitignore").write_text(
                (PROJECTS_ROOT / ".gitignore").read_text(encoding="utf-8"),
                encoding="utf-8",
            )
            (root / "tasks" / ".gitignore").write_text(
                (PROJECTS_ROOT / "tasks" / ".gitignore").read_text(
                    encoding="utf-8"
                ),
                encoding="utf-8",
            )
            verifier = GitignoreHygieneVerifier(root)
            res = verifier.verify_workspace(present_only=True)
            self.assertTrue(res["ok"], verifier.format_report(res))
            self.assertEqual(
                main(["--projects-root", str(root), "--present-only"]), 0
            )

    def test_flow_oo_granularity_bounds(self) -> None:
        """Verify GitignoreHygieneVerifier honors OoGranularityVerifier bounds."""
        src_path = (
            PROJECT_ROOT
            / "lib"
            / "python"
            / "mxy"
/ "tasks"
            / "GitignoreHygieneVerifier.py"
        )
        verifier = OoGranularityVerifier(PROJECTS_ROOT)
        self.assertEqual(verifier.verify_file(src_path), [])


if __name__ == "__main__":
    unittest.main()
