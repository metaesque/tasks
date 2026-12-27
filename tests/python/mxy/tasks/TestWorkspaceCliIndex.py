"""Unit tests for WorkspaceCliIndex."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from mxy import tasks  # WorkspaceCliIndex

SAMPLE_WORKSPACE_CLI = """# MetaClaw Workspace CLI & Make Reference

## 1. Installed CLI Wrappers (env/bin/metaxy & bin/)

- **sprint:** default: todo/bin/gemx_sprint.py
- **qs:** default: qs/bin/qs_takeout.py | subcommands: web=qs/bin/qs_web.py
- **chelax:** subcommands: status=todo/bin/wmc_services.py (prepends: diagnose), sprint=todo/bin/chelax_sprint.py
- **wmc:** subcommands: sprint=todo/bin/gemx_sprint.py, test=todo/bin/run_tests.py

## 2. Workspace Root & Shared Make Targets

- **make test**
- **make verify**
- **Per-Project Shared (.Makefile.inherit):** make -C PROJECT {help, test, build}

## Project: todo (todo/docs/CLI.md)

- **Project Make Targets:** status, net-doctor, chrome, sprint-digest, rfq-sync-%*

### todo/bin/gemx_sprint.py

- **Summary:** Zero-CWD CLI to inspect sprint ledgers.
- **Invoke:** python3 todo/bin/gemx_sprint.py
- **Subcommands:** list, status, digest
- **Flags:** --days N, --since YYYY-MM-DD, -n, --write

### todo/bin/run_tests.py

- **Summary:** Zero-CWD parallel unit test runner.
- **Invoke:** python3 todo/bin/run_tests.py
- **Flags:** --affected REL_PATH, --slowest N

### todo/bin/net_doctor.py

- **Summary:** Zero-CWD VPN and Tailscale preflight doctor.
- **Invoke:** python3 todo/bin/net_doctor.py
- **Flags:** --write-pac, --json
"""


class TestWorkspaceCliIndex(unittest.TestCase):
    """Tests WORKSPACE_CLI.md parsing and sprint command resolution."""

    def test_fromText_sections(self) -> None:
        """Parses wrappers, root/shared Make targets, and project scripts."""
        idx = tasks.WorkspaceCliIndex.fromText(SAMPLE_WORKSPACE_CLI)
        self.assertEqual(idx.wrappers["sprint"]["default"], "todo/bin/gemx_sprint.py")
        self.assertEqual(
            idx.wrappers["chelax"]["subcommands"]["status"]["prepends"],
            "diagnose",
        )
        self.assertIn("verify", idx.root_make)
        self.assertIn("build", idx.shared_make)
        self.assertIn("net-doctor", idx.projectTargets("todo"))
        entry = idx.scriptEntry("todo/bin/run_tests.py")
        self.assertIsNotNone(entry)
        self.assertEqual(entry["invoke"], "python3 todo/bin/run_tests.py")

    def test_fromRoot_missing(self) -> None:
        """Returns an empty index cleanly when WORKSPACE_CLI.md is absent."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            idx = tasks.WorkspaceCliIndex.fromRoot(root)
            self.assertEqual(idx.wrappers, {})
            self.assertEqual(idx.root_make, [])
            self.assertEqual(idx.source_path, root / "WORKSPACE_CLI.md")

    def test_fromRoot_loads(self) -> None:
        """Loads WORKSPACE_CLI.md from a resolved temporary workspace root."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "WORKSPACE_CLI.md").write_text(SAMPLE_WORKSPACE_CLI, "utf-8")
            idx = tasks.WorkspaceCliIndex.fromRoot(root)
            self.assertEqual(idx.preferredInvocation("todo/bin/gemx_sprint.py"), "sprint")

    def test_preferredInvocation_priority(self) -> None:
        """Prefers dedicated short wrapper over wmc and raw python3 Invoke."""
        idx = tasks.WorkspaceCliIndex.fromText(SAMPLE_WORKSPACE_CLI)
        self.assertEqual(idx.preferredInvocation("todo/bin/gemx_sprint.py"), "sprint")
        self.assertEqual(idx.preferredInvocation("todo/bin/run_tests.py"), "wmc test")
        self.assertEqual(
            idx.preferredInvocation("todo/bin/net_doctor.py"),
            "python3 todo/bin/net_doctor.py",
        )
        self.assertIsNone(idx.preferredInvocation("todo/bin/unknown_cli.py"))

    def test_cleanCommand_backticks(self) -> None:
        """Strips backticks, leading shell prompt, and extra whitespace."""
        raw = "$ " + chr(96) + "make -C todo   sprint-digest" + chr(96)
        self.assertEqual(
            tasks.WorkspaceCliIndex.cleanCommand(raw),
            "make -C todo sprint-digest",
        )

    def test_matchCommands_manual(self) -> None:
        """Splits chained manual_actions and strips backticks cleanly."""
        idx = tasks.WorkspaceCliIndex.fromText(SAMPLE_WORKSPACE_CLI)
        bt = chr(96)
        cmds = idx.matchCommands(
            target_projects=["todo"],
            manual_actions=[
                {"command": f"{bt}make -C todo sprint-digest{bt} && sprint digest -n 5"}
            ],
        )
        self.assertEqual(cmds, ["make -C todo sprint-digest", "sprint digest -n 5"])
        self.assertTrue(all(bt not in c for c in cmds))

    def test_matchCommands_make(self) -> None:
        """Resolves explicit make invocations and specific project targets."""
        idx = tasks.WorkspaceCliIndex.fromText(SAMPLE_WORKSPACE_CLI)
        changelog = (
            "Added net-doctor target, make -C todo rfq-sync-hcip, "
            "and make verify gate. Mentions status without make."
        )
        cmds = idx.matchCommands(
            target_projects=["todo"],
            expected_files=["todo/Makefile"],
            changelog_text=changelog,
        )
        self.assertIn("make -C todo rfq-sync-hcip", cmds)
        self.assertIn("make verify", cmds)
        self.assertIn("make -C todo net-doctor", cmds)
        self.assertNotIn("make -C todo status", cmds)

    def test_matchCommands_scripts(self) -> None:
        """Resolves bin scripts from expected_files and changelog flags."""
        idx = tasks.WorkspaceCliIndex.fromText(SAMPLE_WORKSPACE_CLI)
        cmds = idx.matchCommands(
            target_projects=["todo"],
            expected_files=["todo/bin/net_doctor.py"],
            changelog_text="Wired run_tests.py --affected and gemx_sprint.py digest.",
        )
        self.assertIn("python3 todo/bin/net_doctor.py", cmds)
        self.assertIn("wmc test --affected", cmds)
        self.assertIn("sprint digest", cmds)

    def test_flow_dedupAndCap(self) -> None:
        """Deduplicates repeated commands and honors max_commands ceiling."""
        idx = tasks.WorkspaceCliIndex.fromText(SAMPLE_WORKSPACE_CLI)
        cmds = idx.matchCommands(
            target_projects=["todo"],
            expected_files=["todo/bin/gemx_sprint.py", "todo/bin/run_tests.py"],
            changelog_text="Added sprint-digest and net-doctor via net_doctor.py.",
            manual_actions=[{"command": "sprint"}, {"command": "make -C todo sprint-digest"}],
            max_commands=3,
        )
        self.assertEqual(len(cmds), 3)
        self.assertEqual(len(set(cmds)), 3)
        self.assertEqual(cmds[0], "sprint")


if __name__ == "__main__":
    unittest.main()
