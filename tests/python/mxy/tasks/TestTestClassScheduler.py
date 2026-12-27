"""Unit tests for mxy.tasks.TestClassScheduler."""

import importlib
import sys
import tempfile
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

from mxy import tasks  # noqa: E402  # OoGranularityVerifier, OrwStyleVerifier

_SCHED = importlib.import_module("mxy.tasks.TestClassScheduler").TestClassScheduler


class TestTestClassScheduler(unittest.TestCase):
    """Verify atomic class discovery, warm LPT sharding, JS shards, caching, and concise lines."""

    def test_isConciseMode_env(self) -> None:
        """Defaults to Concise AI Mode unless verbose flag or WMC_TEST_VERBOSE is set."""
        sched = _SCHED
        self.assertTrue(sched.isConciseMode(verbose=None, environ={}))
        self.assertTrue(sched.isConciseMode(verbose=False, environ={"WMC_TEST_VERBOSE": "1"}))
        self.assertFalse(sched.isConciseMode(verbose=True, environ={}))
        self.assertFalse(sched.isConciseMode(verbose=None, environ={"WMC_TEST_VERBOSE": "1"}))

    def test_computeWorkerBudget_range(self) -> None:
        """Allocates 5-to-10 workers for multi-class suites and respects explicit overrides."""
        sched = _SCHED
        with mock.patch("os.cpu_count", return_value=8):
            self.assertEqual(sched.computeWorkerBudget(24, environ={}), 8)
            self.assertEqual(sched.computeWorkerBudget(3, environ={}), 3)
            self.assertEqual(
                sched.computeWorkerBudget(24, environ={"WMC_TEST_WORKERS": "6"}), 6
            )
            self.assertEqual(
                sched.computeWorkerBudget(
                    24, environ={"WMC_TEST_WORKERS": "2", "WMC_SUITE_AUTO_WORKERS": "1"}
                ),
                8,
            )
        with mock.patch("os.cpu_count", return_value=2):
            self.assertEqual(sched.computeWorkerBudget(12, environ={}), 5)
        with mock.patch("os.cpu_count", return_value=32):
            self.assertEqual(sched.computeWorkerBudget(40, environ={}), 10)

    def test_discoverPythonClasses_atomic(self) -> None:
        """Expands multi-class Test*.py files into atomic TestFile.py::ClassName targets."""
        sched = _SCHED
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            f_path = root / "TestMulti.py"
            f_path.write_text(
                "import unittest\n"
                "class _Helper:\n"
                "    pass\n"
                "class TestAlpha(unittest.TestCase):\n"
                "    def test_one(self): pass\n"
                "class TestBeta(unittest.TestCase):\n"
                "    def test_two(self): pass\n",
                encoding="utf-8",
            )
            units = sched.discoverPythonClasses([f_path])
            names = [u for u, _ in units]
            self.assertEqual(names, [f"{f_path}::TestAlpha", f"{f_path}::TestBeta"])

    def test_cacheKeyForTarget_rel(self) -> None:
        """Normalizes workspace-relative Python class and JS file targets into cache keys."""
        sched = _SCHED
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            py_f = root / "tasks" / "tests" / "python" / "mxy" / "tasks" / "TestAlpha.py"
            py_f.parent.mkdir(parents=True, exist_ok=True)
            py_f.write_text("", encoding="utf-8")
            self.assertEqual(
                sched.cacheKeyForTarget(f"{py_f}::TestAlpha", projects_root=root),
                "tasks/tests/python/mxy/tasks/TestAlpha.py::TestAlpha",
            )
            js_f = root / "chatx" / "tests" / "javascript" / "mxy" / "chatx" / "TestHud.js"
            js_f.parent.mkdir(parents=True, exist_ok=True)
            js_f.write_text("", encoding="utf-8")
            self.assertEqual(
                sched.cacheKeyForTarget(js_f, projects_root=root),
                "chatx/tests/javascript/mxy/chatx/TestHud.js",
            )

    def test_scheduleLptShards_timings(self) -> None:
        """Orders atomic classes descending by cached durations and balances shards."""
        sched = _SCHED
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            files = []
            for idx, name in enumerate(("Slow", "MedA", "MedB", "FastA", "FastB", "FastC")):
                fp = root / f"Test{name}.py"
                fp.write_text(
                    f"import unittest\nclass Test{name}(unittest.TestCase):\n"
                    f"    def test_ok_{idx}(self): pass\n",
                    encoding="utf-8",
                )
                files.append(fp)
            timings = {
                "TestSlow.py::TestSlow": 900_000,
                "TestMedA.py::TestMedA": 300_000,
                "TestMedB.py::TestMedB": 280_000,
                "TestFastA.py::TestFastA": 20_000,
                "TestFastB.py::TestFastB": 15_000,
                "TestFastC.py::TestFastC": 10_000,
            }
            shards = sched.scheduleLptShards(
                files, projects_root=root, timings_us=timings, max_workers=3, environ={}
            )
            self.assertEqual(len(shards), 3)
            self.assertEqual(shards[0][0], f"{root / 'TestSlow.py'}::TestSlow")
            flat = [item for shard in shards for item in shard]
            self.assertEqual(len(flat), 6)
            self.assertEqual(len(shards[0]), 1)

    def test_scheduleLptShards_coalesce(self) -> None:
        """Coalesces fast TestClasses into warm workers and co-locates fast sibling classes."""
        sched = _SCHED
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            f_fast = root / "TestFastPair.py"
            f_fast.write_text(
                "import unittest\n"
                "class TestFastA(unittest.TestCase):\n    def test_a(self): pass\n"
                "class TestFastB(unittest.TestCase):\n    def test_b(self): pass\n",
                encoding="utf-8",
            )
            f_other = root / "TestQuick.py"
            f_other.write_text(
                "import unittest\nclass TestQuick(unittest.TestCase):\n    def test_q(self): pass\n",
                encoding="utf-8",
            )
            tiny_timings = {
                "TestFastPair.py::TestFastA": 25_000,
                "TestFastPair.py::TestFastB": 20_000,
                "TestQuick.py::TestQuick": 30_000,
            }
            warm = sched.scheduleLptShards(
                [f_fast, f_other], projects_root=root, timings_us=tiny_timings, environ={}
            )
            self.assertEqual(len(warm), 1)
            self.assertEqual(len(warm[0]), 3)

            f_heavy = root / "TestHeavy.py"
            f_heavy.write_text(
                "import unittest\n"
                "class TestSlowOne(unittest.TestCase):\n    def test_1(self): pass\n"
                "class TestSlowTwo(unittest.TestCase):\n    def test_2(self): pass\n",
                encoding="utf-8",
            )
            mixed = {
                **tiny_timings,
                "TestHeavy.py::TestSlowOne": 500_000,
                "TestHeavy.py::TestSlowTwo": 450_000,
            }
            shards = sched.scheduleLptShards(
                [f_fast, f_other, f_heavy],
                projects_root=root,
                timings_us=mixed,
                max_workers=3,
                environ={},
            )
            self.assertEqual(len(shards), 3)
            self.assertEqual(shards[0], [f"{f_heavy}::TestSlowOne"])
            self.assertEqual(shards[1], [f"{f_heavy}::TestSlowTwo"])
            self.assertIn(f"{f_fast}::TestFastA", shards[2])
            self.assertIn(f"{f_fast}::TestFastB", shards[2])

    def test_scheduleJsShards_timings(self) -> None:
        """Shards JS tests by cached timings with size fallback and warm coalescing."""
        sched = _SCHED
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            js_dir = root / "chatx" / "tests" / "javascript" / "mxy" / "chatx"
            js_dir.mkdir(parents=True, exist_ok=True)
            names = ("TestBig.js", "TestMidA.js", "TestMidB.js", "TestSmall.js")
            for idx, nm in enumerate(names):
                (js_dir / nm).write_text("x" * (1000 * (idx + 1)), encoding="utf-8")
            timings = {
                "chatx/tests/javascript/mxy/chatx/TestBig.js": 800_000,
                "MidA": 320_000,
                "MidB": 300_000,
            }
            shards = sched.scheduleJsShards(
                names,
                js_test_dir=js_dir,
                proj="gemx",
                projects_root=root,
                timings_us=timings,
                max_workers=3,
                environ={},
            )
            self.assertEqual(len(shards), 3)
            self.assertEqual(shards[0], ["TestBig.js"])
            self.assertEqual(sorted(u for s in shards for u in s), sorted(names))

            fast_shards = sched.scheduleJsShards(
                ("TestBig.js", "TestSmall.js"),
                js_test_dir=js_dir,
                proj="gemx",
                projects_root=root,
                timings_us={"Big": 20_000, "Small": 15_000},
                environ={},
            )
            self.assertEqual(len(fast_shards), 1)
            self.assertEqual(fast_shards[0], ["TestBig.js", "TestSmall.js"])

    def test_saveTimings_readonly(self) -> None:
        """Persists and merges EMA timings, failing safely when target dir is read-only."""
        sched = _SCHED
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            ok1 = sched.saveTimings(root, {"Alpha": 100_000})
            self.assertTrue(ok1)
            self.assertEqual(sched.loadTimings(root)["Alpha"], 100_000)

            ok2 = sched.saveTimings(root, {"Alpha": 200_000, "Beta": 50_000})
            self.assertTrue(ok2)
            loaded = sched.loadTimings(root)
            self.assertEqual(loaded["Alpha"], 160_000)
            self.assertEqual(loaded["Beta"], 50_000)

            blocker = root / "not_a_dir"
            blocker.write_text("file", encoding="utf-8")
            ok_ro = sched.saveTimings(root, {"Gamma": 10_000}, cache_path=blocker / "c.json")
            self.assertFalse(ok_ro)

    def test_formatConciseClassLine_parse(self) -> None:
        """Renders <= 80-col concise pass/fail/skip rows and parses counts back cleanly."""
        sched = _SCHED
        ok_row = sched.formatConciseClassLine("mxy.tasks.TestServerLogParser", 12, 12, 0, 0, 48_200)
        self.assertLessEqual(len(ok_row), 80)
        parsed_ok = sched.parseConciseClassLine(ok_row)
        self.assertIsNotNone(parsed_ok)
        assert parsed_ok is not None
        self.assertEqual(parsed_ok["class_name"], "ServerLogParser")
        self.assertEqual(parsed_ok["passed"], 12)
        self.assertEqual(parsed_ok["total"], 12)
        self.assertEqual(parsed_ok["failed"], 0)
        self.assertEqual(parsed_ok["status"], ".")

        fail_row = sched.formatConciseClassLine("TestBrokenEngine", 10, 12, 2, 0, 1_420_000)
        self.assertLessEqual(len(fail_row), 80)
        parsed_fail = sched.parseConciseClassLine(fail_row)
        self.assertIsNotNone(parsed_fail)
        assert parsed_fail is not None
        self.assertEqual(parsed_fail["failed"], 2)
        self.assertEqual(parsed_fail["status"], "F")
        self.assertEqual(parsed_fail["duration"], "1.42s")

        skip_row = sched.formatConciseClassLine("TestSkipSuite", 4, 5, 0, 1, 750)
        self.assertLessEqual(len(skip_row), 80)
        parsed_skip = sched.parseConciseClassLine(skip_row)
        self.assertIsNotNone(parsed_skip)
        assert parsed_skip is not None
        self.assertEqual(parsed_skip["skipped"], 1)
        self.assertEqual(parsed_skip["status"], "s")

    def test_flow_verifiers_clean(self) -> None:
        """Verifies TestClassScheduler passes OoGranularityVerifier and OrwStyleVerifier."""
        mod_p = PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "TestClassScheduler.py"
        tst_p = Path(__file__).resolve()
        self.assertEqual(tasks.OoGranularityVerifier(PROJECTS_ROOT).verify_file(mod_p), [])
        self.assertEqual(tasks.OrwStyleVerifier(PROJECTS_ROOT).verify_file(mod_p), [])
        self.assertEqual(tasks.OrwStyleVerifier(PROJECTS_ROOT).verify_file(tst_p), [])


if __name__ == "__main__":
    unittest.main()
