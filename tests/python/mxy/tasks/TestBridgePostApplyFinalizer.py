"""Unit tests for mxy.tasks.BridgePostApplyFinalizer vendor sync, symbol timings, & OO bounds."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB_PYTHON = PROJECTS_ROOT / "core" / "lib" / "python"
for _lib in (LIB_PYTHON, COMMON_LIB_PYTHON):
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy.tasks.AddendumNumberer import AddendumNumberer  # noqa: E402
from mxy.tasks.AtomicFileStager import AtomicFileStager  # noqa: E402
from mxy.tasks.BridgeDiagnosticsAndProbeRoutes import BridgeDiagnosticsAndProbeRoutes  # noqa: E402
from mxy.tasks.BridgePostApplyFinalizer import BridgePostApplyFinalizer  # noqa: E402
from mxy.tasks.CodeValidator import CodeValidator  # noqa: E402
from mxy.tasks.FileAttributionLedger import FileAttributionLedger  # noqa: E402
from mxy.tasks.InterfaceGenerator import InterfaceGenerator  # noqa: E402
from mxy.tasks.LedgerApplier import LedgerApplier  # noqa: E402
from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.SprintStateLedger import SprintStateLedger  # noqa: E402
from mxy.tasks.TodoDagScheduler import TodoDagScheduler  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class _RecordingBridgeStub:
    """Bridge class double capturing post-apply test target and changed_files invocations."""

    called_targets: List[List[str]] = []
    called_kwargs: List[Dict[str, Any]] = []

    @classmethod
    def run_tests_for_projects(
        cls, _paths: WorkspacePaths, target_projects: List[str], **kwargs: Any
    ) -> Dict[str, Any]:
        cls.called_targets.append(list(target_projects))
        cls.called_kwargs.append(dict(kwargs))
        return {"ran": True, "ok": True, "projects": list(target_projects)}


class _LegacyNarrowBridgeStub:
    """Bridge stub lacking changed_files or **kwargs to verify signature guard."""

    @classmethod
    def run_tests_for_projects(
        cls,
        _paths: WorkspacePaths,
        target_projects: List[str],
        verbose: bool = False,
        origin_session_id: Any = None,
        origin_tab_id: Any = None,
        origin_chat_scope: Any = None,
    ) -> Dict[str, Any]:
        return {"ran": True, "ok": True, "projects": list(target_projects), "verbose": verbose}


class TestBridgePostApplyFinalizer(unittest.TestCase):
    """Verifies vendor auto-sync, incremental test forwarding, TODO mtime cache, and OO bounds."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for proj in ("core", "alpha", "chatx", "audio", "compactorx", "tasks"):
            for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                (self.root / proj / sub).mkdir(parents=True, exist_ok=True)
        (self.root / "hcip" / "data" / "tasks").mkdir(parents=True, exist_ok=True)
        (self.root / "hcip" / "data" / "tasks" / "hcip_todo_v11.md").write_text(
            "- [ ] **[T-01]** Ship feature\n", encoding="utf-8"
        )
        self.paths = WorkspacePaths(projects_root=self.root)
        self.paths.ensure_dirs()
        _RecordingBridgeStub.called_targets = []
        _RecordingBridgeStub.called_kwargs = []
        setattr(BridgePostApplyFinalizer, "_todo_open_tasks_cache", {})

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_finalize_post_apply_records_symbol_ms(self) -> None:
        untouched_mod = self.root / "tasks" / "lib" / "python" / "mxy" / "tasks" / "Untouched.py"
        untouched_mod.parent.mkdir(parents=True, exist_ok=True)
        untouched_mod.write_text("class Untouched:\n    pass\n", encoding="utf-8")

        common_mod = self.root / "core" / "lib" / "javascript" / "mxy" / "core" / "Util.js"
        common_mod.parent.mkdir(parents=True, exist_ok=True)
        common_mod.write_text("export class Util { static ok() { return 1; } }\n", encoding="utf-8")

        vendor_cfg = {
            "sourceDir": "core/lib/javascript/mxy/core",
            "targets": [
                {
                    "project": "alpha",
                    "destDir": "alpha/lib/javascript/mxy/core",
                    "modules": ["Util.js"],
                }
            ],
        }
        (self.root / "core" / "data" / "vendor_targets.json").write_text(
            json.dumps(vendor_cfg, indent=2) + "\n", encoding="utf-8"
        )
        prompt_file = self.root / "config" / "prompts" / "compactorx_overflow_continue.md"
        prompt_file.parent.mkdir(parents=True, exist_ok=True)
        prompt_file.write_text("# Overflow\n\nContinue.\n", encoding="utf-8")

        validator = CodeValidator()
        scheduler = TodoDagScheduler(validator)
        stager = AtomicFileStager(self.paths, validator)
        applier = LedgerApplier(self.paths, stager, AddendumNumberer(), scheduler, validator)
        indexer = InterfaceGenerator(self.root)
        targets = self.paths.resolve_targets()
        timings: Dict[str, int] = {}

        res = BridgePostApplyFinalizer.finalize_post_apply(
            paths=self.paths,
            targets=targets,
            active_ver=11,
            counts={"FILE": 2},
            written_rels=[
                "core/lib/javascript/mxy/core/Util.js",
                "config/prompts/compactorx_overflow_continue.md",
            ],
            attach_directives=[],
            scheduler=scheduler,
            applier=applier,
            indexer=indexer,
            run_tests=True,
            phase_timings=timings,
            bridge_cls=_RecordingBridgeStub,
        )
        self.assertTrue(res["ok"])
        self.assertIn("alpha/lib/javascript/mxy/core/Util.js", res["written_files"])
        self.assertEqual(res["open_tasks"], 1)
        self.assertTrue((self.paths.domain_todo_dir / "hcip_todo_dashboard.html").is_file())
        self.assertTrue((self.paths.domain_todo_dir / "hcip_todos.ics").is_file())
        self.assertEqual(len(_RecordingBridgeStub.called_targets), 1)
        self.assertIn("core", _RecordingBridgeStub.called_targets[0])
        self.assertEqual(
            _RecordingBridgeStub.called_kwargs[0]["changed_files"],
            res["written_files"],
        )
        self.assertIn("symbol_index_ms", timings)
        self.assertGreaterEqual(timings["symbol_index_ms"], 0)
        self.assertIn("interface_inventory_ms", timings)

        sym_files = json.loads(self.paths.symbol_index_path.read_text(encoding="utf-8"))["files"]
        self.assertIn("core/lib/javascript/mxy/core/Util.js", sym_files)
        self.assertIn("alpha/lib/javascript/mxy/core/Util.js", sym_files)
        self.assertNotIn("tasks/lib/python/mxy/tasks/Untouched.py", sym_files)

    def test_collect_projects_to_sync_all_vendors(self) -> None:
        src_dir = self.root / "core" / "lib" / "javascript" / "mxy" / "core"
        src_dir.mkdir(parents=True, exist_ok=True)
        (src_dir / "Util.js").write_text("export const V = 2;\n", encoding="utf-8")
        targets_cfg = {
            "sourceDir": "core/lib/javascript/mxy/core",
            "targets": [
                {"project": p, "destDir": f"{p}/lib/javascript/mxy/core", "modules": ["Util.js"]}
                for p in ("chatx", "audio", "compactorx")
            ],
        }
        (self.root / "core" / "data" / "vendor_targets.json").write_text(
            json.dumps(targets_cfg), encoding="utf-8"
        )
        for proj in ("chatx", "audio", "compactorx"):
            dest_mod = self.root / proj / "lib" / "javascript" / "mxy" / "core" / "Util.js"
            dest_mod.parent.mkdir(parents=True, exist_ok=True)
            dest_mod.write_text("export const V = 1;\n", encoding="utf-8")

        selected = BridgePostApplyFinalizer._collect_projects_to_sync(
            self.paths,
            src_dir,
            targets_cfg,
            ["core/lib/javascript/mxy/core/Util.js"],
            sync_common_targets=None,
        )
        self.assertEqual(selected, ["chatx", "audio", "compactorx"])

        pinned = BridgePostApplyFinalizer._collect_projects_to_sync(
            self.paths,
            src_dir,
            targets_cfg,
            ["core/lib/javascript/mxy/core/Util.js"],
            sync_common_targets=["chatx"],
        )
        self.assertEqual(pinned, ["chatx"])

        synced_rels = BridgePostApplyFinalizer.auto_sync_common_vendors(
            self.paths, ["core/lib/javascript/mxy/core/Util.js"], sync_common_targets=None
        )
        for proj in ("chatx", "audio", "compactorx"):
            self.assertIn(f"{proj}/lib/javascript/mxy/core/Util.js", synced_rels)

    def test_auto_sync_workspace_root_policy(self) -> None:
        """Triggers VendorSyncEngine when core/data/workspace_root_policy.json changes."""
        src_dir = self.root / "core" / "lib" / "javascript" / "mxy" / "core"
        src_dir.mkdir(parents=True, exist_ok=True)
        (src_dir / "Util.js").write_text("export const V = 3;\n", encoding="utf-8")
        targets_cfg = {
            "sourceDir": "core/lib/javascript/mxy/core",
            "targets": [
                {"project": p, "destDir": f"{p}/lib/javascript/mxy/core", "modules": ["Util.js"]}
                for p in ("chatx", "audio", "compactorx")
            ],
        }
        (self.root / "core" / "data" / "vendor_targets.json").write_text(
            json.dumps(targets_cfg), encoding="utf-8"
        )
        for proj in ("chatx", "audio", "compactorx"):
            dest_mod = self.root / proj / "lib" / "javascript" / "mxy" / "core" / "Util.js"
            dest_mod.parent.mkdir(parents=True, exist_ok=True)
            dest_mod.write_text("export const V = 1;\n", encoding="utf-8")

        selected = BridgePostApplyFinalizer._collect_projects_to_sync(
            self.paths,
            src_dir,
            targets_cfg,
            ["core/data/workspace_root_policy.json"],
            sync_common_targets=None,
        )
        self.assertEqual(selected, ["chatx", "audio", "compactorx"])
        synced = BridgePostApplyFinalizer.auto_sync_common_vendors(
            self.paths,
            ["core/data/workspace_root_policy.json"],
            sync_common_targets=None,
        )
        self.assertEqual(len(synced), 3)

    def test_maybe_run_post_apply_tests_incremental(self) -> None:
        eff_files = ["tasks/lib/python/mxy/tasks/CodeValidator.py"]
        with patch.object(
            BridgeDiagnosticsAndProbeRoutes,
            "run_tests_for_projects",
            return_value={"ran": True, "ok": True},
        ) as mock_run:
            res = BridgePostApplyFinalizer._maybe_run_post_apply_tests(
                paths=self.paths,
                touched_projects=["todo"],
                eff_written=eff_files,
                eff_pending_parts=[],
                run_tests=True,
                is_verbose=False,
                route_label="/ingest",
                origin_session_id="s1",
                origin_tab_id=7,
                origin_chat_scope="/app/abc",
                bridge_cls=None,
            )
            self.assertEqual(res, {"ran": True, "ok": True})
            mock_run.assert_called_once()
            self.assertEqual(mock_run.call_args.kwargs["changed_files"], eff_files)

        legacy_res = BridgePostApplyFinalizer._maybe_run_post_apply_tests(
            paths=self.paths,
            touched_projects=["todo"],
            eff_written=eff_files,
            eff_pending_parts=[],
            run_tests=True,
            is_verbose=True,
            route_label="/ingest",
            origin_session_id=None,
            origin_tab_id=None,
            origin_chat_scope=None,
            bridge_cls=_LegacyNarrowBridgeStub,
        )
        self.assertTrue(legacy_res["ok"])

    def test_update_todos_skips_fresh_dashboard(self) -> None:
        validator = CodeValidator()
        scheduler = TodoDagScheduler(validator)
        stager = AtomicFileStager(self.paths, validator)
        applier = LedgerApplier(self.paths, stager, AddendumNumberer(), scheduler, validator)
        targets = self.paths.resolve_targets()

        open_1, _ = BridgePostApplyFinalizer._update_todos_and_rfq_drafts(
            self.paths, targets, {"FILE": 1}, ["tasks/lib/a.py"], scheduler, applier, False
        )
        self.assertEqual(open_1, 1)

        with patch.object(scheduler, "parse_todos_file", wraps=scheduler.parse_todos_file) as spy:
            open_2, _ = BridgePostApplyFinalizer._update_todos_and_rfq_drafts(
                self.paths, targets, {"FILE": 1}, ["tasks/lib/b.py"], scheduler, applier, False
            )
            self.assertEqual(open_2, 1)
            self.assertEqual(spy.call_count, 0)

        targets["TODO"].write_text(
            "- [ ] **[T-01]** Ship feature\n- [ ] **[T-02]** Second task\n",
            encoding="utf-8",
        )
        dash_p = self.paths.domain_todo_dir / "hcip_todo_dashboard.html"
        future_ns = dash_p.stat().st_mtime_ns + 10_000_000
        os.utime(targets["TODO"], ns=(future_ns, future_ns))

        open_3, _ = BridgePostApplyFinalizer._update_todos_and_rfq_drafts(
            self.paths, targets, {"FILE": 1}, ["tasks/lib/c.py"], scheduler, applier, False
        )
        self.assertEqual(open_3, 2)

    def test_finalize_post_apply_bumps_ws_gen(self) -> None:
        from mxy.tasks.BridgeConcurrencyCoordinator import BridgeConcurrencyCoordinator

        targets = self.paths.resolve_targets()
        mod_p = self.root / "alpha" / "lib" / "item.py"
        mod_p.write_text('"""Item."""\nx = 1\n', encoding="utf-8")

        BridgeConcurrencyCoordinator.reset_state()
        before_gen = BridgeConcurrencyCoordinator._state_box()["_ws_gen"]
        validator = CodeValidator()
        scheduler = TodoDagScheduler(validator)
        stager = AtomicFileStager(self.paths, validator)
        applier = LedgerApplier(self.paths, stager, AddendumNumberer(), scheduler, validator)
        indexer = InterfaceGenerator(self.root)

        res = BridgePostApplyFinalizer.finalize_post_apply(
            paths=self.paths,
            targets=targets,
            active_ver=11,
            counts={"FILE": 1},
            written_rels=["alpha/lib/item.py"],
            attach_directives=[],
            scheduler=scheduler,
            applier=applier,
            indexer=indexer,
        )
        self.assertTrue(res["ok"])
        after_gen = BridgeConcurrencyCoordinator._state_box()["_ws_gen"]
        self.assertGreater(after_gen, before_gen)

    def test_defer_workspace_interface_until_stage4(self) -> None:
        """Verify intermediate sprint batches defer WORKSPACE_INTERFACE.md until Stage-4 or non-sprint."""
        from mxy.tasks.SprintStateLedger import SprintStateLedger

        indexer = InterfaceGenerator(self.root)
        alpha_mod = self.root / "alpha" / "lib" / "python" / "mxy" / "alpha" / "Widget.py"
        alpha_mod.parent.mkdir(parents=True, exist_ok=True)
        alpha_mod.write_text("class Widget:\n    def v1(self) -> int:\n        return 1\n", encoding="utf-8")
        ws_iface_p = indexer.generate_workspace_interface(["alpha", "todo"])
        self.assertIn("v1(", ws_iface_p.read_text(encoding="utf-8"))

        store = SprintStateLedger(self.paths)
        manifest = {
            "sprint_id": "P2-DEFER-TEST",
            "title": "Defer Stitching Test",
            "target_projects": ["alpha", "tasks"],
            "batches": [
                {"id": "B1", "title": "Step 1", "gear": "MED", "expected_files": ["alpha/lib/python/mxy/alpha/Widget.py"], "prompt": "B1"},
                {"id": "B2", "title": "Step 2", "gear": "MED", "expected_files": ["tasks/lib/python/mxy/tasks/Other.py"], "prompt": "B2"},
            ],
        }
        store.register_or_update_sprint(
            manifest, session_id="gemx:77", tab_id=77, chat_scope="/app/sp_defer"
        )

        validator = CodeValidator()
        scheduler = TodoDagScheduler(validator)
        stager = AtomicFileStager(self.paths, validator)
        applier = LedgerApplier(self.paths, stager, AddendumNumberer(), scheduler, validator)
        targets = self.paths.resolve_targets()

        alpha_mod.write_text("class Widget:\n    def v2_mid_sprint(self) -> int:\n        return 2\n", encoding="utf-8")
        res_mid = BridgePostApplyFinalizer.finalize_post_apply(
            paths=self.paths,
            targets=targets,
            active_ver=11,
            counts={"FILE": 1},
            written_rels=["alpha/lib/python/mxy/alpha/Widget.py"],
            attach_directives=[],
            scheduler=scheduler,
            applier=applier,
            indexer=indexer,
            origin_session_id="gemx:77",
            origin_tab_id=77,
            origin_chat_scope="/app/sp_defer",
        )
        self.assertTrue(res_mid["workspace_interface_deferred"])
        self.assertIn(
            "v2_mid_sprint",
            (self.root / "alpha" / "docs" / "INTERFACE.md").read_text(encoding="utf-8"),
        )
        self.assertNotIn("v2_mid_sprint", ws_iface_p.read_text(encoding="utf-8"))

        # Unscoped / non-sprint ingest stitches WORKSPACE_INTERFACE.md immediately
        alpha_mod.write_text("class Widget:\n    def v3_nonsprint(self) -> int:\n        return 3\n", encoding="utf-8")
        res_non_sprint = BridgePostApplyFinalizer.finalize_post_apply(
            paths=self.paths,
            targets=targets,
            active_ver=11,
            counts={"FILE": 1},
            written_rels=["alpha/lib/python/mxy/alpha/Widget.py"],
            attach_directives=[],
            scheduler=scheduler,
            applier=applier,
            indexer=indexer,
            origin_chat_scope="/app/unrelated_chat",
        )
        self.assertFalse(res_non_sprint["workspace_interface_deferred"])
        self.assertIn("v3_nonsprint", ws_iface_p.read_text(encoding="utf-8"))

        # Once all sprint batches are DONE (Stage-4), sprint-scoped ingest stitches WORKSPACE_INTERFACE.md
        store.mutate_batch("P2-DEFER-TEST", "mark_done", "B1")
        store.mutate_batch("P2-DEFER-TEST", "mark_done", "B2")
        alpha_mod.write_text("class Widget:\n    def v4_stage4(self) -> int:\n        return 4\n", encoding="utf-8")
        res_stage4 = BridgePostApplyFinalizer.finalize_post_apply(
            paths=self.paths,
            targets=targets,
            active_ver=11,
            counts={"FILE": 1},
            written_rels=["alpha/lib/python/mxy/alpha/Widget.py"],
            attach_directives=[],
            scheduler=scheduler,
            applier=applier,
            indexer=indexer,
            origin_session_id="gemx:77",
            origin_tab_id=77,
            origin_chat_scope="/app/sp_defer",
        )
        self.assertFalse(res_stage4["workspace_interface_deferred"])
        self.assertIn("v4_stage4", ws_iface_p.read_text(encoding="utf-8"))

    def test_refresh_indexes_generates_cli_docs(self) -> None:
        """Refreshes project docs/CLI.md immediately and WORKSPACE_CLI.md on non-deferred apply."""
        from mxy.tasks.SprintStateLedger import SprintStateLedger

        indexer = InterfaceGenerator(self.root)
        alpha_cli = self.root / "alpha" / "bin" / "alpha_cli.py"
        alpha_cli.write_text(
            '"""Alpha CLI."""\n'
            "import argparse\n\n"
            "def build_parser() -> argparse.ArgumentParser:\n"
            "    p = argparse.ArgumentParser()\n"
            '    p.add_argument("--v1", action="store_true", help="V1.")\n'
            "    return p\n",
            encoding="utf-8",
        )
        ws_cli_p = indexer.generateWorkspaceCli(["alpha", "todo"])
        self.assertTrue("--v1" in ws_cli_p.read_text(encoding="utf-8"))

        store = SprintStateLedger(self.paths)
        manifest = {
            "sprint_id": "CLI-DEFER-TEST",
            "title": "CLI Defer Test",
            "target_projects": ["alpha", "tasks"],
            "batches": [
                {"id": "B1", "title": "Step 1", "gear": "MED", "expected_files": ["alpha/bin/alpha_cli.py"], "prompt": "B1"},
                {"id": "B2", "title": "Step 2", "gear": "MED", "expected_files": ["tasks/bin/other.py"], "prompt": "B2"},
            ],
        }
        store.register_or_update_sprint(
            manifest, session_id="gemx:88", tab_id=88, chat_scope="/app/sp_cli_defer"
        )

        validator = CodeValidator()
        scheduler = TodoDagScheduler(validator)
        stager = AtomicFileStager(self.paths, validator)
        applier = LedgerApplier(self.paths, stager, AddendumNumberer(), scheduler, validator)
        targets = self.paths.resolve_targets()

        alpha_cli.write_text(
            '"""Alpha CLI."""\n'
            "import argparse\n\n"
            "def build_parser() -> argparse.ArgumentParser:\n"
            "    p = argparse.ArgumentParser()\n"
            '    p.add_argument("--v2-flag", action="store_true", help="V2.")\n'
            "    return p\n",
            encoding="utf-8",
        )
        res_mid = BridgePostApplyFinalizer.finalize_post_apply(
            paths=self.paths,
            targets=targets,
            active_ver=11,
            counts={"FILE": 1},
            written_rels=["alpha/bin/alpha_cli.py"],
            attach_directives=[],
            scheduler=scheduler,
            applier=applier,
            indexer=indexer,
            origin_session_id="gemx:88",
            origin_tab_id=88,
            origin_chat_scope="/app/sp_cli_defer",
        )
        self.assertTrue(res_mid["workspace_interface_deferred"])
        proj_cli_txt = (self.root / "alpha" / "docs" / "CLI.md").read_text(encoding="utf-8")
        self.assertTrue("--v2-flag" in proj_cli_txt)
        self.assertTrue("--v2-flag" not in ws_cli_p.read_text(encoding="utf-8"))

        store.mutate_batch("CLI-DEFER-TEST", "mark_done", "B1")
        store.mutate_batch("CLI-DEFER-TEST", "mark_done", "B2")
        res_done = BridgePostApplyFinalizer.finalize_post_apply(
            paths=self.paths,
            targets=targets,
            active_ver=11,
            counts={"FILE": 1},
            written_rels=["alpha/bin/alpha_cli.py"],
            attach_directives=[],
            scheduler=scheduler,
            applier=applier,
            indexer=indexer,
            origin_session_id="gemx:88",
            origin_tab_id=88,
            origin_chat_scope="/app/sp_cli_defer",
        )
        self.assertFalse(res_done["workspace_interface_deferred"])
        ws_after = ws_cli_p.read_text(encoding="utf-8")
        self.assertTrue(
            "--v2-flag" in ws_after,
            f"Missing --v2-flag in {len(ws_after)}B (head={ws_after[:120]!r})",
        )

    def test_finalize_post_apply_attributions_ff(self) -> None:
        """Record sprint_ingest/sync_vendor/auto_indexer and fast-forward baselines."""
        common_mod = self.root / "core" / "lib" / "javascript" / "mxy" / "core" / "Util.js"
        common_mod.parent.mkdir(parents=True, exist_ok=True)
        common_mod.write_text("export class Util { static v() { return 1; } }\n", encoding="utf-8")
        dest_mod = self.root / "chatx" / "lib" / "javascript" / "mxy" / "core" / "Util.js"
        dest_mod.parent.mkdir(parents=True, exist_ok=True)
        dest_mod.write_text("export class Util { static v() { return 0; } }\n", encoding="utf-8")
        (self.root / "core" / "data" / "vendor_targets.json").write_text(
            json.dumps(
                {
                    "sourceDir": "core/lib/javascript/mxy/core",
                    "targets": [
                        {
                            "project": "chatx",
                            "destDir": "chatx/lib/javascript/mxy/core",
                            "modules": ["Util.js"],
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )

        store = SprintStateLedger(self.paths)
        rel_src = "core/lib/javascript/mxy/core/Util.js"
        rel_dest = "chatx/lib/javascript/mxy/core/Util.js"
        store.register_or_update_sprint(
            {
                "sprint_id": "SP-ATTR-FF",
                "title": "Attribution Fast Forward",
                "target_projects": ["core", "chatx"],
                "batches": [
                    {"id": "b1", "title": "B1", "expected_files": [rel_src], "prompt": "B1"},
                    {"id": "b2", "title": "B2", "expected_files": [rel_src, rel_dest], "prompt": "B2"},
                ],
            },
            session_id="gemx:61",
            tab_id=61,
            chat_scope="/app/attr61",
        )
        led_before = store.load_ledger("SP-ATTR-FF")
        assert led_before is not None
        b2_base_before = dict(led_before["batches"][1]["baseline_digests"])

        common_mod.write_text("export class Util { static v() { return 2; } }\n", encoding="utf-8")
        validator = CodeValidator()
        scheduler = TodoDagScheduler(validator)
        stager = AtomicFileStager(self.paths, validator)
        applier = LedgerApplier(self.paths, stager, AddendumNumberer(), scheduler, validator)
        indexer = InterfaceGenerator(self.root)

        res = BridgePostApplyFinalizer.finalize_post_apply(
            paths=self.paths,
            targets=self.paths.resolve_targets(),
            active_ver=11,
            counts={"FILE": 1},
            written_rels=[rel_src],
            attach_directives=[],
            scheduler=scheduler,
            applier=applier,
            indexer=indexer,
            origin_session_id="gemx:61",
            origin_tab_id=61,
            origin_chat_scope="/app/attr61",
            sprint_id="SP-ATTR-FF",
            batch_id="b1",
            turn_number=3,
        )
        self.assertTrue(res["ok"])

        attr_ledger = FileAttributionLedger(self.paths)
        src_attr = attr_ledger.get_attribution(rel_src)
        dest_attr = attr_ledger.get_attribution(rel_dest)
        iface_attr = attr_ledger.get_attribution("core/docs/INTERFACE.md")
        assert src_attr is not None and dest_attr is not None and iface_attr is not None
        self.assertEqual(src_attr["writer_kind"], "sprint_ingest")
        self.assertEqual(src_attr["sprint_id"], "SP-ATTR-FF")
        self.assertEqual(src_attr["batch_id"], "b1")
        self.assertEqual(src_attr["turn"], 3)
        self.assertEqual(dest_attr["writer_kind"], "sync_vendor")
        self.assertEqual(iface_attr["writer_kind"], "auto_indexer")

        led_after = store.load_ledger("SP-ATTR-FF")
        assert led_after is not None
        b2_base_after = led_after["batches"][1]["baseline_digests"]
        self.assertNotEqual(b2_base_after[rel_src], b2_base_before[rel_src])
        self.assertEqual(b2_base_after[rel_src], src_attr["sha256"])
        self.assertEqual(b2_base_after[rel_dest], dest_attr["sha256"])

    def test_auto_sync_prompt_catalogs(self) -> None:
        """Auto-compiles MV3 prompts_catalog.json files and stamps sync_prompts."""
        snip_dir = self.root / "config" / "prompts" / "snippets"
        snip_dir.mkdir(parents=True, exist_ok=True)
        (snip_dir / "atom_rule.md").write_text(
            "Use surgical PATCH on files >= 12 KB.", encoding="utf-8"
        )
        flow_rel = "config/prompts/sample_flow.md"
        (self.root / flow_rel).write_text(
            "# Sample\n\n{{SNIPPET:atom_rule}}\n", encoding="utf-8"
        )

        validator = CodeValidator()
        scheduler = TodoDagScheduler(validator)
        stager = AtomicFileStager(self.paths, validator)
        applier = LedgerApplier(
            self.paths, stager, AddendumNumberer(), scheduler, validator
        )
        indexer = InterfaceGenerator(self.root)

        res = BridgePostApplyFinalizer.finalize_post_apply(
            paths=self.paths,
            targets=self.paths.resolve_targets(),
            active_ver=11,
            counts={"FILE": 1},
            written_rels=[flow_rel],
            attach_directives=[],
            scheduler=scheduler,
            applier=applier,
            indexer=indexer,
        )
        self.assertTrue(res["ok"])
        attr_ledger = FileAttributionLedger(self.paths)
        for proj in ("chatx", "audio"):
            cat_rel = f"{proj}/data/prompts_catalog.json"
            self.assertIn(cat_rel, res["written_files"])
            cat_p = self.root / cat_rel
            self.assertTrue(cat_p.is_file())
            parsed = json.loads(cat_p.read_text(encoding="utf-8"))
            self.assertTrue(
                "Use surgical PATCH" in parsed["prompts"]["sample_flow"]["content"]
            )
            cat_attr = attr_ledger.get_attribution(cat_rel)
            assert cat_attr is not None
            self.assertEqual(cat_attr["writer_kind"], "sync_prompts")

    def test_satisfies_oo_granularity_bounds(self) -> None:
        verifier = OoGranularityVerifier(PROJECTS_ROOT)
        for mod_name in ("BridgePostApplyFinalizer.py", "BridgeVendorAndIndexSyncer.py"):
            src_path = PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / mod_name
            violations = verifier.inspect_python_file(
                f"tasks/lib/python/mxy/tasks/{mod_name}",
                src_path.read_text(encoding="utf-8"),
            )
            self.assertEqual(violations, [], msg=f"Violations in {mod_name}: {violations}")


if __name__ == "__main__":
    unittest.main()
