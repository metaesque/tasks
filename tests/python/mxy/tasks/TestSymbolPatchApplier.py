"""Unit tests for mxy.tasks.SymbolPatchApplier (.py AST and .js ES6 lexer splicer)."""

import ast
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
if str(LIB_PYTHON) not in sys.path:
    sys.path.insert(0, str(LIB_PYTHON))

from mxy.tasks.SymbolPatchApplier import SymbolPatchApplier  # noqa: E402


class TestSymbolPatchApplier(unittest.TestCase):
    """Verify Python AST & ES6 lexer span splicing, outer-indent alignment, & #Symbol slices."""

    def setUp(self) -> None:
        self.applier = SymbolPatchApplier()

    def test_python_decorators_async_methods_indent_alignment_and_byte_preservation(
        self,
    ) -> None:
        py_src = (
            '"""Module header comment that must remain byte-identical."""\n\n'
            "GLOBAL_BANNER = 'keep  exact   spacing'\n\n\n"
            "@top_deco('alpha')\n"
            "def top_helper(x: int) -> int:\n"
            '    """Top docstring."""\n'
            "    return x + 1\n\n\n"
            "class SampleService:\n"
            '    """Service class."""\n\n'
            "    @staticmethod\n"
            "    def ping() -> str:\n"
            "        return 'pong'\n\n"
            "    async def fetch_count(self, base: int) -> int:\n"
            '        """Async method."""\n'
            "        if base < 0:\n"
            "            return 0\n"
            "        return base * 2\n\n"
            "    def obsolete_hook(self) -> None:\n"
            "        pass\n"
        )
        pipe_ch = chr(124)
        pipe_esc = "\\" + "vert{}"
        patch_txt = (
            "@@ replace SampleService.fetch_count\n"
            "async def fetch_count(self, base: int " + pipe_esc + " None) -> int:\n"
            '    """Updated async method aligned from col 0 to col 4."""\n'
            "    if not base:\n"
            "        return 10\n"
            "    return base * 3\n\n"
            "@@ insert_after SampleService.ping\n"
            "        @classmethod\n"
            "        def version_tag(cls) -> str:\n"
            '            """Inserted method aligned from col 8 to col 4."""\n'
            "            return 'v2'\n\n"
            "@@ delete SampleService.obsolete_hook\n"
            "@@ insert_before top_helper\n"
            "    def pre_helper() -> bool:\n"
            "        return True\n"
        )

        patched, err = self.applier.apply_patch(py_src, patch_txt, Path("SampleService.py"))
        self.assertIsNone(err)
        assert patched is not None
        ast.parse(patched)

        self.assertTrue(
            patched.startswith(
                '"""Module header comment that must remain byte-identical."""\n\n'
                "GLOBAL_BANNER = 'keep  exact   spacing'\n\n\n"
            )
        )
        self.assertIn(
            "\ndef pre_helper() -> bool:\n    return True\n\n@top_deco('alpha')\n",
            patched,
        )
        self.assertIn(
            "    @classmethod\n    def version_tag(cls) -> str:\n",
            patched,
        )
        expected_sig = (
            "    async def fetch_count(self, base: int " + pipe_ch + " None) -> int:\n"
            '        """Updated async method aligned from col 0 to col 4."""\n'
            "        if not base:\n"
            "        return 10\n".replace("        return 10", "            return 10")
            + "        return base * 3\n"
        )
        self.assertIn(expected_sig, patched)
        self.assertNotIn("obsolete_hook", patched)

        slice_info, s_err = SymbolPatchApplier.extract_symbol_slice(
            patched, ".py", "SampleService.version_tag"
        )
        self.assertIsNone(s_err)
        assert slice_info is not None
        self.assertTrue(slice_info["content"].lstrip().startswith("@classmethod"))
        lines = patched.splitlines()
        extracted_from_lines = (
            "\n".join(lines[slice_info["start_line"] - 1 : slice_info["end_line"]]) + "\n"
        )
        self.assertEqual(slice_info["content"], extracted_from_lines)

    def test_javascript_es6_lexer_templates_regexes_comments_jsdoc_and_splicing(self) -> None:
        dol = chr(36)
        pipe_ch = chr(124)
        dpipe_ch = pipe_ch + pipe_ch
        nested_tpl_line = (
            "  return `badge-"
            + dol
            + "{({ inner: `"
            + dol
            + "{{ n: count }.n}` }).inner}-"
            + dol
            + "{label}`;\n"
        )
        regex_and_tpl_lines = (
            "    const ok = /^\\d+\\/[a-z]+"
            + dol
            + "/.test(`"
            + dol
            + "{ratio}/ok`);\n"
        )
        js_src = (
            "// Top header preserved verbatim\n"
            "export const DEFAULT_PATTERN = /\\{[^}]+\\}/gi;\n\n"
            "/** Formats nested template expressions with braces and comments. */\n"
            "export function renderBadge(label, count) {\n"
            "  const ignore = 'not a } brace /* or comment */';\n"
            + nested_tpl_line
            + "}\n\n"
            "/** Controller handling UI state. */\n"
            "export class DemoWidget {\n"
            "  static KIND = 'widget';\n\n"
            "  /** Computes ratio using division, then regex literal after return. */\n"
            "  compute(a, b) {\n"
            "    const ratio = (a + b) / 2;\n"
            + regex_and_tpl_lines
            + "    return ok ? ratio : 0;\n"
            "  }\n\n"
            "  /** Async fetcher with JSDoc. */\n"
            "  async loadItems(items) {\n"
            "    /* } fake closing brace inside block comment */\n"
            "    // } fake closing brace inside line comment\n"
            "    return items.filter(Boolean);\n"
            "  }\n"
            "}\n"
        )

        compute_slice, c_err = SymbolPatchApplier.extract_symbol_slice(
            js_src, ".js", "DemoWidget.compute"
        )
        self.assertIsNone(c_err)
        assert compute_slice is not None
        self.assertTrue(
            compute_slice["content"].strip().startswith("/** Computes ratio using division")
        )
        self.assertEqual(compute_slice["start_line"], 14)
        self.assertEqual(compute_slice["end_line"], 19)
        js_lines = js_src.splitlines()
        expected_js_slice = (
            "\n".join(js_lines[compute_slice["start_line"] - 1 : compute_slice["end_line"]])
            + "\n"
        )
        self.assertEqual(compute_slice["content"], expected_js_slice)

        pipe_esc = "\\" + "vert{}"
        js_patch = (
            "@@ replace DemoWidget.compute\n"
            "/** Computes clamped ratio. */\n"
            "compute(a, b) {\n"
            "  const safeB = b " + pipe_esc + pipe_esc + " 1;\n"
            "  return a / safeB;\n"
            "}\n\n"
            "@@ insert_after DemoWidget.loadItems\n"
            "  /** Resets widget state. */\n"
            "  reset() {\n"
            "    return null;\n"
            "  }\n"
        )
        patched_js, j_err = self.applier.apply_patch(js_src, js_patch, Path("DemoWidget.js"))
        self.assertIsNone(j_err)
        assert patched_js is not None
        self.assertIn("const safeB = b " + dpipe_ch + " 1;", patched_js)
        self.assertIn(
            "  /** Resets widget state. */\n  reset() {\n    return null;\n  }",
            patched_js,
        )
        self.assertIn("export function renderBadge(label, count)", patched_js)

        if shutil.which("node"):
            with tempfile.NamedTemporaryFile(
                "w", suffix=".mjs", encoding="utf-8", delete=False
            ) as tf:
                tf.write(patched_js)
                tmp_p = Path(tf.name)
            try:
                proc = subprocess.run(
                    ["node", "--check", str(tmp_p)],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            finally:
                tmp_p.unlink(missing_ok=True)

    def test_fail_closed_on_missing_ambiguous_overlapping_and_malformed_hunks(self) -> None:
        dup_py = (
            "class Box:\n"
            "    def run(self) -> int:\n"
            "        return 1\n\n"
            "    def run(self) -> int:\n"
            "        return 2\n"
        )
        _, miss_err = self.applier.apply_patch(
            dup_py,
            "@@ replace Box.missing\ndef missing(self):\n    pass\n",
            Path("Box.py"),
        )
        self.assertIsNotNone(miss_err)
        self.assertIn("not found", miss_err or "")

        _, amb_err = self.applier.apply_patch(
            dup_py,
            "@@ replace Box.run\ndef run(self) -> int:\n    return 3\n",
            Path("Box.py"),
        )
        self.assertIsNotNone(amb_err)
        self.assertIn("Ambiguous symbol", amb_err or "")

        clean_py = "class Box:\n    def run(self) -> int:\n        return 1\n"
        for enclosing_conflict in (
            "@@ replace Box\nclass Box:\n    pass\n@@ replace Box.run\ndef run(self):\n    return 2\n",
            "@@ delete Box\n@@ insert_after Box.run\ndef extra(self):\n    return 3\n",
            "@@ replace Box.run\ndef run(self):\n    return 2\n@@ replace Box\nclass Box:\n    pass\n",
        ):
            _, ovl_err = self.applier.apply_patch(clean_py, enclosing_conflict, Path("Box.py"))
            self.assertIsNotNone(ovl_err)
            self.assertIn("Overlapping", ovl_err or "")

        for bad_patch in (
            "stray preamble\n@@ replace Box\nclass Box:\n    pass\n",
            "@@ unknown_op Box\nclass Box:\n    pass\n",
            "@@ replace Box\n\n",
            "@@ delete Box\nshould not be here\n",
            "@@ replace bad..symbol\nx = 1\n",
        ):
            _, b_err = self.applier.apply_patch(clean_py, bad_patch, Path("Box.py"))
            self.assertIsNotNone(b_err, msg="Expected failure for: " + repr(bad_patch))

    def test_same_symbol_composition_before_replace_after_and_conflicts(self) -> None:
        src_py = (
            "class Calc:\n"
            "    def compute(self, x: int) -> int:\n"
            "        return x + 1\n"
        )
        composed_patch = (
            "@@ insert_after Calc.compute\n"
            "def post_hook(self) -> str:\n"
            "    return 'after'\n\n"
            "@@ replace Calc.compute\n"
            "def compute(self, x: int) -> int:\n"
            "    return x * 10\n\n"
            "@@ insert_before Calc.compute\n"
            "def pre_hook(self) -> str:\n"
            "    return 'before'\n"
        )
        patched, err = self.applier.apply_patch(src_py, composed_patch, Path("Calc.py"))
        self.assertIsNone(err)
        assert patched is not None
        ast.parse(patched)
        expected = (
            "class Calc:\n"
            "    def pre_hook(self) -> str:\n"
            "        return 'before'\n\n"
            "    def compute(self, x: int) -> int:\n"
            "    return x * 10\n\n".replace("    return x * 10", "        return x * 10")
            + "    def post_hook(self) -> str:\n"
            "        return 'after'\n"
        )
        self.assertEqual(patched, expected)

        for conflict_patch in (
            "@@ replace Calc.compute\ndef compute(self, x: int) -> int:\n    return 1\n"
            "@@ replace Calc.compute\ndef compute(self, x: int) -> int:\n    return 2\n",
            "@@ delete Calc.compute\n"
            "@@ insert_after Calc.compute\ndef post(self) -> None:\n    pass\n",
            "@@ insert_before Calc.compute\ndef a(self) -> None:\n    pass\n"
            "@@ insert_before Calc.compute\ndef b(self) -> None:\n    pass\n",
        ):
            _, c_err = self.applier.apply_patch(src_py, conflict_patch, Path("Calc.py"))
            self.assertIsNotNone(c_err)
            self.assertIn("Overlapping or conflicting", c_err or "")

    def test_zero_width_insert_before_after_class_coexists_with_method_patches(self) -> None:
        py_src = (
            "class Engine:\n"
            "    def keep_me(self) -> str:\n"
            "        return 'intact'\n\n"
            "    def step(self, n: int) -> int:\n"
            "        return n + 1\n"
        )
        py_patch = (
            "@@ insert_before Engine\n"
            "class HelperConfig:\n"
            "    SCALE = 4\n\n"
            "@@ replace Engine.step\n"
            "def step(self, n: int) -> int:\n"
            "    return n * HelperConfig.SCALE\n\n"
            "@@ insert_after Engine.step\n"
            "def extra_method(self) -> bool:\n"
            "    return True\n\n"
            "@@ insert_after Engine\n"
            "def make_engine() -> Engine:\n"
            "    return Engine()\n"
        )
        patched_py, p_err = self.applier.apply_patch(py_src, py_patch, Path("Engine.py"))
        self.assertIsNone(p_err)
        assert patched_py is not None
        ast.parse(patched_py)
        self.assertIn("class HelperConfig:\n    SCALE = 4\n\nclass Engine:\n", patched_py)
        self.assertIn("    def keep_me(self) -> str:\n        return 'intact'\n", patched_py)
        self.assertIn("    def step(self, n: int) -> int:\n        return n * HelperConfig.SCALE\n", patched_py)
        self.assertIn(
            "    def extra_method(self) -> bool:\n        return True\n\n"
            "def make_engine() -> Engine:\n    return Engine()\n",
            patched_py,
        )

        js_src = (
            "/** Service widget. */\n"
            "export class Widget {\n"
            "  keep() {\n"
            "    return 1;\n"
            "  }\n\n"
            "  render() {\n"
            "    return 'v1';\n"
            "  }\n"
            "}\n"
        )
        js_patch = (
            "@@ insert_before Widget\n"
            "const PREFIX = 'ok';\n\n"
            "@@ replace Widget.render\n"
            "render() {\n"
            "  return PREFIX;\n"
            "}\n\n"
            "@@ insert_after Widget\n"
            "export function createWidget() {\n"
            "  return new Widget();\n"
            "}\n"
        )
        patched_js, j_err = self.applier.apply_patch(js_src, js_patch, Path("Widget.js"))
        self.assertIsNone(j_err)
        assert patched_js is not None
        self.assertTrue(patched_js.startswith("const PREFIX = 'ok';\n\n/** Service widget. */\n"))
        self.assertIn("  keep() {\n    return 1;\n  }\n", patched_js)
        self.assertIn("  render() {\n    return PREFIX;\n  }\n", patched_js)
        self.assertTrue(
            patched_js.endswith("}\n\nexport function createWidget() {\n  return new Widget();\n}\n")
        )

    def test_synthetic_imports_symbol_replaces_existing_and_inserts_at_line1_col0_when_absent(
        self,
    ) -> None:
        py_with_imports = (
            "#!/usr/bin/env python3\n"
            '"""Header docstring kept intact."""\n\n'
            "import os\n"
            "from pathlib import Path\n\n"
            "CONST_LIMIT = 10\n\n"
            "class Runner:\n"
            "    def go(self) -> str:\n"
            "        return str(Path('.'))\n"
        )
        imp_slice, s_err = SymbolPatchApplier.extract_symbol_slice(
            py_with_imports, ".py", "__imports__"
        )
        self.assertIsNone(s_err)
        assert imp_slice is not None
        self.assertEqual(imp_slice["start_line"], 4)
        self.assertEqual(imp_slice["end_line"], 5)
        self.assertEqual(imp_slice["content"], "import os\nfrom pathlib import Path\n")

        patched_py, err_py = self.applier.apply_patch(
            py_with_imports,
            "@@ replace __imports__\nimport concurrent.futures\nimport os\nfrom pathlib import Path\n",
            Path("Runner.py"),
        )
        self.assertIsNone(err_py)
        assert patched_py is not None
        ast.parse(patched_py)
        self.assertTrue(
            patched_py.startswith(
                "#!/usr/bin/env python3\n"
                '"""Header docstring kept intact."""\n\n'
                "import concurrent.futures\n"
                "import os\n"
                "from pathlib import Path\n\n"
                "CONST_LIMIT = 10\n"
            )
        )

        py_no_imports = "class Bare:\n    def ping(self) -> int:\n        return 1\n"
        empty_slice, e_err = SymbolPatchApplier.extract_symbol_slice(
            py_no_imports, ".py", "__imports__"
        )
        self.assertIsNone(e_err)
        assert empty_slice is not None
        self.assertEqual(empty_slice["start_line"], 1)
        self.assertEqual(empty_slice["content"], "")

        patched_bare_py, bare_err = self.applier.apply_patch(
            py_no_imports,
            "@@ replace __imports__\nimport sys\n\n@@ insert_before Bare\nTOP_TAG = 'v1'\n",
            Path("Bare.py"),
        )
        self.assertIsNone(bare_err)
        assert patched_bare_py is not None
        ast.parse(patched_bare_py)
        self.assertEqual(
            patched_bare_py,
            "import sys\n\nTOP_TAG = 'v1'\n\nclass Bare:\n    def ping(self) -> int:\n        return 1\n",
        )

        js_with_imports = (
            "/** Module banner preserved. */\n\n"
            "import {\n"
            "  Alpha,\n"
            "} from './Alpha.js';\n"
            "import './polyfill.js';\n\n"
            "const READY = true;\n"
            "export class App {\n"
            "  run() { return READY && Boolean(Alpha); }\n"
            "}\n"
        )
        patched_js, js_err = self.applier.apply_patch(
            js_with_imports,
            "@@ replace __imports__\nimport { Alpha } from './Alpha.js';\nimport { Beta } from './Beta.js';\n",
            Path("App.js"),
        )
        self.assertIsNone(js_err)
        assert patched_js is not None
        self.assertTrue(
            patched_js.startswith(
                "/** Module banner preserved. */\n\n"
                "import { Alpha } from './Alpha.js';\n"
                "import { Beta } from './Beta.js';\n\n"
                "const READY = true;\n"
            )
        )

        js_no_imports = "export class Solo {\n  ok() { return 1; }\n}\n"
        patched_solo_js, solo_err = self.applier.apply_patch(
            js_no_imports,
            "@@ replace __imports__\nimport { Dep } from './Dep.js';\n",
            Path("Solo.js"),
        )
        self.assertIsNone(solo_err)
        self.assertEqual(
            patched_solo_js,
            "import { Dep } from './Dep.js';\n\nexport class Solo {\n  ok() { return 1; }\n}\n",
        )

    def test_compute_symbol_digests_python_and_javascript(self) -> None:
        import hashlib

        py_src = (
            "def alpha() -> int:\n"
            "    return 7\n\n"
            "class Worker:\n"
            "    def step(self) -> str:\n"
            "        return 'ok'\n"
        )
        digests = SymbolPatchApplier.compute_symbol_digests(py_src, ".py")
        self.assertEqual(set(digests.keys()), {"alpha", "Worker", "Worker.step"})
        for hex_val in digests.values():
            self.assertEqual(len(hex_val), 64)

        slice_info, s_err = SymbolPatchApplier.extract_symbol_slice(
            py_src, ".py", "Worker.step"
        )
        self.assertIsNone(s_err)
        assert slice_info is not None
        expected_sha = hashlib.sha256(slice_info["content"].encode("utf-8")).hexdigest()
        self.assertEqual(digests["Worker.step"], expected_sha)

        crlf_digests = SymbolPatchApplier.compute_symbol_digests(
            py_src.replace("\n", "\r\n"), ".py"
        )
        self.assertEqual(digests, crlf_digests)

        js_src = (
            "export class Greeter {\n"
            "  /** Returns greeting text. */\n"
            "  greet(name) {\n"
            "    return name;\n"
            "  }\n"
            "}\n"
        )
        js_digests = SymbolPatchApplier.compute_symbol_digests(js_src, ".js")
        self.assertIn("Greeter", js_digests)
        self.assertIn("Greeter.greet", js_digests)
        self.assertEqual(SymbolPatchApplier.compute_symbol_digests("def broken(:\n", ".py"), {})
        self.assertEqual(SymbolPatchApplier.compute_symbol_digests("hello", ".md"), {})

    def test_apply_patch_python_class_constants(self) -> None:
        """Verify surgical patching and commuting digests on Python class attributes."""
        py_src = (
            "class HodoBridgeHandler:\n"
            '    """HTTP bridge."""\n\n'
            "    BRIDGE_VERSION = '1.13.7'\n"
            "    DEFAULT_PORT: int = 8766\n"
            "    OBSOLETE_FLAG = True\n\n"
            "    def ping(self) -> str:\n"
            "        return self.BRIDGE_VERSION\n"
        )
        digests_before = SymbolPatchApplier.compute_symbol_digests(py_src, ".py")
        self.assertIn("HodoBridgeHandler.BRIDGE_VERSION", digests_before)
        self.assertIn("HodoBridgeHandler.DEFAULT_PORT", digests_before)

        slc, s_err = SymbolPatchApplier.extract_symbol_slice(
            py_src, ".py", "HodoBridgeHandler.BRIDGE_VERSION"
        )
        self.assertIsNone(s_err)
        assert slc is not None
        self.assertEqual(slc["content"], "    BRIDGE_VERSION = '1.13.7'\n")

        patch_txt = (
            "@@ replace HodoBridgeHandler.BRIDGE_VERSION\n"
            "BRIDGE_VERSION = '1.13.8'\n\n"
            "@@ insert_before HodoBridgeHandler.BRIDGE_VERSION\n"
            "PROTOCOL_REV = 2\n\n"
            "@@ insert_after HodoBridgeHandler.DEFAULT_PORT\n"
            "MAX_CLIENTS: int = 32\n\n"
            "@@ delete HodoBridgeHandler.OBSOLETE_FLAG\n"
        )
        patched, err = self.applier.apply_patch(py_src, patch_txt, Path("HodoBridgeHandler.py"))
        self.assertIsNone(err)
        assert patched is not None
        ast.parse(patched)
        self.assertIn(
            '    """HTTP bridge."""\n\n'
            "    PROTOCOL_REV = 2\n"
            "    BRIDGE_VERSION = '1.13.8'\n"
            "    DEFAULT_PORT: int = 8766\n"
            "    MAX_CLIENTS: int = 32\n\n"
            "    def ping(self) -> str:\n",
            patched,
        )
        self.assertNotIn("OBSOLETE_FLAG", patched)
        digests_after = SymbolPatchApplier.compute_symbol_digests(patched, ".py")
        self.assertEqual(digests_before["HodoBridgeHandler.ping"], digests_after["HodoBridgeHandler.ping"])
        self.assertNotEqual(
            digests_before["HodoBridgeHandler.BRIDGE_VERSION"],
            digests_after["HodoBridgeHandler.BRIDGE_VERSION"],
        )

        ambig_py = (
            "class Ambig:\n"
            "    MODE = 'a'\n"
            "    if True:\n"
            "        MODE = 'b'\n"
        )
        self.assertNotIn("Ambig.MODE", SymbolPatchApplier.compute_symbol_digests(ambig_py, ".py"))
        _, a_err = self.applier.apply_patch(
            ambig_py, "@@ replace Ambig.MODE\nMODE = 'c'\n", Path("Ambig.py")
        )
        self.assertIn("Ambiguous symbol", a_err or "")

    def test_apply_patch_js_class_constants(self) -> None:
        """Verify surgical patching and digests on ES6 class fields and ASI constants."""
        js_src = (
            "/** Central config. */\n"
            "export class GemxConfig {\n"
            "  static FALLBACK_VERSION = '1.13.7'\n"
            "  static TIERS = [\n"
            "    'baseline',\n"
            "    'dev',\n"
            "  ]\n"
            "  static LEGACY_FLAG = true;\n\n"
            "  /** Returns active version. */\n"
            "  static getVersion() {\n"
            "    return GemxConfig.FALLBACK_VERSION;\n"
            "  }\n"
            "}\n"
            "GemxConfig.EXTRA_TAG = 'ok';\n"
        )
        digests_before = SymbolPatchApplier.compute_symbol_digests(js_src, ".js")
        self.assertIn("GemxConfig.FALLBACK_VERSION", digests_before)
        self.assertIn("GemxConfig.TIERS", digests_before)
        self.assertIn("GemxConfig.EXTRA_TAG", digests_before)

        patch_txt = (
            "@@ replace GemxConfig.FALLBACK_VERSION\n"
            "static FALLBACK_VERSION = '1.13.8';\n\n"
            "@@ insert_before GemxConfig.FALLBACK_VERSION\n"
            "static SCHEMA_REV = 4;\n\n"
            "@@ insert_after GemxConfig.TIERS\n"
            "static RFQ_ENABLED = true;\n\n"
            "@@ delete GemxConfig.LEGACY_FLAG\n"
            "@@ replace GemxConfig.EXTRA_TAG\n"
            "GemxConfig.EXTRA_TAG = 'v2';\n"
        )
        patched, err = self.applier.apply_patch(js_src, patch_txt, Path("GemxConfig.js"))
        self.assertIsNone(err)
        assert patched is not None
        self.assertIn("  static SCHEMA_REV = 4;\n  static FALLBACK_VERSION = '1.13.8';\n", patched)
        self.assertIn("  static RFQ_ENABLED = true;\n", patched)
        self.assertNotIn("LEGACY_FLAG", patched)
        self.assertIn("GemxConfig.EXTRA_TAG = 'v2';", patched)
        digests_after = SymbolPatchApplier.compute_symbol_digests(patched, ".js")
        self.assertEqual(digests_before["GemxConfig.getVersion"], digests_after["GemxConfig.getVersion"])

    def test_apply_patch_split(self) -> None:
        """Auto-preserve stdlib and sys.path lines on split-header __imports__ replace."""
        src = (
            '"""Test module."""\n\n'
            "import sys\n"
            "import unittest\n"
            "from pathlib import Path\n\n"
            "LIB_DIR = Path(__file__).resolve().parents[2]\n"
            "if str(LIB_DIR) not in sys.path:\n"
            "    sys.path.insert(0, str(LIB_DIR))\n\n"
            "from mxy.tasks.TaskItem import TaskItem\n\n\n"
            "class TestDemo(unittest.TestCase):\n"
            "    def test_ok(self) -> None:\n"
            "        self.assertTrue(True)\n"
        )
        patch_rep = (
            "@@ replace __imports__\n"
            "import json\n"
            "from mxy.tasks.CodeValidator import CodeValidator\n"
        )
        patched, err = self.applier.apply_patch(src, patch_rep, Path("TestDemo.py"))
        self.assertIsNone(err)
        assert patched is not None
        self.assertTrue("import sys" in patched)
        self.assertTrue("import unittest" in patched)
        self.assertTrue("import json" in patched)
        self.assertTrue("sys.path.insert(0, str(LIB_DIR))" in patched)
        self.assertTrue("from mxy.tasks.CodeValidator import CodeValidator" in patched)
        self.assertFalse("from mxy.tasks.TaskItem import TaskItem" in patched)
        ast.parse(patched)

        _, del_err = self.applier.apply_patch(src, "@@ delete __imports__\n", Path("TestDemo.py"))
        self.assertIsNotNone(del_err)
        self.assertTrue("sys.path bootstrap" in (del_err or ""))

        _, syn_err = self.applier.apply_patch(
            src, "@@ replace __imports__\nfrom mxy.tasks import (\n", Path("TestDemo.py")
        )
        self.assertIsNotNone(syn_err)
        self.assertTrue("Invalid Python syntax" in (syn_err or ""))

    def test_apply_patch_idempotent_py_inserts(self) -> None:
        """Verify idempotent Python insert_before and insert_after on adjacent symbols."""
        base_py = (
            "def top_anchor() -> int:\n"
            "    return 1\n\n\n"
            "class IdemService:\n"
            "    LIMIT = 10\n\n"
            "    def anchor(self, x: int) -> int:\n"
            "        return x + self.LIMIT\n"
        )
        ins_patch = (
            "@@ insert_before top_anchor\n"
            "def pre_top() -> str:\n"
            "    return 'pre'\n\n"
            "@@ insert_before IdemService.LIMIT\n"
            "MIN_LIMIT = 1\n\n"
            "@@ insert_after IdemService.anchor\n"
            "@staticmethod\n"
            "def helper_tag() -> str:\n"
            '    """Return static tag."""\n'
            "    return 'v1'\n"
        )
        once, err1 = self.applier.apply_patch(base_py, ins_patch, Path("IdemService.py"))
        self.assertIsNone(err1)
        assert once is not None
        ast.parse(once)

        twice, err2 = self.applier.apply_patch(once, ins_patch, Path("IdemService.py"))
        self.assertIsNone(err2)
        self.assertEqual(twice, once)

        varied_patch = (
            "@@ insert_after IdemService.anchor\n"
            "        @staticmethod\n"
            "        def helper_tag() -> str:\n"
            '            """Return static tag."""\n'
            '            return "v1"\n\n'
            "@@ replace IdemService.anchor\n"
            "def anchor(self, x: int) -> int:\n"
            "    return x * 2\n"
        )
        combined, err3 = self.applier.apply_patch(once, varied_patch, Path("IdemService.py"))
        self.assertIsNone(err3)
        assert combined is not None
        ast.parse(combined)
        self.assertEqual(combined.count("def helper_tag"), 1)
        self.assertIn("return x * 2", combined)

        distinct_patch = (
            "@@ insert_after IdemService.anchor\n"
            "def distinct_next(self) -> int:\n"
            "    return 99\n"
        )
        with_distinct, err4 = self.applier.apply_patch(combined, distinct_patch, Path("IdemService.py"))
        self.assertIsNone(err4)
        assert with_distinct is not None
        self.assertEqual(with_distinct.count("def distinct_next"), 1)
        self.assertEqual(with_distinct.count("def helper_tag"), 1)

        _, dup_err = self.applier.apply_patch(
            once,
            "@@ insert_after IdemService.anchor\ndef a(self) -> int:\n    return 1\n"
            "@@ insert_after IdemService.anchor\ndef b(self) -> int:\n    return 2\n",
            Path("IdemService.py"),
        )
        self.assertIn("Overlapping or conflicting", dup_err or "")

    def test_apply_patch_idempotent_js_inserts(self) -> None:
        """Verify idempotent ES6 insert_before and insert_after across methods and fields."""
        base_js = (
            "export class IdemPanel {\n"
            "  static VERSION = '1.0';\n\n"
            "  /** Renders panel state. */\n"
            "  render() {\n"
            "    return IdemPanel.VERSION;\n"
            "  }\n"
            "}\n"
        )
        ins_js = (
            "@@ insert_before IdemPanel.VERSION\n"
            "static KIND = 'hud';\n\n"
            "@@ insert_after IdemPanel.render\n"
            "/** Resets panel state. */\n"
            "reset() {\n"
            "  return 'idle';\n"
            "}\n\n"
            "@@ insert_after IdemPanel\n"
            "export function makePanel() {\n"
            "  return new IdemPanel();\n"
            "}\n"
        )
        once_js, err1 = self.applier.apply_patch(base_js, ins_js, Path("IdemPanel.js"))
        self.assertIsNone(err1)
        assert once_js is not None

        quote_and_semi_variant = (
            "@@ insert_before IdemPanel.VERSION\n"
            'static KIND = "hud"\n\n'
            "@@ insert_after IdemPanel.render\n"
            "/** Updated comment ignored by token comparison. */\n"
            "reset() { return \"idle\"; }\n\n"
            "@@ insert_after IdemPanel\n"
            "export function makePanel() { return new IdemPanel(); }\n"
        )
        twice_js, err2 = self.applier.apply_patch(once_js, quote_and_semi_variant, Path("IdemPanel.js"))
        self.assertIsNone(err2)
        self.assertEqual(twice_js, once_js)

        move_via_del_and_ins = (
            "@@ delete IdemPanel.reset\n"
            "@@ insert_after IdemPanel.render\n"
            "/** Re-inserted alongside delete must survive. */\n"
            "reset() {\n"
            "  return 'idle';\n"
            "}\n"
        )
        moved_js, err3 = self.applier.apply_patch(once_js, move_via_del_and_ins, Path("IdemPanel.js"))
        self.assertIsNone(err3)
        assert moved_js is not None
        self.assertEqual(moved_js.count("reset()"), 1)

    def test_apply_patch_idempotent_imports(self) -> None:
        """Verify idempotent full and partial import deduplication inside __imports__."""
        split_py = (
            "import json\n"
            "import sys\n"
            "from pathlib import Path\n\n"
            "sys.path.insert(0, '/tmp')\n\n"
            "from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402\n\n\n"
            "class BootRunner:\n"
            "    def run(self) -> int:\n"
            "        return 1\n"
        )
        noop_py, err1 = self.applier.apply_patch(
            split_py,
            "@@ insert_before __imports__\nimport json\n\n"
            "@@ insert_after __imports__\nfrom mxy.tasks.WorkspacePaths import WorkspacePaths\n",
            Path("BootRunner.py"),
        )
        self.assertIsNone(err1)
        self.assertEqual(noop_py, split_py)

        partial_py, err2 = self.applier.apply_patch(
            split_py,
            "@@ insert_after __imports__\n"
            "from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402\n"
            "from mxy.tasks.CodeValidator import CodeValidator  # noqa: E402\n",
            Path("BootRunner.py"),
        )
        self.assertIsNone(err2)
        assert partial_py is not None
        ast.parse(partial_py)
        self.assertEqual(partial_py.count("import WorkspacePaths"), 1)
        self.assertEqual(partial_py.count("import CodeValidator"), 1)

        js_mod = (
            "import {\n  Alpha,\n} from './Alpha.js';\n"
            "import './boot.js';\n\n"
            "export class Mod {\n  ok() { return Boolean(Alpha); }\n}\n"
        )
        js_imp_patch = (
            "@@ insert_after __imports__\n"
            'import { Alpha } from "./Alpha.js";\n'
            "import { Beta } from './Beta.js';\n"
        )
        once_js, j_err1 = self.applier.apply_patch(js_mod, js_imp_patch, Path("Mod.js"))
        self.assertIsNone(j_err1)
        assert once_js is not None
        self.assertEqual(once_js.count("Alpha.js"), 1)
        self.assertEqual(once_js.count("Beta.js"), 1)

        twice_js, j_err2 = self.applier.apply_patch(once_js, js_imp_patch, Path("Mod.js"))
        self.assertIsNone(j_err2)
        self.assertEqual(twice_js, once_js)

    def test_apply_patch_classic_iife_and_sections(self) -> None:
        """Verify classic-IIFE namespace/const splicing and @section blocks preserve outer wrapper."""
        iife_js = (
            "!function (ns) {\n"
            "  // @section Rates\n"
            "  const BASE_RATE = 12;\n\n"
            "  // @section Api\n"
            "  ns.quote = function (units) {\n"
            "    return units * BASE_RATE;\n"
            "  };\n"
            "}(globalThis);\n"
        )
        patched, err = self.applier.apply_patch(
            iife_js,
            "@@ replace BASE_RATE\nconst BASE_RATE = 20;\n\n"
            "@@ insert_after ns.quote\n"
            "ns.doubleQuote = function (units) {\n"
            "  return ns.quote(units) * 2;\n"
            "};\n",
            Path("PricingIife.js"),
        )
        self.assertIsNone(err)
        assert patched is not None
        self.assertIn("  const BASE_RATE = 20;\n", patched)
        self.assertIn("  ns.doubleQuote = function (units) {\n", patched)
        self.assertTrue(patched.rstrip().endswith("}(globalThis);"))

        sec_patched, sec_err = self.applier.apply_patch(
            patched,
            "@@ replace @section Rates\n// @section Rates\nconst BASE_RATE = 25;\n",
            Path("PricingIife.js"),
        )
        self.assertIsNone(sec_err)
        assert sec_patched is not None
        self.assertIn("  const BASE_RATE = 25;\n", sec_patched)
        self.assertIn("ns.doubleQuote", sec_patched)

    def test_apply_patch_adjacent_deletes(self) -> None:
        """Coalesces adjacent Python and JS deletes without separator collisions."""
        py_src = (
            "def first_fn() -> int:\n    return 1\n\n\ndef second_fn() -> int:\n    return 2\n\n\n"
            'class Worker:\n    """Worker doc."""\n\n    FLAG_A = 1\n    FLAG_B = 2\n\n'
            "    def keep(self) -> int:\n        return 10\n\n"
            "    def old_one(self) -> int:\n        return 20\n\n"
            "    def old_two(self) -> int:\n        return 30\n"
        )
        patched_py, py_err = self.applier.apply_patch(
            py_src,
            "@@ delete first_fn\n@@ delete Worker.FLAG_A\n@@ delete Worker.FLAG_B\n"
            "@@ delete Worker.old_two\n@@ delete Worker.old_one\n",
            Path("Worker.py"),
        )
        self.assertIsNone(py_err)
        assert patched_py is not None
        ast.parse(patched_py)
        self.assertEqual(
            patched_py,
            "def second_fn() -> int:\n    return 2\n\n\nclass Worker:\n"
            '    """Worker doc."""\n\n    def keep(self) -> int:\n        return 10\n',
        )
        js_src = (
            "export class Panel {\n  static A = 1;\n  static B = 2;\n\n"
            "  keep() { return 1; }\n\n  drop1() { return 2; }\n\n  drop2() { return 3; }\n}\n"
        )
        patched_js, js_err = self.applier.apply_patch(
            js_src, "@@ delete Panel.A\n@@ delete Panel.B\n@@ delete Panel.drop1\n@@ delete Panel.drop2\n", Path("Panel.js")
        )
        self.assertIsNone(js_err)
        self.assertEqual(patched_js, "export class Panel {\n  keep() { return 1; }\n}\n")
        _, encl_err = self.applier.apply_patch(js_src, "@@ delete Panel\n@@ delete Panel.keep\n", Path("Panel.js"))
        self.assertIn("Overlapping or conflicting", encl_err or "")

    def test_apply_patch_dedupe_repeat_hunks(self) -> None:
        """Deduplicates identical repeat hunks on one symbol and rejects conflicts."""
        py_src = "class Calc:\n    def add(self, x: int) -> int:\n        return x + 1\n"
        dup_py = (
            "@@ insert_before Calc.add\nSTEP = 5\n@@ insert_before Calc.add\n    STEP = 5\n"
            "@@ replace Calc.add\ndef add(self, x: int) -> int:\n    return x + self.STEP\n"
            "@@ replace Calc.add\n    def add(self, x: int) -> int:\n        return x + self.STEP\n"
            "@@ insert_after Calc.add\ndef sub(self, x: int) -> int:\n    return x - self.STEP\n"
            "@@ insert_after Calc.add\ndef sub(self, x: int) -> int:\n    return x - self.STEP\n"
        )
        patched_py, err_py = self.applier.apply_patch(py_src, dup_py, Path("Calc.py"))
        self.assertIsNone(err_py)
        assert patched_py is not None
        ast.parse(patched_py)
        self.assertEqual((patched_py.count("STEP = 5"), patched_py.count("def add"), patched_py.count("def sub")), (1, 1, 1))
        js_src = "export class Box {\n  val() { return 'a'; }\n}\n"
        patched_js, err_js = self.applier.apply_patch(
            js_src, "@@ replace Box.val\nval() { return 'b'; }\n@@ replace Box.val\n  val() { return \"b\" }\n", Path("Box.js")
        )
        self.assertIsNone(err_js)
        self.assertEqual((patched_js or "").count("val()"), 1)
        _, conflict_js_err = self.applier.apply_patch(
            js_src, "@@ replace Box.val\nval() { return 'b'; }\n@@ replace Box.val\nval() { return 'c'; }\n", Path("Box.js")
        )
        self.assertIn("Overlapping or conflicting", conflict_js_err or "")

    def test_apply_patch_coalesce_adjacent_writes(self) -> None:
        """Coalesces touching/adjacent replace and gap insert hunks cleanly."""
        py_src = (
            "class Chain:\n    A = 1\n    B = 2\n"
            "    def first(self) -> int:\n        return 1\n"
            "    def second(self) -> int:\n        return 2\n"
        )
        patch_py = (
            "@@ replace Chain.A\nA = 10\n@@ insert_after Chain.A\nMID = 15\n"
            "@@ insert_before Chain.B\nMID = 15\n@@ replace Chain.B\nB = 20\n"
            "@@ insert_after Chain.first\ndef bridge_one(self) -> int:\n    return 11\n"
            "@@ insert_before Chain.second\ndef bridge_two(self) -> int:\n    return 12\n"
            "@@ replace Chain.second\ndef second(self) -> int:\n    return 22\n"
        )
        out_py, err = self.applier.apply_patch(py_src, patch_py, Path("Chain.py"))
        self.assertIsNone(err)
        assert out_py is not None
        ast.parse(out_py)
        self.assertEqual(out_py.count("MID = 15"), 1)
        self.assertIn("    A = 10\n    MID = 15\n    B = 20\n", out_py)
        self.assertIn("def bridge_one(self) -> int:\n        return 11\n\n    def bridge_two", out_py)
        self.assertIn("def second(self) -> int:\n        return 22\n", out_py)


if __name__ == "__main__":
    unittest.main()
