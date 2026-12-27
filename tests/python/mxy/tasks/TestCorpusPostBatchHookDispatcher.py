"""Unit tests for mxy.tasks.CorpusPostBatchHookDispatcher built-in and custom hooks."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB = PROJECTS_ROOT / "core" / "lib" / "python"
for _lib in (LIB_PYTHON, COMMON_LIB):
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy import tasks  # noqa: E402


class TestCorpusPostBatchHookDispatcher(unittest.TestCase):
    """Verify transcribe_chunk, corpus_layer_a, corpus_layer_b, and custom hooks."""

    def setUp(self) -> None:
        tasks.CorpusPostBatchHookDispatcher.clear_hooks()
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for proj in ("tasks", "hcip"):
            for sub in tasks.WorkspacePaths.FORMAL_PROJECT_DIRS:
                (self.root / proj / sub).mkdir(parents=True, exist_ok=True)
        self.paths = tasks.WorkspacePaths(projects_root=self.root, domain_project="hcip")
        self.paths.ensure_dirs()

    def tearDown(self) -> None:
        tasks.CorpusPostBatchHookDispatcher.clear_hooks()
        self.tmp.cleanup()

    def test_register_hook_and_clear_hooks(self) -> None:
        """Verify slug validation, custom hook registration, and pass-through reset."""
        disp = tasks.CorpusPostBatchHookDispatcher
        self.assertTrue(disp.is_builtin_hook("transcribe_chunk"))
        self.assertTrue(disp.is_builtin_hook("corpus_layer_a"))
        self.assertTrue(disp.is_builtin_hook("corpus_layer_b"))
        self.assertFalse(disp.is_builtin_hook("custom_wave_hook"))

        with self.assertRaises(ValueError):
            disp.register_hook("Invalid-Hook", lambda _p, _b: {})
        with self.assertRaises(ValueError):
            disp.register_hook("valid_hook", "not_callable")  # type: ignore[arg-type]

        slug = disp.register_hook(
            "custom_wave_hook",
            lambda _p, b: {
                "ok": True,
                "sprint_update": None,
                "written_files": [],
                "detail": f"ran:{b.get('batch_id')}",
            },
        )
        self.assertEqual(slug, "custom_wave_hook")
        code, res = disp.execute_hook(
            self.paths, {"hook": "custom_wave_hook", "batch_id": "W1"}
        )
        self.assertEqual(code, 200)
        self.assertTrue(res["ok"])
        self.assertTrue(res["handled"])
        self.assertIsNone(res["sprint_update"])
        self.assertEqual(res["written_files"], [])
        self.assertEqual(res["detail"], "ran:W1")

        disp.clear_hooks()
        code2, res2 = disp.execute_hook(self.paths, {"hook": "custom_wave_hook"})
        self.assertEqual(code2, 200)
        self.assertFalse(res2["handled"])

    def test_verify_summary_zero_jsonl(self) -> None:
        """Verify clean Layer-B briefs pass while JSONL tags or record lines fail."""
        disp = tasks.CorpusPostBatchHookDispatcher
        clean_brief = (
            "# Executive Summary: Site 3 Power Review\n\n"
            "- One-Sentence Summary: Confirmed 800 VDC microgrid topology.\n\n"
            "## Key Outcomes\n\n"
            "- Agreed on dual-fuel CHP sizing with Wade Holst.\n"
        )
        self.assertIsNone(disp.verify_summary_zero_jsonl(clean_brief))
        self.assertIsNotNone(disp.verify_summary_zero_jsonl("   \n"))

        for bad_snippet in (
            clean_brief + "\n[RECORDS_JSONL]\n[/RECORDS_JSONL]\n",
            clean_brief + "\n[QA_INDEX]\n[]\n[/QA_INDEX]\n",
            clean_brief + "\n[CHAT_GEMS_INDEX]\n[]\n[/CHAT_GEMS_INDEX]\n",
            clean_brief + "\n```jsonl\n{\"a\": 1}\n```\n",
            clean_brief + '\n{"kind":"FACT","topic":"chp_and_fuel","fact":"2 MW"}\n',
        ):
            err = disp.verify_summary_zero_jsonl(bad_snippet, "m1/summary.md")
            self.assertIsNotNone(err)
            self.assertTrue("zero JSONL" in (err or ""))

    def test_run_transcribe_chunk_stitches_parts(self) -> None:
        """Verify chunk validation and deterministic part01..partNN stitching."""
        disp = tasks.CorpusPostBatchHookDispatcher
        self.assertIsNotNone(disp._PART_MD_RE.match("part01_of_02_00h00m00s.md"))
        self.assertIsNotNone(disp._PART_MD_RE.match("part01_of_02.md"))
        self.assertIsNone(disp._PART_MD_RE.match("notes.md"))

        item_dir = self.root / "hcip" / "data" / "audio" / "meetings" / "20261209_call"
        item_dir.mkdir(parents=True, exist_ok=True)
        p1_rel = "hcip/data/audio/meetings/20261209_call/part01_of_02_00h00m00s.md"
        p2_rel = "hcip/data/audio/meetings/20261209_call/part02_of_02_00h30m00s.md"

        code_miss, res_miss = disp.execute_hook(
            self.paths,
            {"hook": "transcribe_chunk", "expected_files": [p1_rel]},
        )
        self.assertEqual(code_miss, 422)
        self.assertFalse(res_miss["ok"])

        (self.root / p1_rel).write_text("Speaker 1: Part one dialogue.\n", encoding="utf-8")
        code_p1, res_p1 = disp.execute_hook(
            self.paths,
            {"hook": "transcribe_chunk", "verified_files": [p1_rel]},
        )
        self.assertEqual(code_p1, 200)
        self.assertTrue(res_p1["ok"])
        self.assertEqual(res_p1["written_files"], [])
        self.assertFalse((item_dir / "transcript.md").exists())

        (self.root / p2_rel).write_text("Speaker 2: Part two dialogue.\n", encoding="utf-8")
        code_p2, res_p2 = disp.execute_hook(
            self.paths,
            {"hook": "transcribe_chunk", "verified_files": [p2_rel]},
        )
        self.assertEqual(code_p2, 200)
        self.assertTrue(res_p2["ok"])
        expected_tr = "hcip/data/audio/meetings/20261209_call/transcript.md"
        self.assertEqual(res_p2["written_files"], [expected_tr])
        stitched = (self.root / expected_tr).read_text(encoding="utf-8")
        self.assertTrue("Part one dialogue." in stitched and "Part two dialogue." in stitched)

    def test_run_transcribe_chunk_continuation(self) -> None:
        """Verify live mxy.audio transcribe_chunk insert_next continuation and stitch."""
        real_audiox_lib = PROJECTS_ROOT / "audio" / "lib"
        real_common_lib = PROJECTS_ROOT / "core" / "lib"
        if not (real_audiox_lib.is_dir() and real_common_lib.is_dir()):
            return
        (self.root / "audio").mkdir(parents=True, exist_ok=True)
        (self.root / "core").mkdir(parents=True, exist_ok=True)
        (self.root / "audio" / "lib").symlink_to(real_audiox_lib)
        (self.root / "core" / "lib").symlink_to(real_common_lib)

        disp = tasks.CorpusPostBatchHookDispatcher
        loaded_ax = disp.load_audiox_module(self.paths)
        self.assertIsNotNone(loaded_ax)
        self.assertTrue(hasattr(loaded_ax, "ChunkTranscriptPostHook"))

        item_dir = self.root / "hcip" / "data" / "audio" / "meetings" / "20261210_cont"
        item_dir.mkdir(parents=True, exist_ok=True)
        p1_rel = (
            "hcip/data/audio/meetings/20261210_cont/"
            "part01_of_01_00h00m00s_to_00h20m00s.md"
        )
        tasks.BridgeSprintAndSessionRoutes.execute_sprint_ledger_request(
            self.paths,
            {
                "op": "register",
                "session_id": "gemx:92",
                "tab_id": 92,
                "chat_scope": "/app/chat-corp-92",
                "manifest": {
                    "sprint_id": "AX-TR-92",
                    "title": "Chunk Truncation Test",
                    "kind": "corpus",
                    "post_batch_hook": "transcribe_chunk",
                    "target_projects": ["hcip"],
                    "batches": [
                        {
                            "id": "p01-of-01",
                            "title": "Transcribe part 01",
                            "expected_files": [p1_rel],
                            "prompt": "Transcribe part 01.",
                        }
                    ],
                },
            },
        )
        (self.root / p1_rel).write_text(
            "[" + "00:12] Wade Holst: Starting discussion.\n"
            "[" + "07:40] Mark Speaker: Mid-chunk cutoff point.\n",
            encoding="utf-8",
        )
        code1, res1 = disp.execute_hook(
            self.paths,
            {
                "hook": "transcribe_chunk",
                "sprint_id": "AX-TR-92",
                "session_id": "gemx:92",
                "tab_id": 92,
                "chat_scope": "/app/chat-corp-92",
                "batch_id": "p01-of-01",
                "verified_files": [p1_rel],
            },
        )
        self.assertEqual(code1, 200)
        self.assertTrue(res1["ok"])
        self.assertIsNotNone(res1["sprint_update"])
        self.assertEqual(res1["sprint_update"]["op"], "insert_next")
        cont_rel = res1["sprint_update"]["batches"][0]["expected_files"][0]

        (self.root / cont_rel).write_text(
            "[" + "07:45] Wade Holst: Resumed seamlessly.\n"
            "[" + "19:30] Mark Speaker: Completed full clip.\n",
            encoding="utf-8",
        )
        code2, res2 = disp.execute_hook(
            self.paths,
            {
                "hook": "transcribe_chunk",
                "sprint_id": "AX-TR-92",
                "session_id": "gemx:92",
                "tab_id": 92,
                "chat_scope": "/app/chat-corp-92",
                "batch_id": "p01-of-01-c1",
                "verified_files": [cont_rel],
            },
        )
        self.assertEqual(code2, 200)
        self.assertTrue(res2["ok"])
        self.assertIsNone(res2["sprint_update"])
        tr_rel = "hcip/data/audio/meetings/20261210_cont/transcript.md"
        self.assertTrue(tr_rel in res2["written_files"], str(res2["written_files"]))
        self.assertTrue((self.root / tr_rel).is_file())

    def test_run_transcribe_chunk_subpackage(self) -> None:
        """Resolve ChunkTranscriptPostHook across subpackages and rescale Part 3."""
        disp = tasks.CorpusPostBatchHookDispatcher
        called: Dict[str, Any] = {}

        class _StubChunkHook:
            @classmethod
            def runHook(cls, _root: Path, _body: Any, resolved_targets: Any = None) -> Dict[str, Any]:
                called["targets"] = [r for r, _ in (resolved_targets or ())]
                return {"ok": True, "sprint_update": None, "written_files": [], "detail": "subpkg"}

        class _StubMod:
            chunk = type("ChunkPkg", (), {"ChunkTranscriptPostHook": _StubChunkHook})()

        item_dir = self.root / "hcip" / "data" / "audio" / "meetings" / "20261217_p3"
        item_dir.mkdir(parents=True, exist_ok=True)
        p3_rel = (
            "hcip/data/audio/meetings/20261217_p3/"
            "part03_of_03_01h00m00s_to_01h30m00s.md"
        )
        (self.root / p3_rel).write_text(
            "[" + "00:00] Wade Holst: Starting part three.\n"
            "[" + "32:28] Mark Speaker: Drifted clip closing.\n",
            encoding="utf-8",
        )
        code, res = disp.execute_hook(
            self.paths,
            {"hook": "transcribe_chunk", "verified_files": [p3_rel]},
            audiox_loader=lambda _p: _StubMod(),
        )
        self.assertEqual(code, 200)
        self.assertEqual(res["detail"], "subpkg")
        self.assertEqual(called["targets"], [p3_rel])

        real_ax = PROJECTS_ROOT / "audio" / "lib"
        real_cm = PROJECTS_ROOT / "core" / "lib"
        if not (real_ax.is_dir() and real_cm.is_dir()):
            return
        (self.root / "audio").mkdir(parents=True, exist_ok=True)
        (self.root / "core").mkdir(parents=True, exist_ok=True)
        (self.root / "audio" / "lib").symlink_to(real_ax)
        (self.root / "core" / "lib").symlink_to(real_cm)
        ax_mod = disp.load_audiox_module(self.paths)
        self.assertIsNotNone(ax_mod)
        for attr in ("ChunkTranscriptPostHook", "CorpusLayerPostHook", "ConversationAssembler"):
            self.assertTrue(hasattr(ax_mod, attr), f"Missing lazy export {attr}")
        code2, res2 = disp.execute_hook(
            self.paths, {"hook": "transcribe_chunk", "verified_files": [p3_rel]}
        )
        self.assertEqual(code2, 200)
        self.assertTrue(res2["ok"])
        norm_txt = (self.root / p3_rel).read_text(encoding="utf-8")
        self.assertTrue(("[" + "01:00:00] Wade Holst:") in norm_txt, norm_txt[:120])
        self.assertTrue(("[" + "01:30:00] Mark Speaker:") in norm_txt, norm_txt[:120])

    def test_run_corpus_layer_a_subpackage(self) -> None:
        """Resolve CorpusLayerPostHook and ConversationAssembler from corpus subpkg."""
        disp = tasks.CorpusPostBatchHookDispatcher
        calls: Dict[str, int] = {"a": 0, "b": 0, "asm": 0}

        class _StubLayerHook:
            @classmethod
            def runLayerAHook(cls, _root: Path, _body: Any, resolved_targets: Any = None) -> Dict[str, Any]:
                calls["a"] += len(resolved_targets or ())
                return {"ok": True, "sprint_update": None, "written_files": [], "detail": "la"}

            @classmethod
            def runLayerBHook(cls, _root: Path, _body: Any, resolved_targets: Any = None) -> Dict[str, Any]:
                calls["b"] += len(resolved_targets or ())
                return {"ok": True, "sprint_update": None, "written_files": [], "detail": "lb"}

        class _StubAsm:
            @classmethod
            def assembleItemDir(cls, item_dir: Path) -> None:
                calls["asm"] += 1
                (item_dir / "conversation.md").write_text("# Assembled\n", encoding="utf-8")

        stub_layer = type("Mod", (), {"corpus": type("C", (), {"CorpusLayerPostHook": _StubLayerHook})()})()
        stub_asm = type("Mod", (), {"corpus": type("C", (), {"ConversationAssembler": _StubAsm})()})()
        item_dir = self.root / "hcip" / "data" / "audio" / "meetings" / "20261217_sub"
        item_dir.mkdir(parents=True, exist_ok=True)
        (item_dir / "transcript.md").write_text("Wade Holst: Hello.\n", encoding="utf-8")
        an_rel = "hcip/data/audio/meetings/20261217_sub/analysis.md"
        sm_rel = "hcip/data/audio/meetings/20261217_sub/summary.md"
        (self.root / an_rel).write_text("# Analysis\n", encoding="utf-8")
        (self.root / sm_rel).write_text("# Brief\n", encoding="utf-8")

        c_a, r_a = disp.execute_hook(
            self.paths, {"hook": "corpus_layer_a", "verified_files": [an_rel]},
            audiox_loader=lambda _p: stub_layer,
        )
        c_b, r_b = disp.execute_hook(
            self.paths, {"hook": "corpus_layer_b", "verified_files": [sm_rel]},
            audiox_loader=lambda _p: stub_layer,
        )
        written = disp._delegate_audiox_assembly(self.paths, stub_asm, [item_dir])
        self.assertEqual((c_a, c_b), (200, 200))
        self.assertEqual((r_a["detail"], r_b["detail"]), ("la", "lb"))
        self.assertEqual(calls, {"a": 1, "b": 1, "asm": 1})
        self.assertEqual(written, ["hcip/data/audio/meetings/20261217_sub/conversation.md"])

    def test_run_corpus_layer_a_and_b_audiox(self) -> None:
        """Verify lazy mxy.audio delegation when installed and fallback when absent."""
        disp = tasks.CorpusPostBatchHookDispatcher
        item_dir = self.root / "hcip" / "data" / "audio" / "meetings" / "20261209_sync"
        item_dir.mkdir(parents=True, exist_ok=True)
        tr_rel = "hcip/data/audio/meetings/20261209_sync/transcript.md"
        an_rel = "hcip/data/audio/meetings/20261209_sync/analysis.md"
        sm_rel = "hcip/data/audio/meetings/20261209_sync/summary.md"
        dt_rel = "hcip/data/audio/meetings/20261209_sync/details.md"

        (self.root / tr_rel).write_text("Wade Holst: Let us lock the busway.\n", encoding="utf-8")
        (self.root / an_rel).write_text(
            "# Forensic Analysis\n\n[RECORDS_JSONL]\n"
            '{"kind":"FACT","topic":"switchgear_800v_and_grid","fact":"800V bus"}\n'
            "[/RECORDS_JSONL]\n",
            encoding="utf-8",
        )

        # 1. Offline fallback when mxy.audio is absent in temp workspace
        self.assertIsNone(disp.load_audiox_module(self.paths))
        code_a, res_a = disp.execute_hook(
            self.paths,
            {"hook": "corpus_layer_a", "verified_files": [an_rel]},
        )
        self.assertEqual(code_a, 200)
        self.assertTrue(res_a["ok"])
        self.assertEqual(res_a["written_files"], [])

        (self.root / sm_rel).write_text(
            "# Executive Brief\n\n- layer_a_epoch: 1\n\nConcise 5-minute human brief.\n",
            encoding="utf-8",
        )
        (self.root / dt_rel).write_text(
            "# Baseline Reconciliation\n\n- project_version: 12\n- layer_b_epoch: 1\n\n"
            "Detailed v12 reconciliation.\n",
            encoding="utf-8",
        )
        code_b_no_ax, res_b_no_ax = disp.execute_hook(
            self.paths,
            {"hook": "corpus_layer_b", "verified_files": [sm_rel, dt_rel]},
        )
        self.assertEqual(code_b_no_ax, 200)
        self.assertTrue(res_b_no_ax["ok"])
        self.assertEqual(res_b_no_ax["written_files"], [])

        # 2. Link live sibling audio/lib and core/lib to exercise lazy mxy.audio delegation
        real_audiox_lib = PROJECTS_ROOT / "audio" / "lib"
        real_common_lib = PROJECTS_ROOT / "core" / "lib"
        if real_audiox_lib.is_dir() and real_common_lib.is_dir():
            (self.root / "audio").mkdir(parents=True, exist_ok=True)
            (self.root / "core").mkdir(parents=True, exist_ok=True)
            (self.root / "audio" / "lib").symlink_to(real_audiox_lib)
            (self.root / "core" / "lib").symlink_to(real_common_lib)

            loaded = disp.load_audiox_module(self.paths)
            self.assertIsNotNone(loaded)
            code_b_ax, res_b_ax = disp.execute_hook(
                self.paths,
                {"hook": "corpus_layer_b", "verified_files": [sm_rel, dt_rel]},
            )
            self.assertEqual(code_b_ax, 200)
            self.assertTrue(res_b_ax["ok"])
            conv_rel = "hcip/data/audio/meetings/20261209_sync/conversation.md"
            self.assertIn(conv_rel, res_b_ax["written_files"])
            conv_txt = (self.root / conv_rel).read_text(encoding="utf-8")
            self.assertTrue("Concise 5-minute human brief." in conv_txt)

    def test_run_corpus_layer_hooks_5file_html(self) -> None:
        """Verify live audiox CorpusLayerPostHook stamps Layer-A/B and compiles HTML."""
        real_audiox_lib = PROJECTS_ROOT / "audio" / "lib"
        real_common_lib = PROJECTS_ROOT / "core" / "lib"
        if not (real_audiox_lib.is_dir() and real_common_lib.is_dir()):
            return
        (self.root / "audio").mkdir(parents=True, exist_ok=True)
        (self.root / "core").mkdir(parents=True, exist_ok=True)
        if not (self.root / "audio" / "lib").exists():
            (self.root / "audio" / "lib").symlink_to(real_audiox_lib)
        if not (self.root / "core" / "lib").exists():
            (self.root / "core" / "lib").symlink_to(real_common_lib)
        for sub in tasks.WorkspacePaths.FORMAL_PROJECT_DIRS:
            (self.root / "qs" / sub).mkdir(parents=True, exist_ok=True)

        disp = tasks.CorpusPostBatchHookDispatcher
        q_an_rel = "qs/data/analysis/chat_standalone/analysis.md"
        (self.root / q_an_rel).parent.mkdir(parents=True, exist_ok=True)
        (self.root / q_an_rel).write_text(
            "# Forensic Analysis: Standalone Chat\n\nKey findings.\n\n"
            "[RECORDS_JSONL]\n"
            '{"kind":"MEM","title":"Offgrid 24V","summary":"LiFePO4 bus"}\n'
            "[/RECORDS_JSONL]\n",
            encoding="utf-8",
        )
        c_qa, r_qa = disp.execute_hook(
            self.paths, {"hook": "corpus_layer_a", "verified_files": [q_an_rel]}
        )
        self.assertEqual(c_qa, 200)
        self.assertTrue(r_qa["ok"])
        q_sm_rel = "qs/data/analysis/chat_standalone/summary.md"
        self.assertTrue(q_sm_rel in r_qa["written_files"], str(r_qa["written_files"]))

        m_dir = self.root / "hcip" / "data" / "audio" / "meetings" / "20261212_html"
        m_dir.mkdir(parents=True, exist_ok=True)
        (m_dir / "transcript.md").write_text(
            "[" + "00:05] Wade Holst: Checking microgrid thermal loop.\n",
            encoding="utf-8",
        )
        (m_dir / "analysis.md").write_text(
            "# Forensic Analysis\n\n- layer_a_epoch: 1\n\nLayer A ledger.\n",
            encoding="utf-8",
        )
        sm_rel = "hcip/data/audio/meetings/20261212_html/summary.md"
        dt_rel = "hcip/data/audio/meetings/20261212_html/details.md"
        (self.root / sm_rel).write_text(
            "# Executive Brief\n\nClean zero-JSONL summary.\n", encoding="utf-8"
        )
        (self.root / dt_rel).write_text(
            "# Reconciliation\n\n[QA_INDEX]\n"
            '[{"question":"Thermal target?","answer":"Venlo greenhouse"}]\n'
            "[/QA_INDEX]\n",
            encoding="utf-8",
        )
        c_lb, r_lb = disp.execute_hook(
            self.paths,
            {
                "hook": "corpus_layer_b",
                "project_version": 12,
                "verified_files": [sm_rel, dt_rel],
            },
        )
        self.assertEqual(c_lb, 200)
        self.assertTrue(r_lb["ok"])
        html_rel = "hcip/data/audio/meetings/20261212_html/conversation.html"
        conv_rel = "hcip/data/audio/meetings/20261212_html/conversation.md"
        self.assertTrue(conv_rel in r_lb["written_files"], str(r_lb["written_files"]))
        self.assertTrue(html_rel in r_lb["written_files"], str(r_lb["written_files"]))
        self.assertTrue((self.root / html_rel).is_file())

    def test_run_corpus_layer_b_rejects_jsonl(self) -> None:
        """Reject Layer-B batches when summary.md contains leaked JSONL records."""
        disp = tasks.CorpusPostBatchHookDispatcher
        item_dir = self.root / "hcip" / "data" / "audio" / "meetings" / "20261209_leak"
        item_dir.mkdir(parents=True, exist_ok=True)
        sm_rel = "hcip/data/audio/meetings/20261209_leak/summary.md"
        dt_rel = "hcip/data/audio/meetings/20261209_leak/details.md"
        (self.root / sm_rel).write_text(
            "# Polluted Summary\n\n[RECORDS_JSONL]\n"
            '{"kind":"MEM","slug":"leak","summary":"bad"}\n[/RECORDS_JSONL]\n',
            encoding="utf-8",
        )
        (self.root / dt_rel).write_text("# Details\n\nClean details.\n", encoding="utf-8")

        code_leak, res_leak = disp.execute_hook(
            self.paths,
            {"hook": "corpus_layer_b", "verified_files": [dt_rel]},
        )
        self.assertEqual(code_leak, 422)
        self.assertFalse(res_leak["ok"])
        self.assertTrue("zero JSONL" in res_leak["detail"])

    def test_execute_hook_sprint_update_and_422(self) -> None:
        """Verify sprint_update key normalization, ledger sync, and 400/422 guards."""
        disp = tasks.CorpusPostBatchHookDispatcher
        tasks.BridgeSprintAndSessionRoutes.execute_sprint_ledger_request(
            self.paths,
            {
                "op": "register",
                "session_id": "gemx:91",
                "tab_id": 91,
                "chat_scope": "/app/chat-corp-91",
                "manifest": {
                    "sprint_id": "CORP-91",
                    "title": "Corpus Hook Update",
                    "kind": "corpus",
                    "post_batch_hook": "enqueue_next",
                    "target_projects": ["hcip"],
                    "batches": [
                        {
                            "id": "W1",
                            "title": "Wave 1",
                            "expected_files": ["hcip/data/w1.md"],
                            "prompt": "Run W1.",
                        }
                    ],
                },
            },
        )
        extra_rel = "hcip/data/w1_receipt.json"
        (self.root / extra_rel).write_text('{"ok": true}\n', encoding="utf-8")

        def _plugin(_paths: tasks.WorkspacePaths, _body: Dict[str, Any]) -> Dict[str, Any]:
            return {
                "ok": True,
                "written_files": [extra_rel],
                "detail": "Queued W2 via sprint_update.",
                "sprint_update": {
                    "op": "append",
                    "reason": "Follow-up wave",
                    "batches": [
                        {
                            "id": "W2",
                            "title": "Wave 2",
                            "expected_files": ["hcip/data/w2.md"],
                            "prompt": "Run W2.",
                        }
                    ],
                },
            }

        disp.register_hook("enqueue_next", _plugin)
        code, res = disp.execute_hook(
            self.paths,
            {
                "hook": "enqueue_next",
                "sprint_id": "CORP-91",
                "session_id": "gemx:91",
                "tab_id": 91,
                "chat_scope": "/app/chat-corp-91",
            },
        )
        self.assertEqual(code, 200)
        self.assertTrue(res["ok"])
        self.assertEqual(res["written_files"], [extra_rel])
        self.assertEqual(res["sprint_update"]["op"], "append")
        self.assertEqual(res["s_update"], res["sprint_update"])
        self.assertEqual([b["id"] for b in res["ledger"]["batches"]], ["W1", "W2"])

        c_bad, _ = disp.execute_hook(self.paths, "not-a-dict")  # type: ignore[arg-type]
        self.assertEqual(c_bad, 400)

    def test_oo_and_orw_style_compliance(self) -> None:
        """Verify OoGranularityVerifier and OrwStyleVerifier pass with audiox import."""
        oo = tasks.OoGranularityVerifier(PROJECTS_ROOT)
        orw = tasks.OrwStyleVerifier(PROJECTS_ROOT)
        mod_p = PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "CorpusPostBatchHookDispatcher.py"
        tst_p = Path(__file__).resolve()
        self.assertEqual(oo.verify_file(mod_p), [])
        self.assertEqual(orw.verify_file(mod_p), [])
        self.assertEqual(orw.verify_file(tst_p), [])


if __name__ == "__main__":
    unittest.main()
