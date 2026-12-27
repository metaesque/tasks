"""Unit tests for mxy.tasks.TestLineFormatter and wmc_node_test_reporter."""

import shutil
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

from mxy import tasks  # noqa: E402


class TestTestLineFormatter(unittest.TestCase):
    """Verify Column-69 rows, 600-char line caps, and 6000B error blocks."""

    def test_split_test_id_and_format_test_id(self) -> None:
        """Normalize dotted unittest and holder IDs into Class and method."""
        fmt = tasks.TestLineFormatter
        self.assertEqual(
            fmt.split_test_id(
                "mxy.tasks.TestHodoBridgeHandler.TestHodoBridgeHandler.test_do_post_idle"
            ),
            ("HodoBridgeHandler", "do_post_idle"),
        )
        self.assertEqual(
            fmt.format_test_id(
                "tests.python.wmc.gemx.TestGemxConfig.TestGemxConfig.test_version"
            ),
            "GemxConfig.version",
        )
        self.assertEqual(
            fmt.split_test_id(
                "setUpClass (mxy.tasks.TestSeatbeltTestRunner.TestSeatbeltTestRunner)"
            ),
            ("SeatbeltTestRunner", "setUpClass"),
        )
        self.assertEqual(
            fmt.format_test_id("unittest.loader._FailedTest.TestBrokenMod"),
            "BrokenMod.import_error",
        )

    def test_format_test_row_col69_geometry(self) -> None:
        """Align 55-char method, ellipsis, 7-digit us at Col 69, and status."""
        fmt = tasks.TestLineFormatter
        row = fmt.format_test_row("test_compute_value", 109, ".")
        self.assertEqual(row[0 : 2], "  ")
        self.assertEqual(len(row[2 : 57]), 55)
        self.assertEqual(row[2 : 57].rstrip(), "compute_value")
        self.assertEqual(row[57 : 62], " ... ")
        self.assertEqual(row[62 : 69], "    109")
        self.assertEqual(row[68], "9")
        self.assertEqual(row[69 : 70], " ")
        self.assertEqual(row[70 : ], ".")
        self.assertNotIn("\u00b5s", row)
        self.assertLessEqual(len(row), 80)

        long_meth = (
            "test_evaluate_incomplete_batch_files_resets_stall_counter_on_progress"
        )
        elided_row = fmt.format_test_row(long_meth, 48210, ".")
        self.assertEqual(elided_row[0 : 2], "  ")
        self.assertIn("...", elided_row[2 : 57])
        self.assertEqual(elided_row[57 : 62], " ... ")
        self.assertEqual(elided_row[62 : 69], "  48210")
        self.assertEqual(elided_row[70 : ], ".")

        clamped_row = fmt.format_test_row(
            long_meth, 98_765_432, "s", note="deferred_long_note"
        )
        self.assertEqual(clamped_row[62 : 69], "9999999")
        self.assertTrue(clamped_row[70 : ].startswith("s "))
        self.assertLessEqual(len(clamped_row), 80)

        fail_row = fmt.format_test_row("broken", 512, "FAIL")
        self.assertEqual(fail_row[62 : 69], "    512")
        self.assertEqual(fail_row[70 : ], "F")

    def test_format_class_block_sorts_methods(self) -> None:
        """Sort methods alphabetically under unindented ClassName headers."""
        fmt = tasks.TestLineFormatter
        blk = fmt.format_class_block(
            "mxy.tasks.TestSampleEngine",
            [
                {"method": "test_zeta_path", "duration_us": 220, "status": "."},
                {
                    "method": "test_alpha_path",
                    "duration_us": 95,
                    "status": "F",
                    "details": "FAIL: SampleEngine.alpha_path\nAssertionError: bad",
                },
                {"method": "test_middle_path", "duration_us": 14, "status": "s"},
            ],
        )
        lines = blk.splitlines()
        self.assertEqual(lines[0], "SampleEngine")
        self.assertTrue(lines[1].startswith("  alpha_path "))
        self.assertTrue(lines[1].endswith("     95 F"))
        self.assertEqual(lines[2], "-" * 80)
        self.assertEqual(lines[3], "FAIL: SampleEngine.alpha_path")
        self.assertEqual(lines[4], "AssertionError: bad")
        self.assertEqual(lines[5], "-" * 80)
        self.assertTrue(lines[6].startswith("  middle_path "))
        self.assertTrue(lines[6].endswith("     14 s"))
        self.assertTrue(lines[7].startswith("  zeta_path "))
        self.assertTrue(lines[7].endswith("    220 ."))

    def test_format_class_block_concise(self) -> None:
        """Render 1-line concise class summaries plus failure tracebacks."""
        fmt = tasks.TestLineFormatter
        pass_blk = fmt.format_class_block(
            "mxy.tasks.TestAlphaSuite",
            [
                {
                    "method": "test_one",
                    "duration_us": 120,
                    "status": ".",
                    "details": " | noisy\n",
                },
                {"method": "test_two", "duration_us": 380, "status": "."},
            ],
            concise=True,
        )
        pass_lines = pass_blk.splitlines()
        self.assertEqual(len(pass_lines), 1)
        self.assertLessEqual(len(pass_lines[0]), 80)
        self.assertTrue("AlphaSuite" in pass_lines[0] and "2/2 pass" in pass_lines[0])
        self.assertFalse("noisy" in pass_blk)

        fail_blk = fmt.format_class_block(
            "mxy.tasks.TestBetaSuite",
            [
                {"method": "test_ok", "duration_us": 50, "status": "."},
                {
                    "method": "test_bad",
                    "duration_us": 1_500,
                    "status": "F",
                    "details": " | stdio hint\nFAIL: BetaSuite.bad\nAssertionError: boom",
                },
            ],
            concise=True,
        )
        fail_lines = fail_blk.splitlines()
        self.assertTrue("BetaSuite" in fail_lines[0] and "1/2 pass 1F" in fail_lines[0])
        self.assertEqual(fail_lines[1], "-" * 80)
        self.assertTrue(" | stdio hint" in fail_blk and "FAIL: BetaSuite.bad" in fail_blk)
        self.assertFalse("  ok " in fail_blk)

        compact = fmt.compact_failure_log(pass_blk + fail_blk)
        self.assertFalse("AlphaSuite" in compact)
        self.assertTrue("BetaSuite" in compact and "FAIL: BetaSuite.bad" in compact)

    def test_format_error_block_subprocess_io(self) -> None:
        """Include CalledProcessError stderr and stdout inside error blocks."""
        fmt = tasks.TestLineFormatter
        self.assertEqual(fmt.format_captured_output(""), "")
        cap = fmt.format_captured_output("alpha line\n\nbeta line\n")
        self.assertEqual(cap, " | alpha line\n |\n | beta line\n")

        cpe = subprocess.CalledProcessError(
            returncode=1,
            cmd=["node", "chatx/bin/check_chatx.js"],
            output=b"Checked 18 modules before error\n",
            stderr="SyntaxError: Unexpected token '}' at line 42\n",
        )
        wrapped = AssertionError("Node check failed")
        wrapped.__cause__ = cpe

        tb = "Traceback (most recent call last):\nAssertionError: Node check failed\n"
        blk = fmt.format_error_block(
            "ERROR", "NodeCheck.run", tb, exc=wrapped, captured_output=cap
        )
        blk_lines = blk.splitlines()
        self.assertEqual(blk_lines[0], "-" * 80)
        self.assertEqual(blk_lines[-1], "-" * 80)
        self.assertIn(" | alpha line", blk_lines)
        self.assertIn("ERROR: NodeCheck.run", blk_lines)
        self.assertIn("[CalledProcessError stderr]", blk_lines)
        self.assertIn("SyntaxError: Unexpected token '}' at line 42", blk_lines)
        self.assertIn("[CalledProcessError stdout]", blk_lines)
        self.assertIn("Checked 18 modules before error", blk_lines)

        empty_cpe = subprocess.CalledProcessError(
            returncode=2, cmd=["false"], output="", stderr="   \n"
        )
        self.assertEqual(fmt.extract_subprocess_output(empty_cpe), "")

    def test_format_summary_banner_80_cols(self) -> None:
        """Render exact 80-column PASS and FAIL summary banners."""
        fmt = tasks.TestLineFormatter
        pass_banner = fmt.format_summary_banner(
            True, "3/3 project(s) passed in 1.24s (common, todo, gemx)"
        )
        self.assertEqual(len(pass_banner.rstrip("\n")), 80)
        self.assertTrue(pass_banner.startswith("=== PASS: "))
        self.assertTrue(pass_banner.rstrip("\n").endswith("==="))

        long_detail = "0/1 project(s) passed in 4.10s (" + ("verylongproject_" * 6) + ")"
        fail_banner = fmt.format_summary_banner(False, long_detail)
        self.assertEqual(len(fail_banner.rstrip("\n")), 80)
        self.assertTrue(fail_banner.startswith("=== FAIL: "))
        self.assertTrue(fail_banner.rstrip("\n").endswith(" ==="))

        self.assertTrue(fmt.is_verbose_enabled({"WMC_TEST_VERBOSE": "1"}))
        self.assertFalse(fmt.is_verbose_enabled({"WMC_TEST_VERBOSE": "0"}))

    def test_format_project_summary_and_hotspots(self) -> None:
        """Format project summary lines and <= 80-col slowest hotspot rows."""
        fmt = tasks.TestLineFormatter
        self.assertEqual(
            fmt.format_project_summary("tasks", 48, 0.6254, True),
            "mxy.tasks : 48 tests in 0.625 seconds: OK\n",
        )
        self.assertEqual(
            fmt.format_project_summary("chatx", 12, 1.2, False),
            "mxy.chatx : 12 tests in 1.200 seconds: FAILED\n",
        )
        self.assertEqual(
            fmt.format_slowest_hotspots([("Fast.one", 120_000)]),
            "",
        )
        timings = [(f"SlowSuite.case_{i}", 260_000 + i * 10_000) for i in range(7)]
        hot = fmt.format_slowest_hotspots(timings)
        hot_lines = hot.splitlines()
        self.assertEqual(len(hot_lines), 6)
        self.assertIn("250,000 \u00b5s", hot_lines[0])
        self.assertIn("SlowSuite.case_6 ... 320000 \u00b5s", hot_lines[1])
        for ln in hot_lines:
            self.assertLessEqual(len(ln), 80)

    def test_compact_failure_log_class_grouped(self) -> None:
        """Drop passing classes and rows while retaining failure blocks."""
        fmt = tasks.TestLineFormatter
        alpha_blk = fmt.format_class_block(
            "Alpha",
            [
                {"method": "fast_one", "duration_us": 85, "status": ".", "details": " | noisy\n"},
                {"method": "skipped_one", "duration_us": 12, "status": "s"},
            ],
        )
        beta_err = fmt.format_error_block(
            "FAIL",
            "Beta.broken_case",
            '  File "/ws/todo/TestBeta.py", line 9, in test_broken_case\nAssertionError: boom',
            captured_output=" | diagnostic stdout from failing test\n",
        )
        beta_blk = fmt.format_class_block(
            "Beta",
            [
                {"method": "ok_case", "duration_us": 40, "status": "."},
                {
                    "method": "broken_case",
                    "duration_us": 340,
                    "status": "F",
                    "details": beta_err,
                },
            ],
        )
        raw = (
            "=== Python tests: mxy.tasks (2 targets, 2 workers) ===\n"
            + alpha_blk
            + beta_blk
            + fmt.format_project_summary("tasks", 4, 0.35, False)
            + fmt.format_summary_banner(False, "todo failed")
        )
        compact = fmt.compact_failure_log(raw)
        self.assertTrue("\nAlpha\n" not in compact)
        self.assertTrue("fast_one" not in compact)
        self.assertTrue("noisy" not in compact)
        self.assertTrue("ok_case" not in compact)
        self.assertTrue("\nBeta\n" in compact)
        self.assertTrue("FAIL: Beta.broken_case" in compact)
        self.assertTrue("=== FAIL: todo failed " in compact)

    def test_compact_failure_log_inner_divider(self) -> None:
        """Preserve inner 80-dash dividers inside failing error blocks."""
        fmt = tasks.TestLineFormatter
        inner_tb = f"AssertionError: child failed\n{'-' * 80}\ntrailing_context_kept"
        err_blk = fmt.format_error_block("ERROR", "Child.exec", inner_tb)
        cls_blk = fmt.format_class_block(
            "Child",
            [{"method": "exec", "duration_us": 510, "status": "E", "details": err_blk}],
        )
        compact = fmt.compact_failure_log(cls_blk)
        self.assertTrue("trailing_context_kept" in compact)

    def test_format_error_block_truncates_600c(self) -> None:
        """Middle-truncate > 600-char assertion and captured lines exact 360/160."""
        fmt = tasks.TestLineFormatter
        exact_600 = "A" * 600
        blk_600 = fmt.format_error_block("FAIL", "Exact.cap", exact_600)
        self.assertTrue(exact_600 in blk_600)

        head_360 = "HEAD_ANCHOR_" + ("H" * 348)
        mid_1480 = "M" * 1480
        tail_160 = ("T" * 148) + "_TAIL_ANCHOR"
        huge_line = head_360 + mid_1480 + tail_160
        self.assertEqual(len(huge_line), 2000)

        cap_out = fmt.format_captured_output("C" * 900 + "\n")
        cap_line = cap_out.rstrip("\n")
        self.assertLessEqual(len(cap_line), 600)
        self.assertTrue(cap_line.startswith(" | " + ("C" * 357)))
        self.assertTrue(" ... [TRUNCATED 383 CHARS] ... " in cap_line)
        self.assertTrue(cap_line.endswith("C" * 160))

        err_blk = fmt.format_error_block(
            "FAIL", "Portal.render", huge_line, captured_output=cap_out
        )
        expected_trunc = (
            f"{head_360} ... [TRUNCATED 1480 CHARS] ... {tail_160}"
        )
        self.assertTrue(
            expected_trunc in err_blk,
            f"Missing exact 360/160 truncated line in {len(err_blk)}B block",
        )
        for ln in err_blk.splitlines():
            self.assertLessEqual(len(ln), 600)

        cls_blk = fmt.format_class_block(
            "Portal",
            [{"method": "render", "duration_us": 80, "status": "F", "details": err_blk}],
        )
        self.assertEqual(cls_blk.count("[TRUNCATED 1480 CHARS]"), 1)

    def test_format_error_block_6000b_keeps_frames(self) -> None:
        """Bound single-test blocks to <= 6000B while keeping workspace frames."""
        fmt = tasks.TestLineFormatter
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td).resolve()
            for sub in ("bin", "data", "docs", "lib", "tests"):
                (ws / "tasks" / sub).mkdir(parents=True, exist_ok=True)
            mod_p = ws / "tasks" / "lib" / "python" / "mxy" / "tasks" / "SampleSvc.py"
            mod_p.parent.mkdir(parents=True, exist_ok=True)
            mod_p.write_text(
                "class SampleSvc:\n"
                "    def verify_bundle(self, buf: str) -> None:\n"
                "        raise AssertionError('missing needle in bundle')\n",
                encoding="utf-8",
            )
            tst_p = ws / "tasks" / "tests" / "python" / "mxy" / "tasks" / "TestSampleSvc.py"
            tst_p.parent.mkdir(parents=True, exist_ok=True)
            tst_p.write_text(
                "class TestSampleSvc:\n"
                "    def test_verify_bundle(self) -> None:\n"
                "        SampleSvc().verify_bundle('x')\n",
                encoding="utf-8",
            )

            noisy_stdout = "".join(
                f"stdout_noise_{i:04d}_" + ("S" * 120) + "\n" for i in range(150)
            )
            cap = fmt.format_captured_output(noisy_stdout)
            huge_diff = "\n".join(
                f"diff_row_{i:04d}_" + ("D" * 900) for i in range(180)
            )
            tb = (
                "Traceback (most recent call last):\n"
                f'  File "{tst_p}", line 3, in test_verify_bundle\n'
                "    SampleSvc().verify_bundle('x')\n"
                f'  File "{mod_p}", line 3, in verify_bundle\n'
                "    raise AssertionError('missing needle in bundle')\n"
                f"AssertionError: 'needle' not found in '{huge_diff}'\n"
            )
            blk = fmt.format_error_block(
                "FAIL", "SampleSvc.verify_bundle", tb, captured_output=cap
            )
            blk_bytes = len(blk.encode("utf-8"))
            self.assertLessEqual(blk_bytes, 6000)
            self.assertTrue(
                f'  File "{mod_p}", line 3, in verify_bundle' in blk,
                f"Missing lib frame in {blk_bytes}B block (head={blk[ : 120]!r})",
            )
            self.assertTrue(
                f'  File "{tst_p}", line 3, in test_verify_bundle' in blk,
                f"Missing test frame in {blk_bytes}B block (head={blk[ : 120]!r})",
            )
            self.assertTrue("... [TRUNCATED " in blk)
            for ln in blk.splitlines():
                self.assertLessEqual(len(ln), 600)

            paths = tasks.WorkspacePaths(projects_root=ws)
            slices = tasks.TracebackSliceExtractor(paths).extract_from_text(blk)
            specs = [s["spec"] for s in slices]
            self.assertEqual(
                specs[0],
                "tasks/lib/python/mxy/tasks/SampleSvc.py#SampleSvc.verify_bundle",
            )

    def test_node_reporter_600c_and_6000b_cap(self) -> None:
        """Verify Node reporter enforces 600-char lines, <= 6000B, and V8 frames."""
        node_bin = shutil.which("node")
        if not node_bin:
            self.skipTest("node binary unavailable")
        reporter = PROJECT_ROOT / "bin" / "mxy_node_test_reporter.mjs"
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td).resolve()
            for sub in ("bin", "data", "docs", "lib", "tests"):
                (ws / "chatx" / sub).mkdir(parents=True, exist_ok=True)
            js_lib = ws / "chatx" / "lib" / "javascript" / "mxy" / "chatx" / "View.mjs"
            js_lib.parent.mkdir(parents=True, exist_ok=True)
            js_lib.write_text(
                "export class View {\n"
                "  /** Throws huge multi-KB assertion payload. */\n"
                "  renderView() {\n"
                "    const oneLine = 'JSHEAD_' + 'H'.repeat(353) + 'M'.repeat(1200) + 'T'.repeat(153) + '_JSTAIL';\n"
                "    const rows = Array.from({ length: 160 }, (_, i) => `row_${i}_` + 'R'.repeat(120)).join('\\n');\n"
                "    throw new Error(oneLine + '\\n' + rows + '\\nFINAL_VERDICT_LINE');\n"
                "  }\n"
                "}\n",
                encoding="utf-8",
            )
            js_tst = ws / "chatx" / "tests" / "javascript" / "mxy" / "chatx" / "TestView.mjs"
            js_tst.parent.mkdir(parents=True, exist_ok=True)
            js_tst.write_text(
                'import test from "node:test";\n'
                f'import {{ View }} from {str(js_lib)!r};\n\n'
                'test("renders bounded failure", () => {\n'
                "  for (let i = 0; i < 120; i += 1) {\n"
                "    console.log(`log_${i}_` + 'L'.repeat(140));\n"
                "  }\n"
                "  new View().renderView();\n"
                "});\n",
                encoding="utf-8",
            )
            proc = subprocess.run(
                [node_bin, "--test", f"--test-reporter={reporter}", str(js_tst)],
                cwd=str(ws),
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
            out = proc.stdout
            self.assertNotEqual(proc.returncode, 0)
            self.assertTrue(
                "JSHEAD_" in out and "_JSTAIL" in out and "FINAL_VERDICT_LINE" in out,
                f"Missing JS error message anchors in {len(out)}B (head={out[ : 120]!r})",
            )
            self.assertTrue(
                "... [TRUNCATED " in out and " CHARS] ..." in out,
                f"Missing 600c char marker in {len(out)}B (head={out[ : 120]!r})",
            )
            for ln in out.splitlines():
                self.assertLessEqual(len(ln), 600)

            rule = "-" * 80
            parts = out.split(f"{rule}\n")
            self.assertGreaterEqual(len(parts), 3)
            framed_blk = f"{rule}\n{parts[1]}{rule}\n"
            self.assertLessEqual(len(framed_blk.encode("utf-8")), 6000)

            paths = tasks.WorkspacePaths(projects_root=ws)
            slices = tasks.TracebackSliceExtractor(paths).extract_from_text(out)
            specs = [s["spec"] for s in slices]
            self.assertTrue(
                "chatx/lib/javascript/mxy/chatx/View.mjs#View.renderView" in specs,
                f"Expected View.renderView slice in {specs!r}",
            )

    def test_style_and_oo_verifiers_clean(self) -> None:
        """Verify OrwStyleVerifier and OoGranularityVerifier pass on B1 files."""
        lib_py = PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "TestLineFormatter.py"
        tst_py = Path(__file__).resolve()
        orw = tasks.OrwStyleVerifier(PROJECTS_ROOT)
        oo = tasks.OoGranularityVerifier(PROJECTS_ROOT)
        self.assertEqual(orw.verify_file(lib_py), [])
        self.assertEqual(orw.verify_file(tst_py), [])
        self.assertEqual(oo.verify_file(lib_py), [])


if __name__ == "__main__":
    unittest.main()
