"""Unit tests for mxy.tasks.WorkspacePaths, WORKSPACE_INVENTORY.md, sprint paths, and targets."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
if str(LIB_PYTHON) not in sys.path:
    sys.path.insert(0, str(LIB_PYTHON))

from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class TestWorkspacePaths(unittest.TestCase):
    """Verify active-version target locking, sprint/inventory paths, and containment."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for proj in ("hcip", "tasks", "mail", "compactorx"):
            (self.root / proj / "data").mkdir(parents=True, exist_ok=True)
        (self.root / "hcip" / "data" / "hcip_master_v10.md").write_text(
            "# v10 [D205]\n", encoding="utf-8"
        )
        self.wp = WorkspacePaths(projects_root=self.root, domain_project="hcip")
        self.wp.ensure_dirs()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_engine_vs_domain_separation_sprint_paths_and_hays75_targets(self) -> None:
        self.assertEqual(self.wp.partial_files_dir, self.root / "tasks" / "data" / ".partial_files")
        self.assertEqual(
            self.wp.sync_state_path, self.root / "tasks" / "data" / ".sync_todos_state.json"
        )
        self.assertEqual(
            self.wp.workspace_inventory_path, self.root / "WORKSPACE_INVENTORY.md"
        )
        self.assertEqual(
            self.wp.pending_sprint_launch_path,
            self.root / "tasks" / "data" / "pending_sprint_launch.json",
        )
        self.assertEqual(
            self.wp.last_sprint_actions_path,
            self.root / "tasks" / "data" / "LAST_SPRINT_ACTIONS.md",
        )

        targets = self.wp.resolve_targets()
        self.assertEqual(targets["TODO"], self.root / "hcip" / "data" / "tasks" / "hcip_todo_v10.md")
        self.assertEqual(
            targets["ADD"], self.root / "hcip" / "data" / "hcip_master_v10_addendum.md"
        )
        self.assertEqual(
            targets["JSON"], self.root / "hcip" / "data" / "mail" / "draft_output.json"
        )

        wp_hays = WorkspacePaths(projects_root=self.root, domain_project="hays")
        self.assertEqual(
            wp_hays.resolve_targets()["JSON"],
            self.root / "hays" / "data" / "mail" / "draft_output.json",
        )

    def test_sprint_ledger_ui_snapshot_and_issue_latest_shorthand_paths(self) -> None:
        self.assertEqual(self.wp.sprints_dir, self.root / "tasks" / "data" / "sprints")
        self.assertEqual(
            self.wp.active_sprint_path, self.root / "tasks" / "data" / "active_sprint.json"
        )
        self.assertEqual(self.wp.issues_dir, self.root / "tasks" / "data" / "issues")
        self.assertEqual(
            self.wp.ui_snapshots_dir, self.root / "tasks" / "data" / "ui_snapshots"
        )

        # Missing @issue:latest fails closed cleanly before any issue is recorded
        rel_miss, proj_miss, err_miss = self.wp.expand_attach_shorthand("@issue:latest")
        self.assertIsNone(rel_miss)
        self.assertIsNone(proj_miss)
        self.assertIn("@issue:latest", err_miss or "")

        # Once LATEST_ISSUE.txt exists, @issue:latest expands without triggering project bundle rebuild
        self.wp.issues_dir.mkdir(parents=True, exist_ok=True)
        self.wp.latest_issue_bundle_path.write_text("# Diagnostic Issue\n", encoding="utf-8")
        rel_ok, proj_ok, err_ok = self.wp.expand_attach_shorthand("@issue:latest")
        self.assertIsNone(err_ok)
        self.assertIsNone(proj_ok)
        self.assertEqual(rel_ok, "tasks/data/issues/LATEST_ISSUE.txt")

    def test_chat_shorthand_expansion_and_missing_guard(self) -> None:
        from mxy.tasks.GeminiChatArchiveService import GeminiChatArchiveService

        for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
            (self.root / "qs" / sub).mkdir(parents=True, exist_ok=True)

        rel_miss, _, err_miss = self.wp.expand_attach_shorthand("@chat:latest")
        self.assertIsNone(rel_miss)
        self.assertIn("@chat:latest", err_miss or "")

        svc = GeminiChatArchiveService(self.wp)
        code, _ = svc.handle_archive_chat(
            {
                "chat_id": "seed_chat_77",
                "account": "wade",
                "turns": [
                    {
                        "turn_index": 1,
                        "prompt_markdown": "[MED]\nHello archiver",
                        "thinking_markdown": "- Step A",
                        "response_markdown": "Archived response",
                    }
                ],
            }
        )
        self.assertEqual(code, 200)

        rel_ok, proj_ok, err_ok = self.wp.expand_attach_shorthand("@chat:seed_chat_77")
        self.assertIsNone(err_ok)
        self.assertIsNone(proj_ok)
        self.assertEqual(rel_ok, "qs/data/bundles/chat_seed_chat_77_digest.md")

        rels_lat, _, err_lat = self.wp.expand_attach_shorthands("@chat:latest")
        self.assertIsNone(err_lat)
        self.assertEqual(rels_lat, ["qs/data/bundles/chat_seed_chat_77_digest.md"])

    def test_version_rollover_locks_addendum_and_playbook_to_active_version(self) -> None:
        (self.root / "hcip" / "data" / "hcip_master_v10_addendum.md").write_text(
            "## ADDENDUM SEGMENT 8\n* [D249] Prior\n", encoding="utf-8"
        )
        (self.root / "hcip" / "data" / "tasks" / "hcip_playbook_v10.md").write_text(
            "# Playbook v10\n* Rule 1\n", encoding="utf-8"
        )
        (self.root / "hcip" / "data" / "hcip_llm_v11.md").write_text(
            "# LLM v11\nSupersedes [D1]-[D250].\n", encoding="utf-8"
        )
        (self.root / "hcip" / "data" / "tasks" / "hcip_todo_v11.md").write_text(
            "# Todo v11\n", encoding="utf-8"
        )

        self.assertEqual(self.wp.detect_active_version(), 11)
        targets = self.wp.resolve_targets()
        self.assertEqual(targets["TODO"], self.root / "hcip" / "data" / "tasks" / "hcip_todo_v11.md")
        self.assertEqual(
            targets["REM"], self.root / "hcip" / "data" / "tasks" / "hcip_playbook_v11.md"
        )
        self.assertEqual(
            targets["ADD"], self.root / "hcip" / "data" / "hcip_master_v11_addendum.md"
        )
        self.assertEqual(self.wp.detect_highest_delta_id(active_ver=11), 250)
        self.assertEqual(
            self.wp.find_prior_playbook(11),
            self.root / "hcip" / "data" / "tasks" / "hcip_playbook_v10.md",
        )

    def test_legacy_path_remap_root_allowed_files_hays75_and_containment(self) -> None:
        resolved, err = self.wp.resolve_safe_file_target("hcip/data/vendors/rfq_vendors.json")
        self.assertIsNone(err)
        self.assertEqual(resolved, self.root / "hcip" / "data" / "mail" / "rfq_vendors.json")

        root_agents, err_ag = self.wp.resolve_safe_file_target("./AGENTS.md")
        self.assertIsNone(err_ag)
        self.assertEqual(root_agents, self.root / "AGENTS.md")

        ws_inv, err_wsinv = self.wp.resolve_safe_file_target("./WORKSPACE_INVENTORY.md")
        self.assertIsNone(err_wsinv)
        self.assertEqual(ws_inv, self.root / "WORKSPACE_INVENTORY.md")

        hays_cfg, err_hays = self.wp.resolve_safe_file_target("hays/data/mail/rfq_config.json")
        self.assertIsNone(err_hays)
        self.assertEqual(hays_cfg, self.root / "hays" / "data" / "mail" / "rfq_config.json")

        legacy_draft, err_ld = self.wp.resolve_safe_file_target("mail/data/draft_output.json")
        self.assertIsNone(err_ld)
        self.assertEqual(legacy_draft, self.root / "hcip" / "data" / "mail" / "draft_output.json")

        gitig, err_gi = self.wp.resolve_safe_file_target(".gitignore")
        self.assertIsNone(err_gi)
        self.assertEqual(gitig, self.root / ".gitignore")

        sim_res, err_sim = self.wp.resolve_safe_file_target("hcip/data/sim/sim_kernel_v10.js")
        self.assertIsNone(err_sim)
        self.assertEqual(sim_res, self.root / "hcip" / "data" / "sim" / "sim_kernel.js")

        sim_v11, err_v11 = self.wp.resolve_safe_file_target("hcip_sim/data/sim_main_v11.html")
        self.assertIsNone(err_v11)
        self.assertEqual(sim_v11, self.root / "hcip" / "data" / "sim" / "sim_main.html")

        escaped, err_esc = self.wp.resolve_safe_file_target("../outside.py")
        self.assertIsNone(escaped)
        self.assertIsNotNone(err_esc)

        abs_p, err_abs = self.wp.resolve_safe_file_target("/etc/passwd")
        self.assertIsNone(abs_p)
        self.assertIsNotNone(err_abs)

    def test_resolve_safe_file_target_workspace_cli(self) -> None:
        """Accepts WORKSPACE_CLI.md and BaseWorkspacePaths.rootModeBFiles entries."""
        import json

        ws_cli, err_cli = self.wp.resolve_safe_file_target("WORKSPACE_CLI.md")
        self.assertIsNone(err_cli)
        self.assertEqual(ws_cli, self.root / "WORKSPACE_CLI.md")

        ws_cli_dot, err_dot = self.wp.resolve_safe_file_target("./WORKSPACE_CLI.md")
        self.assertIsNone(err_dot)
        self.assertEqual(ws_cli_dot, self.root / "WORKSPACE_CLI.md")

        for gov_doc in ("DESIGN.md", "DECISIONS.md", "Dockerfile"):
            gov_p, gov_err = self.wp.resolve_safe_file_target(gov_doc)
            self.assertIsNone(gov_err)
            self.assertEqual(gov_p, self.root / gov_doc)

        unlisted_p, unlisted_err = self.wp.resolve_safe_file_target("UNLISTED_ROOT.md")
        self.assertIsNone(unlisted_p)
        self.assertIsNotNone(unlisted_err)

        policy_p = self.root / "core" / "data" / "workspace_root_policy.json"
        policy_p.parent.mkdir(parents=True, exist_ok=True)
        policy_p.write_text(
            json.dumps(
                {
                    "schemaVersion": 1,
                    "files": [
                        {
                            "name": "EXTRA_ROOT_DOC.md",
                            "mode_b_allowed": True,
                            "catalog_category": "doc",
                            "inventory_governance": True,
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        extra_p, extra_err = self.wp.resolve_safe_file_target("EXTRA_ROOT_DOC.md")
        self.assertIsNone(extra_err)
        self.assertEqual(extra_p, self.root / "EXTRA_ROOT_DOC.md")

    def test_resolve_safe_file_target_metaxy(self) -> None:
        """Allows metaxy/bin symlink writes while blocking sibling escapes."""
        with tempfile.TemporaryDirectory() as ext_td:
            ext_root = Path(ext_td).resolve()
            (ext_root / "bin").mkdir(parents=True, exist_ok=True)
            (ext_root / "alpha").mkdir(parents=True, exist_ok=True)
            (self.root / "metaxy").symlink_to(ext_root, target_is_directory=True)

            ok_p, ok_err = self.wp.resolve_safe_file_target("metaxy/bin/stage2_scanner.py")
            self.assertIsNone(ok_err)
            self.assertEqual(ok_p, ext_root / "bin" / "stage2_scanner.py")
            assert ok_p is not None
            self.assertEqual(self.wp.format_rel(ok_p), "metaxy/bin/stage2_scanner.py")

            alpha_p, alpha_err = self.wp.resolve_safe_file_target("metaxy/alpha/leak.py")
            self.assertIsNone(alpha_p)
            self.assertIsNotNone(alpha_err)

            trav_p, trav_err = self.wp.resolve_safe_file_target("metaxy/bin/../alpha/leak.py")
            self.assertIsNone(trav_p)
            self.assertIsNotNone(trav_err)

    def test_resolve_safe_file_target_overlay(self) -> None:
        """Permits config/local and data/local overlay symlinks; blocks escapes."""
        from unittest.mock import patch
        from mxy.tasks.CaptureParser import CaptureParser

        with tempfile.TemporaryDirectory() as td:
            base = Path(td).resolve()
            ov_root = base / "vault" / "local"
            outside = base / "outside"
            (ov_root / "config").mkdir(parents=True)
            (ov_root / "tasks" / "data").mkdir(parents=True)
            outside.mkdir(parents=True)
            (self.root / "config").mkdir(parents=True, exist_ok=True)
            (self.root / "config" / "local").symlink_to(
                ov_root / "config", target_is_directory=True
            )
            (self.root / "tasks" / "data" / "local").symlink_to(
                ov_root / "tasks" / "data", target_is_directory=True
            )
            (ov_root / "config" / "escape.md").symlink_to(outside / "leak.md")
            (ov_root / "tasks" / "data" / "doc.md").write_text(
                "# Vault\n\nBody.\n", encoding="utf-8"
            )

            with patch.dict("os.environ", {"METAXY_ROOT": str(base / "vault")}, clear=False):
                cfg_p, cfg_err = self.wp.resolve_safe_file_target("config/local/notes.md")
                self.assertIsNone(cfg_err)
                self.assertEqual(cfg_p, ov_root / "config" / "notes.md")
                assert cfg_p is not None
                self.assertEqual(self.wp.format_rel(cfg_p), "config/local/notes.md")

                data_p, data_err = self.wp.resolve_safe_file_target("tasks/data/local/doc.md")
                self.assertIsNone(data_err)
                self.assertEqual(data_p, ov_root / "tasks" / "data" / "doc.md")
                assert data_p is not None
                self.assertEqual(self.wp.format_rel(data_p), "tasks/data/local/doc.md")

                esc_p, esc_err = self.wp.resolve_safe_file_target("config/local/escape.md")
                self.assertIsNone(esc_p)
                self.assertIsNotNone(esc_err)

                parser = CaptureParser(self.wp)
                ok_blocks, ok_err = parser.parse_strict(
                    "[FILE:config/local/new.md]\n# Local\n[/FILE:config/local/new.md]\n"
                    "[PATCH:tasks/data/local/doc.md]\n@@ replace Vault\n# Vault\n\nUpdated.\n"
                    "[/PATCH:tasks/data/local/doc.md]\n"
                )
                self.assertIsNone(ok_err)
                self.assertEqual(ok_blocks["FILE"][0][0], "config/local/new.md")
                self.assertEqual(ok_blocks["PATCH"][0][0], "tasks/data/local/doc.md")

    def test_resolve_safe_file_target_canary(self) -> None:
        """Accepts canary and RepoManifest bundled_dirs while blocking rogue dirs."""
        import json

        canary_p, canary_err = self.wp.resolve_safe_file_target("canary/project.json")
        self.assertIsNone(canary_err)
        self.assertEqual(canary_p, self.root / "canary" / "project.json")

        repos_cfg = self.root / "config" / "repos.json"
        repos_cfg.parent.mkdir(parents=True, exist_ok=True)
        repos_cfg.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "public_owner": "metaesque",
                    "repos": [
                        {
                            "id": "metaxy",
                            "dir": ".",
                            "target_dir": ".",
                            "bundled_dirs": ["core", "custom_bundled"],
                            "target_bundled_dirs": ["core", "custom_bundled"],
                            "owner": "metaesque",
                            "repo": "metaxy",
                            "visibility": "public",
                            "license": "Apache-2.0",
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        bundled_p, bundled_err = self.wp.resolve_safe_file_target("custom_bundled/project.json")
        self.assertIsNone(bundled_err)
        self.assertEqual(bundled_p, self.root / "custom_bundled" / "project.json")

        rogue_p, rogue_err = self.wp.resolve_safe_file_target("rogue_unlisted/file.py")
        self.assertIsNone(rogue_p)
        self.assertTrue("rogue_unlisted" in (rogue_err or ""))

    def test_discover_formal_projects_and_nested_subpackage_test_runner(self) -> None:
        for proj in ("core", "hcip", "hcip_sim", "tasks"):
            for req in WorkspacePaths.FORMAL_PROJECT_DIRS:
                (self.root / proj / req).mkdir(parents=True, exist_ok=True)
        (self.root / "_scratch" / "bin").mkdir(parents=True, exist_ok=True)
        self.assertEqual(
            WorkspacePaths.discover_formal_projects(self.root),
            ["core", "hcip", "hcip_sim", "tasks"],
        )

        py_lib = self.root / "core" / "lib" / "python" / "mxy" / "core" / "workspace"
        py_tst = self.root / "core" / "tests" / "python" / "mxy" / "core" / "workspace"
        js_tst = self.root / "core" / "tests" / "javascript" / "mxy" / "core" / "chromex"
        py_lib.mkdir(parents=True, exist_ok=True)
        py_tst.mkdir(parents=True, exist_ok=True)
        js_tst.mkdir(parents=True, exist_ok=True)

        init_body = "import pkgutil\n__path__ = pkgutil.extend_path(__path__, __name__)\n"
        (py_lib.parent / "__init__.py").write_text(init_body, encoding="utf-8")
        (py_lib / "__init__.py").write_text(init_body, encoding="utf-8")
        (py_tst.parent / "__init__.py").write_text(init_body, encoding="utf-8")
        (py_tst / "__init__.py").write_text(init_body, encoding="utf-8")
        (py_tst / "TestNestedPy.py").write_text(
            "import unittest\nclass TestNestedPy(unittest.TestCase):\n"
            "    def test_ok(self):\n        self.assertEqual(2 + 2, 4)\n",
            encoding="utf-8",
        )
        (self.root / "core" / "package.json").write_text('{"type": "module"}\n', encoding="utf-8")
        (js_tst / "TestNestedJs.js").write_text(
            "import test from 'node:test';\nimport assert from 'node:assert/strict';\n"
            "test('nested js subpkg', () => { assert.equal(3 * 3, 9); });\n",
            encoding="utf-8",
        )

        runner = PROJECT_ROOT / "bin" / "run_tests.py"
        res = subprocess.run(
            [sys.executable, str(runner), "--projects-root", str(self.root), "-q", "core"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res.returncode, 0, msg=f"{res.stdout}\n{res.stderr}")

    def test_sync_todos_maintains_heredoc_safe_invariant(self) -> None:
        sync_src = (PROJECT_ROOT / "bin" / "sync_todos.py").read_text(encoding="utf-8")
        self.assertNotIn("\\", sync_src)
        self.assertNotIn("`", sync_src)
        self.assertNotIn("$", sync_src)

    def test_scope_sharding_sanitization_symbol_index_and_latest_pointers(self) -> None:
        paths = WorkspacePaths(projects_root=self.root)
        paths.ensure_dirs()
        self.assertEqual(WorkspacePaths.sanitize_scope_id("gemx:42"), "gemx_42")
        self.assertEqual(WorkspacePaths.sanitize_scope_id("files"), "scope_files")
        self.assertEqual(WorkspacePaths.sanitize_scope_id("LATEST"), "scope_LATEST")
        self.assertIsNone(WorkspacePaths.sanitize_scope_id(""))
        self.assertEqual(paths.symbol_index_path, self.root / "tasks" / "data" / "symbol_index.json")

        scoped = paths.with_scope("gemx:42")
        self.assertEqual(scoped.scope_id, "gemx_42")
        self.assertEqual(scoped.quarantine_dir, paths.quarantine_root_dir / "gemx_42")
        self.assertEqual(scoped.quarantine_prev_dir, paths.quarantine_prev_root_dir / "gemx_42")
        self.assertEqual(scoped.partial_files_dir, paths.partial_files_root_dir / "gemx_42")

        (scoped.quarantine_dir / "files").mkdir(parents=True, exist_ok=True)
        (scoped.quarantine_dir / "manifest.json").write_text("{}\n", encoding="utf-8")
        paths.write_latest_quarantine_scope("gemx:42")
        self.assertEqual(paths.resolve_latest_quarantine_scope(), "gemx_42")
        self.assertTrue(paths.has_active_quarantine())
        self.assertTrue(paths.has_active_quarantine("gemx:42"))
        self.assertFalse(paths.has_active_quarantine("gemx:99"))

        self.assertEqual(paths.TEST_RUNS_DIRNAME, ".test_runs")
        self.assertEqual(
            paths.last_test_output_path,
            self.root / "tasks" / "data" / "last_test_output.txt",
        )
        self.assertEqual(
            paths.last_test_run_path,
            self.root / "tasks" / "data" / "last_test_run.json",
        )
        self.assertEqual(paths.scoped_test_runs_dir(), self.root / "tasks" / "data")
        self.assertEqual(
            WorkspacePaths.resolve_test_scope_id("/app/chat_99", "gemx:12", 12),
            "app_chat_99",
        )
        self.assertEqual(
            WorkspacePaths.resolve_test_scope_id(None, "gemx:12", 12),
            "gemx_12",
        )
        self.assertEqual(WorkspacePaths.resolve_test_scope_id("", "", 12), "tab_12")
        self.assertIsNone(WorkspacePaths.resolve_test_scope_id(None, None, None))
        self.assertIsNone(WorkspacePaths.resolve_test_scope_id("", "", False))

        scoped_tr = paths.with_scope(WorkspacePaths.resolve_test_scope_id("/app/chat_99"))
        expected_tr = self.root / "tasks" / "data" / ".test_runs" / "app_chat_99"
        self.assertEqual(scoped_tr.scoped_test_runs_dir(), expected_tr)
        self.assertEqual(scoped_tr.last_test_output_path, expected_tr / "last_test_output.txt")
        self.assertEqual(scoped_tr.last_test_run_path, expected_tr / "last_test_run.json")

    def test_test_runs_sharding_and_resolve_test_scope_id_precedence(self) -> None:
        paths = WorkspacePaths(projects_root=self.root)
        self.assertEqual(paths.TEST_RUNS_DIRNAME, ".test_runs")
        self.assertEqual(
            paths.last_test_output_path,
            self.root / "tasks" / "data" / "last_test_output.txt",
        )
        self.assertEqual(
            paths.last_test_run_path,
            self.root / "tasks" / "data" / "last_test_run.json",
        )
        self.assertEqual(paths.scoped_test_runs_dir(), self.root / "tasks" / "data")

        self.assertEqual(
            WorkspacePaths.resolve_test_scope_id("/app/chat_99", "gemx:12", 12),
            "app_chat_99",
        )
        self.assertEqual(
            WorkspacePaths.resolve_test_scope_id(None, "gemx:12", 12),
            "gemx_12",
        )
        self.assertEqual(
            WorkspacePaths.resolve_test_scope_id("", "", 12),
            "tab_12",
        )
        self.assertIsNone(WorkspacePaths.resolve_test_scope_id(None, None, None))
        self.assertIsNone(WorkspacePaths.resolve_test_scope_id("", "", False))

        scoped = paths.with_scope(WorkspacePaths.resolve_test_scope_id("/app/chat_99"))
        expected_dir = self.root / "tasks" / "data" / ".test_runs" / "app_chat_99"
        self.assertEqual(scoped.scoped_test_runs_dir(), expected_dir)
        self.assertEqual(scoped.last_test_output_path, expected_dir / "last_test_output.txt")
        self.assertEqual(scoped.last_test_run_path, expected_dir / "last_test_run.json")

class TestWorkspacePathsLegacyMomRemap(unittest.TestCase):
    """Verify Sprint 2B remap of hcip/data/meta_operations_manual.md to root AGENTS.md."""

    def test_legacy_mom_path_remaps_to_root_agents_md(self) -> None:
        import tempfile
        from pathlib import Path as _Path

        with tempfile.TemporaryDirectory() as td:
            root = _Path(td).resolve()
            (root / "hcip" / "data").mkdir(parents=True, exist_ok=True)
            paths = WorkspacePaths(projects_root=root)

            remapped, changed = paths.remap_legacy_rel_path("hcip/data/meta_operations_manual.md")
            self.assertTrue(changed)
            self.assertEqual(remapped, "AGENTS.md")

            resolved, err = paths.resolve_safe_file_target("hcip/data/meta_operations_manual.md")
            self.assertIsNone(err)
            self.assertEqual(resolved, root / "AGENTS.md")


if __name__ == "__main__":
    unittest.main()
