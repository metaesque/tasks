import hashlib
import unittest
from pathlib import Path

from mxy.tasks.PatchFormatRegistry import PatchFormatRegistry


class TestPatchFormatRegistry(unittest.TestCase):
    """Unit tests for pluggable PatchFormatRegistry dispatch across code, JSON, Markdown, and plugins."""

    def setUp(self) -> None:
        self.registry = PatchFormatRegistry()

    def test_builtin_extension_and_slice_capabilities(self) -> None:
        for ext in (".py", ".js", ".mjs", ".cjs", ".json", ".md", ".markdown"):
            self.assertTrue(self.registry.supports_path(f"proj/file{ext}"), ext)
        self.assertFalse(self.registry.supports_path("proj/notes.txt"))

        for slice_ext in (".py", ".js", ".md", ".markdown"):
            self.assertTrue(self.registry.supports_slice(f"proj/file{slice_ext}"), slice_ext)
        self.assertFalse(self.registry.supports_slice("proj/config.json"))

        self.assertTrue(self.registry.is_valid_slice_spec("MyClass.run", "a.py"))
        self.assertFalse(self.registry.is_valid_slice_spec("Doc >> Sec", "a.py"))
        self.assertTrue(self.registry.is_valid_slice_spec("Doc >> Sec >> #preamble", "a.md"))
        self.assertTrue(self.registry.is_valid_slice_spec("Doc >> Sec"))

    def test_validate_and_apply_python_json_and_markdown(self) -> None:
        pipe_corrupt = chr(92) + "vert{}"
        py_src = 'class Demo:\n    """Demo."""\n\n    def greet(self, x: int) -> int:\n        """Greet."""\n        return x\n'
        py_patch = (
            "````python\n"
            "@@ replace Demo.greet\n"
            "    def greet(self, x: int) -> int:\n"
            '        """Greet."""\n'
            f"        return x {pipe_corrupt} 1\n"
            "````"
        )
        norm_py, err_py = self.registry.validate_patch("p/Demo.py", Path("p/Demo.py"), py_patch)
        self.assertIsNone(err_py)
        assert norm_py is not None
        out_py, app_err_py = self.registry.apply_patch(py_src, norm_py, Path("p/Demo.py"))
        self.assertIsNone(app_err_py)
        self.assertIn("return x | 1", out_py or "")

        json_src = '{\n  "version": "1.13.0"\n}\n'
        json_patch = '[{"op": "set", "path": "version", "value": "1.13.1"}]'
        norm_j, err_j = self.registry.validate_patch("p/pkg.json", Path("p/pkg.json"), json_patch)
        self.assertIsNone(err_j)
        assert norm_j is not None
        out_j, app_err_j = self.registry.apply_patch(json_src, norm_j, Path("p/pkg.json"))
        self.assertIsNone(app_err_j)
        self.assertIn('"version": "1.13.1"', out_j or "")

        escaped_table_pipe = chr(92) + "|"
        md_src = "# Spec\n\nIntro.\n\n## Scope\n\nOld [ref](https://example.com/doc) text.\n"
        md_patch = (
            "@@ replace Spec >> Scope\n"
            "## Scope\n\n"
            f"New [ref](https://example.com/doc) cell {escaped_table_pipe} value.\n"
        )
        norm_md, err_md = self.registry.validate_patch("p/Spec.md", Path("p/Spec.md"), md_patch)
        self.assertIsNone(err_md)
        assert norm_md is not None
        out_md, app_err_md = self.registry.apply_patch(md_src, norm_md, Path("p/Spec.md"))
        self.assertIsNone(app_err_md)
        self.assertIn(f"New [ref](https://example.com/doc) cell {escaped_table_pipe} value.", out_md or "")

    def test_extract_slice_unit_digests_and_patched_units(self) -> None:
        md_src = "# Doc\n\nPreamble.\n\n## Part A\n\nAlpha.\n\n## Part B\n\nBeta.\n"
        sl, err = self.registry.extract_slice(md_src, Path("Doc.md"), "Doc >> Part A")
        self.assertIsNone(err)
        assert sl is not None
        self.assertEqual(sl["slice"], "## Part A\n\nAlpha.\n")

        digests = self.registry.compute_unit_digests(md_src, Path("Doc.md"))
        self.assertIn("Doc >> Part A", digests)
        self.assertIn("Doc >> #preamble", digests)
        self.assertEqual(self.registry.compute_unit_digests('{"a": 1}\n', Path("a.json")), {})

        units, u_err = self.registry.extract_patched_units(
            Path("Doc.md"), "@@ replace Doc >> Part B\n## Part B\n\nUpdated.\n"
        )
        self.assertIsNone(u_err)
        self.assertEqual(units, [("replace", "Doc >> Part B")])
        j_units, j_err = self.registry.extract_patched_units(Path("a.json"), "[]")
        self.assertIsNone(j_units)
        self.assertIsNone(j_err)

    def test_error_paths_and_custom_plugin_registration(self) -> None:
        norm, err = self.registry.validate_patch("p/a.txt", Path("p/a.txt"), "hello")
        self.assertIsNone(norm)
        self.assertIn("Unsupported file extension '.txt'", err or "")
        self.assertIn(".md", err or "")

        empty_norm, empty_err = self.registry.validate_patch("p/a.md", Path("p/a.md"), "   \n")
        self.assertIsNone(empty_norm)
        self.assertIn("Empty patch payload", empty_err or "")

        self.registry.register_format(
            format_id="kv_ini",
            suffixes=(".ini",),
            validate_fn=lambda _r, _tp, body: (body.strip() + "\n", None),
            apply_fn=lambda src, patch, _tp: (src.rstrip("\n") + "\n" + patch, None),
            digests_fn=lambda src, _tp: {"all": hashlib.sha256(src.encode("utf-8")).hexdigest()},
        )
        self.assertTrue(self.registry.supports_path("cfg/app.ini"))
        out_ini, ini_err = self.registry.apply_patch("a=1\n", "b=2\n", Path("cfg/app.ini"))
        self.assertIsNone(ini_err)
        self.assertEqual(out_ini, "a=1\nb=2\n")


if __name__ == "__main__":
    unittest.main()
