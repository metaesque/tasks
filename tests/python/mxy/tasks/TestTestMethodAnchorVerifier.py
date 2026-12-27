"""Unit tests for mxy.tasks.TestMethodAnchorVerifier AST test gates."""

import ast
import json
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
from mxy.tasks.TestMethodAnchorVerifier import TestMethodAnchorVerifier  # noqa: E402


class TestTestMethodAnchorVerifier(unittest.TestCase):
    """Verify no-op assertion checks and single-SUT AST naming gates."""

    def test_is_test_file_path_lib(self) -> None:
        """Verify lib/ and ext/ modules named Test* are not treated as tests."""
        self.assertFalse(
            TestMethodAnchorVerifier.is_test_file_path(
                "tasks/lib/python/mxy/tasks/TestMethodAnchorVerifier.py"
            )
        )
        self.assertFalse(
            TestMethodAnchorVerifier.is_test_file_path(
                "chatx/ext/TestBootstrapHelper.js"
            )
        )
        self.assertTrue(
            TestMethodAnchorVerifier.is_test_file_path(
                "tasks/tests/python/mxy/tasks/TestTestMethodAnchorVerifier.py"
            )
        )
        self.assertTrue(
            TestMethodAnchorVerifier.is_test_file_path(
                "core/tests/javascript/mxy/core/chromex/TestWorkerTimer.js"
            )
        )

    def test_has_meaningful_assertion_noop(self) -> None:
        """Verify empty, call-only, and constant-tautology test bodies fail closed."""
        src = (
            "def test_pass():\n    pass\n"
            "def test_doc():\n    '''Only a docstring.'''\n"
            "def test_call_only():\n    compute_value(42)\n"
            "def test_assert_true():\n    assert True\n"
            "def test_assert_eq_const(self):\n    self.assertEqual(1, 1)\n"
            "def test_assert_true_const(self):\n    self.assertTrue(True, msg='ok')\n"
        )
        tree = ast.parse(src)
        for fn_node in tree.body:
            with self.subTest(name=getattr(fn_node, "name", "")):
                self.assertFalse(TestMethodAnchorVerifier.has_meaningful_assertion(fn_node))

    def test_has_meaningful_assertion_real(self) -> None:
        """Verify unittest, assert, assertRaises, mock, and helper assertions pass."""
        src = (
            "class SampleSuite:\n"
            "    def _check_pair(self, got):\n"
            "        self.assertEqual(got, 7)\n"
            "    def test_helper_call(self):\n"
            "        self._check_pair(compute())\n"
            "    def test_raises_ctx(self):\n"
            "        with self.assertRaises(ValueError):\n"
            "            parse_bad()\n"
            "    def test_mock_zero_arg(self):\n"
            "        spy.assert_called_once()\n"
            "    def test_explicit_fail(self):\n"
            "        self.fail('unreachable')\n"
            "    def test_bare_assert(self):\n"
            "        assert compute() == 3\n"
        )
        cls_node = ast.parse(src).body[0]
        assert isinstance(cls_node, ast.ClassDef)
        helpers = {
            f"self.{m.name}": m
            for m in cls_node.body
            if isinstance(m, ast.FunctionDef) and not m.name.startswith("test_")
        }
        for m in cls_node.body:
            if isinstance(m, ast.FunctionDef) and m.name.startswith("test_"):
                with self.subTest(name=m.name):
                    self.assertTrue(
                        TestMethodAnchorVerifier.has_meaningful_assertion(m, helpers)
                    )

    def test_inspect_candidate_deltas_legacy(self) -> None:
        """Verify unchanged baseline no-op methods pass while new stubs fail."""
        rel_p = "tasks/tests/python/mxy/tasks/TestWidget.py"
        baseline = (
            "import unittest\n\n"
            "class TestWidget(unittest.TestCase):\n"
            "    def test_legacy_stub(self) -> None:\n"
            "        pass\n"
        )
        cand_clean = baseline + (
            "    def test_added_clean(self) -> None:\n"
            "        self.assertEqual(len([1, 2]), 2)\n"
        )
        self.assertEqual(
            TestMethodAnchorVerifier.inspect_candidate_deltas(
                rel_p, cand_clean, baseline_source=baseline
            ),
            [],
        )
        cand_noop = cand_clean + (
            "    def test_added_noop(self) -> None:\n"
            "        run_without_assert()\n"
        )
        violations = TestMethodAnchorVerifier.inspect_candidate_deltas(
            rel_p, cand_noop, baseline_source=baseline
        )
        self.assertEqual(len(violations), 1)
        self.assertEqual(violations[0]["code"], "NOOP_TEST_METHOD")
        self.assertEqual(violations[0]["symbol"], "TestWidget.test_added_noop")

    def test_inspect_js_source_empty(self) -> None:
        """Verify empty JS test(...) callbacks fail while non-empty tests pass."""
        rel_js = "chatx/tests/javascript/mxy/chatx/TestSample.js"
        js_src = (
            "import test from 'node:test';\n"
            "import assert from 'node:assert/strict';\n"
            "test('real check', () => { assert.equal(1 + 1, 2); });\n"
            "test('empty stub', () => { /* nothing */ });\n"
        )
        violations = TestMethodAnchorVerifier.inspect_js_source(rel_js, js_src)
        self.assertEqual(len(violations), 1)
        self.assertIn("empty stub", violations[0]["symbol"])

    def test_format_error_message(self) -> None:
        """Verify error formatting summarizes single and multi violations cleanly."""
        self.assertIsNone(TestMethodAnchorVerifier.format_error_message([]))
        sample_v = TestMethodAnchorVerifier.inspect_python_source(
            "tasks/tests/python/mxy/tasks/TestStub.py",
            "class TestStub:\n    def test_one(self):\n        pass\n"
            "    def test_two(self):\n        pass\n",
        )
        msg = TestMethodAnchorVerifier.format_error_message(sample_v)
        self.assertIsNotNone(msg)
        assert msg is not None
        self.assertIn("NOOP_TEST_METHOD", msg)
        self.assertIn("(+1 more)", msg)

    def test_is_single_sut_enabled_manifest(self) -> None:
        """Verify project.json top-level, style, opt-out, and explicit overrides."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            for proj, payload in (
                ("alpha", {"single_sut_tests": True}),
                ("beta", {"style": {"single_sut_tests": True}}),
                ("gamma", {"style": {"single_sut_tests": False}}),
            ):
                pdir = root / proj
                pdir.mkdir(parents=True, exist_ok=True)
                (pdir / "project.json").write_text(
                    json.dumps(payload), encoding="utf-8"
                )
            self.assertTrue(
                TestMethodAnchorVerifier.is_single_sut_enabled(
                    "alpha/tests/python/mxy/alpha/TestFoo.py", projects_root=root
                )
            )
            self.assertTrue(
                TestMethodAnchorVerifier.is_single_sut_enabled(
                    "beta/tests/python/mxy/beta/TestFoo.py", projects_root=root
                )
            )
            self.assertFalse(
                TestMethodAnchorVerifier.is_single_sut_enabled(
                    "gamma/tests/python/mxy/gamma/TestFoo.py", projects_root=root
                )
            )
            self.assertTrue(
                TestMethodAnchorVerifier.is_single_sut_enabled(
                    "gamma/tests/python/mxy/gamma/TestFoo.py",
                    projects_root=root,
                    single_sut_tests=True,
                )
            )
            self.assertFalse(
                TestMethodAnchorVerifier.is_single_sut_enabled(
                    "alpha/tests/python/mxy/alpha/TestFoo.py",
                    projects_root=root,
                    single_sut_tests=False,
                )
            )

    def test_inspect_python_source_multi(self) -> None:
        """Verify strict single-SUT mode rejects '_and_' and permits test_flow_*."""
        rel_p = "alpha/tests/python/mxy/alpha/TestParser.py"
        src = (
            "class TestParser:\n"
            "    def test_parse_and_render(self):\n"
            "        self.assertEqual(len('ab'), 2)\n"
            "    def test_flow_parse_and_render(self):\n"
            "        self.assertEqual(len('ab'), 2)\n"
        )
        violations = TestMethodAnchorVerifier.inspect_python_source(
            rel_p, src, single_sut_tests=True, sut_methods=["parse", "render"]
        )
        self.assertEqual(len(violations), 1)
        self.assertEqual(violations[0]["code"], "MULTI_METHOD_TEST_NAME")
        self.assertIn("test_flow_<scenario>", violations[0]["message"])

    def test_inspect_python_source_suffix(self) -> None:
        """Verify matched SUT anchors allow exact or <=12-char single-word suffix."""
        rel_p = "alpha/tests/python/mxy/alpha/TestCodec.py"
        src = (
            "class TestCodec:\n"
            "    def test_parseJson(self):\n"
            "        self.assertEqual(len('a'), 1)\n"
            "    def test_parse_json_empty(self):\n"
            "        self.assertEqual(len('a'), 1)\n"
            "    def test_parseJson_twelvechars1(self):\n"
            "        self.assertEqual(len('a'), 1)\n"
            "    def test_parseJson_two_words(self):\n"
            "        self.assertEqual(len('a'), 1)\n"
            "    def test_parse_json_thirteenchars(self):\n"
            "        self.assertEqual(len('a'), 1)\n"
        )
        violations = TestMethodAnchorVerifier.inspect_python_source(
            rel_p, src, single_sut_tests=True, sut_methods=["parseJson"]
        )
        self.assertEqual(len(violations), 2)
        syms = [v["symbol"] for v in violations]
        self.assertEqual(
            syms,
            [
                "TestCodec.test_parseJson_two_words",
                "TestCodec.test_parse_json_thirteenchars",
            ],
        )
        for viol in violations:
            self.assertEqual(viol["code"], "SINGLE_SUT_SUFFIX_INVALID")
            self.assertIn("<= 12-char", viol["message"])

    def test_inspect_candidate_deltas_optin(self) -> None:
        """Verify project.json opt-in resolves 1:1 SUT mirrors and skips baseline."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "demo").mkdir(parents=True, exist_ok=True)
            (root / "demo" / "project.json").write_text(
                json.dumps({"single_sut_tests": True}), encoding="utf-8"
            )
            sut_file = root / "demo" / "lib" / "python" / "mxy" / "demo" / "Calc.py"
            sut_file.parent.mkdir(parents=True, exist_ok=True)
            sut_file.write_text(
                "class Calc:\n"
                "    def computeTotal(self, x):\n"
                "        return x + 1\n",
                encoding="utf-8",
            )
            rel_t = "demo/tests/python/mxy/demo/TestCalc.py"
            baseline = (
                "class TestCalc:\n"
                "    def test_legacy_and_old(self):\n"
                "        self.assertEqual(len('x'), 1)\n"
            )
            cand_ok = baseline + (
                "    def test_computeTotal_zero(self):\n"
                "        self.assertEqual(len('x'), 1)\n"
            )
            self.assertEqual(
                TestMethodAnchorVerifier.inspect_candidate_deltas(
                    rel_t, cand_ok, baseline_source=baseline, projects_root=root
                ),
                [],
            )
            cand_bad = cand_ok + (
                "    def test_compute_total_too_many_words(self):\n"
                "        self.assertEqual(len('x'), 1)\n"
            )
            viols = TestMethodAnchorVerifier.inspect_candidate_deltas(
                rel_t, cand_bad, baseline_source=baseline, projects_root=root
            )
            self.assertEqual(len(viols), 1)
            self.assertEqual(viols[0]["code"], "SINGLE_SUT_SUFFIX_INVALID")

        src_path = (
            PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "TestMethodAnchorVerifier.py"
        )
        self.assertEqual(OoGranularityVerifier(PROJECTS_ROOT).verify_file(src_path), [])


if __name__ == "__main__":
    unittest.main()
