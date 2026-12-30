"""Unit tests for mxy.tasks.BridgeIngestAndQuarantineRoutes /ingest, quarantine, & gates."""

import contextlib
import io
import subprocess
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

from mxy.tasks.BridgeIngestAndQuarantineRoutes import (  # noqa: E402
    BridgeIngestAndQuarantineRoutes,
)
from mxy.tasks.BridgeWorkspaceCatalog import BridgeWorkspaceCatalog  # noqa: E402
from mxy.tasks.FileAttributionLedger import FileAttributionLedger  # noqa: E402
from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.SeatbeltTestRunner import SeatbeltTestRunner  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class _FakeIngestHandler:
    """Minimal HTTP handler stub recording JSON responses for /ingest and /apply-quarantine."""

    verbose = False

    def __init__(self, paths: WorkspacePaths) -> None:
        self.paths = paths
        self.responses: List[Tuple[int, Dict[str, Any], str]] = []

    def _send_json(self, status_code: int, payload: Dict[str, Any], origin: str = "") -> None:
        self.responses.append((status_code, payload, origin))


class TestBridgeIngestAndQuarantineRoutes(unittest.TestCase):
    """Verifies Mode B /ingest, 409/422 gates, quarantine overlay, and OO bounds."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for proj in ("alpha", "tasks"):
            for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                (self.root / proj / sub).mkdir(parents=True, exist_ok=True)
        (self.root / "hcip" / "data" / "tasks").mkdir(parents=True, exist_ok=True)
        (self.root / "hcip" / "data" / "tasks" / "hcip_todo_v11.md").write_text(
            "- [ ] **[P0-1]** Initial task\n", encoding="utf-8"
        )
        self.paths = WorkspacePaths(projects_root=self.root)
        self.paths.ensure_dirs()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_ingest_read_noop_base_hash_409_high_risk_422_and_patch_success(self) -> None:
        """Verify READ and EMAIL no-ops, 409/422 write gates, and surgical PATCH."""
        c_ro, r_ro = BridgeIngestAndQuarantineRoutes.execute_ingest(
            self.paths, raw_text="[READ]\nalpha/docs/MISSING.md\n[/READ]"
        )
        self.assertEqual(c_ro, 200)
        self.assertTrue(r_ro["read_only_noop"])

        c_er, r_er = BridgeIngestAndQuarantineRoutes.execute_ingest(
            self.paths, raw_text='[EMAIL_READ]\n{"query": "from:alice@example.com"}\n[/EMAIL_READ]'
        )
        self.assertEqual((c_er, r_er["email_only_noop"], r_er["written_files"]), (200, True, []))
        c_ed, r_ed = BridgeIngestAndQuarantineRoutes.execute_ingest(
            self.paths, raw_text='[EMAIL_DRAFT]\n{"to": ["a@example.com"], "subject": "Hi", "body_md": "Body."}\n[/EMAIL_DRAFT]'
        )
        self.assertEqual((c_ed, r_ed["email_only_noop"], r_ed["counts"]["EMAIL_DRAFT"]), (200, True, 1))

        c_ok, r_ok = BridgeIngestAndQuarantineRoutes.execute_ingest(
            self.paths,
            raw_text=(
                "[FILE:alpha/lib/python/mxy/alpha/Box.py]\n"
                '"""Box."""\n\nclass Box:\n    """Box."""\n    def val(self) -> int:\n        """Val."""\n        return 1\n'
                "[/FILE:alpha/lib/python/mxy/alpha/Box.py]"
            ),
        )
        self.assertEqual(c_ok, 200)
        self.assertIn("alpha/lib/python/mxy/alpha/Box.py", r_ok["written_files"])

        box_path = self.root / "alpha" / "lib" / "python" / "mxy" / "alpha" / "Box.py"
        stale_sha = BridgeWorkspaceCatalog.compute_sha12_text("stale = 0\n")
        c_409, r_409 = BridgeIngestAndQuarantineRoutes.execute_ingest(
            self.paths, raw_text="[FILE:alpha/lib/python/mxy/alpha/Box.py]\nx = 2\n[/FILE]",
            base_hashes={"alpha/lib/python/mxy/alpha/Box.py": stale_sha}
        )
        self.assertEqual(c_409, 409)
        self.assertTrue(r_409["conflict"])
        self.assertIn("return 1", box_path.read_text(encoding="utf-8"))

        c_422, r_422 = BridgeIngestAndQuarantineRoutes.execute_ingest(
            self.paths, raw_text="[FILE:Makefile]\nall:\n\t@true\n[/FILE:Makefile]"
        )
        self.assertEqual(c_422, 422)
        self.assertTrue(r_422["high_risk_blocked"])

        c_patch, r_patch = BridgeIngestAndQuarantineRoutes.execute_ingest(
            self.paths,
            raw_text=(
                "[PATCH:alpha/lib/python/mxy/alpha/Box.py]\n"
                "@@ replace Box.val\n"
                "    def val(self) -> int:\n"
                '        """Val."""\n'
                "        return 42\n"
                "[/PATCH:alpha/lib/python/mxy/alpha/Box.py]"
            ),
        )
        self.assertEqual(c_patch, 200)
        self.assertEqual(r_patch["counts"]["PATCH"], 1)
        self.assertIn("return 42", box_path.read_text(encoding="utf-8"))

    def test_execute_ingest_fast_oo_check_and_merge(self) -> None:
        import json as _json
        from mxy import tasks as _todo_pkg

        oversized_method = (
            "[FILE:alpha/lib/python/mxy/alpha/Oversized.py]\n"
            "class Oversized:\n    def huge(self) -> int:\n"
            + ("        v = 1\n" * 113)
            + "        return v\n[/FILE:alpha/lib/python/mxy/alpha/Oversized.py]"
        )
        c_oo, r_oo = BridgeIngestAndQuarantineRoutes.execute_ingest(self.paths, raw_text=oversized_method)
        self.assertEqual(c_oo, 200)
        self.assertTrue(r_oo["has_oo_debt"])
        self.assertEqual(r_oo["oo_debt_items"][0]["rel_path"], "alpha/lib/python/mxy/alpha/Oversized.py")
        self.assertIn("METHOD_LINE_CEILING_EXCEEDED", r_oo["oo_debt_items"][0]["codes"])
        self.assertLess(r_oo["timings_ms"].get("oo_check_ms", 0), 500)
        self.assertTrue((self.root / "alpha/lib/python/mxy/alpha/Oversized.py").is_file())

        backstop_mod = (
            "[FILE:alpha/lib/python/mxy/alpha/Backstop.py]\nclass Backstop:\n"
            + ("    K = 1\n" * 1105)
            + "[/FILE:alpha/lib/python/mxy/alpha/Backstop.py]"
        )
        c_bs, r_bs = BridgeIngestAndQuarantineRoutes.execute_ingest(self.paths, raw_text=backstop_mod)
        self.assertEqual(c_bs, 422)
        self.assertTrue(r_bs["quarantined"] and r_bs["oo_backstop_exceeded"])
        self.assertFalse((self.root / "alpha/lib/python/mxy/alpha/Backstop.py").exists())

        rel = "alpha/lib/python/mxy/alpha/MergeMe.py"
        abs_p = self.root / rel
        abs_p.parent.mkdir(parents=True, exist_ok=True)
        base_src = "class MergeMe:\n    def run(self) -> tuple:\n        top = 1\n        mid = 2\n        keep = 3\n        bot = 4\n        return (top, bot)\n"
        base_sha = _todo_pkg.GitThreeWayMerger(self.paths).cache_base_text(rel, base_src, source_route="/pack")
        abs_p.write_text(base_src.replace("top = 1", "top = 10"), encoding="utf-8")

        patch_collide = f"[PATCH:{rel}]\n@@ replace MergeMe.run\ndef run(self) -> tuple:\n    top = 99\n    mid = 2\n    keep = 3\n    bot = 4\n    return (top, bot)\n[/PATCH:{rel}]"
        c_409, r_409 = BridgeIngestAndQuarantineRoutes.execute_ingest(self.paths, raw_text=patch_collide, base_hashes={rel: base_sha[:12]})
        self.assertEqual(c_409, 409)
        self.assertTrue(r_409["conflict"])
        self.assertIn("MergeMe.py", _json.dumps(r_409))

        patch_disjoint = f"[PATCH:{rel}]\n@@ replace MergeMe.run\ndef run(self) -> tuple:\n    top = 1\n    mid = 2\n    keep = 3\n    bot = 40\n    return (top, bot)\n[/PATCH:{rel}]"
        c_m, _ = BridgeIngestAndQuarantineRoutes.execute_ingest(self.paths, raw_text=patch_disjoint, base_hashes={rel: base_sha[:12]})
        self.assertEqual(c_m, 200)
        merged_txt = abs_p.read_text(encoding="utf-8")
        self.assertTrue("top = 10" in merged_txt and "bot = 40" in merged_txt)

    def test_quarantine_save_overlay_and_apply_quarantine_http_routes(self) -> None:
        """Verifies quarantine_id, pending guard, 4-bucket receipts, logs, & /status."""
        from mxy.tasks.BridgeRuntimeCoordinator import BridgeRuntimeCoordinator
        from mxy.tasks.BridgeStatusSnapshotBuilder import BridgeStatusSnapshotBuilder

        handler = _FakeIngestHandler(self.paths)
        handler.BRIDGE_VERSION = "1.13.5"
        handler.read_last_test_status = lambda *a, **k: {}
        handler.peek_pending_sprint_launch = lambda *a, **k: None
        raw_pair = "[FILE:alpha/lib/good.py]\na = 1\n[/FILE]\n[FILE:alpha/lib/bad.py]\ndef broken(:\n[/FILE]"
        log_buf = io.StringIO()
        with contextlib.redirect_stdout(log_buf):
            self.assertTrue(BridgeIngestAndQuarantineRoutes.handle_post_route(handler, "/ingest", {"raw_text": raw_pair, "turn_number": 9}, "https://gemini.google.com", req_session_id="gemx:705", req_tab_id=705, req_chat_scope="/app/chat705"))
        c1, r1, _ = handler.responses[-1]
        self.assertEqual((c1, r1["quarantined"], r1["staged_quarantine_files"]), (400, True, ["alpha/lib/good.py"]))
        qid = r1["quarantine_id"]
        self.assertTrue(str(qid).startswith("gemx_705_t9_"))
        self.assertTrue("INGEST_QUARANTINE" in log_buf.getvalue())

        snap = BridgeStatusSnapshotBuilder.buildUncached(handler, self.paths, type(handler), BridgeRuntimeCoordinator, "gemx:705", 705, "/app/chat705", None, None, "gemx:705", "gemx_705", 11)
        self.assertEqual(snap["pending_quarantine"]["quarantine_id"], qid)
        self.assertEqual(snap["pending_quarantine"]["staged_files"], ["alpha/lib/good.py"])

        self.assertTrue(BridgeIngestAndQuarantineRoutes.handle_post_route(handler, "/apply-quarantine", {}, "https://gemini.google.com", req_session_id="gemx:705", req_tab_id=705, req_chat_scope="/app/chat705"))
        self.assertEqual((handler.responses[-1][0], handler.responses[-1][1]["staged_quarantine_files"]), (400, ["alpha/lib/good.py"]))

        with contextlib.redirect_stdout(io.StringIO()):
            BridgeIngestAndQuarantineRoutes.handle_post_route(handler, "/ingest", {"raw_text": "[FILE:alpha/lib/side.py]\ns = 1\n[/FILE]"}, "https://gemini.google.com", req_session_id="gemx:705", req_tab_id=705, req_chat_scope="/app/chat705")
        self.assertEqual(handler.responses[-1][1]["pending_quarantine"]["quarantine_id"], qid)
        self.assertTrue("staged file" in str(handler.responses[-1][1].get("pending_quarantine_warning") or ""))

        with contextlib.redirect_stdout(io.StringIO()):
            BridgeIngestAndQuarantineRoutes.handle_post_route(handler, "/ingest", {"raw_text": "[FILE:alpha/lib/side.py]\ns = 2\n[/FILE]", "merge_quarantine": False}, "https://gemini.google.com", req_session_id="gemx:705", req_tab_id=705, req_chat_scope="/app/chat705")
        self.assertIsNone(handler.responses[-1][1].get("pending_quarantine_warning"))
        self.assertEqual(handler.responses[-1][1]["merge_quarantine_mode"], "delta_only")

        fix_buf = io.StringIO()
        fix_req = {"raw_text": "[FILE:alpha/lib/bad.py]\ndef fixed() -> int:\n    return 7\n[/FILE]", "merge_quarantine": True, "quarantine_id": qid, "turn_number": 11}
        with contextlib.redirect_stdout(fix_buf):
            self.assertTrue(BridgeIngestAndQuarantineRoutes.handle_post_route(handler, "/ingest", fix_req, "https://gemini.google.com", req_session_id="gemx:705", req_tab_id=705, req_chat_scope="/app/chat705"))
        c_fix, r_fix, _ = handler.responses[-1]
        self.assertEqual((c_fix, r_fix["promoted_from_quarantine"], r_fix["quarantine_id"]), (200, True, qid))
        self.assertEqual((r_fix["direct_files_written"], r_fix["quarantine_files_promoted"], r_fix["total_mutations"]), (["alpha/lib/bad.py"], ["alpha/lib/good.py"], 2))
        self.assertTrue((self.root / "alpha/lib/good.py").is_file() and (self.root / "alpha/lib/bad.py").is_file())
        out_txt = fix_buf.getvalue()
        self.assertTrue("INGEST_START" in out_txt and "INGEST_OP op=OVERLAY_PROMOTE rel_path=alpha/lib/good.py" in out_txt and "INGEST_COMMIT" in out_txt)

        BridgeIngestAndQuarantineRoutes.handle_post_route(handler, "/ingest", fix_req, "https://gemini.google.com", req_session_id="gemx:705", req_tab_id=705, req_chat_scope="/app/chat705")
        self.assertEqual((handler.responses[-1][0], handler.responses[-1][1]["stale_quarantine"]), (409, True))

        snap2 = BridgeStatusSnapshotBuilder.buildUncached(handler, self.paths, type(handler), BridgeRuntimeCoordinator, "gemx:705", 705, "/app/chat705", None, None, "gemx:705", "gemx_705", 11)
        self.assertIsNone(snap2["pending_quarantine"])

    def test_cross_chat_ingest_isolates_sprint_ledgers_and_refuses_foreign_sprint_updates(self) -> None:
        from mxy.tasks.SprintStateLedger import SprintStateLedger

        mgr = SprintStateLedger(self.paths)
        mgr.register_or_update_sprint(
            { "sprint_id": "sprint-chat-one", "title": "Chat One Sprint",
            "target_projects": ["alpha"], "batches": [
            {"id": "B1", "title": "One B1", "gear": "HIGH", "expected_files": ["alpha/lib/one.py"], "prompt": "One"}
            ], }, session_id="gemx:11", tab_id=11, chat_scope="/app/chat-one"
        )
        mgr.register_or_update_sprint(
            { "sprint_id": "sprint-chat-two", "title": "Chat Two Sprint",
            "target_projects": ["alpha"], "batches": [
            {"id": "B1", "title": "Two B1", "gear": "HIGH", "expected_files": ["alpha/lib/two.py"], "prompt": "Two"}
            ], }, session_id="gemx:22", tab_id=22, chat_scope="/app/chat-two"
        )
        active_before = self.paths.active_sprint_path.read_text(encoding="utf-8")

        # 1. Chat One (/app/chat-one) ingests FILE + SPRINT_UPDATE while active_sprint.json points to sprint-chat-two
        handler = _FakeIngestHandler(self.paths)
        upd_one = (
            '[SPRINT_UPDATE]\n{"op":"append","batches":[{"id":"B1-yard","title":"Yard",'
            '"gear":"MED","expected_files":["alpha/lib/yard.py"],"prompt":"Yard"}]}\n[/SPRINT_UPDATE]\n'
            "[FILE:alpha/lib/one.py]\ndef one() -> int:\n    return 1\n[/FILE:alpha/lib/one.py]"
        )
        BridgeIngestAndQuarantineRoutes.handle_post_route(
            handler, "/ingest", {"raw_text": upd_one, "source_label": "gemx-turn-3"},
            "https://gemini.google.com", req_session_id="gemx:11", req_tab_id=11, req_chat_scope="/app/chat-one",
        )
        self.assertEqual(handler.responses[-1][0], 200)
        l_one = mgr.load_ledger("sprint-chat-one")
        l_two = mgr.load_ledger("sprint-chat-two")
        assert l_one is not None and l_two is not None
        self.assertEqual([b["id"] for b in l_one["batches"]], ["B1", "B1-yard"])
        self.assertEqual([b["id"] for b in l_two["batches"]], ["B1"])
        self.assertEqual(self.paths.active_sprint_path.read_text(encoding="utf-8"), active_before)

        # 2. Foreign chat omitting sprint_id or passing mismatched sprint_id is refused (409)
        bad_upd = (
            '[SPRINT_UPDATE]\n{"op":"append","batches":[{"id":"B9-poison","title":"Poison",'
            '"gear":"LOW","expected_files":["alpha/lib/p.py"],"prompt":"P"}]}\n[/SPRINT_UPDATE]'
        )
        BridgeIngestAndQuarantineRoutes.handle_post_route(
            handler, "/ingest", {"raw_text": bad_upd, "sprint_id": "sprint-chat-two"},
            "https://gemini.google.com", req_session_id="gemx:11", req_tab_id=11, req_chat_scope="/app/chat-one",
        )
        self.assertEqual(handler.responses[-1][0], 409)
        BridgeIngestAndQuarantineRoutes.handle_post_route(
            handler, "/ingest", {"raw_text": bad_upd, "sprint_id": "sprint-missing"},
            "https://gemini.google.com", req_session_id="gemx:99", req_tab_id=99, req_chat_scope="/app/chat-foreign",
        )
        self.assertEqual(handler.responses[-1][0], 409)
        BridgeIngestAndQuarantineRoutes.handle_post_route(
            handler, "/ingest", {"raw_text": bad_upd},
            "https://gemini.google.com", req_session_id="gemx:99", req_tab_id=99, req_chat_scope="/app/chat-foreign",
        )
        self.assertEqual(handler.responses[-1][0], 409)
        l_two_after = mgr.load_ledger("sprint-chat-two")
        assert l_two_after is not None
        self.assertEqual([b["id"] for b in l_two_after["batches"]], ["B1"])
        self.assertEqual(self.paths.active_sprint_path.read_text(encoding="utf-8"), active_before)

    def test_disjoint_project_ingest_runs_concurrently_during_active_test_lock(self) -> None:
        """Proves /ingest on beta does not wait on an active /run-tests lock on alpha."""
        import threading
        import time
        from mxy.tasks.BridgeConcurrencyCoordinator import BridgeConcurrencyCoordinator

        for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
            (self.root / "beta" / sub).mkdir(parents=True, exist_ok=True)
        BridgeConcurrencyCoordinator.reset_state()

        test_held = threading.Event()
        release_test = threading.Event()

        def hold_alpha_test_lock() -> None:
            tok, _ = BridgeConcurrencyCoordinator.acquire_locks(
                "/run-tests", BridgeConcurrencyCoordinator.MODE_TEST, ["alpha"], "gemx:1"
            )
            test_held.set()
            release_test.wait(timeout=5.0)
            BridgeConcurrencyCoordinator.release_locks(tok)

        bg = threading.Thread(target=hold_alpha_test_lock)
        bg.start()
        self.assertTrue(test_held.wait(timeout=5.0))

        try:
            t0 = time.monotonic()
            code_b, resp_b = BridgeIngestAndQuarantineRoutes.execute_ingest(
                self.paths,
                raw_text="[FILE:beta/lib/fast.py]\ndef fast() -> int:\n    return 42\n[/FILE:beta/lib/fast.py]",
                origin_session_id="gemx:2",
                origin_tab_id=2,
            )
            elapsed_b = time.monotonic() - t0
            self.assertEqual(code_b, 200)
            self.assertTrue(resp_b["ok"])
            self.assertEqual(resp_b["timings_ms"]["queued_ms"], 0)
            self.assertLess(elapsed_b, 1.0)
            self.assertTrue((self.root / "beta" / "lib" / "fast.py").is_file())
        finally:
            release_test.set()
            bg.join(timeout=5.0)
            BridgeConcurrencyCoordinator.reset_state()

    def test_handle_post_route_open_in_emacs(self) -> None:
        probe_doc = self.root / "config" / "probe" / "policy.md"
        probe_doc.parent.mkdir(parents=True, exist_ok=True)
        probe_doc.write_text("# Probe Policy\n", encoding="utf-8")
        app_raw = "[APPEND:config/probe/policy.md]\n## Extra Rule\n\nBody.\n[/APPEND:config/probe/policy.md]"
        c_gate, r_gate = BridgeIngestAndQuarantineRoutes.execute_ingest(self.paths, raw_text=app_raw, allow_high_risk=False)
        self.assertEqual(c_gate, 422)
        self.assertTrue(r_gate["high_risk_blocked"])

        c_ok, r_ok = BridgeIngestAndQuarantineRoutes.execute_ingest(self.paths, raw_text=app_raw, allow_high_risk=True)
        self.assertEqual(c_ok, 200)
        self.assertEqual(r_ok["counts"]["APPEND"], 1)
        self.assertIn("config/probe/policy.md", r_ok["written_files"])

        q_err = self.paths.todo_engine_data_dir / ".quarantine" / "gemx_77" / "ERRORS.txt"
        q_err.parent.mkdir(parents=True, exist_ok=True)
        q_err.write_text("Syntax error on line 8\n", encoding="utf-8")

        handler = _FakeIngestHandler(self.paths)
        self.assertTrue(BridgeIngestAndQuarantineRoutes.handle_post_route(handler, "/open-in-emacs", {"line": 8}, "https://gemini.google.com", req_session_id="gemx:77", req_tab_id=77))
        self.assertEqual(handler.responses[-1][0], 200)
        self.assertEqual((handler.responses[-1][1]["abs_path"], handler.responses[-1][1]["line"]), (str(q_err.resolve()), 8))

        BridgeIngestAndQuarantineRoutes.handle_post_route(handler, "/open-in-emacs", {"rel_path": "../escape.py"}, "https://gemini.google.com")
        self.assertEqual(handler.responses[-1][0], 400)
        BridgeIngestAndQuarantineRoutes.handle_post_route(handler, "/open-in-emacs", {"rel_path": "config/probe/policy.md", "eval": "(kill-emacs)"}, "https://gemini.google.com")
        self.assertEqual(handler.responses[-1][0], 400)

    def test_execute_ingest_oo_granularity_bounds(self) -> None:
        """Verify BridgeIngestAndQuarantineRoutes and HodoBridgeHandler pass OoGranularityVerifier."""
        verifier = OoGranularityVerifier(PROJECTS_ROOT)
        for leaf in ("BridgeIngestAndQuarantineRoutes.py", "BridgePostApplyFinalizer.py"):
            src_path = PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / leaf
            violations = verifier.inspect_python_file(
                f"tasks/lib/python/mxy/tasks/{leaf}",
                src_path.read_text(encoding="utf-8"),
            )
            self.assertEqual(violations, [], msg=f"Violations in {leaf}: {violations}")

        router_path = PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "HodoBridgeHandler.py"
        tight_verifier = OoGranularityVerifier(
            PROJECTS_ROOT,
            monolith_baselines={"tasks/lib/python/mxy/tasks/HodoBridgeHandler.py": 625},
        )
        self.assertEqual(tight_verifier.verify_file(router_path), [])

    def test_execute_ingest_multipart_ledger_credit(self) -> None:
        """Verify batch-scoped FILE_PART isolation and external_writes assembly credit."""
        from mxy.tasks.AtomicFileStager import AtomicFileStager
        from mxy.tasks.SprintStateLedger import SprintStateLedger

        mgr, rel = SprintStateLedger(self.paths), "alpha/lib/python/mxy/alpha/MultiPartSvc.py"
        mgr.register_or_update_sprint(
            {"sprint_id": "P2.6-mp", "title": "Multipart Credit Sprint", "target_projects": ["alpha"], "batches": [
                {"id": "B1", "title": "First", "gear": "MED", "expected_files": ["alpha/lib/one.py"], "prompt": "One"},
                {"id": "B2", "title": "Second", "gear": "MED", "expected_files": [rel], "prompt": "Two"},
            ]},
            session_id="gemx:33", tab_id=33, chat_scope="/app/mp-chat",
        )
        stale_stager = AtomicFileStager(self.paths, scope_id="gemx:33", sprint_id="P2.6-mp", batch_id="B1")
        with contextlib.redirect_stdout(io.StringIO()):
            stale_stager.stage_or_assemble_parts([(rel, self.root / rel, 1, 2, "class BrokenFromB1:\n")], "stale-b1")
        ledger = mgr.load_ledger("P2.6-mp")
        assert ledger is not None
        ledger["current_batch_index"], ledger["batches"][0]["status"] = 1, "DONE"
        mgr.save_ledger(ledger)

        handler = _FakeIngestHandler(self.paths)
        p1_raw = f'[FILE:{rel} PART=1/2]\n"""Multipart service."""\n\nclass MultiPartSvc:\n    """Multipart service."""\n[/FILE:{rel}]'
        BridgeIngestAndQuarantineRoutes.handle_post_route(handler, "/ingest", {"raw_text": p1_raw, "sprint_id": "P2.6-mp"}, "https://gemini.google.com", req_session_id="gemx:33", req_tab_id=33, req_chat_scope="/app/mp-chat")
        self.assertEqual((handler.responses[-1][0], len(handler.responses[-1][1]["pending_parts"]), stale_stager.inspect_pending_parts(None)), (200, 1, []))

        p2_raw = f'[FILE:{rel} PART=2/2]\n    def compute(self) -> int:\n        """Return constant."""\n        return 77\n[/FILE:{rel}]'
        BridgeIngestAndQuarantineRoutes.handle_post_route(handler, "/ingest", {"raw_text": p2_raw, "sprint_id": "P2.6-mp"}, "https://gemini.google.com", req_session_id="gemx:33", req_tab_id=33, req_chat_scope="/app/mp-chat")
        code2, resp2, _ = handler.responses[-1]
        self.assertEqual((code2, resp2["pending_parts"]), (200, []))
        self.assertIn(rel, resp2["written_files"])
        self.assertIn("return 77", (self.root / rel).read_text(encoding="utf-8"))
        updated = mgr.load_ledger("P2.6-mp")
        assert updated is not None
        b2 = updated["batches"][1]
        self.assertTrue(any(w.get("rel_path") == rel for w in b2.get("external_writes") or []))
        self.assertIn(rel, b2.get("current_digests") or {})

    def test_execute_ingest_adopts_continuation(self) -> None:
        """Auto-adopt rotated continuation chat_scope, tab_id, and session_id on /ingest and /apply-quarantine."""
        from mxy.tasks.SprintStateLedger import SprintStateLedger

        mgr = SprintStateLedger(self.paths)
        mgr.register_or_update_sprint(
            {"sprint_id": "P0-SAFE-CONT", "title": "Continuation Adoption Sprint", "target_projects": ["alpha"], "batches": [
                {"id": "B1", "title": "First", "gear": "HIGH", "expected_files": ["alpha/lib/cont1.py"], "prompt": "One"},
                {"id": "B2", "title": "Second", "gear": "MED", "expected_files": ["alpha/lib/cont2.py"], "prompt": "Two"},
            ]},
            session_id="gemx:10", tab_id=10, chat_scope="/app/chat-seed-10",
        )
        handler = _FakeIngestHandler(self.paths)
        cont_payload = '[SPRINT_UPDATE]\n{"op":"append","batches":[{"id":"B3","title":"Third","gear":"MED","expected_files":["alpha/lib/cont3.py"],"prompt":"Three"}]}\n[/SPRINT_UPDATE]\n[FILE:alpha/lib/cont1.py]\ndef cont_one() -> int:\n    return 101\n[/FILE:alpha/lib/cont1.py]'
        BridgeIngestAndQuarantineRoutes.handle_post_route(handler, "/ingest", {"raw_text": cont_payload, "sprint_id": "P0-SAFE-CONT"}, "https://gemini.google.com", req_session_id="gemx:44", req_tab_id=44, req_chat_scope="/u/1/app/chat-cont-44")
        self.assertEqual(handler.responses[-1][0], 200)
        led_b1 = mgr.load_ledger("P0-SAFE-CONT")
        assert led_b1 is not None
        self.assertEqual((led_b1["chat_scope"], led_b1["tab_id"], led_b1["session_id"]), ("/u/1/app/chat-cont-44", 44, "gemx:44"))
        self.assertEqual([b["id"] for b in led_b1["batches"]], ["B1", "B2", "B3"])
        self.assertTrue(any(w.get("rel_path") == "alpha/lib/cont1.py" for w in led_b1["batches"][0]["external_writes"]))

        mgr.record_batch_test_result("P0-SAFE-CONT", passed=True)
        BridgeIngestAndQuarantineRoutes.handle_post_route(handler, "/ingest", {"raw_text": "[FILE:alpha/lib/cont2.py]\ndef broken(:\n[/FILE:alpha/lib/cont2.py]", "sprint_id": "P0-SAFE-CONT"}, "https://gemini.google.com", req_session_id="gemx:66", req_tab_id=66, req_chat_scope="/u/1/app/chat-cont-66")
        self.assertEqual(handler.responses[-1][0], 400)
        q_file = self.paths.todo_engine_data_dir / ".quarantine" / "gemx_66" / "files" / "alpha" / "lib" / "cont2.py"
        q_file.write_text("def cont_two() -> int:\n    return 202\n", encoding="utf-8")
        (self.paths.todo_engine_data_dir / ".quarantine" / "gemx_66" / "ERRORS.txt").unlink(missing_ok=True)
        BridgeIngestAndQuarantineRoutes.handle_post_route(handler, "/apply-quarantine", {"sprint_id": "P0-SAFE-CONT"}, "https://gemini.google.com", req_session_id="gemx:66", req_tab_id=66, req_chat_scope="/u/1/app/chat-cont-66")
        self.assertEqual(handler.responses[-1][0], 200)
        led_b2 = mgr.load_ledger("P0-SAFE-CONT")
        assert led_b2 is not None
        self.assertEqual((led_b2["chat_scope"], led_b2["tab_id"], led_b2["session_id"]), ("/u/1/app/chat-cont-66", 66, "gemx:66"))
        self.assertEqual(mgr.load_active_index()["chat_scopes"]["/u/1/app/chat-cont-66"]["sprint_id"], "P0-SAFE-CONT")

    def test_execute_ingest_auto_format_and_md_lead(self) -> None:
        """Verifies optional auto_format on /ingest, Seatbelt skip, and >100c MD quarantine."""
        import subprocess

        class _FmtValidator:
            """Deterministic CodeValidator seam formatting Python via 80-col stub."""

            def __new__(cls) -> Any:
                from mxy.tasks.CodeValidator import CodeValidator

                return CodeValidator(
                    which_fn=lambda b: "/opt/bin/ruff" if b == "ruff" else None,
                    run_cmd=lambda argv, **_kw: subprocess.CompletedProcess(
                        argv,
                        0,
                        stdout='"""Formatted."""\n\n\nclass Neat:\n    """Neat."""\n\n    def val(self) -> int:\n        """Val."""\n        return 9\n',
                        stderr="",
                    ),
                )

        class _FmtBridge:
            verbose = False
            CodeValidator = _FmtValidator

        class _SeatbeltMissingBinBridge:
            verbose = False

            class CodeValidator:
                def __new__(cls) -> Any:
                    from mxy.tasks.CodeValidator import CodeValidator

                    return CodeValidator(which_fn=lambda _b: None)

        rel_py = "alpha/lib/python/mxy/alpha/Neat.py"
        raw_unformatted = (
            f"[FILE:{rel_py}]\n"
            '"""Formatted."""\nclass Neat:\n    """Neat."""\n    def val(self)->int:\n        """Val."""\n        return 9\n'
            f"[/FILE:{rel_py}]"
        )
        code_fmt, res_fmt = BridgeIngestAndQuarantineRoutes.execute_ingest(
            self.paths, raw_text=raw_unformatted, auto_format=True, bridge_cls=_FmtBridge
        )
        self.assertEqual(code_fmt, 200)
        self.assertIn(rel_py, res_fmt["written_files"])
        self.assertIn("def val(self) -> int:", (self.root / rel_py).read_text(encoding="utf-8"))

        rel_jb = "alpha/lib/python/mxy/alpha/Jailed.py"
        raw_jailed = (
            f"[FILE:{rel_jb}]\n"
            '"""Jailed."""\n\nclass Jailed:\n    """Jailed."""\n\n    def ok(self) -> int:\n        """Ok."""\n        return 1\n'
            f"[/FILE:{rel_jb}]"
        )
        code_jail, _ = BridgeIngestAndQuarantineRoutes.execute_ingest(
            self.paths, raw_text=raw_jailed, auto_format=True, bridge_cls=_SeatbeltMissingBinBridge
        )
        self.assertEqual(code_jail, 200)
        self.assertTrue((self.root / rel_jb).is_file())

        over_100 = "L" * 104
        bad_md = f"[FILE:alpha/docs/OVER.md]\n# Doc\n\n- **{over_100}:** Too long.\n[/FILE:alpha/docs/OVER.md]"
        code_md, res_md = BridgeIngestAndQuarantineRoutes.execute_ingest(self.paths, raw_text=bad_md)
        self.assertEqual(code_md, 400)
        self.assertTrue(res_md["quarantined"])
        self.assertIn("exceeds 100 chars", res_md["error"])

    def test_execute_ingest_quarantine_hunk_merge(self) -> None:
        """Preserve non-overlapping __imports__ and method hunks on merge_quarantine."""
        rel = "alpha/lib/python/mxy/alpha/PatchShard.py"
        abs_p = self.root / rel
        abs_p.parent.mkdir(parents=True, exist_ok=True)
        abs_p.write_text(
            '"""Shard."""\n\nimport sys\n\n\nclass PatchShard:\n'
            '    """Shard."""\n\n'
            "    def keep_edit(self) -> int:\n"
            '        """Keep."""\n        return 1\n\n'
            "    def fix_me(self) -> int:\n"
            '        """Fix."""\n        return 2\n',
            encoding="utf-8",
        )
        t1 = (
            f"[PATCH:{rel}]\n"
            "@@ replace __imports__\nimport json\nimport sys\n\n"
            "@@ replace PatchShard.keep_edit\ndef keep_edit(self) -> int:\n"
            '    """Keep."""\n    return 11\n\n'
            "@@ replace PatchShard.typo_missing\ndef typo_missing(self) -> int:\n    return 0\n"
            f"[/PATCH:{rel}]"
        )
        c1, r1 = BridgeIngestAndQuarantineRoutes.execute_ingest(
            self.paths, raw_text=t1, origin_session_id="gemx:51", origin_tab_id=51
        )
        self.assertEqual(c1, 400)
        self.assertTrue(r1["quarantined"])

        t2 = (
            f"[PATCH:{rel}]\n"
            "@@ replace PatchShard.fix_me\ndef fix_me(self) -> int:\n"
            '    """Fix."""\n    return 22\n'
            f"[/PATCH:{rel}]"
        )
        c2, r2 = BridgeIngestAndQuarantineRoutes.execute_ingest(
            self.paths,
            raw_text=t2,
            merge_quarantine=True,
            origin_session_id="gemx:51",
            origin_tab_id=51,
        )
        self.assertEqual(c2, 200, msg=str(r2))
        merged = abs_p.read_text(encoding="utf-8")
        self.assertTrue("import json\n" in merged)
        self.assertTrue("return 11\n" in merged)
        self.assertTrue("return 22\n" in merged)

    def test_execute_ingest_new_12kb_and_done_claim(self) -> None:
        """Accept >12 KB [FILE:...] intra-batch repairs, refresh hashes, & clear DONE claims."""
        from mxy.tasks.BridgeSessionAndLeaseRoutes import BridgeSessionAndLeaseRoutes
        from mxy.tasks.SprintStateLedger import SprintStateLedger

        rel = "alpha/lib/python/mxy/alpha/LargeBatchMod.py"
        mgr = SprintStateLedger(self.paths)
        mgr.register_or_update_sprint(
            {
                "sprint_id": "SPR-12K-NEW",
                "title": "New 12KB Repair Sprint",
                "target_projects": ["alpha"],
                "batches": [
                    {"id": "B1", "title": "Create", "expected_files": [rel], "run_tests": True},
                    {"id": "B2", "title": "Next", "expected_files": [rel], "run_tests": True},
                ],
            },
            session_id="gemx:61",
            tab_id=61,
            chat_scope="/app/c-12k",
        )
        pad = "".join(
            f"    CONST_ENTRY_{i:03d} = 'segment_payload_{i:03d}'\n"
            for i in range(300)
        )
        v1 = (
            '"""Large new module."""\n\nclass LargeBatchMod:\n'
            '    """Large."""\n\n' + pad + "\n    def run(self) -> int:\n"
            '        """Run."""\n        return 1\n'
        )
        b_hashes: Dict[str, str] = {}
        c1, r1 = BridgeIngestAndQuarantineRoutes.execute_ingest(
            self.paths,
            raw_text=f"[FILE:{rel}]\n{v1}[/FILE:{rel}]",
            base_hashes=b_hashes,
            origin_session_id="gemx:61",
            origin_tab_id=61,
            origin_chat_scope="/app/c-12k",
            sprint_id="SPR-12K-NEW",
            batch_id="B1",
        )
        self.assertEqual(c1, 200)
        self.assertGreaterEqual((self.root / rel).stat().st_size, 12288)
        sha1 = b_hashes[rel]
        self.assertEqual(r1["refreshed_base_hashes"][rel], sha1)

        v2 = v1.replace("return 1", "return 77")
        c2, r2 = BridgeIngestAndQuarantineRoutes.execute_ingest(
            self.paths,
            raw_text=f"[FILE:{rel}]\n{v2}[/FILE:{rel}]",
            base_hashes=b_hashes,
            origin_session_id="gemx:61",
            origin_tab_id=61,
            origin_chat_scope="/app/c-12k",
            sprint_id="SPR-12K-NEW",
            batch_id="B1",
        )
        self.assertEqual(c2, 200, msg=str(r2))
        self.assertNotEqual(b_hashes[rel], sha1)
        self.assertEqual(b_hashes[rel], r2["refreshed_base_hashes"][rel])
        self.assertTrue("return 77" in (self.root / rel).read_text(encoding="utf-8"))

        broker = BridgeSessionAndLeaseRoutes.get_session_broker(self.paths)
        broker.sync_session(
            session_id="gemx:61",
            sprint_id="SPR-12K-NEW",
            chat_scope="/app/c-12k",
            batch_id="B1",
            line_claims={rel: [(1, 10)]},
        )
        mgr.record_batch_test_result("SPR-12K-NEW", passed=True)
        BridgeIngestAndQuarantineRoutes.execute_ingest(
            self.paths,
            raw_text="[READ]\nalpha/docs/NONE.md\n[/READ]",
            origin_session_id="gemx:61",
            origin_tab_id=61,
            origin_chat_scope="/app/c-12k",
            sprint_id="SPR-12K-NEW",
        )
        self.assertEqual(
            broker.check_write_conflicts(
                session_id="gemx:99",
                patch_entries=[(rel, self.root / rel, "@@ replace LargeBatchMod.run\ndef run(self) -> int:\n    return 88\n")],
            ),
            [],
        )

    def test_ingest_seq_test_run_id_and_turn_attrib(self) -> None:
        """Stamps monotonic ingest_seq/test_run_id and records turn/prev_sha256 attributions."""
        class _FastRunner(SeatbeltTestRunner):
            def __init__(self, paths: WorkspacePaths) -> None:
                super().__init__(paths, allow_unsandboxed_fallback=True, run_cmd=lambda argv, **_kw: subprocess.CompletedProcess(argv, 0, stdout="OK\n", stderr=""))

        class _SeqHandler(_FakeIngestHandler):
            SeatbeltTestRunner = _FastRunner

        handler = _SeqHandler(self.paths)
        rel = "alpha/lib/python/mxy/alpha/SeqMod.py"
        v1 = '"""SeqMod."""\n\nX = 1\n'
        with contextlib.redirect_stdout(io.StringIO()):
            BridgeIngestAndQuarantineRoutes.handle_post_route(
                handler, "/ingest",
                {"raw_text": f"[FILE:{rel}]\n{v1}[/FILE:{rel}]", "run_tests": True, "sprint_id": "SP-SEQ", "batch_id": "b1", "source_label": "gemx-turn-3"},
                "https://gemini.google.com", req_session_id="gemx:73", req_tab_id=73, req_chat_scope="/app/c-seq",
            )
        c1, r1, _ = handler.responses[-1]
        self.assertEqual((c1, r1["ingest_seq"], r1["test_run_id"]), (200, 1, 1))
        self.assertEqual((r1["test_result"]["ingest_seq"], r1["test_result"]["test_run_id"]), (1, 1))
        attr_ledger = FileAttributionLedger(self.paths)
        rec1 = attr_ledger.get_attribution(rel)
        assert rec1 is not None
        self.assertEqual((rec1["writer_kind"], rec1["sprint_id"], rec1["batch_id"], rec1["chat_scope"], rec1["turn"]), ("sprint_ingest", "SP-SEQ", "b1", "/app/c-seq", 3))
        self.assertIsNone(rec1["prev_sha256"])

        BridgeIngestAndQuarantineRoutes.handle_post_route(
            handler, "/ingest", {"raw_text": f"[FILE:{rel}]\ndef broken(:\n[/FILE:{rel}]"},
            "https://gemini.google.com", req_session_id="gemx:73", req_tab_id=73, req_chat_scope="/app/c-seq",
        )
        self.assertEqual((handler.responses[-1][0], handler.responses[-1][1]["ingest_seq"]), (400, 2))
        q_dir = self.paths.todo_engine_data_dir / ".quarantine" / "gemx_73"
        (q_dir / "files" / rel).write_text('"""SeqMod."""\n\nX = 2\n', encoding="utf-8")
        (q_dir / "ERRORS.txt").unlink(missing_ok=True)

        with contextlib.redirect_stdout(io.StringIO()):
            BridgeIngestAndQuarantineRoutes.handle_post_route(
                handler, "/apply-quarantine",
                {"run_tests": True, "sprint_id": "SP-SEQ", "batch_id": "b1", "turnNumber": 5},
                "https://gemini.google.com", req_session_id="gemx:73", req_tab_id=73, req_chat_scope="/app/c-seq",
            )
        c3, r3, _ = handler.responses[-1]
        self.assertEqual((c3, r3["ingest_seq"], r3["test_run_id"]), (200, 3, 2))
        self.assertEqual(r3["test_result"]["ingest_seq"], 3)
        rec3 = attr_ledger.get_attribution(rel)
        assert rec3 is not None
        self.assertEqual((rec3["turn"], rec3["prev_sha256"]), (5, rec1["sha256"]))
        self.assertEqual(attr_ledger.load()["ingest_seq"], 3)


if __name__ == "__main__":
    unittest.main()
