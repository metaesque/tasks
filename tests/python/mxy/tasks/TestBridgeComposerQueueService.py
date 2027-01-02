"""Unit tests for mxy.tasks.BridgeComposerQueueService queues, claims, & tab switching."""

import io
import sys
import tempfile
import unittest
from pathlib import Path
from typing import List

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB_PYTHON = PROJECTS_ROOT / "core" / "lib" / "python"
for _lib in (LIB_PYTHON, COMMON_LIB_PYTHON):
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy.tasks.BridgeComposerQueueService import BridgeComposerQueueService  # noqa: E402
from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class TestBridgeComposerQueueService(unittest.TestCase):
    """Verify <=78-col enqueue/receipt banners, tab/scope claims, and zero-payload tab switches."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for proj in ("tasks", "chatx", "hcip"):
            for req in WorkspacePaths.FORMAL_PROJECT_DIRS:
                (self.root / proj / req).mkdir(parents=True, exist_ok=True)
        (self.root / "AGENTS.md").write_text("# Root Agents\n", encoding="utf-8")
        self.paths = WorkspacePaths(projects_root=self.root)
        self.paths.ensure_dirs()
        self.out = io.StringIO()
        self.osa_calls: List[List[str]] = []
        self.svc = BridgeComposerQueueService(
            self.paths,
            stdout=self.out,
            osascript_runner=lambda argv: (self.osa_calls.append(list(argv)) or True),
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_enqueue_item_and_78_col_receipts(self) -> None:
        rec = self.svc.enqueue_item(
            prompt="Inspect queue invariants for Wade Holst.",
            mode="send",
            target="current",
            gear="HIGH",
            files=["AGENTS.md"],
            focus_browser=True,
            source_label="emacs-prompt",
        )
        self.assertEqual(rec["seq"], 1)
        self.assertTrue(rec["should_send"])
        self.assertEqual(rec["target_selector"], "last_focused")
        self.assertTrue(rec["prompt"].startswith("[HIGH]\n"))
        self.assertEqual(rec["file_count"], 1)

        claimed = self.svc.claim_next_item(
            open_tabs=[{"tab_id": 42, "chat_scope": "/app/c1"}],
            last_focused_tab_id=42,
        )
        self.assertIsNotNone(claimed)
        self.assertEqual((claimed or {})["resolved_tab_id"], 42)
        self.assertIsNone(
            self.svc.claim_next_item(
                open_tabs=[{"tab_id": 42, "chat_scope": "/app/c1"}],
                last_focused_tab_id=42,
            )
        )

        receipt = self.svc.record_delivery_receipt(
            rec["item_id"],
            ok=True,
            tab_id=42,
            chat_scope="/app/c1",
            sent=True,
            focused=True,
        )
        self.assertEqual((receipt or {})["status"], BridgeComposerQueueService.STATUS_DELIVERED)
        lines = [ln for ln in self.out.getvalue().splitlines() if ln.strip()]
        self.assertEqual(len(lines), 2)
        for ln in lines:
            self.assertLessEqual(len(ln), 78)

    def test_claim_next_item_scope_and_expiry(self) -> None:
        it_scope = self.svc.enqueue_item(
            prompt="Scoped reply",
            chat_scope="/app/target_chat",
            emit_stdout=False,
        )
        self.assertIsNone(
            self.svc.claim_next_item(
                open_tabs=[{"tab_id": 10, "chat_scope": "/app/other_chat"}],
                last_focused_tab_id=10,
            )
        )
        matched = self.svc.claim_next_item(
            open_tabs=[{"tab_id": 77, "chat_scope": "/app/target_chat"}],
            last_focused_tab_id=10,
        )
        self.assertEqual((matched or {})["item_id"], it_scope["item_id"])
        self.assertEqual((matched or {})["resolved_tab_id"], 77)

        reclaimed = self.svc.claim_next_item(
            open_tabs=[{"tab_id": 77, "chat_scope": "/app/target_chat"}],
            claim_ttl_sec=0.0,
        )
        self.assertIsNone(reclaimed)

    def test_record_open_tabs_and_list_tabs(self) -> None:
        self.assertTrue(self.svc.peek_status_summary()["needs_tab_sync"])
        tabs = self.svc.record_open_tabs(
            [
                {
                    "tab_id": 101,
                    "window_id": 1,
                    "active": True,
                    "chat_scope": "/app/alpha_chat",
                    "title": "Sprint Recon",
                    "url": "https://gemini.google.com/app/alpha_chat",
                },
                {
                    "tab_id": 202,
                    "window_id": 1,
                    "active": False,
                    "chat_scope": "/app/beta_chat",
                    "title": "HCIP Architecture",
                    "url": "https://gemini.google.com/app/beta_chat",
                },
            ],
            last_focused_tab_id=101,
        )
        self.assertEqual(len(tabs), 2)
        self.assertEqual(tabs[0]["selector"], "#1")
        self.assertTrue(tabs[0]["last_focused"])
        self.assertEqual(tabs[1]["selector"], "#2")
        self.assertFalse(self.svc.peek_status_summary()["needs_tab_sync"])
        for ln in self.svc.format_tabs_lines():
            self.assertLessEqual(len(ln), 78)

    def test_record_open_tabs_telemetry(self) -> None:
        """Preserve sprint and JS-heap fields and sync open tabs into BridgeTabRegistry."""
        from mxy.tasks.BridgeRuntimeCoordinator import BridgeRuntimeCoordinator
        from mxy.tasks.HodoBridgeHandler import HodoBridgeHandler

        tabs = self.svc.record_open_tabs(
            [
                {
                    "tab_id": 512,
                    "active": True,
                    "chat_scope": "/u/0/app/tele512",
                    "title": "todo: Sprint CHELAX-TABS",
                    "url": "https://gemini.google.com/u/0/app/tele512",
                    "sprint_id": "CHELAX-TABS",
                    "sprint_status": "RUNNING",
                    "batch_id": "B3-tabs-cli",
                    "page_state": "IDLE",
                    "js_heap": {"usedJSHeapSize": 104857600, "jsHeapSizeLimit": 4294967296},
                }
            ],
            last_focused_tab_id=512,
        )
        self.assertEqual(len(tabs), 1)
        self.assertEqual(tabs[0]["sprint_id"], "CHELAX-TABS")
        self.assertEqual(tabs[0]["batch_id"], "B3-tabs-cli")

        reg = BridgeRuntimeCoordinator.get_tab_registry(
            self.paths, bridge_cls=HodoBridgeHandler
        )
        pay = reg.build_tabs_payload()
        self.assertEqual(pay["tab_count"], 1)
        self.assertEqual(pay["tabs"][0]["tab_id"], 512)
        self.assertEqual(pay["tabs"][0]["sprint_id"], "CHELAX-TABS")
        self.assertAlmostEqual(pay["tabs"][0]["js_heap_used_mb"], 100.0, places=1)

    def test_switch_tab_silent_and_raise_osascript(self) -> None:
        self.svc.record_open_tabs(
            [
                {"tab_id": 101, "active": True, "chat_scope": "/app/alpha_chat", "title": "Alpha"},
                {"tab_id": 202, "active": False, "chat_scope": "/app/beta_chat", "title": "Beta"},
            ],
            last_focused_tab_id=101,
        )
        silent = self.svc.switch_tab("#2", focus_browser=False)
        self.assertEqual(silent["mode"], "tab_switch")
        self.assertEqual(silent["tab_id"], 202)
        self.assertEqual(silent["prompt"], "")
        self.assertFalse(silent["focus_browser"])
        self.assertEqual(len(self.osa_calls), 0)

        by_tab_prefix = self.svc.switch_tab("tab:101", focus_browser=False)
        self.assertEqual(by_tab_prefix["tab_id"], 101)

        claimed = self.svc.claim_next_item(
            open_tabs=[
                {"tab_id": 101, "chat_scope": "/app/alpha_chat"},
                {"tab_id": 202, "chat_scope": "/app/beta_chat"},
            ]
        )
        self.assertEqual((claimed or {})["item_id"], silent["item_id"])
        ack = self.svc.record_delivery_receipt(
            silent["item_id"], ok=True, tab_id=202, chat_scope="/app/beta_chat", staged=False
        )
        self.assertTrue((ack or {})["receipt"]["switched"])
        self.assertTrue(self.svc.list_tabs()[1]["last_focused"])

        raised = self.svc.switch_tab("alpha_chat", focus_browser=True)
        self.assertEqual(raised["tab_id"], 101)
        self.assertTrue(raised["focus_browser"])
        self.assertTrue(raised["osascript_raised"])
        self.assertEqual(len(self.osa_calls), 1)
        self.assertEqual(self.osa_calls[0][0], "osascript")

        with self.assertRaises(ValueError):
            self.svc.switch_tab("_chat")
        with self.assertRaises(ValueError):
            self.svc.switch_tab("#9")

    def test_execute_composer_and_exec_routes(self) -> None:
        c_sync, r_sync = BridgeComposerQueueService.execute_composer_queue_request(
            self.paths,
            {
                "action": "sync_tabs",
                "open_tabs": [{"tab_id": 55, "chat_scope": "/app/s55", "active": True}],
                "last_focused_tab_id": 55,
            },
            stdout=self.out,
        )
        self.assertEqual(c_sync, 200)
        self.assertEqual(len(r_sync["tabs"]), 1)

        c_sw, r_sw = BridgeComposerQueueService.execute_composer_queue_request(
            self.paths,
            {"action": "switch_tab", "selector": "#1", "raise": False},
            stdout=self.out,
        )
        self.assertEqual(c_sw, 200)
        self.assertEqual(r_sw["item"]["mode"], "tab_switch")

        c_enq, r_enq = BridgeComposerQueueService.execute_composer_queue_request(
            self.paths,
            {"action": "enqueue", "prompt": "Stage me", "mode": "stage"},
            stdout=self.out,
        )
        self.assertEqual(c_enq, 200)
        item_id = r_enq["item"]["item_id"]

        c_pk, r_pk = BridgeComposerQueueService.execute_composer_queue_request(
            self.paths, {"action": "peek"}, stdout=self.out
        )
        self.assertEqual(c_pk, 200)
        self.assertEqual(r_pk["summary"]["pending_count"], 2)

        c_ack, _ = BridgeComposerQueueService.execute_composer_queue_request(
            self.paths,
            {"action": "receipt", "item_id": item_id, "ok": True, "tab_id": 9},
            stdout=self.out,
        )
        self.assertEqual(c_ack, 200)

        c_ex, r_ex = BridgeComposerQueueService.execute_exec_queue_request(
            self.paths,
            {"action": "enqueue", "raw_text": "cwd: tasks\necho queued"},
        )
        self.assertEqual(c_ex, 200)
        self.assertEqual(r_ex["item"]["selector"], "#1")

        c_sk, r_sk = BridgeComposerQueueService.execute_exec_queue_request(
            self.paths, {"action": "skip", "selector": "#1"}
        )
        self.assertEqual(c_sk, 200)
        self.assertEqual(r_sk["item"]["status"], "SKIPPED")

    def test_execute_exec_queue_request_gate(self) -> None:
        from mxy.tasks.ExecQueueStore import ExecQueueStore

        tok = ExecQueueStore(self.paths).ensure_auth_token()
        c_enq, r_enq = BridgeComposerQueueService.execute_exec_queue_request(
            self.paths,
            {
                "action": "enqueue",
                "command": "echo safe",
                "cwd": "gemx",
                "mode": "send",
                "chatScope": "/app/c1",
            },
            headers={"Origin": "https://gemini.google.com", "Sec-Fetch-Site": "cross-site"},
        )
        self.assertEqual(c_enq, 200)
        self.assertEqual(r_enq["item"]["cwd"], "gemx")
        self.assertEqual(r_enq["item"]["mode"], "send")
        self.assertEqual(r_enq["item"]["chat_scope"], "/app/c1")

        for act in ("run", "send", "skip", "kill"):
            c_orig, _ = BridgeComposerQueueService.execute_exec_queue_request(
                self.paths,
                {"action": act, "selector": "#1"},
                headers={"Origin": "chrome-extension://id", "X-Wmc-Exec-Token": tok},
            )
            self.assertEqual(c_orig, 403)

            c_sfs, _ = BridgeComposerQueueService.execute_exec_queue_request(
                self.paths,
                {"action": act, "selector": "#1"},
                headers={"Sec-Fetch-Site": "none", "X-Wmc-Exec-Token": tok},
            )
            self.assertEqual(c_sfs, 403)

            c_notok, _ = BridgeComposerQueueService.execute_exec_queue_request(
                self.paths,
                {"action": act, "selector": "#1"},
                headers={"X-WMC-Hodo-Client": "hodo-emacs-cli"},
            )
            self.assertEqual(c_notok, 403)

        c_ok, r_ok = BridgeComposerQueueService.execute_exec_queue_request(
            self.paths,
            {"action": "skip", "selector": "#1"},
            headers={"X-Wmc-Exec-Token": tok},
        )
        self.assertEqual(c_ok, 200)
        self.assertEqual(r_ok["item"]["status"], "SKIPPED")

        c_pack_tok, _ = BridgeComposerQueueService.execute_composer_queue_request(
            self.paths,
            {"action": "enqueue", "prompt": "leak", "files": ["tasks/data/.exec_auth_token"]},
            stdout=self.out,
        )
        self.assertEqual(c_pack_tok, 400)

    def test_switch_tab_cross_os_and_cli_clipboard(self) -> None:
        import importlib.util
        import subprocess as _sp
        from mxy.tasks.OsPlatformAdapter import OsPlatformAdapter

        win_adp = OsPlatformAdapter("win32", environ={}, which_fn=lambda _n, **_k: None)
        win_svc = BridgeComposerQueueService(
            self.paths, stdout=self.out, osascript_runner=None, os_adapter=win_adp
        )
        win_svc.record_open_tabs(
            [{"tab_id": 301, "active": True, "chat_scope": "/app/win_chat"}],
            last_focused_tab_id=301,
        )
        sw_win = win_svc.switch_tab("#1", focus_browser=True)
        self.assertFalse(sw_win["osascript_raised"])

        mac_calls: List[List[str]] = []
        mac_adp = OsPlatformAdapter(
            "darwin",
            which_fn=lambda n, **_k: "/usr/bin/osascript" if n == "osascript" else None,
            run_fn=lambda argv, **_k: (
                mac_calls.append(list(argv)) or _sp.CompletedProcess(argv, 0, "", "")
            ),
        )
        mac_svc = BridgeComposerQueueService(
            self.paths, stdout=self.out, osascript_runner=None, os_adapter=mac_adp
        )
        mac_svc.record_open_tabs(
            [{"tab_id": 302, "active": True, "chat_scope": "/app/mac_chat"}],
            last_focused_tab_id=302,
        )
        sw_mac = mac_svc.switch_tab("#1", focus_browser=True)
        self.assertTrue(sw_mac["osascript_raised"])
        self.assertEqual(len(mac_calls), 1)

        clip_writes: List[str] = []
        clip_adp = OsPlatformAdapter(
            "win32",
            which_fn=lambda n, **_k: "powershell.exe" if n == "powershell" else None,
            run_fn=lambda argv, **kw: (
                clip_writes.append(str(kw.get("input") or ""))
                or _sp.CompletedProcess(argv, 0, "from-win-clip", "")
            ),
        )
        scan_spec = importlib.util.spec_from_file_location(
            "scan_ws_cli", PROJECT_ROOT / "bin" / "scan_workspace.py"
        )
        assert scan_spec is not None and scan_spec.loader is not None
        scan_mod = importlib.util.module_from_spec(scan_spec)
        scan_spec.loader.exec_module(scan_mod)
        scan_mod.copy_to_clipboard("scan-payload", os_adapter=clip_adp)
        self.assertEqual(clip_writes[-1], "scan-payload")

        sync_path = PROJECT_ROOT / "bin" / "sync_todos.py"
        sync_src = sync_path.read_text(encoding="utf-8")
        self.assertNotIn(chr(92), sync_src)
        self.assertNotIn(chr(96), sync_src)
        self.assertNotIn(chr(36), sync_src)
        sync_spec = importlib.util.spec_from_file_location("sync_todos_cli", sync_path)
        assert sync_spec is not None and sync_spec.loader is not None
        sync_mod = importlib.util.module_from_spec(sync_spec)
        sync_spec.loader.exec_module(sync_mod)
        self.assertEqual(
            sync_mod.read_clipboard_capture(os_adapter=clip_adp), "from-win-clip"
        )

    def test_enqueue_item_preseeded_sprint_wave(self) -> None:
        import json

        for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
            (self.root / "audio" / sub).mkdir(parents=True, exist_ok=True)
        brief = self.root / "audio" / "data" / "brief.md"
        wave_extra = self.root / "hcip" / "data" / "wave_extra.md"
        p1 = self.root / "audio" / "data" / "part01.m4a"
        p2 = self.root / "audio" / "data" / "part02.m4a"
        brief.write_text("# Speaker Brief\n", encoding="utf-8")
        wave_extra.write_text("# Extra Wave Context\n", encoding="utf-8")
        p1.write_bytes(b"\x00\x00\x00\x18ftypM4A chunk1")
        p2.write_bytes(b"\x00\x00\x00\x18ftypM4A chunk2")

        b5 = chr(96) * 5
        manifest = {
            "sprint_id": "CW-FIX-1",
            "title": "Corpus Transcription Wave",
            "kind": "corpus",
            "target_projects": ["audio"],
            "context_files": ["AGENTS.md", "audio/data/brief.md"],
            "batches": [
                {
                    "id": "b1-p1",
                    "title": "Chunk 1",
                    "gear": "HIGH",
                    "expected_files": ["audio/data/part01.md"],
                    "input_files": ["audio/data/part01.m4a"],
                    "prompt": "Transcribe part01.m4a.",
                },
                {
                    "id": "b2-p2",
                    "title": "Chunk 2",
                    "gear": "MED",
                    "expected_files": ["audio/data/part02.md"],
                    "input_files": ["audio/data/part02.m4a"],
                    "prompt": "Transcribe part02.m4a.",
                },
            ],
        }
        code, resp = BridgeComposerQueueService.execute_composer_queue_request(
            self.paths,
            {
                "action": "enqueue",
                "prompt": f"{b5}text\n[SPRINT]\n{json.dumps(manifest)}\n[/SPRINT]\n{b5}",
                "files": [],
                "wave_pack_rel": "hcip/data/wave_extra.md",
                "mode": "send",
                "target": "new",
                "source_label": "audiox-stage-next",
            },
            stdout=self.out,
        )
        self.assertEqual(code, 200)
        item = resp["item"]
        self.assertTrue(item["is_preseeded_sprint"])
        self.assertEqual(item["sprint_id"], "CW-FIX-1")
        self.assertEqual(item["gear"], "HIGH")
        self.assertEqual(item["prompt"], "[HIGH]\nTranscribe part01.m4a.")
        self.assertEqual(item["file_count"], 2)
        self.assertEqual(item["file_specs"][0]["encoding"], "utf-8")
        self.assertEqual(item["file_specs"][1]["rel_path"], "audio/data/part01.m4a")
        self.assertTrue(item["file_specs"][1]["is_binary"])

        c_claim, r_claim = BridgeComposerQueueService.execute_composer_queue_request(
            self.paths,
            {"action": "claim", "open_tabs": [{"tab_id": 12, "chat_scope": "/app"}]},
            stdout=self.out,
        )
        self.assertEqual(c_claim, 200)
        claimed = r_claim["item"]
        self.assertEqual(claimed["seed_sprint_state"]["batchId"], "b1-p1")
        self.assertEqual(claimed["sprint_manifest"]["batches"][1]["id"], "b2-p2")

    def test_enqueue_item_home_row_routing(self) -> None:
        r_carb = self.svc.enqueue_item(
            prompt="/carbon high\nOverride mid-chat Neon family",
            mode="send",
            emit_stdout=False,
        )
        self.assertEqual(r_carb["model"], "4 Carbon")
        self.assertEqual(r_carb["model_slug"], "4-carbon")
        self.assertEqual(r_carb["gear"], "HIGH")
        self.assertTrue(r_carb["allow_family_switch"])
        self.assertEqual(r_carb["prompt"], "[HIGH]\nOverride mid-chat Neon family")

        code, resp = BridgeComposerQueueService.execute_composer_queue_request(
            self.paths,
            {
                "action": "enqueue",
                "prompt": "/NEON MEDIUM\nImplement mechanical batch",
                "mode": "stage",
            },
            stdout=self.out,
        )
        self.assertEqual(code, 200)
        it_neon = resp["item"]
        self.assertEqual(it_neon["model"], "4 Neon")
        self.assertEqual(it_neon["model_slug"], "4-neon")
        self.assertEqual(it_neon["gear"], "MED")
        self.assertTrue(it_neon["allow_family_switch"])
        self.assertEqual(it_neon["prompt"], "[MED]\nImplement mechanical batch")

        it_auto_none = self.svc.enqueue_item(
            prompt="/auto none\nFast unprefixed query",
            emit_stdout=False,
        )
        self.assertEqual(it_auto_none["model"], "Auto")
        self.assertEqual(it_auto_none["gear"], "NONE")
        self.assertTrue(it_auto_none["allow_family_switch"])
        self.assertEqual(it_auto_none["prompt"], "Fast unprefixed query")

        it_posix = self.svc.enqueue_item(
            prompt="/auto/dir/mounted.txt and /Users/alice/notes.md",
            gear="MED",
            emit_stdout=False,
        )
        self.assertIsNone(it_posix["model"])
        self.assertFalse(it_posix["allow_family_switch"])
        self.assertEqual(
            it_posix["prompt"],
            "[MED]\n/auto/dir/mounted.txt and /Users/alice/notes.md",
        )

    def test_aliases_path_and_manage_aliases(self) -> None:
        import json

        a_path = self.svc.aliases_path()
        self.assertEqual(
            a_path,
            self.paths.todo_engine_data_dir / ".composer_queue" / "chat_aliases.json",
        )
        self.assertEqual(self.svc.manage_aliases("aliases")["aliases"], {})

        res_set = self.svc.manage_aliases(
            "alias", alias="SprintMC", chat_id="@chat:mc_chat_01"
        )
        self.assertEqual(res_set["alias"], "sprintmc")
        self.assertEqual(res_set["entry"]["chat_id"], "mc_chat_01")
        self.assertEqual(res_set["entry"]["chat_scope"], "/app/mc_chat_01")
        self.assertTrue(a_path.is_file())
        persisted = json.loads(a_path.read_text(encoding="utf-8"))
        self.assertIn("sprintmc", persisted["aliases"])

        self.svc.record_open_tabs(
            [{"tab_id": 404, "active": True, "chat_scope": "/u/1/app/live_404"}],
            last_focused_tab_id=404,
        )
        res_tab = self.svc.manage_aliases("alias", alias="livehud", selector="#1")
        self.assertEqual(res_tab["entry"]["tab_id"], 404)
        self.assertEqual(res_tab["entry"]["chat_scope"], "/u/1/app/live_404")
        self.assertEqual(res_tab["entry"]["chat_id"], "live_404")

        for bad in ("", "current", "new", "window", "123", "../escape"):
            with self.assertRaises(ValueError):
                self.svc.manage_aliases("alias", alias=bad, chat_id="c1")

        res_rm = self.svc.manage_aliases("unalias", alias="sprintmc")
        self.assertTrue(res_rm["removed"])
        self.assertFalse(
            self.svc.manage_aliases("unalias", alias="sprintmc")["removed"]
        )

    def test_enqueue_item_and_switch_tab_alias(self) -> None:
        """Verify alias:<slug> enqueue, 422 unbound hint, warmup_turn1, and rm."""
        c_set, r_set = BridgeComposerQueueService.execute_composer_queue_request(
            self.paths,
            {"action": "alias", "alias": "sprintmc", "chat_id": "mc_alpha_7"},
            stdout=self.out,
        )
        self.assertEqual(c_set, 200)
        self.assertEqual(r_set["entry"]["chat_scope"], "/app/mc_alpha_7")

        c_list, r_list = BridgeComposerQueueService.execute_composer_queue_request(
            self.paths, {"action": "aliases"}, stdout=self.out
        )
        self.assertEqual(c_list, 200)
        self.assertIn("sprintmc", r_list["aliases"])

        c_enq, r_enq = BridgeComposerQueueService.execute_composer_queue_request(
            self.paths,
            {
                "action": "enqueue",
                "prompt": "/neon med\nContinue mission control",
                "mode": "send",
                "target": "alias:sprintmc",
                "warmup_turn1": True,
            },
            stdout=self.out,
        )
        self.assertEqual(c_enq, 200)
        item = r_enq["item"]
        self.assertEqual(item["target"], "current")
        self.assertEqual(item["target_alias"], "sprintmc")
        self.assertEqual(item["target_selector"], "alias:sprintmc")
        self.assertEqual(item["chat_scope"], "/app/mc_alpha_7")
        self.assertEqual(item["model"], "4 Neon")
        self.assertEqual(item["gear"], "MED")
        self.assertTrue(item["warmup_turn1"])

        self.assertIsNone(
            self.svc.claim_next_item(
                open_tabs=[{"tab_id": 11, "chat_scope": "/u/1/app/other_chat"}],
                last_focused_tab_id=11,
            )
        )
        claimed = self.svc.claim_next_item(
            open_tabs=[{"tab_id": 91, "chat_scope": "/u/1/app/mc_alpha_7"}],
            last_focused_tab_id=11,
        )
        self.assertIsNotNone(claimed)
        self.assertEqual((claimed or {})["resolved_tab_id"], 91)

        self.svc.record_open_tabs(
            [
                {"tab_id": 11, "active": True, "chat_scope": "/u/1/app/other_chat"},
                {"tab_id": 91, "active": False, "chat_scope": "/u/1/app/mc_alpha_7"},
            ],
            last_focused_tab_id=11,
        )
        sw = self.svc.switch_tab("sprintmc", focus_browser=False)
        self.assertEqual(sw["mode"], "tab_switch")
        self.assertEqual(sw["tab_id"], 91)

        c_bad, r_bad = BridgeComposerQueueService.execute_composer_queue_request(
            self.paths,
            {"action": "enqueue", "prompt": "Missing", "target": "no_such_alias"},
            stdout=self.out,
        )
        self.assertEqual(c_bad, 400)
        self.assertIn("no_such_alias", r_bad["error"])

        c_422, r_422 = BridgeComposerQueueService.execute_composer_queue_request(
            self.paths,
            {"action": "enqueue", "prompt": "Unbound", "target": "alias:mods"},
            stdout=self.out,
        )
        self.assertEqual(c_422, 422)
        self.assertTrue("alias set mods" in r_422["error"])

        c_rm, r_rm = BridgeComposerQueueService.execute_composer_queue_request(
            self.paths, {"action": "rm", "alias": "sprintmc"}, stdout=self.out
        )
        self.assertEqual(c_rm, 200)
        self.assertTrue(r_rm["removed"])

    def test_record_delivery_receipt_strips(self) -> None:
        """Strips inline file_specs content on DELIVERED, FAILED, and CANCELED items."""
        import json

        spec = {
            "name": "exec_log.txt",
            "rel_path": "tasks/data/.exec_logs/exec_0001.log",
            "mime_type": "text/plain",
            "sha256_12": "abcdef123456",
            "content": "large inline output payload",
        }
        r_ok = self.svc.enqueue_item(prompt="Deliver me", file_specs=[spec], emit_stdout=False)
        r_fail = self.svc.enqueue_item(prompt="Fail me", file_specs=[spec], emit_stdout=False)
        r_can = self.svc.enqueue_item(prompt="Cancel me", file_specs=[spec], emit_stdout=False)
        r_pend = self.svc.enqueue_item(prompt="Keep pending", file_specs=[spec], emit_stdout=False)

        self.svc.record_delivery_receipt(r_ok["item_id"], ok=True, tab_id=10, emit_stdout=False)
        self.svc.record_delivery_receipt(
            r_fail["item_id"], ok=False, tab_id=10, error="boom", emit_stdout=False
        )
        with self.svc._GLOBAL_LOCK:
            st = self.svc._load_unlocked()
            for it in st["items"]:
                if it["item_id"] == r_can["item_id"]:
                    it["status"] = BridgeComposerQueueService.STATUS_CANCELED
            self.svc._save_unlocked(st)

        persisted = json.loads(self.svc.queue_path().read_text(encoding="utf-8"))
        by_id = {it["item_id"]: it for it in persisted["items"]}
        for term_id in (r_ok["item_id"], r_fail["item_id"], r_can["item_id"]):
            sp0 = by_id[term_id]["file_specs"][0]
            self.assertNotIn("content", sp0)
            self.assertEqual(sp0["name"], "exec_log.txt")
            self.assertEqual(sp0["sha256_12"], "abcdef123456")
        self.assertEqual(by_id[r_pend["item_id"]]["file_specs"][0]["content"], spec["content"])

    def test_claim_next_item_fallback(self) -> None:
        """Falls back from stale tab_id to matching chat_scope while keeping live tab_id priority."""
        rec = self.svc.enqueue_item(
            prompt="Stale tab fallback",
            tab_id=555,
            chat_scope="/app/chat_fb",
            emit_stdout=False,
        )
        claimed = self.svc.claim_next_item(
            open_tabs=[
                {"tab_id": 700, "chat_scope": "/app/other"},
                {"tab_id": 701, "chat_scope": "/u/0/app/chat_fb"},
            ],
            last_focused_tab_id=700,
        )
        self.assertIsNotNone(claimed)
        self.assertEqual((claimed or {})["item_id"], rec["item_id"])
        self.assertEqual((claimed or {})["resolved_tab_id"], 701)

        rec_no_scope = self.svc.enqueue_item(prompt="No scope", tab_id=888, emit_stdout=False)
        self.assertIsNone(
            self.svc.claim_next_item(
                open_tabs=[{"tab_id": 701, "chat_scope": "/u/0/app/chat_fb"}],
                last_focused_tab_id=701,
            )
        )
        exact = self.svc.claim_next_item(
            open_tabs=[{"tab_id": 888, "chat_scope": "/app/x"}],
            last_focused_tab_id=701,
        )
        self.assertEqual((exact or {})["item_id"], rec_no_scope["item_id"])
        self.assertEqual((exact or {})["resolved_tab_id"], 888)

    def test_satisfies_oo_granularity_bounds(self) -> None:
        verifier = OoGranularityVerifier(PROJECTS_ROOT)
        src_path = (
            PROJECT_ROOT
            / "lib"
            / "python"
            / "mxy"
/ "tasks"
            / "BridgeComposerQueueService.py"
        )
        violations = verifier.inspect_python_file(
            "tasks/lib/python/mxy/tasks/BridgeComposerQueueService.py",
            src_path.read_text(encoding="utf-8"),
        )
        self.assertEqual(violations, [])


if __name__ == "__main__":
    unittest.main()
