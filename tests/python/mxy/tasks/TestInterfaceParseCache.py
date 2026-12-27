"""Unit tests for mxy.tasks.InterfaceParseCache memoization and stat invalidation."""

import ast
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
if str(LIB_PYTHON) not in sys.path:
    sys.path.insert(0, str(LIB_PYTHON))

from mxy.tasks.InterfaceGenerator import InterfaceGenerator  # noqa: E402
from mxy.tasks.InterfaceParseCache import InterfaceParseCache  # noqa: E402
from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.SymbolPatchApplier import SymbolPatchApplier  # noqa: E402


class TestInterfaceParseCache(unittest.TestCase):
    """Verifies per-file contract summaries, AST/JS span reuse, and inventory fingerprints."""

    def setUp(self) -> None:
        InterfaceParseCache.clear()
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()

    def tearDown(self) -> None:
        InterfaceParseCache.clear()
        self.tmp.cleanup()

    def test_get_file_summary_hit_and_invalidate(self) -> None:
        f_path = self.root / "Sample.py"
        f_path.write_text("x = 1\n", encoding="utf-8")
        st1 = f_path.stat()
        tier_a = ("py", True, False, 4, 60, None, False, " | Test: MISSING")
        tier_b = ("py", True, True, 4, 60, 18, True, " | Test: MISSING")

        self.assertIsNone(
            InterfaceParseCache.get_file_summary(f_path, st1.st_mtime_ns, st1.st_size, tier_a)
        )
        stored = InterfaceParseCache.put_file_summary(
            f_path, st1.st_mtime_ns, st1.st_size, tier_a, ["### Sample.py", "- Class Sample"]
        )
        stored.append("mutated-caller-copy")

        hit = InterfaceParseCache.get_file_summary(f_path, st1.st_mtime_ns, st1.st_size, tier_a)
        self.assertEqual(hit, ["### Sample.py", "- Class Sample"])
        self.assertIsNone(
            InterfaceParseCache.get_file_summary(f_path, st1.st_mtime_ns, st1.st_size, tier_b)
        )

        f_path.write_text("x = 222\n", encoding="utf-8")
        os.utime(f_path, ns=(st1.st_mtime_ns + 5_000_000, st1.st_mtime_ns + 5_000_000))
        st2 = f_path.stat()
        self.assertIsNone(
            InterfaceParseCache.get_file_summary(f_path, st2.st_mtime_ns, st2.st_size, tier_a)
        )

    def test_get_py_ast_and_get_js_spans_memoize(self) -> None:
        py_p = self.root / "Widget.py"
        py_p.write_text('"""Widget mod."""\nclass Widget:\n    pass\n', encoding="utf-8")
        py_st = py_p.stat()

        with patch("mxy.tasks.InterfaceParseCache.ast.parse", wraps=ast.parse) as spy_ast:
            res1 = InterfaceParseCache.get_py_ast(py_p, py_st.st_mtime_ns, py_st.st_size, "Widget.py")
            res2 = InterfaceParseCache.get_py_ast(py_p, py_st.st_mtime_ns, py_st.st_size, "Widget.py")
            self.assertIsNotNone(res1[3])
            self.assertIsNone(res2[4])
            self.assertEqual(spy_ast.call_count, 1)

        js_p = self.root / "Widget.js"
        js_p.write_text("export class Widget { run(a) { return a; } }\n", encoding="utf-8")
        js_st = js_p.stat()
        with patch.object(
            SymbolPatchApplier, "index_symbols", wraps=SymbolPatchApplier.index_symbols
        ) as spy_js:
            j1 = InterfaceParseCache.get_js_spans(js_p, js_st.st_mtime_ns, js_st.st_size)
            j2 = InterfaceParseCache.get_js_spans(js_p, js_st.st_mtime_ns, js_st.st_size)
            self.assertIsNotNone(j1[4])
            self.assertEqual(j1[0], j2[0])
            self.assertEqual(spy_js.call_count, 1)

    def test_format_js_contract_lines(self) -> None:
        cs = SimpleNamespace(name="Widget")
        lines = InterfaceParseCache.format_js_contract_lines(
            hdr_ln="### alpha/lib/Widget.js (10L)",
            mod_doc="Module overview.",
            class_spans=[cs],
            c_docs={"Widget": "Widget class summary."},
            m_by_cls={"Widget": [("constructor(opts)", "", False), ("mount(el)", "", False)]},
            top_funcs=[("boot(cfg)", "Boot helper.")],
            proj_name="alpha",
            slim=True,
            dense=True,
            doc_cap=60,
            max_methods=1,
            clip_fn=InterfaceGenerator._clip_doc_text,
            select_fn=InterfaceGenerator._select_slim_items,
        )
        self.assertIn("- Class Widget - Widget class summary.", lines)
        self.assertIn("  - constructor(opts)", lines)
        self.assertIn("  - ... (+1 in alpha/docs/INTERFACE.md)", lines)
        self.assertIn("  - boot(cfg) - Boot helper.", lines)

    def test_get_project_inventory_fingerprint(self) -> None:
        proj = self.root / "alpha"
        for sub in ("bin", "data", "docs", "lib", "tests"):
            (proj / sub).mkdir(parents=True, exist_ok=True)
        mod_file = proj / "lib" / "Mod.py"
        mod_file.write_text("x = 1\n", encoding="utf-8")

        fp1 = InterfaceParseCache.compute_project_fingerprint(self.root, proj)
        InterfaceParseCache.put_project_inventory(self.root, "alpha", fp1, "# INVENTORY v1\n")
        self.assertEqual(
            InterfaceParseCache.get_project_inventory(self.root, "alpha", fp1),
            "# INVENTORY v1\n",
        )

        (proj / "docs" / "INVENTORY.md").write_text("# INVENTORY v1\n", encoding="utf-8")
        fp_same = InterfaceParseCache.compute_project_fingerprint(self.root, proj)
        self.assertEqual(fp1, fp_same)

        mod_file.write_text("x = 2\ny = 3\n", encoding="utf-8")
        fp2 = InterfaceParseCache.compute_project_fingerprint(self.root, proj)
        self.assertNotEqual(fp1, fp2)
        self.assertIsNone(InterfaceParseCache.get_project_inventory(self.root, "alpha", fp2))

    def test_compute_project_fingerprint_symlinks(self) -> None:
        ws_root = self.root / "projects"
        qs_proj = ws_root / "qs"
        for sub in ("bin", "data", "docs", "lib", "tests"):
            (qs_proj / sub).mkdir(parents=True, exist_ok=True)

        cas_dir = self.root / "external_cas_archive_store"
        cas_dir.mkdir(parents=True, exist_ok=True)
        cas_blob = cas_dir / "sha256_deadbeef.json"
        cas_blob.write_text('{"chat_id": "ext1"}\n', encoding="utf-8")

        ext_link = qs_proj / "data" / "mirror_ext1.json"
        ext_link.symlink_to(cas_blob)

        dangling_link = qs_proj / "data" / "broken_cas_ref.json"
        dangling_link.symlink_to(cas_dir / "missing_blob.json")

        fp = InterfaceParseCache.compute_project_fingerprint(ws_root, qs_proj)
        by_rel = {rel: (mt, sz) for rel, mt, sz in fp}

        self.assertIn("qs/data/mirror_ext1.json", by_rel)
        self.assertEqual(by_rel["qs/data/mirror_ext1.json"][1], cas_blob.stat().st_size)
        self.assertIn("qs/data/broken_cas_ref.json", by_rel)
        lstat_broken = dangling_link.stat(follow_symlinks=False)
        self.assertEqual(by_rel["qs/data/broken_cas_ref.json"][1], lstat_broken.st_size)

    def test_satisfies_oo_granularity_bounds(self) -> None:
        verifier = OoGranularityVerifier(PROJECTS_ROOT)
        src_path = PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "InterfaceParseCache.py"
        violations = verifier.inspect_python_file(
            "tasks/lib/python/mxy/tasks/InterfaceParseCache.py",
            src_path.read_text(encoding="utf-8"),
        )
        self.assertEqual(violations, [])


if __name__ == "__main__":
    unittest.main()
