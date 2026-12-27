"""Unit tests for mxy.tasks.WorkspaceSessionBroker (commuting patches & compaction gate)."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
if str(LIB_PYTHON) not in sys.path:
    sys.path.insert(0, str(LIB_PYTHON))

from mxy.tasks.SymbolPatchApplier import SymbolPatchApplier  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402
from mxy.tasks.WorkspaceSessionBroker import WorkspaceSessionBroker  # noqa: E402


class TestWorkspaceSessionBroker(unittest.TestCase):
    """Verify session Read/Write sets, vendor expansion, commuting patches, & compaction gate."""

    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp_dir.name).resolve()
        for proj in ("core", "tasks", "chatx", "audio"):
            for sub in ("bin", "data", "docs", "lib", "tests"):
                (self.root / proj / sub).mkdir(parents=True, exist_ok=True)
        (self.root / "AGENTS.md").write_text("# Root Agents Spec\n", encoding="utf-8")
        (self.root / "tasks" / "docs" / "AGENTS.md").write_text(
            "# Todo Agents Constraints\n", encoding="utf-8"
        )
        (self.root / "core" / "data" / "vendor_targets.json").write_text(
            json.dumps(
                {
                    "schemaVersion": 2,
                    "sourceDir": "core/lib/javascript/mxy/core",
                    "targets": [
                        {
                            "project": "chatx",
                            "destDir": "chatx/lib/javascript/mxy/core",
                            "modules": ["chromex/GeminiPageRuntime.js"],
                        },
                        {
                            "project": "audio",
                            "destDir": "audio/lib/javascript/mxy/core",
                            "modules": ["chromex/GeminiPageRuntime.js"],
                        },
                    ],
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        self.paths = WorkspacePaths(projects_root=self.root)
        self.paths.ensure_dirs()
        self.broker = WorkspaceSessionBroker(self.paths)

    def tearDown(self) -> None:
        self.tmp_dir.cleanup()

    def test_vendor_expansion_commuting_symbol_patches_and_persisted_symbol_index(self) -> None:
        expanded = self.broker.expand_write_targets(
            ["core/lib/javascript/mxy/core/chromex/GeminiPageRuntime.js"]
        )
        self.assertEqual(
            expanded,
            [
                "core/lib/javascript/mxy/core/chromex/GeminiPageRuntime.js",
                "chatx/lib/javascript/mxy/core/chromex/GeminiPageRuntime.js",
                "audio/lib/javascript/mxy/core/chromex/GeminiPageRuntime.js",
            ],
        )

        mod_rel = "tasks/lib/python/mxy/tasks/SharedService.py"
        mod_path = self.root / mod_rel
        mod_path.parent.mkdir(parents=True, exist_ok=True)
        initial_src = (
            "class SharedService:\n"
            "    def alpha(self) -> int:\n"
            "        return 1\n\n"
            "    def beta(self) -> int:\n"
            "        return 2\n"
        )
        mod_path.write_text(initial_src, encoding="utf-8")
        initial_sha12 = WorkspaceSessionBroker.compute_sha256_text(initial_src)[:12]

        # Both gemx:101 and openclaw:worker-2 read SharedService.py at initial_src
        self.broker.sync_session(
            session_id="gemx:101",
            read_files=[mod_rel],
            planned_writes=["core/lib/javascript/mxy/core/chromex/GeminiPageRuntime.js"],
        )
        self.broker.sync_session(
            session_id="openclaw:worker-2",
            read_files=[f"{mod_rel}#SharedService.beta"],
        )

        # gemx:101 modifies SharedService.alpha ONLY and commits to disk
        applier = SymbolPatchApplier()
        updated_alpha_src, err = applier.apply_patch(
            initial_src,
            "@@ replace SharedService.alpha\ndef alpha(self) -> int:\n    return 100\n",
            mod_path,
        )
        self.assertIsNone(err)
        assert updated_alpha_src is not None
        mod_path.write_text(updated_alpha_src, encoding="utf-8")
        self.broker.record_committed_writes([mod_rel], writer_session_id="gemx:101")

        # Verify symbol_index.json persisted with 64-hex SHA-256 digests
        self.assertTrue(self.paths.symbol_index_path.is_file())
        reloaded_broker = WorkspaceSessionBroker(self.paths)
        self.assertEqual(reloaded_broker.get_status_summary()["indexed_file_count"], 1)

        # openclaw:worker-2 is flagged stale on whole-file read_set, YET patching disjoint
        # SharedService.beta COMMUTES cleanly even though whole-file base_hashes drifted!
        snap_oc = self.broker.get_session_snapshot("openclaw:worker-2")
        self.assertEqual(snap_oc["stale_files"], [mod_rel])

        disjoint_patch = "@@ replace SharedService.beta\ndef beta(self) -> int:\n    return 200\n"
        commute_conflicts = self.broker.check_write_conflicts(
            session_id="openclaw:worker-2",
            patch_entries=[(mod_rel, mod_path, disjoint_patch)],
            base_hashes={mod_rel: initial_sha12},
        )
        self.assertEqual(commute_conflicts, [])

        # Colliding [PATCH] on SharedService.alpha from openclaw:worker-2 (using old alpha digest) FAILS
        self.broker.sync_session(session_id="gemx:202")
        old_alpha_digests = SymbolPatchApplier.compute_symbol_digests(initial_src, ".py")
        colliding_patch = "@@ replace SharedService.alpha\ndef alpha(self) -> int:\n    return 999\n"
        sym_conflicts = self.broker.check_write_conflicts(
            session_id="gemx:202",
            patch_entries=[(mod_rel, mod_path, colliding_patch)],
            base_hashes={mod_rel: initial_sha12},
            symbol_base_hashes={
                f"{mod_rel}#SharedService.alpha": old_alpha_digests["SharedService.alpha"]
            },
        )
        self.assertEqual(len(sym_conflicts), 1)
        self.assertEqual(sym_conflicts[0]["kind"], "symbol_conflict")
        self.assertEqual(sym_conflicts[0]["symbol"], "SharedService.alpha")

        # Whole-file [FILE] overwrite with stale base_hashes still blocks with file_conflict
        whole_conflicts = self.broker.check_write_conflicts(
            session_id="openclaw:worker-2",
            file_entries=[(mod_rel, mod_path, "class SharedService:\n    pass\n")],
            base_hashes={mod_rel: initial_sha12},
        )
        self.assertEqual(len(whole_conflicts), 1)
        self.assertEqual(whole_conflicts[0]["kind"], "file_conflict")

    def test_post_compaction_pre_write_evidence_gate_and_anchor_recovery_pack(self) -> None:
        from mxy.tasks.SprintStateLedger import SprintStateLedger

        mod_rel = "tasks/lib/python/mxy/tasks/GuardedMod.py"
        mod_path = self.root / mod_rel
        mod_path.parent.mkdir(parents=True, exist_ok=True)
        src = (
            "class GuardedMod:\n"
            "    def first(self) -> int:\n"
            "        return 1\n\n"
            "    def second(self) -> int:\n"
            "        return 2\n"
        )
        mod_path.write_text(src, encoding="utf-8")

        SprintStateLedger(self.paths).register_or_update_sprint(
            { "sprint_id": "sprint-compact-guard", "title": "Compaction Survival Test",
            "target_projects": ["tasks"], "batches": [ { "id": "1", "title": "Patch GuardedMod",
            "expected_files": [mod_rel], "run_tests": True, } ], }, session_id="gemx:55"
        )

        # Turn 1 (uncompacted): session reads GuardedMod.py -> writes allowed
        self.broker.sync_session(
            session_id="gemx:55",
            sprint_id="sprint-compact-guard",
            turn_count=1,
            compacted=False,
            read_files=[mod_rel],
        )
        pre_gate = self.broker.evaluate_pre_write_evidence_gate(
            session_id="gemx:55",
            patch_entries=[
                (
                    mod_rel,
                    mod_path,
                    "@@ replace GuardedMod.first\ndef first(self) -> int:\n    return 10\n",
                )
            ],
        )
        self.assertTrue(pre_gate["allowed"])

        # Turn 9: session compacts! Pre-compaction read evidence is now from epoch 0 (< epoch 1)
        self.broker.sync_session(
            session_id="gemx:55",
            turn_count=9,
            compacted=True,
            compacted_at_turn=9,
        )

        # Creating a brand-new file after compaction is allowed
        new_rel = "tasks/lib/python/mxy/tasks/BrandNew.py"
        new_gate = self.broker.evaluate_pre_write_evidence_gate(
            session_id="gemx:55",
            file_entries=[(new_rel, self.root / new_rel, "X = 1\n")],
        )
        self.assertTrue(new_gate["allowed"])

        # Blind [PATCH] on existing GuardedMod.first after compaction is REJECTED with 409 spec
        stale_gate = self.broker.evaluate_pre_write_evidence_gate(
            session_id="gemx:55",
            patch_entries=[
                (
                    mod_rel,
                    mod_path,
                    "@@ replace GuardedMod.first\ndef first(self) -> int:\n    return 10\n",
                )
            ],
        )
        self.assertFalse(stale_gate["allowed"])
        self.assertEqual(stale_gate["error_code"], "COMPACTION_STALE_CONTEXT")
        self.assertEqual(stale_gate["missing_slices"], [f"{mod_rel}#GuardedMod.first"])
        pack = stale_gate["recovery_pack"]
        self.assertIn("AGENTS.md", pack["anchor_files"])
        self.assertIn("tasks/docs/AGENTS.md", pack["anchor_files"])
        self.assertEqual(pack["active_sprint_summary"]["sprint_id"], "sprint-compact-guard")
        self.assertLessEqual(pack["estimated_bytes"], WorkspaceSessionBroker.ANCHOR_PACK_MAX_BYTES)

        # Re-reading exact #Symbol slice post-compaction satisfies the gate for that symbol!
        self.broker.record_reads("gemx:55", [f"{mod_rel}#GuardedMod.first"])
        fresh_slice_gate = self.broker.evaluate_pre_write_evidence_gate(
            session_id="gemx:55",
            patch_entries=[
                (
                    mod_rel,
                    mod_path,
                    "@@ replace GuardedMod.first\ndef first(self) -> int:\n    return 10\n",
                )
            ],
        )
        self.assertTrue(fresh_slice_gate["allowed"])

        # Whole-file [FILE] overwrite still requires full_file_read (not just a single method slice)
        overwrite_gate = self.broker.evaluate_pre_write_evidence_gate(
            session_id="gemx:55",
            file_entries=[(mod_rel, mod_path, "class GuardedMod:\n    pass\n")],
        )
        self.assertFalse(overwrite_gate["allowed"])
        self.assertEqual(overwrite_gate["missing_slices"], [mod_rel])

        self.assertTrue(self.broker.remove_session("gemx:55"))
        self.assertFalse(self.broker.get_session_snapshot("gemx:55")["exists"])

    def test_commuting_markdown_section_patches_and_compaction_evidence_gate(self) -> None:
        md_rel = "tasks/docs/SHARED_SPEC.md"
        md_abs = self.root / md_rel
        md_abs.parent.mkdir(parents=True, exist_ok=True)
        md_abs.write_text(
            "# Shared Spec\n\nIntro line.\n\n## Section A\n\nAlpha v1.\n\n## Section B\n\nBeta v1.\n",
            encoding="utf-8",
        )
        self.broker.record_reads("gemx:10", [md_rel])
        self.broker.record_reads("gemx:20", [md_rel])

        updated_a = (
            "# Shared Spec\n\nIntro line.\n\n## Section A\n\nAlpha v2.\n\n## Section B\n\nBeta v1.\n"
        )
        md_abs.write_text(updated_a, encoding="utf-8")
        self.broker.record_committed_writes([md_rel], writer_session_id="gemx:10")

        disjoint_b = "@@ replace Shared Spec >> Section B\n## Section B\n\nBeta v2.\n"
        self.assertEqual(
            self.broker.check_write_conflicts("gemx:20", patch_entries=[(md_rel, md_abs, disjoint_b)]),
            [],
        )

        colliding_a = "@@ replace Shared Spec >> Section A\n## Section A\n\nAlpha v3.\n"
        conflicts_a = self.broker.check_write_conflicts(
            "gemx:20", patch_entries=[(md_rel, md_abs, colliding_a)]
        )
        self.assertEqual(len(conflicts_a), 1)
        self.assertEqual(conflicts_a[0]["kind"], "symbol_conflict")
        self.assertEqual(conflicts_a[0]["symbol"], "Shared Spec >> Section A")

        colliding_root = "@@ replace Shared Spec\n# Shared Spec\n\nWhole doc.\n"
        conflicts_root = self.broker.check_write_conflicts(
            "gemx:20", patch_entries=[(md_rel, md_abs, colliding_root)]
        )
        self.assertEqual(len(conflicts_root), 1)

        self.broker.sync_session(session_id="gemx:20", compacted=True, compacted_at_turn=8)
        blocked = self.broker.evaluate_pre_write_evidence_gate(
            "gemx:20", patch_entries=[(md_rel, md_abs, disjoint_b)]
        )
        self.assertFalse(blocked["allowed"])
        self.assertIn(f"{md_rel}#Shared Spec >> Section B", blocked["missing_slices"])

        self.broker.record_reads("gemx:20", [f"{md_rel}#Shared Spec"])
        allowed = self.broker.evaluate_pre_write_evidence_gate(
            "gemx:20", patch_entries=[(md_rel, md_abs, disjoint_b)]
        )
        self.assertTrue(allowed["allowed"])

    def test_sync_session_same_scope_pause_reset(self) -> None:
        mod_rel = "tasks/lib/python/mxy/tasks/PauseResetMod.py"
        mod_path = self.root / mod_rel
        mod_path.parent.mkdir(parents=True, exist_ok=True)
        mod_path.write_text(
            "class PauseResetMod:\n    def run(self) -> int:\n        return 1\n",
            encoding="utf-8",
        )
        self.broker.sync_session(
            session_id="gemx:88",
            chat_scope="/app/chat_pause_reset",
            turn_count=1,
            compacted=False,
            read_files=[mod_rel],
        )
        compacted_snap = self.broker.sync_session(
            session_id="gemx:88",
            chat_scope="/app/chat_pause_reset",
            turn_count=5,
            compacted=True,
            compacted_at_turn=5,
        )
        self.assertTrue(compacted_snap["compacted"])
        self.assertEqual(compacted_snap["compacted_at_turn"], 5)

        patch_body = "@@ replace PauseResetMod.run\ndef run(self) -> int:\n    return 2\n"
        blocked_gate = self.broker.evaluate_pre_write_evidence_gate(
            session_id="gemx:88",
            patch_entries=[(mod_rel, mod_path, patch_body)],
        )
        self.assertFalse(blocked_gate["allowed"])

        cleared_snap = self.broker.sync_session(
            session_id="gemx:88",
            chat_scope="/app/chat_pause_reset",
            compacted=False,
            compacted_at_turn=None,
        )
        self.assertFalse(cleared_snap["compacted"])
        self.assertIsNone(cleared_snap["compacted_at_turn"])

        unblocked_gate = self.broker.evaluate_pre_write_evidence_gate(
            session_id="gemx:88",
            patch_entries=[(mod_rel, mod_path, patch_body)],
        )
        self.assertTrue(unblocked_gate["allowed"])
        self.assertFalse(unblocked_gate["compacted"])

    def test_record_committed_writes_incremental(self) -> None:
        from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier

        untouched_rels = []
        for idx in range(10):
            u_rel = f"tasks/lib/python/mxy/tasks/UntouchedMod{idx}.py"
            u_abs = self.root / u_rel
            u_abs.parent.mkdir(parents=True, exist_ok=True)
            u_abs.write_text(f"class UntouchedMod{idx}:\n    pass\n", encoding="utf-8")
            untouched_rels.append(u_rel)

        seeded_rel = "tasks/lib/python/mxy/tasks/PreIndexedKeep.py"
        seeded_abs = self.root / seeded_rel
        seeded_abs.write_text("class PreIndexedKeep:\n    def keep(self):\n        return 1\n", encoding="utf-8")
        self.broker.refresh_file_symbols(seeded_rel, persist=True)
        with self.broker._lock:
            self.broker._symbol_index[seeded_rel]["sentinel_preserved"] = True
            self.broker._persist_symbol_index_locked()

        up_common = "core/lib/javascript/mxy/core/chromex/GeminiPageRuntime.js"
        gemx_copy = "chatx/lib/javascript/mxy/core/chromex/GeminiPageRuntime.js"
        audiox_copy = "audio/lib/javascript/mxy/core/chromex/GeminiPageRuntime.js"
        for c_rel in (up_common, gemx_copy, audiox_copy):
            c_abs = self.root / c_rel
            c_abs.parent.mkdir(parents=True, exist_ok=True)
            c_abs.write_text("export class GeminiPageRuntime { static boot() { return 1; } }\n", encoding="utf-8")

        written_todo = "tasks/lib/python/mxy/tasks/FastWriteTarget.py"
        w_abs = self.root / written_todo
        w_abs.write_text("class FastWriteTarget:\n    def run(self) -> int:\n        return 7\n", encoding="utf-8")

        res = self.broker.record_committed_writes([written_todo, up_common], writer_session_id="gemx:77")
        self.assertGreaterEqual(res["symbol_index_ms"], 0)
        self.assertEqual(
            res["refreshed_files"],
            [written_todo, up_common, gemx_copy, audiox_copy],
        )

        persisted = json.loads(self.paths.symbol_index_path.read_text(encoding="utf-8"))["files"]
        for u_rel in untouched_rels:
            self.assertNotIn(u_rel, persisted)
        self.assertTrue(persisted[seeded_rel].get("sentinel_preserved"))
        for expected_rel in (written_todo, up_common, gemx_copy, audiox_copy):
            self.assertIn(expected_rel, persisted)

        live_broker_file = PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "WorkspaceSessionBroker.py"
        self.assertEqual(OoGranularityVerifier(PROJECT_ROOT.parent).verify_file(live_broker_file), [])

    def test_cache_served_files_and_auto_merge(self) -> None:
        mod_rel = "tasks/lib/python/mxy/tasks/AutoMergeMod.py"
        mod_abs = self.root / mod_rel
        mod_abs.parent.mkdir(parents=True, exist_ok=True)
        base_src = (
            "class AutoMergeMod:\n"
            "    def compute(self) -> tuple:\n"
            "        top_val = 1\n"
            "        mid_val = 2\n"
            "        keep_val = 3\n"
            "        bot_val = 4\n"
            "        return (top_val, bot_val)\n"
        )
        mod_abs.write_text(base_src, encoding="utf-8")
        cached = self.broker.cache_served_files([mod_rel], source_route="/pack")
        base_sha12 = cached[mod_rel][:12]

        ours_src = base_src.replace("top_val = 1", "top_val = 10")
        mod_abs.write_text(ours_src, encoding="utf-8")

        same_method_disjoint_patch = (
            "@@ replace AutoMergeMod.compute\n"
            "def compute(self) -> tuple:\n"
            "    top_val = 1\n"
            "    mid_val = 2\n"
            "    keep_val = 3\n"
            "    bot_val = 40\n"
            "    return (top_val, bot_val)\n"
        )
        old_digests = SymbolPatchApplier.compute_symbol_digests(base_src, ".py")
        conflicts = self.broker.check_write_conflicts(
            session_id="gemx:301",
            patch_entries=[(mod_rel, mod_abs, same_method_disjoint_patch)],
            base_hashes={mod_rel: base_sha12},
            symbol_base_hashes={f"{mod_rel}#AutoMergeMod.compute": old_digests["AutoMergeMod.compute"]},
        )
        self.assertEqual(conflicts, [])
        merged_txt = self.broker.merger.consume_staged_merge(mod_rel, ours_src)
        self.assertIsNotNone(merged_txt)
        assert merged_txt is not None
        self.assertIn("top_val = 10", merged_txt)
        self.assertIn("bot_val = 40", merged_txt)

        file_theirs = base_src.replace("bot_val = 4", "bot_val = 99")
        file_conflicts = self.broker.check_write_conflicts(
            session_id="gemx:302",
            file_entries=[(mod_rel, mod_abs, file_theirs)],
            base_hashes={mod_rel: base_sha12},
        )
        self.assertEqual(file_conflicts, [])

    def test_check_write_conflicts_idempotent(self) -> None:
        mod_rel = "tasks/lib/python/mxy/tasks/IdemMod.py"
        mod_abs = self.root / mod_rel
        mod_abs.parent.mkdir(parents=True, exist_ok=True)
        base_src = "class IdemMod:\n    def f(self) -> int:\n        return 1\n"
        mod_abs.write_text(base_src, encoding="utf-8")
        base_sha12 = self.broker.cache_served_files([mod_rel], source_route="/read-files")[mod_rel][:12]

        applied_src = "class IdemMod:\n    def f(self) -> int:\n        return 7\n"
        mod_abs.write_text(applied_src, encoding="utf-8")
        old_digests = SymbolPatchApplier.compute_symbol_digests(base_src, ".py")

        patch_same = "@@ replace IdemMod.f\ndef f(self) -> int:\n    return 7\n"
        self.assertEqual(
            self.broker.check_write_conflicts(
                session_id="gemx:401",
                patch_entries=[(mod_rel, mod_abs, patch_same)],
                base_hashes={mod_rel: base_sha12},
                symbol_base_hashes={f"{mod_rel}#IdemMod.f": old_digests["IdemMod.f"]},
            ),
            [],
        )
        self.assertEqual(
            self.broker.check_write_conflicts(
                session_id="gemx:401",
                file_entries=[(mod_rel, mod_abs, applied_src)],
                base_hashes={mod_rel: base_sha12},
            ),
            [],
        )

    def test_clear_batch_claims_done_commutation(self) -> None:
        """Verify DONE batch transitions clear/commute same-scope claims and hashes."""
        from mxy.tasks.SprintStateLedger import SprintStateLedger

        mod_rel = "tasks/lib/python/mxy/tasks/ClaimedSvc.py"
        mod_abs = self.root / mod_rel
        mod_abs.parent.mkdir(parents=True, exist_ok=True)
        base_src = (
            "class ClaimedSvc:\n"
            "    def first(self) -> int:\n"
            "        return 1\n\n"
            "    def second(self) -> int:\n"
            "        return 2\n"
        )
        mod_abs.write_text(base_src, encoding="utf-8")
        turn1_sha12 = WorkspaceSessionBroker.compute_sha256_text(base_src)[:12]
        turn1_syms = SymbolPatchApplier.compute_symbol_digests(base_src, ".py")

        ledger_mgr = SprintStateLedger(self.paths)
        ledger_mgr.register_or_update_sprint(
            {
                "sprint_id": "SPR-CLAIM",
                "title": "Claim Commutation Test",
                "target_projects": ["tasks"],
                "batches": [
                    {"id": "b1", "title": "Batch 1", "expected_files": [mod_rel], "run_tests": True},
                    {"id": "b2", "title": "Batch 2", "expected_files": [mod_rel], "run_tests": True},
                ],
            },
            session_id="gemx:501",
            chat_scope="/app/chat_spr_claim",
        )
        self.broker.sync_session(
            session_id="gemx:501",
            sprint_id="SPR-CLAIM",
            chat_scope="/app/chat_spr_claim",
            batch_id="b1",
            read_files=[mod_rel],
            line_claims={mod_rel: [(1, 4)]},
        )

        # Foreign session colliding on active b1 line range (1..4) is blocked with 409
        patch_first = "@@ replace ClaimedSvc.first\ndef first(self) -> int:\n    return 10\n"
        patch_second = "@@ replace ClaimedSvc.second\ndef second(self) -> int:\n    return 20\n"
        self.broker.sync_session(
            session_id="gemx:999",
            sprint_id="OTHER-SPR",
            chat_scope="/app/other_chat",
        )
        foreign_hit = self.broker.check_write_conflicts(
            session_id="gemx:999",
            patch_entries=[(mod_rel, mod_abs, patch_first)],
        )
        self.assertEqual(len(foreign_hit), 1)
        self.assertEqual(foreign_hit[0]["kind"], "line_range_conflict")

        # Disjoint symbol range (lines 5..6) commutes cleanly for foreign session
        self.assertEqual(
            self.broker.check_write_conflicts(
                session_id="gemx:999",
                patch_entries=[(mod_rel, mod_abs, patch_second)],
            ),
            [],
        )

        # Batch b1 commits edit to ClaimedSvc.first and transitions DONE
        b1_src = base_src.replace("return 1", "return 11")
        mod_abs.write_text(b1_src, encoding="utf-8")
        self.broker.record_committed_writes([mod_rel], writer_session_id="gemx:501")
        self.broker.sync_session(
            session_id="gemx:501",
            sprint_id="SPR-CLAIM",
            chat_scope="/app/chat_spr_claim",
            batch_id="b1",
            batch_status="DONE",
        )

        # Foreign session no longer hits cleared line_range_conflict, though stale hash still 409s
        foreign_stale = self.broker.check_write_conflicts(
            session_id="gemx:999",
            patch_entries=[(mod_rel, mod_abs, patch_first)],
            base_hashes={mod_rel: turn1_sha12},
            symbol_base_hashes={f"{mod_rel}#ClaimedSvc.first": turn1_syms["ClaimedSvc.first"]},
        )
        self.assertTrue(all(c["kind"] != "line_range_conflict" for c in foreign_stale))
        self.assertEqual(len(foreign_stale), 1)

        # Same (sprint_id, chat_scope) on Batch b2 (even after tab rotation gemx:502) commutes cleanly!
        self.broker.sync_session(
            session_id="gemx:502",
            sprint_id="SPR-CLAIM",
            chat_scope="/app/chat_spr_claim",
            batch_id="b2",
        )
        same_scope_b2 = self.broker.check_write_conflicts(
            session_id="gemx:502",
            patch_entries=[(mod_rel, mod_abs, "@@ replace ClaimedSvc.first\ndef first(self) -> int:\n    return 12\n")],
            base_hashes={mod_rel: turn1_sha12},
            symbol_base_hashes={f"{mod_rel}#ClaimedSvc.first": turn1_syms["ClaimedSvc.first"]},
        )
        self.assertEqual(same_scope_b2, [])


if __name__ == "__main__":
    unittest.main()
