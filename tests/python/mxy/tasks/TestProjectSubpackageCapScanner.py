"""Unit tests for mxy.tasks.ProjectSubpackageCapScanner."""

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


class TestProjectSubpackageCapScanner(unittest.TestCase):
    """Verify project-local AST/JS cap scanning and subpackage file-count audits."""

    def setUp(self) -> None:
        tasks.ProjectSubpackageCapScanner.clearCache()
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for proj in ("core", "tasks", "qs", "mail"):
            for sub in tasks.WorkspacePaths.FORMAL_PROJECT_DIRS:
                (self.root / proj / sub).mkdir(parents=True, exist_ok=True)
        self.paths = tasks.WorkspacePaths(projects_root=self.root)
        self.paths.ensure_dirs()
        self.scanner = tasks.ProjectSubpackageCapScanner(self.paths)

    def tearDown(self) -> None:
        self.tmp.cleanup()
        tasks.ProjectSubpackageCapScanner.clearCache()

    def test_resolveProjectCaps_manifest(self) -> None:
        """Read class, file, subpackage, and serialized JS caps from project.json."""
        (self.root / "qs" / "project.json").write_text(
            json.dumps({
                "name": "qs",
                "oo": {
                    "max_class_lines": 645,
                    "max_file_lines": 650,
                    "max_method_lines": 65,
                    "max_subpackage_files": 10,
                },
            }),
            encoding="utf-8",
        )
        caps = self.scanner.resolveProjectCaps("qs")
        self.assertEqual(caps["class_line_cap"], 645)
        self.assertEqual(caps["file_line_cap"], 650)
        self.assertEqual(caps["method_line_cap"], 65)
        self.assertEqual(caps["subpackage_file_cap"], 10)
        self.assertEqual(caps["binding_line_cap"], 645)

    def test_resolveProjectCaps_pyaudit(self) -> None:
        """Extract ClassDef, method, and subpackage caps from Python PackageAudit tests."""
        audit_p = self.root / "mail" / "tests" / "python" / "mxy" / "mail" / "TestPackageAudit.py"
        audit_p.parent.mkdir(parents=True, exist_ok=True)
        audit_p.write_text(
            "MAX_CLASSDEF_LINES = 650\n"
            "MAX_METHOD_LINES = 70\n"
            "MAX_FILES_PER_SUBPACKAGE = 10\n",
            encoding="utf-8",
        )
        caps = self.scanner.resolveProjectCaps("mail")
        self.assertEqual(caps["class_line_cap"], 650)
        self.assertEqual(caps["method_line_cap"], 70)
        self.assertEqual(caps["subpackage_file_cap"], 10)
        self.assertEqual(caps["binding_line_cap"], 650)

    def test_resolveProjectCaps_jsstage(self) -> None:
        """Extract 85L _install*Stage serialized function cap from JS audit tests."""
        js_audit = self.root / "core" / "tests" / "javascript" / "mxy" / "core" / "chromex" / "TestStageAudit.js"
        js_audit.parent.mkdir(parents=True, exist_ok=True)
        js_audit.write_text(
            "const MAX_INSTALL_STAGE_LINES = 85;\n"
            "// _installCoreStage serialized functions must stay <= 85 lines\n",
            encoding="utf-8",
        )
        caps = self.scanner.resolveProjectCaps("core")
        self.assertEqual(caps["serialized_fn_line_cap"], 85)

    def test_resolveProjectCaps_cache(self) -> None:
        """Invalidate cached project caps when project.json changes on disk."""
        manifest = self.root / "qs" / "project.json"
        manifest.write_text(json.dumps({"oo": {"max_file_lines": 650}}), encoding="utf-8")
        first = self.scanner.resolveProjectCaps("qs")
        self.assertEqual(first["file_line_cap"], 650)
        manifest.write_text(
            json.dumps({"oo": {"max_file_lines": 600, "max_subpackage_files": 8}}),
            encoding="utf-8",
        )
        second = self.scanner.resolveProjectCaps("qs")
        self.assertEqual(second["file_line_cap"], 600)
        self.assertEqual(second["subpackage_file_cap"], 8)

    def test_inspectSubpackageCounts_warn(self) -> None:
        """Emit SUBPACKAGE_FILE_CAP_WARNING when a subpackage reaches its exact file cap."""
        (self.root / "qs" / "project.json").write_text(
            json.dumps({"oo": {"max_subpackage_files": 3}}),
            encoding="utf-8",
        )
        pkg_dir = self.root / "qs" / "lib" / "python" / "mxy" / "qs" / "takeout"
        pkg_dir.mkdir(parents=True, exist_ok=True)
        (pkg_dir / "__init__.py").write_text("", encoding="utf-8")
        for idx in range(3):
            (pkg_dir / f"Mod{idx}.py").write_text("class M:\n    pass\n", encoding="utf-8")
        res = self.scanner.inspectSubpackageCounts(["qs/lib/python/mxy/qs/takeout/Mod0.py"])
        self.assertEqual(len(res["subpackages"]), 1)
        row = res["subpackages"][0]
        self.assertEqual(row["projected_files"], 3)
        self.assertEqual(row["file_cap"], 3)
        self.assertTrue(row["at_cap"])
        self.assertFalse(row["over_cap"])
        self.assertEqual(len(res["advisories"]), 1)
        self.assertTrue("SUBPACKAGE_FILE_CAP_WARNING" in res["advisories"][0])

    def test_inspectSubpackageCounts_exceed(self) -> None:
        """Emit SUBPACKAGE_FILE_CAP_EXCEEDED when new files push a subpackage past its cap."""
        (self.root / "qs" / "project.json").write_text(
            json.dumps({"oo": {"max_subpackage_files": 3}}),
            encoding="utf-8",
        )
        pkg_dir = self.root / "qs" / "lib" / "python" / "mxy" / "qs" / "takeout"
        pkg_dir.mkdir(parents=True, exist_ok=True)
        for idx in range(3):
            (pkg_dir / f"Mod{idx}.py").write_text("class M:\n    pass\n", encoding="utf-8")
        res = self.scanner.inspectSubpackageCounts(["qs/lib/python/mxy/qs/takeout/NewMod.py"])
        row = res["by_file"]["qs/lib/python/mxy/qs/takeout/NewMod.py"]
        self.assertEqual(row["existing_files"], 3)
        self.assertEqual(row["new_files"], 1)
        self.assertEqual(row["projected_files"], 4)
        self.assertTrue(row["over_cap"])
        self.assertTrue("SUBPACKAGE_FILE_CAP_EXCEEDED" in res["advisories"][0])

    def test_flow_style(self) -> None:
        """Verify ProjectSubpackageCapScanner passes OoGranularityVerifier and OrwStyleVerifier."""
        oo = tasks.OoGranularityVerifier(PROJECTS_ROOT)
        orw = tasks.OrwStyleVerifier(PROJECTS_ROOT)
        src_p = PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "ProjectSubpackageCapScanner.py"
        self.assertEqual(oo.verify_file(src_p), [])
        self.assertEqual(orw.verify_file(src_p), [])
        self.assertEqual(orw.verify_file(Path(__file__).resolve()), [])


if __name__ == "__main__":
    unittest.main()
