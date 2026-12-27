#!/usr/bin/env python3
"""Unit tests for mxy.tasks.GeminiChatArchiveService archival, listing, and @chat: shorthands."""

import inspect
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Any, Dict, List
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
if str(LIB_PYTHON) not in sys.path:
    sys.path.insert(0, str(LIB_PYTHON))

from mxy.qs.takeout.gemini.ChatDigestBundler import ChatDigestBundler  # noqa: E402
from mxy.qs.takeout.gemini.GeminiChatMirrorStore import GeminiChatMirrorStore  # noqa: E402
from mxy.tasks.GeminiChatArchiveService import GeminiChatArchiveService  # noqa: E402
from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class TestGeminiChatArchiveService(unittest.TestCase):
    """Verify /archive-chat, /archive-turn, MODE_PROSE @chat:{id|latest} digests, and OO bounds."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve() / "a" / "b" / "c" / "projects"
        for proj in ("tasks", "qs", "hcip"):
            for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                (self.root / proj / sub).mkdir(parents=True, exist_ok=True)
        self.paths = WorkspacePaths(projects_root=self.root, domain_project="hcip")
        self.paths.ensure_dirs()
        self.svc = GeminiChatArchiveService(self.paths)

    def tearDown(self) -> None:
        GeminiChatArchiveService.flush_pending_turns(timeout_sec=15.0)
        self.tmp.cleanup()

    def test_handle_archive_chat_and_shorthands(self) -> None:
        """Verify lossless archival on disk while @chat:{id|latest} defaults to MODE_PROSE without thoughts."""
        bad_code, _ = self.svc.handle_archive_chat({})
        self.assertEqual(bad_code, 400)

        tick = chr(96)
        fence3 = tick * 3
        fence5 = tick * 5
        lb = chr(91)
        rb = chr(93)
        turn1_resp = "\n\n".join(
            [
                "\n".join(f"Engineering design note {i}" for i in range(1, 151)),
                "| Metric | Target |\n| --- | ---: |\n|Static_Pa | 350 |",
                f"{fence3}python\ndef ok():\n    return True\n{fence3}",
                f"{fence5}text\n{lb}FILE:hcip/lib/Pump.py{rb}\n"
                + "\n".join(f"pump_line_{i} = {i}" for i in range(1, 60))
                + f"\n{lb}/FILE:hcip/lib/Pump.py{rb}\n{fence5}",
            ]
        )

        code1, res1 = self.svc.handle_archive_chat(
            {
                "chat_id": "arch_850k",
                "title": "Compacted Architecture Session",
                "account_email": "wade@hq.example.com",
                "capture_source": "gemx_harvest",
                "turns": [
                    {
                        "turn_index": 1,
                        "prompt_markdown": "[HIGH]\nReview seed pack",
                        "thinking_markdown": "- Inspect invariants\n- Check boundaries",
                        "thought_duration_sec": 9.2,
                        "response_markdown": turn1_resp,
                        "attachments": [{"filename": "workspace_pack.txt", "approx_bytes": 1048576}],
                    }
                ],
            }
        )
        self.assertEqual(code1, 200)
        self.assertEqual(res1["shorthand"], "@chat:arch_850k")
        self.assertEqual(res1["turns_written"], 1)

        code2, res2 = self.svc.handle_archive_turn(
            {
                "chat_id": "arch_850k",
                "account_email": "wade@hq.example.com",
                "turn_index": 2,
                "prompt_markdown": "[MED]\nImplement Batch 1",
                "thinking_markdown": "- Write clean classes",
                "response_markdown": "Batch 1 complete.",
            }
        )
        self.assertEqual(code2, 200)
        self.assertEqual(res2["turn_count"], 2)

        ab_code, ab_res = self.svc.handle_archive_turn(
            {
                "chat_id": "arch_850k",
                "account_email": "wade@hq.example.com",
                "aborted": True,
                "turn_index": 3,
                "prompt_markdown": "[HIGH]\nInterrupted turn",
                "response_markdown": "Partial output before error...",
                "error_text": "Something went wrong",
            }
        )
        self.assertEqual(ab_code, 200)
        self.assertTrue(ab_res["aborted"])

        mirror_store = GeminiChatMirrorStore(paths=self.svc.qs_paths, account=res1["account"])
        mirrored = mirror_store.load_mirrored_chat("arch_850k")
        self.assertIsNotNone(mirrored)
        assert mirrored is not None
        self.assertIn("pump_line_45 = 45", mirrored.turns[0].response.markdown)
        self.assertEqual(mirrored.turns[0].thinking_markdown, "- Inspect invariants\n- Check boundaries")

        rels_id, err_id = self.svc.expand_shorthand_rels("@chat:arch_850k")
        self.assertIsNone(err_id)
        self.assertEqual(rels_id, ["qs/data/bundles/chat_arch_850k_digest.md"])
        digest_txt = (self.root / rels_id[0]).read_text(encoding="utf-8")
        self.assertIn(f"# GEMINI COLLABORATION DIGEST — {tick}PROSE{tick}", digest_txt)
        self.assertNotIn("**Thinking (Gemini", digest_txt)
        self.assertIn("- **Turn Files:** workspace_pack.txt (1.00 MB)", digest_txt)
        self.assertNotIn(f"{tick}workspace_pack.txt{tick}", digest_txt)
        self.assertIn("Engineering design note 150", digest_txt)
        self.assertIn("|Static_Pa | 350 |", digest_txt)
        self.assertIn("def ok():", digest_txt)
        self.assertNotIn("pump_line_45", digest_txt)
        self.assertIn("[OMITTED MODE B BLOCK: FILE hcip/lib/Pump.py (", digest_txt)

        rels_lat, err_lat = self.svc.expand_shorthand_rels("@chat:latest")
        self.assertIsNone(err_lat)
        self.assertEqual(rels_lat, ["qs/data/bundles/chat_arch_850k_digest.md"])

        split_paths, split_err = self.svc.bundle_chat_digest("arch_850k", max_tokens=180)
        self.assertIsNone(split_err)
        self.assertEqual(len(split_paths or []), 2)

    def test_parse_chat_shorthand_transcript(self) -> None:
        """Verify @transcript:<chat_id> and @transcript:latest shorthand recognition and expansion."""
        self.assertTrue(GeminiChatArchiveService.is_chat_shorthand("@transcript:tr_01"))
        self.assertTrue(GeminiChatArchiveService.is_chat_shorthand("@TRANSCRIPT:latest"))
        self.assertTrue(GeminiChatArchiveService.is_chat_shorthand("@chat:tr_01"))
        self.assertFalse(GeminiChatArchiveService.is_chat_shorthand("@sprint:2C-2C"))
        self.assertFalse(GeminiChatArchiveService.is_chat_shorthand("tasks/docs/AGENTS.md"))

        sel_id, err_id = GeminiChatArchiveService.parse_chat_shorthand("@transcript:tr_01")
        self.assertEqual((sel_id, err_id), ("tr_01", None))
        sel_lat, err_lat = GeminiChatArchiveService.parse_chat_shorthand("@TRANSCRIPT:latest")
        self.assertEqual((sel_lat, err_lat), ("latest", None))

        bad_sel, bad_err = GeminiChatArchiveService.parse_chat_shorthand("@transcript:../escape")
        self.assertIsNone(bad_sel)
        self.assertIsNotNone(bad_err)
        empty_sel, empty_err = GeminiChatArchiveService.parse_chat_shorthand("@transcript:")
        self.assertIsNone(empty_sel)
        self.assertIsNotNone(empty_err)

        code, _ = self.svc.handle_archive_chat(
            {
                "chat_id": "tr_chat_42",
                "title": "Transcript Shorthand Regression",
                "account_email": "wade@hq.example.com",
                "turns": [
                    {
                        "turn_index": 1,
                        "prompt_markdown": "[MED]\nCheck transcript shorthand",
                        "response_markdown": "Transcript digest verified.",
                    }
                ],
            }
        )
        self.assertEqual(code, 200)

        rels_id, exp_err = self.svc.expand_shorthand_rels("@transcript:tr_chat_42")
        self.assertIsNone(exp_err)
        self.assertEqual(rels_id, ["qs/data/bundles/chat_tr_chat_42_digest.md"])

        rels_lat, lat_err = self.svc.expand_shorthand_rels("@transcript:latest")
        self.assertIsNone(lat_err)
        self.assertEqual(rels_lat, ["qs/data/bundles/chat_tr_chat_42_digest.md"])

        bundled, b_err = self.svc.bundle_chat_digest("@transcript:tr_chat_42")
        self.assertIsNone(b_err)
        self.assertEqual(len(bundled or []), 1)

    def test_list_workspace_chat_entries_prose(self) -> None:
        """Verify Harvest and @chat shorthand produce PROSE digests while explicit MODE_FULL works."""
        tick = chr(96)
        lb = chr(91)
        rb = chr(93)
        self.svc.handle_archive_chat(
            {
                "chat_id": "legacy_full_1",
                "title": "Earlier Full Digest Chat",
                "account_email": "wade@hq.example.com",
                "turns": [
                    {
                        "turn_index": 1,
                        "prompt_markdown": "[HIGH]\nSeed architecture",
                        "thinking_markdown": "- Explicit thought check",
                        "thought_duration_sec": 4.5,
                        "response_markdown": f"{lb}FILE:tasks/lib/Demo.py{rb}\nx = 1\n{lb}/FILE:tasks/lib/Demo.py{rb}",
                    }
                ],
            }
        )
        ws_initial = self.svc.list_workspace_chat_entries()
        self.assertEqual(len(ws_initial), 1)
        self.assertEqual(ws_initial[0]["extra"]["shorthand"], "@chat:legacy_full_1")

        full_paths, full_err = self.svc.bundle_chat_digest(
            "legacy_full_1",
            mode=ChatDigestBundler.MODE_FULL,
            include_thoughts=True,
        )
        self.assertIsNone(full_err)
        assert full_paths is not None
        full_txt = full_paths[0].read_text(encoding="utf-8")
        self.assertIn(f"# GEMINI COLLABORATION DIGEST — {tick}FULL{tick}", full_txt)
        self.assertIn("**Thinking (Gemini — 4.5s):**", full_txt)
        self.assertIn(f"{lb}FILE:tasks/lib/Demo.py{rb}", full_txt)

        rels_prose, p_err = self.svc.expand_shorthand_rels("@chat:legacy_full_1")
        self.assertIsNone(p_err)
        assert rels_prose is not None
        regenerated_txt = (self.root / rels_prose[0]).read_text(encoding="utf-8")
        self.assertIn(f"# GEMINI COLLABORATION DIGEST — {tick}PROSE{tick}", regenerated_txt)
        self.assertNotIn("**Thinking (Gemini", regenerated_txt)
        self.assertIn("[OMITTED MODE B BLOCK: FILE tasks/lib/Demo.py (", regenerated_txt)

    def test_list_workspace_chat_entries_lazy_stat(self) -> None:
        """Verify list_workspace_chat_entries never calls bundle_chat_digest synchronously."""
        store = GeminiChatMirrorStore(paths=self.svc.qs_paths, account="wade")
        store.archive_turn(
            {
                "chat_id": "unbundled_lazy_1",
                "account": "wade",
                "title": "Unbundled Mirror Chat",
                "turn_index": 1,
                "prompt_markdown": "[MED]\nQuick check",
                "response_markdown": "Ack.",
            },
            sync_intermediary=True,
        )
        with patch.object(
            GeminiChatArchiveService,
            "bundle_chat_digest",
            side_effect=AssertionError("bundle_chat_digest forbidden in GET /workspace-files"),
        ):
            ws_unbundled = self.svc.list_workspace_chat_entries()
        self.assertEqual(ws_unbundled, [])

        rels, err = self.svc.expand_shorthand_rels("@chat:unbundled_lazy_1")
        self.assertIsNone(err)
        self.assertEqual(rels, ["qs/data/bundles/chat_unbundled_lazy_1_digest.md"])

        with patch.object(
            GeminiChatArchiveService,
            "bundle_chat_digest",
            side_effect=AssertionError("bundle_chat_digest forbidden in GET /workspace-files"),
        ):
            ws_bundled = self.svc.list_workspace_chat_entries()
        self.assertEqual(len(ws_bundled), 1)
        self.assertEqual(ws_bundled[0]["extra"]["chat_id"], "unbundled_lazy_1")

    def test_get_chat_lock_serializes_same_chat(self) -> None:
        """Verify concurrent /archive-chat and /archive-turn calls on one chat_id never overlap."""
        self.assertIs(
            GeminiChatArchiveService.get_chat_lock("Lock_Chat_1"),
            GeminiChatArchiveService.get_chat_lock("lock_chat_1"),
        )
        self.assertIsNot(
            GeminiChatArchiveService.get_chat_lock("lock_chat_1"),
            GeminiChatArchiveService.get_chat_lock("lock_chat_2"),
        )

        depth_by_tid: Dict[int, int] = {}
        max_concurrent_threads = 0
        overlap_guard = threading.Lock()
        orig_archive_chat = GeminiChatMirrorStore.archive_chat
        orig_archive_turn = GeminiChatMirrorStore.archive_turn

        def slow_archive_chat(store_self: Any, body: Dict[str, Any], **kwargs: Any) -> Dict[str, Any]:
            nonlocal max_concurrent_threads
            tid = threading.get_ident()
            with overlap_guard:
                depth_by_tid[tid] = depth_by_tid.get(tid, 0) + 1
                max_concurrent_threads = max(max_concurrent_threads, len(depth_by_tid))
            try:
                time.sleep(0.025)
                return orig_archive_chat(store_self, body, **kwargs)
            finally:
                with overlap_guard:
                    depth_by_tid[tid] -= 1
                    if depth_by_tid[tid] <= 0:
                        del depth_by_tid[tid]

        def slow_archive_turn(store_self: Any, body: Dict[str, Any], **kwargs: Any) -> Dict[str, Any]:
            nonlocal max_concurrent_threads
            tid = threading.get_ident()
            with overlap_guard:
                depth_by_tid[tid] = depth_by_tid.get(tid, 0) + 1
                max_concurrent_threads = max(max_concurrent_threads, len(depth_by_tid))
            try:
                time.sleep(0.025)
                return orig_archive_turn(store_self, body, **kwargs)
            finally:
                with overlap_guard:
                    depth_by_tid[tid] -= 1
                    if depth_by_tid[tid] <= 0:
                        del depth_by_tid[tid]

        codes: List[int] = []
        errors: List[Exception] = []

        def worker_full() -> None:
            try:
                c, _ = GeminiChatArchiveService.handle_post_route(
                    self.paths, "/archive-chat", { "chat_id": "race_chat_99",
                    "title": "Concurrent Harvest", "account_email": "wade@hq.example.com", "turns": [ {
                    "turn_index": 1, "prompt_markdown": "[HIGH]\nTurn 1",
                    "response_markdown": "Response 1", } ], }
                )
                codes.append(c)
            except Exception as exc:  # pragma: no cover
                errors.append(exc)

        def worker_turn(idx: int) -> None:
            try:
                c, _ = GeminiChatArchiveService.handle_post_route(
                    self.paths,
                    "/archive-turn",
                    {
                        "chat_id": "RACE_CHAT_99",
                        "account_email": "wade@hq.example.com",
                        "turn_index": idx,
                        "prompt_markdown": f"[MED]\nTurn {idx}",
                        "response_markdown": f"Response {idx}",
                    },
                )
                codes.append(c)
            except Exception as exc:  # pragma: no cover
                errors.append(exc)

        with (
            patch.object(GeminiChatMirrorStore, "archive_chat", slow_archive_chat),
            patch.object(GeminiChatMirrorStore, "archive_turn", slow_archive_turn),
        ):
            threads = [
                threading.Thread(target=worker_full),
                threading.Thread(target=worker_turn, args=(2,)),
                threading.Thread(target=worker_turn, args=(3,)),
            ]
            for th in threads:
                th.start()
            for th in threads:
                th.join(timeout=5.0)
            self.assertTrue(
                GeminiChatArchiveService.flush_pending_turns(
                    chat_id="race_chat_99", projects_root=self.root
                )
            )

        self.assertEqual(errors, [])
        self.assertEqual(codes, [200, 200, 200])
        self.assertEqual(max_concurrent_threads, 1)

    def test_absent_qs_sibling_graceful_fallbacks(self) -> None:
        """Verify absent qs sibling returns 503 on archive routes and empty catalog lists."""
        with tempfile.TemporaryDirectory() as td:
            no_qs_root = Path(td).resolve()
            for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                (no_qs_root / "tasks" / sub).mkdir(parents=True, exist_ok=True)
            paths_no_qs = WorkspacePaths(projects_root=no_qs_root, domain_project="tasks")
            svc_absent = GeminiChatArchiveService(paths_no_qs)
            self.assertIsNone(svc_absent.qs_paths)
            self.assertEqual(svc_absent.discover_accounts(), [])
            self.assertEqual(svc_absent.list_workspace_chat_entries(), [])

            entries: List[Dict[str, Any]] = []
            GeminiChatArchiveService.append_workspace_entries(
                paths_no_qs, entries, set(), lambda *_a: None
            )
            self.assertEqual(entries, [])

            c_chat, r_chat = GeminiChatArchiveService.handle_post_route(
                paths_no_qs, "/archive-chat", {"chat_id": "c1", "turns": []}
            )
            self.assertEqual(c_chat, 503)
            self.assertFalse(r_chat["ok"])
            self.assertFalse(r_chat["available"])

            c_turn, r_turn = GeminiChatArchiveService.handle_post_route(
                paths_no_qs, "/archive-turn", {"chat_id": "c1", "turn_index": 1}
            )
            self.assertEqual(c_turn, 503)
            self.assertFalse(r_turn["ok"])

            rels, err = svc_absent.expand_shorthand_rels("@chat:latest")
            self.assertIsNone(rels)
            self.assertIn("qs", (err or "").lower())

    def test_handle_archive_turn_stopwatch_and_model(self) -> None:
        """Verify 4-phase ms stopwatches, model_slug, and gear persist in Turn mirrors."""
        c_turn, r_turn = self.svc.handle_archive_turn(
            {
                "chat_id": "telem_sw_01",
                "account_email": "wade@hq.example.com",
                "turn_index": 1,
                "prompt_markdown": "Implement live archival",
                "gear": "Extra High",
                "model_slug": "4 Neon",
                "staged_at_ms": 100_000,
                "sent_at_ms": 100_450,
                "first_chunk_at_ms": 102_150,
                "completed_at_ms": 108_650,
                "response_markdown": "Live stopwatch persisted.",
            }
        )
        self.assertEqual(c_turn, 200)

        c_chat, _ = self.svc.handle_archive_chat(
            {
                "chat_id": "telem_sw_01",
                "title": "Stopwatch Mirror Chat",
                "account_email": "wade@hq.example.com",
                "capture_source": "gemx_harvest",
                "turns": [
                    {
                        "turn_index": 1,
                        "prompt_markdown": "[XHIGH]\nImplement live archival",
                        "model_slug": "Gemini UI (unverified)",
                        "response_markdown": "Live stopwatch persisted.",
                    },
                    {
                        "turn_index": 2,
                        "prompt_markdown": "Verify monotonic clamp",
                        "prompt_gear": "medium",
                        "model": "4 Carbon · Medium",
                        "staged_at_ms": 200_500,
                        "sent_at_ms": 200_200,
                        "first_chunk_at_ms": 201_500,
                        "completed_at_ms": 206_500,
                        "response_markdown": "Clamped cleanly.",
                    },
                ],
            }
        )
        self.assertEqual(c_chat, 200)

        mirror_store = GeminiChatMirrorStore(
            paths=self.svc.qs_paths, account=r_turn["account"]
        )
        mirrored = mirror_store.load_mirrored_chat("telem_sw_01")
        self.assertIsNotNone(mirrored)
        assert mirrored is not None
        self.assertEqual(len(mirrored.turns), 2)

        t1 = mirrored.turns[0]
        self.assertEqual(t1.staged_at_ms, 100_000)
        self.assertEqual(t1.sent_at_ms, 100_450)
        self.assertEqual(t1.first_chunk_at_ms, 102_150)
        self.assertEqual(t1.completed_at_ms, 108_650)
        self.assertEqual(t1.ttft_ms, 1_700)
        self.assertEqual(t1.ttftMs, 1_700)
        self.assertEqual(t1.stream_ms, 6_500)
        self.assertEqual(t1.turn_wall_ms, 8_650)
        self.assertEqual(t1.model_slug, "gemini-4-neon")
        self.assertEqual(t1.prompt.prompt_gear, "XHIGH")

        t2 = mirrored.turns[1]
        self.assertEqual(t2.staged_at_ms, 200_500)
        self.assertEqual(t2.sent_at_ms, 200_500)
        self.assertEqual(t2.first_chunk_at_ms, 201_500)
        self.assertEqual(t2.completed_at_ms, 206_500)
        self.assertEqual(t2.model_slug, "gemini-4-carbon")
        self.assertEqual(t2.prompt.prompt_gear, "MED")

    def test_enqueue_archive_turn_burst_coalesces(self) -> None:
        """Coalesces 30-turn POST /archive-turn bursts latest-wins off the HTTP thread."""
        gate = threading.Event()
        first_entered = threading.Event()
        turn_writes: List[str] = []
        bundle_calls = 0
        orig_archive_turn = GeminiChatMirrorStore.archive_turn
        orig_bundle = GeminiChatArchiveService.bundle_chat_digest

        def gated_archive_turn(store_self: Any, body: Dict[str, Any], **kwargs: Any) -> Dict[str, Any]:
            first_entered.set()
            gate.wait(timeout=5.0)
            turn_writes.append(f"{body.get('turn_index')}:{body.get('response_markdown')}")
            return orig_archive_turn(store_self, body, **kwargs)

        def counting_bundle(svc_self: Any, *args: Any, **kwargs: Any) -> Any:
            nonlocal bundle_calls
            bundle_calls += 1
            return orig_bundle(svc_self, *args, **kwargs)

        self.assertEqual(
            GeminiChatArchiveService.handle_post_route(
                self.paths, "/archive-turn", {"chat_id": "../escape", "turn_index": 1}
            )[0],
            400,
        )
        self.assertEqual(
            GeminiChatArchiveService.handle_post_route(
                self.paths, "/archive-turn", {"chat_id": "burst_30", "turn_index": 0}
            )[0],
            400,
        )

        with (
            patch.object(GeminiChatMirrorStore, "archive_turn", gated_archive_turn),
            patch.object(GeminiChatArchiveService, "bundle_chat_digest", counting_bundle),
        ):
            try:
                c_seed, r_seed = GeminiChatArchiveService.handle_post_route(
                    self.paths,
                    "/archive-turn",
                    {
                        "chat_id": "burst_30",
                        "account_email": "wade@hq.example.com",
                        "turn_index": 1,
                        "prompt_markdown": "Turn 1",
                        "response_markdown": "v0",
                    },
                )
                self.assertEqual(c_seed, 200)
                self.assertTrue(r_seed["queued"])
                self.assertEqual(r_seed["account"], "wade@hq.example.com")
                self.assertTrue(first_entered.wait(timeout=3.0))

                t0 = time.monotonic()
                last_coalesced = False
                for rev in range(1, 21):
                    c_up, r_up = GeminiChatArchiveService.handle_post_route(
                        self.paths,
                        "/archive-turn",
                        {
                            "chat_id": "burst_30",
                            "account_email": "wade@hq.example.com",
                            "turn_index": 2,
                            "prompt_markdown": "Turn 2",
                            "response_markdown": f"t2_rev_{rev}",
                        },
                    )
                    self.assertEqual(c_up, 200)
                    last_coalesced = bool(r_up.get("coalesced"))
                for idx in range(3, 13):
                    c_n, _ = GeminiChatArchiveService.handle_post_route(
                        self.paths,
                        "/archive-turn",
                        {
                            "chat_id": "burst_30",
                            "account_email": "wade@hq.example.com",
                            "turn_index": idx,
                            "prompt_markdown": f"Turn {idx}",
                            "response_markdown": f"resp_{idx}",
                        },
                    )
                    self.assertEqual(c_n, 200)
                self.assertLess((time.monotonic() - t0) * 1000.0, 1500.0)
                self.assertTrue(last_coalesced)
            finally:
                gate.set()

            self.assertTrue(
                GeminiChatArchiveService.flush_pending_turns(
                    chat_id="burst_30", projects_root=self.root, timeout_sec=15.0
                )
            )
            acct, chat, find_err = self.svc.find_archived_chat("burst_30")
            self.assertIsNone(find_err)
            self.assertEqual(acct, r_seed["account"])
            assert chat is not None
            self.assertEqual(len(chat.turns), 12)
            self.assertEqual(chat.turns[1].response.markdown, "t2_rev_20")
            ws_items = self.svc.list_workspace_chat_entries()
            self.assertEqual(len(ws_items), 1)
            self.assertEqual(ws_items[0]["extra"]["turn_count"], 12)

        self.assertEqual(len(turn_writes), 12)
        self.assertIn("2:t2_rev_20", turn_writes)
        self.assertNotIn("2:t2_rev_1", turn_writes)
        self.assertLessEqual(bundle_calls, 2)

    def test_handle_archive_strips_block_receipts(self) -> None:
        """Strip non-fenced WMC-BLOCK-RECEIPTS trailers on chat and turn archival."""
        fence3 = chr(96) * 3
        prompt_t1 = (
            "[HIGH]\n"
            "Verify receipt stripping while preserving fenced docs:\n"
            f"{fence3}text\n"
            "[WMC-BLOCK-RECEIPTS v1 t=1: T1#1=SKIPPED(EXEC)]\n"
            f"{fence3}\n\n"
            "[WMC-BLOCK-RECEIPTS v1 t=2: T1#1=APPLIED(FILE) T1#2=SKIPPED(EXEC)]"
        )
        c_chat, r_chat = self.svc.handle_archive_chat(
            {
                "chat_id": "rcpt_strip_01",
                "title": "Receipt Strip Archive Test",
                "account_email": "wade@hq.example.com",
                "turns": [
                    {
                        "turn_index": 1,
                        "prompt_markdown": prompt_t1,
                        "response_markdown": "Turn 1 settled.",
                    }
                ],
            }
        )
        self.assertEqual(c_chat, 200)

        c_q, _ = GeminiChatArchiveService.handle_post_route(
            self.paths,
            "/archive-turn",
            {
                "chat_id": "rcpt_strip_01",
                "account_email": "wade@hq.example.com",
                "turn_index": 2,
                "prompt_markdown": (
                    "[MED]\nProceed to Batch 2\n\n"
                    "[WMC-BLOCK-RECEIPTS: T1#1=RAN(PROBE)]\n"
                ),
                "response_markdown": "Turn 2 settled.",
            },
        )
        self.assertEqual(c_q, 200)
        self.assertTrue(
            GeminiChatArchiveService.flush_pending_turns(
                chat_id="rcpt_strip_01", projects_root=self.root
            )
        )

        c_ab, r_ab = self.svc.handle_archive_turn(
            {
                "chat_id": "rcpt_strip_01",
                "account_email": "wade@hq.example.com",
                "aborted": True,
                "turn_index": 3,
                "prompt_markdown": (
                    "[HIGH]\nRetry interrupted step\n\n"
                    "[WMC-BLOCK-RECEIPTS v1 t=3: T2#1=APPLIED(PATCH)]"
                ),
                "response_markdown": "Partial stream",
                "error_text": "stream_error",
            }
        )
        self.assertEqual((c_ab, r_ab.get("aborted")), (200, True))

        store = GeminiChatMirrorStore(paths=self.svc.qs_paths, account=r_chat["account"])
        mirrored = store.load_mirrored_chat("rcpt_strip_01")
        self.assertIsNotNone(mirrored)
        assert mirrored is not None
        self.assertEqual(len(mirrored.turns), 2)
        t1_md = mirrored.turns[0].prompt.markdown
        t2_md = mirrored.turns[1].prompt.markdown
        self.assertFalse("T1#1=APPLIED(FILE)" in t1_md)
        self.assertTrue("[WMC-BLOCK-RECEIPTS v1 t=1: T1#1=SKIPPED(EXEC)]" in t1_md)
        self.assertEqual(t2_md, "[MED]\nProceed to Batch 2")

        rels, err = self.svc.expand_shorthand_rels("@chat:rcpt_strip_01")
        self.assertIsNone(err)
        assert rels is not None
        digest_txt = (self.root / rels[0]).read_text(encoding="utf-8")
        self.assertFalse("T1#1=APPLIED(FILE)" in digest_txt)
        self.assertFalse("T1#1=RAN(PROBE)" in digest_txt)

    def test_enqueue_archive_turn_status(self) -> None:
        """Returns sorted archived_turns and saving_turns on enqueue_archive_turn."""
        svc = GeminiChatArchiveService(self.paths)
        code, res = svc.enqueue_archive_turn({
            "chat_id": "enq_stat_01",
            "account": "wade",
            "turn_index": 3,
            "prompt_markdown": "Check status",
            "response_markdown": "Status ok.",
        })
        self.assertEqual(code, 200)
        self.assertIn(3, res["saving_turns"])
        self.assertIsInstance(res["archived_turns"], list)
        self.assertEqual(res["archived_count"], len(res["archived_turns"]))
        self.assertTrue(svc.flush_pending_turns(chat_id="enq_stat_01", projects_root=self.paths.projects_root))

    def test_handle_archive_turn_status(self) -> None:
        """Returns sorted archived_turns on handle_archive_turn and handle_archive_chat."""
        svc = GeminiChatArchiveService(self.paths)
        code_t, res_t = svc.handle_archive_turn({
            "chat_id": "sync_stat_01",
            "account": "wade",
            "turn_index": 2,
            "prompt_markdown": "Turn two",
            "response_markdown": "Saved two.",
        })
        self.assertEqual(code_t, 200)
        self.assertEqual(res_t["archived_turns"], [2])
        self.assertEqual(res_t["saving_turns"], [])
        self.assertEqual(res_t["archived_count"], 1)

        code_c, res_c = svc.handle_archive_chat({
            "chat_id": "sync_stat_01",
            "account": "wade",
            "turns": [
                {"turn_index": 1, "prompt_markdown": "Turn one", "response_markdown": "Saved one."},
                {"turn_index": 2, "prompt_markdown": "Turn two", "response_markdown": "Saved two."},
            ],
        })
        self.assertEqual(code_c, 200)
        self.assertEqual(res_c["archived_turns"], [1, 2])
        self.assertEqual(res_c["archived_count"], 2)

    def test_handle_archive_chat_fast(self) -> None:
        """Commits mirror synchronously under 2s while deferring Tier-2 refresh."""
        from mxy.tasks.ArchiveRefreshQueue import ArchiveRefreshQueue
        gate, calls = threading.Event(), []
        prev = ArchiveRefreshQueue.setRefreshFn(lambda it: (gate.wait(timeout=5.0), calls.append(it["chat_id"])))
        try:
            t0 = time.monotonic()
            code, res = self.svc.handle_archive_chat({
                "chat_id": "fast_commit_01", "account_email": "wade@hq.example.com",
                "turns": [{"turn_index": 1, "prompt_markdown": "Hi", "response_markdown": "Fast"}],
            })
            self.assertLess(time.monotonic() - t0, 2.0)
            self.assertEqual((code, res.get("refresh_queued"), res["archived_turns"]), (200, True, [1]))
            mirrored = GeminiChatMirrorStore(paths=self.svc.qs_paths, account=res["account"]).load_mirrored_chat("fast_commit_01")
            self.assertIsNotNone(mirrored)
            gate.set()
            self.assertTrue(GeminiChatArchiveService.flush_pending_turns(chat_id="fast_commit_01", projects_root=self.root))
            self.assertEqual(calls, ["fast_commit_01"])
        finally:
            gate.set()
            ArchiveRefreshQueue.setRefreshFn(prev)

    def test_oo_granularity_verifier_bounds(self) -> None:
        """Verify GeminiChatArchiveService passes OoGranularityVerifier without raw line asserts."""
        src_path = Path(inspect.getsourcefile(GeminiChatArchiveService) or "").resolve()
        verifier = OoGranularityVerifier(PROJECTS_ROOT)
        self.assertEqual(verifier.verify_file(src_path), [])


if __name__ == "__main__":
    unittest.main()
