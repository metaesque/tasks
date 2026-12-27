"""Unit tests for mxy.tasks.ClassConstantAndImportIndexer."""

import ast
import sys
import textwrap
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
if str(LIB_PYTHON) not in sys.path:
    sys.path.insert(0, str(LIB_PYTHON))

from mxy.tasks.ClassConstantAndImportIndexer import ClassConstantAndImportIndexer  # noqa: E402
from mxy.tasks.SymbolPatchApplier import SymbolPatchApplier, SymbolSpan  # noqa: E402


class TestClassConstantAndImportIndexer(unittest.TestCase):
    """Verify split sys.path import header scanning, constant spans, and delete ranges."""

    def test_scan_python_import_header_split(self) -> None:
        """Detects mid-header sys.path bootstrap and separates pre/post imports."""
        src = (
            '"""Doc."""\n'
            "import json\n"
            "import sys\n"
            "from pathlib import Path\n"
            "_LIB = Path(__file__).resolve().parents[2]\n"
            "if str(_LIB) not in sys.path:\n"
            "    sys.path.insert(0, str(_LIB))\n"
            "from mxy.tasks.WorkspacePaths import WorkspacePaths\n"
        )
        tree = ast.parse(src)
        pre, boot, post, is_split = ClassConstantAndImportIndexer.scan_python_import_header(tree)
        self.assertTrue(is_split)
        self.assertEqual(len(pre), 3)
        self.assertEqual(len(boot), 2)
        self.assertEqual(len(post), 1)
        bound = ClassConstantAndImportIndexer.collect_import_bound_names(pre)
        self.assertEqual(bound, {"json", "sys", "Path"})

    def test_validate_split_imports_replace(self) -> None:
        """Rejects wiping stdlib imports above sys.path and accepts full preservation."""
        orig = (
            "import os\nimport sys\n"
            "sys.path.insert(0, '/tmp')\n"
            "from mxy.tasks.TaskItem import TaskItem\n"
        )
        err = ClassConstantAndImportIndexer.validate_split_imports_replace(
            orig, "from mxy.tasks.TaskItem import TaskItem\n", "Demo.py"
        )
        self.assertIsNotNone(err)
        self.assertIn("os", err or "")

        ok = ClassConstantAndImportIndexer.validate_split_imports_replace(
            orig,
            "import json\nimport os\nimport sys\nsys.path.insert(0, '/tmp')\nfrom mxy.tasks.TaskItem import TaskItem\n",
            "Demo.py",
        )
        self.assertIsNone(ok)

    def test_canonicalize_split_imports_replace(self) -> None:
        """Auto-preserve stdlib and sys.path bootstrap lines instead of rejecting split replace."""
        orig = (
            "import os\n"
            "import sys\n"
            "from pathlib import Path\n\n"
            "LIB_DIR = Path(__file__).resolve().parents[2]\n"
            "if str(LIB_DIR) not in sys.path:\n"
            "    sys.path.insert(0, str(LIB_DIR))\n\n"
            "from mxy.tasks.TaskItem import TaskItem\n"
        )
        merged, err = ClassConstantAndImportIndexer.canonicalize_split_imports_replace(
            orig,
            "import json\nimport os\nfrom mxy.tasks.CodeValidator import CodeValidator\n",
            "TestDemo.py",
        )
        self.assertIsNone(err)
        assert merged is not None
        self.assertEqual(merged.count("import os"), 1)
        self.assertTrue("import json" in merged)
        self.assertTrue("sys.path.insert(0, str(LIB_DIR))" in merged)
        self.assertTrue("from mxy.tasks.CodeValidator import CodeValidator" in merged)
        self.assertFalse("from mxy.tasks.TaskItem import TaskItem" in merged)
        self.assertLess(merged.index("import json"), merged.index("sys.path.insert"))
        self.assertLess(merged.index("sys.path.insert"), merged.index("CodeValidator"))
        ast.parse(merged)

        bad_merged, bad_err = ClassConstantAndImportIndexer.canonicalize_split_imports_replace(
            orig, "from mxy.tasks import (\n", "TestDemo.py"
        )
        self.assertIsNone(bad_merged)
        self.assertTrue("Invalid Python syntax" in (bad_err or ""))

    def test_compute_delete_char_range_constants(self) -> None:
        """Preserves blank line between remaining constants and following method."""
        src = "class C:\n    A = 1\n    B = 2\n\n    def f(self):\n        pass\n"
        s_idx = src.index("    B = 2")
        e_idx = s_idx + len("    B = 2")
        sp = SymbolSpan("C.B", "B", "attribute", 3, 3, s_idx, e_idx, 4, 8, "C")
        rs, re_pos = ClassConstantAndImportIndexer.compute_delete_char_range(src, sp)
        self.assertEqual(src[:rs] + src[re_pos:], "class C:\n    A = 1\n\n    def f(self):\n        pass\n")

    def test_index_python_class_attributes_pep526(self) -> None:
        """Indexes bare and initialized PEP 526 AnnAssign spans for replace/delete."""
        src = (
            "from typing import Optional, Tuple\n\n\n"
            "class Cfg:\n"
            '    """Typed config."""\n\n'
            "    HOST: str = '127.0.0.1'\n"
            "    PORT: int\n"
            "    DELAYS: Tuple[int, ...] = (\n"
            "        350,\n"
            "        800,\n"
            "    )\n\n"
            "    def endpoint(self) -> str:\n"
            '        """Return host."""\n'
            "        return self.HOST\n\n\n"
            "Cfg.EXTRA: Optional[str] = None\n"
        )
        applier = SymbolPatchApplier()
        spans, err = applier.index_symbols(src, ".py")
        self.assertIsNone(err)
        assert spans is not None
        by_sym = {s.symbol: s for s in spans}
        self.assertIn("Cfg.HOST", by_sym)
        self.assertIn("Cfg.PORT", by_sym)
        self.assertIn("Cfg.DELAYS", by_sym)
        self.assertIn("Cfg.EXTRA", by_sym)
        self.assertEqual(by_sym["Cfg.PORT"].kind, "attribute")

        patch_text = (
            "@@ replace Cfg.HOST\n"
            "    HOST: str = '0.0.0.0'\n\n"
            "@@ delete Cfg.PORT\n\n"
            "@@ replace Cfg.DELAYS\n"
            "    DELAYS: Tuple[int, ...] = (350, 800, 1600)\n\n"
            "@@ delete Cfg.EXTRA\n"
        )
        patched, p_err = applier.apply_patch(src, patch_text, Path("Cfg.py"))
        self.assertIsNone(p_err)
        assert patched is not None
        self.assertTrue("HOST: str = '0.0.0.0'" in patched)
        self.assertFalse("PORT: int" in patched)
        self.assertTrue("DELAYS: Tuple[int, ...] = (350, 800, 1600)" in patched)
        self.assertFalse("Cfg.EXTRA" in patched)
        ast.parse(patched)

    def test_scan_js_expr_end_asi_and_semicolon(self) -> None:
        """Finds ASI newline boundary and semicolon boundary on ES6 tokens."""
        js = "class K {\n  static A = [1,\n    2]\n  static B = 3;\n}\n"
        tokens, err = SymbolPatchApplier._lex_js_tokens(js)
        self.assertIsNone(err)
        eq_idx = next(i for i, t in enumerate(tokens) if t.value == "=")
        end_idx = ClassConstantAndImportIndexer.scan_js_expr_end(tokens, eq_idx + 1, len(tokens), 1)
        self.assertEqual(tokens[end_idx].value, "static")

    def test_coalesce_adjacent_delete_ops(self) -> None:
        """Coalesces forward and reverse-ordered adjacent delete ops cleanly."""
        src = (
            "class Svc:\n"
            "    def keep(self) -> int:\n"
            "        return 1\n\n"
            "    def drop_a(self) -> int:\n"
            "        return 2\n\n"
            "    def drop_b(self) -> int:\n"
            "        return 3\n"
        )
        applier = SymbolPatchApplier()
        spans, err = applier.index_symbols(src, ".py")
        self.assertIsNone(err)
        assert spans is not None
        by_sym = {s.symbol: s for s in spans}
        for raw_patch in (
            "@@ delete Svc.drop_a\n@@ delete Svc.drop_b\n",
            "@@ delete Svc.drop_b\n@@ delete Svc.drop_a\n",
        ):
            hunks, h_err = applier.parse_hunks(raw_patch)
            self.assertIsNone(h_err)
            assert hunks is not None
            raw_ops = []
            for hk in hunks:
                sp = by_sym[hk.symbol]
                rs, re_pos = ClassConstantAndImportIndexer.compute_delete_char_range(src, sp)
                raw_ops.append((rs, re_pos, "", hk, sp))
            coalesced = ClassConstantAndImportIndexer.coalesce_adjacent_delete_ops(src, raw_ops)
            self.assertEqual(len(coalesced), 1)
            ms, me, _txt, _hk, _sp = coalesced[0]
            self.assertEqual(src[:ms] + src[me:], "class Svc:\n    def keep(self) -> int:\n        return 1\n")

        cls_sp = by_sym["Svc"]
        h_single, _ = applier.parse_hunks("@@ delete Svc.drop_a\n")
        assert h_single is not None
        encl_ops = [
            (cls_sp.start_char, cls_sp.end_char, "", h_single[0], cls_sp),
            (by_sym["Svc.drop_a"].start_char, by_sym["Svc.drop_a"].end_char, "", h_single[0], by_sym["Svc.drop_a"]),
        ]
        self.assertEqual(
            len(ClassConstantAndImportIndexer.coalesce_adjacent_delete_ops(src, encl_ops)), 2
        )

    def test_dedupe_same_symbol_hunks(self) -> None:
        """Deduplicates identical repeat hunks and rejects conflicting bodies."""
        applier = SymbolPatchApplier()
        sp = SymbolSpan("Svc.run", "run", "method", 2, 3, 10, 40, 4, 8, "Svc")
        align_py = lambda body, _sp, _ext: textwrap.dedent(body).strip()
        sig_py = lambda aligned, _ext: ast.dump(ast.parse(aligned), include_attributes=False)
        dup_hunks, _ = applier.parse_hunks(
            "@@ replace Svc.run\ndef run(self) -> int:\n    return 7\n"
            "@@ replace Svc.run\n    def run(self) -> int:\n        return 7\n"
            "@@ delete Svc.old\n@@ delete Svc.old\n"
        )
        assert dup_hunks is not None
        seen_rep, err_rep = ClassConstantAndImportIndexer.dedupe_same_symbol_hunks(
            dup_hunks[:2], sp, ".py", "Svc.py", align_fn=align_py, sig_fn=sig_py
        )
        self.assertIsNone(err_rep)
        assert seen_rep is not None
        self.assertEqual(list(seen_rep.keys()), ["replace"])

        seen_del, err_del = ClassConstantAndImportIndexer.dedupe_same_symbol_hunks(
            dup_hunks[2:], sp, ".py", "Svc.py"
        )
        self.assertIsNone(err_del)
        assert seen_del is not None
        self.assertEqual(list(seen_del.keys()), ["delete"])

        bad_hunks, _ = applier.parse_hunks(
            "@@ replace Svc.run\ndef run(self) -> int:\n    return 7\n"
            "@@ replace Svc.run\ndef run(self) -> int:\n    return 8\n"
        )
        assert bad_hunks is not None
        seen_bad, err_bad = ClassConstantAndImportIndexer.dedupe_same_symbol_hunks(
            bad_hunks, sp, ".py", "Svc.py", align_fn=align_py, sig_fn=sig_py
        )
        self.assertIsNone(seen_bad)
        self.assertIn("Overlapping or conflicting", err_bad or "")


if __name__ == "__main__":
    unittest.main()
