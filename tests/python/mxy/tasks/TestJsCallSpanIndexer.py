"""Unit tests for mxy.tasks.JsCallSpanIndexer top-level JS test/describe span patching."""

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

from mxy.tasks.JsCallSpanIndexer import JsCallSpanIndexer  # noqa: E402
from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.PatchFormatRegistry import PatchFormatRegistry  # noqa: E402
from mxy.tasks.SymbolPatchApplier import SymbolPatchApplier  # noqa: E402


SAMPLE_JS_TEST_FILE = """import test, { describe } from "node:test";
import assert from "node:assert/strict";

function helperFn(x) {
  return /^ok/.test(x);
}

/** Verifies alpha behavior. */
test("alpha handles 'quotes' cleanly", async () => {
  assert.equal(helperFn("ok"), true);
});

describe('Suite Beta', () => {
  test("nested inner test stays scoped", () => {
    assert.ok(true);
  });
});

await test(`gamma template title`, () => {
  assert.equal(2 + 2, 4);
});
"""


class TestJsCallSpanIndexer(unittest.TestCase):
    """Verifies JS test/describe call-span canonicalization, digests, coalescing, and patching."""

    def test_canonicalize_call_spec_quotes(self) -> None:
        self.assertEqual(
            JsCallSpanIndexer.canonicalize_call_spec('test("alpha handles \'quotes\' cleanly")'),
            "test('alpha handles \\'quotes\\' cleanly')",
        )
        self.assertEqual(
            JsCallSpanIndexer.canonicalize_call_spec("test('alpha handles \\'quotes\\' cleanly')"),
            "test('alpha handles \\'quotes\\' cleanly')",
        )
        self.assertEqual(
            JsCallSpanIndexer.canonicalize_call_spec("describe(`Suite Beta`)"),
            "describe('Suite Beta')",
        )
        self.assertIsNone(JsCallSpanIndexer.canonicalize_call_spec("test('two', 'args')"))
        self.assertIsNone(JsCallSpanIndexer.canonicalize_call_spec("test(`dyn ${val}`)"))
        self.assertIsNone(JsCallSpanIndexer.canonicalize_call_spec("test('')"))
        self.assertIsNone(JsCallSpanIndexer.canonicalize_call_spec("otherCall('title')"))

    def test_is_valid_call_spec_cases(self) -> None:
        self.assertTrue(JsCallSpanIndexer.is_valid_call_spec("test('runs cleanly')"))
        self.assertTrue(JsCallSpanIndexer.is_valid_call_spec('describe("HUD & Drawer")'))
        self.assertTrue(SymbolPatchApplier.is_valid_symbol_spec('test("spaced title")'))
        self.assertFalse(JsCallSpanIndexer.is_valid_call_spec("test(123)"))
        self.assertFalse(SymbolPatchApplier.is_valid_symbol_spec("not a symbol"))

    def test_index_call_spans_top_level(self) -> None:
        spans = JsCallSpanIndexer.index_call_spans_from_source(
            SAMPLE_JS_TEST_FILE, SymbolPatchApplier
        )
        symbols = [sp.symbol for sp in spans]
        self.assertEqual(
            symbols,
            [
                "test('alpha handles \\'quotes\\' cleanly')",
                "describe('Suite Beta')",
                "test('gamma template title')",
            ],
        )
        default_spans, d_err = SymbolPatchApplier.index_symbols(SAMPLE_JS_TEST_FILE, ".js")
        self.assertIsNone(d_err)
        assert default_spans is not None
        self.assertEqual([s.kind for s in default_spans if s.kind == "call_span"], [])
        with_calls, c_err = SymbolPatchApplier.index_symbols(
            SAMPLE_JS_TEST_FILE, ".js", include_call_spans=True
        )
        self.assertIsNone(c_err)
        assert with_calls is not None
        self.assertEqual([s.symbol for s in with_calls if s.kind == "call_span"], symbols)
        alpha_span = spans[0]
        self.assertTrue(
            SAMPLE_JS_TEST_FILE[alpha_span.start_char : alpha_span.end_char].startswith(
                "/** Verifies alpha behavior. */"
            )
        )
        gamma_span = spans[2]
        self.assertTrue(
            SAMPLE_JS_TEST_FILE[gamma_span.start_char : gamma_span.end_char].startswith(
                "await test("
            )
        )

    def test_compute_call_span_digests(self) -> None:
        d1 = JsCallSpanIndexer.compute_call_span_digests(SAMPLE_JS_TEST_FILE, SymbolPatchApplier)
        full_digests = SymbolPatchApplier.compute_symbol_digests(SAMPLE_JS_TEST_FILE, ".js")
        for key, sha in d1.items():
            self.assertEqual(full_digests.get(key), sha)

        edited = SAMPLE_JS_TEST_FILE.replace("2 + 2, 4", "3 + 3, 6")
        d2 = SymbolPatchApplier.compute_symbol_digests(edited, ".mjs")
        self.assertEqual(
            d1["describe('Suite Beta')"],
            d2["describe('Suite Beta')"],
        )
        self.assertNotEqual(
            d1["test('gamma template title')"],
            d2["test('gamma template title')"],
        )

        dup_src = "test('dup', () => {});\ntest(\"dup\", () => {});\n"
        self.assertEqual(
            JsCallSpanIndexer.compute_call_span_digests(dup_src, SymbolPatchApplier), {}
        )

    def test_coalesce_same_symbol_hunks(self) -> None:
        applier = SymbolPatchApplier()
        hunks, err = applier.parse_hunks(
            "@@ insert_before describe(\"Suite Beta\")\n"
            "test('pre beta', () => { assert.ok(1); });\n"
            "@@ replace describe('Suite Beta')\n"
            "describe('Suite Beta', () => {\n  test('updated inner', () => {});\n});\n"
            "@@ insert_after describe(`Suite Beta`)\n"
            "test('post beta', () => { assert.ok(2); });\n"
        )
        self.assertIsNone(err)
        assert hunks is not None
        self.assertEqual({hk.symbol for hk in hunks}, {"describe('Suite Beta')"})
        spans = JsCallSpanIndexer.index_call_spans_from_source(
            SAMPLE_JS_TEST_FILE, SymbolPatchApplier
        )
        beta_span = [s for s in spans if s.symbol == "describe('Suite Beta')"][0]
        ops, c_err = JsCallSpanIndexer.coalesce_same_symbol_hunks(
            hunks, beta_span, SAMPLE_JS_TEST_FILE, applier
        )
        self.assertIsNone(c_err)
        assert ops is not None
        self.assertEqual(len(ops), 1)
        self.assertIn("pre beta", ops[0][2])
        self.assertIn("updated inner", ops[0][2])
        self.assertIn("post beta", ops[0][2])

        dup_hunks, _ = applier.parse_hunks(
            "@@ replace describe('Suite Beta')\ndescribe('Suite Beta', () => { assert.ok(1); });\n"
            "@@ replace describe(\"Suite Beta\")\ndescribe(\"Suite Beta\", () => {\n  assert.ok(1);\n})\n"
        )
        assert dup_hunks is not None
        dup_ops, dup_err = JsCallSpanIndexer.coalesce_same_symbol_hunks(
            dup_hunks, beta_span, SAMPLE_JS_TEST_FILE, applier
        )
        self.assertIsNone(dup_err)
        assert dup_ops is not None
        self.assertEqual(len(dup_ops), 1)

        conflict_hunks, _ = applier.parse_hunks(
            "@@ replace describe('Suite Beta')\ndescribe('Suite Beta', () => { assert.ok(1); });\n"
            "@@ replace describe(\"Suite Beta\")\ndescribe('Suite Beta', () => { assert.ok(2); });\n"
        )
        assert conflict_hunks is not None
        bad_ops, bad_err = JsCallSpanIndexer.coalesce_same_symbol_hunks(
            conflict_hunks, beta_span, SAMPLE_JS_TEST_FILE, applier
        )
        self.assertIsNone(bad_ops)
        self.assertIn("Overlapping or conflicting", bad_err or "")

    def test_flow_symbol_patch_js_tests(self) -> None:
        registry = PatchFormatRegistry()
        for suffix in (".js", ".mjs", ".cjs"):
            target = Path(f"TestSample{suffix}")
            patch_body = (
                "@@ replace test('alpha handles \\'quotes\\' cleanly')\n"
                "test('alpha handles \\'quotes\\' cleanly', () => {\n"
                "  assert.equal(helperFn('ok-now'), true);\n"
                "});\n"
                "@@ insert_before describe(\"Suite Beta\")\n"
                "test('inserted before suite', () => {\n"
                "  assert.equal(1, 1);\n"
                "});\n"
                "@@ insert_after describe('Suite Beta')\n"
                "test('inserted after suite', () => {\n"
                "  assert.equal(2, 2);\n"
                "});\n"
                "@@ delete test('gamma template title')\n"
            )
            patched, err = registry.apply_patch(SAMPLE_JS_TEST_FILE, patch_body, target)
            self.assertIsNone(err)
            assert patched is not None
            self.assertIn("ok-now", patched)
            self.assertIn("inserted before suite", patched)
            self.assertIn("inserted after suite", patched)
            self.assertNotIn("gamma template title", patched)

            slc, s_err = registry.extract_slice(
                patched, target, 'test("inserted after suite")'
            )
            self.assertIsNone(s_err)
            assert slc is not None
            self.assertIn("assert.equal(2, 2);", slc["content"])

        verifier = OoGranularityVerifier(PROJECTS_ROOT)
        mod_path = PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "JsCallSpanIndexer.py"
        violations = verifier.inspect_python_file(
            "tasks/lib/python/mxy/tasks/JsCallSpanIndexer.py",
            mod_path.read_text(encoding="utf-8"),
        )
        self.assertEqual(violations, [])

    def test_standalone_applier_without_indexer(self) -> None:
        import importlib.util

        applier_src = PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "SymbolPatchApplier.py"
        with tempfile.TemporaryDirectory() as td:
            pkg_dir = Path(td) / "mxy" / "tasks"
            pkg_dir.mkdir(parents=True, exist_ok=True)
            for name in ("CodeValidator.py", "SymbolPatchApplier.py"):
                (pkg_dir / name).write_text(
                    (PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / name).read_text(encoding="utf-8"),
                    encoding="utf-8",
                )
            saved = sys.modules.pop("mxy.tasks.JsCallSpanIndexer", None)
            sys.modules["mxy.tasks.JsCallSpanIndexer"] = None  # type: ignore[assignment]
            try:
                spec = importlib.util.spec_from_file_location("standalone_spa", pkg_dir / "SymbolPatchApplier.py")
                assert spec is not None and spec.loader is not None
                mod = importlib.util.module_from_spec(spec)
                sys.modules["standalone_spa"] = mod
                spec.loader.exec_module(mod)
                spans, err = mod.SymbolPatchApplier.index_symbols("export class Demo { run() {} }\n", ".js")
                self.assertIsNone(err)
                self.assertTrue(any(s.symbol == "Demo.run" for s in (spans or [])))
            finally:
                sys.modules.pop("standalone_spa", None)
                if saved is not None:
                    sys.modules["mxy.tasks.JsCallSpanIndexer"] = saved
                else:
                    sys.modules.pop("mxy.tasks.JsCallSpanIndexer", None)

    def test_canonicalize_section_and_ext_specs(self) -> None:
        self.assertEqual(
            JsCallSpanIndexer.canonicalize_section_spec("  // @section  Thermal   Kernel  "),
            "@section Thermal Kernel",
        )
        self.assertEqual(
            JsCallSpanIndexer.canonicalize_symbol_spec("@section  Grid & BESS "),
            "@section Grid & BESS",
        )
        self.assertTrue(JsCallSpanIndexer.is_valid_section_spec("@section Constants"))
        self.assertTrue(JsCallSpanIndexer.is_valid_symbol_extension("HCIP.computeMetrics"))
        self.assertTrue(JsCallSpanIndexer.is_valid_symbol_extension("HCIP.prototype.render"))
        self.assertTrue(SymbolPatchApplier.is_valid_symbol_spec("@section Constants"))
        self.assertFalse(JsCallSpanIndexer.is_valid_section_spec("@section   "))
        self.assertFalse(JsCallSpanIndexer.is_valid_symbol_extension("bad..symbol"))

    def test_index_and_patch_classic_iife_spans(self) -> None:
        iife_src = (
            "(function (root) {\n"
            '  "use strict";\n\n'
            "  const DEFAULT_FACTOR = 2;\n"
            "  var skipCommaA = 1, skipCommaB = 2;\n"
            "  function privateLocalOnly() { return 1; }\n\n"
            "  /** Internal scaler. */\n"
            "  const scaleValue = function (x) {\n"
            "    return x * DEFAULT_FACTOR * privateLocalOnly();\n"
            "  };\n\n"
            "  root.HCIP = root.HCIP || {};\n"
            "  HCIP.compute = function (val) {\n"
            "    return scaleValue(val) + 1;\n"
            "  };\n"
            "})(typeof globalThis !== 'undefined' ? globalThis : this);\n"
        )
        spans, err = SymbolPatchApplier.index_symbols(iife_src, ".js", include_call_spans=True)
        self.assertIsNone(err)
        assert spans is not None
        syms = [s.symbol for s in spans]
        self.assertIn("DEFAULT_FACTOR", syms)
        self.assertIn("scaleValue", syms)
        self.assertIn("root.HCIP", syms)
        self.assertIn("HCIP.compute", syms)
        self.assertNotIn("skipCommaA", syms)
        self.assertNotIn("privateLocalOnly", syms)

        bare_iife = "(function () {\n  function localOnly() { return 7; }\n  localOnly();\n})();\n"
        bare_spans, b_err = SymbolPatchApplier.index_symbols(bare_iife, ".js", include_call_spans=True)
        self.assertIsNone(b_err)
        self.assertEqual(bare_spans, [])

        digests = SymbolPatchApplier.compute_symbol_digests(iife_src, ".js")
        self.assertIn("HCIP.compute", digests)
        self.assertIn("DEFAULT_FACTOR", digests)

        registry = PatchFormatRegistry()
        patch_txt = (
            "@@ replace DEFAULT_FACTOR\n"
            "const DEFAULT_FACTOR = 5;\n\n"
            "@@ replace HCIP.compute\n"
            "HCIP.compute = function (val) {\n"
            "  return scaleValue(val) + 10;\n"
            "};\n"
        )
        patched, p_err = registry.apply_patch(iife_src, patch_txt, Path("SimKernel.js"))
        self.assertIsNone(p_err)
        assert patched is not None
        self.assertIn("  const DEFAULT_FACTOR = 5;\n", patched)
        self.assertIn("  HCIP.compute = function (val) {\n    return scaleValue(val) + 10;\n  };\n", patched)
        self.assertTrue(patched.rstrip().endswith("})(typeof globalThis !== 'undefined' ? globalThis : this);"))

    def test_index_and_patch_js_section_blocks(self) -> None:
        sec_src = (
            "(function (root) {\n"
            "  // @section Thermal Constants\n"
            "  const COP = 3.5;\n"
            '  const FAKE = "// @section Not A Real Section";\n\n'
            "  // @section Dispatch Helpers\n"
            "  root.calcHeat = function (mw) {\n"
            "    return mw * COP;\n"
            "  };\n"
            "})(globalThis);\n"
        )
        spans, err = SymbolPatchApplier.index_symbols(sec_src, ".js", include_call_spans=True)
        self.assertIsNone(err)
        assert spans is not None
        sec_syms = [s.symbol for s in spans if s.kind == "section"]
        self.assertEqual(sec_syms, ["@section Thermal Constants", "@section Dispatch Helpers"])

        slc, s_err = SymbolPatchApplier.extract_symbol_slice(
            sec_src, ".js", "// @section Dispatch Helpers"
        )
        self.assertIsNone(s_err)
        assert slc is not None
        self.assertNotIn("})(globalThis);", slc["content"])
        self.assertIn("root.calcHeat", slc["content"])

        applier = SymbolPatchApplier()
        patched, p_err = applier.apply_patch(
            sec_src,
            "@@ replace @section Dispatch Helpers\n"
            "// @section Dispatch Helpers\n"
            "root.calcHeat = function (mw) {\n"
            "  return mw * COP * 2;\n"
            "};\n",
            Path("ThermalKernel.js"),
        )
        self.assertIsNone(p_err)
        assert patched is not None
        self.assertIn("  return mw * COP * 2;\n", patched)
        self.assertTrue(patched.rstrip().endswith("})(globalThis);"))

    def test_adjacent_call_and_section_deletes(self) -> None:
        """Deletes adjacent JS test/describe calls and @section blocks cleanly."""
        applier = SymbolPatchApplier()
        patched_calls, c_err = applier.apply_patch(
            SAMPLE_JS_TEST_FILE,
            "@@ delete describe('Suite Beta')\n"
            "@@ delete test('gamma template title')\n"
            "@@ delete test(\"gamma template title\")\n",
            Path("TestSuite.js"),
        )
        self.assertIsNone(c_err)
        assert patched_calls is not None
        self.assertIn("alpha handles 'quotes' cleanly", patched_calls)
        self.assertNotIn("Suite Beta", patched_calls)
        self.assertNotIn("gamma template title", patched_calls)
        self.assertFalse(patched_calls.endswith("\n\n"))

        sec_src = (
            "(function (root) {\n"
            "  // @section Keep\n"
            "  const A = 1;\n\n"
            "  // @section Drop One\n"
            "  const B = 2;\n\n"
            "  // @section Drop Two\n"
            "  const C = 3;\n"
            "})(globalThis);\n"
        )
        patched_sec, s_err = applier.apply_patch(
            sec_src,
            "@@ delete @section Drop One\n@@ delete // @section Drop Two\n",
            Path("Sections.js"),
        )
        self.assertIsNone(s_err)
        self.assertEqual(
            patched_sec,
            "(function (root) {\n  // @section Keep\n  const A = 1;\n})(globalThis);\n",
        )


if __name__ == "__main__":
    unittest.main()
