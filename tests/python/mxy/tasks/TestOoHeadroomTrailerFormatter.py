"""Unit tests for mxy.tasks.OoHeadroomTrailerFormatter READ and INTERFACE tags."""

import json
import subprocess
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

from mxy import tasks  # noqa: E402


class TestOoHeadroomTrailerFormatter(unittest.TestCase):
    """Verify 1-line live OO READ trailers and INTERFACE monolith ceilings."""

    def test_supportsCodePath_extensions(self) -> None:
        """Match Python and JS extensions while ignoring docs and configs."""
        fmt = tasks.OoHeadroomTrailerFormatter
        self.assertTrue(fmt.supportsCodePath("tasks/lib/a.py"))
        self.assertTrue(fmt.supportsCodePath("chatx/lib/b.js#Cls.fn"))
        self.assertTrue(fmt.supportsCodePath("tasks/bin/r.mjs"))
        self.assertFalse(fmt.supportsCodePath("tasks/docs/AGENTS.md"))
        self.assertFalse(fmt.supportsCodePath("chatx/package.json"))

    def test_formatReadTrailer_py_and_js(self) -> None:
        """Compute live line, public-method, and longest-method headroom."""
        fmt = tasks.OoHeadroomTrailerFormatter
        py_src = (
            "class Sample:\n"
            "    @property\n"
            "    def tag(self) -> str:\n"
            "        return 'x'\n\n"
            "    def alpha(self) -> int:\n"
            "        a = 1\n"
            "        b = 2\n"
            "        return a + b\n\n"
            "    def _priv(self) -> int:\n"
            "        return 0\n"
        )
        tr_py = fmt.formatReadTrailer("alpha/lib/python/mxy/alpha/Sample.py", py_src)
        assert tr_py is not None
        self.assertEqual(len(tr_py.splitlines()), 1)
        self.assertIn("12/750L (+738L headroom)", tr_py)
        self.assertIn("pub 1/16m", tr_py)
        self.assertIn("max fn 4/110L (Sample.alpha)", tr_py)

        js_src = (
            "export class View {\n"
            "  constructor() { this.ok = true; }\n"
            "  get ready() { return this.ok; }\n"
            "  render() {\n"
            "    const x = 1;\n"
            "    return x;\n"
            "  }\n"
            "}\n"
        )
        tr_js = fmt.formatReadTrailer("chatx/lib/javascript/mxy/chatx/View.js", js_src)
        assert tr_js is not None
        self.assertIn("8/750L (+742L headroom)", tr_js)
        self.assertIn("pub 1/16m", tr_js)
        self.assertIn("max fn 4/110L (View.render)", tr_js)
        self.assertIsNone(fmt.formatReadTrailer("alpha/docs/README.md", "# Title\n"))

    def test_formatReadTrailer_monolith_and_local_caps(self) -> None:
        """Surface frozen monolith ratchets and stricter project.json caps."""
        fmt = tasks.OoHeadroomTrailerFormatter
        mono_rel = "tasks/lib/python/mxy/tasks/CaptureParser.py"
        base = tasks.OoGranularityVerifier.LEGACY_MONOLITH_BASELINES[mono_rel]
        ratchet = base + tasks.OoGranularityVerifier.DEFAULT_MONOLITH_GROWTH_ALLOWANCE
        mono_src = (
            "class CaptureParser:\n    def parse(self) -> int:\n        return 1\n"
            + ("# p\n" * 1219)
        )
        tr_mono = fmt.formatReadTrailer(mono_rel, mono_src)
        assert tr_mono is not None
        self.assertIn(
            f"FROZEN MONOLITH 1222L (0 net growth; ratchet <= {ratchet}L)",
            tr_mono,
        )

        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            for req in tasks.WorkspacePaths.FORMAL_PROJECT_DIRS:
                (root / "strictp" / req).mkdir(parents=True, exist_ok=True)
            (root / "strictp" / "project.json").write_text(
                json.dumps(
                    {
                        "caps": {
                            "class_line_cap": 640,
                            "file_line_cap": 640,
                            "method_line_cap": 65,
                        }
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            tasks.ProjectLocalCapResolver.clearCache()
            paths = tasks.WorkspacePaths(projects_root=root)
            tr_loc = fmt.formatReadTrailer(
                "strictp/lib/python/mxy/strictp/Core.py",
                "class Core:\n    def run(self) -> int:\n        return 1\n",
                paths=paths,
            )
            assert tr_loc is not None
            self.assertIn("3/640L (+637L headroom)", tr_loc)
            self.assertIn("max fn 2/65L (Core.run)", tr_loc)

    def test_formatInterfaceMonolithSuffix_ceilings(self) -> None:
        """Stamp zero-backtick monolith ceilings and skip synced vendor copies."""
        fmt = tasks.OoHeadroomTrailerFormatter
        mono_rel = "chatx/lib/javascript/mxy/chatx/SprintHudRenderer.js"
        base = tasks.OoGranularityVerifier.LEGACY_MONOLITH_BASELINES[mono_rel]
        ratchet = base + tasks.OoGranularityVerifier.DEFAULT_MONOLITH_GROWTH_ALLOWANCE
        sfx_base = fmt.formatInterfaceMonolithSuffix(mono_rel, 1606)
        self.assertEqual(sfx_base, f" | Frozen Monolith: 0 net growth (ratchet <= {ratchet}L)")
        self.assertEqual(fmt.formatInterfaceMonolithSuffix(mono_rel, 1606, slim=True), "")
        self.assertEqual(
            fmt.formatInterfaceMonolithSuffix("alpha/lib/python/mxy/alpha/Big.py", 780),
            " | Frozen Monolith: 0 net growth (ceiling 750L)",
        )
        self.assertEqual(
            fmt.formatInterfaceMonolithSuffix("alpha/lib/python/mxy/alpha/Small.py", 320),
            "",
        )
        self.assertEqual(
            fmt.formatInterfaceMonolithSuffix(
                "chatx/lib/javascript/mxy/core/chromex/GeminiPageStateMonitor.js", 752
            ),
            "",
        )
        self.assertNotIn(chr(96), sfx_base)

    def test_flow_import_orders_no_cycle(self) -> None:
        """Verify cold module import orders across catalog, pack, and interface."""
        orders = (
            ("BridgeWorkspaceCatalog", "InterfaceGenerator", "OoHeadroomTrailerFormatter", "PackHeadroomGuard"),
            ("PackHeadroomGuard", "ProjectLocalCapResolver", "OoHeadroomTrailerFormatter", "InterfaceGenerator"),
            ("OoHeadroomTrailerFormatter", "BridgeReadFilesService", "HodoBridgeHandler", "CaptureParser"),
        )
        for mod_names in orders:
            stmts = "; ".join(f"import mxy.tasks.{m}" for m in mod_names)
            code = (
                "import sys; "
                f"sys.path.insert(0, {str(COMMON_LIB_PYTHON)!r}); "
                f"sys.path.insert(0, {str(LIB_PYTHON)!r}); "
                f"{stmts}"
            )
            proc = subprocess.run(
                [sys.executable, "-c", code],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=f"{mod_names}: {proc.stderr}")

    def test_flow_oo_and_orw_verifiers(self) -> None:
        """Verify OoHeadroomTrailerFormatter passes OO and Option 1B style checks."""
        oo = tasks.OoGranularityVerifier(PROJECTS_ROOT)
        orw = tasks.OrwStyleVerifier(PROJECTS_ROOT)
        mod_p = PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "OoHeadroomTrailerFormatter.py"
        tst_p = PROJECT_ROOT / "tests" / "python" / "mxy" / "tasks" / "TestOoHeadroomTrailerFormatter.py"
        self.assertEqual(oo.verify_file(mod_p), [])
        self.assertEqual(orw.verify_file(mod_p), [])
        self.assertEqual(orw.verify_file(tst_p), [])


if __name__ == "__main__":
    unittest.main()
