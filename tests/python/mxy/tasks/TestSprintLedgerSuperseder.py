"""Unit tests for mxy.tasks.SprintLedgerSuperseder and gemx_sprint supersede CLI."""

import io
import json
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

from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.SprintLedgerSuperseder import SprintLedgerSuperseder  # noqa: E402
from mxy.tasks.SprintStateLedger import SprintStateLedger  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class TestSprintLedgerSuperseder(unittest.TestCase):
    """Verify explicit supersede, continuation parent auto-supersede, and CLI."""

    def _make_store(self, tmp: str) -> SprintStateLedger:
        root = Path(tmp).resolve()
        for proj in ("core", "tasks", "chatx"):
            for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                (root / proj / sub).mkdir(parents=True, exist_ok=True)
        paths = WorkspacePaths(projects_root=root, domain_project="tasks")
        paths.ensure_dirs()
        return SprintStateLedger(paths)

    @staticmethod
    def _manifest(sprint_id: str, batch_ids: tuple[str, ...] = ("B1", "B2"), **extra: object) -> dict:
        return {
            "sprint_id": sprint_id,
            "title": f"Sprint {sprint_id}",
            "target_projects": ["tasks"],
            "batches": [
                {
                    "id": bid,
                    "title": f"Step {bid}",
                    "gear": "MED",
                    "expected_files": [f"tasks/lib/python/mxy/tasks/Mod_{bid}.py"],
                    "run_tests": True,
                    "prompt": f"Implement {bid}.",
                }
                for bid in batch_ids
            ],
            **extra,
        }

    def test_supersede_sprint_updates_ledger_and_idx(self) -> None:
        """Verify supersede_sprint updates old/new ledgers and active_sprint.json."""
        with tempfile.TemporaryDirectory() as tmp:
            store = self._make_store(tmp)
            store.register_or_update_sprint(
                self._manifest("OLD-SP"),
                session_id="gemx:11",
                tab_id=11,
                chat_scope="/app/chat_old",
            )
            store.register_or_update_sprint(
                self._manifest("NEW-SP"),
                session_id="gemx:22",
                tab_id=22,
                chat_scope="/app/chat_new",
            )

            res = SprintLedgerSuperseder.supersede_sprint(
                store, "OLD-SP", "NEW-SP", reason="Continued in clean tab."
            )
            assert res is not None
            self.assertEqual(res["status"], "SUPERSEDED")
            self.assertEqual(res["superseded_by"], "NEW-SP")
            self.assertEqual(res["superseded_reason"], "Continued in clean tab.")

            new_led = store.load_ledger("NEW-SP")
            assert new_led is not None
            self.assertIn("OLD-SP", new_led["superseded_sprint_ids"])

            idx = store.load_active_index()
            self.assertEqual(idx["sessions"]["gemx:11"]["status"], "SUPERSEDED")
            self.assertEqual(idx["chat_scopes"]["/app/chat_old"]["status"], "SUPERSEDED")
            self.assertEqual(idx["chat_scopes"]["/app/chat_new"]["status"], "RUNNING")

            with self.assertRaises(ValueError):
                SprintLedgerSuperseder.supersede_sprint(store, "NEW-SP", "NEW-SP")
            self.assertIsNone(SprintLedgerSuperseder.supersede_sprint(store, "NO-SUCH", "NEW-SP"))

    def test_resolve_parent_sprint_ids_explicit(self) -> None:
        """Verify explicit parent_sprint_id, parent_chat_scope, and @chat: supersede."""
        with tempfile.TemporaryDirectory() as tmp:
            store = self._make_store(tmp)
            store.register_or_update_sprint(
                self._manifest("PARENT-A"),
                session_id="gemx:31",
                tab_id=31,
                chat_scope="/app/c_hex_11223344",
            )
            child_a = store.register_or_update_sprint(
                self._manifest("CHILD-A", parent_sprint_id="PARENT-A"),
                session_id="gemx:32",
                tab_id=32,
                chat_scope="/app/c_child_a",
            )
            self.assertIn("PARENT-A", child_a["superseded_sprint_ids"])
            self.assertEqual((store.load_ledger("PARENT-A") or {})["status"], "SUPERSEDED")

            store.register_or_update_sprint(
                self._manifest("PARENT-CHAT"),
                session_id="gemx:41",
                tab_id=41,
                chat_scope="/u/1/app/deadbeef99",
            )
            child_chat = store.register_or_update_sprint(
                self._manifest("CHILD-CHAT", context_files=["@chat:deadbeef99"]),
                session_id="gemx:42",
                tab_id=42,
                chat_scope="/u/1/app/freshcafe1",
            )
            self.assertIn("PARENT-CHAT", child_chat["superseded_sprint_ids"])
            self.assertEqual((store.load_ledger("PARENT-CHAT") or {})["status"], "SUPERSEDED")

    def test_resolve_parent_sprint_ids_continuation(self) -> None:
        """Verify cross-tab stem/batch and remaining-tail continuations supersede parent."""
        with tempfile.TemporaryDirectory() as tmp:
            store = self._make_store(tmp)
            store.register_or_update_sprint(
                self._manifest("P0-PICKER-TEST", ("B6-prev", "B7-fmt", "B8-ver")),
                session_id="gemx:51",
                tab_id=51,
                chat_scope="/app/picker_t1",
            )
            store.mutate_batch("P0-PICKER-TEST", "mark_done", "B6-prev")

            cont = store.register_or_update_sprint(
                self._manifest("P0-PICKER-B7", ("B7-fmt", "B8-ver")),
                session_id="gemx:52",
                tab_id=52,
                chat_scope="/app/picker_t2",
            )
            self.assertIn("P0-PICKER-TEST", cont["superseded_sprint_ids"])
            parent_after = store.load_ledger("P0-PICKER-TEST")
            assert parent_after is not None
            self.assertEqual(parent_after["status"], "SUPERSEDED")
            self.assertEqual(parent_after["superseded_by"], "P0-PICKER-B7")
            idx = store.load_active_index()
            self.assertEqual(idx["chat_scopes"]["/app/picker_t1"]["status"], "SUPERSEDED")
            self.assertEqual(idx["chat_scopes"]["/app/picker_t2"]["status"], "RUNNING")

    def test_gemx_sprint_cli_supersede_command(self) -> None:
        """Verify chatx_sprint.py 'supersede OLD_ID --by NEW_ID' CLI and JSON mode."""
        with tempfile.TemporaryDirectory() as tmp:
            store = self._make_store(tmp)
            root = store.paths.projects_root
            store.register_or_update_sprint(
                self._manifest("SP-OLD-CLI"),
                session_id="gemx:61",
                tab_id=61,
                chat_scope="/app/cli_old",
            )
            store.register_or_update_sprint(
                self._manifest("SP-NEW-CLI"),
                session_id="gemx:62",
                tab_id=62,
                chat_scope="/app/cli_new",
            )

            cli_script = PROJECT_ROOT / "bin" / "chatx_sprint.py"
            proc = subprocess.run(
                [
                    sys.executable,
                    str(cli_script),
                    "--projects-root",
                    str(root),
                    "--json",
                    "supersede",
                    "SP-OLD-CLI",
                    "--by",
                    "SP-NEW-CLI",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=f"{proc.stdout}\n{proc.stderr}")
            out_obj = json.loads(proc.stdout)
            self.assertTrue(out_obj["ok"])
            self.assertEqual(out_obj["command"], "supersede")
            self.assertEqual(out_obj["ledger"]["status"], "SUPERSEDED")
            self.assertEqual(out_obj["ledger"]["superseded_by"], "SP-NEW-CLI")
            self.assertEqual(
                out_obj["matching_scopes"]["/app/cli_old"]["status"], "SUPERSEDED"
            )

            human_proc = subprocess.run(
                [
                    sys.executable,
                    str(cli_script),
                    "--projects-root",
                    str(root),
                    "status",
                    "SP-OLD-CLI",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(human_proc.returncode, 0)
            self.assertIn("[SUPERSEDED]", human_proc.stdout)
            self.assertIn("SP-NEW-CLI", human_proc.stdout)
            _ = io.StringIO

    def test_oo_granularity_bounds(self) -> None:
        """Verify SprintLedgerSuperseder and SprintStateLedger pass OO verifier."""
        verifier = OoGranularityVerifier(PROJECTS_ROOT)
        sup_src = PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "SprintLedgerSuperseder.py"
        led_src = PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "SprintStateLedger.py"
        self.assertEqual(verifier.verify_file(sup_src), [])
        self.assertEqual(verifier.verify_file(led_src), [])


if __name__ == "__main__":
    unittest.main()
