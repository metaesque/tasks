"""Unit tests for mxy.tasks.IncrementalTestImpactResolver impact graph and safe escalation."""

import ast
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB_PYTHON = PROJECTS_ROOT / "core" / "lib" / "python"
for _lib in (LIB_PYTHON, COMMON_LIB_PYTHON):
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy.tasks.IncrementalTestImpactResolver import IncrementalTestImpactResolver  # noqa: E402
from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402


class TestIncrementalTestImpactResolver(unittest.TestCase):
    """Verifies 1:1 mirrors, depth-2 Python/JS reverse imports, core/bin/ext refs, & escalation."""

    def test_depth2_python_and_js_reverse_imports_common_importers_and_bin_ext_stems(self) -> None:
        """Resolves 1:1 mirrors + depth-2 dependents while isolating depth-3+ and unrelated suites."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()

            # 1. Scaffold common Python + JS upstream modules
            c_py = root / "core" / "lib" / "python" / "mxy" / "core" / "workspace"
            c_tpy = root / "core" / "tests" / "python" / "mxy" / "core" / "workspace"
            c_js = root / "core" / "lib" / "javascript" / "mxy" / "core" / "chromex"
            c_tjs = root / "core" / "tests" / "javascript" / "mxy" / "core" / "chromex"
            for d in (c_py, c_tpy, c_js, c_tjs):
                d.mkdir(parents=True, exist_ok=True)
            (c_py / "SharedUtil.py").write_text("class SharedUtil:\n    pass\n", encoding="utf-8")
            (c_tpy / "TestSharedUtil.py").write_text("import unittest\n", encoding="utf-8")
            (c_js / "KvLedger.js").write_text("export class KvLedger {}\n", encoding="utf-8")
            (c_tjs / "TestKvLedger.js").write_text(
                "import { KvLedger } from '../../../../../lib/javascript/mxy/core/chromex/KvLedger.js';\n",
                encoding="utf-8",
            )

            # 2. Scaffold alpha Python project with Leaf -> Mid -> Top -> FarDepth3 (both sort directions) + Unrelated
            a_py = root / "alpha" / "lib" / "python" / "mxy" / "alpha"
            a_tpy = root / "alpha" / "tests" / "python" / "mxy" / "alpha"
            a_bin = root / "alpha" / "bin"
            for d in (a_py, a_tpy, a_bin):
                d.mkdir(parents=True, exist_ok=True)
            (a_py / "Leaf.py").write_text(
                "from mxy.core.workspace.SharedUtil import SharedUtil\nclass Leaf:\n    pass\n",
                encoding="utf-8",
            )
            (a_py / "Mid.py").write_text("from mxy.alpha.Leaf import Leaf\nclass Mid:\n    pass\n", encoding="utf-8")
            (a_py / "Top.py").write_text("from mxy.alpha.Mid import Mid\nclass Top:\n    pass\n", encoding="utf-8")
            (a_py / "FarDepth3.py").write_text("from mxy.alpha.Top import Top\nclass FarDepth3:\n    pass\n", encoding="utf-8")
            (a_py / "ZetaDepth3.py").write_text("from mxy.alpha.Top import Top\nclass ZetaDepth3:\n    pass\n", encoding="utf-8")
            (a_py / "Unrelated.py").write_text("class Unrelated:\n    pass\n", encoding="utf-8")
            (a_bin / "audit_alpha.py").write_text("print('ok')\n", encoding="utf-8")

            for name in ("Leaf", "Mid", "Top", "FarDepth3", "ZetaDepth3", "Unrelated"):
                (a_tpy / f"Test{name}.py").write_text(
                    f"from mxy.alpha.{name} import {name}\n", encoding="utf-8"
                )
            (a_tpy / "TestAuditAlphaCli.py").write_text("# tests bin/audit_alpha.py\n", encoding="utf-8")

            # 3. Scaffold webx JS project with vendored common copy + ext/background.js
            w_common = root / "webx" / "lib" / "javascript" / "mxy" / "core" / "chromex"
            w_js = root / "webx" / "lib" / "javascript" / "mxy" / "webx"
            w_tjs = root / "webx" / "tests" / "javascript" / "mxy" / "webx"
            w_ext = root / "webx" / "ext"
            for d in (w_common, w_js, w_tjs, w_ext):
                d.mkdir(parents=True, exist_ok=True)
            (w_common / "KvLedger.js").write_text("export class KvLedger {}\n", encoding="utf-8")
            (w_js / "GuardCtrl.js").write_text(
                "import { KvLedger } from '../core/chromex/KvLedger.js';\nexport class GuardCtrl {}\n",
                encoding="utf-8",
            )
            (w_js / "HudView.js").write_text(
                "import { GuardCtrl } from './GuardCtrl.js';\nexport class HudView {}\n",
                encoding="utf-8",
            )
            (w_js / "ZetaViewDepth3.js").write_text(
                "import { HudView } from './HudView.js';\nexport class ZetaViewDepth3 {}\n",
                encoding="utf-8",
            )
            (w_js / "DragCtrl.js").write_text("export class DragCtrl {}\n", encoding="utf-8")
            (w_ext / "background.js").write_text("export function runBg() {}\n", encoding="utf-8")
            (w_tjs / "TestGuardCtrl.js").write_text("import { GuardCtrl } from '../../../../lib/javascript/mxy/webx/GuardCtrl.js';\n", encoding="utf-8")
            (w_tjs / "TestHudView.js").write_text("import { HudView } from '../../../../lib/javascript/mxy/webx/HudView.js';\n", encoding="utf-8")
            (w_tjs / "TestZetaViewDepth3.js").write_text("import { ZetaViewDepth3 } from '../../../../lib/javascript/mxy/webx/ZetaViewDepth3.js';\n", encoding="utf-8")
            (w_tjs / "TestDragCtrl.js").write_text("import { DragCtrl } from '../../../../lib/javascript/mxy/webx/DragCtrl.js';\n", encoding="utf-8")
            (w_tjs / "TestBackgroundWorker.js").write_text("import { runBg } from '../../../../ext/background.js';\n", encoding="utf-8")

            resolver = IncrementalTestImpactResolver(root)

            # A. Single-file Python edit resolves Leaf + depth-1 Mid + depth-2 Top, skipping FarDepth3, ZetaDepth3 & Unrelated
            res_leaf = resolver.resolve(["alpha/lib/python/mxy/alpha/Leaf.py"], ["alpha"])
            self.assertEqual(res_leaf["mode"], "incremental")
            self.assertEqual(
                res_leaf["projects"]["alpha"]["py_tests"],
                [
                    "alpha/tests/python/mxy/alpha/TestLeaf.py",
                    "alpha/tests/python/mxy/alpha/TestMid.py",
                    "alpha/tests/python/mxy/alpha/TestTop.py",
                ],
            )

            # B. Upstream common JS edit resolves common mirror + downstream webx depth-1 & depth-2 importers (excluding depth-3 ZetaViewDepth3)
            res_common_js = resolver.resolve(
                ["core/lib/javascript/mxy/core/chromex/KvLedger.js"],
                ["core", "webx"],
            )
            self.assertEqual(res_common_js["mode"], "incremental")
            self.assertEqual(
                res_common_js["projects"]["core"]["js_tests"],
                ["core/tests/javascript/mxy/core/chromex/TestKvLedger.js"],
            )
            self.assertEqual(
                res_common_js["projects"]["webx"]["js_tests"],
                [
                    "webx/tests/javascript/mxy/webx/TestGuardCtrl.js",
                    "webx/tests/javascript/mxy/webx/TestHudView.js",
                ],
            )

            # C. Upstream common Python edit resolves downstream alpha Leaf (depth 1) & Mid (depth 2)
            res_common_py = resolver.resolve(
                ["core/lib/python/mxy/core/workspace/SharedUtil.py"],
                ["core", "alpha"],
            )
            self.assertEqual(
                res_common_py["projects"]["alpha"]["py_tests"],
                [
                    "alpha/tests/python/mxy/alpha/TestLeaf.py",
                    "alpha/tests/python/mxy/alpha/TestMid.py",
                ],
            )

            # D. bin/ and ext/ edits match stem and path-referencing tests
            res_scripts = resolver.resolve(
                ["alpha/bin/audit_alpha.py", "webx/ext/background.js"],
                ["alpha", "webx"],
            )
            self.assertEqual(
                res_scripts["projects"]["alpha"]["py_tests"],
                ["alpha/tests/python/mxy/alpha/TestAuditAlphaCli.py"],
            )
            self.assertEqual(
                res_scripts["projects"]["webx"]["js_tests"],
                ["webx/tests/javascript/mxy/webx/TestBackgroundWorker.js"],
            )

            # E. stage_env_filter writes WMC_ONLY_TESTS_JSON in incremental mode
            env_dict = {}
            mode = resolver.stage_env_filter(
                ["alpha/lib/python/mxy/alpha/Top.py"], ["alpha"], root, env_dict
            )
            self.assertEqual(mode, "incremental")
            staged = json.loads(Path(env_dict["WMC_ONLY_TESTS_JSON"]).read_text(encoding="utf-8"))
            self.assertEqual(
                staged["alpha"],
                [
                    "alpha/tests/python/mxy/alpha/TestFarDepth3.py",
                    "alpha/tests/python/mxy/alpha/TestTop.py",
                    "alpha/tests/python/mxy/alpha/TestZetaDepth3.py",
                ],
            )

    def test_foundation_files_empty_changes_and_zero_matches_escalate_to_full_suite(self) -> None:
        """Escalates safely to full mode on __init__.py, Makefile, manifest.json, *WorkspacePaths*, *Config*, or 0 matches."""
        for f_rel in (
            "Makefile",
            ".Makefile.inherit",
            "tasks/Makefile",
            "tasks/lib/python/mxy/tasks/__init__.py",
            "tasks/lib/python/mxy/tasks/WorkspacePaths.py",
            "core/lib/python/mxy/core/workspace/BaseWorkspacePaths.py",
            "chatx/manifest.json",
            "chatx/package.json",
            "core/data/vendor_targets.json",
            "chatx/lib/javascript/mxy/chatx/GemxConfig.js",
            "config/prompts/sprint_plan.md",
        ):
            self.assertTrue(IncrementalTestImpactResolver.is_foundation_file(f_rel), f_rel)

        for non_found in (
            "chatx/tests/javascript/mxy/chatx/TestGemxConfig.js",
            "tasks/lib/python/mxy/tasks/RuntimeVersionInspector.py",
            "chatx/data/gemx_defaults.json",
            "hcip/data/mail/rfq_config.json",
            "config/presets/chat_presets.json",
        ):
            self.assertFalse(IncrementalTestImpactResolver.is_foundation_file(non_found), non_found)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            t_dir = root / "alpha" / "tests" / "python" / "mxy" / "alpha"
            t_dir.mkdir(parents=True, exist_ok=True)
            (t_dir / "TestExisting.py").write_text("import unittest\n", encoding="utf-8")
            resolver = IncrementalTestImpactResolver(root)

            empty_res = resolver.resolve([], ["alpha"])
            self.assertEqual(empty_res["mode"], "full")
            self.assertEqual(empty_res["projects"]["alpha"]["mode"], "full")

            zero_match = resolver.resolve(["alpha/data/orphan_unused.json"], ["alpha"])
            self.assertEqual(zero_match["mode"], "full")
            self.assertEqual(zero_match["projects"]["alpha"]["reason"], "zero_matching_tests")

            env_full = {"WMC_ONLY_TESTS_JSON": "/tmp/stale.json"}
            f_mode = resolver.stage_env_filter(["alpha/Makefile"], ["alpha"], root, env_full)
            self.assertEqual(f_mode, "full")
            self.assertNotIn("WMC_ONLY_TESTS_JSON", env_full)

    def test_resolve_json_consumers_fast(self) -> None:
        """Resolves edited .json files in <30ms via filename, stem, subpath, and path helpers."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            py_dir = root / "alpha" / "lib" / "python" / "mxy" / "alpha"
            tpy_dir = root / "alpha" / "tests" / "python" / "mxy" / "alpha"
            tjs_dir = root / "alpha" / "tests" / "javascript" / "mxy" / "alpha"
            data_dir = root / "alpha" / "data" / "site"
            cfg_dir = root / "config" / "presets"
            for d in (py_dir, tpy_dir, tjs_dir, data_dir, cfg_dir):
                d.mkdir(parents=True, exist_ok=True)

            (data_dir / "hcip_bom_v12.json").write_text('{"items": []}\n', encoding="utf-8")
            (data_dir / "cad_v12.json").write_text('{"blocks": []}\n', encoding="utf-8")
            (root / "alpha" / "data" / "ledger_index.json").write_text("{}\n", encoding="utf-8")
            (cfg_dir / "chat_presets.json").write_text('{"presets": []}\n', encoding="utf-8")

            (py_dir / "AlphaWorkspacePaths.py").write_text(
                "from pathlib import Path\n\n" "class AlphaWorkspacePaths:\n"
                "    def __init__(self, root: Path) -> None:\n" "        self.root = root\n"
                "    def ledger_custom_store_loc(self) -> Path:\n"
                "        return self.root / 'alpha' / 'data' / 'ledger_index.json'\n"
                "    def unrelated_path(self) -> Path:\n"
                "        return self.root / 'alpha' / 'data' / 'other.txt'\n", encoding="utf-8"
            )
            (py_dir / "LedgerReader.py").write_text(
                "from mxy.alpha.AlphaWorkspacePaths import AlphaWorkspacePaths\n\n"
                "class LedgerReader:\n" "    def load(self, paths: AlphaWorkspacePaths) -> str:\n"
                "        return str(paths.ledger_custom_store_loc())\n", encoding="utf-8"
            )
            (py_dir / "PresetService.py").write_text(
                "class PresetService:\n" "    SPEC = 'config/presets/chat_presets.json'\n",
                encoding="utf-8"
            )
            (py_dir / "PresetHop1.py").write_text(
                "from mxy.alpha.PresetService import PresetService\nclass PresetHop1:\n    pass\n",
                encoding="utf-8",
            )
            (py_dir / "PresetHop2.py").write_text(
                "from mxy.alpha.PresetHop1 import PresetHop1\nclass PresetHop2:\n    pass\n",
                encoding="utf-8",
            )
            (py_dir / "PresetZetaHop3.py").write_text(
                "from mxy.alpha.PresetHop2 import PresetHop2\nclass PresetZetaHop3:\n    pass\n",
                encoding="utf-8",
            )
            (py_dir / "UnrelatedCalc.py").write_text(
                "from mxy.alpha.AlphaWorkspacePaths import AlphaWorkspacePaths\n"
                "class UnrelatedCalc:\n    pass\n", encoding="utf-8"
            )

            (tpy_dir / "TestBomFilename.py").write_text(
                "# loads hcip_bom_v12.json directly\n", encoding="utf-8"
            )
            (tjs_dir / "TestCadSubpath.js").write_text(
                "const p = 'site/cad_v12.json';\n", encoding="utf-8"
            )
            for mod_nm in (
                "LedgerReader", "PresetService", "PresetHop1", "PresetHop2", "PresetZetaHop3", "UnrelatedCalc"
            ):
                (tpy_dir / f"Test{mod_nm}.py").write_text(
                    f"from mxy.alpha.{mod_nm} import {mod_nm}\n", encoding="utf-8"
                )

            resolver = IncrementalTestImpactResolver(root)
            res_bom = {}
            elapsed_ms = 999.0
            for _ in range(4):
                resolver = IncrementalTestImpactResolver(root)
                t0 = time.perf_counter()
                res_bom = resolver.resolve(["alpha/data/site/hcip_bom_v12.json"], ["alpha"])
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                if elapsed_ms < 30.0:
                    break
            self.assertLess(elapsed_ms, 30.0)
            self.assertEqual(res_bom["mode"], "incremental")
            self.assertEqual(
                res_bom["projects"]["alpha"]["only_test_files"],
                ["alpha/tests/python/mxy/alpha/TestBomFilename.py"],
            )

            res_cad = resolver.resolve(["alpha/data/site/cad_v12.json"], ["alpha"])
            self.assertEqual(
                res_cad["projects"]["alpha"]["only_test_files"],
                ["alpha/tests/javascript/mxy/alpha/TestCadSubpath.js"],
            )

            res_helper = {}
            helper_ms = 999.0
            for _ in range(4):
                t1 = time.perf_counter()
                res_helper = resolver.resolve(["alpha/data/ledger_index.json"], ["alpha"])
                helper_ms = (time.perf_counter() - t1) * 1000.0
                if helper_ms < 30.0:
                    break
            self.assertLess(helper_ms, 30.0)
            self.assertEqual(
                res_helper["projects"]["alpha"]["only_test_files"],
                ["alpha/tests/python/mxy/alpha/TestLedgerReader.py"],
            )

            res_cfg = resolver.resolve(["config/presets/chat_presets.json"], ["alpha"])
            self.assertEqual(
                res_cfg["projects"]["alpha"]["only_test_files"],
                [
                    "alpha/tests/python/mxy/alpha/TestPresetHop1.py",
                    "alpha/tests/python/mxy/alpha/TestPresetHop2.py",
                    "alpha/tests/python/mxy/alpha/TestPresetService.py",
                ],
            )

    def test_resolve_bin_cli_and_smoke_suite(self) -> None:
        """Maps proj/bin/script edits to matching Test*Cli suites and TestCliEntrypointsSmoke."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            todo_bin = root / "tasks" / "bin"
            todo_tpy = root / "tasks" / "tests" / "python" / "mxy" / "tasks"
            alpha_bin = root / "alpha" / "bin"
            alpha_tpy = root / "alpha" / "tests" / "python" / "mxy" / "alpha"
            for d in (todo_bin, todo_tpy, alpha_bin, alpha_tpy):
                d.mkdir(parents=True, exist_ok=True)

            (todo_bin / "chatx_sprint.py").write_text("print('sprint')\n", encoding="utf-8")
            (todo_bin / "mxy_release.py").write_text("print('release')\n", encoding="utf-8")
            (todo_bin / "scan_workspace.py").write_text("print('scan')\n", encoding="utf-8")
            (todo_tpy / "TestChatxSprintCli.py").write_text("import unittest\n", encoding="utf-8")
            (todo_tpy / "TestMxyReleaseCli.py").write_text("import unittest\n", encoding="utf-8")
            (todo_tpy / "TestCliEntrypointsSmoke.py").write_text("import unittest\n", encoding="utf-8")
            (todo_tpy / "TestUnrelatedUnit.py").write_text("import unittest\n", encoding="utf-8")

            (alpha_bin / "alpha_deploy.py").write_text("print('deploy')\n", encoding="utf-8")
            (alpha_tpy / "TestDeployCli.py").write_text("import unittest\n", encoding="utf-8")
            (alpha_tpy / "TestOtherModule.py").write_text("import unittest\n", encoding="utf-8")

            resolver = IncrementalTestImpactResolver(root)

            res_sprint = resolver.resolve(["tasks/bin/chatx_sprint.py"], ["tasks"])
            self.assertEqual(res_sprint["mode"], "incremental")
            self.assertEqual(
                res_sprint["projects"]["tasks"]["py_tests"],
                [
                    "tasks/tests/python/mxy/tasks/TestChatxSprintCli.py",
                    "tasks/tests/python/mxy/tasks/TestCliEntrypointsSmoke.py",
                ],
            )

            res_scan = resolver.resolve(["tasks/bin/scan_workspace.py"], ["tasks"])
            self.assertEqual(
                res_scan["projects"]["tasks"]["py_tests"],
                ["tasks/tests/python/mxy/tasks/TestCliEntrypointsSmoke.py"],
            )

            res_cross = resolver.resolve(["alpha/bin/alpha_deploy.py"], ["alpha", "tasks"])
            self.assertEqual(
                res_cross["projects"]["alpha"]["py_tests"],
                ["alpha/tests/python/mxy/alpha/TestDeployCli.py"],
            )
            self.assertEqual(
                res_cross["projects"]["tasks"]["py_tests"],
                ["tasks/tests/python/mxy/tasks/TestCliEntrypointsSmoke.py"],
            )

    def test_resolve_mixed(self) -> None:
        """Combines incremental leaf targeting in one project with full escalation in another."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            a_lib = root / "alpha" / "lib" / "python" / "mxy" / "alpha"
            a_tst = root / "alpha" / "tests" / "python" / "mxy" / "alpha"
            b_tst = root / "beta" / "tests" / "python" / "mxy" / "beta"
            for d in (a_lib, a_tst, b_tst):
                d.mkdir(parents=True, exist_ok=True)
            (a_lib / "Item.py").write_text("class Item:\n    pass\n", encoding="utf-8")
            (a_tst / "TestItem.py").write_text("from mxy.alpha.Item import Item\n", encoding="utf-8")
            (b_tst / "TestBeta.py").write_text("import unittest\n", encoding="utf-8")

            res = IncrementalTestImpactResolver(root).resolve(
                ["alpha/lib/python/mxy/alpha/Item.py", "beta/Makefile"],
                ["alpha", "beta"],
            )
            self.assertEqual(res["mode"], "incremental")
            self.assertEqual(res["projects"]["alpha"]["mode"], "incremental")
            self.assertEqual(
                res["projects"]["alpha"]["only_test_files"],
                ["alpha/tests/python/mxy/alpha/TestItem.py"],
            )
            self.assertEqual(res["projects"]["beta"]["mode"], "full")
            self.assertEqual(res["projects"]["beta"]["reason"], "foundation_file_changed")
            self.assertEqual(list(res["only_test_files_by_project"].keys()), ["alpha"])

    def test_satisfies_oo_granularity_bounds(self) -> None:
        """Verifies IncrementalTestImpactResolver has one class and passes OoGranularityVerifier."""
        mod_path = PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "IncrementalTestImpactResolver.py"
        raw = mod_path.read_text(encoding="utf-8").replace("\r\n", "\n")
        tree = ast.parse(raw)
        cls_nodes = [n for n in tree.body if isinstance(n, ast.ClassDef)]
        self.assertEqual(len(cls_nodes), 1)
        verifier = OoGranularityVerifier(PROJECTS_ROOT)
        self.assertEqual(verifier.verify_file(mod_path), [])


if __name__ == "__main__":
    unittest.main()
