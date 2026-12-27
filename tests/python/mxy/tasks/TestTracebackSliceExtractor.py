"""Unit tests for mxy.tasks.TracebackSliceExtractor across Python and Node tracebacks."""

import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import quote

PROJECT_ROOT = Path(__file__).resolve().parents[4]
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
if str(LIB_PYTHON) not in sys.path:
    sys.path.insert(0, str(LIB_PYTHON))

from mxy.tasks.SymbolPatchApplier import SymbolPatchApplier  # noqa: E402
from mxy.tasks.TracebackSliceExtractor import TracebackSliceExtractor  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class TestTracebackSliceExtractor(unittest.TestCase):
    """Verify Python unittest and Node --test frame parsing, containment, and slice caps."""

    def setUp(self) -> None:
        TracebackSliceExtractor.clear_memo_cache()
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp_dir.name).resolve()
        for proj in ("tasks", "chatx"):
            for sub in ("bin", "data", "docs", "lib", "tests"):
                (self.root / proj / sub).mkdir(parents=True, exist_ok=True)
        self.paths = WorkspacePaths(projects_root=self.root)

    def tearDown(self) -> None:
        self.tmp_dir.cleanup()

    def test_python_unittest_traceback_prioritizes_lib_method_and_deduplicates(self) -> None:
        svc_path = self.root / "tasks" / "lib" / "python" / "mxy" / "tasks" / "SampleEngine.py"
        svc_path.parent.mkdir(parents=True, exist_ok=True)
        svc_path.write_text(
            "class SampleEngine:\n"
            '    """Demo engine."""\n\n'
            "    def helper(self, val: int) -> int:\n"
            "        if val < 0:\n"
            "            raise ValueError('negative val')\n"
            "        return val * 2\n\n"
            "    def execute(self, val: int) -> int:\n"
            "        return self.helper(val)\n",
            encoding="utf-8",
        )
        test_path = self.root / "tasks" / "tests" / "python" / "mxy" / "tasks" / "TestSampleEngine.py"
        test_path.parent.mkdir(parents=True, exist_ok=True)
        test_path.write_text(
            "import unittest\n\n"
            "class TestSampleEngine(unittest.TestCase):\n"
            "    def test_negative_raises(self) -> None:\n"
            "        eng = SampleEngine()\n"
            "        eng.execute(-5)\n",
            encoding="utf-8",
        )

        log_text = (
            "Traceback (most recent call last):\n"
            '  File "/Library/Frameworks/Python.framework/unittest/case.py", line 58, in testPartExecutor\n'
            "    yield\n"
            f'  File "{test_path}", line 6, in test_negative_raises\n'
            "    eng.execute(-5)\n"
            f'  File "{svc_path}", line 10, in execute\n'
            "    return self.helper(val)\n"
            f'  File "{svc_path}", line 6, in helper\n'
            "    raise ValueError('negative val')\n"
            f'  File "{svc_path}", line 5, in helper\n'
            "    if val < 0:\n"
            "ValueError: negative val\n"
        )

        extractor = TracebackSliceExtractor(self.paths)
        slices = extractor.extract_from_text(log_text)
        specs = [s["spec"] for s in slices]
        self.assertEqual(
            specs,
            [
                "tasks/lib/python/mxy/tasks/SampleEngine.py#SampleEngine.helper",
                "tasks/lib/python/mxy/tasks/SampleEngine.py#SampleEngine.execute",
                "tasks/tests/python/mxy/tasks/TestSampleEngine.py#TestSampleEngine.test_negative_raises",
            ],
        )
        self.assertEqual(slices[0]["symbol"], "SampleEngine.helper")
        self.assertEqual(slices[0]["kind"], "method")
        self.assertEqual(len(slices[0]["sha256"]), 64)
        self.assertIn("raise ValueError('negative val')", slices[0]["content"])

        md = TracebackSliceExtractor.format_slices_markdown(slices)
        self.assertIn("Slice tasks/lib/python/mxy/tasks/SampleEngine.py#SampleEngine.helper", md)
        self.assertIn("````python", md)

    def test_node_test_file_urls_line_window_fallback_and_escape_containment(self) -> None:
        js_mod = self.root / "chatx" / "lib" / "javascript" / "mxy" / "chatx" / "WidgetCtrl.js"
        js_mod.parent.mkdir(parents=True, exist_ok=True)
        js_mod.write_text(
            "export class WidgetCtrl {\n"
            "  /** Evaluates widget count. */\n"
            "  evaluateCount(items) {\n"
            "    if (!Array.isArray(items)) {\n"
            "      throw new TypeError('items must be array');\n"
            "    }\n"
            "    return items.length;\n"
            "  }\n"
            "}\n",
            encoding="utf-8",
        )
        js_test = self.root / "chatx" / "tests" / "javascript" / "mxy" / "chatx" / "TestWidgetCtrl.js"
        js_test.parent.mkdir(parents=True, exist_ok=True)
        js_test.write_text(
            'import test from "node:test";\n'
            'import { WidgetCtrl } from "./WidgetCtrl.js";\n\n'
            'test("rejects non-array input", () => {\n'
            "  const ctrl = new WidgetCtrl();\n"
            "  ctrl.evaluateCount(null);\n"
            "});\n",
            encoding="utf-8",
        )

        outside_file = Path(tempfile.gettempdir()) / "outside_escape_target.py"
        outside_file.write_text("def secret() -> int:\n    return 42\n", encoding="utf-8")
        try:
            mod_url = "file://" + quote(str(js_mod))
            test_url = "file://" + quote(str(js_test))
            node_log = (
                "✖ rejects non-array input (3.14ms)\n"
                "  TypeError: items must be array\n"
                f"      at WidgetCtrl.evaluateCount ({mod_url}:5:13)\n"
                f"      at TestContext.<anonymous> ({test_url}:6:8)\n"
                "      at Test.runInAsyncScope (node:async_hooks:206:9)\n"
                f'  File "{outside_file}", line 2, in secret\n'
                '  File "../outside_escape_target.py", line 2, in secret\n'
            )

            extractor = TracebackSliceExtractor(self.paths, max_slices=4, max_total_bytes=8192)
            slices = extractor.extract_from_text(node_log)
            self.assertEqual(len(slices), 2)
            self.assertEqual(
                slices[0]["spec"],
                "chatx/lib/javascript/mxy/chatx/WidgetCtrl.js#WidgetCtrl.evaluateCount",
            )
            self.assertEqual(slices[1]["kind"], "call_span")
            self.assertEqual(
                slices[1]["spec"],
                "chatx/tests/javascript/mxy/chatx/TestWidgetCtrl.js#test('rejects non-array input')",
            )
            self.assertEqual(
                slices[1]["patch_target"],
                "[PATCH:chatx/tests/javascript/mxy/chatx/TestWidgetCtrl.js] @@ replace test('rejects non-array input')",
            )
            self.assertIn("ctrl.evaluateCount(null);", slices[1]["content"])
        finally:
            outside_file.unlink(missing_ok=True)

    def test_oversized_class_falls_back_to_window_and_respects_byte_budget(self) -> None:
        big_py = self.root / "tasks" / "lib" / "python" / "mxy" / "tasks" / "BigConfig.py"
        big_py.parent.mkdir(parents=True, exist_ok=True)
        filler = "\n".join(f"    CONST_{idx} = '{'x' * 60}'" for idx in range(120))
        big_py.write_text(f"class BigConfig:\n{filler}\n", encoding="utf-8")

        extractor = TracebackSliceExtractor(
            self.paths,
            max_slices=2,
            max_total_bytes=4096,
            max_single_slice_bytes=2048,
        )
        slices = extractor.extract_from_text(
            f'  File "{big_py}", line 50, in <module>\n'
        )
        self.assertEqual(len(slices), 1)
        self.assertEqual(slices[0]["kind"], "line_window")
        self.assertLessEqual(slices[0]["bytes"], 2048)
        self.assertLessEqual(slices[0]["start_line"], 50)
        self.assertGreaterEqual(slices[0]["end_line"], 50)
        self.assertIn("CONST_48", slices[0]["content"])
        self.assertEqual(extractor.extract_from_text("all tests passed cleanly"), [])

    def test_parse_workspace_frames_e_pipe(self) -> None:
        py_mod = self.root / "tasks" / "lib" / "python" / "mxy" / "tasks" / "EPipeEngine.py"
        py_mod.parent.mkdir(parents=True, exist_ok=True)
        py_mod.write_text(
            "class EPipeEngine:\n"
            "    def compute(self, x: int) -> int:\n"
            "        if x == 0:\n"
            "            raise ZeroDivisionError('zero input')\n"
            "        return 10 // x\n",
            encoding="utf-8",
        )
        js_mod = self.root / "chatx" / "lib" / "javascript" / "mxy" / "chatx" / "EPipeView.js"
        js_mod.parent.mkdir(parents=True, exist_ok=True)
        js_mod.write_text(
            "export class EPipeView {\n"
            "  /** Renders badge label. */\n"
            "  renderLabel(val) {\n"
            "    if (!val) throw new Error('missing val');\n"
            "    return String(val);\n"
            "  }\n"
            "}\n",
            encoding="utf-8",
        )
        js_url = "file://" + quote(str(js_mod))
        rule = "E| " + ("-" * 70)
        framed_log = (
            "EPipeEngine.compute ... 142 \u00b5s ERROR\n"
            f"{rule}\n"
            "E| ERROR: EPipeEngine.compute\n"
            "E| Traceback (most recent call last):\n"
            f'E|   File "{py_mod}", line 4, in compute\n'
            "E|     raise ZeroDivisionError('zero input')\n"
            "E| ZeroDivisionError: zero input\n"
            f"{rule}\n"
            "EPipeView.renderLabel ... 215 \u00b5s FAIL\n"
            f"{rule}\n"
            "E| FAIL: EPipeView.renderLabel\n"
            "E| Error: missing val\n"
            f"E|     at EPipeView.renderLabel ({js_url}:4:21)\n"
            f"{rule}\n"
        )
        extractor = TracebackSliceExtractor(self.paths)
        slices = extractor.extract_from_text(framed_log)
        specs = [s["spec"] for s in slices]
        self.assertIn("tasks/lib/python/mxy/tasks/EPipeEngine.py#EPipeEngine.compute", specs)
        self.assertIn("chatx/lib/javascript/mxy/chatx/EPipeView.js#EPipeView.renderLabel", specs)

    def test_extract_full_120l_py_and_js_spans(self) -> None:
        py_test = self.root / "tasks" / "tests" / "python" / "mxy" / "tasks" / "TestLongSpan.py"
        py_test.parent.mkdir(parents=True, exist_ok=True)
        py_body = "\n".join(f"        step_{i} = {i}" for i in range(1, 111))
        py_test.write_text(
            "import unittest\n\n"
            "class TestLongSpan(unittest.TestCase):\n"
            "    def test_full_hundred_lines(self) -> None:\n"
            "        seed = 10\n"
            f"{py_body}\n"
            "        self.assertEqual(seed + step_110, 999)\n",
            encoding="utf-8",
        )
        js_test = self.root / "chatx" / "tests" / "javascript" / "mxy" / "chatx" / "TestLongJs.js"
        js_test.parent.mkdir(parents=True, exist_ok=True)
        js_body = "\n".join(f"  const item_{i} = {i};" for i in range(1, 101))
        js_test.write_text(
            'import test from "node:test";\n'
            'import assert from "node:assert/strict";\n\n'
            'test("long hundred line block", () => {\n'
            "  const headerAnchor = 1;\n"
            f"{js_body}\n"
            "  assert.equal(headerAnchor + item_100, 500);\n"
            "});\n",
            encoding="utf-8",
        )
        js_url = "file://" + quote(str(js_test))
        log_txt = (
            f'  File "{py_test}", line 116, in test_full_hundred_lines\n'
            "    self.assertEqual(seed + step_110, 999)\n"
            f"      at TestContext.<anonymous> ({js_url}:106:10)\n"
        )
        extractor = TracebackSliceExtractor(self.paths)
        slices = extractor.extract_from_text(log_txt)
        by_rel = {s["rel_path"]: s for s in slices}
        py_sl = by_rel["tasks/tests/python/mxy/tasks/TestLongSpan.py"]
        self.assertEqual(py_sl["symbol"], "TestLongSpan.test_full_hundred_lines")
        self.assertIn("def test_full_hundred_lines", py_sl["content"])
        self.assertIn("self.assertEqual(seed + step_110, 999)", py_sl["content"])

        js_sl = by_rel["chatx/tests/javascript/mxy/chatx/TestLongJs.js"]
        self.assertEqual(js_sl["symbol"], "test('long hundred line block')")
        self.assertIn("const headerAnchor = 1;", js_sl["content"])
        self.assertIn("assert.equal(headerAnchor + item_100, 500);", js_sl["content"])

        md = TracebackSliceExtractor.format_slices_markdown(slices)
        self.assertIn(
            "PATCH target: [PATCH:tasks/tests/python/mxy/tasks/TestLongSpan.py] @@ replace TestLongSpan.test_full_hundred_lines",
            md,
        )
        self.assertIn(
            "PATCH target: [PATCH:chatx/tests/javascript/mxy/chatx/TestLongJs.js] @@ replace test('long hundred line block')",
            md,
        )

    def test_extract_over_180l_and_iife_slice(self) -> None:
        huge_py = self.root / "tasks" / "tests" / "python" / "mxy" / "tasks" / "TestOverCap.py"
        huge_py.parent.mkdir(parents=True, exist_ok=True)
        huge_lines = "\n".join(f"        v_{i} = {i}" for i in range(1, 190))
        huge_py.write_text(
            "class TestOverCap:\n"
            "    def test_too_tall(self) -> None:\n"
            f"{huge_lines}\n"
            "        assert v_189 == 0\n",
            encoding="utf-8",
        )
        iife_js = self.root / "chatx" / "lib" / "javascript" / "mxy" / "chatx" / "LegacyIife.js"
        iife_js.parent.mkdir(parents=True, exist_ok=True)
        iife_js.write_text(
            "(function (root) {\n"
            "  root.App = root.App || {};\n"
            "  App.runStep = function (n) {\n"
            "    if (n < 0) throw new Error('bad n');\n"
            "    return n * 2;\n"
            "  };\n"
            "})(globalThis);\n",
            encoding="utf-8",
        )
        iife_url = "file://" + quote(str(iife_js))
        log_txt = (
            f"    at Object.App.runStep ({iife_url}:4:22)\n"
            f'  File "{huge_py}", line 192, in test_too_tall\n'
        )
        slices = TracebackSliceExtractor(self.paths).extract_from_text(log_txt)
        self.assertEqual(len(slices), 2)
        self.assertEqual(slices[0]["symbol"], "App.runStep")
        self.assertEqual(
            slices[0]["patch_target"],
            "[PATCH:chatx/lib/javascript/mxy/chatx/LegacyIife.js] @@ replace App.runStep",
        )
        self.assertEqual(slices[1]["kind"], "line_window")
        self.assertEqual(slices[1]["patch_selector"], "@@ replace TestOverCap.test_too_tall")

    def test_extract_from_text_memoizes_by_key(self) -> None:
        js_mod = self.root / "chatx" / "lib" / "javascript" / "mxy" / "chatx" / "MemoCtrl.js"
        js_mod.parent.mkdir(parents=True, exist_ok=True)
        js_mod.write_text(
            "export class MemoCtrl {\n"
            "  /** Runs step. */\n"
            "  runStep(flag) {\n"
            "    if (!flag) throw new Error('bad flag');\n"
            "    return true;\n"
            "  }\n"
            "}\n",
            encoding="utf-8",
        )
        js_url = "file://" + quote(str(js_mod))
        log_txt = f"  Error: bad flag\n      at MemoCtrl.runStep ({js_url}:4:22)\n"
        sha12, b_len = TracebackSliceExtractor.compute_log_memo_key(log_txt)

        with patch.object(
            SymbolPatchApplier, "index_symbols", wraps=SymbolPatchApplier.index_symbols
        ) as spy_index:
            first = TracebackSliceExtractor(self.paths).extract_from_text(log_txt)
            self.assertEqual(len(first), 1)
            cold_calls = spy_index.call_count
            self.assertGreaterEqual(cold_calls, 1)
            first[0]["symbol"] = "corrupted_by_caller"

            second = TracebackSliceExtractor(self.paths).extract_from_text(
                log_txt, log_sha12=sha12, log_bytes=b_len
            )
            self.assertEqual(spy_index.call_count, cold_calls)
            self.assertEqual(second[0]["symbol"], "MemoCtrl.runStep")
            self.assertIn((sha12, b_len), TracebackSliceExtractor._SLICE_MEMO)

            js_mod.write_text(
                "export class MemoCtrl {\n"
                "  /** Runs updated step. */\n"
                "  runStep(flag) {\n"
                "    if (!flag) throw new Error('updated bad flag');\n"
                "    return 2;\n"
                "  }\n"
                "}\n",
                encoding="utf-8",
            )
            third = TracebackSliceExtractor(self.paths).extract_from_text(log_txt)
            self.assertGreater(spy_index.call_count, cold_calls)
            self.assertTrue("updated bad flag" in third[0]["content"])

    def test_extract_from_text_bounded_thread_memo(self) -> None:
        py_mod = self.root / "tasks" / "lib" / "python" / "mxy" / "tasks" / "BurstMod.py"
        py_mod.parent.mkdir(parents=True, exist_ok=True)
        py_mod.write_text(
            "class BurstMod:\n"
            "    def fail_here(self, idx: int) -> None:\n"
            "        raise RuntimeError(f'boom {idx}')\n",
            encoding="utf-8",
        )
        errors: list[Exception] = []

        def worker(offset: int) -> None:
            try:
                ext = TracebackSliceExtractor(self.paths)
                for idx in range(offset, offset + 25):
                    log_i = (
                        f'  File "{py_mod}", line 3, in fail_here\n'
                        f"RuntimeError: boom {idx}\n"
                    )
                    res = ext.extract_from_text(log_i)
                    if len(res) != 1 or res[0]["symbol"] != "BurstMod.fail_here":
                        raise AssertionError("Unexpected slice result")
            except Exception as exc:  # pragma: no cover
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(k * 20,)) for k in range(4)]
        for thr in threads:
            thr.start()
        for thr in threads:
            thr.join(timeout=5.0)

        self.assertEqual(errors, [])
        self.assertLessEqual(
            len(TracebackSliceExtractor._SLICE_MEMO),
            TracebackSliceExtractor.MEMO_MAX_ENTRIES,
        )


if __name__ == "__main__":
    unittest.main()
