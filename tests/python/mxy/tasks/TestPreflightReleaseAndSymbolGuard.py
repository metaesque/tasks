"""Unit tests for mxy.tasks.PreflightReleaseAndSymbolGuard semver & symbol guards."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
for _lib in (PROJECT_ROOT / "lib" / "python", PROJECTS_ROOT / "core" / "lib" / "python"):
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.OrwStyleVerifier import OrwStyleVerifier  # noqa: E402
from mxy.tasks.PreflightReleaseAndSymbolGuard import PreflightReleaseAndSymbolGuard  # noqa: E402
from mxy.tasks.SprintStateLedger import SprintStateLedger  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class TestPreflightReleaseAndSymbolGuard(unittest.TestCase):
    """Verify lockstep semver assertion surfacing and cross-batch symbol deletion warnings."""

    def setUp(self) -> None:
        """Create an isolated temporary formal workspace and clear guard caches."""
        PreflightReleaseAndSymbolGuard.clear_cache()
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()
        for proj in ("tasks", "chatx", "core"):
            for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                (self.root / proj / sub).mkdir(parents=True, exist_ok=True)
        self.paths = WorkspacePaths(projects_root=self.root)
        self.paths.ensure_dirs()
        self.guard = PreflightReleaseAndSymbolGuard(self.paths)

    def tearDown(self) -> None:
        """Clean up temporary workspace and caches."""
        self._tmp.cleanup()
        PreflightReleaseAndSymbolGuard.clear_cache()

    def test_find_lockstep_trigger_files(self) -> None:
        """Detect CHANGELOG.md, manifest.json, project.json, and bump_version.py triggers."""
        hits = PreflightReleaseAndSymbolGuard.find_lockstep_trigger_files([
            "tasks/lib/python/mxy/tasks/Foo.py",
            "tasks/docs/CHANGELOG.md",
            "chatx/manifest.json",
            "tasks/project.json",
            "tasks/bin/bump_version.py",
        ])
        self.assertEqual(
            hits,
            [
                "tasks/docs/CHANGELOG.md",
                "chatx/manifest.json",
                "tasks/project.json",
                "tasks/bin/bump_version.py",
            ],
        )
        self.assertEqual(
            PreflightReleaseAndSymbolGuard.find_lockstep_trigger_files(["tasks/lib/python/mxy/tasks/Foo.py"]),
            [],
        )

    def test_inspect_lockstep_semver(self) -> None:
        """Surface mtime-cached TestGemxConfig and TestHodoBridgeHandler version assertions."""
        gemx_test = self.root / "chatx/tests/javascript/mxy/chatx/TestGemxConfig.js"
        gemx_test.parent.mkdir(parents=True, exist_ok=True)
        gemx_test.write_text(
            "test('version parity', () => {\n"
            "  const manifest = load('chatx/manifest.json');\n"
            "  assert.strictEqual(manifest.version, '1.13.43');\n"
            "});\n",
            encoding="utf-8",
        )
        bridge_test = self.root / "tasks/tests/python/mxy/tasks/TestHodoBridgeHandler.py"
        bridge_test.parent.mkdir(parents=True, exist_ok=True)
        bridge_test.write_text(
            "class TestHodoBridgeHandler:\n"
            "    def test_version(self):\n"
            "        self.assertEqual(HodoBridgeHandler.BRIDGE_VERSION, '1.13.43')\n",
            encoding="utf-8",
        )
        adv = self.guard.inspect_lockstep_semver(["tasks/docs/CHANGELOG.md", "chatx/manifest.json"])
        self.assertIsNotNone(adv)
        assert adv is not None
        self.assertEqual(adv["code"], PreflightReleaseAndSymbolGuard.LOCKSTEP_WARNING_CODE)
        self.assertTrue("chatx/tests/javascript/mxy/chatx/TestGemxConfig.js" in adv["test_suites"])
        self.assertTrue("tasks/tests/python/mxy/tasks/TestHodoBridgeHandler.py" in adv["test_suites"])
        joined = "\n".join(adv["assertions"])
        self.assertTrue("manifest.version" in joined)
        self.assertTrue("BRIDGE_VERSION" in joined)
        self.assertIsNone(self.guard.inspect_lockstep_semver(["tasks/lib/python/mxy/tasks/Other.py"]))

    def test_inspect_lockstep_semver_todo(self) -> None:
        """Scope todo-only version triggers to todo tests without TestGemxConfig.js."""
        gemx_test = self.root / "chatx/tests/javascript/mxy/chatx/TestGemxConfig.js"
        gemx_test.parent.mkdir(parents=True, exist_ok=True)
        gemx_test.write_text(
            "test('version parity', () => {\n"
            "  assert.strictEqual(manifest.version, '1.13.49');\n"
            "});\n",
            encoding="utf-8",
        )
        bridge_test = self.root / "tasks/tests/python/mxy/tasks/TestHodoBridgeHandler.py"
        bridge_test.parent.mkdir(parents=True, exist_ok=True)
        bridge_test.write_text(
            "class TestHodoBridgeHandler:\n"
            "    def test_version(self):\n"
            "        self.assertEqual(HodoBridgeHandler.BRIDGE_VERSION, '1.13.49')\n",
            encoding="utf-8",
        )
        adv = self.guard.inspect_lockstep_semver(["tasks/project.json"])
        self.assertIsNotNone(adv)
        assert adv is not None
        self.assertEqual(adv["projects"], ["tasks"])
        self.assertTrue("tasks/tests/python/mxy/tasks/TestHodoBridgeHandler.py" in adv["test_suites"])
        self.assertFalse("chatx/tests/javascript/mxy/chatx/TestGemxConfig.js" in adv["test_suites"])

    def test_inspect_lockstep_semver_gemx(self) -> None:
        """Scope gemx-only version triggers to gemx tests without TestHodoBridgeHandler.py."""
        gemx_test = self.root / "chatx/tests/javascript/mxy/chatx/TestGemxConfig.js"
        gemx_test.parent.mkdir(parents=True, exist_ok=True)
        gemx_test.write_text(
            "test('version parity', () => {\n"
            "  assert.strictEqual(manifest.version, '1.13.49');\n"
            "});\n",
            encoding="utf-8",
        )
        bridge_test = self.root / "tasks/tests/python/mxy/tasks/TestHodoBridgeHandler.py"
        bridge_test.parent.mkdir(parents=True, exist_ok=True)
        bridge_test.write_text(
            "class TestHodoBridgeHandler:\n"
            "    def test_version(self):\n"
            "        self.assertEqual(HodoBridgeHandler.BRIDGE_VERSION, '1.13.49')\n",
            encoding="utf-8",
        )
        adv = self.guard.inspect_lockstep_semver(["chatx/manifest.json"])
        self.assertIsNotNone(adv)
        assert adv is not None
        self.assertEqual(adv["projects"], ["chatx"])
        self.assertTrue("chatx/tests/javascript/mxy/chatx/TestGemxConfig.js" in adv["test_suites"])
        self.assertFalse("tasks/tests/python/mxy/tasks/TestHodoBridgeHandler.py" in adv["test_suites"])

    def test_inspect_symbol_retention_ledger(self) -> None:
        """Warn when symbols in current batch expected_files are named in later ledger batches."""
        mod_rel = "tasks/lib/python/mxy/tasks/CoreHelper.py"
        mod_p = self.root / mod_rel
        mod_p.parent.mkdir(parents=True, exist_ok=True)
        mod_p.write_text(
            "class CoreHelper:\n"
            "    DEFAULT_CAP = 42\n"
            "    def compute_digest(self, data):\n"
            "        return data\n"
            "    def unused_legacy_fn(self):\n"
            "        return None\n",
            encoding="utf-8",
        )
        store = SprintStateLedger(self.paths)
        store.register_or_update_sprint(
            {
                "sprint_id": "SYM-GUARD-1",
                "title": "Symbol Guard Test",
                "target_projects": ["tasks"],
                "batches": [
                    {
                        "id": "B1",
                        "title": "Refactor CoreHelper",
                        "gear": "MED",
                        "expected_files": [mod_rel],
                        "run_tests": True,
                        "prompt": "Clean up CoreHelper.",
                    },
                    {
                        "id": "B2",
                        "title": "Wire compute_digest into caller",
                        "gear": "HIGH",
                        "expected_files": ["tasks/lib/python/mxy/tasks/Caller.py"],
                        "run_tests": True,
                        "prompt": "Invoke CoreHelper.compute_digest and read DEFAULT_CAP.",
                    },
                ],
            },
            chat_scope="/u/1/app/symguard",
        )
        warns = self.guard.inspect_symbol_retention(
            [mod_rel], sprint_id="SYM-GUARD-1", batch_id="B1"
        )
        syms = {w["symbol"] for w in warns}
        self.assertTrue("CoreHelper" in syms)
        self.assertTrue("compute_digest" in syms)
        self.assertTrue("DEFAULT_CAP" in syms)
        self.assertFalse("unused_legacy_fn" in syms)
        self.assertEqual(warns[0]["code"], PreflightReleaseAndSymbolGuard.SYMBOL_WARNING_CODE)
        self.assertEqual(warns[0]["remaining_batch_ids"], ["B2"])

    def test_inspect_symbol_retention_explicit(self) -> None:
        """Accept explicit remaining_batches without requiring an active sprint ledger."""
        mod_rel = "tasks/lib/python/mxy/tasks/Widget.py"
        mod_p = self.root / mod_rel
        mod_p.parent.mkdir(parents=True, exist_ok=True)
        mod_p.write_text("class Widget:\n    def render_table(self):\n        pass\n", encoding="utf-8")
        warns = self.guard.inspect_symbol_retention(
            [mod_rel],
            remaining_batches=[
                {"id": "B9", "status": "PENDING", "title": "Use render_table", "prompt": "Call Widget.render_table"},
                {"id": "B8", "status": "DONE", "title": "Already done", "prompt": "Old Widget"},
            ],
        )
        by_sym = {w["symbol"]: w["remaining_batch_ids"] for w in warns}
        self.assertEqual(by_sym.get("Widget"), ["B9"])
        self.assertEqual(by_sym.get("render_table"), ["B9"])

    def test_format_markdown(self) -> None:
        """Render zero-backtick Markdown for lockstep semver and cross-batch symbol guards."""
        md = PreflightReleaseAndSymbolGuard.format_markdown(
            {
                "code": PreflightReleaseAndSymbolGuard.LOCKSTEP_WARNING_CODE,
                "message": "Keep versions aligned.",
                "assertions": ["tasks/tests/TestHodoBridgeHandler.py:L10: assertEqual(v, '1.0')"],
            },
            [
                {
                    "code": PreflightReleaseAndSymbolGuard.SYMBOL_WARNING_CODE,
                    "message": "Retain Foo in tasks/lib/Foo.py.",
                }
            ],
        )
        self.assertFalse("`" in md)
        self.assertTrue("### Lockstep Semver Version Guard" in md)
        self.assertTrue("### Cross-Batch Symbol Deletion Guard" in md)
        self.assertTrue("Retain Foo" in md)

    def test_flow_oo_compliance(self) -> None:
        """Verify PreflightReleaseAndSymbolGuard passes OO and OrwStyle checks."""
        src_p = PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "PreflightReleaseAndSymbolGuard.py"
        self.assertEqual(OoGranularityVerifier(PROJECTS_ROOT).verify_file(src_p), [])
        self.assertEqual(OrwStyleVerifier(PROJECTS_ROOT).verify_file(src_p), [])


if __name__ == "__main__":
    unittest.main()
