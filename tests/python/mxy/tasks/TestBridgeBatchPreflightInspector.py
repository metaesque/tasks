"""Unit tests for mxy.tasks.BridgeBatchPreflightInspector."""

import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB_PYTHON = PROJECT_ROOT.parent / "core" / "lib" / "python"
for _p in (LIB_PYTHON, COMMON_LIB_PYTHON):
    if _p.is_dir() and str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from mxy.tasks.BridgeBatchPreflightInspector import BridgeBatchPreflightInspector  # noqa: E402
from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class TestBridgeBatchPreflightInspector(unittest.TestCase):
    """Verifies <40ms OO headroom, >=12 KB PATCH mode, near-750L guards, & caller advisories."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for proj in ("core", "tasks", "chatx"):
            for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                (self.root / proj / sub).mkdir(parents=True, exist_ok=True)
        self.paths = WorkspacePaths(projects_root=self.root, domain_project="tasks")
        self.paths.ensure_dirs()
        self.inspector = BridgeBatchPreflightInspector(self.paths)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_inspect_file_modes_and_headroom(self) -> None:
        """Verify preflight tier, headroom, and mandatory PATCH detection across module tiers."""
        small_rel = "tasks/lib/python/mxy/tasks/SmallHelper.py"
        small_abs = self.root / small_rel
        small_abs.parent.mkdir(parents=True, exist_ok=True)
        small_abs.write_text(
            "class SmallHelper:\n    @property\n    def label(self) -> str:\n        return 'ok'\n"
            "    def alpha(self) -> int:\n        return 1\n    def beta(self) -> int:\n        return 2\n"
            "    def _priv(self) -> int:\n        return 0\n", encoding="utf-8"
        )
        big_sub750_rel = "chatx/lib/javascript/mxy/chatx/HodoBridgeClient.js"
        big_sub750_abs = self.root / big_sub750_rel
        big_sub750_abs.parent.mkdir(parents=True, exist_ok=True)
        pad_lines = "// padding comment line for >= 12 KB threshold verification\n" * 240
        big_sub750_abs.write_text(
            pad_lines + "export class HodoBridgeClient {\n  constructor() {}\n"
            "  get baseUrl() { return 'http://127.0.0.1:8766'; }\n  ping() { return 1; }\n"
            "  getStatus() { return 2; }\n  _internal() { return 0; }\n}\n", encoding="utf-8"
        )
        monolith_rel = "chatx/lib/javascript/mxy/chatx/GemxHudView.js"
        (self.root / monolith_rel).write_text(pad_lines + "export class GemxHudView {\n  mount() { return true; }\n}\n", encoding="utf-8")

        s_info = self.inspector.inspect_file(small_rel)
        self.assertEqual((s_info["exists"], s_info["oo_tier"], s_info["mode"], s_info["mandatory_patch"]), (True, "deep_module", "FILE", False))
        self.assertEqual((s_info["public_methods"], s_info["private_methods"], s_info["property_methods"]), (2, 1, 1))
        self.assertEqual((s_info["line_ceiling"], s_info["line_headroom"], s_info["method_ceiling"], s_info["method_headroom"]), (750, 750 - s_info["lines"], 16, 14))
        self.assertFalse(s_info["near_ceiling"])

        b_info = self.inspector.inspect_file(big_sub750_rel)
        self.assertTrue(b_info["exists"] and b_info["bytes"] >= 12288 and b_info["mandatory_patch"])
        self.assertEqual((b_info["oo_tier"], b_info["public_methods"], b_info["private_methods"], b_info["property_methods"], b_info["line_ceiling"], b_info["mode"]), ("legacy_sub750", 2, 1, 1, 750, "PATCH"))

        exp_base = OoGranularityVerifier.LEGACY_MONOLITH_BASELINES[monolith_rel]
        exp_ceil = exp_base + OoGranularityVerifier.DEFAULT_MONOLITH_GROWTH_ALLOWANCE
        m_info = self.inspector.inspect_file(monolith_rel)
        self.assertEqual((m_info["oo_tier"], m_info["baseline_lines"], m_info["line_ceiling"], m_info["line_headroom"], m_info["mode"]), ("legacy_monolith", exp_base, exp_ceil, exp_ceil - m_info["lines"], "PATCH"))

        n_info = self.inspector.inspect_file("tasks/lib/python/mxy/tasks/BrandNewInspector.py")
        self.assertEqual((n_info["exists"], n_info["oo_tier"], n_info["line_headroom"], n_info["method_headroom"], n_info["mode"]), (False, "deep_module", 750, 16, "FILE"))

    def test_inspect_file_monolith_ratchet_sync(self) -> None:
        """Verify preflight monolith baselines match OoGranularityVerifier on GemX targets."""
        from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier

        targets = (
            "chatx/ext/background.js",
            "chatx/lib/javascript/mxy/chatx/GemxHudView.js",
            "chatx/lib/javascript/mxy/chatx/SprintController.js",
        )
        for rel_path in targets:
            abs_p = self.root / rel_path
            abs_p.parent.mkdir(parents=True, exist_ok=True)
            abs_p.write_text("// stub line\n" * 20, encoding="utf-8")
            exp_base = OoGranularityVerifier.LEGACY_MONOLITH_BASELINES[rel_path]
            exp_ceil = exp_base + OoGranularityVerifier.DEFAULT_MONOLITH_GROWTH_ALLOWANCE
            info = self.inspector.inspect_file(rel_path)
            self.assertEqual(info["oo_tier"], "legacy_monolith")
            self.assertEqual(info["baseline_lines"], exp_base)
            self.assertEqual(info["line_ceiling"], exp_ceil)
            self.assertEqual(info["line_headroom"], exp_ceil - 20)

    def test_inspect_batch_reverse_imports_sub40ms(self) -> None:
        from mxy.tasks.HodoBridgeHandler import HodoBridgeHandler

        pkg = self.root / "tasks" / "lib" / "python" / "mxy" / "tasks"
        t_pkg = self.root / "tasks" / "tests" / "python" / "mxy" / "tasks"
        pkg.mkdir(parents=True, exist_ok=True)
        t_pkg.mkdir(parents=True, exist_ok=True)

        (pkg / "CoreWidget.py").write_text(
            "class CoreWidget:\n    def compute(self) -> int:\n        return 42\n",
            encoding="utf-8",
        )
        (pkg / "ConsumerService.py").write_text(
            "from mxy.tasks.CoreWidget import CoreWidget\n\n"
            "class ConsumerService:\n    def run(self) -> int:\n        return CoreWidget().compute()\n",
            encoding="utf-8",
        )
        (t_pkg / "TestCoreWidget.py").write_text(
            "import unittest\nfrom mxy.tasks.CoreWidget import CoreWidget\n"
            "class TestCoreWidget(unittest.TestCase):\n    pass\n", encoding="utf-8"
        )
        (t_pkg / "TestConsumerService.py").write_text(
            "import unittest\nfrom mxy.tasks.ConsumerService import ConsumerService\n"
            "class TestConsumerService(unittest.TestCase):\n    pass\n", encoding="utf-8"
        )
        for idx in range(8):
            (t_pkg / f"TestUnrelated{idx}.py").write_text(
                f"import unittest\nclass TestUnrelated{idx}(unittest.TestCase):\n    pass\n",
                encoding="utf-8",
            )

        req_body = {
            "files": ["tasks/lib/python/mxy/tasks/CoreWidget.py"],
            "batch_id": "B3",
            "gear": "HIGH",
            "target_projects": ["tasks"],
        }
        st_code, res = 0, {"elapsed_ms": 999.0}
        for _ in range(4):
            st_code, res = HodoBridgeHandler.execute_batch_preflight_request(self.paths, req_body)
            if float(res.get("elapsed_ms") or 0.0) < 40.0:
                break
        self.assertEqual(st_code, 200)
        self.assertTrue(res["ok"])
        self.assertLess(res["elapsed_ms"], 40.0)
        self.assertIn("tasks/tests/python/mxy/tasks/TestCoreWidget.py", res["impacted_tests"])
        self.assertIn("tasks/tests/python/mxy/tasks/TestConsumerService.py", res["impacted_tests"])
        self.assertEqual(
            res["reverse_caller_tests"], ["tasks/tests/python/mxy/tasks/TestConsumerService.py"]
        )
        self.assertIn("Turn-2 Reverse-Caller Test Advisory", res["contract_markdown"])
        self.assertIn("PRE-BATCH MECHANICAL CONTRACT", res["contract_markdown"])
        self.assertNotIn("`", res["contract_markdown"])

    def test_inspect_batch_ceiling_and_advisories(self) -> None:
        """Surface near-750L delegate warnings and >=680L per-method danger banners."""
        near_rel = "tasks/lib/python/mxy/tasks/TightClass.py"
        near_abs = self.root / near_rel
        near_abs.parent.mkdir(parents=True, exist_ok=True)
        near_abs.write_text(
            "class TightClass:\n    @property\n"
            "    def status(self) -> str:\n        return 'ok'\n"
            "    def _helper(self) -> int:\n        return 1\n"
            "    def run(self) -> int:\n        return self._helper()\n"
            + ("# near-ceiling filler line\n" * 710), encoding="utf-8"
        )
        batch_res = self.inspector.inspect_batch([near_rel], batch_id="B4", gear="MED")
        f0, md = batch_res["files"][0], batch_res["contract_markdown"]
        self.assertEqual(batch_res["near_ceiling_files"], [near_rel])
        self.assertTrue(f0["near_ceiling"] and "TightClass.run (2L)" in str(f0["oo_danger_banner"]))
        self.assertIn("NEAR_750L_CEILING_DELEGATE_ONLY", md)
        self.assertIn("[OO-DANGER-ZONE: tasks/lib/python/mxy/tasks/TightClass.py", md)
        self.assertIn("1 private _method, 1 @property exempt", md)
        self.assertNotIn(chr(96), md)

    def test_inspect_file_580l_collab_warn(self) -> None:
        """Emits >=580L collaborator warnings while suppressing <680L danger banners."""
        collab_rel = "tasks/lib/python/mxy/tasks/GrowingService.py"
        collab_abs = self.root / collab_rel
        collab_abs.parent.mkdir(parents=True, exist_ok=True)
        collab_abs.write_text(
            "class GrowingService:\n    def execute_step(self) -> int:\n        return 7\n"
            + ("# filler line for 585L collaborator extraction threshold\n" * 585), encoding="utf-8"
        )
        f_info = self.inspector.inspect_file(collab_rel)
        self.assertTrue(f_info["collaborator_warning"] and not f_info["near_ceiling"])
        self.assertIsNone(f_info["oo_danger_banner"])
        self.assertIn(BridgeBatchPreflightInspector.COLLABORATOR_EXTRACTION_WARNING, f_info["advisories"])
        batch_res = self.inspector.inspect_batch([collab_rel], batch_id="B5", gear="MED")
        self.assertEqual(batch_res["collaborator_warning_files"], [collab_rel])
        self.assertEqual(batch_res["near_ceiling_files"], [])
        self.assertTrue(any("EXTRACT_COLLABORATOR_AT_580L" in adv and ">= 580L" in adv for adv in batch_res["advisories"]))
        self.assertIn("[EXTRACT_COLLABORATOR_AT_580L]", batch_res["contract_markdown"])
        self.assertIn("- Advisory: EXTRACT_COLLABORATOR_AT_580L:", batch_res["contract_markdown"])
        self.assertNotIn("[OO-DANGER-ZONE:", batch_res["contract_markdown"])
        self.assertNotIn(chr(96), batch_res["contract_markdown"])

    def test_inspect_batch_symbol_caller_grep(self) -> None:
        """Finds symbol-level reverse-caller Test* files beyond depth-2 static imports."""
        pkg = self.root / "tasks" / "lib" / "python" / "mxy" / "tasks"
        t_pkg = self.root / "tasks" / "tests" / "python" / "mxy" / "tasks"
        pkg.mkdir(parents=True, exist_ok=True)
        t_pkg.mkdir(parents=True, exist_ok=True)

        (pkg / "QuantumLedger.py").write_text(
            "class QuantumLedger:\n" "    def reconcile_quantum_pins(self, turn: int) -> bool:\n"
            "        return turn >= 1\n", encoding="utf-8"
        )
        (t_pkg / "TestQuantumLedger.py").write_text(
            "import unittest\nfrom mxy.tasks.QuantumLedger import QuantumLedger\n"
            "class TestQuantumLedger(unittest.TestCase):\n    pass\n", encoding="utf-8"
        )
        (t_pkg / "TestDuckTypedCoordinator.py").write_text(
            "import unittest\n" "class TestDuckTypedCoordinator(unittest.TestCase):\n"
            "    def test_delegated_pin_check(self) -> None:\n"
            "        ok = stub_controller.ledger.reconcile_quantum_pins(3)\n"
            "        self.assertTrue(ok)\n", encoding="utf-8"
        )
        (t_pkg / "TestStaticCallSite.py").write_text(
            "import unittest\n" "class TestStaticCallSite(unittest.TestCase):\n"
            "    def test_qualified_ref(self) -> None:\n"
            "        fn = QuantumLedger.reconcile_quantum_pins\n"
            "        self.assertIsNotNone(fn)\n", encoding="utf-8"
        )
        (t_pkg / "TestSilentOther.py").write_text(
            "import unittest\nclass TestSilentOther(unittest.TestCase):\n    pass\n",
            encoding="utf-8",
        )

        res = self.inspector.inspect_batch(
            ["tasks/lib/python/mxy/tasks/QuantumLedger.py"], batch_id="B5", gear="MED",
            target_projects=["tasks"]
        )
        duck_rel = "tasks/tests/python/mxy/tasks/TestDuckTypedCoordinator.py"
        qual_rel = "tasks/tests/python/mxy/tasks/TestStaticCallSite.py"
        other_rel = "tasks/tests/python/mxy/tasks/TestSilentOther.py"
        self.assertIn(duck_rel, res["symbol_caller_tests"])
        self.assertIn(qual_rel, res["symbol_caller_tests"])
        self.assertNotIn(other_rel, res["impacted_tests"])
        self.assertIn(duck_rel, res["reverse_caller_tests"])
        self.assertIn(duck_rel, res["impacted_tests"])
        self.assertTrue(any("reconcile_quantum_pins" in s for s in res["reverse_caller_snippets"]))
        self.assertNotIn("`", res["contract_markdown"])

    def test_execute_request_validation_and_oo(self) -> None:
        c_bad, r_bad = BridgeBatchPreflightInspector.execute_request(
            self.paths, {"files": ["../escape.py"]}
        )
        self.assertEqual(c_bad, 400)
        self.assertFalse(r_bad["ok"])

        c_type, _ = BridgeBatchPreflightInspector.execute_request(
            self.paths, {"files": "not-a-list"}
        )
        self.assertEqual(c_type, 400)

        c_ok, r_ok = BridgeBatchPreflightInspector.execute_request(
            self.paths,
            {"expected_files": ["tasks/lib/python/mxy/tasks/NewMod.py"], "batch_id": "B1", "gear": "MED"},
        )
        self.assertEqual(c_ok, 200)
        self.assertTrue(r_ok["ok"])
        self.assertEqual(r_ok["files"][0]["mode"], "FILE")

        verifier = OoGranularityVerifier(PROJECT_ROOT.parent)
        for mod_name in ("BridgeBatchPreflightInspector.py", "PreflightContractFormatter.py"):
            live_mod = PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / mod_name
            self.assertEqual(verifier.verify_file(live_mod), [])

    def test_inspect_file_symbols_and_imports(self) -> None:
        """Verify >=12 KB AST symbols, top-level imports, duplicate attrs, and 0-symbol IIFE JS."""
        py_pad = "# filler comment for 12 KB threshold\n" * 340
        py_rel = "tasks/lib/python/mxy/tasks/BigSymbolTarget.py"
        py_abs = self.root / py_rel
        py_abs.parent.mkdir(parents=True, exist_ok=True)
        py_abs.write_text(
            "import json\nimport sys\nfrom pathlib import Path\n" "sys.path.insert(0, '/tmp')\n"
            "from mxy.tasks.WorkspacePaths import WorkspacePaths as WsPaths\n\n" + py_pad
            + "class BigSymbolTarget:\n" + "    DUP_CONST = 1\n" + "    DUP_CONST = 2\n"
            + "    CLEAN_CONST = 3\n" + "    def compute_value(self) -> int:\n"
            + "        return len(json.dumps({'p': str(Path('.'))})) + int(bool(WsPaths))\n",
            encoding="utf-8"
        )

        p_info = self.inspector.inspect_file(py_rel)
        self.assertTrue(p_info["mandatory_patch"])
        self.assertIn("BigSymbolTarget", p_info["patchable_symbols"])
        self.assertIn("BigSymbolTarget.CLEAN_CONST", p_info["patchable_symbols"])
        self.assertIn("BigSymbolTarget.compute_value", p_info["patchable_symbols"])
        self.assertNotIn("BigSymbolTarget.DUP_CONST", p_info["patchable_symbols"])
        self.assertEqual(p_info["duplicate_attributes"], ["BigSymbolTarget.DUP_CONST"])
        for imp_nm in ("json", "sys", "Path", "WsPaths"):
            self.assertIn(imp_nm, p_info["imported_symbols"])

        js_pad = "// filler comment for 12 KB threshold\n" * 340
        es6_rel = "chatx/lib/javascript/mxy/chatx/BigModuleTarget.js"
        es6_abs = self.root / es6_rel
        es6_abs.parent.mkdir(parents=True, exist_ok=True)
        es6_abs.write_text(
            "import {\n  AlphaHelper,\n  BetaUtil as BetaAlias,\n} from './AlphaHelper.js';\n"
            + js_pad
            + "export class BigModuleTarget {\n  runStep() { return Boolean(AlphaHelper || BetaAlias); }\n}\n",
            encoding="utf-8",
        )
        e_info = self.inspector.inspect_file(es6_rel)
        self.assertTrue(e_info["mandatory_patch"])
        self.assertFalse(e_info["iife_zero_symbols"])
        self.assertIn("BigModuleTarget.runStep", e_info["patchable_symbols"])
        self.assertEqual(e_info["imported_symbols"], ["AlphaHelper", "BetaAlias"])

        iife_rel = "chatx/ext/legacy_iife_bundle.js"
        iife_abs = self.root / iife_rel
        iife_abs.parent.mkdir(parents=True, exist_ok=True)
        iife_abs.write_text(
            js_pad + "(function () {\n  function localOnly() { return 7; }\n  localOnly();\n})();\n",
            encoding="utf-8",
        )
        i_info = self.inspector.inspect_file(iife_rel)
        self.assertTrue(i_info["iife_zero_symbols"])
        self.assertFalse(i_info["mandatory_patch"])
        self.assertEqual(i_info["mode"], "FILE")
        self.assertEqual(i_info["patchable_symbols"], [])

        batch_out = self.inspector.inspect_batch([py_rel, es6_rel, iife_rel], batch_id="B1", gear="MED")
        md = batch_out["contract_markdown"]
        self.assertIn("FILE or synthetic __imports__ PATCH (0-symbol IIFE JS)", md)
        self.assertIn("DUPLICATE_CLASS_ATTRIBUTE", md)
        self.assertIn("imports: json, sys, Path, WsPaths", md)
        self.assertIn("patch symbols:", md)
        self.assertNotIn("`", md)

    def test_inspect_batch_caller_snippets_cap(self) -> None:
        """Verify reverse-caller test call and assertion snippets cap at 8 backtick-free lines."""
        pkg = self.root / "tasks" / "lib" / "python" / "mxy" / "tasks"
        t_pkg = self.root / "tasks" / "tests" / "python" / "mxy" / "tasks"
        pkg.mkdir(parents=True, exist_ok=True)
        t_pkg.mkdir(parents=True, exist_ok=True)

        (pkg / "SharedCalc.py").write_text(
            "class SharedCalc:\n    def add_pair(self, a: int, b: int) -> int:\n        return a + b\n",
            encoding="utf-8",
        )
        (t_pkg / "TestSharedCalc.py").write_text(
            "import unittest\nfrom mxy.tasks.SharedCalc import SharedCalc\n"
            "class TestSharedCalc(unittest.TestCase):\n" "    def test_add_pair(self) -> None:\n"
            "        self.assertEqual(SharedCalc().add_pair(1, 2), 3)\n", encoding="utf-8"
        )
        for idx in range(5):
            (t_pkg / f"TestCallerSuite{idx}.py").write_text(
                "import unittest\nfrom mxy.tasks.SharedCalc import SharedCalc\n"
                f"class TestCallerSuite{idx}(unittest.TestCase):\n"
                "    def test_flow_calls(self) -> None:\n"
                f"        got = SharedCalc().add_pair({idx}, 10)  # `tick`\n"
                f"        self.assertEqual(got, {idx + 10})\n"
                f"        self.assertEqual(SharedCalc().add_pair({idx}, 20), {idx + 20})\n",
                encoding="utf-8",
            )

        res = self.inspector.inspect_batch(
            ["tasks/lib/python/mxy/tasks/SharedCalc.py"], batch_id="B2", gear="MED"
        )
        snippets = res["reverse_caller_snippets"]
        self.assertEqual(len(snippets), 8)
        self.assertTrue(any("SharedCalc().add_pair" in s for s in snippets))
        self.assertTrue(any("self.assertEqual" in s for s in snippets))
        for snip in snippets:
            self.assertNotIn("\n", snip)
            self.assertNotIn("`", snip)
        self.assertEqual(res["contract_markdown"].count("- Caller Snippet: "), 8)
        self.assertNotIn("`", res["contract_markdown"])

    def test_inspect_file_iife_and_section_symbols(self) -> None:
        """Verify >=12 KB classic-IIFE const, Namespace.prop, and @section report PATCH mode."""
        js_pad = "// filler comment for 12 KB threshold\n" * 340
        iife_rel = "chatx/ext/classic_iife_patchable.js"
        iife_abs = self.root / iife_rel
        iife_abs.parent.mkdir(parents=True, exist_ok=True)
        iife_abs.write_text(
            js_pad + "(function (root) {\n" + "  // @section Config\n" + "  const MAX_ITEMS = 64;\n"
            + "  // @section Public Api\n" + "  root.HCIP = root.HCIP || {};\n"
            + "  HCIP.runCalc = function (n) { return n * MAX_ITEMS; };\n" + "})(globalThis);\n",
            encoding="utf-8"
        )
        info = self.inspector.inspect_file(iife_rel)
        self.assertFalse(info["iife_zero_symbols"])
        self.assertTrue(info["mandatory_patch"])
        self.assertEqual(info["mode"], "PATCH")
        for sym in ("MAX_ITEMS", "root.HCIP", "HCIP.runCalc", "@section Config", "@section Public Api"):
            self.assertIn(sym, info["patchable_symbols"])

        batch = self.inspector.inspect_batch([iife_rel], batch_id="B2", gear="MED")
        self.assertIn("PATCH mandatory (>= 12 KB)", batch["contract_markdown"])
        self.assertIn("HCIP.runCalc", batch["contract_markdown"])
        self.assertNotIn("`", batch["contract_markdown"])

    def test_inspect_batch_prunes_stale_partials(self) -> None:
        """Verify /batch-preflight prunes stale .part.json files from prior sprints/batches."""
        import contextlib
        import io
        from mxy.tasks.AtomicFileStager import AtomicFileStager

        target_rel = "tasks/lib/python/mxy/tasks/PartialTarget.py"
        target_abs = self.root / target_rel
        target_abs.parent.mkdir(parents=True, exist_ok=True)
        stager_b1 = AtomicFileStager(
            self.paths, scope_id="gemx:55", sprint_id="P2.6", batch_id="B1"
        )
        with contextlib.redirect_stdout(io.StringIO()):
            stager_b1.stage_or_assemble_parts(
                [(target_rel, target_abs, 1, 2, "class PartialTarget:\n")], "b1-t1"
            )
        self.assertEqual(len(stager_b1.inspect_pending_parts(None)), 1)

        code, res = BridgeBatchPreflightInspector.execute_request(
            self.paths, { "files": [target_rel], "sprint_id": "P2.6", "batch_id": "B2",
            "session_id": "gemx:55", "gear": "MED", }
        )
        self.assertEqual(code, 200)
        self.assertTrue(res["ok"])
        self.assertEqual(stager_b1.inspect_pending_parts(None), [])

    def test_inspect_batch_global_verifiers(self) -> None:
        """Verify global prompt, AGENTS.md hygiene, gitignore, vendor, & style verifiers surface."""
        (self.root / "AGENTS.md").write_text("# Root Directives\n", encoding="utf-8")
        prompt_p = self.root / "config" / "prompts" / "sprint_plan.md"
        prompt_p.parent.mkdir(parents=True, exist_ok=True)
        prompt_p.write_text("# Plan\n", encoding="utf-8")

        res = self.inspector.inspect_batch(
            [
                "AGENTS.md", "config/prompts/sprint_plan.md", "tasks/.gitignore",
                "core/data/vendor_targets.json", "chatx/lib/javascript/mxy/chatx/SampleView.js",
            ],
            batch_id="B5", gear="MED",
        )
        self.assertTrue(res["ok"])
        joined_gv = " | ".join(res["global_verifiers"])
        for token in (
            "ProjectPromptRegistry.validate_agents_hygiene",
            "validate_sprint_prompt_templates",
            "CodeValidator.check_markdown_bold_lead_ins",
            "OoGranularityVerifier & TestMethodAnchorVerifier",
            "chatx/bin/check_chatx.js",
            "GitignoreHygieneVerifier",
            "VendorSyncEngine",
        ):
            self.assertIn(token, joined_gv)

        self.assertIn("Global Prompt & Style Verifiers:", "\n".join(res["advisories"]))
        self.assertIn("Global Prompt & Style Verifiers:", res["contract_markdown"])
        self.assertNotIn("`", res["contract_markdown"])
        empty_res = self.inspector.inspect_batch([])
        self.assertEqual(empty_res["global_verifiers"], [])
        self.assertEqual(empty_res["advisories"], [])

    def test_inspect_batch_stream_drop_advisory(self) -> None:
        """Verify >=2 consecutive stream drops emit zero-backtick <=15 KB split advisory."""
        target_rel = "tasks/lib/python/mxy/tasks/DropTarget.py"
        target_abs = self.root / target_rel
        target_abs.parent.mkdir(parents=True, exist_ok=True)
        target_abs.write_text("class DropTarget:\n    def run(self) -> int:\n        return 1\n", encoding="utf-8")

        single = self.inspector.inspect_batch(
            [target_rel], batch_id="B7", gear="MED",
            chat_scope="/u/1/app/chat_sg", consecutive_stream_drops=1,
        )
        self.assertEqual(single["consecutive_stream_drops"], 1)
        self.assertIsNone(single["stream_drop_advisory"])
        md_single = single["contract_markdown"]
        self.assertTrue(
            "CONSECUTIVE_STREAM_DROP_MICRO_BATCH_SPLIT" not in md_single,
            f"Unexpected split advisory in {len(md_single)}B (head={md_single[:120]!r})",
        )

        multi = self.inspector.inspect_batch(
            [target_rel], batch_id="B7", gear="MED",
            chat_scope="/u/1/app/chat_sg", consecutive_stream_drops=2,
        )
        self.assertEqual(multi["consecutive_stream_drops"], 2)
        adv = multi["stream_drop_advisory"]
        self.assertIsNotNone(adv)
        self.assertEqual((adv["max_output_kb"], adv["max_output_bytes"]), (15, 15360))
        self.assertEqual((adv["chat_scope"], adv["recommended_op"]), ("/u/1/app/chat_sg", "split_current"))
        md_multi = multi["contract_markdown"]
        for needle in ("<= 15 KB", "ERROR_STREAM", "split_current", "/u/1/app/chat_sg"):
            self.assertTrue(needle in md_multi, f"Missing {needle!r} in {len(md_multi)}B (head={md_multi[:120]!r})")
        self.assertTrue("`" not in md_multi, f"Unexpected backtick in {len(md_multi)}B (head={md_multi[:120]!r})")

        direct_md = BridgeBatchPreflightInspector.format_contract_markdown({
            "files": [], "batch_id": "B8", "chat_scope": "/u/0/app/direct",
            "consecutive_stream_drops": 3,
        })
        self.assertTrue(
            "<= 15 KB" in direct_md and "`" not in direct_md,
            f"Missing <= 15 KB or backtick present in {len(direct_md)}B (head={direct_md[:120]!r})",
        )

    def test_execute_request_stream_drops(self) -> None:
        """Verify POST /batch-preflight accepts consecutive stream drops and rejects bad types."""
        c_snake, r_snake = BridgeBatchPreflightInspector.execute_request(
            self.paths, { "files": ["tasks/lib/python/mxy/tasks/NewDropMod.py"], "batch_id": "B7",
            "chat_scope": "/u/2/app/c9", "consecutive_stream_drops": 2, }
        )
        self.assertEqual(c_snake, 200)
        self.assertEqual(r_snake["consecutive_stream_drops"], 2)
        self.assertEqual(r_snake["stream_drop_advisory"]["max_output_kb"], 15)

        c_camel, r_camel = BridgeBatchPreflightInspector.execute_request(
            self.paths, { "expected_files": ["tasks/lib/python/mxy/tasks/NewDropMod.py"],
            "batchId": "B7b", "chatScope": "/u/2/app/c9", "consecutiveStreamDrops": 3, }
        )
        self.assertEqual(c_camel, 200)
        self.assertEqual(r_camel["consecutive_stream_drops"], 3)
        md_camel = r_camel["contract_markdown"]
        self.assertTrue(
            "3 consecutive ERROR_STREAM cutoffs" in md_camel and "`" not in md_camel,
            f"Missing 3-drop advisory in {len(md_camel)}B (head={md_camel[:120]!r})",
        )

        c_bool, _ = BridgeBatchPreflightInspector.execute_request(
            self.paths, {"files": [], "consecutive_stream_drops": True}
        )
        self.assertEqual(c_bool, 400)

        c_bad, _ = BridgeBatchPreflightInspector.execute_request(
            self.paths, {"files": [], "consecutive_stream_drops": "bad-count"}
        )
        self.assertEqual(c_bad, 400)

    def test_inspect_batch_entropy_and_k_leaf_plan(self) -> None:
        """Exposes [OO-HEADROOM] tags, 80-90% entropy profile, & 1-shot K-leaf split plan."""
        pkg = self.root / "tasks" / "lib" / "python" / "mxy" / "tasks"
        pkg.mkdir(parents=True, exist_ok=True)
        frozen_rel = "tasks/lib/python/mxy/tasks/FrozenSvc.py"
        (self.root / frozen_rel).write_text(
            "class FrozenSvc:\n    def run(self) -> int:\n        return 1\n"
            + ("# monolith line\n" * 752), encoding="utf-8"
        )
        f_info = self.inspector.inspect_file(frozen_rel)
        self.assertEqual(
            f_info["oo_headroom"], "[OO-HEADROOM: 755 / 750L (+0 max net lines -- FROZEN MONOLITH)]"
        )

        oversized = [
            frozen_rel,
            "tasks/lib/python/mxy/tasks/NewOne.py",
            "tasks/tests/python/mxy/tasks/TestNewOne.py",
            "tasks/lib/python/mxy/tasks/NewTwo.py",
            "tasks/tests/python/mxy/tasks/TestNewTwo.py",
            "tasks/lib/python/mxy/tasks/NewThree.py",
            "tasks/tests/python/mxy/tasks/TestNewThree.py",
        ]
        res = self.inspector.inspect_batch(oversized, batch_id="B2", gear="MED")
        self.assertEqual(res["entropy_profile"]["entropy_tier"], "complex_file")
        self.assertEqual(res["entropy_profile"]["turn_capacity_target"], "80-90%")
        self.assertTrue(res["k_leaf_split_plan"]["needs_split"])
        self.assertGreaterEqual(res["k_leaf_split_plan"]["leaf_count"], 2)
        md = res["contract_markdown"]
        for needle in (
            "[OO-HEADROOM: 755 / 750L (+0 max net lines -- FROZEN MONOLITH)]",
            "- **Entropy Batch Target:** (complex_file, 80-90% capacity)",
            "K_LEAF_SINGLE_SHOT_SPLIT_ADVISORY",
            "ONE split_current shot",
        ):
            self.assertTrue(needle in md, f"Missing {needle!r} in {len(md)}B (head={md[:120]!r})")
        self.assertTrue("`" not in md)

    def test_inspect_batch_local_caps_and_shadow(self) -> None:
        """Report stricter local caps, <=6 caller assertions, & shadowing imports."""
        import json as _json
        from mxy.tasks.ProjectLocalCapResolver import ProjectLocalCapResolver

        ProjectLocalCapResolver.clearCache()
        for proj in ("mail", "qs"):
            for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                (self.root / proj / sub).mkdir(parents=True, exist_ok=True)
        (self.root / "mail" / "project.json").write_text(_json.dumps({"name": "rfq", "oo": {"max_file_lines": 650}}), encoding="utf-8")
        qs_audit = self.root / "qs" / "tests" / "python" / "mxy" / "qs" / "PackageAudit.py"
        qs_audit.parent.mkdir(parents=True, exist_ok=True)
        qs_audit.write_text("class PackageAudit:\n    MAX_CLASS_LINES = 645\n    MAX_FILE_LINES = 650\n    MAX_METHOD_LINES = 65\n", encoding="utf-8")
        rfq_rel = "mail/lib/python/mxy/mail/PartyInspector.py"
        (self.root / rfq_rel).parent.mkdir(parents=True, exist_ok=True)
        (self.root / rfq_rel).write_text("import mxy.core.workspace.AtomicFileWriter as afw_mod\n\nclass PartyInspector:\n    def inspectParty(self) -> int:\n        return int(bool(afw_mod))\n" + ("# line\n" * 610), encoding="utf-8")
        qs_rel = "qs/lib/python/mxy/qs/TurnModel.py"
        (self.root / qs_rel).parent.mkdir(parents=True, exist_ok=True)
        (self.root / qs_rel).write_text("class TurnModel:\n    def parseTurn(self) -> int:\n        return 7\n", encoding="utf-8")
        for idx in range(4):
            t_abs = self.root / f"qs/tests/python/mxy/qs/TestCallerTurn{idx}.py"
            t_abs.parent.mkdir(parents=True, exist_ok=True)
            t_abs.write_text(f"import unittest\nfrom mxy.qs.TurnModel import TurnModel\nclass TestCallerTurn{idx}(unittest.TestCase):\n    def test_parse(self) -> None:\n        self.assertEqual(TurnModel().parseTurn(), 7)\n        self.assertGreater(TurnModel().parseTurn(), 0)\n", encoding="utf-8")

        res = self.inspector.inspect_batch([rfq_rel, qs_rel], batch_id="B3", gear="MED")
        rfq_info, qs_info, md = res["files"][0], res["files"][1], res["contract_markdown"]
        self.assertEqual((rfq_info["line_ceiling"], rfq_info["near_ceiling"], len(rfq_info["shadowing_imports"])), (650, True, 1))
        self.assertEqual((qs_info["line_ceiling"], qs_info["file_line_ceiling"], qs_info["method_line_ceiling"]), (645, 650, 65))
        self.assertEqual(qs_info["oo_headroom"], f"[OO-HEADROOM: {qs_info['lines']} / 645L (+{645 - qs_info['lines']} max net lines)]")
        self.assertEqual(len(res["reverse_caller_assertions"]), 6)
        for needle in ("/ 650L (", "max 645L class / 650L file (method <=65L)", "PACKAGE_EXPORTS_ALIAS_SHADOWING", "self.assertEqual(TurnModel().parseTurn(), 7)"):
            self.assertTrue(needle in md, f"Missing {needle!r} in {len(md)}B (head={md[:120]!r})")
        self.assertTrue("`" not in md)

    def test_inspect_batch_subpkg(self) -> None:
        """Surface subpackage file-count limits and 85L JS stage bounds in preflight."""
        import json

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            for proj in ("core", "tasks", "qs"):
                for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                    (root / proj / sub).mkdir(parents=True, exist_ok=True)
            (root / "qs" / "project.json").write_text(
                json.dumps({"name": "qs", "oo": {"max_subpackage_files": 2}}),
                encoding="utf-8",
            )
            sub_dir = root / "qs" / "lib" / "python" / "mxy" / "qs" / "takeout"
            sub_dir.mkdir(parents=True, exist_ok=True)
            (sub_dir / "A.py").write_text("class A:\n    pass\n", encoding="utf-8")
            (sub_dir / "B.py").write_text("class B:\n    pass\n", encoding="utf-8")
            js_audit = root / "core" / "tests" / "javascript" / "mxy" / "core" / "TestStageAudit.js"
            js_audit.parent.mkdir(parents=True, exist_ok=True)
            js_audit.write_text("const MAX_INSTALL_STAGE_LINES = 85;\n", encoding="utf-8")
            js_src = root / "core" / "lib" / "javascript" / "mxy" / "core" / "chromex" / "Stage.js"
            js_src.parent.mkdir(parents=True, exist_ok=True)
            js_src.write_text("export class Stage {\n  run() { return 1; }\n}\n", encoding="utf-8")

            res = BridgeBatchPreflightInspector(WorkspacePaths(projects_root=root)).inspect_batch([
                "qs/lib/python/mxy/qs/takeout/C.py",
                "core/lib/javascript/mxy/core/chromex/Stage.js",
            ])
            self.assertEqual(len(res["subpackage_counts"]), 1)
            self.assertTrue(res["subpackage_counts"][0]["over_cap"])
            by_rel = {f["rel_path"]: f for f in res["files"]}
            self.assertEqual(by_rel["qs/lib/python/mxy/qs/takeout/C.py"]["subpackage_file_cap"], 2)
            self.assertEqual(by_rel["qs/lib/python/mxy/qs/takeout/C.py"]["subpackage_file_count"], 3)
            self.assertEqual(by_rel["core/lib/javascript/mxy/core/chromex/Stage.js"]["serialized_fn_line_cap"], 85)
            md = res["contract_markdown"]
            self.assertTrue("SUBPACKAGE_FILE_CAP_EXCEEDED" in md, md[:180])
            self.assertTrue("subpkg 3/2" in md, md[:180])
            self.assertTrue("stage <=85L" in md, md[:180])
            self.assertFalse("`" in md)

    def test_inspect_batch_prior_ast_deltas(self) -> None:
        """Append zero-backtick Prior-Batch Signature Deltas from ledger and request."""
        from mxy.tasks.GitThreeWayMerger import GitThreeWayMerger
        from mxy.tasks.SprintStateLedger import SprintStateLedger

        b1_rel = "tasks/lib/python/mxy/tasks/PriorEngine.py"
        b1_abs = self.root / b1_rel
        b1_abs.parent.mkdir(parents=True, exist_ok=True)
        base_txt = "class PriorEngine:\n    def run(self, mode: str) -> bool: return True\n"
        b1_abs.write_text(base_txt, encoding="utf-8")
        GitThreeWayMerger(self.paths).cache_base_text(b1_rel, base_txt, source_route="/pack")

        store = SprintStateLedger(self.paths)
        store.register_or_update_sprint({
            "sprint_id": "PRE-DELTA", "title": "Preflight AST Deltas", "target_projects": ["tasks", "chatx"],
            "batches": [
                {"id": "b1", "title": "Engine", "gear": "MED", "expected_files": [b1_rel], "run_tests": True, "prompt": "B1"},
                {"id": "b2", "title": "Caller", "gear": "MED", "expected_files": ["tasks/lib/python/mxy/tasks/NextCaller.py"], "run_tests": True, "prompt": "B2"},
            ],
        })
        store.capture_batch_baseline("PRE-DELTA", batch_index=0)
        b1_abs.write_text(
            "class PriorEngine:\n"
            "    def run(self, mode: str, allowSwitch: bool = True) -> bool: return allowSwitch\n"
            "    def parseHeader(self, raw: str = '') -> str: return raw\n", encoding="utf-8"
        )
        store.record_batch_test_result("PRE-DELTA", passed=True, batch_selector="b1")
        extra_js = "chatx/lib/javascript/mxy/chatx/PriorUtil.js"
        (self.root / extra_js).parent.mkdir(parents=True, exist_ok=True)
        (self.root / extra_js).write_text("export class PriorUtil {\n  static syncState(hidden = false) { return hidden; }\n}\n", encoding="utf-8")

        code, res = BridgeBatchPreflightInspector.execute_request(self.paths, {
            "files": ["tasks/lib/python/mxy/tasks/NextCaller.py"],
            "sprint_id": "PRE-DELTA", "batch_id": "b2", "priorBatchFiles": [extra_js],
        })
        self.assertEqual(code, 200)
        self.assertEqual(res["prior_batch_files"], [b1_rel, extra_js])
        md = res["contract_markdown"]
        for needle in ("### Prior-Batch Signature Deltas", "[b1] tasks/lib/python/mxy/tasks/PriorEngine.py (DELTA):", "+ PriorEngine.parseHeader(raw='')", "~ PriorEngine.run(mode, allowSwitch=True)", "[prior] chatx/lib/javascript/mxy/chatx/PriorUtil.js (UPDATED):"):
            self.assertTrue(needle in md, f"Missing {needle!r} in {len(md)}B (head={md[:120]!r})")
        self.assertTrue("`" not in md)
        self.assertEqual(BridgeBatchPreflightInspector.execute_request(self.paths, {"files": [], "prior_batch_files": "bad"})[0], 400)

    def test_format_contract_markdown_prompt_tpl(self) -> None:
        """Verify Pre-Batch Mechanical Contract loads from sprint_prebatch_contract.md."""
        import os as _os
        import time as _time

        mod_rel = "tasks/lib/python/mxy/tasks/TplTarget.py"
        mod_abs = self.root / mod_rel
        mod_abs.parent.mkdir(parents=True, exist_ok=True)
        mod_abs.write_text("class TplTarget:\n    def run(self) -> int:\n        return 1\n", encoding="utf-8")
        t_rel = "tasks/tests/python/mxy/tasks/TestTplTarget.py"
        t_abs = self.root / t_rel
        t_abs.parent.mkdir(parents=True, exist_ok=True)
        t_abs.write_text("import unittest\nclass TestTplTarget(unittest.TestCase):\n    pass\n", encoding="utf-8")

        base_res = self.inspector.inspect_batch([mod_rel], batch_id="B1", gear="MED")
        base_md = base_res["contract_markdown"]
        for needle in (
            "### PRE-BATCH MECHANICAL CONTRACT (AUTO-VERIFIED BY HODO-SERVE)",
            "- **Entropy Batch Target:**",
            "- **Impacted Unit Tests:**",
        ):
            self.assertTrue(
                needle in base_md, f"Missing {needle!r} in {len(base_md)}B (head={base_md[:120]!r})"
            )
        self.assertTrue("`" not in base_md)

        snip_dir = self.paths.prompts_dir / "snippets"
        snip_dir.mkdir(parents=True, exist_ok=True)
        (snip_dir / "contract_note.md").write_text("Custom Snippet Guard", encoding="utf-8")
        tpl_path = self.paths.prompts_dir / "sprint_prebatch_contract.md"
        tpl_path.write_text(
            "# Wrapper\n\n" "## Pre-Batch Mechanical Contract\n\n"
            "### CUSTOM CONTRACT HEADER ({{SNIPPET:contract_note}})\n" "{{FILE_CONTRACT_BULLETS}}\n"
            "- **Target:** {{ENTROPY_TARGET_LINE}}\n" "- **Tests:** {{IMPACTED_TESTS_LINE}}\n"
            "{{ADVISORY_BULLETS}}\n\n" "## Stream-Drop Step-Down Advisory\n"
            "Ignored trailing section.\n", encoding="utf-8"
        )
        fut = _time.time() + 5.0
        _os.utime(tpl_path, (fut, fut))

        ov_res = self.inspector.inspect_batch([mod_rel], batch_id="B2", gear="MED")
        ov_md = ov_res["contract_markdown"]
        self.assertTrue(
            "### CUSTOM CONTRACT HEADER (Custom Snippet Guard)" in ov_md,
            f"Missing custom header in {len(ov_md)}B (head={ov_md[:120]!r})",
        )
        self.assertTrue(
            "Ignored trailing section" not in ov_md,
            f"Unexpected trailing section in {len(ov_md)}B (head={ov_md[:120]!r})",
        )
        self.assertTrue("`" not in ov_md)

    def test_inspect_batch_slices(self) -> None:
        """Emit monolith prompt-symbol slice specs and <=40 KB read-only prompt paths."""
        mono_rel = "tasks/lib/python/mxy/tasks/LargeTarget.py"
        ro_rel = "tasks/lib/python/mxy/tasks/SourceModule.py"
        kv_rel = "tasks/lib/python/mxy/tasks/InKvModule.py"
        mono_src = (
            "import os\n" + ("# pad line\n" * 750)
            + "class LargeTarget:\n    def sync_target(self) -> int:\n        return 1\n"
        )
        (self.root / mono_rel).parent.mkdir(parents=True, exist_ok=True)
        (self.root / mono_rel).write_text(mono_src, encoding="utf-8")
        (self.root / ro_rel).write_text("CONST_X = 9\n", encoding="utf-8")
        (self.root / kv_rel).write_text("CONST_Y = 8\n", encoding="utf-8")

        res = self.inspector.inspect_batch(
            [mono_rel], batch_id="B1", gear="HIGH", batch_title="Patch LargeTarget.sync_target",
            batch_prompt=f"Extract helper from {ro_rel}; ignore already-loaded {kv_rel}.",
            active_kv_files=[kv_rel]
        )
        self.assertEqual(
            res["monolith_slice_specs"],
            [f"{mono_rel}#__imports__", f"{mono_rel}#LargeTarget.sync_target"],
        )
        self.assertEqual(res["readonly_input_files"], [ro_rel])

    def test_execute_request_slices(self) -> None:
        """Forward prompt, title, and active_kv_files via POST /batch-preflight."""
        ro_rel = "tasks/lib/python/mxy/tasks/ExtraSpec.py"
        (self.root / ro_rel).parent.mkdir(parents=True, exist_ok=True)
        (self.root / ro_rel).write_text("SPEC = True\n", encoding="utf-8")
        code, res = BridgeBatchPreflightInspector.execute_request(
            self.paths, { "files": ["tasks/lib/python/mxy/tasks/NewOut.py"],
            "prompt": f"Copy schema from {ro_rel}.", "title": "New Out", "active_kv_files": [], }
        )
        self.assertEqual(code, 200)
        self.assertEqual(res["readonly_input_files"], [ro_rel])
        c_bad, _ = BridgeBatchPreflightInspector.execute_request(
            self.paths, {"files": [], "active_kv_files": "not-a-list"}
        )
        self.assertEqual(c_bad, 400)

    def test_inspect_batch_cards(self) -> None:
        """Emit collaborator AST cards, cycle warnings, and bounded warm latency."""
        from mxy import tasks
        tasks.CollaboratorAstCardBuilder.clear_cache()
        tasks.ReadCollaboratorTrailer.clear_cache()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            for proj in ("tasks", "core"):
                for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                    (root / proj / sub).mkdir(parents=True, exist_ok=True)
            pkg = root / "tasks" / "lib" / "python" / "mxy" / "tasks"
            pkg.mkdir(parents=True, exist_ok=True)
            (pkg / "__init__.py").write_text(
                "from mxy.core.workspace.PackageExports import PackageExports\n",
                encoding="utf-8",
            )
            (pkg / "PeerSvc.py").write_text(
                "class PeerSvc:\n"
                "    MAX_ITEMS = 8\n"
                "    def __init__(self, cfg):\n"
                "        self.cfg = cfg\n"
                "    @classmethod\n"
                "    def build(cls, root):\n"
                "        return cls(root)\n",
                encoding="utf-8",
            )
            (pkg / "TopImporter.py").write_text(
                "from .ActiveTarget import ActiveTarget\nclass TopImporter:\n    pass\n",
                encoding="utf-8",
            )
            (pkg / "ActiveTarget.py").write_text(
                "from .PeerSvc import PeerSvc\nclass ActiveTarget:\n    pass\n",
                encoding="utf-8",
            )
            paths = WorkspacePaths(projects_root=root)
            inspector = BridgeBatchPreflightInspector(paths)
            rel_t = "tasks/lib/python/mxy/tasks/ActiveTarget.py"
            _cold = inspector.inspect_batch([rel_t], batch_prompt="Check PeerSvc.")
            warm_runs = [
                inspector.inspect_batch([rel_t], batch_prompt="Check PeerSvc.")
                for _ in range(3)
            ]
            warm = min(warm_runs, key=lambda r: r["elapsed_ms"])
            self.assertEqual(len(warm["collaborator_cards"]), 1)
            card_ln = warm["collaborator_cards"][0]["card_line"]
            self.assertTrue("MAX_ITEMS=8" in card_ln and "@classmethod build(cls, root)" in card_ln)
            self.assertEqual(len(warm["import_cycle_warnings"]), 1)
            self.assertEqual(warm["import_cycle_warnings"][0]["sibling_file"], "tasks/lib/python/mxy/tasks/TopImporter.py")
            md = warm["contract_markdown"]
            self.assertFalse("`" in md)
            self.assertTrue("### Unhydrated Collaborator AST Cards" in md)
            self.assertTrue("### Intra-Package Import Cycle Warnings" in md)
            self.assertLess(warm["elapsed_ms"], 250.0)

    def test_inspect_batch_lockstep(self) -> None:
        """Surface TestGemxConfig & TestHodoBridgeHandler assertions on version edits."""
        from mxy import tasks
        tasks.PreflightReleaseAndSymbolGuard.clear_cache()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            for proj in ("tasks", "chatx", "core"):
                for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                    (root / proj / sub).mkdir(parents=True, exist_ok=True)
            (root / "tasks/docs/CHANGELOG.md").write_text("# todo Changelog\n", encoding="utf-8")
            (root / "chatx/manifest.json").write_text('{"version": "1.13.43"}\n', encoding="utf-8")
            g_test = root / "chatx/tests/javascript/mxy/chatx/TestGemxConfig.js"
            g_test.parent.mkdir(parents=True, exist_ok=True)
            g_test.write_text("assert.strictEqual(manifest.version, '1.13.43');\n", encoding="utf-8")
            b_test = root / "tasks/tests/python/mxy/tasks/TestHodoBridgeHandler.py"
            b_test.parent.mkdir(parents=True, exist_ok=True)
            b_test.write_text("self.assertEqual(HodoBridgeHandler.BRIDGE_VERSION, '1.13.43')\n", encoding="utf-8")
            paths = WorkspacePaths(projects_root=root)
            inspector = BridgeBatchPreflightInspector(paths)
            res = inspector.inspect_batch(["tasks/docs/CHANGELOG.md", "chatx/manifest.json"])
            adv = res["lockstep_semver_advisory"]
            self.assertIsNotNone(adv)
            assert adv is not None
            self.assertTrue("chatx/tests/javascript/mxy/chatx/TestGemxConfig.js" in adv["test_suites"])
            self.assertTrue("tasks/tests/python/mxy/tasks/TestHodoBridgeHandler.py" in adv["test_suites"])
            self.assertTrue("### Lockstep Semver Version Guard" in res["contract_markdown"])
            self.assertFalse("`" in res["contract_markdown"])

    def test_execute_request_retention(self) -> None:
        """Validate remaining_batches and emit cross-batch symbol retention warnings."""
        from mxy import tasks
        tasks.PreflightReleaseAndSymbolGuard.clear_cache()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            for proj in ("tasks", "core"):
                for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                    (root / proj / sub).mkdir(parents=True, exist_ok=True)
            paths = WorkspacePaths(projects_root=root)
            paths.ensure_dirs()
            mod_rel = "tasks/lib/python/mxy/tasks/SharedSvc.py"
            mod_p = root / mod_rel
            mod_p.parent.mkdir(parents=True, exist_ok=True)
            mod_p.write_text("class SharedSvc:\n    def compute_score(self):\n        return 1\n", encoding="utf-8")
            bad_code, bad_res = BridgeBatchPreflightInspector.execute_request(
                paths, {"files": [mod_rel], "remaining_batches": ["invalid"]}
            )
            self.assertEqual(bad_code, 400)
            self.assertFalse(bad_res["ok"])
            code_exp, res_exp = BridgeBatchPreflightInspector.execute_request(
                paths,
                {
                    "files": [mod_rel],
                    "remaining_batches": [{"id": "B5", "title": "Call compute_score", "prompt": "Use SharedSvc.compute_score."}],
                },
            )
            self.assertEqual(code_exp, 200)
            syms = {w["symbol"] for w in res_exp["cross_batch_symbol_warnings"]}
            self.assertTrue("SharedSvc" in syms and "compute_score" in syms)
            self.assertTrue("### Cross-Batch Symbol Deletion Guard" in res_exp["contract_markdown"])
            store = tasks.SprintStateLedger(paths)
            store.register_or_update_sprint(
                {
                    "sprint_id": "RET-S1",
                    "title": "Retention Ledger",
                    "target_projects": ["tasks"],
                    "batches": [
                        {"id": "B1", "title": "Edit SharedSvc", "gear": "MED", "expected_files": [mod_rel], "run_tests": True, "prompt": "Update SharedSvc."},
                        {"id": "B2", "title": "Wire compute_score", "gear": "MED", "expected_files": ["tasks/lib/python/mxy/tasks/Use.py"], "run_tests": True, "prompt": "Call compute_score."},
                    ],
                },
                chat_scope="/u/1/app/ret1",
            )
            code_led, res_led = BridgeBatchPreflightInspector.execute_request(
                paths, {"files": [mod_rel], "sprint_id": "RET-S1", "batch_id": "B1"}
            )
            self.assertEqual(code_led, 200)
            self.assertTrue(any(w["symbol"] == "compute_score" for w in res_led["cross_batch_symbol_warnings"]))
            self.assertGreaterEqual(res_led["elapsed_ms"], 0.0)
            self.assertLess(res_led["elapsed_ms"], 250.0)

    def test_inspect_batch_steer(self) -> None:
        """Drains .dynamic.md on /batch-preflight and injects banner at top of contract."""
        from mxy import tasks

        sq = tasks.SprintSteerQueue(self.paths)
        dyn_p = sq.dynamicPath("STR-B1")
        dyn_p.parent.mkdir(parents=True, exist_ok=True)
        dyn_p.write_text("Prioritize zero growth on monoliths.\n", encoding="utf-8")
        mod_rel = "tasks/lib/python/mxy/tasks/SteerTarget.py"
        (self.root / mod_rel).parent.mkdir(parents=True, exist_ok=True)
        (self.root / mod_rel).write_text("class SteerTarget:\n    pass\n", encoding="utf-8")

        code1, res1 = BridgeBatchPreflightInspector.execute_request(
            self.paths, {"files": [mod_rel], "sprint_id": "STR-B1", "batch_id": "B1"}
        )
        self.assertEqual(code1, 200)
        self.assertFalse(dyn_p.exists())
        self.assertTrue(res1["steering"]["drained_dynamic"])
        self.assertEqual(res1["steering"]["staged_count"], 1)
        md1 = res1["contract_markdown"]
        self.assertTrue(md1.startswith("### OPERATOR MID-SPRINT STEERING INTERJECTIONS"), md1[:120])
        self.assertLess(md1.index("OPERATOR MID-SPRINT STEERING INTERJECTIONS"), md1.index("PRE-BATCH MECHANICAL CONTRACT"))
        self.assertTrue("Prioritize zero growth on monoliths." in md1)
        self.assertFalse("`" in md1)

        code2, res2 = BridgeBatchPreflightInspector.execute_request(
            self.paths, {"files": [mod_rel], "sprint_id": "STR-B1", "batch_id": "B2"}
        )
        self.assertEqual(code2, 200)
        self.assertEqual(res2["steering"]["settled_count"], 1)
        self.assertEqual(res2["steering"]["staged_count"], 0)
        self.assertFalse("OPERATOR MID-SPRINT STEERING INTERJECTIONS" in res2["contract_markdown"])


if __name__ == "__main__":
    unittest.main()
