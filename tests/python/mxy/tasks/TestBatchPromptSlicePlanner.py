"""Unit tests for mxy.tasks.BatchPromptSlicePlanner."""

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

from mxy.tasks.BatchPromptSlicePlanner import BatchPromptSlicePlanner  # noqa: E402
from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class TestBatchPromptSlicePlanner(unittest.TestCase):
    """Verifies >=750L monolith symbol slice matching and <=40 KB read-only path extraction."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for proj in ("core", "tasks", "chatx"):
            for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                (self.root / proj / sub).mkdir(parents=True, exist_ok=True)
        self.paths = WorkspacePaths(projects_root=self.root, domain_project="tasks")
        self.paths.ensure_dirs()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_extract_prompt_tokens(self) -> None:
        """Extract qualified Class.method, bare topLevelFn, and JS test('...') tokens."""
        res = BatchPromptSlicePlanner.extract_prompt_tokens(
            prompt_text="Update AlphaSvc.computeDelta and helperFn plus test('handles edge').",
            title="Fix AlphaSvc.computeDelta",
        )
        self.assertIn("AlphaSvc.computeDelta", res["qualified"])
        self.assertIn("helperFn", res["bare"])
        self.assertIn("test('handles edge')", res["call_specs"])

    def test_select_monolith_slices_py(self) -> None:
        """Match ClassName.method and topLevelFn on >=750L Python monolith with #__imports__."""
        rel = "tasks/lib/python/mxy/tasks/BigMonolith.py"
        abs_p = self.root / rel
        abs_p.parent.mkdir(parents=True, exist_ok=True)
        src = (
            "import json\n\n"
            + ("# filler line\n" * 745)
            + "def top_helper(val: int) -> int:\n    return val + 1\n\n"
            + "class BigMonolith:\n"
            + "    def target_method(self) -> str:\n        return json.dumps({})\n\n"
            + "    def unrelated_method(self) -> int:\n        return 0\n"
        )
        abs_p.write_text(src, encoding="utf-8")
        entry = {"rel_path": rel, "exists": True, "lines": len(src.splitlines())}

        res = BatchPromptSlicePlanner.select_monolith_slices(
            self.paths,
            [entry],
            prompt_text="Patch BigMonolith.target_method and call top_helper.",
            title="Monolith Fix",
        )
        self.assertEqual(res["monolith_files"], [rel])
        self.assertEqual(
            res["monolith_slice_specs"],
            [f"{rel}#__imports__", f"{rel}#BigMonolith.target_method", f"{rel}#top_helper"],
        )
        self.assertGreater(res["monolith_slice_bytes"], 0)
        self.assertLessEqual(res["monolith_slice_bytes"], BatchPromptSlicePlanner.DEFAULT_SLICE_MAX_BYTES)

    def test_select_monolith_slices_js(self) -> None:
        """Match ES6 ClassName.method and Node test('...') call spans on >=750L JS files."""
        rel = "chatx/tests/javascript/mxy/chatx/TestBigSuite.js"
        abs_p = self.root / rel
        abs_p.parent.mkdir(parents=True, exist_ok=True)
        src = (
            "import test from 'node:test';\nimport assert from 'node:assert/strict';\n\n"
            + ("// filler comment\n" * 745)
            + "test('syncs neon default', () => {\n  assert.equal(1, 1);\n});\n\n"
            + "test('unrelated case', () => {\n  assert.equal(2, 2);\n});\n"
        )
        abs_p.write_text(src, encoding="utf-8")
        entry = {"rel_path": rel, "exists": True, "lines": len(src.splitlines())}

        res = BatchPromptSlicePlanner.select_monolith_slices(
            self.paths,
            [entry],
            prompt_text="Update test('syncs neon default') to assert 4 Neon.",
        )
        self.assertEqual(
            res["monolith_slice_specs"],
            [f"{rel}#__imports__", f"{rel}#test('syncs neon default')"],
        )

    def test_select_monolith_slices_cap(self) -> None:
        """Enforce the 24 KB matched #Symbol slice budget while retaining #__imports__."""
        rel = "tasks/lib/python/mxy/tasks/HugeMonolith.py"
        abs_p = self.root / rel
        abs_p.parent.mkdir(parents=True, exist_ok=True)
        body_a = ("        x = '" + ("a" * 80) + "'\n") * 200
        body_b = ("        y = '" + ("b" * 80) + "'\n") * 200
        src = (
            "import os\n\n"
            + ("# pad\n" * 360)
            + "class HugeMonolith:\n"
            + "    def first_huge(self) -> str:\n" + body_a + "        return x\n\n"
            + "    def second_huge(self) -> str:\n" + body_b + "        return y\n"
        )
        abs_p.write_text(src, encoding="utf-8")
        entry = {"rel_path": rel, "exists": True, "lines": len(src.splitlines())}

        res = BatchPromptSlicePlanner.select_monolith_slices(
            self.paths,
            [entry],
            prompt_text="Refactor HugeMonolith.first_huge and HugeMonolith.second_huge.",
            max_bytes=24 * 1024,
        )
        self.assertEqual(
            res["monolith_slice_specs"],
            [f"{rel}#__imports__", f"{rel}#HugeMonolith.first_huge"],
        )
        self.assertLessEqual(res["monolith_slice_bytes"], 24 * 1024)

    def test_extract_readonly_paths(self) -> None:
        """Auto-attach existing workspace paths including sentence-ending periods."""
        src_rel = "tasks/lib/python/mxy/tasks/ExtractSource.py"
        fix_rel = "chatx/tests/javascript/mxy/chatx/Sample.fixture.js"
        kv_rel = "tasks/lib/python/mxy/tasks/AlreadyInKv.py"
        exp_rel = "tasks/lib/python/mxy/tasks/ExpectedTarget.py"
        for rel, body in (
            (src_rel, "class ExtractSource:\n    pass\n"),
            (fix_rel, "export const SAMPLE = 1;\n"),
            (kv_rel, "class AlreadyInKv:\n    pass\n"),
            (exp_rel, "class ExpectedTarget:\n    pass\n"),
        ):
            p = self.root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(body, encoding="utf-8")

        prompt = (
            f"Extract helper logic from ./{src_rel}. Copy './{fix_rel}'. "
            f"Into {exp_rel}, referencing {kv_rel}, "
            "tasks/lib/python/mxy/tasks/MissingFile.py, and ../outside.py."
        )
        res = BatchPromptSlicePlanner.extract_readonly_paths(
            self.paths,
            prompt_text=prompt,
            expected_files=[exp_rel],
            active_kv_files=[kv_rel],
        )
        self.assertEqual(res["readonly_input_files"], [src_rel, fix_rel])
        self.assertGreater(res["readonly_input_bytes"], 0)

    def test_extract_readonly_paths_cap(self) -> None:
        """Cap auto-attached read-only workspace inputs strictly at 40 KB."""
        f1 = "tasks/data/fixture_a.txt"
        f2 = "tasks/data/fixture_b.txt"
        (self.root / f1).write_text("A" * (28 * 1024), encoding="utf-8")
        (self.root / f2).write_text("B" * (28 * 1024), encoding="utf-8")

        res = BatchPromptSlicePlanner.extract_readonly_paths(
            self.paths,
            prompt_text=f"Copy fixtures from {f1} and {f2}.",
            expected_files=[],
            active_kv_files=[],
            max_bytes=40 * 1024,
        )
        self.assertEqual(res["readonly_input_files"], [f1])
        self.assertLessEqual(res["readonly_input_bytes"], 40 * 1024)

    def test_plan_batch_hydration(self) -> None:
        """Combine monolith slice specs, read-only prompt inputs, and verify OO bounds."""
        mono_rel = "tasks/lib/python/mxy/tasks/CombinedMonolith.py"
        src_rel = "tasks/lib/python/mxy/tasks/HelperFixture.py"
        mono_src = "import sys\n" + ("# pad\n" * 750) + "class CombinedMonolith:\n    def sync_all(self) -> None:\n        pass\n"
        mono_p = self.root / mono_rel
        mono_p.parent.mkdir(parents=True, exist_ok=True)
        mono_p.write_text(mono_src, encoding="utf-8")
        (self.root / src_rel).write_text("VALUE = 42\n", encoding="utf-8")
        entry = {"rel_path": mono_rel, "exists": True, "lines": len(mono_src.splitlines())}

        plan = BatchPromptSlicePlanner.plan_batch_hydration(
            self.paths,
            [entry],
            prompt_text=f"Patch CombinedMonolith.sync_all using constants from {src_rel}.",
            expected_files=[mono_rel],
            active_kv_files=[],
        )
        self.assertEqual(
            plan["monolith_slice_specs"],
            [f"{mono_rel}#__imports__", f"{mono_rel}#CombinedMonolith.sync_all"],
        )
        self.assertEqual(plan["readonly_input_files"], [src_rel])

        live_mod = PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "BatchPromptSlicePlanner.py"
        self.assertEqual(OoGranularityVerifier(PROJECT_ROOT.parent).verify_file(live_mod), [])


if __name__ == "__main__":
    unittest.main()
