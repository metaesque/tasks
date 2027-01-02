"""Unit tests for mxy.tasks.ChatAliasStore persistence and selector matching."""

import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
for _lib in (
    PROJECT_ROOT / "lib" / "python",
    PROJECTS_ROOT / "core" / "lib" / "python",
):
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy.tasks.ChatAliasStore import ChatAliasStore  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class TestChatAliasStore(unittest.TestCase):
    """Verify atomic chat_aliases.json CRUD, reserved slugs, and tab resolution."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for req in WorkspacePaths.FORMAL_PROJECT_DIRS:
            (self.root / "tasks" / req).mkdir(parents=True, exist_ok=True)
        self.paths = WorkspacePaths(projects_root=self.root)
        self.paths.ensure_dirs()
        self.store = ChatAliasStore(self.paths)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_manageAliases_crud_and_reserved(self) -> None:
        """Verify alias set, list, reserved rejection, and unalias removal."""
        self.assertEqual(self.store.manageAliases("aliases")["aliases"], {})
        res = self.store.manageAliases(
            "alias", alias="SprintMC", chat_id="@transcript:mc_chat_9"
        )
        self.assertEqual(res["alias"], "sprintmc")
        self.assertEqual(res["entry"]["chat_id"], "mc_chat_9")
        self.assertEqual(res["entry"]["chat_scope"], "/app/mc_chat_9")
        self.assertTrue(self.store.aliasesPath().is_file())

        for bad in ("", "current", "new", "window", "9abc", "../x"):
            with self.assertRaises(ValueError):
                self.store.manageAliases("alias", alias=bad, chat_id="c1")

        rm = self.store.manageAliases("unalias", alias="sprintmc")
        self.assertTrue(rm["removed"])
        self.assertEqual(self.store.loadAliases(), {})

    def test_manageAliases_rm(self) -> None:
        """Verify 'rm' action removes persisted aliases cleanly."""
        self.store.manageAliases("set", alias="mods", chat_id="mods_42")
        self.assertTrue("mods" in self.store.loadAliases())
        rm = self.store.manageAliases("rm", alias="alias:mods")
        self.assertTrue(rm["removed"])
        self.assertEqual(rm["alias"], "mods")
        self.assertEqual(self.store.loadAliases(), {})
        rm_again = self.store.manageAliases("rm", alias="mods")
        self.assertFalse(rm_again["removed"])

    def test_validateAttachTarget(self) -> None:
        """Validate new, current, and alias:<slug> targets against reserved slugs."""
        self.assertEqual(ChatAliasStore.validateAttachTarget(None), ("new", None))
        self.assertEqual(ChatAliasStore.validateAttachTarget("NEW"), ("new", None))
        self.assertEqual(
            ChatAliasStore.validateAttachTarget("current"), ("current", None)
        )
        self.assertEqual(
            ChatAliasStore.validateAttachTarget("ALIAS:Mods-1"),
            ("alias:mods-1", None),
        )
        for bad in (123, "other", "alias:", "alias:9bad", "alias:a..b", "alias:new"):
            tgt, err = ChatAliasStore.validateAttachTarget(bad)
            self.assertIsNone(tgt)
            self.assertIsNotNone(err)

    def test_resolveTargetAlias_and_matchSwitch(self) -> None:
        """Resolve bound aliases, emit bind hint when missing, and match open tabs."""
        self.store.manageAliases("alias", alias="sprintmc", chat_id="mc_01")
        tgt, scope, tid, slug = self.store.resolveTargetAlias(
            "alias:sprintmc", None, None
        )
        self.assertEqual(
            (tgt, scope, tid, slug), ("current", "/app/mc_01", None, "sprintmc")
        )
        self.assertEqual(
            self.store.resolveTargetAlias("new", None, None),
            ("new", None, None, None),
        )
        with self.assertRaises(ValueError) as ctx:
            self.store.resolveTargetAlias("alias:missing_alias", None, None)
        self.assertTrue("alias set missing_alias" in str(ctx.exception))

        tabs = [{"tab_id": 77, "chat_scope": "/u/1/app/mc_01", "url": ""}]
        matched = self.store.matchSwitchSelector("alias:sprintmc", tabs)
        self.assertEqual(matched, (77, "/u/1/app/mc_01", "tab:77"))
        self.assertIsNone(self.store.matchSwitchSelector("#1", tabs))


if __name__ == "__main__":
    unittest.main()
