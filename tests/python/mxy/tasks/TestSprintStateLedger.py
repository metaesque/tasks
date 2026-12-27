"""Unit tests for headless SprintStateLedger (GemX + OpenClaw portability & SHA-256 sync)."""

import hashlib
import json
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

from mxy.tasks.SprintStateLedger import SprintStateLedger  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class TestSprintStateLedger(unittest.TestCase):
    """Verifies per-sprint JSON persistence, session portability, fast-forward, and mutations."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for proj in ("core", "tasks", "chatx"):
            for req in WorkspacePaths.FORMAL_PROJECT_DIRS:
                (self.root / proj / req).mkdir(parents=True, exist_ok=True)
        self.paths = WorkspacePaths(projects_root=self.root)
        self.paths.ensure_dirs()
        self.ledger_mgr = SprintStateLedger(self.paths)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _sample_manifest(self, sprint_id: str = "sprint-alpha") -> dict:
        return {
            "sprint_id": sprint_id,
            "title": "Alpha Resilience Sprint",
            "target_projects": ["core", "tasks"],
            "context_files": ["tasks/bin/sync_todos.py"],
            "manual_actions": [{"title": "Restart bridge", "command": "hodo-serve", "note": ""}],
            "batches": [
                {
                    "id": "1",
                    "title": "Batch 1",
                    "gear": "MED",
                    "expected_files": ["core/lib/python/mxy/core/ModA.py"],
                    "run_tests": True,
                    "prompt": "Build ModA.",
                },
                {
                    "id": "2",
                    "title": "Batch 2",
                    "gear": "MED",
                    "expected_files": ["tasks/lib/python/mxy/tasks/ModB.py"],
                    "run_tests": True,
                    "prompt": "Build ModB.",
                },
                {
                    "id": "3",
                    "title": "Batch 3",
                    "gear": "MED",
                    "expected_files": ["chatx/lib/javascript/mxy/chatx/ModC.js"],
                    "run_tests": True,
                    "prompt": "Build ModC.",
                },
            ],
        }

    def test_gemx_and_openclaw_session_ids_supersede_same_scope_and_enforce_sha256(self) -> None:
        existing_mod_a = self.root / "core" / "lib" / "python" / "mxy" / "core" / "ModA.py"
        existing_mod_a.parent.mkdir(parents=True, exist_ok=True)
        existing_mod_a.write_text("VAL = 1\n", encoding="utf-8")
        expected_sha = hashlib.sha256(b"VAL = 1\n").hexdigest()

        l1 = self.ledger_mgr.register_or_update_sprint(
            self._sample_manifest("sprint-old"), session_id="gemx:42", tab_id=42,
            chat_scope="/app/chat-xyz", manifest_turn_number=2
        )
        self.assertEqual(l1["session_id"], "gemx:42")
        self.assertEqual(
            l1["batches"][0]["baseline_digests"]["core/lib/python/mxy/core/ModA.py"],
            expected_sha,
        )
        self.assertTrue((self.paths.sprints_dir / "sprint-old.json").is_file())
        self.assertTrue(self.paths.active_sprint_path.is_file())

        # Registering a newer sprint in the same chat_scope marks sprint-old as SUPERSEDED
        l2 = self.ledger_mgr.register_or_update_sprint(
            self._sample_manifest("sprint-new"), session_id="openclaw:agent-7",
            chat_scope="/app/chat-xyz", manifest_turn_number=5
        )
        self.assertEqual(l2["session_id"], "openclaw:agent-7")
        self.assertIn("sprint-old", l2["superseded_sprint_ids"])

        old_reloaded = self.ledger_mgr.load_ledger("sprint-old")
        assert old_reloaded is not None
        self.assertEqual(old_reloaded["status"], "SUPERSEDED")
        self.assertEqual(old_reloaded["superseded_by"], "sprint-new")

        # Unchanged pre-existing file MUST NOT falsely verify Batch 1 before mutation
        rec_unchanged = self.ledger_mgr.reconcile(session_id="openclaw:agent-7")
        self.assertFalse(rec_unchanged["all_expected_verified"])
        self.assertFalse(rec_unchanged["skip_reprompt_run_tests"])
        self.assertEqual(
            rec_unchanged["unchanged_existing_files"], ["core/lib/python/mxy/core/ModA.py"]
        )

    def test_smart_test_only_resume_and_multi_batch_fast_forward(self) -> None:
        self.ledger_mgr.register_or_update_sprint(
            self._sample_manifest("sprint-ff"), session_id="gemx:99", tab_id=99
        )

        # Case A: Single batch promoted externally (e.g. hodo -Q) -> skip_reprompt_run_tests=True
        mod_a = self.root / "core" / "lib" / "python" / "mxy" / "core" / "ModA.py"
        mod_a.parent.mkdir(parents=True, exist_ok=True)
        mod_a.write_text("VAL = 2\n", encoding="utf-8")

        rec_single = self.ledger_mgr.reconcile(sprint_id="sprint-ff")
        self.assertEqual(rec_single["current_batch_index"], 0)
        self.assertTrue(rec_single["all_expected_verified"])
        self.assertTrue(rec_single["skip_reprompt_run_tests"])

        # Passing tests advances current_batch_index to 1 and snapshots Batch 2 baseline
        after_t1 = self.ledger_mgr.record_batch_test_result("sprint-ff", passed=True)
        assert after_t1 is not None
        self.assertEqual(after_t1["current_batch_index"], 1)
        self.assertEqual(after_t1["batches"][0]["status"], "DONE")

        # Case B: User manually completes Batch 2 AND Batch 3 on disk -> fast-forwards Batch 2 to Batch 3!
        mod_b = self.root / "tasks" / "lib" / "python" / "mxy" / "tasks" / "ModB.py"
        mod_c = self.root / "chatx" / "lib" / "javascript" / "mxy" / "chatx" / "ModC.js"
        mod_b.parent.mkdir(parents=True, exist_ok=True)
        mod_c.parent.mkdir(parents=True, exist_ok=True)
        mod_b.write_text("B = True\n", encoding="utf-8")
        mod_c.write_text("export const C = 3;\n", encoding="utf-8")

        rec_ff = self.ledger_mgr.reconcile(sprint_id="sprint-ff")
        self.assertEqual(rec_ff["fast_forwarded_batches"], ["2"])
        self.assertEqual(rec_ff["current_batch_index"], 2)
        self.assertEqual(rec_ff["current_batch_id"], "3")
        self.assertTrue(rec_ff["skip_reprompt_run_tests"])

    def test_start_here_mark_done_skip_batch_and_split_current_mutations(self) -> None:
        self.ledger_mgr.register_or_update_sprint(
            self._sample_manifest("sprint-mut"), session_id="gemx:12"
        )

        # Skip Batch 1 -> advances to Batch 2
        l_skip, err_s = self.ledger_mgr.mutate_batch("sprint-mut", "skip_batch", "1")
        self.assertIsNone(err_s)
        assert l_skip is not None
        self.assertEqual(l_skip["batches"][0]["status"], "SKIPPED")
        self.assertEqual(l_skip["current_batch_index"], 1)

        # Mark Batch 2 Done -> advances to Batch 3
        l_done, err_d = self.ledger_mgr.mutate_batch("sprint-mut", "mark_done", "2")
        self.assertIsNone(err_d)
        assert l_done is not None
        self.assertEqual(l_done["batches"][1]["status"], "DONE")
        self.assertEqual(l_done["current_batch_index"], 2)

        # Start Here on Batch 2 -> resets Batch 2 to IN_PROGRESS and Batch 3 to PENDING
        l_start, err_st = self.ledger_mgr.mutate_batch("sprint-mut", "start_here", "2")
        self.assertIsNone(err_st)
        assert l_start is not None
        self.assertEqual(l_start["current_batch_index"], 1)
        self.assertEqual(l_start["batches"][1]["status"], "IN_PROGRESS")
        self.assertEqual(l_start["batches"][2]["status"], "PENDING")
        for b in l_start["batches"]:
            self.assertTrue(isinstance(b.get("baseline_digests"), dict) and b["baseline_digests"])

        # Dynamic split_current inserts sub-batch 2B cleanly
        l_split = self.ledger_mgr.apply_sprint_update(
            "sprint-mut", { "op": "split_current", "current_batch": { "id": "2A",
            "title": "Batch 2A", "expected_files": ["tasks/lib/python/mxy/tasks/ModB.py"], },
            "insert_batches": [ { "id": "2B", "title": "Batch 2B",
            "expected_files": ["tasks/lib/python/mxy/tasks/ModB2.py"], } ], }
        )
        assert l_split is not None
        self.assertEqual([b["id"] for b in l_split["batches"]], ["1", "2A", "2B", "3"])
        self.assertIn("tasks/lib/python/mxy/tasks/ModB2.py", l_split["batches"][2]["baseline_digests"])

        bad_l, bad_err = self.ledger_mgr.mutate_batch("sprint-mut", "unknown_op", "2A")
        self.assertIsNone(bad_l)
        self.assertIsNotNone(bad_err)
        self.assertIsNone(self.ledger_mgr.sanitize_sprint_id("../escape"))

    def test_pre_existing_files_in_future_batches_never_prematurely_turn_green(self) -> None:
        rel_b1 = "core/lib/python/mxy/core/ModA.py"
        rel_b2 = "tasks/lib/python/mxy/tasks/ModB.py"
        rel_b3 = "chatx/lib/javascript/mxy/chatx/ModC.js"
        rel_b4 = "chatx/lib/javascript/mxy/chatx/ModD.js"
        initial_sources = {
            rel_b1: "A = 1\n",
            rel_b2: "B = 1\n",
            rel_b3: "export const C = 1;\n",
            rel_b4: "export const D = 1;\n",
        }
        for rel, body in initial_sources.items():
            fp = self.root / rel
            fp.parent.mkdir(parents=True, exist_ok=True)
            fp.write_text(body, encoding="utf-8")

        manifest = self._sample_manifest("sprint-no-premature-green")
        manifest["batches"].append(
            {
                "id": "4",
                "title": "Batch 4",
                "gear": "MED",
                "expected_files": [rel_b4],
                "run_tests": True,
                "prompt": "Update ModD.",
            }
        )

        reg = self.ledger_mgr.register_or_update_sprint(manifest, session_id="gemx:77")
        for idx, (rel, body) in enumerate(initial_sources.items()):
            want_sha = hashlib.sha256(body.encode("utf-8")).hexdigest()
            self.assertEqual(reg["batches"][idx]["baseline_digests"][rel], want_sha)
        self.assertEqual(reg["batches"][0]["status"], "IN_PROGRESS")
        for future_i in (1, 2, 3):
            self.assertEqual(reg["batches"][future_i]["status"], "PENDING")
            self.assertIsNone(reg["batches"][future_i]["started_at"])

        # Finish Batch 1 and advance to Batch 2
        (self.root / rel_b1).write_text("A = 2\n", encoding="utf-8")
        rec_b1 = self.ledger_mgr.reconcile(sprint_id="sprint-no-premature-green")
        self.assertEqual(rec_b1["current_batch_index"], 0)
        self.assertEqual(rec_b1["fast_forwarded_batches"], [])
        self.ledger_mgr.record_batch_test_result("sprint-no-premature-green", passed=True)

        # Finish Batch 2 on disk while Batches 3 & 4 remain untouched pre-existing files
        (self.root / rel_b2).write_text("B = 2\n", encoding="utf-8")
        rec_b2 = self.ledger_mgr.reconcile(sprint_id="sprint-no-premature-green")
        self.assertEqual(rec_b2["current_batch_index"], 1)
        self.assertEqual(rec_b2["current_batch_id"], "2")
        self.assertEqual(rec_b2["fast_forwarded_batches"], [])
        self.assertFalse(rec_b2["all_batches_complete"])
        self.assertEqual(rec_b2["ledger"]["batches"][2]["status"], "PENDING")
        self.assertEqual(rec_b2["ledger"]["batches"][3]["status"], "PENDING")

        # Advance past Batch 2 -> Batch 3 becomes IN_PROGRESS and requires a real change
        self.ledger_mgr.record_batch_test_result("sprint-no-premature-green", passed=True)
        rec_b3_idle = self.ledger_mgr.reconcile(sprint_id="sprint-no-premature-green")
        self.assertEqual(rec_b3_idle["current_batch_index"], 2)
        self.assertFalse(rec_b3_idle["all_expected_verified"])
        self.assertEqual(rec_b3_idle["unchanged_existing_files"], [rel_b3])
        self.assertEqual(rec_b3_idle["ledger"]["batches"][2]["status"], "IN_PROGRESS")
        self.assertEqual(rec_b3_idle["ledger"]["batches"][3]["status"], "PENDING")

    def test_missing_baseline_key_requires_external_writes_on_legacy_ledger(self) -> None:
        rel_b1 = "core/lib/python/mxy/core/ModA.py"
        rel_b2 = "tasks/lib/python/mxy/tasks/ModB.py"
        rel_b3 = "chatx/lib/javascript/mxy/chatx/ModC.js"
        for rel, txt in ((rel_b1, "A = 1\n"), (rel_b2, "B = 1\n"), (rel_b3, "C = 1;\n")):
            fp = self.root / rel
            fp.parent.mkdir(parents=True, exist_ok=True)
            fp.write_text(txt, encoding="utf-8")

        ledger = self.ledger_mgr.register_or_update_sprint(
            self._sample_manifest("sprint-legacy-empty-base"),
            session_id="gemx:88",
        )
        # Simulate a legacy ledger on disk whose future batches had baseline_digests == {}
        ledger["batches"][1]["baseline_digests"] = {}
        ledger["batches"][2]["baseline_digests"] = {}
        ledger_p = self.ledger_mgr.ledger_path("sprint-legacy-empty-base")
        assert ledger_p is not None
        ledger_p.write_text(json.dumps(ledger, indent=2) + "\n", encoding="utf-8")

        (self.root / rel_b1).write_text("A = 2\n", encoding="utf-8")
        rec1 = self.ledger_mgr.reconcile(sprint_id="sprint-legacy-empty-base")
        self.assertEqual(rec1["current_batch_index"], 0)
        self.assertEqual(rec1["fast_forwarded_batches"], [])
        self.assertEqual(rec1["ledger"]["batches"][1]["status"], "PENDING")
        self.assertEqual(rec1["ledger"]["batches"][2]["status"], "PENDING")

        # Direct evaluation of a batch with baseline_digests == {} must treat existing disk file
        # as unchanged_existing_files until recorded in external_writes.
        empty_base_batch = {
            "id": "2",
            "expected_files": [rel_b2],
            "baseline_digests": {},
            "external_writes": [],
        }
        ev_unrecorded = self.ledger_mgr._evaluate_batch_disk_progress(empty_base_batch)
        self.assertFalse(ev_unrecorded["all_files_satisfied"])
        self.assertEqual(ev_unrecorded["verified_files"], [])
        self.assertEqual(ev_unrecorded["unchanged_existing_files"], [rel_b2])

        empty_base_batch["external_writes"] = [{"rel_path": rel_b2, "sha256": "abc"}]
        ev_recorded = self.ledger_mgr._evaluate_batch_disk_progress(empty_base_batch)
        self.assertTrue(ev_recorded["all_files_satisfied"])
        self.assertEqual(ev_recorded["verified_files"], [rel_b2])

    def test_shared_file_across_batches_refreshes_baseline_on_transition(self) -> None:
        shared_rel = "tasks/lib/python/mxy/tasks/SharedMod.py"
        final_rel = "chatx/lib/javascript/mxy/chatx/ModC.js"
        shared_fp = self.root / shared_rel
        final_fp = self.root / final_rel
        shared_fp.parent.mkdir(parents=True, exist_ok=True)
        final_fp.parent.mkdir(parents=True, exist_ok=True)
        shared_fp.write_text("STEP = 0\n", encoding="utf-8")
        final_fp.write_text("export const C = 0;\n", encoding="utf-8")

        manifest = {
            "sprint_id": "sprint-shared-file",
            "title": "Shared File Multi-Batch Sprint",
            "target_projects": ["tasks", "chatx"],
            "batches": [
                {
                    "id": "B1",
                    "title": "First edit on SharedMod",
                    "gear": "MED",
                    "expected_files": [shared_rel],
                    "run_tests": True,
                    "prompt": "Step 1.",
                },
                {
                    "id": "B2",
                    "title": "Second edit on SharedMod",
                    "gear": "MED",
                    "expected_files": [shared_rel],
                    "run_tests": True,
                    "prompt": "Step 2.",
                },
                {
                    "id": "B3",
                    "title": "Final edit on ModC",
                    "gear": "MED",
                    "expected_files": [final_rel],
                    "run_tests": True,
                    "prompt": "Step 3.",
                },
            ],
        }
        self.ledger_mgr.register_or_update_sprint(manifest, session_id="gemx:55")

        # Batch 1 writes SharedMod.py -> must NOT fast-forward Batch 2
        shared_fp.write_text("STEP = 1\n", encoding="utf-8")
        self.ledger_mgr.record_external_writes([shared_rel], session_id="gemx:55")
        rec_b1 = self.ledger_mgr.reconcile(sprint_id="sprint-shared-file")
        self.assertEqual(rec_b1["current_batch_index"], 0)
        self.assertEqual(rec_b1["fast_forwarded_batches"], [])
        self.assertEqual(rec_b1["ledger"]["batches"][1]["status"], "PENDING")

        # Passing Batch 1 tests refreshes Batch 2's baseline to STEP = 1
        after_b1 = self.ledger_mgr.record_batch_test_result("sprint-shared-file", passed=True)
        assert after_b1 is not None
        step1_sha = hashlib.sha256(b"STEP = 1\n").hexdigest()
        self.assertEqual(after_b1["current_batch_index"], 1)
        self.assertEqual(after_b1["batches"][1]["baseline_digests"][shared_rel], step1_sha)

        rec_b2_before = self.ledger_mgr.reconcile(sprint_id="sprint-shared-file")
        self.assertFalse(rec_b2_before["all_expected_verified"])
        self.assertEqual(rec_b2_before["unchanged_existing_files"], [shared_rel])

        # Second edit in Batch 2 now verifies cleanly without touching Batch 3
        shared_fp.write_text("STEP = 2\n", encoding="utf-8")
        rec_b2_after = self.ledger_mgr.reconcile(sprint_id="sprint-shared-file")
        self.assertTrue(rec_b2_after["all_expected_verified"])
        self.assertEqual(rec_b2_after["current_batch_index"], 1)
        self.assertEqual(rec_b2_after["ledger"]["batches"][2]["status"], "PENDING")

    def test_apply_sprint_update_is_idempotent_case_insensitive_and_deduplicates_batches(self) -> None:
        from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier

        self.ledger_mgr.register_or_update_sprint(
            self._sample_manifest("sprint-idempotent-split"),
            session_id="gemx:204",
            tab_id=204,
        )
        split_payload = {
            "op": "split_current",
            "reason": "Split Batch 1 with repeated current_batch.id and 1:1 test mirror",
            "current_batch": {
                "id": "1",
                "title": "Batch 1A",
                "expected_files": ["core/lib/python/mxy/core/ModA.py"],
            },
            "insert_batches": [
                {
                    "id": "1",
                    "title": "Batch 1A self-repeat",
                    "expected_files": ["core/tests/python/mxy/core/TestModA.py"],
                },
                {
                    "id": "1B",
                    "title": "Batch 1B",
                    "gear": "MED",
                    "expected_files": [
                        "core/lib/python/mxy/core/ModA2.py",
                        "core/tests/python/mxy/core/TestModA2.py",
                    ],
                },
                {
                    "id": "1b",
                    "title": "Batch 1B dup",
                    "gear": "MED",
                    "expected_files": ["core/tests/python/mxy/core/TestModA2.py"],
                },
            ],
        }

        first = self.ledger_mgr.apply_sprint_update("sprint-idempotent-split", split_payload)
        assert first is not None
        self.assertEqual([b["id"] for b in first["batches"]], ["1", "1B", "2", "3"])
        self.assertEqual(
            first["batches"][0]["expected_files"],
            [
                "core/lib/python/mxy/core/ModA.py",
                "core/tests/python/mxy/core/TestModA.py",
            ],
        )

        # Re-applying the same split_current (including case-variant IDs) produces zero duplicates
        second = self.ledger_mgr.apply_sprint_update(
            "sprint-idempotent-split",
            {
                **split_payload,
                "insert_batches": [
                    {
                        "id": "1b",
                        "title": "Batch 1B replay",
                        "expected_files": [
                            "core/lib/python/mxy/core/ModA2.py",
                            "core/tests/python/mxy/core/TestModA2.py",
                        ],
                    }
                ],
            },
        )
        assert second is not None
        self.assertEqual([b["id"] for b in second["batches"]], ["1", "1B", "2", "3"])

        verifier = OoGranularityVerifier(PROJECT_ROOT.parent)
        ledger_src = PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "SprintStateLedger.py"
        self.assertEqual(verifier.verify_file(ledger_src), [])

    def test_cross_tab_resolve_and_record_external_writes_never_poison_active_sprint(self) -> None:
        self.ledger_mgr.register_or_update_sprint(
            self._sample_manifest("sprint-tab-hcip"),
            session_id="gemx:101",
            tab_id=101,
            chat_scope="/app/chat-hcip",
        )
        self.ledger_mgr.register_or_update_sprint(
            self._sample_manifest("sprint-tab-2cr4"),
            session_id="gemx:202",
            tab_id=202,
            chat_scope="/app/chat-2cr4",
        )
        active_snap = self.paths.active_sprint_path.read_text(encoding="utf-8")
        self.assertIn("sprint-tab-2cr4", active_snap)

        # Tab 101 (/app/chat-hcip) ingests a SPRINT_UPDATE without sprint_id -> updates ONLY sprint-tab-hcip!
        hcip_upd = {
            "op": "append",
            "batches": [
                {
                    "id": "B2C-yard-json",
                    "title": "Yard JSON",
                    "gear": "MED",
                    "expected_files": ["core/lib/python/mxy/core/Yard.py"],
                    "prompt": "Yard",
                }
            ],
        }
        updated_hcip = self.ledger_mgr.record_external_writes(
            written_rels=[],
            source_label="gemx-sprint-B2-t4",
            session_id="gemx:101",
            tab_id=101,
            chat_scope="/app/chat-hcip",
            sprint_updates=[hcip_upd],
        )
        assert updated_hcip is not None
        self.assertEqual(updated_hcip["sprint_id"], "sprint-tab-hcip")
        self.assertIn("B2C-yard-json", [b["id"] for b in updated_hcip["batches"]])

        clean_2cr4 = self.ledger_mgr.load_ledger("sprint-tab-2cr4")
        assert clean_2cr4 is not None
        self.assertEqual([b["id"] for b in clean_2cr4["batches"]], ["1", "2", "3"])
        self.assertEqual(self.paths.active_sprint_path.read_text(encoding="utf-8"), active_snap)

        # Unregistered 3rd chat (/app/chat-stray) or cross-chat sprint_id is refused and never falls back
        stray_res = self.ledger_mgr.record_external_writes(
            written_rels=[],
            source_label="gemx-turn-2",
            session_id="gemx:303",
            tab_id=303,
            chat_scope="/app/chat-stray",
            sprint_updates=[hcip_upd],
        )
        self.assertIsNone(stray_res)
        self.assertIsNone(
            self.ledger_mgr.apply_sprint_update(
                "sprint-tab-2cr4", hcip_upd, chat_scope="/app/chat-stray"
            )
        )
        clean_2cr4_after = self.ledger_mgr.load_ledger("sprint-tab-2cr4")
        assert clean_2cr4_after is not None
        self.assertEqual([b["id"] for b in clean_2cr4_after["batches"]], ["1", "2", "3"])
        self.assertEqual(self.paths.active_sprint_path.read_text(encoding="utf-8"), active_snap)

    def test_chat_scopes_status_sync(self) -> None:
        """Keep chat_scopes and sessions statuses synced across supersede and completion."""
        import tempfile
        from pathlib import Path
        from mxy.tasks.SprintStateLedger import SprintStateLedger
        from mxy.tasks.WorkspacePaths import WorkspacePaths

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for proj in ("tasks", "core"):
                for sub in ("bin", "data", "docs", "lib", "tests"):
                    (root / proj / sub).mkdir(parents=True, exist_ok=True)
            store = SprintStateLedger(WorkspacePaths(projects_root=root, domain_project="tasks"))

            m1 = self._sample_manifest("sprint-sync-one")
            store.register_or_update_sprint(
                m1, session_id="sess_a", tab_id=10, chat_scope="/u/1/app", status="DISCOVERING"
            )
            store.register_or_update_sprint(
                m1, session_id="sess_a", tab_id=10, chat_scope="/u/1/app/chat_one", status="RUNNING"
            )
            idx_promoted = store.load_active_index()
            self.assertEqual(idx_promoted["chat_scopes"]["/u/1/app"]["status"], "RUNNING")
            self.assertEqual(idx_promoted["chat_scopes"]["/u/1/app/chat_one"]["status"], "RUNNING")

            # Supersede via sess_a on a new chat_scope; prior chat_scopes must reflect SUPERSEDED
            m2 = self._sample_manifest("sprint-sync-two")
            store.register_or_update_sprint(
                m2, session_id="sess_a", tab_id=11, chat_scope="/u/1/app/chat_two", status="RUNNING"
            )
            idx_sup = store.load_active_index()
            self.assertEqual(idx_sup["chat_scopes"]["/u/1/app"]["status"], "SUPERSEDED")
            self.assertEqual(idx_sup["chat_scopes"]["/u/1/app/chat_one"]["status"], "SUPERSEDED")
            self.assertEqual(idx_sup["chat_scopes"]["/u/1/app/chat_two"]["status"], "RUNNING")

            # Completing sprint-sync-one must never clobber sprint-sync-two on sess_a
            m3 = self._sample_manifest("sprint-sync-three")
            store.register_or_update_sprint(
                m3, session_id="sess_b", tab_id=12, chat_scope="/u/1/app/chat_two", status="RUNNING"
            )
            store.mark_completed("sprint-sync-two")
            idx_done = store.load_active_index()
            self.assertEqual(idx_done["sessions"]["sess_a"]["status"], "COMPLETED")
            self.assertEqual(idx_done["chat_scopes"]["/u/1/app/chat_two"]["sprint_id"], "sprint-sync-three")
            self.assertEqual(idx_done["chat_scopes"]["/u/1/app/chat_two"]["status"], "RUNNING")

            store.mark_completed("sprint-sync-three")
            idx_final = store.load_active_index()
            self.assertEqual(idx_final["chat_scopes"]["/u/1/app/chat_two"]["status"], "COMPLETED")
            self.assertEqual(idx_final["sessions"]["sess_b"]["status"], "COMPLETED")

    def test_resolve_active_ledger_adopts_scope(self) -> None:
        """Auto-adopt rotated continuation provenance while refusing conflicting or terminal scopes."""
        self.ledger_mgr.register_or_update_sprint(
            self._sample_manifest("sprint-cont"),
            session_id="gemx:10",
            tab_id=10,
            chat_scope="/app/chat-orig",
        )
        self.ledger_mgr.register_or_update_sprint(
            self._sample_manifest("sprint-foreign"),
            session_id="gemx:20",
            tab_id=20,
            chat_scope="/app/chat-foreign-active",
        )

        # Foreign chat that already owns non-terminal sprint-foreign cannot hijack sprint-cont
        conflict_res = self.ledger_mgr.resolve_active_ledger(
            sprint_id="sprint-cont",
            session_id="gemx:20",
            tab_id=20,
            chat_scope="/app/chat-foreign-active",
        )
        self.assertIsNone(conflict_res)

        # Fresh continuation tab with explicit sprint_id auto-adopts rotated scope, tab_id, and session_id
        mod_a = self.root / "core" / "lib" / "python" / "mxy" / "core" / "ModA.py"
        mod_a.parent.mkdir(parents=True, exist_ok=True)
        mod_a.write_text("VAL = 99\n", encoding="utf-8")
        adopted = self.ledger_mgr.record_external_writes(
            written_rels=["core/lib/python/mxy/core/ModA.py"],
            source_label="gemx-cont-b1",
            sprint_id="sprint-cont",
            session_id="gemx:55",
            tab_id=55,
            chat_scope="/u/1/app/chat-cont-b1",
        )
        assert adopted is not None
        self.assertEqual(adopted["chat_scope"], "/u/1/app/chat-cont-b1")
        self.assertEqual(adopted["tab_id"], 55)
        self.assertEqual(adopted["session_id"], "gemx:55")

        idx = self.ledger_mgr.load_active_index()
        self.assertEqual(idx["latest_sprint_id"], "sprint-cont")
        self.assertEqual(idx["sessions"]["gemx:55"]["sprint_id"], "sprint-cont")
        self.assertEqual(idx["sessions"]["gemx:55"]["chat_scope"], "/u/1/app/chat-cont-b1")
        self.assertEqual(idx["chat_scopes"]["/u/1/app/chat-cont-b1"]["tab_id"], 55)

        # Subsequent calls in the continuation chat resolve sprint-cont even without sprint_id
        by_scope = self.ledger_mgr.resolve_active_ledger(chat_scope="/u/1/app/chat-cont-b1")
        assert by_scope is not None
        self.assertEqual(by_scope["sprint_id"], "sprint-cont")

        # Terminal sprints refuse adoption from a new foreign chat_scope
        self.ledger_mgr.mark_completed("sprint-cont")
        self.assertIsNone(
            self.ledger_mgr.resolve_active_ledger(
                sprint_id="sprint-cont",
                session_id="gemx:88",
                tab_id=88,
                chat_scope="/u/1/app/chat-after-done",
            )
        )

    def test_supersede_and_cross_tab_continuation(self) -> None:
        """Verify explicit supersede_sprint and cross-tab continuation auto-supersede."""
        self.ledger_mgr.register_or_update_sprint(
            self._sample_manifest("SP-PARENT-1"),
            session_id="gemx:701",
            tab_id=701,
            chat_scope="/app/chat_parent_1",
        )
        self.ledger_mgr.mutate_batch("SP-PARENT-1", "mark_done", "1")

        # Registering a cross-tab continuation sprint auto-supersedes SP-PARENT-1
        cont_manifest = {
            "sprint_id": "SP-PARENT-1-CONT",
            "title": "Continuation of Alpha Resilience Sprint",
            "target_projects": ["tasks", "chatx"],
            "batches": self._sample_manifest("SP-PARENT-1")["batches"][1:],
        }
        cont_led = self.ledger_mgr.register_or_update_sprint(
            cont_manifest,
            session_id="gemx:702",
            tab_id=702,
            chat_scope="/app/chat_child_2",
        )
        self.assertIn("SP-PARENT-1", cont_led["superseded_sprint_ids"])
        parent_reloaded = self.ledger_mgr.load_ledger("SP-PARENT-1")
        assert parent_reloaded is not None
        self.assertEqual(parent_reloaded["status"], "SUPERSEDED")
        self.assertEqual(parent_reloaded["superseded_by"], "SP-PARENT-1-CONT")

        idx = self.ledger_mgr.load_active_index()
        self.assertEqual(idx["sessions"]["gemx:701"]["status"], "SUPERSEDED")
        self.assertEqual(idx["chat_scopes"]["/app/chat_parent_1"]["status"], "SUPERSEDED")
        self.assertEqual(idx["chat_scopes"]["/app/chat_child_2"]["status"], "RUNNING")

        # Explicit supersede_sprint transitions SP-PARENT-1-CONT -> SP-FINAL-3 cleanly
        sup_direct = self.ledger_mgr.supersede_sprint(
            "SP-PARENT-1-CONT", "SP-FINAL-3", reason="Manual handoff"
        )
        assert sup_direct is not None
        self.assertEqual(sup_direct["status"], "SUPERSEDED")
        self.assertEqual(sup_direct["superseded_by"], "SP-FINAL-3")
        idx_after = self.ledger_mgr.load_active_index()
        self.assertEqual(idx_after["chat_scopes"]["/app/chat_child_2"]["status"], "SUPERSEDED")

    def test_register_archetype_and_hooks(self) -> None:
        """Persist kind, design manual autonomy, and post_batch_hook across updates."""
        design_led = self.ledger_mgr.register_or_update_sprint(
            {
                "sprint_id": "SP-DESIGN-1",
                "title": "Collaborative Design Ledger",
                "kind": "design",
                "autonomy_mode": "yolo",
                "post_batch_hook": "design_sync",
                "target_projects": ["chatx"],
                "batches": [
                    {
                        "id": "B1",
                        "title": "Lock ADR",
                        "gear": "HIGH",
                        "expected_files": ["chatx/docs/ADR.md"],
                        "prompt": "Write ADR.",
                    }
                ],
            },
            session_id="gemx:401",
            tab_id=401,
            chat_scope="/app/chat-design-1",
        )
        self.assertEqual(design_led["kind"], "design")
        self.assertEqual(design_led["autonomy_mode"], "manual")
        self.assertEqual(design_led["post_batch_hook"], "design_sync")
        self.assertEqual(design_led["batches"][0]["post_batch_hook"], "design_sync")

        upd_led = self.ledger_mgr.apply_sprint_update(
            "SP-DESIGN-1",
            {
                "op": "split_current",
                "current_batch": {
                    "id": "B1",
                    "expected_files": ["chatx/docs/ADR.md"],
                    "post_batch_hook": "adr_locked",
                },
                "insert_batches": [
                    {
                        "id": "B1B",
                        "title": "Follow-on Spec",
                        "expected_files": ["chatx/docs/SPEC.md"],
                        "prompt": "Write SPEC.",
                    }
                ],
            },
            chat_scope="/app/chat-design-1",
        )
        assert upd_led is not None
        self.assertEqual(upd_led["batches"][0]["post_batch_hook"], "adr_locked")
        self.assertEqual(upd_led["batches"][1]["post_batch_hook"], "design_sync")

    def test_reconcile_corpus_fast_forward(self) -> None:
        """Fast-forward corpus batches without stopping at READY_FOR_TESTS."""
        rel1 = "tasks/data/corpus/c1.md"
        rel2 = "tasks/data/corpus/c2.md"
        corpus_led = self.ledger_mgr.register_or_update_sprint(
            {
                "sprint_id": "SP-CORPUS-1",
                "title": "Corpus Wave 01",
                "kind": "corpus",
                "post_batch_hook": "corpus_index",
                "target_projects": ["tasks"],
                "batches": [
                    {"id": "W1", "title": "Wave 1", "expected_files": [rel1], "prompt": "W1"},
                    {"id": "W2", "title": "Wave 2", "expected_files": [rel2], "prompt": "W2"},
                ],
            },
            session_id="gemx:402",
            tab_id=402,
            chat_scope="/app/chat-corpus-1",
        )
        self.assertEqual(corpus_led["kind"], "corpus")
        self.assertTrue(corpus_led["data_only"])
        self.assertFalse(corpus_led["batches"][0]["run_tests"])
        self.assertFalse(corpus_led["batches"][1]["run_tests"])

        p1 = self.root / rel1
        p1.parent.mkdir(parents=True, exist_ok=True)
        p1.write_text("# Wave 1\n", encoding="utf-8")
        rec1 = self.ledger_mgr.reconcile(sprint_id="SP-CORPUS-1")
        self.assertEqual(rec1["kind"], "corpus")
        self.assertEqual(rec1["post_batch_hook"], "corpus_index")
        self.assertFalse(rec1["skip_reprompt_run_tests"])
        self.assertEqual(rec1["current_batch_index"], 1)
        self.assertEqual(rec1["fast_forwarded_batches"], ["W1"])

        (self.root / rel2).write_text("# Wave 2\n", encoding="utf-8")
        rec2 = self.ledger_mgr.reconcile(sprint_id="SP-CORPUS-1")
        self.assertTrue(rec2["all_batches_complete"])
        self.assertFalse(rec2["skip_reprompt_run_tests"])
        self.assertEqual(rec2["fast_forwarded_batches"], ["W2"])


if __name__ == "__main__":
    unittest.main()
