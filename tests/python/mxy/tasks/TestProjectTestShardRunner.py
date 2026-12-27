"""Unit tests for mxy.tasks.ProjectTestShardRunner LPT/class sharding, filtering, & concurrency."""

import ast
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, List
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB_PYTHON = PROJECTS_ROOT / "core" / "lib" / "python"
for _lib in (LIB_PYTHON, COMMON_LIB_PYTHON):
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.ProjectTestShardRunner import ProjectTestShardRunner  # noqa: E402


class TestProjectTestShardRunner(unittest.TestCase):
    """Verifies min_shard_files=4, >=16-file worker boost, >45KB class LPT packing, & filtering."""

    def test_worker_budget_min_shard_4_and_16_file_anti_starvation_boost(self) -> None:
        """Allocates 5-to-10 workers, honors WMC_TEST_WORKERS, and LPT-shards classes."""
        self.assertEqual(ProjectTestShardRunner.DEFAULT_PY_SHARD_MIN_FILES, 2)
        self.assertEqual(ProjectTestShardRunner.DEFAULT_MAX_WORKERS, 10)
        self.assertEqual(
            ProjectTestShardRunner.compute_worker_budget(20, environ={"WMC_TEST_WORKERS": "3"}), 3
        )
        self.assertEqual(
            ProjectTestShardRunner.compute_worker_budget(2, max_workers=6, environ={}), 2
        )

        suite_env = ProjectTestShardRunner.configure_suite_env({}, project_count=6)
        self.assertTrue(suite_env["WMC_TEST_WORKERS"].isdigit())
        expected_auto = max(5, min(10, max(1, os.cpu_count() or 8)))
        self.assertEqual(
            ProjectTestShardRunner.compute_worker_budget(24, environ=suite_env), expected_auto
        )

        preserved = ProjectTestShardRunner.configure_suite_env(
            {"WMC_TEST_WORKERS": "7"}, project_count=4
        )
        self.assertEqual(preserved["WMC_TEST_WORKERS"], "7")
        self.assertEqual(ProjectTestShardRunner.compute_worker_budget(24, environ=preserved), 7)

        single = [Path("Test00.py")]
        self.assertEqual(
            ProjectTestShardRunner.partition_python_shards(single, max_shards=4), [single]
        )

        four = [Path(f"Test0{i}.py") for i in range(4)]
        self.assertEqual(len(ProjectTestShardRunner.partition_python_shards(four, max_shards=2)), 2)

        ten = [Path(f"Test{i:02d}.py") for i in range(10)]
        timings = {"09": 900_000, "08": 800_000, "00": 5_000}
        shards = ProjectTestShardRunner.partition_python_shards(
            ten, max_shards=4, timings_us=timings
        )
        self.assertEqual(len(shards), 4)
        self.assertEqual(shards[0][0], Path("Test09.py"))
        self.assertEqual(shards[1][0], Path("Test08.py"))
        flattened = [p for s in shards for p in s]
        self.assertEqual(sorted(flattened), ten)

    def test_format_suite_header_multi(self) -> None:
        """Shows stem on 1-target runs and target/worker counts on >=2 targets."""
        import importlib

        mod = importlib.import_module("mxy.tasks.ProjectTestShardRunner")
        one_hdr = mod._format_suite_header("Python", "alpha", [Path("TestSolo.py")], 1)
        self.assertEqual(one_hdr, "=== Python tests: mxy.alpha (TestSolo) ===\n")
        two_hdr = mod._format_suite_header(
            "Python", "alpha", [Path("TestIllegalWrite.py"), Path("TestLoopbackAndTmp.py")], 2
        )
        self.assertEqual(two_hdr, "=== Python tests: mxy.alpha (2 targets, 2 workers) ===\n")
        self.assertFalse("LoopbackAndTmp" in two_hdr)

    def test_large_45kb_multi_class_splitting_lpt_packing_and_only_test_files_execution(self) -> None:
        """Splits >45 KB multi-class Test*.py across workers via LPT and honors only_test_files / ::ClassName."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            marker_dir = root / "markers"
            marker_dir.mkdir(parents=True, exist_ok=True)
            test_dir = root / "alpha" / "tests" / "python" / "mxy" / "alpha"
            lib_dir = root / "alpha" / "lib" / "python" / "mxy" / "alpha"
            test_dir.mkdir(parents=True, exist_ok=True)
            lib_dir.mkdir(parents=True, exist_ok=True)
            (lib_dir / "__init__.py").write_text("", encoding="utf-8")

            pad_block = "# padding comment line to exceed 45 KB monolith threshold cleanly\n" * 260
            monolith_path = test_dir / "TestBigMonolith.py"
            monolith_path.write_text(
                "import os, unittest\nfrom pathlib import Path\n\nclass _IgnoredHelper:\n    pass\n\n"
                + "".join(
                    f"class TestPart{nm}(unittest.TestCase):\n{pad_block}"
                    f"    def test_{k}(self) -> None:\n"
                    f"        (Path({str(marker_dir)!r}) / f'part{i}_{{os.getpid()}}').write_text('1')\n"
                    "        self.assertTrue(True)\n\n"
                    for i, (nm, k) in enumerate((("One", "one"), ("Two", "two"), ("Three", "three")), 1)
                ),
                encoding="utf-8",
            )
            self.assertGreater(monolith_path.stat().st_size, ProjectTestShardRunner.LARGE_PY_TEST_FILE_BYTES)

            small_a, small_b = test_dir / "TestSmallA.py", test_dir / "TestSmallB.py"
            for nm, p in (("small_a", small_a), ("small_b", small_b)):
                p.write_text(
                    f"import unittest\nfrom pathlib import Path\nclass {p.stem}(unittest.TestCase):\n"
                    f"    def test_ok(self) -> None:\n        (Path({str(marker_dir)!r}) / {nm!r}).write_text('1')\n",
                    encoding="utf-8",
                )

            shards = ProjectTestShardRunner.partition_python_shards([monolith_path, small_a, small_b], max_shards=3)
            self.assertEqual(len(shards), 3)
            flat_strs = [str(item) for s in shards for item in s]
            for part_nm in ("TestPartOne", "TestPartTwo", "TestPartThree"):
                self.assertIn(f"{monolith_path}::{part_nm}", flat_strs)
            for s in shards:
                self.assertEqual(len([str(x) for x in s if "::TestPart" in str(x)]), 1, shards)

            logs: List[str] = []
            ok = ProjectTestShardRunner.run_python_suite(
                "alpha", root / "alpha", root, quiet=True, log_parts=logs, emit_live=False, max_shards=3
            )
            self.assertTrue(ok, "".join(logs))
            self.assertGreaterEqual(len({p.name.split("_", 1)[1] for p in marker_dir.glob("part*_*")}), 2)

            for m in marker_dir.iterdir():
                m.unlink()
            single_logs: List[str] = []
            ok_single = ProjectTestShardRunner.run_python_suite(
                "alpha", root / "alpha", root, quiet=True, log_parts=single_logs, emit_live=False,
                only_test_files=["alpha/tests/python/mxy/alpha/TestBigMonolith.py::TestPartTwo"],
            )
            self.assertTrue(ok_single, "".join(single_logs))
            ran_markers = [p.name for p in marker_dir.iterdir()]
            self.assertEqual(len(ran_markers), 1)
            self.assertTrue(ran_markers[0].startswith("part2_"))

            for m in marker_dir.iterdir():
                m.unlink()
            env_json_path = root / "only.json"
            env_json_path.write_text(json.dumps({"alpha": ["alpha/tests/python/mxy/alpha/TestSmallA.py"]}), encoding="utf-8")
            ok_env = ProjectTestShardRunner.run_python_suite(
                "alpha", root / "alpha", root, quiet=True, log_parts=[], emit_live=False,
                base_env={**os.environ, "WMC_ONLY_TESTS_JSON": str(env_json_path)},
            )
            self.assertTrue(ok_env)
            self.assertEqual([p.name for p in marker_dir.iterdir()], ["small_a"])

    def test_run_js_suite_filter_and_crash(self) -> None:
        """Filters JS tests, verifies concise vs verbose rows, and frames crashes."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            js_dir = root / "beta" / "tests" / "javascript" / "mxy" / "beta"
            js_dir.mkdir(parents=True, exist_ok=True)
            for idx in range(3):
                (js_dir / f"TestJs{idx}.js").write_text(
                    "import test from 'node:test';\n"
                    "import assert from 'node:assert/strict';\n"
                    f"test('test_case_{idx}', () => {{ assert.equal(2 + 2, 4); }});\n",
                    encoding="utf-8",
                )

            captured_argv: List[List[str]] = []
            real_popen = subprocess.Popen

            def spy_popen(cmd: List[str], *a: Any, **kw: Any) -> Any:
                captured_argv.append(list(cmd))
                return real_popen(cmd, *a, **kw)

            if shutil.which("node"):
                logs: List[str] = []
                with mock.patch("subprocess.Popen", side_effect=spy_popen):
                    ok = ProjectTestShardRunner.run_js_suite(
                        "beta", root / "beta", logs, emit_live=False,
                        max_concurrency=2, only_test_files=["beta/tests/javascript/mxy/beta/TestJs1.js"],
                        verbose=False,
                    )
                joined = "".join(logs)
                self.assertTrue(ok, joined)
                self.assertTrue("Js1" in joined and "1/1 pass" in joined)
                self.assertTrue(
                    any("--test-concurrency=1" in cmd or "--test-concurrency=2" in cmd for cmd in captured_argv),
                    captured_argv,
                )
                self.assertTrue(
                    any("TestJs1.js" in cmd and "TestJs0.js" not in cmd for cmd in captured_argv),
                    captured_argv,
                )

                v_logs: List[str] = []
                ok_v = ProjectTestShardRunner.run_js_suite(
                    "beta", root / "beta", v_logs, emit_live=False,
                    max_concurrency=2, only_test_files=["beta/tests/javascript/mxy/beta/TestJs1.js"],
                    verbose=True,
                )
                self.assertTrue(ok_v)
                v_lines = "".join(v_logs).splitlines()
                self.assertTrue("Js1" in v_lines)
                row_ln = [ln for ln in v_lines if ln.startswith("  case_1 ")][0]
                self.assertEqual(row_ln[57:62], " ... ")
                self.assertEqual(row_ln[70:], ".")

                captured_argv.clear()
                with mock.patch("subprocess.Popen", side_effect=spy_popen):
                    skip_ok = ProjectTestShardRunner.run_js_suite(
                        "beta", root / "beta", [], emit_live=False,
                        only_test_files=["beta/tests/python/mxy/beta/TestOther.py"],
                    )
                self.assertTrue(skip_ok)
                self.assertEqual(captured_argv, [])

                (js_dir / "TestJsCrash.js").write_text("throw new Error('uncaught_shard_js_crash');\n", encoding="utf-8")
                crash_logs: List[str] = []
                crash_ok = ProjectTestShardRunner.run_js_suite(
                    "beta", root / "beta", crash_logs, emit_live=False, max_concurrency=2
                )
                self.assertFalse(crash_ok)
                crash_out = "".join(crash_logs)
                self.assertTrue("uncaught_shard_js_crash" in crash_out and "-" * 80 in crash_out)

    def test_run_js_suite_skips_retired_mv3_ext(self) -> None:
        """Skip legacy MV3 JS tests cleanly when vendored mxy/common was retired."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            proj_dir = root / "audio"
            js_lib = proj_dir / "lib" / "javascript" / "mxy" / "audio"
            js_tst = proj_dir / "tests" / "javascript" / "mxy" / "audio"
            py_tst = proj_dir / "tests" / "python" / "mxy" / "audio"
            for d in (js_lib, js_tst, py_tst):
                d.mkdir(parents=True, exist_ok=True)
            (js_lib / "LegacyRunner.js").write_text(
                "import { WorkerTimer } from '../common/chromex/WorkerTimer.js';\n"
                "export class LegacyRunner {}\n",
                encoding="utf-8",
            )
            (js_tst / "TestLegacyRunner.js").write_text(
                "import { GeminiPageRuntime } from '../../../../lib/javascript/mxy/core/chromex/GeminiPageRuntime.js';\n",
                encoding="utf-8",
            )
            (py_tst / "TestStillRuns.py").write_text(
                "import unittest\n"
                "class TestStillRuns(unittest.TestCase):\n"
                "    def test_ok(self) -> None:\n"
                "        self.assertTrue(True)\n",
                encoding="utf-8",
            )

            js_logs: List[str] = []
            self.assertTrue(
                ProjectTestShardRunner.run_js_suite(
                    "audio", proj_dir, js_logs, emit_live=False
                )
            )
            self.assertEqual(js_logs, [])

            suite_logs: List[str] = []
            res = ProjectTestShardRunner.run_project_suite(
                "audio", proj_dir, root, quiet=True, log_parts=suite_logs, emit_live=False
            )
            self.assertTrue(res["ok"], "".join(suite_logs))
            self.assertEqual(res["tests"], 1)

    def test_multiplex_commands_live_no_tearing(self) -> None:
        """Streams completed lines immediately before slow shards finish and prevents mid-line tears."""
        import time as _time

        events: List[Tuple[float, str]] = []

        class _TimedSink:
            def write(self, text: str) -> int:
                events.append((_time.monotonic(), text))
                return len(text)

            def flush(self) -> None:
                pass

        with tempfile.TemporaryDirectory() as tmp:
            cwd = Path(tmp).resolve()
            slow_code = (
                "import os, sys, time\n"
                "os.write(1, b'SlowShard.split_')\n"
                "time.sleep(0.18)\n"
                "os.write(1, b'row ... 99 ' + b'\\xc2')\n"
                "time.sleep(0.03)\n"
                "os.write(1, b'\\xb5s .\\n__META__:{\"tests\":1,\"failed\":0}\\n')\n"
            )
            fast_code = (
                "import sys\n"
                "sys.stdout.write('FastShard.instant_row ... 12 \\u00b5s .\\n')\n"
                "sys.stdout.flush()\n"
                "sys.stdout.write('__META__:{\"tests\":1,\"failed\":0}\\n')\n"
                "sys.stdout.flush()\n"
            )
            log_parts: List[str] = []
            rcs, metas = ProjectTestShardRunner.multiplex_commands(
                [
                    ([sys.executable, "-u", "-c", slow_code], cwd, dict(os.environ)),
                    ([sys.executable, "-u", "-c", fast_code], cwd, dict(os.environ)),
                ],
                log_parts=log_parts,
                emit_live=True,
                meta_prefix="__META__:",
                live_stream=_TimedSink(),
            )
            self.assertEqual(rcs, [0, 0])
            self.assertEqual(sum(m["tests"] for m in metas), 2)
            emitted_lines = [txt for _, txt in events]
            self.assertEqual(
                emitted_lines[0],
                "FastShard.instant_row ... 12 \u00b5s .\n",
                "Fast shard line must stream live before slow shard finishes sleeping",
            )
            self.assertIn("SlowShard.split_row ... 99 \u00b5s .\n", emitted_lines)
            self.assertNotIn("__META__:", "".join(log_parts))

    def test_run_project_suite_summary_and_hotspots(self) -> None:
        """Aggregates concurrent Python and JS shards across concise and verbose modes."""
        if not shutil.which("node"):
            return
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            for req in ("bin", "data", "docs", "lib", "tests"):
                (root / "gamma" / req).mkdir(parents=True, exist_ok=True)
            py_dir = root / "gamma" / "tests" / "python" / "mxy" / "gamma"
            js_dir = root / "gamma" / "tests" / "javascript" / "mxy" / "gamma"
            py_dir.mkdir(parents=True, exist_ok=True)
            js_dir.mkdir(parents=True, exist_ok=True)

            py_slow = py_dir / "TestPySlow.py"
            py_slow.write_text(
                "import time, unittest\nclass TestPySlow(unittest.TestCase):\n"
                "    def test_heavy_step(self) -> None:\n        print('py_captured_line')\n"
                "        time.sleep(0.26)\n        self.assertTrue(True)\n",
                encoding="utf-8",
            )
            (js_dir / "TestJsFast.js").write_text(
                "import test from 'node:test';\nimport assert from 'node:assert/strict';\n"
                "test('test_quick_math', () => {\n  console.log('js_captured_line');\n  assert.equal(6 * 7, 42);\n});\n",
                encoding="utf-8",
            )

            logs: List[str] = []
            res = ProjectTestShardRunner.run_project_suite(
                "gamma", root / "gamma", root, quiet=False, log_parts=logs, emit_live=False, verbose=False
            )
            out = "".join(logs)
            self.assertTrue(res["ok"], out)
            self.assertEqual(res["tests"], 2)
            self.assertTrue("PySlow" in out and "1/1 pass" in out)
            self.assertFalse(" | py_captured_line\n" in out)
            self.assertTrue("JsFast" in out)
            self.assertFalse(" | js_captured_line\n" in out)
            self.assertTrue("[SLOW] Top 1 slowest test(s) (> 250,000 \u00b5s):\n" in out)
            self.assertRegex(out, r"mxy\.gamma : 2 tests in \d+\.\d{3} seconds: OK\n$")

            py_slow.write_text(
                "import unittest\nclass TestPySlow(unittest.TestCase):\n"
                "    def test_heavy_step(self) -> None:\n        print('py_captured_line')\n        self.assertTrue(True)\n",
                encoding="utf-8",
            )
            v_logs: List[str] = []
            v_res = ProjectTestShardRunner.run_project_suite(
                "gamma", root / "gamma", root, quiet=False, log_parts=v_logs, emit_live=False, verbose=True
            )
            v_out = "".join(v_logs)
            self.assertTrue(v_res["ok"], v_out)
            self.assertTrue("PySlow\n  heavy_step " in v_out)
            self.assertTrue(" | py_captured_line\n" in v_out)
            self.assertTrue(" | js_captured_line\n" in v_out)
            self.assertTrue("-" * 80 + "\n" in v_out)

            (js_dir / "TestJsFail.js").write_text(
                "import test from 'node:test';\nimport assert from 'node:assert/strict';\n"
                "test('test_bad_branch', () => {\n  assert.equal('alpha', 'beta');\n});\n",
                encoding="utf-8",
            )
            proc = subprocess.run(
                [sys.executable, str(PROJECT_ROOT / "bin" / "run_tests.py"), "--projects-root", str(root), "--no-log", "gamma"],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(proc.returncode, 1)
            self.assertTrue("JsFail" in proc.stdout)
            self.assertTrue("-" * 80 + "\nFAIL: JsFail.bad_branch\n" in proc.stdout)
            self.assertTrue("mxy.gamma : 3 tests in " in proc.stdout)
            last_ln = proc.stdout.rstrip("\n").splitlines()[-1]
            self.assertEqual(len(last_ln), 80)
            self.assertTrue(last_ln.startswith("=== FAIL: 0/1 project(s) passed "))

    def test_run_project_suite_shadow_todo_init(self) -> None:
        """Resolves StreamTestResult even when temp todo tests contain an empty __init__.py."""
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            for req in ("bin", "data", "docs", "lib", "tests"):
                (root / "tasks" / req).mkdir(parents=True, exist_ok=True)
            test_pkg = root / "tasks" / "tests" / "python" / "mxy" / "tasks"
            test_pkg.mkdir(parents=True, exist_ok=True)
            (test_pkg / "__init__.py").write_text("", encoding="utf-8")
            (test_pkg / "TestShadowSample.py").write_text(
                "import unittest\n"
                "class TestShadowSample(unittest.TestCase):\n"
                "    def test_ok(self) -> None:\n"
                "        self.assertEqual(4 * 5, 20)\n",
                encoding="utf-8",
            )
            logs: List[str] = []
            keep_keys = ("PATH", "HOME", "TMPDIR", "USER", "LOGNAME", "LANG", "LC_ALL", "LC_CTYPE")
            clean_env = {k: os.environ[k] for k in keep_keys if k in os.environ}
            clean_env["PYTHONPATH"] = str(LIB_PYTHON)
            with mock.patch.dict(os.environ, clean_env, clear=True):
                res = ProjectTestShardRunner.run_project_suite(
                    "tasks",
                    root / "tasks",
                    root,
                    quiet=False,
                    log_parts=logs,
                    emit_live=False,
                    base_env=clean_env,
                )
            joined = "".join(logs)
            self.assertTrue(res["ok"], joined)
            self.assertEqual(res["tests"], 1)
            self.assertTrue("ShadowSample" in joined and "1/1 pass" in joined)
            self.assertTrue("mxy.tasks : 1 tests in " in joined)

    def test_cross_shard_alpha_class_and_method_sort(self) -> None:
        """Flushes out-of-order Python and Node shards alphabetically when sort_classes=True."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            py_dir = root / "delta" / "tests" / "python" / "mxy" / "delta"
            js_dir = root / "delta" / "tests" / "javascript" / "mxy" / "delta"
            py_dir.mkdir(parents=True, exist_ok=True)
            js_dir.mkdir(parents=True, exist_ok=True)
            for cls_nm, delay in (("TestZetaShard", 0.01), ("TestMuShard", 0.03), ("TestBetaShard", 0.06), ("TestAlphaShard", 0.09)):
                (py_dir / f"{cls_nm}.py").write_text(
                    f"import time, unittest\nclass {cls_nm}(unittest.TestCase):\n"
                    f"    def test_zeta_step(self) -> None:\n        time.sleep({delay})\n        self.assertTrue(True)\n"
                    "    def test_alpha_step(self) -> None:\n        self.assertTrue(True)\n",
                    encoding="utf-8",
                )
            if shutil.which("node"):
                for js_cls, ms in (("TestJsZeta", 5), ("TestJsAlpha", 70)):
                    (js_dir / f"{js_cls}.js").write_text(
                        "import test from 'node:test';\nimport assert from 'node:assert/strict';\n"
                        f"test('test_zeta_js', async () => {{ await new Promise((r) => setTimeout(r, {ms})); assert.equal(1, 1); }});\n"
                        "test('test_alpha_js', () => { assert.equal(2, 2); });\n",
                        encoding="utf-8",
                    )

            logs: List[str] = []
            res = ProjectTestShardRunner.run_project_suite(
                "delta", root / "delta", root, quiet=True, log_parts=logs, emit_live=False,
                base_env={**os.environ, "WMC_TEST_WORKERS": "4"}, verbose=True, sort_classes=True,
            )
            out = "".join(logs)
            self.assertTrue(res["ok"], out)
            py_order = [out.index(f"\n{nm}\n") for nm in ("AlphaShard", "BetaShard", "MuShard", "ZetaShard")]
            self.assertEqual(py_order, sorted(py_order))
            alpha_slice = out.split("\nAlphaShard\n", 1)[1].split("\nBetaShard\n", 1)[0].splitlines()
            self.assertTrue(alpha_slice[0].startswith("  alpha_step ") and alpha_slice[1].startswith("  zeta_step "))
            self.assertEqual(alpha_slice[0][57:62], " ... ")
            self.assertEqual(alpha_slice[0][70:], ".")
            if shutil.which("node"):
                self.assertLess(out.index("\nJsAlpha\n"), out.index("\nJsZeta\n"))
                js_slice = out.split("\nJsAlpha\n", 1)[1].split("\nJsZeta\n", 1)[0].splitlines()
                self.assertTrue(js_slice[0].startswith("  alpha_js ") and js_slice[1].startswith("  zeta_js "))

    def test_run_project_suite_live(self) -> None:
        """Emits suite header upfront and streams fast shards live before slow shards exit."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            py_dir = root / "livep" / "tests" / "python" / "mxy" / "livep"
            py_dir.mkdir(parents=True, exist_ok=True)
            for cls_nm, delay in (("TestAlphaSlow", 0.22), ("TestBetaSlow", 0.22), ("TestGammaFast", 0.0), ("TestZetaFast", 0.0)):
                (py_dir / f"{cls_nm}.py").write_text(
                    f"import time, unittest\nclass {cls_nm}(unittest.TestCase):\n"
                    f"    def test_run(self) -> None:\n        time.sleep({delay})\n        self.assertTrue(True)\n",
                    encoding="utf-8",
                )
            chunks: List[str] = []

            class _Rec:
                def write(self, txt: str) -> int:
                    chunks.append(txt)
                    return len(txt)

                def flush(self) -> None:
                    pass

            res = ProjectTestShardRunner.run_project_suite(
                "livep", root / "livep", root, quiet=True, log_parts=[], emit_live=True,
                base_env={**os.environ, "WMC_TEST_WORKERS": "4"}, live_stream=_Rec(), verbose=False,
            )
            self.assertTrue(res["ok"])
            self.assertTrue(chunks[0].startswith("=== Python tests: mxy.livep "))
            body = "".join(chunks)
            self.assertLess(body.index("ZetaFast"), body.index("AlphaSlow"))

            runner_cli = PROJECT_ROOT / "bin" / "run_tests.py"
            sorted_proc = subprocess.run(
                [sys.executable, str(runner_cli), "--projects-root", str(root), "--no-log", "-v", "--sort-classes", "livep"],
                env={**os.environ, "WMC_TEST_WORKERS": "4"}, capture_output=True, text=True, check=False,
            )
            self.assertEqual(sorted_proc.returncode, 0, sorted_proc.stdout + sorted_proc.stderr)
            self.assertLess(sorted_proc.stdout.index("AlphaSlow\n"), sorted_proc.stdout.index("ZetaFast\n"))

    def test_build_pythonpath_env_siblings(self) -> None:
        """Orders active project, tests/python, common, todo, qs, rfq, and audiox."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            for slug in ("core", "tasks", "qs", "mail", "audio"):
                for req in ("bin", "data", "docs", "lib", "tests"):
                    (root / slug / req).mkdir(parents=True, exist_ok=True)
                pkg_dir = root / slug / "lib" / "python" / "mxy" / slug
                pkg_dir.mkdir(parents=True, exist_ok=True)
                (pkg_dir / "Marker.py").write_text(
                    f"SLUG = {slug!r}\n", encoding="utf-8"
                )
            (root / "qs" / "tests" / "python").mkdir(parents=True, exist_ok=True)

            env = ProjectTestShardRunner.build_pythonpath_env(
                "qs", root / "qs", root, base_env={"PYTHONPATH": "/custom/tail"}
            )
            parts = env["PYTHONPATH"].split(os.pathsep)
            expected = [
                str((root / "qs" / "lib" / "python").resolve()),
                str((root / "qs" / "tests" / "python").resolve()),
                str((root / "core" / "lib" / "python").resolve()),
                str((root / "tasks" / "lib" / "python").resolve()),
                str((root / "mail" / "lib" / "python").resolve()),
                str((root / "audio" / "lib" / "python").resolve()),
            ]
            self.assertEqual(parts[:6], expected)
            self.assertEqual(parts[-1], "/custom/tail")

    def test_node_reporter_late_stdio_and_rel_file(self) -> None:
        """Verifies concise vs verbose reporter output and late stdio attachment."""
        node_bin = shutil.which("node")
        if not node_bin:
            return
        rep_url = (PROJECT_ROOT / "bin" / "mxy_node_test_reporter.mjs").resolve().as_uri()
        driver = (
            f"import reporter from {json.dumps(rep_url)};\n"
            "async function* events() {\n"
            "  yield { type: 'test:pass', data: { file: 'file:///tmp/TestLateIo.js', name: 'test_ok', nesting: 0, details: { duration_ms: 0.42 } } };\n"
            "  yield { type: 'test:stdout', data: { file: 'TestLateIo.js', message: 'late_pass_stdout\\n' } };\n"
            "  yield { type: 'test:pass', data: { file: 'file:///tmp/TestLateIo.js', name: 'TestLateIo.js', nesting: 0, details: { duration_ms: 1.0 } } };\n"
            "  yield { type: 'test:fail', data: { file: 'file:///tmp/TestLateCrash.js', name: 'TestLateCrash.js', nesting: 0, details: { duration_ms: 2.0, error: { message: 'test failed', failureType: 'testCodeFailure' } } } };\n"
            "  yield { type: 'test:stderr', data: { file: 'TestLateCrash.js', message: 'Error: late_crash_stderr_boom\\n    at /tmp/TestLateCrash.js:1:7\\n' } };\n"
            "}\n"
            "let out = '';\n"
            "for await (const chunk of reporter(events())) out += chunk;\n"
            "process.stdout.write(out);\n"
        )
        quiet_res = subprocess.run(
            [node_bin, "--input-type=module", "-e", driver],
            env={**os.environ, "WMC_TEST_VERBOSE": "0", "WMC_META_PREFIX": "__META__:"},
            capture_output=True, text=True, check=True,
        )
        self.assertFalse("late_pass_stdout" in quiet_res.stdout)
        self.assertTrue("LateIo" in quiet_res.stdout and "1/1 pass" in quiet_res.stdout)
        self.assertTrue("LateCrash" in quiet_res.stdout and "0/1 pass 1F" in quiet_res.stdout)
        self.assertTrue("Error: late_crash_stderr_boom" in quiet_res.stdout)
        meta_ln = [ln for ln in quiet_res.stdout.splitlines() if ln.startswith("__META__:")][0]
        meta_obj = json.loads(meta_ln.split("__META__:", 1)[1])
        self.assertTrue("LateIo" in meta_obj["class_timings"])

        verb_res = subprocess.run(
            [node_bin, "--input-type=module", "-e", driver],
            env={**os.environ, "WMC_TEST_VERBOSE": "1"},
            capture_output=True, text=True, check=True,
        )
        self.assertTrue("LateCrash\n  module_load " in verb_res.stdout)
        self.assertTrue(" | late_pass_stdout\n" in verb_res.stdout)
        self.assertTrue("Error: late_crash_stderr_boom" in verb_res.stdout)

    def test_run_project_suite_keyword_filter(self) -> None:
        """Filters Python unittest methods and Node --test-name-pattern by keyword."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            markers = root / "markers"
            markers.mkdir(parents=True, exist_ok=True)
            py_dir = root / "omega" / "tests" / "python" / "mxy" / "omega"
            js_dir = root / "omega" / "tests" / "javascript" / "mxy" / "omega"
            py_dir.mkdir(parents=True, exist_ok=True)
            js_dir.mkdir(parents=True, exist_ok=True)
            (py_dir / "TestKeywordPy.py").write_text(
                "import unittest\nfrom pathlib import Path\n"
                "class TestKeywordPy(unittest.TestCase):\n"
                "    def test_keep_alpha(self) -> None:\n"
                f"        (Path({str(markers)!r}) / 'py_alpha').write_text('1')\n"
                "    def test_skip_beta(self) -> None:\n"
                f"        (Path({str(markers)!r}) / 'py_beta').write_text('1')\n",
                encoding="utf-8",
            )
            if shutil.which("node"):
                (js_dir / "TestKeywordJs.js").write_text(
                    "import fs from 'node:fs';\nimport test from 'node:test';\n"
                    f"test('test_keep_alpha_js', () => {{ fs.writeFileSync({str(markers / 'js_alpha')!r}, '1'); }});\n"
                    f"test('test_skip_beta_js', () => {{ fs.writeFileSync({str(markers / 'js_beta')!r}, '1'); }});\n",
                    encoding="utf-8",
                )

            logs: List[str] = []
            res = ProjectTestShardRunner.run_project_suite(
                "omega", root / "omega", root, quiet=True, log_parts=logs, emit_live=False, keyword="keep_alpha"
            )
            self.assertTrue(res["ok"], "".join(logs))
            ran = sorted(p.name for p in markers.iterdir())
            expected = ["js_alpha", "py_alpha"] if shutil.which("node") else ["py_alpha"]
            self.assertEqual(ran, expected)

            with self.assertRaises(ValueError):
                ProjectTestShardRunner.run_python_suite(
                    "omega", root / "omega", root, quiet=True, log_parts=[], emit_live=False, keyword="[bad_regex"
                )

    def test_flow_run_tests_cli_single_target_k(self) -> None:
        """Resolves bare TestClass across sibling projects and -k regex in run_tests.py."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            markers = root / "cli_markers"
            markers.mkdir(parents=True, exist_ok=True)
            for slug in ("core", "tasks", "qs", "mail", "audio"):
                for req in ("bin", "data", "docs", "lib", "tests"):
                    (root / slug / req).mkdir(parents=True, exist_ok=True)
                (root / slug / "lib" / "python" / "mxy" / slug).mkdir(parents=True, exist_ok=True)
            (root / "mail" / "lib" / "python" / "mxy" / "mail" / "Ping.py").write_text(
                "VAL = 7\n", encoding="utf-8"
            )
            qs_test = root / "qs" / "tests" / "python" / "mxy" / "qs" / "TestCrossSibling.py"
            qs_test.parent.mkdir(parents=True, exist_ok=True)
            qs_test.write_text(
                "import unittest\nfrom pathlib import Path\nfrom mxy.mail.Ping import VAL\n"
                "class TestCrossSibling(unittest.TestCase):\n"
                "    def test_target_match(self) -> None:\n"
                "        self.assertEqual(VAL, 7)\n"
                f"        (Path({str(markers)!r}) / 'hit').write_text('1')\n"
                "    def test_other_skip(self) -> None:\n"
                f"        (Path({str(markers)!r}) / 'miss').write_text('1')\n",
                encoding="utf-8",
            )
            runner_cli = PROJECT_ROOT / "bin" / "run_tests.py"
            ok_proc = subprocess.run(
                [sys.executable, str(runner_cli), "--projects-root", str(root), "--no-log", "TestCrossSibling", "-k", "target_match"],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(ok_proc.returncode, 0, ok_proc.stdout + ok_proc.stderr)
            self.assertEqual([p.name for p in markers.iterdir()], ["hit"])

            bad_kw = subprocess.run(
                [sys.executable, str(runner_cli), "--projects-root", str(root), "--no-log", "-k", "[unclosed"],
                capture_output=True, text=True, check=False,
            )
            self.assertNotEqual(bad_kw.returncode, 0)
            self.assertTrue("Invalid -k/--keyword regex" in bad_kw.stderr)

            miss_proc = subprocess.run(
                [sys.executable, str(runner_cli), "--projects-root", str(root), "--no-log", "TestNoSuchTarget"],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(miss_proc.returncode, 1)
            self.assertTrue("Unmatched test target" in miss_proc.stderr)

    def test_flow_run_tests_stub_init_pythonpath(self) -> None:
        """Runs synthetic workspace tests when stub mxy.tasks precedes engine in PYTHONPATH."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            for req in ("bin", "data", "docs", "lib", "tests"):
                (root / "tasks" / req).mkdir(parents=True, exist_ok=True)
            stub_pkg = root / "tasks" / "lib" / "python" / "mxy" / "tasks"
            stub_pkg.mkdir(parents=True, exist_ok=True)
            ns_init = "import pkgutil\n__path__ = pkgutil.extend_path(__path__, __name__)\n"
            (stub_pkg.parent / "__init__.py").write_text(ns_init, encoding="utf-8")
            (stub_pkg / "__init__.py").write_text(ns_init, encoding="utf-8")
            (stub_pkg / "StubTarget.py").write_text("VAL = 333\n", encoding="utf-8")

            test_file = root / "tasks" / "tests" / "python" / "mxy" / "tasks" / "TestStubInitSlice.py"
            test_file.parent.mkdir(parents=True, exist_ok=True)
            test_file.write_text(
                "import unittest\nfrom mxy.tasks.StubTarget import VAL\n"
                "class TestStubInitSlice(unittest.TestCase):\n"
                "    def test_stub_val(self) -> None:\n"
                "        self.assertEqual(VAL, 333)\n",
                encoding="utf-8",
            )
            env = dict(os.environ)
            env.pop("WMC_ONLY_TESTS_JSON", None)
            env["PYTHONPATH"] = os.pathsep.join(
                [str(root / "tasks" / "lib" / "python"), str(LIB_PYTHON), str(COMMON_LIB_PYTHON)]
            )
            runner_cli = PROJECT_ROOT / "bin" / "run_tests.py"
            proc = subprocess.run(
                [sys.executable, str(runner_cli), "--projects-root", str(root), "tasks"],
                env=env, capture_output=True, text=True, check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertTrue("StubInitSlice" in proc.stdout)
            self.assertTrue((root / "tasks" / "data" / "last_test_run.json").is_file())

    def test_partition_python_shards_warm(self) -> None:
        """Batches fast TestClasses into one warm shard and spreads heavy ones."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            f1, f2 = root / "TestA.py", root / "TestB.py"
            f1.write_text("import unittest\nclass TestA1(unittest.TestCase):\n    def test_a(self): pass\nclass TestA2(unittest.TestCase):\n    def test_b(self): pass\n", encoding="utf-8")
            f2.write_text("import unittest\nclass TestB1(unittest.TestCase):\n    def test_c(self): pass\n", encoding="utf-8")
            warm = ProjectTestShardRunner.partition_python_shards([f1, f2], projects_root=root, timings_us={"A1": 20_000, "A2": 20_000, "B1": 20_000})
            self.assertEqual((len(warm), len(warm[0])), (1, 3))
            spread = ProjectTestShardRunner.partition_python_shards([f1, f2], projects_root=root, timings_us={"A1": 400_000, "A2": 350_000, "B1": 300_000}, max_shards=2)
            self.assertEqual(len(spread), 2)

    def test_run_js_suite_shards(self) -> None:
        """Shards JS tests across bounded parallel Node workers and saves timings."""
        import importlib
        sched = importlib.import_module("mxy.tasks.TestClassScheduler").TestClassScheduler
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            js_dir = root / "jsproj" / "tests" / "javascript" / "mxy" / "jsproj"
            js_dir.mkdir(parents=True, exist_ok=True)
            for i in range(4):
                (js_dir / f"TestS{i}.js").write_text("import test from 'node:test';\ntest('ok', () => {});\n", encoding="utf-8")
            sched.saveTimings(root, {f"S{i}": 300_000 for i in range(4)})
            ret = ([0, 0], [{"failed": 0, "class_timings": {"S0": 250_000}}, {"failed": 0}])
            with mock.patch("shutil.which", return_value="/usr/bin/node"), mock.patch.object(ProjectTestShardRunner, "multiplex_commands", return_value=ret) as m_mux:
                self.assertTrue(ProjectTestShardRunner.run_js_suite("jsproj", root / "jsproj", [], emit_live=False, max_concurrency=2))
            cmds = [c for c, _, _ in m_mux.call_args.args[0]]
            self.assertEqual((len(cmds), sched.loadTimings(root)["S0"]), (2, 270_000))
            self.assertTrue(all("--test-concurrency=1" in c for c in cmds))

    def test_oo_granularity_verifier_clean(self) -> None:
        """Verifies ProjectTestShardRunner satisfies OoGranularityVerifier Deep-Module bounds."""
        mod_path = PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "ProjectTestShardRunner.py"
        verifier = OoGranularityVerifier(PROJECTS_ROOT)
        self.assertEqual(verifier.verify_file(mod_path), [])


if __name__ == "__main__":
    unittest.main()
