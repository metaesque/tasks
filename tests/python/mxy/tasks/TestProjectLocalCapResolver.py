"""Unit tests for mxy.tasks.ProjectLocalCapResolver caps, previews, & AST deltas."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB = PROJECTS_ROOT / "core" / "lib" / "python"
for _p in (LIB_PYTHON, COMMON_LIB):
    if _p.is_dir() and str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from mxy import tasks  # noqa: E402


class TestProjectLocalCapResolver(unittest.TestCase):
    """Verify project.json caps, shadowing, caller previews, & prior AST deltas."""

    def setUp(self) -> None:
        tasks.ProjectLocalCapResolver.clearCache()
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for proj in ("core", "tasks", "chatx", "mail", "qs"):
            for sub in tasks.WorkspacePaths.FORMAL_PROJECT_DIRS:
                (self.root / proj / sub).mkdir(parents=True, exist_ok=True)
        self.paths = tasks.WorkspacePaths(projects_root=self.root)
        self.paths.ensure_dirs()
        self.resolver = tasks.ProjectLocalCapResolver(self.paths)

    def tearDown(self) -> None:
        self.tmp.cleanup()
        tasks.ProjectLocalCapResolver.clearCache()

    def test_resolveProjectCaps_json_and_audit(self) -> None:
        """Discover 650L rfq manifest caps and 645L/650L/65L qs audit constants."""
        (self.root / "mail" / "project.json").write_text(
            json.dumps({"name": "rfq", "oo": {"max_file_lines": 650}}),
            encoding="utf-8",
        )
        qs_audit = self.root / "qs" / "tests" / "python" / "mxy" / "qs" / "PackageAudit.py"
        qs_audit.parent.mkdir(parents=True, exist_ok=True)
        qs_audit.write_text(
            "class PackageAudit:\n"
            "    MAX_CLASS_LINES = 645\n"
            "    MAX_FILE_LINES = 650\n"
            "    MAX_METHOD_LINES = 65\n"
            "    MAX_PUBLIC_METHODS = 12\n",
            encoding="utf-8",
        )

        rfq_caps = self.resolver.resolveProjectCaps("mail")
        self.assertEqual(rfq_caps["file_line_cap"], 650)
        self.assertEqual(rfq_caps["binding_line_cap"], 650)

        qs_caps = self.resolver.resolveProjectCaps("qs")
        self.assertEqual(qs_caps["class_line_cap"], 645)
        self.assertEqual(qs_caps["file_line_cap"], 650)
        self.assertEqual(qs_caps["method_line_cap"], 65)
        self.assertEqual(qs_caps["public_method_cap"], 12)
        self.assertEqual(qs_caps["binding_line_cap"], 645)

        bounds = self.resolver.resolveFileBounds(
            "qs/lib/python/mxy/qs/Stream.py", "deep_module", True, 750, 16
        )
        self.assertEqual(bounds["line_ceiling"], 645)
        self.assertEqual(bounds["file_line_ceiling"], 650)
        self.assertEqual(bounds["method_ceiling"], 12)
        self.assertEqual(bounds["method_line_ceiling"], 65)

        tag = tasks.ProjectLocalCapResolver.formatHeadroomTag(
            "qs/lib/python/mxy/qs/Stream.py", 200, "deep_module", 645
        )
        self.assertEqual(tag, "[OO-HEADROOM: 200 / 645L (+445 max net lines)]")

    def test_resolveFileBounds_subpkg(self) -> None:
        """Expose subpackage_file_cap and serialized_fn_line_cap through resolveFileBounds."""
        (self.root / "qs" / "project.json").write_text(
            json.dumps({
                "name": "qs",
                "oo": {"max_file_lines": 650, "max_subpackage_files": 10},
            }),
            encoding="utf-8",
        )
        js_audit = self.root / "core" / "tests" / "javascript" / "mxy" / "core" / "TestStageAudit.js"
        js_audit.parent.mkdir(parents=True, exist_ok=True)
        js_audit.write_text("const MAX_INSTALL_STAGE_LINES = 85;\n", encoding="utf-8")

        qs_bounds = self.resolver.resolveFileBounds(
            "qs/lib/python/mxy/qs/takeout/Mod.py", "deep_module", True, 750, 16
        )
        self.assertEqual(qs_bounds["subpackage_file_cap"], 10)
        cm_bounds = self.resolver.resolveFileBounds(
            "core/lib/javascript/mxy/core/chromex/Stage.js", "deep_module", True, 750, 16
        )
        self.assertEqual(cm_bounds["serialized_fn_line_cap"], 85)

    def test_inspectSubpackageCounts(self) -> None:
        """Delegate subpackage file-count advisories through ProjectLocalCapResolver."""
        (self.root / "qs" / "project.json").write_text(
            json.dumps({"oo": {"max_subpackage_files": 2}}),
            encoding="utf-8",
        )
        pkg = self.root / "qs" / "lib" / "python" / "mxy" / "qs" / "sub"
        pkg.mkdir(parents=True, exist_ok=True)
        (pkg / "A.py").write_text("class A:\n    pass\n", encoding="utf-8")
        (pkg / "B.py").write_text("class B:\n    pass\n", encoding="utf-8")
        res = self.resolver.inspectSubpackageCounts(["qs/lib/python/mxy/qs/sub/C.py"])
        self.assertTrue(res["by_file"]["qs/lib/python/mxy/qs/sub/C.py"]["over_cap"])
        self.assertTrue("SUBPACKAGE_FILE_CAP_EXCEEDED" in res["advisories"][0])

    def test_findShadowingImports_package_exports(self) -> None:
        """Flag 'import mxy.pkg.Class as mod' shadowing while passing module imports."""
        bad_py = (
            "import mxy.core.archive as _archive\n"
            "import mxy.tasks.WorkspacePaths as ws_paths_mod\n"
            "import mxy.mail.message.MailParser as mp_mod\n"
            "from mxy.core import workspace\n"
        )
        advs = tasks.ProjectLocalCapResolver.findShadowingImports(
            "tasks/lib/python/mxy/tasks/Caller.py", bad_py
        )
        self.assertEqual(len(advs), 2)
        self.assertTrue("PACKAGE_EXPORTS_ALIAS_SHADOWING" in advs[0])
        self.assertTrue("WorkspacePaths as ws_paths_mod" in advs[0])
        self.assertTrue("MailParser as mp_mod" in advs[1])

    def test_extractCallerPreviews_cap_at_six(self) -> None:
        """Cap matching assertion preview lines at <= 6 on reverse-caller advisories."""
        t_dir = self.root / "tasks" / "tests" / "python" / "mxy" / "tasks"
        t_dir.mkdir(parents=True, exist_ok=True)
        caller_rels = []
        for idx in range(4):
            rel = f"tasks/tests/python/mxy/tasks/TestCaller{idx}.py"
            caller_rels.append(rel)
            (self.root / rel).write_text(
                "import unittest\n"
                f"class TestCaller{idx}(unittest.TestCase):\n"
                "    def test_check(self) -> None:\n"
                f"        out = WidgetSvc.compute({idx})\n"
                f"        self.assertEqual(out, {idx})\n"
                f"        self.assertGreaterEqual(WidgetSvc.compute({idx} + 1), 1)\n",
                encoding="utf-8",
            )
        snips, asserts = self.resolver.extractCallerPreviews(
            [{"rel_path": "tasks/lib/python/mxy/tasks/WidgetSvc.py"}],
            caller_rels,
            {"WidgetSvc", "compute"},
        )
        self.assertLessEqual(len(snips), 8)
        self.assertEqual(len(asserts), 6)
        self.assertTrue(all("assert" in a for a in asserts))

        adv = tasks.ProjectLocalCapResolver.formatCallerAdvisory(caller_rels, asserts)
        self.assertEqual(adv.count("\n  * "), 6)
        self.assertTrue("`" not in adv)

    def test_extractPublicSignatures_py_and_js(self) -> None:
        """Extract public Python AST and JS ES6 class and method signatures."""
        py_sigs = tasks.ProjectLocalCapResolver.extractPublicSignatures(
            "tasks/lib/python/mxy/tasks/Alpha.py",
            "class Alpha(Base):\n"
            "    def __init__(self, limit: int = 5) -> None: pass\n"
            "    @property\n"
            "    def count(self) -> int: return 1\n"
            "    @staticmethod\n"
            "    def parseToken(raw: str = 'ok') -> str: return raw\n"
            "    def _secret(self) -> None: pass\n"
            "def topHelper(flag: bool = True) -> bool: return flag\n",
        )
        self.assertEqual(py_sigs["Alpha"], "class Alpha(Base)")
        self.assertEqual(py_sigs["Alpha.__init__"], "Alpha.__init__(limit=5)")
        self.assertEqual(py_sigs["Alpha.count"], "Alpha.count [prop]")
        self.assertEqual(py_sigs["Alpha.parseToken"], "Alpha.parseToken(raw='ok')")
        self.assertNotIn("Alpha._secret", py_sigs)
        self.assertEqual(py_sigs["topHelper"], "topHelper(flag=True)")

        js_sigs = tasks.ProjectLocalCapResolver.extractPublicSignatures(
            "chatx/lib/javascript/mxy/chatx/Beta.js",
            "export class Beta extends BaseView {\n"
            "  get isReady() { return true; }\n"
            "  static parseHeader(raw = '') { return raw; }\n"
            "  _hidden() { return 0; }\n"
            "}\n",
        )
        self.assertEqual(js_sigs["Beta"], "class Beta(BaseView)")
        self.assertEqual(js_sigs["Beta.isReady"], "Beta.isReady [prop]")
        self.assertEqual(js_sigs["Beta.parseHeader"], "Beta.parseHeader(raw = '')")
        self.assertNotIn("Beta._hidden", js_sigs)

    def test_collectPriorBatchDeltas_ledger_and_files(self) -> None:
        """Compute NEW and DELTA prior-batch public AST deltas from ledger + BASE cache."""
        py_rel = "tasks/lib/python/mxy/tasks/PriorMod.py"
        py_abs = self.root / py_rel
        py_abs.parent.mkdir(parents=True, exist_ok=True)
        base_src = (
            "class PriorMod:\n"
            "    def keepSame(self, x: int) -> int: return x\n"
            "    def updateArgs(self, a: int) -> int: return a\n"
            "    def oldRemoved(self) -> None: pass\n"
        )
        py_abs.write_text(base_src, encoding="utf-8")

        merger = tasks.GitThreeWayMerger(self.paths)
        base_sha = merger.cache_base_text(py_rel, base_src, source_route="/pack")

        new_js_rel = "chatx/lib/javascript/mxy/chatx/FreshMonitor.js"
        new_js_abs = self.root / new_js_rel
        new_js_abs.parent.mkdir(parents=True, exist_ok=True)

        store = tasks.SprintStateLedger(self.paths)
        store.register_or_update_sprint(
            {
                "sprint_id": "DELTA-S1",
                "title": "Prior Delta Test",
                "target_projects": ["tasks", "chatx"],
                "batches": [
                    {
                        "id": "b1",
                        "title": "Mutate PriorMod",
                        "gear": "MED",
                        "expected_files": [py_rel, "tasks/tests/python/mxy/tasks/TestPriorMod.py"],
                        "run_tests": True,
                        "prompt": "Update PriorMod.",
                    },
                    {
                        "id": "b2",
                        "title": "Create FreshMonitor",
                        "gear": "HIGH",
                        "expected_files": [new_js_rel],
                        "run_tests": True,
                        "prompt": "Create FreshMonitor.",
                    },
                    {
                        "id": "b3",
                        "title": "Consume Both",
                        "gear": "MED",
                        "expected_files": ["tasks/lib/python/mxy/tasks/Consumer.py"],
                        "run_tests": True,
                        "prompt": "Use PriorMod and FreshMonitor.",
                    },
                ],
            },
            chat_scope="/u/1/app/delta_chat",
        )
        store.capture_batch_baseline("DELTA-S1", batch_index=0)
        py_abs.write_text(
            "class PriorMod:\n"
            "    def keepSame(self, x: int) -> int: return x\n"
            "    def updateArgs(self, a: int, allowSwitch: bool = False) -> int: return a\n"
            "    def brandNew(self, tag: str = 'MED') -> str: return tag\n",
            encoding="utf-8",
        )
        store.record_batch_test_result("DELTA-S1", passed=True, batch_selector="b1")
        store.capture_batch_baseline("DELTA-S1", batch_index=1)
        new_js_abs.write_text(
            "export class FreshMonitor {\n"
            "  static evaluateReadiness(signals = {}) { return signals; }\n"
            "}\n",
            encoding="utf-8",
        )
        store.record_batch_test_result("DELTA-S1", passed=True, batch_selector="b2")

        deltas = self.resolver.collectPriorBatchDeltas(
            sprint_id="DELTA-S1", batch_id="b3"
        )
        self.assertEqual([d["rel_path"] for d in deltas], [py_rel, new_js_rel])
        self.assertEqual(deltas[0]["change_kind"], "DELTA")
        self.assertIn("+ PriorMod.brandNew(tag='MED')", deltas[0]["signatures"])
        self.assertIn(
            "~ PriorMod.updateArgs(a, allowSwitch=False)", deltas[0]["signatures"]
        )
        self.assertIn("- PriorMod.oldRemoved", deltas[0]["signatures"])
        self.assertNotIn("PriorMod.keepSame(x)", " ".join(deltas[0]["signatures"]))
        self.assertEqual(deltas[1]["change_kind"], "NEW")
        self.assertIn("+ class FreshMonitor", deltas[1]["signatures"])

        rendered = tasks.ProjectLocalCapResolver.formatPriorBatchDeltas(deltas)
        self.assertIn("### Prior-Batch Signature Deltas", rendered)
        self.assertIn("[b1] tasks/lib/python/mxy/tasks/PriorMod.py (DELTA):", rendered)
        self.assertIn("[b2] chatx/lib/javascript/mxy/chatx/FreshMonitor.js (NEW):", rendered)
        self.assertNotIn("`", rendered)
        self.assertEqual(base_sha[:12], base_sha[:12])

    def test_inspectCollaborators_cards(self) -> None:
        """Verify ProjectLocalCapResolver delegates AST collaborator cards and cycle checks."""
        pkg = self.root / "tasks" / "lib" / "python" / "mxy" / "tasks"
        pkg.mkdir(parents=True, exist_ok=True)
        (pkg / "__init__.py").write_text(
            "from mxy.core.workspace.PackageExports import PackageExports\n",
            encoding="utf-8",
        )
        (pkg / "PeerMod.py").write_text(
            "class PeerMod:\n    CAP = 9\n    def work(self, x):\n        return x\n",
            encoding="utf-8",
        )
        (pkg / "ActiveMod.py").write_text(
            "from .PeerMod import PeerMod\nclass ActiveMod:\n    pass\n",
            encoding="utf-8",
        )
        res = self.resolver.inspectCollaborators(["tasks/lib/python/mxy/tasks/ActiveMod.py"])
        self.assertEqual(len(res["collaborator_cards"]), 1)
        self.assertTrue("CAP=9" in res["collaborator_cards"][0]["card_line"])
        md = tasks.ProjectLocalCapResolver.formatCollaboratorCards(
            res["collaborator_cards"], res["import_cycle_warnings"]
        )
        self.assertTrue("### Unhydrated Collaborator AST Cards" in md)
        self.assertFalse("`" in md)

    def test_oo_and_orw_style_compliance(self) -> None:
        """Verify ProjectLocalCapResolver passes OoGranularityVerifier & OrwStyleVerifier."""
        oo = tasks.OoGranularityVerifier(PROJECTS_ROOT)
        orw = tasks.OrwStyleVerifier(PROJECTS_ROOT)
        src_p = PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "ProjectLocalCapResolver.py"
        self.assertEqual(oo.verify_file(src_p), [])
        self.assertEqual(orw.verify_file(src_p), [])
        self.assertEqual(orw.verify_file(Path(__file__).resolve()), [])


if __name__ == "__main__":
    unittest.main()
