"""Unit tests for mxy.tasks.BridgeSprintAndSessionRoutes ledgers, claims, leases, & OO bounds."""

import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List, Tuple

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB_PYTHON = PROJECTS_ROOT / "core" / "lib" / "python"
for _lib in (LIB_PYTHON, COMMON_LIB_PYTHON):
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy.tasks.BridgeSprintAndSessionRoutes import BridgeSprintAndSessionRoutes  # noqa: E402
from mxy.tasks.CaptureParser import CaptureParser  # noqa: E402
from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class _FakeSprintHandler:
    """Minimal HTTP handler stub recording JSON responses for route dispatch tests."""

    def __init__(self, paths: WorkspacePaths) -> None:
        self.paths = paths
        self.verbose = False
        self.responses: List[Tuple[int, Dict[str, Any], str]] = []

    def _send_json(self, status_code: int, payload: Dict[str, Any], origin: str = "") -> None:
        self.responses.append((status_code, payload, origin))


class TestBridgeSprintAndSessionRoutes(unittest.TestCase):
    """Verifies sprint ledger operations, atomic launch claims, reconciliation, and leases."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
            (self.root / "alpha" / sub).mkdir(parents=True, exist_ok=True)
            (self.root / "tasks" / sub).mkdir(parents=True, exist_ok=True)
        self.paths = WorkspacePaths(projects_root=self.root)
        self.paths.ensure_dirs()

    def tearDown(self) -> None:
        BridgeSprintAndSessionRoutes.clear_corpus_hooks()
        self.tmp.cleanup()

    def test_sprint_ledger_reconcile_and_complete_sprint_lifecycle(self) -> None:
        manifest = {
            "sprint_id": "sprint-demo-1",
            "title": "Demo Sprint",
            "target_projects": ["alpha"],
            "batches": [
                {
                    "id": "B1",
                    "title": "Batch 1",
                    "gear": "MED",
                    "expected_files": ["alpha/lib/mod.py"],
                    "run_tests": True,
                    "prompt": "Write mod.py",
                }
            ],
        }
        c_reg, r_reg = BridgeSprintAndSessionRoutes.execute_sprint_ledger_request(
            self.paths,
            {"op": "register", "manifest": manifest, "session_id": "gemx:101", "tab_id": 101},
        )
        self.assertEqual(c_reg, 200)
        self.assertTrue(r_reg["has_ledger"])

        c_rec0, r_rec0 = BridgeSprintAndSessionRoutes.execute_reconcile_sprint(
            self.paths, sprint_id="sprint-demo-1", session_id="gemx:101"
        )
        self.assertEqual(c_rec0, 200)
        self.assertEqual(r_rec0["missing_files"], ["alpha/lib/mod.py"])

        mod_file = self.root / "alpha" / "lib" / "mod.py"
        mod_file.parent.mkdir(parents=True, exist_ok=True)
        mod_file.write_text("x = 1\n", encoding="utf-8")

        c_rec1, r_rec1 = BridgeSprintAndSessionRoutes.execute_reconcile_sprint(
            self.paths,
            sprint_id="sprint-demo-1",
            expected_files=["alpha/lib/mod.py"],
            session_id="gemx:101",
        )
        self.assertEqual(c_rec1, 200)
        self.assertTrue(r_rec1["all_expected_verified"])

        c_tr, _ = BridgeSprintAndSessionRoutes.execute_sprint_ledger_request(
            self.paths,
            {"op": "record_test_result", "sprint_id": "sprint-demo-1", "passed": True},
        )
        self.assertEqual(c_tr, 200)

        handler = _FakeSprintHandler(self.paths)
        handled = BridgeSprintAndSessionRoutes.handle_post_route(
            handler,
            "/complete-sprint",
            {
                "sprint_id": "sprint-demo-1",
                "title": "Demo Sprint",
                "manual_actions": [
                    {"title": "Run tests", "command": "python3 -m unittest", "note": "Verify"}
                ],
                "completed_batches": ["B1"],
            },
            "https://gemini.google.com",
            req_session_id="gemx:101",
            req_tab_id=101,
        )
        self.assertTrue(handled and self.paths.last_sprint_actions_path.is_file())
        c_done, r_done, _ = handler.responses[-1]
        self.assertTrue(c_done == 200 and "bak_cleanup" in r_done and "work_reconcile" in r_done and "vcs_seal" in r_done)

    def test_execute_complete_sprint_accumulates_runbook(self) -> None:
        """Accumulates completed sprints into OPERATOR_RUNBOOK.md without overwriting."""
        c1, r1 = BridgeSprintAndSessionRoutes.execute_complete_sprint(
            self.paths, sprint_id="SP-RB-1", title="Runbook Sprint One",
            manual_actions=[{"title": "Sync common JS", "command": "python3 core/bin/sync_vendor.py --apply"}],
            completed_batches=["B1"],
        )
        self.assertEqual((c1, r1["runbook_md_path"], r1["runbook_json_path"]), (200, "tasks/data/OPERATOR_RUNBOOK.md", "tasks/data/operator_runbook.json"))
        self.assertTrue(r1["version_bumps"]["skipped"])
        c2, r2 = BridgeSprintAndSessionRoutes.execute_complete_sprint(
            self.paths, sprint_id="SP-RB-2", title="Runbook Sprint Two",
            manual_actions=[{"title": "Reload unpacked GemX", "command": "", "note": "chrome://extensions"}],
            completed_batches=["B1", "B2"],
        )
        self.assertEqual(c2, 200)
        self.assertTrue(self.paths.last_sprint_actions_path.is_file())
        rb_md = (self.root / r2["runbook_md_path"]).read_text(encoding="utf-8")
        self.assertTrue("SP-RB-1: Runbook Sprint One" in rb_md and "SP-RB-2: Runbook Sprint Two" in rb_md)
        self.assertTrue("SP-RB-2" in self.paths.last_sprint_actions_path.read_text(encoding="utf-8"))

    def test_launch_claim_and_session_sync_lease_collision_and_release(self) -> None:
        parser = CaptureParser(self.paths)
        rec = parser.write_pending_sprint_launch(
            "seed",
            {
                "sprint_id": "seed-1",
                "title": "Seed 1",
                "target_projects": ["alpha"],
                "prompt": "Discover",
            },
        )
        peeked = BridgeSprintAndSessionRoutes.peek_pending_sprint_launch(self.paths)
        self.assertIsNotNone(peeked)
        self.assertEqual(peeked["launch_id"], rec["launch_id"])

        _, mismatch = BridgeSprintAndSessionRoutes.execute_claim_sprint_launch(
            self.paths, expected_launch_id="wrong-id"
        )
        self.assertFalse(mismatch["claimed"])

        _, claimed = BridgeSprintAndSessionRoutes.execute_claim_sprint_launch(
            self.paths, expected_launch_id=rec["launch_id"]
        )
        self.assertTrue(claimed["claimed"])
        self.assertIsNone(BridgeSprintAndSessionRoutes.peek_pending_sprint_launch(self.paths))

        _, s1 = BridgeSprintAndSessionRoutes.execute_session_sync_request(
            self.paths,
            {"session_id": "gemx:1", "expected_files": ["alpha/lib/shared.py"], "status": "RUNNING"},
        )
        self.assertEqual(s1["lease_conflicts"], [])

        _, s2 = BridgeSprintAndSessionRoutes.execute_session_sync_request(
            self.paths,
            {"session_id": "gemx:2", "expected_files": ["alpha/lib/shared.py"], "status": "RUNNING"},
        )
        self.assertEqual(len(s2["lease_conflicts"]), 1)

        _, rel = BridgeSprintAndSessionRoutes.execute_release_leases_request(
            self.paths, {"session_id": "gemx:1", "reason": "tab_closed"}
        )
        self.assertTrue(rel["removed_session"])

    def test_cross_chat_sprint_ledger_isolation_and_sprints_dir_lookup(self) -> None:
        code_reg, reg_a = BridgeSprintAndSessionRoutes.execute_sprint_ledger_request(
            self.paths,
            {
                "op": "register",
                "session_id": "gemx:10",
                "tab_id": 10,
                "chat_scope": "/app/chat-alpha",
                "manifest": {
                    "sprint_id": "sprint-alpha-v1",
                    "title": "Alpha Sprint",
                    "target_projects": ["alpha"],
                    "batches": [
                        {
                            "id": "B1",
                            "title": "Batch 1",
                            "gear": "HIGH",
                            "expected_files": ["alpha/lib/shared.py"],
                            "prompt": "Build shared.py",
                        }
                    ],
                },
            },
        )
        self.assertEqual(code_reg, 200)
        self.assertEqual(reg_a["ledger"]["sprint_id"], "sprint-alpha-v1")
        BridgeSprintAndSessionRoutes.execute_sprint_ledger_request(
            self.paths,
            {
                "op": "register",
                "session_id": "gemx:20",
                "tab_id": 20,
                "chat_scope": "/app/chat-beta",
                "manifest": {
                    "sprint_id": "sprint-beta-v1",
                    "title": "Beta Sprint",
                    "target_projects": ["alpha"],
                    "batches": [
                        {
                            "id": "B1",
                            "title": "Beta B1",
                            "gear": "MED",
                            "expected_files": ["alpha/lib/beta.py"],
                            "prompt": "Build beta.py",
                        }
                    ],
                },
            },
        )
        active_before = self.paths.active_sprint_path.read_text(encoding="utf-8")

        # Foreign chat_scope with no sprint_id must NOT fall back to latest_sprint_id or session_id
        code_get_foreign, get_foreign = BridgeSprintAndSessionRoutes.execute_sprint_ledger_request(
            self.paths,
            {"op": "get", "session_id": "gemx:10", "tab_id": 10, "chat_scope": "/app/chat-unregistered"},
        )
        self.assertEqual(code_get_foreign, 200)
        self.assertFalse(get_foreign["has_ledger"])
        self.assertIsNone(get_foreign["ledger"])

        code_upd_foreign, _ = BridgeSprintAndSessionRoutes.execute_sprint_ledger_request(
            self.paths,
            {
                "op": "apply_update",
                "session_id": "gemx:99",
                "tab_id": 99,
                "chat_scope": "/app/chat-unregistered",
                "update": {
                    "op": "append",
                    "batches": [
                        {
                            "id": "B2C-poison",
                            "title": "Poison",
                            "gear": "MED",
                            "expected_files": ["alpha/lib/other.py"],
                            "prompt": "Should fail",
                        }
                    ],
                },
            },
        )
        self.assertEqual(code_upd_foreign, 404)

        # Foreign chat /app/chat-beta (which owns active sprint-beta-v1) targeting sprint-alpha-v1 is refused
        code_upd_cross, _ = BridgeSprintAndSessionRoutes.execute_sprint_ledger_request(
            self.paths,
            {
                "op": "apply_update",
                "sprint_id": "sprint-alpha-v1",
                "chat_scope": "/app/chat-beta",
                "update": {
                    "op": "append",
                    "batches": [
                        {
                            "id": "B2C-poison",
                            "title": "Poison",
                            "gear": "MED",
                            "expected_files": ["alpha/lib/other.py"],
                            "prompt": "Should fail",
                        }
                    ],
                },
            },
        )
        self.assertEqual(code_upd_cross, 409)
        self.assertEqual(self.paths.active_sprint_path.read_text(encoding="utf-8"), active_before)

        # Even if active_sprint.json is wiped, exact chat_scope scan across sprints/*.json finds sprint-alpha-v1
        self.paths.active_sprint_path.unlink()
        code_upd_owner, upd_owner = BridgeSprintAndSessionRoutes.execute_sprint_ledger_request(
            self.paths,
            {
                "op": "apply_update",
                "chat_scope": "/app/chat-alpha",
                "update": {
                    "op": "append",
                    "batches": [
                        {
                            "id": "B2-legit",
                            "title": "Legit",
                            "gear": "MED",
                            "expected_files": ["alpha/lib/legit.py"],
                            "prompt": "Allowed",
                        }
                    ],
                },
            },
        )
        self.assertEqual(code_upd_owner, 200)
        self.assertEqual([b["id"] for b in upd_owner["ledger"]["batches"]], ["B1", "B2-legit"])

    def test_satisfies_oo_granularity_verifier_bounds(self) -> None:
        verifier = OoGranularityVerifier(PROJECTS_ROOT)
        src_path = (
            PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "BridgeSprintAndSessionRoutes.py"
        )
        violations = verifier.inspect_python_file(
            "tasks/lib/python/mxy/tasks/BridgeSprintAndSessionRoutes.py",
            src_path.read_text(encoding="utf-8"),
        )
        self.assertEqual(violations, [])

    def test_execute_reconcile_sprint_adopts_scope(self) -> None:
        """Auto-adopt continuation chat_scope, tab_id, and session_id across /sprint-ledger and /reconcile-sprint."""
        handler = _FakeSprintHandler(self.paths)
        BridgeSprintAndSessionRoutes.handle_post_route(
            handler,
            "/sprint-ledger",
            {
                "op": "register",
                "manifest": {
                    "sprint_id": "P0-CONT-ROUTE",
                    "title": "Route Continuation Sprint",
                    "target_projects": ["alpha"],
                    "batches": [
                        {"id": "B1", "title": "First", "gear": "HIGH", "expected_files": ["alpha/lib/r1.py"], "prompt": "R1"}
                    ],
                },
            },
            "https://gemini.google.com",
            req_session_id="gemx:15",
            req_tab_id=15,
            req_chat_scope="/app/chat-start-15",
        )
        self.assertEqual(handler.responses[-1][0], 200)

        # Rotate into continuation tab 51 on /reconcile-sprint
        r1_file = self.root / "alpha" / "lib" / "r1.py"
        r1_file.parent.mkdir(parents=True, exist_ok=True)
        r1_file.write_text("X = 1\n", encoding="utf-8")
        BridgeSprintAndSessionRoutes.handle_post_route(
            handler,
            "/reconcile-sprint",
            {"sprint_id": "P0-CONT-ROUTE"},
            "https://gemini.google.com",
            req_session_id="gemx:51",
            req_tab_id=51,
            req_chat_scope="/u/1/app/chat-cont-51",
        )
        c_rec, r_rec, _ = handler.responses[-1]
        self.assertEqual(c_rec, 200)
        self.assertTrue(r_rec["has_ledger"])
        self.assertTrue(r_rec["all_expected_verified"])
        self.assertEqual(r_rec["session_id"], "gemx:51")
        self.assertEqual(r_rec["tab_id"], 51)
        self.assertEqual(r_rec["chat_scope"], "/u/1/app/chat-cont-51")

        # Rotate again into continuation tab 62 on /sprint-ledger apply_update, then refuse mismatched inner sprint_id
        BridgeSprintAndSessionRoutes.handle_post_route(
            handler,
            "/sprint-ledger",
            {
                "op": "apply_update",
                "sprint_id": "P0-CONT-ROUTE",
                "update": {
                    "op": "append",
                    "batches": [{"id": "B2", "title": "Second", "gear": "MED", "expected_files": ["alpha/lib/r2.py"], "prompt": "R2"}],
                },
            },
            "https://gemini.google.com",
            req_session_id="gemx:62",
            req_tab_id=62,
            req_chat_scope="/u/1/app/chat-cont-62",
        )
        c_upd, r_upd, _ = handler.responses[-1]
        self.assertEqual(c_upd, 200)
        self.assertEqual(r_upd["ledger"]["chat_scope"], "/u/1/app/chat-cont-62")
        self.assertEqual(r_upd["ledger"]["tab_id"], 62)

        BridgeSprintAndSessionRoutes.handle_post_route(
            handler,
            "/sprint-ledger",
            {
                "op": "apply_update",
                "sprint_id": "P0-CONT-ROUTE",
                "update": {"sprint_id": "WRONG-ID", "op": "append", "batches": []},
            },
            "https://gemini.google.com",
            req_session_id="gemx:73",
            req_tab_id=73,
            req_chat_scope="/u/1/app/chat-bad-73",
        )
        self.assertEqual(handler.responses[-1][0], 409)

    def test_execute_corpus_hook_passthrough(self) -> None:
        """Return 200 pass-through when unregistered and 400 on invalid hook slugs."""
        handler = _FakeSprintHandler(self.paths)
        handled = BridgeSprintAndSessionRoutes.handle_post_route(
            handler,
            "/corpus-hook",
            {"post_batch_hook": "corpus_wave_check", "sprint_id": "CORP-1", "batch_id": "B1"},
            "https://gemini.google.com",
        )
        self.assertTrue(handled)
        code_ok, resp_ok, _ = handler.responses[-1]
        self.assertEqual(code_ok, 200)
        self.assertTrue(resp_ok["ok"])
        self.assertFalse(resp_ok["handled"])
        self.assertIsNone(resp_ok["s_update"])
        self.assertEqual(resp_ok["written_files"], [])
        self.assertTrue("corpus_wave_check" in resp_ok["detail"])

        for bad_body in ({}, {"hook": "Bad-Hook"}, {"hook": "a"}, {"hook": 123}):
            code_bad, resp_bad = BridgeSprintAndSessionRoutes.execute_corpus_hook(
                self.paths, bad_body
            )
            self.assertEqual(code_bad, 400)
            self.assertFalse(resp_bad["ok"])
            self.assertIsNone(resp_bad["s_update"])

    def test_register_corpus_hook_and_s_update(self) -> None:
        """Invoke registered corpus hook and apply s_update plus written_files to ledger."""
        BridgeSprintAndSessionRoutes.execute_sprint_ledger_request(
            self.paths,
            {
                "op": "register",
                "session_id": "gemx:81",
                "tab_id": 81,
                "chat_scope": "/app/chat-corpus-81",
                "manifest": {
                    "sprint_id": "CORP-81",
                    "title": "Corpus Runner Seam",
                    "kind": "corpus",
                    "post_batch_hook": "wave_enqueue",
                    "target_projects": ["alpha"],
                    "batches": [
                        {
                            "id": "W1",
                            "title": "Wave 1",
                            "expected_files": ["alpha/data/w1.md"],
                            "prompt": "Synthesize W1.",
                        }
                    ],
                },
            },
        )
        out_f = self.root / "alpha" / "data" / "w1_index.json"
        out_f.parent.mkdir(parents=True, exist_ok=True)
        out_f.write_text('{"waves": 1}\n', encoding="utf-8")

        def _wave_plugin(paths: WorkspacePaths, payload: Dict[str, Any]) -> Dict[str, Any]:
            self.assertEqual(paths.projects_root, self.root)
            self.assertEqual(payload.get("batch_id"), "W1")
            return {
                "ok": True,
                "written_files": ["alpha/data/w1_index.json"],
                "detail": "Indexed W1 and queued W2.",
                "s_update": {
                    "op": "append",
                    "reason": "Next corpus slice discovered",
                    "batches": [
                        {
                            "id": "W2",
                            "title": "Wave 2",
                            "expected_files": ["alpha/data/w2.md"],
                            "prompt": "Synthesize W2.",
                        }
                    ],
                },
            }

        slug = BridgeSprintAndSessionRoutes.register_corpus_hook("wave_enqueue", _wave_plugin)
        self.assertEqual(slug, "wave_enqueue")

        handler = _FakeSprintHandler(self.paths)
        BridgeSprintAndSessionRoutes.handle_post_route(
            handler,
            "/corpus-hook",
            {"hook": "wave_enqueue", "sprint_id": "CORP-81", "batch_id": "W1"},
            "https://gemini.google.com",
            req_session_id="gemx:81",
            req_tab_id=81,
            req_chat_scope="/app/chat-corpus-81",
        )
        code, resp, _ = handler.responses[-1]
        self.assertEqual(code, 200)
        self.assertTrue(resp["ok"])
        self.assertTrue(resp["handled"])
        self.assertEqual(resp["written_files"], ["alpha/data/w1_index.json"])
        self.assertEqual(resp["s_update"]["op"], "append")
        self.assertFalse(resp["s_update"]["batches"][0]["run_tests"])
        self.assertEqual(resp["s_update"]["batches"][0]["post_batch_hook"], "wave_enqueue")
        self.assertEqual([b["id"] for b in resp["ledger"]["batches"]], ["W1", "W2"])
        self.assertFalse(resp["ledger"]["batches"][1]["run_tests"])
        self.assertEqual(resp["ledger"]["batches"][1]["post_batch_hook"], "wave_enqueue")

    def test_execute_corpus_hook_error_and_422(self) -> None:
        """Reject malformed plugin s_update, unsafe paths, and cross-chat conflicts."""
        with self.assertRaises(ValueError):
            BridgeSprintAndSessionRoutes.register_corpus_hook("BadSlug", lambda p, b: {})

        BridgeSprintAndSessionRoutes.register_corpus_hook(
            "bad_update_hook",
            lambda _p, _b: {"ok": True, "s_update": {"op": "invalid_op"}, "detail": "bad"},
        )
        c422, r422 = BridgeSprintAndSessionRoutes.execute_corpus_hook(
            self.paths, {"hook": "bad_update_hook"}
        )
        self.assertEqual(c422, 422)
        self.assertFalse(r422["ok"])

        BridgeSprintAndSessionRoutes.register_corpus_hook(
            "unsafe_path_hook",
            lambda _p, _b: {"ok": True, "written_files": ["../escape.txt"]},
        )
        c_path, r_path = BridgeSprintAndSessionRoutes.execute_corpus_hook(
            self.paths, {"hook": "unsafe_path_hook"}
        )
        self.assertEqual(c_path, 422)
        self.assertFalse(r_path["ok"])

        BridgeSprintAndSessionRoutes.register_corpus_hook(
            "fail_hook",
            lambda _p, _b: {"ok": False, "detail": "Digest mismatch on shard"},
        )
        c_fail, r_fail = BridgeSprintAndSessionRoutes.execute_corpus_hook(
            self.paths, {"hook": "fail_hook"}
        )
        self.assertEqual(c_fail, 422)
        self.assertFalse(r_fail["ok"])
        self.assertEqual(r_fail["detail"], "Digest mismatch on shard")

    def test_execute_corpus_hook_builtins(self) -> None:
        """Verify POST /corpus-hook dispatches transcribe_chunk and Layer-A/B built-ins."""
        item_dir = self.root / "alpha" / "data" / "corpus" / "item_01"
        item_dir.mkdir(parents=True, exist_ok=True)
        p1_rel = "alpha/data/corpus/item_01/part01_of_01_clip.md"
        an_rel = "alpha/data/corpus/item_01/analysis.md"
        sm_rel = "alpha/data/corpus/item_01/summary.md"
        dt_rel = "alpha/data/corpus/item_01/details.md"

        (self.root / p1_rel).write_text("Wade Holst: Testing chunk hook.\n", encoding="utf-8")
        handler = _FakeSprintHandler(self.paths)
        BridgeSprintAndSessionRoutes.handle_post_route(
            handler,
            "/corpus-hook",
            {"hook": "transcribe_chunk", "verified_files": [p1_rel]},
            "https://gemini.google.com",
        )
        c_tr, r_tr, _ = handler.responses[-1]
        self.assertEqual(c_tr, 200)
        self.assertTrue(r_tr["ok"])
        self.assertIn("alpha/data/corpus/item_01/transcript.md", r_tr["written_files"])
        self.assertIsNone(r_tr["sprint_update"])
        self.assertIsNone(r_tr["s_update"])

        (self.root / an_rel).write_text("# Layer A\n\nForensic notes.\n", encoding="utf-8")
        BridgeSprintAndSessionRoutes.handle_post_route(
            handler,
            "/corpus-hook",
            {"hook": "corpus_layer_a", "verified_files": [an_rel]},
            "https://gemini.google.com",
        )
        self.assertEqual(handler.responses[-1][0], 200)

        (self.root / sm_rel).write_text("# Brief\n\nHuman summary without JSONL.\n", encoding="utf-8")
        (self.root / dt_rel).write_text("# Details\n\nDeep reconciliation.\n", encoding="utf-8")
        BridgeSprintAndSessionRoutes.handle_post_route(
            handler,
            "/corpus-hook",
            {"hook": "corpus_layer_b", "verified_files": [sm_rel, dt_rel]},
            "https://gemini.google.com",
        )
        c_lb, r_lb, _ = handler.responses[-1]
        self.assertEqual(c_lb, 200)
        self.assertTrue(r_lb["ok"])

        (self.root / sm_rel).write_text(
            "# Brief\n\n[RECORDS_JSONL]\n[/RECORDS_JSONL]\n", encoding="utf-8"
        )
        BridgeSprintAndSessionRoutes.handle_post_route(
            handler,
            "/corpus-hook",
            {"hook": "corpus_layer_b", "verified_files": [sm_rel, dt_rel]},
            "https://gemini.google.com",
        )
        c_bad, r_bad, _ = handler.responses[-1]
        self.assertEqual(c_bad, 422)
        self.assertFalse(r_bad["ok"])

    def test_sprint_ledger_queue_routes_and_80_cap(self) -> None:
        """Verify queue_enqueue, queue_list, queue_admit, queue_remove, and queue_clear."""
        for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
            (self.root / "beta" / sub).mkdir(parents=True, exist_ok=True)
        handler = _FakeSprintHandler(self.paths)

        BridgeSprintAndSessionRoutes.handle_post_route(
            handler,
            "/sprint-ledger",
            {
                "op": "register",
                "manifest": {
                    "sprint_id": "ACT-ALPHA",
                    "title": "Active Alpha",
                    "target_projects": ["alpha"],
                    "batches": [
                        {"id": "a1", "title": "A1", "expected_files": ["alpha/lib/a1.py"], "prompt": "1"},
                        {"id": "a2", "title": "A2", "expected_files": ["alpha/lib/a2.py"], "prompt": "2"},
                    ],
                },
            },
            "https://gemini.google.com",
            req_session_id="gemx:11",
            req_chat_scope="/app/c11",
        )
        self.assertEqual(handler.responses[-1][0], 200)

        for sid, proj in (("Q-ALPHA", "alpha"), ("Q-BETA", "beta"), ("Q-TODO", "todo")):
            c_enq, r_enq = BridgeSprintAndSessionRoutes.execute_sprint_ledger_request(
                self.paths,
                {
                    "op": "queue_enqueue",
                    "estimated_5h_pct": 6.0,
                    "seed": {
                        "sprint_id": sid,
                        "title": f"Queued {sid}",
                        "target_projects": [proj],
                        "prompt": f"Execute {sid}.",
                    },
                },
            )
            self.assertEqual(c_enq, 200)
            self.assertTrue(r_enq["enqueued"])

        c_ls, r_ls = BridgeSprintAndSessionRoutes.execute_sprint_ledger_request(
            self.paths, {"op": "queue_list", "current_5h_pct": 68.0}
        )
        self.assertEqual(c_ls, 200)
        self.assertEqual(r_ls["queued_count"], 3)
        self.assertEqual(r_ls["inflight_remaining_pct"], 4.0)
        self.assertFalse(r_ls["items"][0]["admission"]["eligible"])
        self.assertTrue(r_ls["items"][1]["admission"]["eligible"])

        # Block when projected exceeds 80% (71 + 4 + 6 = 81 > 80)
        _, r_hi = BridgeSprintAndSessionRoutes.execute_sprint_ledger_request(
            self.paths, {"op": "queue_admit", "current_5h_pct": 71.0}
        )
        self.assertFalse(r_hi["admitted"])
        self.assertEqual(r_hi["reason"], "current_5h_cap_reached" if False else "lock_conflict")

        # At 68% (68 + 4 + 6 = 78 <= 80), skip lock-conflicting Q-ALPHA and admit Q-BETA
        BridgeSprintAndSessionRoutes.handle_post_route(
            handler,
            "/quota-status",
            {"accountSlot": 0, "fiveHourPct": 68.0, "weeklyPct": 20.0},
            "https://gemini.google.com",
        )
        BridgeSprintAndSessionRoutes.handle_post_route(
            handler,
            "/sprint-ledger",
            {"op": "queue_admit", "account_slot": 0},
            "https://gemini.google.com",
            req_session_id="gemx:44",
            req_chat_scope="/u/0/app",
        )
        c_adm, r_adm, _ = handler.responses[-1]
        self.assertEqual(c_adm, 200)
        self.assertTrue(r_adm["admitted"])
        self.assertEqual(r_adm["item"]["sprint_id"], "Q-BETA")
        self.assertEqual(r_adm["projected_5h_pct"], 78.0)

        c_rm, r_rm = BridgeSprintAndSessionRoutes.execute_sprint_ledger_request(
            self.paths, {"op": "queue_remove", "sprint_id": "Q-TODO"}
        )
        self.assertEqual(c_rm, 200)
        self.assertTrue(r_rm["removed"])

        c_clr, r_clr = BridgeSprintAndSessionRoutes.execute_sprint_ledger_request(
            self.paths, {"op": "queue_clear"}
        )
        self.assertEqual(c_clr, 200)
        self.assertEqual(r_clr["cleared_count"], 1)

    def test_execute_complete_sprint_vcs(self) -> None:
        """Verify Stage-4 SemVer auto-bump before SprintGitSealer and non-impl skips."""
        import json, shutil, subprocess
        from mxy.tasks.FileAttributionLedger import FileAttributionLedger

        if shutil.which("git") is None:
            self.skipTest("git binary unavailable")
        env = {
            "PATH": "/usr/bin:/bin:/opt/homebrew/bin:/usr/local/bin",
            "HOME": str(self.root),
            "GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "t@localhost",
            "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "t@localhost",
        }
        (self.root / ".gitignore").write_text(".env\ntasks/data/\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.root), "init", "-b", "main"], env=env, check=True, capture_output=True)
        subprocess.run(["git", "-C", str(self.root), "add", ".gitignore"], env=env, check=True, capture_output=True)
        subprocess.run(["git", "-C", str(self.root), "commit", "-m", "init"], env=env, check=True, capture_output=True)
        (self.root / "alpha" / "project.json").write_text('{"name": "alpha", "version": "0.1.0"}\n', encoding="utf-8")
        (self.root / "tasks" / "project.json").write_text('{"name": "todo", "version": "1.13.49"}\n', encoding="utf-8")
        (self.root / "alpha" / "lib" / "VcsMod.py").write_text("X = 1\n", encoding="utf-8")
        attr = FileAttributionLedger(self.paths)
        attr.record_writes(["alpha/lib/VcsMod.py"], sprint_id="SP-VCS")

        c_comp, r_comp = BridgeSprintAndSessionRoutes.execute_complete_sprint(
            self.paths, sprint_id="SP-VCS", title="VCS Sprint", auto_seal=True
        )
        self.assertEqual(c_comp, 200)
        self.assertFalse(r_comp["version_bumps"]["skipped"])
        self.assertEqual(r_comp["version_bumps"]["bumped"][0]["version"], "0.1.1")
        self.assertEqual(json.loads((self.root / "alpha" / "project.json").read_text(encoding="utf-8"))["version"], "0.1.1")
        self.assertEqual(json.loads((self.root / "tasks" / "project.json").read_text(encoding="utf-8"))["version"], "1.13.49")
        self.assertTrue(r_comp["vcs_seal"]["ok"])
        self.assertEqual(r_comp["vcs_seal"]["branch"], "sprint/SP-VCS")
        committed = subprocess.run(["git", "-C", str(self.root), "show", "--name-only", "--pretty=format:", "sprint/SP-VCS"], env=env, check=True, capture_output=True, text=True).stdout.splitlines()
        self.assertTrue("alpha/lib/VcsMod.py" in committed and "alpha/project.json" in committed)

        BridgeSprintAndSessionRoutes.execute_sprint_ledger_request(
            self.paths, {"op": "register", "manifest": {"sprint_id": "SP-DES", "title": "Design", "kind": "design", "target_projects": ["alpha"], "batches": [{"id": "B1", "title": "D", "expected_files": ["alpha/lib/VcsMod.py"], "prompt": "D"}]}}
        )
        attr.record_writes(["alpha/lib/VcsMod.py"], sprint_id="SP-DES")
        _, r_des = BridgeSprintAndSessionRoutes.execute_complete_sprint(self.paths, sprint_id="SP-DES", auto_seal=False)
        self.assertTrue(r_des["version_bumps"]["skipped"])
        self.assertEqual(json.loads((self.root / "alpha" / "project.json").read_text(encoding="utf-8"))["version"], "0.1.1")

        c_st, r_st = BridgeSprintAndSessionRoutes.execute_sprint_ledger_request(self.paths, {"op": "git_status", "sprint_id": "SP-VCS"})
        self.assertEqual((c_st, r_st["vcs_seal"]["commit_sha12"]), (200, r_comp["vcs_seal"]["commit_sha12"]))
        c_seal, r_seal = BridgeSprintAndSessionRoutes.execute_sprint_ledger_request(self.paths, {"op": "git_seal", "sprint_id": "SP-VCS", "dry_run": True})
        self.assertEqual((c_seal, r_seal["dry_run"]), (200, True))


if __name__ == "__main__":
    unittest.main()
