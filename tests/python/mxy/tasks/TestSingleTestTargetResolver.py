"""Unit tests for mxy.tasks.SingleTestTargetResolver target and path lookup."""

import os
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

from mxy import tasks  # noqa: E402  # SingleTestTargetResolver


class TestSingleTestTargetResolver(unittest.TestCase):
    """Verifies TestClass/file auto-discovery, sibling PYTHONPATH, and -k regex."""

    def setUp(self) -> None:
        """Create isolated synthetic workspace with multi-project Python/JS tests."""
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for proj in ("core", "tasks", "qs", "mail", "audio", "chatx"):
            for sub in tasks.WorkspacePaths.FORMAL_PROJECT_DIRS:
                (self.root / proj / sub).mkdir(parents=True, exist_ok=True)
            if proj != "chatx":
                (self.root / proj / "lib" / "python" / "mxy" / proj).mkdir(
                    parents=True, exist_ok=True
                )

        self.todo_test = (
            self.root
            / "tasks"
            / "tests"
            / "python"
            / "mxy"
            / "tasks"
            / "TestBridgeRouter.py"
        )
        self.todo_test.parent.mkdir(parents=True, exist_ok=True)
        self.todo_test.write_text(
            "import unittest\n\n"
            "class TestBridgeRouter(unittest.TestCase):\n"
            "    def test_route_ok(self) -> None:\n"
            "        self.assertTrue(True)\n\n"
            "class TestNestedExtraRouter(unittest.TestCase):\n"
            "    def test_extra_ok(self) -> None:\n"
            "        self.assertTrue(True)\n",
            encoding="utf-8",
        )

        self.qs_test = (
            self.root / "qs" / "tests" / "python" / "mxy" / "qs" / "TestChatMirror.py"
        )
        self.qs_test.parent.mkdir(parents=True, exist_ok=True)
        self.qs_test.write_text(
            "import unittest\n"
            "class TestChatMirror(unittest.TestCase):\n"
            "    def test_mirror(self) -> None:\n"
            "        self.assertEqual(1, 1)\n",
            encoding="utf-8",
        )

        self.gemx_test = (
            self.root
            / "chatx"
            / "tests"
            / "javascript"
            / "mxy"
            / "chatx"
            / "TestHudRail.js"
        )
        self.gemx_test.parent.mkdir(parents=True, exist_ok=True)
        self.gemx_test.write_text(
            "import test from 'node:test';\ntest('rail', () => {});\n",
            encoding="utf-8",
        )
        self.resolver = tasks.SingleTestTargetResolver(self.root)

    def tearDown(self) -> None:
        """Clean up isolated temporary workspace directory."""
        self.tmp.cleanup()

    def test_validateKeywordRegex_valid_and_bad(self) -> None:
        """Compiles valid -k regexes, returns None on empty, and rejects bad syntax."""
        self.assertIsNone(tasks.SingleTestTargetResolver.validateKeywordRegex(None))
        self.assertIsNone(tasks.SingleTestTargetResolver.validate_keyword_regex("   "))

        pat = tasks.SingleTestTargetResolver.validateKeywordRegex("archive_(chat|turn)")
        self.assertIsNotNone(pat)
        assert pat is not None
        self.assertIsNotNone(pat.search("test_handle_archive_turn"))
        self.assertIsNone(pat.search("test_ping"))

        with self.assertRaises(ValueError):
            tasks.SingleTestTargetResolver.validateKeywordRegex("[unclosed_group")

    def test_filterTestCaseNames_regex_matching(self) -> None:
        """Filters unittest method names against bare method or Class.method regex."""
        methods = ["test_alpha_one", "test_alpha_two", "test_beta_flow"]
        self.assertEqual(
            tasks.SingleTestTargetResolver.filterTestCaseNames(methods, None),
            methods,
        )
        self.assertEqual(
            tasks.SingleTestTargetResolver.filterTestCaseNames(methods, "alpha_.*two$"),
            ["test_alpha_two"],
        )
        self.assertEqual(
            tasks.SingleTestTargetResolver.filter_test_case_names(
                methods,
                r"TestWidget\.test_beta",
                class_qualname="TestWidget",
            ),
            ["test_beta_flow"],
        )

    def test_buildSiblingPythonpaths_order(self) -> None:
        """Orders active project first, then common, todo, qs, rfq, and audiox."""
        paths = self.resolver.buildSiblingPythonpaths(
            proj="qs", extra_paths=["/custom/tail"]
        )
        expected_prefix = [
            str((self.root / "qs" / "lib" / "python").resolve()),
            str((self.root / "core" / "lib" / "python").resolve()),
            str((self.root / "tasks" / "lib" / "python").resolve()),
            str((self.root / "mail" / "lib" / "python").resolve()),
            str((self.root / "audio" / "lib" / "python").resolve()),
        ]
        self.assertEqual(paths[:5], expected_prefix)
        self.assertEqual(paths[-1], "/custom/tail")

        env = self.resolver.buildPythonpathEnv(
            "tasks", base_env={"PYTHONPATH": "/legacy/py"}
        )
        env_parts = env["PYTHONPATH"].split(os.pathsep)
        self.assertEqual(
            env_parts[0], str((self.root / "tasks" / "lib" / "python").resolve())
        )
        self.assertIn(
            str((self.root / "qs" / "lib" / "python").resolve()), env_parts
        )
        self.assertEqual(env_parts[-1], "/legacy/py")

    def test_resolveTargets_projects_and_paths(self) -> None:
        """Resolves project slugs, relative/absolute file paths, and ::ClassName."""
        all_res = self.resolver.resolveTargets(all_projects=True)
        self.assertTrue(all_res["ok"])
        self.assertEqual(
            all_res["projects"],
            ["audio", "chatx", "core", "mail", "qs", "tasks"],
        )
        self.assertTrue(all(s["full_project"] for s in all_res["project_specs"]))

        mixed = self.resolver.resolve_targets(
            [
                "tasks/tests/python/mxy/tasks/TestBridgeRouter.py::TestNestedExtraRouter",
                str(self.gemx_test),
                "qs",
            ]
        )
        self.assertTrue(mixed["ok"])
        self.assertEqual(mixed["projects"], ["tasks", "chatx", "qs"])
        by_proj = {s["project"]: s for s in mixed["project_specs"]}

        self.assertFalse(by_proj["tasks"]["full_project"])
        self.assertEqual(
            by_proj["tasks"]["only_py_targets"],
            [f"{self.todo_test}::TestNestedExtraRouter"],
        )
        self.assertEqual(by_proj["tasks"]["only_js_targets"], [])

        self.assertFalse(by_proj["chatx"]["full_project"])
        self.assertEqual(by_proj["chatx"]["only_py_targets"], [])
        self.assertEqual(by_proj["chatx"]["only_js_targets"], [str(self.gemx_test)])

        self.assertTrue(by_proj["qs"]["full_project"])
        self.assertIsNone(by_proj["qs"]["only_py_targets"])

    def test_resolveTargets_bare_class_lookup(self) -> None:
        """Discovers owning project from bare TestClass, inner AST class, or stem."""
        res = self.resolver.resolveTargets(
            ["TestChatMirror", "TestHudRail", "TestNestedExtraRouter"]
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["projects"], ["qs", "chatx", "tasks"])
        by_proj = {s["project"]: s for s in res["project_specs"]}
        self.assertEqual(by_proj["qs"]["only_py_targets"], [str(self.qs_test)])
        self.assertEqual(by_proj["chatx"]["only_js_targets"], [str(self.gemx_test)])
        self.assertEqual(
            by_proj["tasks"]["only_py_targets"],
            [f"{self.todo_test}::TestNestedExtraRouter"],
        )

        miss = self.resolver.resolveTargets(["TestDoesNotExistAnywhere"])
        self.assertFalse(miss["ok"])
        self.assertEqual(miss["unmatched"], ["TestDoesNotExistAnywhere"])

    def test_flow_oo_and_orw_style_bounds(self) -> None:
        """Verifies SingleTestTargetResolver and 1:1 test pass OO and style gates."""
        lib_file = (
            PROJECT_ROOT
            / "lib"
            / "python"
            / "mxy"
            / "tasks"
            / "SingleTestTargetResolver.py"
        )
        test_file = Path(__file__).resolve()
        oo_verifier = tasks.OoGranularityVerifier(PROJECTS_ROOT)
        self.assertEqual(oo_verifier.verify_file(lib_file), [])
        self.assertEqual(oo_verifier.verify_file(test_file), [])

        style_verifier = tasks.OrwStyleVerifier(PROJECTS_ROOT)
        self.assertEqual(style_verifier.verify_file(lib_file), [])
        self.assertEqual(style_verifier.verify_file(test_file), [])


if __name__ == "__main__":
    unittest.main()
