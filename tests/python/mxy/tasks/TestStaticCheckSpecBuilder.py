"""Unit tests for mxy.tasks.StaticCheckSpecBuilder specs, folding, & run metadata."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB_PYTHON = PROJECTS_ROOT / "core" / "lib" / "python"
for _lib in (LIB_PYTHON, COMMON_LIB_PYTHON):
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy import tasks  # StaticCheckSpecBuilder, WorkspacePaths  # noqa: E402


class TestStaticCheckSpecBuilder(unittest.TestCase):
    """Single-SUT tests for StaticCheckSpecBuilder methods."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for proj in ("alpha", "core", "compactorx", "chatx", "tasks"):
            for sub in tasks.WorkspacePaths.FORMAL_PROJECT_DIRS:
                (self.root / proj / sub).mkdir(parents=True, exist_ok=True)
        self.paths = tasks.WorkspacePaths(projects_root=self.root)
        self.paths.ensure_dirs()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_supports_presets_only_flag(self) -> None:
        """Detects --presets-only support in compactorx/bin/sync_configs.js."""
        script = self.root / "compactorx" / "bin" / "sync_configs.js"
        self.assertFalse(tasks.StaticCheckSpecBuilder.supportsPresetsOnlyFlag(script))
        script.write_text("// supports --check --presets-only\n", encoding="utf-8")
        self.assertTrue(tasks.StaticCheckSpecBuilder.supportsPresetsOnlyFlag(script))
        script.write_text("// legacy sync_configs\n", encoding="utf-8")
        self.assertFalse(tasks.StaticCheckSpecBuilder.supportsPresetsOnlyFlag(script))

    def test_build_specs(self) -> None:
        """Builds sync_vendor, gitignore_hygiene, prompt_dry, and oo_granularity specs."""
        (self.root / ".gitignore").write_text("*.bak\n", encoding="utf-8")
        (self.root / "core" / "bin" / "sync_vendor.py").write_text("# ok\n", encoding="utf-8")
        (self.root / "core" / "data" / "vendor_targets.json").write_text("{}\n", encoding="utf-8")
        todo_pkg = self.root / "tasks" / "lib" / "python" / "mxy" / "tasks"
        todo_pkg.mkdir(parents=True, exist_ok=True)
        (todo_pkg / "GitignoreHygieneVerifier.py").write_text("# gi\n", encoding="utf-8")
        (todo_pkg / "OoGranularityVerifier.py").write_text("# oo\n", encoding="utf-8")
        dry_dir = self.root / "core" / "lib" / "python" / "mxy" / "core" / "workspace"
        dry_dir.mkdir(parents=True, exist_ok=True)
        (dry_dir / "PromptDryVerifier.py").write_text("# dry\n", encoding="utf-8")

        specs = tasks.StaticCheckSpecBuilder.buildSpecs(self.root, ["tasks", "core"])
        ids = [s["id"] for s in specs]
        self.assertEqual(ids, ["sync_vendor", "gitignore_hygiene", "prompt_dry", "oo_granularity"])
        by_id = {s["id"]: s for s in specs}
        self.assertEqual(by_id["gitignore_hygiene"]["argv"][-2:], ["tasks", "core"])

    def test_build_specs_incremental(self) -> None:
        """Forwards --files on incremental changed_files and omits oo when skipped."""
        todo_pkg = self.root / "tasks" / "lib" / "python" / "mxy" / "tasks"
        todo_pkg.mkdir(parents=True, exist_ok=True)
        (todo_pkg / "OoGranularityVerifier.py").write_text("# oo\n", encoding="utf-8")
        inc = tasks.StaticCheckSpecBuilder.buildSpecs(
            self.root, ["alpha"], changed_files=["alpha/lib/python/mxy/alpha/Mod.py"]
        )
        oo_spec = next(s for s in inc if s["id"] == "oo_granularity")
        self.assertIn("--files", oo_spec["argv"])
        self.assertIn("alpha/lib/python/mxy/alpha/Mod.py", oo_spec["argv"])
        skipped = tasks.StaticCheckSpecBuilder.buildSpecs(
            self.root, ["alpha"], skip_oo_granularity=True
        )
        self.assertEqual([s for s in skipped if s["id"] == "oo_granularity"], [])

    def test_build_specs_dependencyHygiene(self) -> None:
        """Registers dependency_hygiene after oo_granularity with --files."""
        todo_pkg = self.root / "tasks" / "lib" / "python" / "mxy" / "tasks"
        todo_pkg.mkdir(parents=True, exist_ok=True)
        (todo_pkg / "OoGranularityVerifier.py").write_text("# oo\n", encoding="utf-8")
        ws_dir = self.root / "core" / "lib" / "python" / "mxy" / "core" / "workspace"
        ws_dir.mkdir(parents=True, exist_ok=True)
        (ws_dir / "DependencyHygieneVerifier.py").write_text("# dep\n", encoding="utf-8")

        full = tasks.StaticCheckSpecBuilder.buildSpecs(self.root, ["tasks", "core"])
        ids = [s["id"] for s in full]
        self.assertEqual(ids, ["oo_granularity", "dependency_hygiene"])
        dep_full = next(s for s in full if s["id"] == "dependency_hygiene")
        self.assertEqual(dep_full["argv"][-2:], ["tasks", "core"])

        inc = tasks.StaticCheckSpecBuilder.buildSpecs(
            self.root, ["alpha"], changed_files=["alpha/lib/python/mxy/alpha/Mod.py"]
        )
        dep_inc = next(s for s in inc if s["id"] == "dependency_hygiene")
        self.assertIn("--files", dep_inc["argv"])
        self.assertIn("alpha/lib/python/mxy/alpha/Mod.py", dep_inc["argv"])

        tests_only = tasks.StaticCheckSpecBuilder.buildSpecs(
            self.root, ["alpha"], changed_files=["alpha/tests/python/mxy/alpha/TestMod.py"]
        )
        self.assertEqual([s for s in tests_only if s["id"] == "dependency_hygiene"], [])

    def test_fold_outcome(self) -> None:
        """Folds failing static check outcome into project_results and failing_harnesses."""
        projs: List[str] = ["alpha"]
        failed: List[str] = []
        proj_res: Dict[str, Dict[str, Any]] = {"alpha": {"ok": True, "exit_code": 0, "duration_sec": 0.1}}
        static_res: List[Dict[str, Any]] = []
        harnesses: List[Dict[str, Any]] = []
        logs: List[str] = []
        printed: List[str] = []
        outcome = {
            "spec": {"id": "oo_granularity", "project": "alpha", "label": "OoGranularityVerifier.py alpha"},
            "rc": 1, "out": "METHOD_LINE_CEILING_EXCEEDED\n", "elapsed": 0.05,
        }
        ok, rc = tasks.StaticCheckSpecBuilder.foldOutcome(
            outcome, projs, False, failed, proj_res, static_res, harnesses, logs,
            lambda lbl, _out, _rc: printed.append(lbl),
        )
        self.assertFalse(ok)
        self.assertEqual(rc, 1)
        self.assertEqual(failed, ["alpha"])
        self.assertFalse(proj_res["alpha"]["ok"])
        self.assertEqual(printed, ["OoGranularityVerifier.py alpha"])
        self.assertEqual(len(harnesses), 1)

    def test_normalize_origin_provenance(self) -> None:
        """Normalizes numeric tab IDs and synthesizes gemx:<tab> session IDs."""
        sess, tab, scope = tasks.StaticCheckSpecBuilder.normalizeOriginProvenance(None, "42", " /app/c1 ")
        self.assertEqual((sess, tab, scope), ("gemx:42", 42, "/app/c1"))
        s2, t2, sc2 = tasks.StaticCheckSpecBuilder.normalizeOriginProvenance("cli:local", True, "")
        self.assertEqual((s2, t2, sc2), ("cli:local", None, None))

    def test_match_sprint_scope_priority(self) -> None:
        """Scores session > tab > chat_scope precedence deterministically."""
        fn = tasks.StaticCheckSpecBuilder.matchSprintScopePriority
        rec = {"session_id": "gemx:10", "tab_id": 10, "chat_scope": "/u/0/app/chat_a"}
        self.assertEqual(fn("gemx:10", rec, "gemx:10", 10, "/u/0/app/chat_a", "app_chat_a"), 3)
        self.assertEqual(fn("other", rec, "gemx:99", 10, None, None), 2)
        self.assertEqual(fn("other", rec, None, None, "/u/2/app/chat_a", None), 1)
        self.assertEqual(fn("other", rec, "gemx:99", 99, "/app/chat_b", "app_chat_b"), 0)

    def test_resolve_sprint_target_projects(self) -> None:
        """Resolves active sprint target_projects from active_sprint.json by chat scope."""
        active_doc = {
            "schema_version": 1,
            "sessions": {"gemx:77": {"sprint_id": "SP-1", "session_id": "gemx:77", "tab_id": 77, "chat_scope": "/app/c77", "status": "RUNNING"}},
            "sprints": {"SP-1": {"sprint_id": "SP-1", "status": "RUNNING", "target_projects": ["alpha"]}},
        }
        (self.paths.todo_engine_data_dir / "active_sprint.json").write_text(json.dumps(active_doc), encoding="utf-8")
        tp = tasks.StaticCheckSpecBuilder.resolveSprintTargetProjects(self.paths, None, None, "/u/1/app/c77")
        self.assertEqual(tp, ["alpha"])

    def test_build_test_run_meta(self) -> None:
        """Constructs last_test_run.json metadata including failed static check summary."""
        out_p = self.paths.last_test_output_path
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text("FAIL log\n", encoding="utf-8")
        meta = tasks.StaticCheckSpecBuilder.buildTestRunMeta(
            self.paths, out_p, False, 1, ["alpha"], ["alpha"],
            [{"id": "check_gemx", "ok": False}], "macos-seatbelt-ro", 0.42,
            "gemx:5", 5, "/app/c5", False, None, test_scope_mode="incremental", test_run_id=3, ingest_seq=4,
        )
        self.assertEqual((meta["test_run_id"], meta["ingest_seq"]), (3, 4))
        self.assertEqual(meta["test_scope_mode"], "incremental")
        self.assertIn("[static failed: check_gemx]", meta["summary"])


if __name__ == "__main__":
    unittest.main()
