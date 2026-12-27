"""Unit tests for mxy.tasks.CliTestPlanner and run_tests.py --slowest/--affected."""

import importlib
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB = PROJECTS_ROOT / "core" / "lib" / "python"
for _p in (LIB_PYTHON, COMMON_LIB):
    if _p.is_dir() and str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from mxy import tasks  # noqa: E402  # OoGranularityVerifier, OrwStyleVerifier

_PLANNER = importlib.import_module("mxy.tasks.CliTestPlanner").CliTestPlanner


class TestCliTestPlanner(unittest.TestCase):
    """Verify --affected path planning, --slowest formatting, and CLI integration."""

    def test_parseAffectedPaths(self) -> None:
        """Splits space/comma-delimited paths, normalizes slashes, and deduplicates."""
        parsed = _PLANNER.parseAffectedPaths(
            [
                ["./tasks/lib/python/mxy/tasks/A.py,tasks\\lib\\python\\mxy\\tasks\\B.py"],
                "tasks/lib/python/mxy/tasks/A.py  qs/lib/python/mxy/qs/C.py ",
            ]
        )
        self.assertEqual(
            parsed,
            [
                "tasks/lib/python/mxy/tasks/A.py",
                "tasks/lib/python/mxy/tasks/B.py",
                "qs/lib/python/mxy/qs/C.py",
            ],
        )

    def test_validateSlowestLimit(self) -> None:
        """Accepts positive integers and rejects zero, negatives, bools, and strings."""
        self.assertIsNone(_PLANNER.validateSlowestLimit(None))
        self.assertEqual(_PLANNER.validateSlowestLimit(5), 5)
        self.assertEqual(_PLANNER.validateSlowestLimit("3"), 3)
        for bad in (0, -2, True, "abc"):
            with self.assertRaises(ValueError):
                _PLANNER.validateSlowestLimit(bad)

    def test_planAffectedSpecs_infer(self) -> None:
        """Infers target projects from changed paths and scopes impacted test files."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            for proj in ("alpha", "beta"):
                for req in ("bin", "data", "docs", "lib", "tests"):
                    (root / proj / req).mkdir(parents=True, exist_ok=True)
            a_lib = root / "alpha" / "lib" / "python" / "mxy" / "alpha"
            a_tst = root / "alpha" / "tests" / "python" / "mxy" / "alpha"
            a_lib.mkdir(parents=True, exist_ok=True)
            a_tst.mkdir(parents=True, exist_ok=True)
            (a_lib / "Widget.py").write_text("class Widget:\n    pass\n", encoding="utf-8")
            (a_tst / "TestWidget.py").write_text(
                "import unittest\nfrom mxy.alpha.Widget import Widget\n"
                "class TestWidget(unittest.TestCase):\n    def test_ok(self): pass\n",
                encoding="utf-8",
            )
            (a_tst / "TestOther.py").write_text(
                "import unittest\nclass TestOther(unittest.TestCase):\n    def test_x(self): pass\n",
                encoding="utf-8",
            )

            planned = _PLANNER.planAffectedSpecs(
                root, ["alpha/lib/python/mxy/alpha/Widget.py"]
            )
            self.assertEqual(planned["mode"], "incremental")
            self.assertEqual(len(planned["project_specs"]), 1)
            spec = planned["project_specs"][0]
            self.assertEqual(spec["project"], "alpha")
            self.assertFalse(spec["full_project"])
            self.assertEqual(
                spec["only_py_targets"],
                ["alpha/tests/python/mxy/alpha/TestWidget.py"],
            )
            self.assertTrue(
                any("1 impacted test file(s)" in n for n in planned["notices"])
            )

    def test_planAffectedSpecs_escalate(self) -> None:
        """Escalates safely to full suite with notice when a foundation file changes."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            for req in ("bin", "data", "docs", "lib", "tests"):
                (root / "alpha" / req).mkdir(parents=True, exist_ok=True)
            planned = _PLANNER.planAffectedSpecs(root, ["alpha/Makefile"])
            self.assertEqual(planned["mode"], "full")
            self.assertTrue(planned["project_specs"][0]["full_project"])
            self.assertTrue(
                any("escalated to full suite" in n for n in planned["notices"])
            )

    def test_formatSlowestReport(self) -> None:
        """Formats <= 80-col ranked slowest classes and methods in descending order."""
        report = _PLANNER.formatSlowestReport(
            2,
            class_timings={"Alpha": 120_000, "VerySlowLongClassName" * 3: 1_500_000, "Mid": 450_000},
            method_timings=[("Alpha.fast", 50_000), ("Beta.slow", 900_000), ("Gamma.med", 200_000)],
        )
        lines = report.splitlines()
        self.assertTrue(len(lines) == 6)
        self.assertTrue(all(len(ln) <= 80 for ln in lines))
        self.assertTrue("Slowest test classes (2)" in lines[0])
        self.assertTrue("1.50s" in lines[1])
        self.assertTrue("Mid" in lines[2])
        self.assertTrue("Slowest test methods (2)" in lines[3])
        self.assertTrue("Beta.slow" in lines[4])
        self.assertTrue("Gamma.med" in lines[5])

    def test_flow_run_tests_cli_flags(self) -> None:
        """Runs tasks/bin/run_tests.py end-to-end with --affected and --slowest flags."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            markers = root / "markers"
            markers.mkdir(parents=True, exist_ok=True)
            for req in ("bin", "data", "docs", "lib", "tests"):
                (root / "alpha" / req).mkdir(parents=True, exist_ok=True)
            a_lib = root / "alpha" / "lib" / "python" / "mxy" / "alpha"
            a_tst = root / "alpha" / "tests" / "python" / "mxy" / "alpha"
            a_lib.mkdir(parents=True, exist_ok=True)
            a_tst.mkdir(parents=True, exist_ok=True)
            (a_lib / "Calc.py").write_text("class Calc:\n    VAL = 42\n", encoding="utf-8")
            (a_tst / "TestCalc.py").write_text(
                "import unittest\nfrom pathlib import Path\nfrom mxy.alpha.Calc import Calc\n"
                "class TestCalc(unittest.TestCase):\n"
                "    def test_val(self) -> None:\n"
                "        self.assertEqual(Calc.VAL, 42)\n"
                f"        (Path({str(markers)!r}) / 'calc').write_text('1')\n",
                encoding="utf-8",
            )
            (a_tst / "TestSkipMe.py").write_text(
                "import unittest\nfrom pathlib import Path\n"
                "class TestSkipMe(unittest.TestCase):\n"
                "    def test_skip(self) -> None:\n"
                f"        (Path({str(markers)!r}) / 'skip').write_text('1')\n",
                encoding="utf-8",
            )
            cli = PROJECT_ROOT / "bin" / "run_tests.py"
            proc = subprocess.run(
                [
                    sys.executable, str(cli),
                    "--projects-root", str(root),
                    "--no-log",
                    "--affected", "alpha/lib/python/mxy/alpha/Calc.py",
                    "--slowest", "1",
                ],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertEqual([p.name for p in markers.iterdir()], ["calc"])
            self.assertTrue("Slowest test classes (1)" in proc.stdout)
            self.assertTrue("Calc" in proc.stdout)

            bad = subprocess.run(
                [sys.executable, str(cli), "--projects-root", str(root), "--no-log", "--slowest", "0"],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(bad.returncode, 2)

    def test_flow_verifiers_clean(self) -> None:
        """Verifies CliTestPlanner passes OoGranularityVerifier and OrwStyleVerifier."""
        mod_p = PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "CliTestPlanner.py"
        tst_p = Path(__file__).resolve()
        self.assertEqual(tasks.OoGranularityVerifier(PROJECTS_ROOT).verify_file(mod_p), [])
        self.assertEqual(tasks.OrwStyleVerifier(PROJECTS_ROOT).verify_file(mod_p), [])
        self.assertEqual(tasks.OrwStyleVerifier(PROJECTS_ROOT).verify_file(tst_p), [])


if __name__ == "__main__":
    unittest.main()
