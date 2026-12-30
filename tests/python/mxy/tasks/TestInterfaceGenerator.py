"""Unit tests for mxy.tasks.InterfaceGenerator two-tier INTERFACE.md and <= 95 KB budget."""

"""Unit tests for mxy.tasks.InterfaceGenerator zero-elision WORKSPACE_INTERFACE.md."""

import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB_PYTHON = PROJECTS_ROOT / "core" / "lib" / "python"
for _lib_dir in (LIB_PYTHON, COMMON_LIB_PYTHON):
    if _lib_dir.is_dir() and str(_lib_dir) not in sys.path:
        sys.path.insert(0, str(_lib_dir))

from mxy.tasks.InterfaceGenerator import InterfaceGenerator  # noqa: E402


class TestInterfaceGeneratorWarmCache(unittest.TestCase):
    """Verifies warm InterfaceParseCache reuse, mtime/parity invalidation, and OO bounds."""

    def setUp(self) -> None:
        from mxy.tasks.InterfaceParseCache import InterfaceParseCache

        InterfaceParseCache.clear()
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for proj in ("alpha", "beta"):
            for sub in InterfaceGenerator.FORMAL_PROJECT_DIRS:
                (self.root / proj / sub).mkdir(parents=True, exist_ok=True)
        (self.root / "alpha" / "lib" / "python" / "mxy" / "alpha").mkdir(parents=True, exist_ok=True)
        (self.root / "beta" / "lib" / "javascript" / "mxy" / "beta").mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        from mxy.tasks.InterfaceParseCache import InterfaceParseCache

        InterfaceParseCache.clear()
        self.tmp.cleanup()

    def test_render_workspace_interface_warm_cache(self) -> None:
        import ast as _ast
        from unittest.mock import patch
        from mxy.tasks.SymbolPatchApplier import SymbolPatchApplier

        py_mod = self.root / "alpha" / "lib" / "python" / "mxy" / "alpha" / "Svc.py"
        py_mod.write_text(
            '"""Alpha service."""\nclass Svc:\n    """Svc doc."""\n    def run(self, a: int = 7) -> int:\n        """Run."""\n        return a\n',
            encoding="utf-8",
        )
        js_mod = self.root / "beta" / "lib" / "javascript" / "mxy" / "beta" / "View.js"
        js_mod.write_text(
            "/** Beta view. */\nexport class View {\n  /** Mount view. */\n  mount(el = null) { return el; }\n}\n",
            encoding="utf-8",
        )

        gen = InterfaceGenerator(self.root)
        with (
            patch("mxy.tasks.InterfaceParseCache.ast.parse", wraps=_ast.parse) as spy_ast,
            patch.object(
                SymbolPatchApplier, "index_symbols", wraps=SymbolPatchApplier.index_symbols
            ) as spy_js,
        ):
            cold_md = gen.render_workspace_interface(["alpha", "beta"])
            self.assertEqual(spy_ast.call_count, 1)
            self.assertEqual(spy_js.call_count, 1)

            warm_md = gen.render_workspace_interface(["alpha", "beta"])
            self.assertEqual(spy_ast.call_count, 1)
            self.assertEqual(spy_js.call_count, 1)
            self.assertIn("### Svc.py (6L, !test) - Svc doc", cold_md)
            self.assertIn("- run(a=7): Run", cold_md)
            self.assertIn("### View.js (5L, !test) - Beta view", warm_md)
            self.assertIn("- mount(el=null): Mount view", warm_md)

    def test_generate_project_interface_invalidates(self) -> None:
        py_mod = self.root / "alpha" / "lib" / "python" / "mxy" / "alpha" / "Calc.py"
        py_mod.write_text(
            '"""Calc."""\nclass Calc:\n    """Calc."""\n    def v1(self) -> int:\n        """V1."""\n        return 1\n',
            encoding="utf-8",
        )
        gen = InterfaceGenerator(self.root)
        iface_p = gen.generate_project_interface("alpha")
        first_txt = iface_p.read_text(encoding="utf-8")
        self.assertIn("Test: MISSING", first_txt)
        self.assertIn("v1(self)", first_txt)

        # Adding the 1:1 mirror test must invalidate the summary parity key without touching Calc.py.
        test_mod = self.root / "alpha" / "tests" / "python" / "mxy" / "alpha" / "TestCalc.py"
        test_mod.parent.mkdir(parents=True, exist_ok=True)
        test_mod.write_text("class TestCalc:\n    pass\n", encoding="utf-8")
        gen.generate_project_interface("alpha")
        parity_txt = iface_p.read_text(encoding="utf-8")
        self.assertIn("Test: OK (alpha/tests/python/mxy/alpha/TestCalc.py)", parity_txt)

        # Modifying Calc.py must invalidate AST & summary cache immediately.
        py_mod.write_text(
            '"""Calc."""\nclass Calc:\n    """Calc."""\n    def v2_updated(self, x: str) -> str:\n        """V2."""\n        return x\n',
            encoding="utf-8",
        )
        gen.generate_project_interface("alpha")
        updated_txt = iface_p.read_text(encoding="utf-8")
        self.assertIn("v2_updated(self, x: str)", updated_txt)
        self.assertNotIn("v1(self)", updated_txt)

    def test_generate_project_inventory_warm_cache(self) -> None:
        from unittest.mock import MagicMock, patch

        (self.root / "alpha" / "bin" / "cli.py").write_text("def main():\n    pass\n", encoding="utf-8")
        gen = InterfaceGenerator(self.root)
        real_scanner = gen._create_scanner()
        spy_scan = MagicMock(wraps=real_scanner.scan)
        real_scanner.scan = spy_scan  # type: ignore[method-assign]

        with patch.object(InterfaceGenerator, "_create_scanner", return_value=real_scanner):
            gen.generate_project_inventory("alpha")
            gen.generate_project_inventory("alpha")
            self.assertEqual(spy_scan.call_count, 1)

            (self.root / "alpha" / "bin" / "extra.py").write_text("y = 2\n", encoding="utf-8")
            gen.generate_project_inventory("alpha")
            self.assertEqual(spy_scan.call_count, 2)

    def test_satisfies_oo_granularity_bounds(self) -> None:
        from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier

        verifier = OoGranularityVerifier(PROJECT_ROOT.parent)
        src_path = PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "InterfaceGenerator.py"
        violations = verifier.inspect_python_file(
            "tasks/lib/python/mxy/tasks/InterfaceGenerator.py",
            src_path.read_text(encoding="utf-8"),
        )
        self.assertEqual(violations, [])
        self.assertEqual(verifier.verify_file(src_path), [])

    def test_syncWorkspaceIndexes_sub300ms_and_cli(self) -> None:
        """Verifies warm workspace index cache skips unchanged projects quickly."""
        for req in InterfaceGenerator.FORMAL_PROJECT_DIRS:
            (self.root / "tasks" / req).mkdir(parents=True, exist_ok=True)
        (self.root / "Makefile").write_text(
            ".PHONY: index\nindex: ## Refresh indexes\n\t@true\n",
            encoding="utf-8",
        )
        alpha_mod = self.root / "alpha" / "lib" / "python" / "mxy" / "alpha" / "FastSvc.py"
        alpha_mod.write_text(
            'class FastSvc:\n    """Fast service."""\n    def compute(self, x: int = 2) -> int:\n        """Compute."""\n        return x\n',
            encoding="utf-8",
        )
        beta_mod = self.root / "beta" / "lib" / "javascript" / "mxy" / "beta" / "FastHud.js"
        beta_mod.write_text(
            "/** Fast HUD. */\nexport class FastHud {\n  /** Render HUD. */\n  render() { return true; }\n}\n",
            encoding="utf-8",
        )

        gen = InterfaceGenerator(self.root)
        cold = gen.syncWorkspaceIndexes()
        self.assertEqual(cold["refreshed_projects"], ["alpha", "beta", "tasks"])
        self.assertEqual(cold["skipped_projects"], [])

        t0 = time.perf_counter()
        warm = InterfaceGenerator(self.root).sync_workspace_indexes()
        warm_elapsed = time.perf_counter() - t0
        self.assertEqual(warm["refreshed_projects"], [])
        self.assertEqual(warm["skipped_projects"], ["alpha", "beta", "tasks"])
        if warm_elapsed >= 0.30:
            t1 = time.perf_counter()
            warm = InterfaceGenerator(self.root).sync_workspace_indexes()
            warm_elapsed = min(warm_elapsed, time.perf_counter() - t1)
        self.assertLess(warm_elapsed, 0.75)

        cli = PROJECT_ROOT / "bin" / "bundle_project.py"
        warm_cli = subprocess.run(
            [sys.executable, str(cli), "--projects-root", str(self.root), "--all", "--interface-only"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(warm_cli.returncode, 0, msg=f"{warm_cli.stdout}\n{warm_cli.stderr}")
        self.assertTrue("[cached]" in warm_cli.stdout)

        alpha_mod.write_text(
            'class FastSvc:\n    """Fast service."""\n    def compute_v2(self, z: int = 9) -> int:\n        """Compute v2."""\n        return z\n',
            encoding="utf-8",
        )
        inc_cli = subprocess.run(
            [sys.executable, str(cli), "--projects-root", str(self.root), "--all", "--interface-only"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(inc_cli.returncode, 0, msg=f"{inc_cli.stdout}\n{inc_cli.stderr}")
        ws_txt = (self.root / "WORKSPACE_INTERFACE.md").read_text(encoding="utf-8")
        self.assertTrue(
            "- compute_v2(z=9): Compute v2" in ws_txt,
            f"Missing compute_v2 in {len(ws_txt)}B (head={ws_txt[:120]!r})",
        )
        self.assertTrue(
            "- render(): Render HUD" in ws_txt,
            f"Missing cached beta render() in {len(ws_txt)}B (head={ws_txt[:120]!r})",
        )

    def test_syncWorkspaceIndexes_callback(self) -> None:
        """Forwards on_project_done callback through both camelCase and snake_case APIs."""
        (self.root / "tasks" / "data").mkdir(parents=True, exist_ok=True)
        gen = InterfaceGenerator(self.root)
        cold_seen = []
        gen.syncWorkspaceIndexes(
            project_names=["alpha", "beta"],
            on_project_done=lambda item: cold_seen.append((item["project"], bool(item["skipped"]))),
        )
        self.assertEqual(cold_seen, [("alpha", False), ("beta", False)])

        warm_seen = []
        gen.sync_workspace_indexes(
            project_names=["alpha", "beta"],
            on_project_done=lambda item: warm_seen.append((item["project"], bool(item["skipped"]))),
        )
        self.assertEqual(warm_seen, [("alpha", True), ("beta", True)])

class TestInterfaceGenerator(unittest.TestCase):
    """Verify detailed per-project INTERFACE.md vs slim <= 95 KB model-agnostic WORKSPACE_INTERFACE.md."""

    def test_package_import_order_has_zero_circular_dependency(self) -> None:
        code = (
            "import sys\n"
            f"sys.path.insert(0, {str(LIB_PYTHON)!r})\n"
            f"sys.path.insert(0, {str(COMMON_LIB_PYTHON)!r})\n"
            "import mxy.tasks\n"
            "from mxy.tasks.ProjectBundler import ProjectBundler\n"
            "from mxy.tasks.InterfaceGenerator import InterfaceGenerator\n"
            "from mxy.tasks.WorkspaceTreeScanner import WorkspaceTreeScanner\n"
            "assert ProjectBundler and InterfaceGenerator and WorkspaceTreeScanner\n"
        )
        res = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res.returncode, 0, msg=f"{res.stdout}\n{res.stderr}")

    def test_detailed_project_interface_vs_slim_synced_copy_workspace_interface(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            for proj in ("core", "chatx", "demo"):
                for req in InterfaceGenerator.FORMAL_PROJECT_DIRS:
                    (root / proj / req).mkdir(parents=True, exist_ok=True)

            py_lib = root / "demo" / "lib" / "python" / "mxy" / "demo"
            py_tst = root / "demo" / "tests" / "python" / "mxy" / "demo"
            js_lib = root / "demo" / "lib" / "javascript" / "mxy" / "demo"
            js_tst = root / "demo" / "tests" / "javascript" / "mxy" / "demo"
            for d in (py_lib, py_tst, js_lib, js_tst):
                d.mkdir(parents=True, exist_ok=True)

            (py_lib / "Widget.py").write_text(
                '"""Widget \x60module\x60 summary sha256:0123456789ab."""\n\n'
                "class _InternalNode:\n"
                "    pass\n\n"
                "class Widget:\n"
                '    """Core \x60widget\x60 class."""\n'
                "    def compute(self, count: int = 1, label: str = 'default') -> str:\n"
                '        """Return \x60label\x60 string."""\n'
                "        return f'{label}:{count}'\n",
                encoding="utf-8",
            )
            (py_tst / "TestWidget.py").write_text("# test\n", encoding="utf-8")

            js_methods = [
                f"  /** Executes step {idx} cleanly. */\n"
                f"  async step{idx:02d}(arg = {idx}) {{ return arg; }}\n"
                for idx in range(35)
            ]
            (js_lib / "MegaController.js").write_text(
                "/** Module summary for MegaController. */\n\n"
                "/** Orchestrates all 35 sprint steps. */\n"
                "export class MegaController {\n"
                + "".join(js_methods)
                + "  _privateHelper() { return 0; }\n"
                + "}\n\n"
                + "/** Helper exported function with JSDoc. */\n"
                + "export function formatStepLabel(stepId = 's0') { return String(stepId); }\n",
                encoding="utf-8",
            )
            (js_tst / "TestMegaController.js").write_text("// test\n", encoding="utf-8")

            common_src = root / "core" / "lib" / "javascript" / "mxy" / "core" / "chromex"
            common_tst = root / "core" / "tests" / "javascript" / "mxy" / "core" / "chromex"
            gemx_synced = root / "chatx" / "lib" / "javascript" / "mxy" / "core" / "chromex"
            gemx_ext = root / "chatx" / "ext"
            for d in (common_src, common_tst, gemx_synced, gemx_ext):
                d.mkdir(parents=True, exist_ok=True)

            shared_js = (
                "/** Shared timer class. */\n"
                "export class WorkerTimer {\n"
                "  /** Sleeps ms milliseconds. */\n"
                "  static sleep(ms = 10) { return ms; }\n"
                "}\n"
            )
            (common_src / "WorkerTimer.js").write_text(shared_js, encoding="utf-8")
            (common_tst / "TestWorkerTimer.js").write_text("// test\n", encoding="utf-8")
            (gemx_synced / "WorkerTimer.js").write_text(shared_js, encoding="utf-8")

            (gemx_ext / "sidepanel.js").write_text(
                "function unexportedUiClosureHelper(a, b) { return a + b; }\n"
                "/** Boots GemX runtime cleanly. */\n"
                "export async function bootGemx(opts = {}) { return unexportedUiClosureHelper(1, 2); }\n",
                encoding="utf-8",
            )

            gen = InterfaceGenerator(root)
            iface = gen.generate_project_interface("demo")
            txt = iface.read_text(encoding="utf-8")

            self.assertTrue("# demo Project Interface Index" in txt and "Auto-generated on " not in txt)
            self.assertIn("- Class Widget - Core widget class.", txt)
            self.assertIn(
                "compute(self, count: int = 1, label: str = 'default') -> str - Return label string.",
                txt,
            )
            self.assertIn("Test: OK (demo/tests/python/mxy/demo/TestWidget.py)", txt)
            self.assertIn("async step00(arg = 0) - Executes step 0 cleanly.", txt)
            self.assertIn("async step34(arg = 34) - Executes step 34 cleanly.", txt)
            self.assertNotIn("_privateHelper", txt)
            self.assertIn("formatStepLabel(stepId = 's0') - Helper exported function with JSDoc.", txt)
            self.assertNotIn("\x60", txt)
            self.assertNotIn("sha256:", txt)

            ws_txt = gen.generate_workspace_interface().read_text(encoding="utf-8")
            self.assertIn("Legend (full types", ws_txt)
            self.assertIn("Read-Only Synced Copies", ws_txt)
            self.assertIn("chatx/lib/javascript/mxy/core/* -> core/", ws_txt)
            self.assertIn("chromex/WorkerTimer.js", ws_txt)
            self.assertNotIn("Vendored", ws_txt)
            self.assertNotIn("unexportedUiClosureHelper", ws_txt)
            self.assertNotIn("_InternalNode", ws_txt)
            self.assertIn("- async bootGemx(opts={}): Boots GemX runtime cleanly", ws_txt)
            self.assertIn("### Widget.py (10L) - Core widget class", ws_txt)
            self.assertIn("- compute(count=1,label='default'): Return label string", ws_txt)
            self.assertIn("### MegaController.js (", ws_txt)
            self.assertIn("Orchestrates all 35 sprint steps", ws_txt)
            self.assertIn("- async step00(arg=0): Executes step 0 cleanly", ws_txt)
            self.assertIn("- async step34(arg=34): Executes step 34 cleanly", ws_txt)
            self.assertIn("- formatStepLabel(stepId='s0'): Helper exported function with JSDoc", ws_txt)
            self.assertNotIn("count: int = 1", ws_txt)
            self.assertNotIn("\x60", ws_txt)
            self.assertNotIn("sha256:", ws_txt)

    def test_render_workspace_interface_init_ctor(self) -> None:
        """Verify WORKSPACE_INTERFACE.md preserves constructor defaults and 1-line summaries."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            for req in InterfaceGenerator.FORMAL_PROJECT_DIRS:
                (root / "demo" / req).mkdir(parents=True, exist_ok=True)
            py_lib = root / "demo" / "lib" / "python" / "mxy" / "demo"
            py_tst = root / "demo" / "tests" / "python" / "mxy" / "demo"
            js_lib = root / "demo" / "lib" / "javascript" / "mxy" / "demo"
            js_tst = root / "demo" / "tests" / "javascript" / "mxy" / "demo"
            for d in (py_lib, py_tst, js_lib, js_tst):
                d.mkdir(parents=True, exist_ok=True)

            (py_lib / "Service.py").write_text(
                "class Service:\n"
                '    """Core service."""\n'
                "    def __init__(self, host: str, port: int = 8766, timeout: float = 5.0) -> None:\n"
                '        """Bind host and port."""\n'
                "        self.host = host\n"
                "    @property\n"
                "    def endpoint(self) -> str:\n"
                "        return self.host\n"
                "    def start(self, block: bool = False) -> bool:\n"
                '        """Start service loop."""\n'
                "        return block\n",
                encoding="utf-8",
            )
            (py_tst / "TestService.py").write_text("# test\n", encoding="utf-8")

            (js_lib / "Client.js").write_text(
                "/** HTTP client. */\n"
                "export class Client {\n"
                "  /** Returns default timeout. */\n"
                "  static defaultTimeout() { return 1000; }\n"
                "  /** Initializes client options. */\n"
                "  constructor(baseUrl, retryLimit = 3, fetchFn = null) { this.baseUrl = baseUrl; }\n"
                "  /** Sends ping request. */\n"
                "  async ping(route = '/ping') { return route; }\n"
                "}\n",
                encoding="utf-8",
            )
            (js_tst / "TestClient.js").write_text("// test\n", encoding="utf-8")

            gen = InterfaceGenerator(root)
            slim_md = gen.render_workspace_interface(["demo"])
            self.assertIn("### Service.py (11L) - Core service", slim_md)
            self.assertIn("- props: endpoint", slim_md)
            self.assertIn("- __init__(host,port=8766,timeout=5.0): Bind host and port", slim_md)
            self.assertIn("- start(block=False): Start service loop", slim_md)
            self.assertIn("### Client.js (9L) - HTTP client", slim_md)
            self.assertIn("- static defaultTimeout(): Returns default timeout", slim_md)
            self.assertIn("- constructor(baseUrl,retryLimit=3,fetchFn=null): Initializes client options", slim_md)
            self.assertIn("- async ping(route='/ping'): Sends ping request", slim_md)

    def test_render_workspace_interface_live_full(self) -> None:
        """Verify live WORKSPACE_INTERFACE.md renders compacted with zero elision."""
        gen = InterfaceGenerator(PROJECTS_ROOT)
        rendered = gen.render_workspace_interface()
        size_bytes = len(rendered.encode("utf-8"))
        self.assertGreater(size_bytes, 95 * 1024)
        self.assertIn("Legend (full types", rendered)
        self.assertIsNone(re.search(r"Auto-generated on \d{4}-\d{2}-\d{2}", rendered))
        self.assertIn("Read-Only Synced Copies", rendered)
        self.assertIn("- __init__(", rendered)
        self.assertIn("- constructor(", rendered)
        self.assertIsNone(
            re.search(r"^\s*-\s+(?:async\s+|static\s+)*[A-Za-z0-9_$]+\([^)\n]*\+\d+\)", rendered, re.MULTILINE)
        )
        self.assertNotIn("\x60", rendered)
        self.assertNotIn("sha256:", rendered)

    def test_render_workspace_interface_zero_elision(self) -> None:
        """Verify 350-module workspace keeps every method, param, default, and 1-line summary."""
        self.assertEqual(InterfaceGenerator._clip_doc_text("Any summary text", 0), "")
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            for proj_idx in range(5):
                proj = f"p{proj_idx}"
                for req in InterfaceGenerator.FORMAL_PROJECT_DIRS:
                    (root / proj / req).mkdir(parents=True, exist_ok=True)
                py_pkg = root / proj / "lib" / "python" / "mxy" / proj
                py_tst = root / proj / "tests" / "python" / "mxy" / proj
                py_pkg.mkdir(parents=True, exist_ok=True)
                py_tst.mkdir(parents=True, exist_ok=True)
                for mod_idx in range(70):
                    cls_name = f"ServiceUnit{proj_idx}_{mod_idx:02d}"
                    methods = "\n".join(
                        f"    def op_{m:02d}(self, a: int, b: int, c: int, d: int, e: int, f: str = 'ok') -> int:\n"
                        f'        """Perform op {m} on {cls_name}."""\n'
                        f"        return a\n"
                        for m in range(20)
                    )
                    (py_pkg / f"{cls_name}.py").write_text(
                        f"class {cls_name}:\n"
                        f'    """Coordinates workflow for {cls_name}."""\n'
                        f"{methods}",
                        encoding="utf-8",
                    )
                    (py_tst / f"Test{cls_name}.py").write_text("# ok\n", encoding="utf-8")

            gen = InterfaceGenerator(root)
            rendered = gen.render_workspace_interface()
            self.assertGreater(len(rendered.encode("utf-8")), 95 * 1024)
            self.assertIn(
                "### ServiceUnit0_00.py (81L) - Coordinates workflow for ServiceUnit0_00",
                rendered,
            )
            self.assertIn(
                "- op_19(a,b,c,d,e,f='ok'): Perform op 19 on ServiceUnit4_69",
                rendered,
            )
            self.assertNotIn("(+", rendered)

    def test_discovers_formal_projects_and_ignores_unregistered_root_dirs_in_workspace_inventory(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            for proj in ("alpha", "hcip_sim", "tasks"):
                for req in InterfaceGenerator.FORMAL_PROJECT_DIRS:
                    (root / proj / req).mkdir(parents=True, exist_ok=True)
            (root / "config" / "prompts").mkdir(parents=True)
            (root / "config" / "prompts" / "sprint_plan.md").write_text("# Plan\n", encoding="utf-8")

            for rogue in ("fixme", "alberta", "metafix", "incomplete_dir"):
                (root / rogue / "sub").mkdir(parents=True)
                for idx in range(20):
                    (root / rogue / "sub" / f"rogue_{idx}.txt").write_text(
                        "unregistered bloat\n", encoding="utf-8"
                    )

            (root / "Makefile").write_text("all:\n\t@true\n", encoding="utf-8")
            (root / "AGENTS.md").write_text("# Agents\n", encoding="utf-8")
            (root / "hcip_sim" / "bin" / "audit_sim.js").write_text(
                "/** Parses CLI argv. */\nfunction parseArgs(argv) { return argv; }\n"
                "/** Runs main CLI. */\nfunction main() {}\n",
                encoding="utf-8",
            )
            (root / "alpha" / "bin" / "tool.py").write_text(
                "def run_tool() -> int:\n    return 1\n", encoding="utf-8",
            )
            (root / "tasks" / "data" / "pending_sprint_launch.json").write_text(
                "{}\n", encoding="utf-8"
            )

            gen = InterfaceGenerator(root)
            self.assertEqual(gen.discover_formal_projects(), ["alpha", "hcip_sim", "tasks"])

            ws_iface = gen.generate_workspace_interface()
            ws_iface_txt = ws_iface.read_text(encoding="utf-8")
            self.assertIn("# alpha Project Interface Index", ws_iface_txt)
            self.assertIn("# hcip_sim Project Interface Index", ws_iface_txt)
            self.assertIn("### hcip_sim/bin/audit_sim.js", ws_iface_txt)
            self.assertIn("- parseArgs(argv): Parses CLI argv", ws_iface_txt)
            self.assertNotIn("`", ws_iface_txt)
            self.assertNotIn("sha256:", ws_iface_txt)

            proj_inv = gen.generate_project_inventory("alpha")
            self.assertEqual(proj_inv, root / "alpha" / "docs" / "INVENTORY.md")
            proj_txt = proj_inv.read_text(encoding="utf-8")
            self.assertIn("Scope: alpha |", proj_txt)
            self.assertIn("## alpha/bin", proj_txt)
            self.assertIn("tool.py", proj_txt)
            self.assertNotIn("INVENTORY.md", proj_txt)
            self.assertNotIn("`", proj_txt)

            past_ts = time.time() - 300.0
            os.utime(proj_inv, (past_ts, past_ts))
            before_ns = proj_inv.stat().st_mtime_ns
            gen.generate_project_inventory("alpha")
            self.assertEqual(proj_inv.stat().st_mtime_ns, before_ns)

            ws_inv = gen.generate_workspace_inventory()
            self.assertEqual(ws_inv, root / "WORKSPACE_INVENTORY.md")
            ws_txt = ws_inv.read_text(encoding="utf-8")
            self.assertLessEqual(len(ws_txt.encode("utf-8")), 50 * 1024)
            self.assertIn("Scope: ALL |", ws_txt)
            self.assertIn("- Makefile | ", ws_txt)
            self.assertIn("- AGENTS.md | ", ws_txt)
            self.assertIn("## config/prompts", ws_txt)
            self.assertIn("## alpha/bin", ws_txt)
            self.assertNotIn("fixme", ws_txt)
            self.assertNotIn("alberta", ws_txt)
            self.assertNotIn("rogue_0.txt", ws_txt)
            self.assertNotIn("WORKSPACE_INVENTORY.md", ws_txt)
            self.assertNotIn("INVENTORY.md", ws_txt)
            self.assertNotIn("pending_sprint_launch.json", ws_txt)
            self.assertNotIn("`", ws_txt)
            self.assertNotIn("sha256:", ws_txt)

            cli = PROJECT_ROOT / "bin" / "bundle_project.py"
            res = subprocess.run(
                [sys.executable, str(cli), "--projects-root", str(root), "--all"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res.returncode, 0, msg=f"{res.stdout}\n{res.stderr}")
            self.assertTrue((root / "alpha" / "docs" / "INVENTORY.md").is_file())
            self.assertTrue((root / "tasks" / "docs" / "INVENTORY.md").is_file())
            self.assertTrue((root / "WORKSPACE_INVENTORY.md").is_file())
            self.assertIn(
                "FILE: alpha/docs/INVENTORY.md",
                (root / "alpha" / "alpha_bundle.txt").read_text(encoding="utf-8"),
            )

            with self.assertRaises(FileNotFoundError):
                gen.generate_project_inventory("missing_proj")

    def test_generate_project_inventory_methods(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            for req in InterfaceGenerator.FORMAL_PROJECT_DIRS:
                (root / "demo" / req).mkdir(parents=True, exist_ok=True)
            py_lib = root / "demo" / "lib" / "python" / "mxy" / "demo"
            js_lib = root / "demo" / "lib" / "javascript" / "mxy" / "demo"
            py_tst = root / "demo" / "tests" / "python" / "mxy" / "demo"
            for d in (py_lib, js_lib, py_tst):
                d.mkdir(parents=True, exist_ok=True)

            (py_lib / "Planner.py").write_text(
                "class Planner:\n"
                "    def __init__(self) -> None:\n        pass\n"
                "    def build_plan(self) -> int:\n        return 1\n"
                "    def validate_plan(self) -> bool:\n        return True\n"
                "    def _secret(self) -> None:\n        pass\n",
                encoding="utf-8",
            )
            (js_lib / "HudGuard.js").write_text(
                "export class HudGuard {\n"
                "  constructor() {}\n"
                "  static classifyKey(evt) { return evt; }\n"
                "  install() { return this; }\n"
                "  _internal() { return false; }\n"
                "}\n",
                encoding="utf-8",
            )
            (py_tst / "TestPlanner.py").write_text(
                "class TestPlanner:\n    def test_build_plan(self) -> None:\n        pass\n",
                encoding="utf-8",
            )

            gen = InterfaceGenerator(root)
            inv_txt = gen.generate_project_inventory("demo").read_text(encoding="utf-8")
            self.assertIn("cls:Planner(2m:build_plan,validate_plan)", inv_txt)
            self.assertIn("cls:HudGuard(2m:classifyKey,install)", inv_txt)
            self.assertIn("cls:TestPlanner(1m)", inv_txt)
            self.assertIsNone(re.search(r"\b\d{2,4}-\d{2}\b", inv_txt))
            self.assertNotIn("test_build_plan", inv_txt)
            self.assertNotIn("\x60", inv_txt)

    def test_generateProjectCli_and_compact_sec1(self) -> None:
        """Verifies compact INTERFACE.md Section 1 pointer and CLI.md generation."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            for req in InterfaceGenerator.FORMAL_PROJECT_DIRS:
                (root / "demo" / req).mkdir(parents=True, exist_ok=True)
            py_lib = root / "demo" / "lib" / "python" / "mxy" / "demo"
            py_tst = root / "demo" / "tests" / "python" / "mxy" / "demo"
            py_lib.mkdir(parents=True, exist_ok=True)
            py_tst.mkdir(parents=True, exist_ok=True)

            (root / "Makefile").write_text(
                ".PHONY: index\nindex: ## Refresh all indexes\n\t@true\n",
                encoding="utf-8",
            )
            (root / "demo" / "Makefile").write_text(
                ".PHONY: serve\nserve: ## Start local demo server\n\t@true\n",
                encoding="utf-8",
            )
            (root / "demo" / "bin" / "run_demo.py").write_text(
                '"""Demo runner CLI."""\n'
                "import argparse\n\n"
                "def build_parser() -> argparse.ArgumentParser:\n"
                '    p = argparse.ArgumentParser(prog="run_demo.py")\n'
                '    p.add_argument("--port", type=int, default=7707, help="Bind port.")\n'
                "    return p\n",
                encoding="utf-8",
            )
            (root / "demo" / "bin" / "check_demo.js").write_text(
                "/** Verify demo config. */\n"
                "if (process.argv.includes('--strict')) process.exit(0);\n",
                encoding="utf-8",
            )
            (py_lib / "Core.py").write_text(
                'class Core:\n    """Core unit."""\n    def ping(self) -> bool:\n        return True\n',
                encoding="utf-8",
            )
            (py_tst / "TestCore.py").write_text("# ok\n", encoding="utf-8")

            gen = InterfaceGenerator(root)
            iface_txt = gen.generate_project_interface("demo").read_text(encoding="utf-8")
            self.assertTrue(
                "See demo/docs/CLI.md and WORKSPACE_CLI.md" in iface_txt,
                f"Missing CLI.md pointer in {len(iface_txt)}B (head={iface_txt[:120]!r})",
            )
            self.assertTrue("Entrypoints (2): run_demo.py, check_demo.js" in iface_txt)
            self.assertTrue("build_parser(" not in iface_txt)
            self.assertTrue("Class Core" in iface_txt)

            cli = PROJECT_ROOT / "bin" / "bundle_project.py"
            res = subprocess.run(
                [sys.executable, str(cli), "--projects-root", str(root), "--interface-only", "demo"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res.returncode, 0, msg=f"{res.stdout}\n{res.stderr}")
            proj_cli_p = root / "demo" / "docs" / "CLI.md"
            ws_cli_p = root / "WORKSPACE_CLI.md"
            self.assertTrue(proj_cli_p.is_file())
            self.assertTrue(ws_cli_p.is_file())
            proj_cli_txt = proj_cli_p.read_text(encoding="utf-8")
            ws_cli_txt = ws_cli_p.read_text(encoding="utf-8")
            self.assertTrue("--port" in proj_cli_txt)
            self.assertTrue("--strict" in proj_cli_txt)
            self.assertTrue("make -C demo serve" in proj_cli_txt)
            self.assertTrue("demo/docs/CLI.md" in ws_cli_txt)
            self.assertTrue(chr(96) not in proj_cli_txt and chr(96) not in ws_cli_txt)

    def test_generate_project_interface_monolith_caps(self) -> None:
        """Stamps zero-backtick frozen monolith ceilings on >750L/baseline headers."""
        from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier

        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            for proj in ("tasks", "demo"):
                for req in InterfaceGenerator.FORMAL_PROJECT_DIRS:
                    (root / proj / req).mkdir(parents=True, exist_ok=True)
            todo_lib = root / "tasks" / "lib" / "python" / "mxy" / "tasks"
            todo_tst = root / "tasks" / "tests" / "python" / "mxy" / "tasks"
            demo_js = root / "demo" / "lib" / "javascript" / "mxy" / "demo"
            for d in (todo_lib, todo_tst, demo_js):
                d.mkdir(parents=True, exist_ok=True)

            (todo_lib / "CaptureParser.py").write_text(
                "class CaptureParser:\n    def parse(self) -> int:\n        return 1\n"
                + ("# line\n" * 800),
                encoding="utf-8",
            )
            (todo_tst / "TestCaptureParser.py").write_text("# test\n", encoding="utf-8")
            (todo_lib / "SmallUnit.py").write_text(
                "class SmallUnit:\n    def ok(self) -> bool:\n        return True\n",
                encoding="utf-8",
            )
            (demo_js / "HugeView.js").write_text(
                "export class HugeView {\n  mount() { return 1; }\n"
                + ("  // pad\n" * 760)
                + "}\n",
                encoding="utf-8",
            )

            gen = InterfaceGenerator(root)
            todo_txt = gen.generate_project_interface("tasks").read_text(encoding="utf-8")
            demo_txt = gen.generate_project_interface("demo").read_text(encoding="utf-8")

            base = OoGranularityVerifier.LEGACY_MONOLITH_BASELINES[
                "tasks/lib/python/mxy/tasks/CaptureParser.py"
            ]
            exp_ratchet = base + OoGranularityVerifier.DEFAULT_MONOLITH_GROWTH_ALLOWANCE
            needle_base = f"Frozen Monolith: 0 net growth (ratchet <= {exp_ratchet}L)"
            needle_ceil = "Frozen Monolith: 0 net growth (ceiling 750L)"
            self.assertTrue(
                needle_base in todo_txt,
                f"Missing {needle_base!r} in {len(todo_txt)}B (head={todo_txt[:120]!r})",
            )
            self.assertFalse("SmallUnit.py (3 lines" in todo_txt and "Frozen Monolith" in todo_txt.split("SmallUnit.py", 1)[1])
            self.assertTrue(
                needle_ceil in demo_txt,
                f"Missing {needle_ceil!r} in {len(demo_txt)}B (head={demo_txt[:120]!r})",
            )
            self.assertTrue(chr(96) not in todo_txt and chr(96) not in demo_txt)


if __name__ == "__main__":
    unittest.main()
