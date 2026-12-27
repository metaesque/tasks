"""Unit tests for mxy.tasks.OoGranularityVerifier Deep-Module bounds and monolith ratchet."""

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import List, Optional
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB_PYTHON = PROJECTS_ROOT / "core" / "lib" / "python"
for _lib_dir in (LIB_PYTHON, COMMON_LIB_PYTHON):
    if _lib_dir.is_dir() and str(_lib_dir) not in sys.path:
        sys.path.insert(0, str(_lib_dir))

from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class TestOoGranularityVerifier(unittest.TestCase):
    """Verify new class/method bounds, lowered monolith ratchets, and live workspace compliance."""

    def test_verify_projects_live_and_baselines(self) -> None:
        """Verify live workspace projects and legacy monolith baseline ratchets."""
        verifier = OoGranularityVerifier(
            PROJECTS_ROOT,
            monolith_baselines={
                **OoGranularityVerifier.LEGACY_MONOLITH_BASELINES,
                "hcip/lib/python/mxy/hcip/CpaTabBuilders.py": 858,
                "hcip/lib/python/mxy/hcip/SiteSolarAndTopologyCompiler.py": 950,
            },
        )
        self.assertEqual(
            verifier.monolith_baselines[
                "core/lib/javascript/mxy/core/chromex/GeminiPageRuntime.js"
            ],
            325,
        )
        self.assertEqual(
            verifier.monolith_baselines[
                "core/lib/javascript/mxy/core/chromex/GeminiPickerAndIdentity.js"
            ],
            255,
        )
        self.assertEqual(
            verifier.monolith_baselines[
                "core/lib/javascript/mxy/core/sprint/SprintPlanReducer.js"
            ],
            455,
        )
        self.assertTrue(
            "core/lib/python/mxy/core/web/BorgWebServer.py" in verifier.monolith_baselines
        )
        self.assertEqual(
            verifier.monolith_baselines["chatx/lib/javascript/mxy/chatx/TurnAndThoughtInspector.js"],
            800,
        )
        self.assertEqual(
            verifier.monolith_baselines["hcip/lib/python/mxy/hcip/SiteCadCompiler.py"],
            1605,
        )
        self.assertEqual(
            verifier.monolith_baselines["tasks/lib/python/mxy/tasks/HodoBridgeHandler.py"],
            610,
        )
        self.assertEqual(
            verifier.monolith_baselines["tasks/lib/python/mxy/tasks/CaptureParser.py"],
            1240,
        )
        self.assertEqual(
            verifier.monolith_baselines["tasks/lib/python/mxy/tasks/ProbeRunner.py"],
            1430,
        )
        self.assertEqual(
            verifier.monolith_baselines["tasks/lib/python/mxy/tasks/QuarantineManager.py"],
            1200,
        )
        self.assertIn(
            "hcip/lib/python/mxy/hcip/SiteDrcValidator.py",
            verifier.legacy_sub750_files,
        )
        self.assertIn(
            "hcip/lib/python/mxy/hcip/SiteLegoWallBuilder.py",
            verifier.legacy_sub750_files,
        )
        self_file = PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "OoGranularityVerifier.py"
        self_violations = verifier.inspect_python_file(
            "tasks/lib/python/mxy/tasks/OoGranularityVerifier.py",
            self_file.read_text(encoding="utf-8"),
        )
        self.assertEqual(self_violations, [])

        scoped = self._resolve_live_target_projects()
        res = (
            verifier.verify_projects(project_names=scoped)
            if scoped is not None
            else verifier.verify_projects(all_projects=True)
        )
        self.assertTrue(res["ok"], msg=OoGranularityVerifier.format_report(res))
        if scoped is not None:
            self.assertEqual(res["projects"], scoped)
            self.assertGreater(res["checked_files"], 0)
        else:
            self.assertGreater(res["checked_files"], 150)

    def test_verify_projects_p2_gemx_ratchets(self) -> None:
        """Verify Sprint P2 lowered baselines and +25L ceilings on extracted GemX monoliths."""
        expected = {
            "chatx/ext/background.js": 1340,
            "chatx/lib/javascript/mxy/chatx/GemxHudView.js": 3090,
            "chatx/lib/javascript/mxy/chatx/SprintController.js": 3740,
        }
        verifier = OoGranularityVerifier(PROJECTS_ROOT)
        for rel_path, base_lines in expected.items():
            self.assertEqual(verifier.monolith_baselines[rel_path], base_lines)

        scoped = self._resolve_live_target_projects()
        if scoped is None or "chatx" in scoped:
            gemx_res = verifier.verify_projects(["chatx"])
            self.assertTrue(gemx_res["ok"], msg=OoGranularityVerifier.format_report(gemx_res))

        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            for sub in (*WorkspacePaths.FORMAL_PROJECT_DIRS, "ext"):
                (root / "chatx" / sub).mkdir(parents=True, exist_ok=True)
            gemx_js = root / "chatx" / "lib" / "javascript" / "mxy" / "chatx"
            gemx_js.mkdir(parents=True, exist_ok=True)
            iso_verifier = OoGranularityVerifier(root)

            for rel_path, base_lines in expected.items():
                target = root / rel_path
                ceiling = base_lines + iso_verifier.monolith_growth_allowance
                target.write_text("// line\n" * ceiling, encoding="utf-8")
                self.assertEqual(iso_verifier.verify_file(target), [])

                target.write_text("// line\n" * (ceiling + 1), encoding="utf-8")
                violations = iso_verifier.verify_file(target)
                self.assertEqual(len(violations), 1)
                self.assertEqual(violations[0]["code"], "MONOLITH_RATCHET_EXCEEDED")

    @staticmethod
    def _resolve_live_target_projects(
        env_val: Optional[str] = None,
    ) -> Optional[List[str]]:
        """Parse WMC_SPRINT_TARGET_PROJECTS into formal project slugs, or None."""
        raw = (
            os.environ.get("WMC_SPRINT_TARGET_PROJECTS", "")
            if env_val is None
            else env_val
        ).strip()
        if not raw:
            return None
        if raw.startswith("["):
            try:
                parsed = json.loads(raw)
                tokens = (
                    [str(x).strip() for x in parsed if str(x).strip()]
                    if isinstance(parsed, list)
                    else []
                )
            except ValueError:
                tokens = []
        else:
            tokens = [
                tok.strip()
                for part in raw.split(",")
                for tok in part.split()
                if tok.strip()
            ]
        formal = set(WorkspacePaths.discover_formal_projects(PROJECTS_ROOT))
        scoped: List[str] = []
        for tok in tokens:
            mapped = "tasks" if tok == "config" else tok
            if mapped in formal and mapped not in scoped:
                scoped.append(mapped)
        return scoped or None

    def test_verify_projects_class_and_method_caps(self) -> None:
        """Verify 750L class, 16 public method, and 110L method ceilings across Python and JS."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                (root / "alpha" / sub).mkdir(parents=True, exist_ok=True)
            py_dir = root / "alpha" / "lib" / "python" / "mxy" / "alpha"
            js_dir = root / "alpha" / "lib" / "javascript" / "mxy" / "alpha"
            synced_dir = root / "alpha" / "lib" / "javascript" / "mxy" / "core" / "chromex"
            for d in (py_dir, js_dir, synced_dir):
                d.mkdir(parents=True, exist_ok=True)

            (py_dir / "CleanService.py").write_text(
                '"""Clean deep module."""\n\n'
                "class CleanService:\n"
                '    """Cohesive service."""\n'
                "    def run(self) -> int:\n"
                + ("        step = 1\n" * 102)
                + "        return step\n",
                encoding="utf-8",
            )
            (synced_dir / "BigSynced.js").write_text(
                "export class BigSynced {}\n" + ("// filler\n" * 800),
                encoding="utf-8",
            )

            verifier = OoGranularityVerifier(root)
            self.assertEqual(OoGranularityVerifier.MAX_METHOD_LINES, 110)
            self.assertEqual(OoGranularityVerifier.DEFAULT_MAX_METHOD_LINES, 110)
            clean_res = verifier.verify_projects(["alpha"])
            self.assertTrue(clean_res["ok"], msg=OoGranularityVerifier.format_report(clean_res))

            many_methods = [
                f"    def pub_{idx:02d}(self) -> int:\n        return {idx}\n"
                for idx in range(18)
            ]
            long_method = (
                "    def giant_step(self) -> int:\n"
                + ("        x = 1\n" * 112)
                + "        return x\n"
            )
            (py_dir / "RavioliAndLong.py").write_text(
                "class RavioliAndLong:\n" + "".join(many_methods) + long_method,
                encoding="utf-8",
            )
            (js_dir / "GiantView.js").write_text(
                "export class GiantView {\n" + ("  // line\n" * 755) + "}\n",
                encoding="utf-8",
            )

            bad_res = verifier.verify_projects(["alpha"])
            self.assertFalse(bad_res["ok"])
            codes = {v["code"] for v in bad_res["violations"]}
            self.assertIn("CLASS_METHOD_COUNT_EXCEEDED", codes)
            self.assertIn("METHOD_LINE_CEILING_EXCEEDED", codes)
            self.assertIn("CLASS_LINE_CEILING_EXCEEDED", codes)
            self.assertIn("FILE_LINE_CEILING_EXCEEDED", codes)

    def test_verify_projects_monolith_ratchet(self) -> None:
        """Verify +25L legacy monolith ratchet and CLI exit codes on >110L methods."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                (root / "tasks" / sub).mkdir(parents=True, exist_ok=True)
            todo_py = root / "tasks" / "lib" / "python" / "mxy" / "tasks"
            todo_py.mkdir(parents=True, exist_ok=True)

            rel_key = "tasks/lib/python/mxy/tasks/LegacyMonolith.py"
            monolith_file = root / rel_key

            monolith_file.write_text("x = 1\n" * 825, encoding="utf-8")
            verifier = OoGranularityVerifier(root, monolith_baselines={rel_key: 800})
            ok_res = verifier.verify_projects(["tasks"])
            self.assertTrue(ok_res["ok"])

            monolith_file.write_text("x = 1\n" * 826, encoding="utf-8")
            fail_res = verifier.verify_projects(["tasks"])
            self.assertFalse(fail_res["ok"])
            self.assertEqual(fail_res["violations"][0]["code"], "MONOLITH_RATCHET_EXCEEDED")

            cli_script = PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "OoGranularityVerifier.py"
            (py_bad := todo_py / "NewOversizedMethod.py").write_text(
                "class NewOversizedMethod:\n    def too_long(self) -> int:\n"
                + ("        v = 2\n" * 112)
                + "        return v\n",
                encoding="utf-8",
            )
            monolith_file.unlink()
            proc = subprocess.run(
                [sys.executable, str(cli_script), "--projects-root", str(root), "tasks"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 1)
            self.assertIn("METHOD_LINE_CEILING_EXCEEDED", proc.stderr)
            self.assertTrue(py_bad.is_file())

    def test_verify_projects_incremental_files(self) -> None:
        """Verify incremental --files verification checks only selected production modules."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                (root / "tasks" / sub).mkdir(parents=True, exist_ok=True)
            todo_py = root / "tasks" / "lib" / "python" / "mxy" / "tasks"
            todo_test = root / "tasks" / "tests" / "python" / "mxy" / "tasks"
            todo_py.mkdir(parents=True, exist_ok=True)
            todo_test.mkdir(parents=True, exist_ok=True)

            clean_rel = "tasks/lib/python/mxy/tasks/CleanUnit.py"
            bad_rel = "tasks/lib/python/mxy/tasks/UntouchedBroken.py"
            test_rel = "tasks/tests/python/mxy/tasks/TestCleanUnit.py"
            (root / clean_rel).write_text(
                "class CleanUnit:\n    def ok(self) -> int:\n        return 1\n",
                encoding="utf-8",
            )
            (root / bad_rel).write_text(
                "class UntouchedBroken:\n    def too_long(self) -> int:\n"
                + ("        v = 1\n" * 112)
                + "        return v\n",
                encoding="utf-8",
            )
            (root / test_rel).write_text("class TestCleanUnit:\n    pass\n", encoding="utf-8")

            verifier = OoGranularityVerifier(root)
            t0 = time.perf_counter()
            inc_ok = verifier.verify_projects(
                ["tasks"], only_files=[clean_rel, test_rel, "tasks/docs/Missing.py"]
            )
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            self.assertTrue(inc_ok["ok"], OoGranularityVerifier.format_report(inc_ok))
            self.assertEqual(inc_ok["checked_files"], 1)
            self.assertLess(elapsed_ms, 150.0)

            cli_script = PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "OoGranularityVerifier.py"
            proc_ok = subprocess.run(
                [
                    sys.executable,
                    str(cli_script),
                    "--projects-root",
                    str(root),
                    "--files",
                    f"{clean_rel},{test_rel}",
                    "tasks",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc_ok.returncode, 0, proc_ok.stderr)

            proc_bad = subprocess.run(
                [
                    sys.executable,
                    str(cli_script),
                    "--projects-root",
                    str(root),
                    "--files",
                    bad_rel,
                    "tasks",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc_bad.returncode, 1)
            self.assertIn("UntouchedBroken.py", proc_bad.stderr)

            full_res = verifier.verify_projects(["tasks"])
            self.assertFalse(full_res["ok"])
            self.assertEqual(full_res["checked_files"], 2)

    def test_inspect_method_density_guard(self) -> None:
        """Verify anti-compression density guard catches >16 statements or >800 code chars."""
        verifier = OoGranularityVerifier(PROJECTS_ROOT)

        py_stmts_line = "; ".join(f"v_{idx} = {idx}" for idx in range(17))
        py_packed_stmts = (
            "class PackedPy:\n"
            "    def crammed(self) -> int:\n"
            f"        {py_stmts_line}\n"
            "        return v_0\n"
        )
        v_py_stmts = verifier.inspect_python_file("alpha/lib/python/mxy/alpha/PackedPy.py", py_packed_stmts)
        self.assertEqual([v["code"] for v in v_py_stmts], ["METHOD_DENSITY_EXCEEDED"])

        long_expr = " + ".join(f"val_{idx:03d}" for idx in range(130))
        py_dense_chars = (
            "class DensePy:\n"
            "    def wide_expr(self) -> int:\n"
            f"        return {long_expr}\n"
        )
        v_py_chars = verifier.inspect_python_file("alpha/lib/python/mxy/alpha/DensePy.py", py_dense_chars)
        self.assertEqual([v["code"] for v in v_py_chars], ["METHOD_DENSITY_EXCEEDED"])

        py_long_str = (
            "class SafeStringPy:\n"
            "    def css_text(self) -> str:\n"
            f"        return '{'x' * 1000}'\n"
        )
        self.assertEqual(
            verifier.inspect_python_file("alpha/lib/python/mxy/alpha/SafeStringPy.py", py_long_str),
            [],
        )

        js_stmts_line = " ".join("a += 1;" for _ in range(16)) + " return a;"
        js_packed = (
            "export class PackedJs {\n"
            "  crammed() {\n"
            "    let a = 0;\n"
            f"    {js_stmts_line}\n"
            "  }\n"
            "}\n"
        )
        v_js_stmts = verifier.inspect_js_file("alpha/lib/javascript/mxy/alpha/PackedJs.js", js_packed)
        self.assertEqual([v["code"] for v in v_js_stmts], ["METHOD_DENSITY_EXCEEDED"])

        js_dense_chars = (
            "export class DenseJs {\n"
            f"  wideExpr() {{ return {long_expr}; }}\n"
            "}\n"
        )
        v_js_chars = verifier.inspect_js_file("alpha/lib/javascript/mxy/alpha/DenseJs.js", js_dense_chars)
        self.assertEqual([v["code"] for v in v_js_chars], ["METHOD_DENSITY_EXCEEDED"])

        js_safe_switch_and_str = (
            "export class SafeJs {\n"
            "  tagAndCss(t) {\n"
            "    let out = '';\n"
            "    switch (t) { case 'p': out = 'p'; break; case 'br': out = 'b'; break; case 'li': out = 'l'; break; }\n"
            f"    return out + '{'y' * 1000}'.length;\n"
            "  }\n"
            "}\n"
        )
        self.assertEqual(
            verifier.inspect_js_file("alpha/lib/javascript/mxy/alpha/SafeJs.js", js_safe_switch_and_str),
            [],
        )

    def test_inspect_candidate_deltas_docstrings(self) -> None:
        """Verify <= 80-char 1-line public docstrings/JSDoc on new/changed candidates only."""
        verifier = OoGranularityVerifier(PROJECTS_ROOT)
        self.assertEqual(OoGranularityVerifier.MAX_PUBLIC_DOCSTRING_CHARS, 80)

        clean_py = (
            "class CleanWidget:\n"
            '    """Renders compact status cards."""\n'
            "    def compute(self, x: int = 1) -> int:\n"
            '        """Return incremented integer."""\n'
            "        return x + 1\n"
        )
        self.assertEqual(
            verifier.inspect_candidate_deltas("tasks/lib/python/mxy/tasks/CleanWidget.py", clean_py),
            [],
        )

        over_80 = "A" * 85
        bad_py = (
            "class BadWidget:\n"
            f'    """{over_80}"""\n'
            "    def missing_doc(self) -> int:\n"
            "        return 1\n"
            "    def multi_doc(self) -> int:\n"
            '        """First summary line.\n\n        Second detail line.\n        """\n'
            "        return 2\n"
        )
        py_v = verifier.inspect_candidate_deltas("tasks/lib/python/mxy/tasks/BadWidget.py", bad_py)
        self.assertEqual(
            [v["code"] for v in py_v],
            ["PUBLIC_DOCSTRING_TOO_LONG", "PUBLIC_DOCSTRING_MISSING", "PUBLIC_DOCSTRING_MULTILINE"],
        )

        # Unchanged legacy methods in baseline_source remain green when adding a clean method
        patched_py = bad_py + (
            "    def added_clean(self) -> int:\n"
            '        """Return constant three."""\n'
            "        return 3\n"
        )
        self.assertEqual(
            verifier.inspect_candidate_deltas(
                "tasks/lib/python/mxy/tasks/BadWidget.py", patched_py, baseline_source=bad_py
            ),
            [],
        )

        bad_js = (
            f"/** {over_80} */\n"
            "export class BadPanel {\n"
            "  undocumented() { return 1; }\n"
            "}\n"
        )
        js_v = verifier.inspect_candidate_deltas("chatx/lib/javascript/mxy/chatx/BadPanel.js", bad_js)
        self.assertEqual(
            [v["code"] for v in js_v],
            ["PUBLIC_DOCSTRING_TOO_LONG", "PUBLIC_DOCSTRING_MISSING"],
        )

    def test_inspect_candidate_deltas_private_calls(self) -> None:
        """Ban cross-file OtherClass._private calls while allowing self/cls/this/SameClass."""
        verifier = OoGranularityVerifier(PROJECTS_ROOT)

        py_cand = (
            "class LocalSvc:\n"
            '    """Cohesive service."""\n'
            "    @staticmethod\n"
            "    def _own_secret() -> int:\n"
            "        return 7\n"
            "    def run(self) -> int:\n"
            '        """Execute service step."""\n'
            "        a = self._own_secret()\n"
            "        b = LocalSvc._own_secret()\n"
            "        return a + b + OtherService._hidden_helper()\n"
        )
        py_v = verifier.inspect_candidate_deltas("tasks/lib/python/mxy/tasks/LocalSvc.py", py_cand)
        self.assertEqual([v["code"] for v in py_v], ["CROSS_FILE_PRIVATE_CALL"])
        self.assertIn("OtherService._hidden_helper", py_v[0]["message"])

        js_cand = (
            "/** Cohesive JS view. */\n"
            "export class LocalView {\n"
            "  static _ownHelper() { return 1; }\n"
            "  /** Renders view state cleanly. */\n"
            "  render() {\n"
            "    const ignored = 'OtherClass._notACall()';\n"
            "    return this._local() + LocalView._ownHelper() + OtherClass._secretHook(ignored);\n"
            "  }\n"
            "  _local() { return 2; }\n"
            "}\n"
        )
        js_v = verifier.inspect_candidate_deltas("chatx/lib/javascript/mxy/chatx/LocalView.js", js_cand)
        self.assertEqual([v["code"] for v in js_v], ["CROSS_FILE_PRIVATE_CALL"])
        self.assertIn("OtherClass._secretHook", js_v[0]["message"])

        scoped = self._resolve_live_target_projects()
        all_res = (
            verifier.verify_projects(project_names=scoped)
            if scoped is not None
            else verifier.verify_projects(all_projects=True)
        )
        self.assertTrue(all_res["ok"], msg=OoGranularityVerifier.format_report(all_res))

    def test_inspect_candidate_deltas_noop_tests(self) -> None:
        """Verify OoGranularityVerifier rejects new/edited no-op test_* methods in tests/."""
        verifier = OoGranularityVerifier(PROJECTS_ROOT)
        rel_test = "tasks/tests/python/mxy/tasks/TestSampleFeature.py"
        base_test = (
            "import unittest\n\n"
            "class TestSampleFeature(unittest.TestCase):\n"
            "    def test_legacy_unmodified(self) -> None:\n"
            "        pass\n"
        )
        cand_clean = base_test + (
            "    def test_undocumented_but_valid(self) -> None:\n"
            "        val = [1, 2, 3]\n"
            "        self.assertEqual(len(val), 3)\n"
        )
        self.assertEqual(
            verifier.inspect_candidate_deltas(rel_test, cand_clean, baseline_source=base_test),
            [],
        )

        cand_noop = cand_clean + (
            "    def test_zero_assert_stub(self) -> None:\n"
            "        val = [1, 2, 3]\n"
            "        len(val)\n"
        )
        v_noop = verifier.inspect_candidate_deltas(rel_test, cand_noop, baseline_source=base_test)
        self.assertEqual([v["code"] for v in v_noop], ["NOOP_TEST_METHOD"])
        self.assertIn("TestSampleFeature.test_zero_assert_stub", v_noop[0]["message"])

    def test_verify_projects_target_projects_env(self) -> None:
        """Verify WMC_SPRINT_TARGET_PROJECTS scopes live-workspace target lists."""
        self.assertIsNone(self._resolve_live_target_projects(""))
        self.assertEqual(
            self._resolve_live_target_projects("tasks, chatx"), ["tasks", "chatx"]
        )
        self.assertEqual(
            self._resolve_live_target_projects('["chatx", "config", "unknown"]'),
            ["chatx", "tasks"],
        )
        with patch.dict(os.environ, {"WMC_SPRINT_TARGET_PROJECTS": "tasks"}, clear=False):
            self.assertEqual(self._resolve_live_target_projects(), ["tasks"])
            scoped_res = OoGranularityVerifier(PROJECTS_ROOT).verify_projects(
                project_names=self._resolve_live_target_projects()
            )
            self.assertTrue(scoped_res["ok"])
            self.assertEqual(scoped_res["projects"], ["tasks"])


if __name__ == "__main__":
    unittest.main()
