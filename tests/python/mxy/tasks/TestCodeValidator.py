"""Unit tests for mxy.tasks.CodeValidator syntax checks, 80-col formatting, & MD lead-ins."""

import subprocess
import sys
import unittest
from pathlib import Path
from typing import Any, List
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
if str(LIB_PYTHON) not in sys.path:
    sys.path.insert(0, str(LIB_PYTHON))

from mxy.tasks.CodeValidator import CodeValidator  # noqa: E402
from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402


class TestCodeValidator(unittest.TestCase):
    """Verifies Python AST, JSON, JS memoization, 80-col auto-format, and MD lead-in caps."""

    def setUp(self) -> None:
        CodeValidator.clear_js_syntax_cache()
        self.v = CodeValidator()

    def test_validate_file_content_python(self) -> None:
        norm, err = self.v.validate_file_content("tasks/bin/ok.py", Path("ok.py"), "x = 1 + 2")
        self.assertIsNone(err)
        self.assertEqual(norm, "x = 1 + 2\n")

        _, bad_err = self.v.validate_file_content(
            "tasks/bin/bad.py", Path("bad.py"), "def broken(:\n    pass"
        )
        self.assertIsNotNone(bad_err)
        self.assertIn("SyntaxError", bad_err or "")

        bad_indent_py = (
            "def fn():\n    try:\n        return 1\n"
            "        except ValueError:\n        return 0\n"
        )
        _, indent_err = self.v.validate_file_content(
            "tasks/bin/bad_indent.py", Path("bad_indent.py"), bad_indent_py
        )
        self.assertIsNotNone(indent_err)
        self.assertIn("SyntaxError", indent_err or "")

    def test_validate_file_content_py_compile(self) -> None:
        """Fails closed via compile() on PEP 236 duplicate docstrings and bare return."""
        import ast as _ast
        import time as _time

        valid_future = (
            '"""Single module docstring."""\n\n'
            "from __future__ import annotations\n\n"
            "def ok(x: int) -> int:\n"
            "    return x + 1\n"
        )
        norm_ok, err_ok = self.v.validate_file_content(
            "tasks/bin/ok_future.py", Path("ok_future.py"), valid_future
        )
        self.assertIsNone(err_ok)
        self.assertTrue("from __future__ import annotations" in norm_ok)

        dup_doc_future = (
            '"""First docstring."""\n'
            '"""Duplicate docstring before future import."""\n'
            "from __future__ import annotations\n\n"
            "x = 1\n"
        )
        self.assertIsNotNone(_ast.parse(dup_doc_future))

        best_ms = 999.0
        err_dup = None
        for _ in range(4):
            t0 = _time.perf_counter()
            _, err_dup = self.v.validate_file_content(
                "tasks/bin/dup_future.py", Path("dup_future.py"), dup_doc_future
            )
            best_ms = min(best_ms, (_time.perf_counter() - t0) * 1000.0)
            if best_ms < 2.0:
                break
        self.assertIsNotNone(err_dup)
        self.assertTrue(
            "from __future__ imports must occur at the beginning" in (err_dup or ""),
            f"Unexpected future-import error: {err_dup!r}",
        )
        self.assertLess(best_ms, 10.0)

        bare_return = "def ok() -> int:\n    return 1\nreturn 2\n"
        self.assertIsNotNone(_ast.parse(bare_return))
        _, err_ret = self.v.validate_file_content(
            "tasks/bin/bare_ret.py", Path("bare_ret.py"), bare_return
        )
        self.assertIsNotNone(err_ret)
        self.assertTrue("'return' outside function" in (err_ret or ""))

    def test_strip_outer_fence_five_backticks(self) -> None:
        f5 = "\x60" * 5
        fenced = [f5 + "text", '{"replies_to_stage": []}', f5]
        stripped = self.v.strip_outer_fence(fenced)
        self.assertEqual(stripped, ['{"replies_to_stage": []}'])

    def test_validate_json_block_valid(self) -> None:
        parsed, err = self.v.validate_json_block('{"quotes_extracted": [1, 2]}')
        self.assertIsNone(err)
        self.assertEqual(parsed, {"quotes_extracted": [1, 2]})

    def test_validate_file_content_md_links(self) -> None:
        tick = "\x60"
        corrupted_md = (
            f"*   Permissions: {tick}https://gemini.google.com/*{tick} and "
            f"{tick}http://127.0.0.1:8766/*{tick}\n"
            "*   External doc: https://example.com/spec\n"
        )
        norm, err = self.v.validate_file_content(
            "chatx/docs/IMPLEMENTATION.md", Path("IMPLEMENTATION.md"), corrupted_md
        )
        self.assertIsNone(err)
        self.assertIn(f"{tick}https://gemini.google.com/*{tick}", norm)
        self.assertIn(f"{tick}http://127.0.0.1:8766/*{tick}", norm)
        self.assertIn("https://example.com/spec", norm)

    def test_validate_file_content_pipe_escapes(self) -> None:
        esc = "\\" + "vert{}"
        double_esc = esc + esc

        py_src = f"def combine(a: int | None, b: int) -> int:\n    return (a or 0) {esc} b\n"
        py_norm, py_err = self.v.validate_file_content(
            "tasks/lib/python/mxy/tasks/Mod.py", Path("Mod.py"), py_src
        )
        self.assertIsNone(py_err)
        self.assertEqual(
            py_norm,
            "def combine(a: int | None, b: int) -> int:\n    return (a or 0) | b\n",
        )

        js_src = f"export const pick = (a, b) => a {double_esc} b;\n"
        js_norm, js_err = self.v.validate_file_content(
            "chatx/lib/javascript/mxy/chatx/Mod.js", Path("Mod.js"), js_src
        )
        self.assertIsNone(js_err)
        self.assertEqual(js_norm, "export const pick = (a, b) => a || b;\n")

        json_src = f'{{"pattern": "HIGH{esc}MED{esc}LOW"}}'
        json_norm, json_err = self.v.validate_file_content(
            "config/sample.json", Path("sample.json"), json_src
        )
        self.assertIsNone(json_err)
        self.assertEqual(json_norm, '{"pattern": "HIGH|MED|LOW"}\n')

        for ext_name, raw_body in (
            ("script.sh", f"grep -E 'a{esc}b' file.txt"),
            ("styles.css", f"[data-lang{esc}='en'] {{ color: red; }}"),
            ("index.html", f"<div data-expr='a {double_esc} b'></div>"),
            ("types.ts", f"export type Kind = 'a' {esc} 'b';"),
        ):
            c_norm = self.v.normalize_chunk(Path(ext_name), raw_body)
            self.assertNotIn(esc, c_norm, msg=f"Expected pipe escape normalized in {ext_name}")
            self.assertIn("|", c_norm)

        for prose_name in ("README.md", "NOTES.markdown", "raw_notes.txt", "plain.text"):
            prose_src = f"Documenting stream macro {esc} in prose.\n"
            p_norm, p_err = self.v.validate_file_content(
                f"tasks/docs/{prose_name}", Path(prose_name), prose_src
            )
            self.assertIsNone(p_err)
            self.assertEqual(p_norm, prose_src)

    def test_validate_file_content_js_cache_hit(self) -> None:
        js_payload = "export function add(a, b) { return a + b; }\n"
        ok_proc = subprocess.CompletedProcess(["node", "--check"], 0, stdout="", stderr="")
        with (
            patch("mxy.tasks.CodeValidator.shutil.which", return_value="/usr/local/bin/node"),
            patch("mxy.tasks.CodeValidator.subprocess.run", return_value=ok_proc) as mock_run,
        ):
            v_fresh = CodeValidator()
            _, err1 = v_fresh.validate_file_content("chatx/lib/A.js", Path("A.js"), js_payload)
            _, err2 = v_fresh.validate_file_content("chatx/lib/B.js", Path("B.js"), js_payload)
            self.assertIsNone(err1)
            self.assertIsNone(err2)
            self.assertEqual(mock_run.call_count, 1)

            _, err_mjs = v_fresh.validate_file_content("chatx/lib/A.mjs", Path("A.mjs"), js_payload)
            self.assertIsNone(err_mjs)
            self.assertEqual(mock_run.call_count, 2)

    def test_validate_file_content_js_cache_error(self) -> None:
        bad_js = "export function broken( { return 1; }\n"
        fail_proc = subprocess.CompletedProcess(
            ["node", "--check"], 1, stdout="", stderr="SyntaxError: Unexpected token '{'"
        )
        with (
            patch("mxy.tasks.CodeValidator.shutil.which", return_value="/usr/local/bin/node"),
            patch("mxy.tasks.CodeValidator.subprocess.run", return_value=fail_proc) as mock_run,
        ):
            v_fresh = CodeValidator()
            _, err1 = v_fresh.validate_file_content("chatx/lib/Bad1.js", Path("Bad1.js"), bad_js)
            _, err2 = v_fresh.validate_file_content("chatx/lib/Bad2.js", Path("Bad2.js"), bad_js)
            self.assertEqual(mock_run.call_count, 1)
            self.assertIn("[FILE:chatx/lib/Bad1.js]", err1 or "")
            self.assertIn("[FILE:chatx/lib/Bad2.js]", err2 or "")
            self.assertIn("Unexpected token", err2 or "")

    def test_maybe_format_code_and_seatbelt_skip(self) -> None:
        """Formats Python/JS at 80 cols idempotently, skips missing binaries, & guards MAIN-world."""
        calls: List[List[str]] = []

        def fake_which(name: str) -> str | None:
            return {"ruff": "/opt/bin/ruff", "prettier": "/opt/bin/prettier"}.get(name)

        def fake_run(argv: List[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
            calls.append(list(argv))
            raw_in = str(kwargs.get("input") or "")
            if "ruff" in argv[0]:
                out = "def calc(\n    alpha: int,\n    bravo: int,\n) -> int:\n    return alpha + bravo\n"
                return subprocess.CompletedProcess(argv, 0, stdout=out, stderr="")
            if "prettier" in argv[0]:
                out = "export function greet(name) {\n  return name.trim();\n}\n"
                return subprocess.CompletedProcess(argv, 0, stdout=out, stderr="")
            return subprocess.CompletedProcess(argv, 0, stdout=raw_in, stderr="")

        fmt_v = CodeValidator(which_fn=fake_which, run_cmd=fake_run, auto_format=True)
        py_once, py_err = fmt_v.validate_file_content(
            "tasks/lib/Mod.py", Path("Mod.py"), "def calc(alpha:int,bravo:int)->int: return alpha+bravo\n"
        )
        self.assertIsNone(py_err)
        self.assertEqual(
            py_once,
            "def calc(\n    alpha: int,\n    bravo: int,\n) -> int:\n    return alpha + bravo\n",
        )
        self.assertIn("--line-length", calls[0])
        self.assertIn("80", calls[0])
        py_twice = fmt_v.maybe_format_code("tasks/lib/Mod.py", Path("Mod.py"), py_once)
        self.assertEqual(py_twice, py_once)

        js_once, js_err = fmt_v.validate_file_content(
            "chatx/lib/Mod.js", Path("Mod.js"), "export function greet( name ){return name.trim()}\n"
        )
        self.assertIsNone(js_err)
        self.assertEqual(js_once, "export function greet(name) {\n  return name.trim();\n}\n")
        self.assertIn("--print-width", calls[-1])

        main_world_js = "export class K { static getMainWorldBootstrap() { return function(){return 1;}; } }\n"
        self.assertEqual(
            fmt_v.maybe_format_code("core/lib/K.js", Path("K.js"), main_world_js),
            main_world_js,
        )

        capped = fmt_v.maybe_format_code(
            "tasks/lib/Mod.py", Path("Mod.py"), "def calc(alpha:int,bravo:int)->int: return 1\n", max_lines=2
        )
        self.assertEqual(capped, "def calc(alpha:int,bravo:int)->int: return 1\n")

        jailed_v = CodeValidator(which_fn=lambda _n: None, auto_format=True)
        raw_py = "x=1+2\n"
        norm_jailed, j_err = jailed_v.validate_file_content("tasks/lib/J.py", Path("J.py"), raw_py)
        self.assertIsNone(j_err)
        self.assertEqual(norm_jailed, raw_py)

    def test_check_markdown_bold_lead_ins(self) -> None:
        """Accepts <=100-char bold lead-ins and fenced >100-char lines while rejecting >100-char prose bullets."""
        ok_label = "A" * 100
        long_label = "B" * 101
        valid_md = (
            "# Spec\n\n"
            f"- **{ok_label}:** Concise explanation body.\n"
            f"- **{ok_label}**: Colon outside bold also passes.\n\n"
            "````markdown\n"
            f"- **{long_label}:** Inside fenced example so ignored.\n"
            "````\n"
        )
        _, ok_err = self.v.validate_file_content("tasks/docs/SPEC.md", Path("SPEC.md"), valid_md)
        self.assertIsNone(ok_err)

        bad_md = f"# Spec\n\n- [ ] **{long_label}:** Over 100-char lead-in.\n"
        _, bad_err = self.v.validate_file_content("tasks/docs/SPEC.md", Path("SPEC.md"), bad_md)
        self.assertIsNotNone(bad_err)
        self.assertIn("exceeds 100 chars (101 chars)", bad_err or "")
        self.assertIn("line 3", bad_err or "")

    def test_normalize_chunk_md_auto_unbold(self) -> None:
        """Auto-unbolds oversized parenthetical bullet lead-ins and reports all errors."""
        import re as _re
        import warnings as _warnings

        with _warnings.catch_warnings(record=True) as caught:
            _warnings.simplefilter("always")
            _re.compile(CodeValidator.MD_BOLD_LEAD_IN_RE.pattern)
        self.assertEqual([w for w in caught if issubclass(w.category, FutureWarning)], [])

        detail = "detail_token_" * 8
        fenced_long = "Z" * 105
        src_md = (
            "# Release Notes\n\n"
            f"- **Entity ({detail}):** Preserves colon and body **bold**.\n"
            f"* **SecondItem ({detail})**: Colon outside bold also normalizes.\n"
            f"1. [x] **NestedItem (outer ({detail}) inner):** Handles nested parens.\n"
            f"- [ ] **TaskItem ({detail}):** Unchecked task bullet normalizes.\n"
            "- **Short (kept):** Under cap stays untouched.\n\n"
            "````markdown\n"
            f"- **FencedEntity ({detail}):** Fenced example stays untouched.\n"
            f"- **{fenced_long}:** Fenced oversized stays untouched.\n"
            "````\n"
        )
        norm_md, err_ok = self.v.validate_file_content(
            "tasks/docs/NOTES.md", Path("NOTES.md"), src_md
        )
        self.assertIsNone(err_ok)
        self.assertTrue(f"- **Entity** ({detail}): Preserves colon and body **bold**.\n" in norm_md)
        self.assertTrue(f"* **SecondItem** ({detail}): Colon outside bold also normalizes.\n" in norm_md)
        self.assertTrue(f"1. [x] **NestedItem** (outer ({detail}) inner): Handles nested parens.\n" in norm_md)
        self.assertTrue(f"- [ ] **TaskItem** ({detail}): Unchecked task bullet normalizes.\n" in norm_md)
        self.assertTrue("- **Short (kept):** Under cap stays untouched.\n" in norm_md)
        self.assertTrue(f"- **FencedEntity ({detail}):** Fenced example stays untouched.\n" in norm_md)
        self.assertEqual(self.v.normalize_chunk(Path("NOTES.md"), norm_md), norm_md)

        bad_a = "A" * 102
        bad_b = "B" * 104
        multi_bad = (
            "# Governance\n\n"
            f"- **{bad_a}:** First violation.\n"
            "- **Clean:** Valid middle bullet.\n"
            f"- [ ] **{bad_b}:** Second checkbox violation.\n"
            "- Inline `backtick_span` in AGENTS sheet.\n"
        )
        _, multi_err = self.v.validate_file_content(
            "tasks/docs/AGENTS.md", Path("AGENTS.md"), multi_bad
        )
        self.assertIsNotNone(multi_err)
        err_txt = multi_err or ""
        self.assertTrue("line 3" in err_txt and "102 chars" in err_txt, err_txt)
        self.assertTrue("line 5" in err_txt and "104 chars" in err_txt, err_txt)
        self.assertTrue("line 6" in err_txt and "inline backtick" in err_txt, err_txt)

    def test_compact_line_cliffs_py_and_js(self) -> None:
        """Verify 111-122L method and 751-775L class call-wraps auto-compact idempotently."""
        wrapped_call = (
            "        total += self.combine(\n"
            "            alpha,\n"
            "            bravo,\n"
            "        )\n"
        )
        method_116 = (
            "class SampleCliff:\n"
            '    """Sample class."""\n'
            "    def compute(self, alpha: int, bravo: int) -> int:\n"
            '        """Compute sum."""\n'
            "        total = 0\n"
            + (wrapped_call * 28)
            + "        return total\n"
        )
        compacted_m, err_m = self.v.validate_file_content(
            "tasks/lib/python/mxy/tasks/SampleCliff.py", Path("SampleCliff.py"), method_116
        )
        self.assertIsNone(err_m)
        verifier = OoGranularityVerifier(PROJECTS_ROOT)
        self.assertEqual(
            verifier.inspect_python_file(
                "tasks/lib/python/mxy/tasks/SampleCliff.py", compacted_m
            ),
            [],
        )
        self.assertEqual(
            self.v.compact_line_cliffs(
                "tasks/lib/python/mxy/tasks/SampleCliff.py", Path("SampleCliff.py"), compacted_m
            ),
            compacted_m,
        )

        methods_15 = []
        for idx in range(15):
            methods_15.append(
                f"    def step_{idx:02d}(self, alpha: int, bravo: int) -> int:\n"
                '        """Run step."""\n'
                "        total = 0\n"
                + (wrapped_call * 11)
                + "        return total\n\n"
            )
        class_762 = 'class ClassCliff:\n    """Near ceiling class."""\n\n' + "".join(methods_15)
        compacted_c, err_c = self.v.validate_file_content(
            "tasks/lib/python/mxy/tasks/ClassCliff.py", Path("ClassCliff.py"), class_762
        )
        self.assertIsNone(err_c)
        self.assertEqual(
            verifier.inspect_python_file(
                "tasks/lib/python/mxy/tasks/ClassCliff.py", compacted_c
            ),
            [],
        )

        # Oversized >122L method is above cliff window and stays uncompacted
        method_130 = (
            "class WayTooLong:\n"
            "    def huge(self, alpha: int, bravo: int) -> int:\n"
            "        total = 0\n"
            + (wrapped_call * 33)
            + "        return total\n"
        )
        uncompacted = self.v.compact_line_cliffs(
            "tasks/lib/python/mxy/tasks/WayTooLong.py", Path("WayTooLong.py"), method_130
        )
        self.assertEqual(uncompacted, method_130)

        js_call = "    total += this.combine(\n      alpha,\n      bravo,\n    );\n"
        js_115 = (
            "export class JsCliff {\n"
            "  compute(alpha, bravo) {\n"
            "    let total = 0;\n"
            + (js_call * 28)
            + "    return total;\n"
            "  }\n"
            "}\n"
        )
        ok_proc = subprocess.CompletedProcess(["node", "--check"], 0, stdout="", stderr="")
        v_js = CodeValidator(which_fn=lambda n: "/usr/bin/node" if n == "node" else None, run_cmd=lambda *a, **k: ok_proc)
        compacted_js, err_js = v_js.validate_file_content(
            "chatx/lib/javascript/mxy/chatx/JsCliff.js", Path("JsCliff.js"), js_115
        )
        self.assertIsNone(err_js)
        self.assertEqual(
            verifier.inspect_js_file("chatx/lib/javascript/mxy/chatx/JsCliff.js", compacted_js),
            [],
        )

    def test_compact_line_cliffs_local(self) -> None:
        """Auto-compact signatures and literals within +15% of local 65L/650L caps."""
        import json as _json
        import tempfile as _tempfile

        with _tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            for sub in ("bin", "data", "docs", "lib", "tests"):
                (root / "qs" / sub).mkdir(parents=True, exist_ok=True)
            (root / "qs" / "project.json").write_text(
                _json.dumps({"name": "qs", "oo": {"max_class_lines": 650, "max_method_lines": 65}}),
                encoding="utf-8",
            )
            rel = "qs/lib/python/mxy/qs/LocalCliff.py"
            target_p = root / rel
            target_p.parent.mkdir(parents=True, exist_ok=True)
            wrapped_lit = (
                "        items = [\n"
                "            'alpha',\n"
                "            'bravo',\n"
                "        ]\n"
            )
            method_72 = (
                "class LocalCliff:\n"
                '    """Local cap sample."""\n'
                "    def compute(\n"
                "        self,\n"
                "        alpha: int,\n"
                "        bravo: int,\n"
                "    ) -> int:\n"
                '        """Compute."""\n'
                "        total = alpha + bravo\n"
                + (wrapped_lit * 16)
                + "        return total + len(items)\n"
            )
            compacted, err = self.v.validate_file_content(rel, target_p, method_72)
            self.assertIsNone(err)
            local_v = OoGranularityVerifier(root, max_class_lines=650, max_method_lines=65)
            self.assertEqual(local_v.inspect_python_file(rel, compacted), [])
            self.assertTrue("def compute(self, alpha: int, bravo: int) -> int:" in compacted)
            self.assertTrue("['alpha', 'bravo']" in compacted)

    def test_compact_line_cliffs_stage(self) -> None:
        """Auto-compact 85L _install*Stage JS functions inside MAIN-world files."""
        import tempfile as _tempfile
        from mxy.tasks.SymbolPatchApplier import SymbolPatchApplier

        with _tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            for sub in ("bin", "data", "docs", "lib", "tests"):
                (root / "core" / sub).mkdir(parents=True, exist_ok=True)
            js_audit = root / "core" / "tests" / "javascript" / "mxy" / "core" / "TestStageAudit.js"
            js_audit.parent.mkdir(parents=True, exist_ok=True)
            js_audit.write_text("const MAX_INSTALL_STAGE_LINES = 85;\n", encoding="utf-8")
            rel = "core/lib/javascript/mxy/core/chromex/StageKernel.js"
            target_p = root / rel
            target_p.parent.mkdir(parents=True, exist_ok=True)
            js_call = "  total += add(\n    alpha,\n    bravo,\n  );\n"
            stage_92 = (
                "function _installCoreStage(alpha, bravo) {\n"
                "  let total = 0;\n"
                + (js_call * 22)
                + "  return total;\n"
                "}\n"
                "export class StageKernel {\n"
                "  static getMainWorldBootstrap() { return _installCoreStage; }\n"
                "}\n"
            )
            ok_proc = subprocess.CompletedProcess(["node", "--check"], 0, stdout="", stderr="")
            v_js = CodeValidator(
                which_fn=lambda n: "/usr/bin/node" if n == "node" else None,
                run_cmd=lambda *a, **k: ok_proc,
            )
            compacted, err = v_js.validate_file_content(rel, target_p, stage_92)
            self.assertIsNone(err)
            spans, s_err = SymbolPatchApplier.index_symbols(compacted, ".js")
            self.assertIsNone(s_err)
            stage_sp = next(sp for sp in (spans or ()) if sp.symbol == "_installCoreStage")
            self.assertLessEqual(stage_sp.end_line - stage_sp.start_line + 1, 85)
            self.assertTrue("total += add(alpha, bravo);" in compacted)

    def test_validate_test_anchors_rejects_noop(self) -> None:
        """Verify CodeValidator rejects zero-assertion test_* stubs and honors baselines."""
        noop_test = (
            "import unittest\n\n"
            "class TestDummy(unittest.TestCase):\n"
            "    def test_empty(self) -> None:\n"
            "        value = 1 + 1\n"
        )
        _, err_noop = self.v.validate_file_content(
            "tasks/tests/python/mxy/tasks/TestDummy.py", Path("TestDummy.py"), noop_test
        )
        self.assertIsNotNone(err_noop)
        self.assertIn("NOOP_TEST_METHOD", err_noop or "")

        clean_delta = noop_test + (
            "    def test_real(self) -> None:\n"
            "        self.assertEqual(2 + 2, 4)\n"
        )
        _, err_delta = self.v.validate_file_content(
            "tasks/tests/python/mxy/tasks/TestDummy.py",
            Path("TestDummy.py"),
            clean_delta,
            baseline_source=noop_test,
        )
        self.assertIsNone(err_delta)

    def test_satisfies_oo_granularity_bounds(self) -> None:
        verifier = OoGranularityVerifier(PROJECTS_ROOT)
        src_path = PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "CodeValidator.py"
        violations = verifier.inspect_python_file(
            "tasks/lib/python/mxy/tasks/CodeValidator.py",
            src_path.read_text(encoding="utf-8"),
        )
        self.assertEqual(violations, [])


if __name__ == "__main__":
    unittest.main()
