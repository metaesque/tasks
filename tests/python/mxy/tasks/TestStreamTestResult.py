"""Unit tests for mxy.tasks.StreamTestResult."""

import io
import json
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB = PROJECTS_ROOT / "core" / "lib" / "python"
for _p in (LIB_PYTHON, COMMON_LIB):
    if _p.is_dir() and str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from mxy import tasks  # noqa: E402  # StreamTestResult


class TestStreamTestResult(unittest.TestCase):
    """Verify Concise AI Mode, Verbose mode, dividers, and class_timings."""

    def test_run_suite_concise(self) -> None:
        """Defaults to Concise AI Mode emitting 1 summary line per class."""
        ticks = iter(
            [1_000_000, 1_250_000, 2_000_000, 2_109_000, 3_000_000, 3_045_000]
        )

        class TestZetaSuite(unittest.TestCase):
            def test_only_item(self) -> None:
                """Docstring must stay hidden on passing rows."""
                self.assertEqual(3 * 7, 21)

        class TestAlphaSuite(unittest.TestCase):
            def test_zeta_method(self) -> None:
                self.assertTrue(True)

            def test_beta_method(self) -> None:
                self.assertTrue(True)

        suite = unittest.TestSuite(
            [
                TestZetaSuite("test_only_item"),
                TestAlphaSuite("test_zeta_method"),
                TestAlphaSuite("test_beta_method"),
            ]
        )
        buf = io.StringIO()
        res = tasks.StreamTestResult(
            stream=buf, clock_ns=lambda: next(ticks), verbose=False
        )
        suite(res)

        lines = buf.getvalue().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertTrue(
            "AlphaSuite" in lines[0]
            and "2/2 pass" in lines[0]
            and lines[0].endswith(".")
        )
        self.assertTrue(
            "ZetaSuite" in lines[1]
            and "1/1 pass" in lines[1]
            and lines[1].endswith(".")
        )
        self.assertFalse("Docstring" in buf.getvalue())
        meta = res.to_summary_meta()
        self.assertEqual(meta["class_timings"]["AlphaSuite"], 154)
        self.assertEqual(meta["class_timings"]["ZetaSuite"], 250)

    def test_run_suite_verbose(self) -> None:
        """Emits per-class headers, Column-69 rows, and stdio in Verbose Mode."""

        class TestNoisyCase(unittest.TestCase):
            def test_prints_lines(self) -> None:
                print("first captured stdout")
                sys.stderr.write("second captured stderr\n")

        suite_quiet = unittest.defaultTestLoader.loadTestsFromTestCase(TestNoisyCase)
        quiet_buf = io.StringIO()
        with mock.patch.dict("os.environ", {"WMC_TEST_VERBOSE": "0"}, clear=False):
            res_quiet = tasks.StreamTestResult.run_suite(
                suite_quiet, stream=quiet_buf, buffer=True
            )
        self.assertTrue(res_quiet.wasSuccessful())
        q_lines = quiet_buf.getvalue().splitlines()
        self.assertEqual(len(q_lines), 1)
        self.assertTrue("NoisyCase" in q_lines[0] and "1/1 pass" in q_lines[0])
        self.assertFalse("first captured stdout" in quiet_buf.getvalue())

        suite_verbose = unittest.defaultTestLoader.loadTestsFromTestCase(
            TestNoisyCase
        )
        verbose_buf = io.StringIO()
        with mock.patch.dict("os.environ", {"WMC_TEST_VERBOSE": "1"}, clear=False):
            res_verb = tasks.StreamTestResult.run_suite(
                suite_verbose, stream=verbose_buf, buffer=True
            )
        self.assertTrue(res_verb.wasSuccessful())
        v_lines = verbose_buf.getvalue().splitlines()
        self.assertEqual(v_lines[0], "NoisyCase")
        self.assertTrue(v_lines[1].startswith("  prints_lines "))
        self.assertEqual(v_lines[2], "-" * 80)
        self.assertTrue(" | first captured stdout" in v_lines)
        self.assertTrue(" | second captured stderr" in v_lines)
        self.assertEqual(v_lines[-1], "-" * 80)

    def test_addError_concise(self) -> None:
        """Emits concise failure summary plus full tracebacks and stdio."""

        class TestFailingCase(unittest.TestCase):
            def test_assert_mismatch(self) -> None:
                print("context before failure")
                self.assertEqual("expected_tok", "actual_tok")

            def test_subprocess_boom(self) -> None:
                raise subprocess.CalledProcessError(
                    returncode=1,
                    cmd=["node", "test.js"],
                    output="TAP version 13\nnot ok 1 - broken\n",
                    stderr="ReferenceError: missingVar is not defined\n",
                )

        buf = io.StringIO()
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(TestFailingCase)
        res = tasks.StreamTestResult.run_suite(
            suite, stream=buf, buffer=True, verbose=False
        )
        self.assertFalse(res.wasSuccessful())
        out = buf.getvalue()
        lines = out.splitlines()
        self.assertTrue("FailingCase" in lines[0] and "0/2 pass 2F" in lines[0])
        self.assertTrue("-" * 80 in lines)
        self.assertTrue(" | context before failure" in lines)
        self.assertTrue("FAIL: FailingCase.assert_mismatch" in lines)
        self.assertTrue("AssertionError: 'expected_tok' != 'actual_tok'" in lines)
        self.assertTrue("ERROR: FailingCase.subprocess_boom" in lines)
        self.assertTrue("[CalledProcessError stderr]" in lines)
        self.assertTrue("ReferenceError: missingVar is not defined" in lines)
        self.assertTrue("[CalledProcessError stdout]" in lines)
        self.assertTrue("not ok 1 - broken" in lines)

    def test_addSubTest_hooks(self) -> None:
        """Handles setUpClass errors, skips, subtests, and class_timings."""

        class TestMixedHooks(unittest.TestCase):
            @unittest.skip("deferred")
            def test_skipped_item(self) -> None:
                pass

            def test_subtest_item(self) -> None:
                for val in (1, 2):
                    with self.subTest(val=val):
                        self.assertEqual(val, 1)

        class TestBrokenSetup(unittest.TestCase):
            @classmethod
            def setUpClass(cls) -> None:
                raise ValueError("setup_class_exploded")

            def test_unreachable(self) -> None:
                pass

        buf = io.StringIO()
        suite = unittest.TestSuite(
            [
                unittest.defaultTestLoader.loadTestsFromTestCase(TestMixedHooks),
                unittest.defaultTestLoader.loadTestsFromTestCase(TestBrokenSetup),
            ]
        )
        res = tasks.StreamTestResult.run_suite(
            suite,
            stream=buf,
            buffer=True,
            meta_prefix="__WMC_META__:",
            verbose=False,
        )
        self.assertFalse(res.wasSuccessful())
        out = buf.getvalue()
        lines = out.splitlines()
        self.assertTrue("BrokenSetup" in lines[0] and "0/1 pass 1F" in lines[0])
        self.assertTrue("setup_class_exploded" in out)
        self.assertTrue(
            any("MixedHooks" in ln and "0/2 pass 1F 1s" in ln for ln in lines)
        )

        meta_line = [ln for ln in lines if ln.startswith("__WMC_META__:")][0]
        meta = json.loads(meta_line.split("__WMC_META__:", 1)[1])
        self.assertEqual(meta["skipped"], 1)
        self.assertGreaterEqual(meta["failed"], 2)
        self.assertTrue("MixedHooks" in meta["class_timings"])


if __name__ == "__main__":
    unittest.main()
