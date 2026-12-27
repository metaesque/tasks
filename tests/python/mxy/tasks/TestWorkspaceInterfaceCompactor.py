"""Unit tests for mxy.tasks.WorkspaceInterfaceCompactor lossless compaction."""

import sys
import tempfile
import unittest
from pathlib import Path
from typing import List, Tuple

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB_PYTHON = PROJECTS_ROOT / "core" / "lib" / "python"
for _lib in (LIB_PYTHON, COMMON_LIB_PYTHON):
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy.tasks.InterfaceGenerator import InterfaceGenerator  # noqa: E402
from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.WorkspaceInterfaceCompactor import WorkspaceInterfaceCompactor  # noqa: E402


class TestWorkspaceInterfaceCompactor(unittest.TestCase):
    """Verify 4-line Legend, CLI/single-class headers, synced copies, and >=60KB savings."""

    @staticmethod
    def _render_legacy_slim_bytes(gen: InterfaceGenerator, names: List[str]) -> int:
        """Compute exact pre-B6 slim byte count reusing warm InterfaceParseCache ASTs."""
        sections: List[str] = [
            "# METACLAW UNIFIED WORKSPACE INTERFACE INDEX (WORKSPACE_INTERFACE.md)",
            "",
            f"Auto-generated on 2026-12-06 20:00:00 across {PROJECTS_ROOT}.",
            "Zero-elision global router of CLI entrypoints, classes, parameter defaults, and 1-line summaries.",
            "Read <proj>/docs/INTERFACE.md or emit [READ] <proj>/path#Symbol for full type annotations.",
            "",
        ]
        for proj in names:
            proj_root = PROJECTS_ROOT / proj
            if not proj_root.is_dir():
                continue
            bin_dir, lib_dir, ext_dir = proj_root / "bin", proj_root / "lib", proj_root / "ext"
            bin_py = sorted(bin_dir.glob("*.py")) if bin_dir.is_dir() else []
            bin_js = sorted(bin_dir.glob("*.js")) if bin_dir.is_dir() else []
            lib_py = (
                sorted(p for p in lib_dir.rglob("*.py") if "__pycache__" not in p.parts and p.name != "__init__.py")
                if lib_dir.is_dir()
                else []
            )
            ext_js = sorted(ext_dir.glob("*.js")) if ext_dir.is_dir() else []
            lib_js = (
                sorted(p for p in lib_dir.rglob("*.js") if "node_modules" not in p.parts and not p.name.endswith("~"))
                if lib_dir.is_dir()
                else []
            )
            out: List[str] = [f"# {proj} Project Interface Index", ""]
            if bin_py or bin_js:
                out.extend(["## 1. CLI Entrypoints (bin/)", ""])
                for p in bin_py:
                    out.extend(gen._summarize_py_file(p, is_lib=False, proj_root=proj_root, slim=True))
                for p in bin_js:
                    out.extend(gen._summarize_js_file(p, is_lib=False, proj_root=proj_root, slim=True))
            synced: List[Tuple[str, str]] = []
            owned_py: List[Path] = []
            for p in lib_py:
                canon = gen._resolve_synced_canonical_rel(p, proj_root)
                if canon:
                    synced.append((p.relative_to(PROJECTS_ROOT).as_posix(), canon))
                else:
                    owned_py.append(p)
            if owned_py:
                out.extend(["## 2. Python Library Classes (lib/python/mxy/)", ""])
                for p in owned_py:
                    out.extend(gen._summarize_py_file(p, is_lib=True, proj_root=proj_root, slim=True))
            owned_js: List[Path] = []
            for p in lib_js:
                canon = gen._resolve_synced_canonical_rel(p, proj_root)
                if canon:
                    synced.append((p.relative_to(PROJECTS_ROOT).as_posix(), canon))
                else:
                    owned_js.append(p)
            if ext_js or owned_js or synced:
                out.extend(["## 3. JavaScript Extension & Library Modules", ""])
                if synced:
                    out.extend([
                        "### Read-Only Synced Copies (canonical source: core/lib/javascript/mxy/core/... - identical classes and methods; NEVER edit copies under audiox/, compactorx/, or gemx/; edit common/ and run core/bin/sync_vendor.py)",
                        "",
                        *[f"- {loc} -> {can}" for loc, can in synced],
                        "",
                    ])
                for p in ext_js:
                    out.extend(gen._summarize_js_file(p, is_lib=False, proj_root=proj_root, slim=True, is_ext=True))
                for p in owned_js:
                    out.extend(gen._summarize_js_file(p, is_lib=True, proj_root=proj_root, slim=True))
            sections.extend(["---", "", "\n".join(out).strip(), ""])
        return len(("\n".join(sections).rstrip() + "\n").encode("utf-8"))

    def test_build_legend_and_tighten_defaults(self) -> None:
        """Verify 4-line top Legend and quote-safe f(a,b=None) tightening."""
        legend = WorkspaceInterfaceCompactor.build_legend_lines("2026-12-06 20:00:00")
        self.assertEqual(len(legend), 4)
        self.assertTrue(legend[0].startswith("Legend"))
        self.assertFalse(any("`" in ln for ln in legend))

        self.assertEqual(
            WorkspaceInterfaceCompactor.tighten_signature_defaults(
                "run(host, port = 8766, label = 'a, b = c', cb = (x) => x === 1)"
            ),
            "run(host,port=8766,label='a, b = c',cb=(x) => x === 1)",
        )
        self.assertEqual(
            WorkspaceInterfaceCompactor.tighten_signature_defaults(
                "stage({ prompt = '', opts = {}, } = {})"
            ),
            "stage({prompt='',opts={}}={})",
        )

    def test_extract_cli_version_and_synced_block(self) -> None:
        """Verify CLI version extraction and 1-rule Read-Only Synced Copies block."""
        ver, clean_sum = WorkspaceInterfaceCompactor.extract_cli_version_and_summary(
            "sync_todos.py",
            "sync_todos.py (v4.12) - Thin OO CLI Orchestrator for MetaClaw.",
        )
        self.assertEqual(ver, "v4.12")
        self.assertEqual(clean_sum, "Thin OO CLI Orchestrator for MetaClaw")

        ver_none, sum_plain = WorkspaceInterfaceCompactor.extract_cli_version_and_summary(
            "bump_version.py",
            "Zero-CWD lockstep version bumper across todo and gemx.",
        )
        self.assertEqual(ver_none, "")
        self.assertEqual(sum_plain, "Zero-CWD lockstep version bumper across todo and gemx")

        synced_lines = WorkspaceInterfaceCompactor.render_synced_copies_block(
            "chatx",
            [
                (
                    "chatx/lib/javascript/mxy/core/chromex/WorkerTimer.js",
                    "core/lib/javascript/mxy/core/chromex/WorkerTimer.js",
                ),
                (
                    "chatx/lib/javascript/mxy/core/sprint/SprintPlanReducer.js",
                    "core/lib/javascript/mxy/core/sprint/SprintPlanReducer.js",
                ),
            ],
        )
        self.assertEqual(len(synced_lines), 2)
        self.assertIn(
            "chatx/lib/javascript/mxy/core/* -> core/",
            synced_lines[0],
        )
        self.assertEqual(
            synced_lines[1],
            "- Modules: chromex/WorkerTimer.js, sprint/SprintPlanReducer.js",
        )

    def test_render_project_section_formats_headers(self) -> None:
        """Verify CLI headers, relative single-class headers, and tight defaults."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            for proj in ("core", "alpha"):
                for sub in InterfaceGenerator.FORMAL_PROJECT_DIRS:
                    (root / proj / sub).mkdir(parents=True, exist_ok=True)
            cli_p = root / "alpha" / "bin" / "scan_tool.py"
            cli_p.write_text(
                '"""scan_tool.py (v2.1) - Fast AST scanner CLI."""\n'
                "def main(argv: list[str] | None = None) -> int:\n"
                '    """Run scanner."""\n'
                "    return 0\n",
                encoding="utf-8",
            )
            py_cls = root / "alpha" / "lib" / "python" / "mxy" / "alpha" / "sub" / "Engine.py"
            py_tst = root / "alpha" / "tests" / "python" / "mxy" / "alpha" / "sub" / "TestEngine.py"
            py_cls.parent.mkdir(parents=True, exist_ok=True)
            py_tst.parent.mkdir(parents=True, exist_ok=True)
            py_cls.write_text(
                "class Engine:\n"
                '    """Executes batch workflows."""\n'
                "    def execute(self, mode: str, dry_run: bool = False) -> bool:\n"
                '        """Execute workflow."""\n'
                "        return dry_run\n",
                encoding="utf-8",
            )
            py_tst.write_text("class TestEngine:\n    pass\n", encoding="utf-8")

            compactor = WorkspaceInterfaceCompactor(root)
            rendered = compactor.render_workspace_interface(["alpha"])
            self.assertIn(
                "### alpha/bin/scan_tool.py (4L, v2.1) - Fast AST scanner CLI",
                rendered,
            )
            self.assertIn("- main(argv=None): Run scanner", rendered)
            self.assertIn(
                "### sub/Engine.py (5L) - Executes batch workflows",
                rendered,
            )
            self.assertIn("- execute(mode,dry_run=False): Execute workflow", rendered)
            self.assertNotIn("- Class Engine", rendered)

    def test_live_workspace_shrinks_over_60kb_losslessly(self) -> None:
        """Verify live WORKSPACE_INTERFACE.md shrinks by >= 60 KB vs pre-B6 slim format."""
        gen = InterfaceGenerator(PROJECTS_ROOT)
        names = gen.discover_formal_projects()
        compacted = gen.render_workspace_interface(names)
        compacted_bytes = len(compacted.encode("utf-8"))
        legacy_slim_bytes = self._render_legacy_slim_bytes(gen, names)
        saved_bytes = legacy_slim_bytes - compacted_bytes
        self.assertGreaterEqual(
            saved_bytes,
            60 * 1024,
            msg=(
                f"Expected >= 61,440 B savings over live legacy slim ({legacy_slim_bytes} B), "
                f"got {saved_bytes} B ({compacted_bytes} B)"
            ),
        )

    def test_oo_granularity_bounds(self) -> None:
        """Verify WorkspaceInterfaceCompactor satisfies OoGranularityVerifier bounds."""
        verifier = OoGranularityVerifier(PROJECTS_ROOT)
        src = PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "WorkspaceInterfaceCompactor.py"
        self.assertEqual(verifier.verify_file(src), [])


if __name__ == "__main__":
    unittest.main()
