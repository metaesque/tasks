"""Unit tests for mxy.tasks.BridgeDiagnosticsAndProbeRoutes tests, issues, probes, & OO bounds."""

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

from mxy.tasks.BridgeDiagnosticsAndProbeRoutes import (  # noqa: E402
    BridgeDiagnosticsAndProbeRoutes,
)
from mxy.tasks.FileAttributionLedger import FileAttributionLedger  # noqa: E402
from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.SeatbeltTestRunner import SeatbeltTestRunner  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class _FakeSeatbeltRunner(SeatbeltTestRunner):
    """Deterministic SeatbeltTestRunner double returning green unit-test results."""

    def __init__(self, paths: WorkspacePaths) -> None:
        super().__init__(
            paths,
            allow_unsandboxed_fallback=True,
            run_cmd=lambda argv, **_kw: subprocess.CompletedProcess(
                argv, 0, stdout="Ran 1 test in 0.01s\n\nOK\n", stderr=""
            ),
        )


class _FailingSeatbeltRunner(SeatbeltTestRunner):
    """Deterministic SeatbeltTestRunner double returning non-zero unit-test failure."""

    def __init__(self, paths: WorkspacePaths) -> None:
        super().__init__(
            paths,
            allow_unsandboxed_fallback=True,
            run_cmd=lambda argv, **_kw: subprocess.CompletedProcess(
                argv,
                1,
                stdout="FAIL: test_broken\nAssertionError: 42 != 99\n",
                stderr="",
            ),
        )


class _StubRunnerWithoutFailingHarnesses:
    """Minimal runner stub omitting failing_harnesses to exercise route fallback emission."""

    def __init__(self, paths: WorkspacePaths) -> None:
        self.paths = paths

    def run_suite(self, **_kwargs: Any) -> Dict[str, Any]:
        return {
            "ran": True,
            "ok": False,
            "exit_code": 2,
            "projects": ["alpha"],
            "failed_projects": ["alpha"],
            "project_results": {"alpha": {"ok": False, "exit_code": 2, "duration_sec": 0.01}},
            "static_checks": [],
            "sandbox_mode": "unsandboxed-fallback",
            "duration_sec": 0.01,
            "meta": None,
            "rel_log_path": "tasks/data/last_test_output.txt",
            "output": "StubRunner Failure: expected 7 got 0\n",
            "output_tail": "StubRunner Failure: expected 7 got 0",
        }


class _FakeBridgeCls:
    """Bridge class seam injecting _FakeSeatbeltRunner for fast isolated unit tests."""

    verbose = False
    SeatbeltTestRunner = _FakeSeatbeltRunner


class _FailingBridgeCls:
    """Bridge class seam injecting _FailingSeatbeltRunner with verbose=False."""

    verbose = False
    SeatbeltTestRunner = _FailingSeatbeltRunner


class _StubFailingBridgeCls:
    """Bridge class seam injecting _StubRunnerWithoutFailingHarnesses with verbose=False."""

    verbose = False
    SeatbeltTestRunner = _StubRunnerWithoutFailingHarnesses


class _FakeDiagHandler:
    """Minimal HTTP handler stub bound to _FakeBridgeCls for GET/POST route tests."""

    verbose = False
    SeatbeltTestRunner = _FakeSeatbeltRunner

    def __init__(self, paths: WorkspacePaths) -> None:
        self.paths = paths
        self.responses: List[Tuple[int, Dict[str, Any], str]] = []

    def _send_json(self, status_code: int, payload: Dict[str, Any], origin: str = "") -> None:
        self.responses.append((status_code, payload, origin))


class TestBridgeDiagnosticsAndProbeRoutes(unittest.TestCase):
    """Verifies /run-tests, /test-output, /ack-test-run, /ui-snapshot, /report-issue, & /probe."""

    _RUNNER_SRC_CACHE: str = ""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
            (self.root / "alpha" / sub).mkdir(parents=True, exist_ok=True)
            (self.root / "tasks" / sub).mkdir(parents=True, exist_ok=True)
        if not self._RUNNER_SRC_CACHE:
            type(self)._RUNNER_SRC_CACHE = (PROJECT_ROOT / "bin" / "run_tests.py").read_text(encoding="utf-8")
        (self.root / "tasks" / "bin" / "run_tests.py").write_text(self._RUNNER_SRC_CACHE, encoding="utf-8")
        self.paths = WorkspacePaths(projects_root=self.root)
        self.paths.ensure_dirs()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_run_tests_status_ack_ui_snapshot_and_report_issue_routes(self) -> None:
        bad_code, _ = BridgeDiagnosticsAndProbeRoutes.execute_run_tests_request(
            self.paths, raw_projects=["../escape"], bridge_cls=_FakeBridgeCls
        )
        self.assertEqual(bad_code, 400)

        SeatbeltTestRunner(
            self.paths,
            allow_unsandboxed_fallback=True,
            run_cmd=lambda argv, **_kw: subprocess.CompletedProcess(
                argv, 0, stdout="CLI OK\n", stderr=""
            ),
        ).run_suite(target_projects=["alpha"], run_static_checks=False, persist_logs=True)
        self.assertTrue(self.paths.last_test_run_path.is_file())

        handler = _FakeDiagHandler(self.paths)
        self.assertTrue(
            BridgeDiagnosticsAndProbeRoutes.handle_get_route(
                handler,
                "/test-output",
                "https://gemini.google.com",
                query_params={
                    "session_id": ["gemx:77"],
                    "tab_id": ["77"],
                    "chat_scope": ["/app/chat_a"],
                },
            )
        )
        self.assertIsNone(handler.responses[-1][1]["meta"])
        self.assertFalse(handler.responses[-1][1]["exists"])

        self.assertTrue(
            BridgeDiagnosticsAndProbeRoutes.handle_post_route(
                handler,
                "/run-tests",
                {"projects": ["alpha"], "run_static_checks": False, "include_output": True},
                "https://gemini.google.com",
                req_session_id="gemx:77",
                req_tab_id=77,
                req_chat_scope="/app/chat_a",
            )
        )
        code_rt, res_rt, _ = handler.responses[-1]
        self.assertEqual(code_rt, 200)
        self.assertTrue(res_rt["test_result"]["ok"])
        self.assertTrue(res_rt["test_result"]["project_results"]["alpha"]["ok"])

        self.assertTrue(
            BridgeDiagnosticsAndProbeRoutes.handle_get_route(
                handler,
                "/test-output",
                "https://gemini.google.com",
                query_params={"chat_scope": ["/app/chat_b"]},
            )
        )
        self.assertIsNone(handler.responses[-1][1]["meta"])
        self.assertFalse(handler.responses[-1][1]["exists"])

        self.assertTrue(
            BridgeDiagnosticsAndProbeRoutes.handle_get_route(
                handler,
                "/test-output",
                "https://gemini.google.com",
                query_params={"chat_scope": ["/app/chat_a"]},
            )
        )
        self.assertEqual(handler.responses[-1][0], 200)
        self.assertTrue(handler.responses[-1][1]["exists"])

        mtime_val = handler.responses[-1][1]["meta"]["mtime"]
        self.assertTrue(
            BridgeDiagnosticsAndProbeRoutes.handle_post_route(
                handler,
                "/ack-test-run",
                {"mtime": mtime_val},
                "https://gemini.google.com",
                req_session_id="gemx:77",
                req_tab_id=77,
                req_chat_scope="/app/chat_a",
            )
        )
        self.assertTrue(handler.responses[-1][1]["updated"])

        self.assertTrue(
            BridgeDiagnosticsAndProbeRoutes.handle_post_route(
                handler,
                "/ui-snapshot",
                {"snapshot": {"tag": "MAIN", "reason": "picker_miss"}},
                "https://gemini.google.com",
            )
        )
        self.assertEqual(handler.responses[-1][0], 200)

        self.assertTrue(
            BridgeDiagnosticsAndProbeRoutes.handle_post_route(
                handler,
                "/report-issue",
                {"note": "Picker timeout", "page_state": "IDLE"},
                "https://gemini.google.com",
            )
        )
        self.assertEqual(handler.responses[-1][0], 200)
        self.assertTrue(self.paths.latest_issue_bundle_path.is_file())

    def test_failing_suite_prints_banner_and_output_once_even_when_verbose_false(self) -> None:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            res = BridgeDiagnosticsAndProbeRoutes.run_tests_for_projects(
                self.paths,
                target_projects=["alpha"],
                verbose=False,
                run_static_checks=False,
                use_sandbox=False,
                bridge_cls=_FailingBridgeCls,
            )
        self.assertFalse(res["ok"])
        out_txt = buf.getvalue()
        self.assertEqual(out_txt.count("=== FAILING HARNESS: alpha ==="), 1)
        self.assertIn("AssertionError: 42 != 99", out_txt)
        self.assertIn("! [test] FAIL", out_txt)

        stub_buf = io.StringIO()
        with contextlib.redirect_stdout(stub_buf):
            stub_res = BridgeDiagnosticsAndProbeRoutes.run_tests_for_projects(
                self.paths,
                target_projects=["alpha"],
                verbose=False,
                run_static_checks=False,
                use_sandbox=False,
                bridge_cls=_StubFailingBridgeCls,
            )
        self.assertFalse(stub_res["ok"])
        stub_txt = stub_buf.getvalue()
        self.assertEqual(stub_txt.count("=== FAILING HARNESS: alpha ==="), 1)
        self.assertIn("StubRunner Failure: expected 7 got 0", stub_txt)

    def test_probe_route_executes_allowlisted_cmd_and_pauses_non_allowlisted(self) -> None:
        code_ok, res_ok = BridgeDiagnosticsAndProbeRoutes.execute_probe_request(
            self.paths,
            raw_text="[PROBE]\n# Check workspace root\ncmd: pwd\n[/PROBE]",
            allow_unsandboxed_fallback=True,
        )
        self.assertEqual(code_ok, 200)
        self.assertTrue(res_ok["ok"])

        code_pause, res_pause = BridgeDiagnosticsAndProbeRoutes.execute_probe_request(
            self.paths,
            raw_text="ask: Is the mode pill open?",
            allow_unsandboxed_fallback=True,
        )
        self.assertEqual(code_pause, 422)
        self.assertTrue(res_pause["requires_interaction"])

    def test_execute_probe_request_packs_12kb_output(self) -> None:
        """Emits probe_t{turn}_{scope6}.txt packs with turn clamped >= 1."""
        from mxy.tasks.ProbeRunner import ProbeRunner

        big_text = ("line-for-probe-pack-" + ("x" * 70) + "\n") * 180

        class _FastProbeRunner(ProbeRunner):
            def execute_probe(self, raw_block: str, **kwargs: Any) -> Dict[str, Any]:
                out = big_text if "head -n 180" in raw_block else "/tmp/ws\n"
                gear = str(kwargs.get("gear_tag") or "[HIGH]")
                results = [{
                    "index": 1, "kind": "CMD", "raw": raw_block.strip(),
                    "returncode": 0, "duration_ms": 1, "output": out,
                }]
                reply = f"{gear}\n### [PROBE] Results\n{out}"
                return {
                    "ok": True, "cwd_rel": "tasks/data", "sandbox_mode": "fake-ro",
                    "results": results, "formatted_reply": reply, "packed": False, "file_specs": [],
                }

        class _FastProbeBridge:
            verbose = False

            @staticmethod
            def _get_probe_runner(p: WorkspacePaths, allow_unsandboxed_fallback: bool = False) -> ProbeRunner:
                return _FastProbeRunner(p, allow_unsandboxed_fallback=allow_unsandboxed_fallback)

        code_small, res_small = BridgeDiagnosticsAndProbeRoutes.execute_probe_request(
            self.paths, raw_text="[PROBE]\ncmd: pwd\n[/PROBE]",
            allow_unsandboxed_fallback=True, bridge_cls=_FastProbeBridge,
        )
        self.assertEqual(code_small, 200)
        self.assertFalse(res_small["packed"])
        self.assertEqual(res_small["file_specs"], [])

        probe_txt = "[PROBE]\ncwd: tasks/data\ncmd: head -n 180 big_probe_sample.txt\n[/PROBE]"
        with contextlib.redirect_stdout(io.StringIO()):
            code_big, res_big = BridgeDiagnosticsAndProbeRoutes.execute_probe_request(
                self.paths, raw_text=probe_txt, allow_unsandboxed_fallback=True,
                gear_tag="[MED]", probe_round=1, bridge_cls=_FastProbeBridge,
            )
            _, res_fallback = BridgeDiagnosticsAndProbeRoutes.execute_probe_request(
                self.paths, raw_text=probe_txt, allow_unsandboxed_fallback=True,
                turn_number=0, bridge_cls=_FastProbeBridge,
            )
            _, res_scoped = BridgeDiagnosticsAndProbeRoutes.execute_probe_request(
                self.paths, raw_text=probe_txt, allow_unsandboxed_fallback=True,
                turn_number=5, chat_scope="/app/chat_p2_probe", bridge_cls=_FastProbeBridge,
            )
        self.assertEqual(code_big, 200)
        self.assertTrue(res_big["ok"] and res_big["packed"])
        spec = res_big["file_specs"][0]
        self.assertRegex(spec["name"], r"^probe_t1_[0-9a-f]{6}\.txt$")
        self.assertTrue(f"[WMC-FILE-PAD id=F1 file={spec['name']}:" in spec["content"])
        self.assertTrue("line-for-probe-pack-" in spec["content"])
        self.assertTrue(f"Attached pack: {spec['name']}" in res_big["formatted_reply"])
        self.assertLess(len(res_big["formatted_reply"].encode("utf-8")), 4096)

        fb_name, sc_name = res_fallback["file_specs"][0]["name"], res_scoped["file_specs"][0]["name"]
        self.assertRegex(fb_name, r"^probe_t1_[0-9a-f]{6}\.txt$")
        self.assertRegex(sc_name, r"^probe_t5_[0-9a-f]{6}\.txt$")
        self.assertNotEqual(sc_name, spec["name"])
        self.assertTrue((self.paths.packs_dir / spec["name"]).is_file())
        self.assertTrue((self.paths.packs_dir / sc_name).is_file())

    def test_execute_probe_request_coalesces_read(self) -> None:
        """POST /probe coalesces sibling [READ] + [PROBE] and honors monotonic file_pad_id."""
        alpha_mod = self.root / "alpha" / "lib" / "python" / "mxy" / "alpha" / "Target.py"
        alpha_mod.parent.mkdir(parents=True, exist_ok=True)
        alpha_mod.write_text(
            "class Target:\n    \"\"\"Sample target.\"\"\"\n\n"
            + "".join(f"    CONST_{i} = '{'a' * 90}'\n" for i in range(110)),
            encoding="utf-8",
        )
        probe_data = self.root / "tasks" / "data" / "probe_lines.txt"
        probe_data.write_text(("probe-out-row-" + ("b" * 60) + "\n") * 90, encoding="utf-8")
        combined_block = (
            "`````text\n[READ]\nalpha/lib/python/mxy/alpha/Target.py#L1-L105\n[/READ]\n\n"
            "[PROBE]\ncwd: tasks/data\ncmd: head -n 80 probe_lines.txt\n[/PROBE]\n`````\n"
        )
        handler = _FakeDiagHandler(self.paths)
        with contextlib.redirect_stdout(io.StringIO()):
            handled = BridgeDiagnosticsAndProbeRoutes.handle_post_route(
                handler, "/probe",
                {"raw_text": combined_block, "use_sandbox": False, "gear_tag": "[HIGH]",
                 "turnNumber": 0, "chatScope": "/app/chat_turn1_recon", "file_pad_id": "F3"},
                "https://gemini.google.com",
            )
            BridgeDiagnosticsAndProbeRoutes.handle_post_route(
                handler, "/probe",
                {"raw_text": combined_block, "use_sandbox": False, "gear_tag": "[HIGH]",
                 "turnNumber": 2, "chatScope": "/app/chat_turn1_recon", "filePadId": "F0"},
                "https://gemini.google.com",
            )
        self.assertTrue(handled)
        code, resp, _ = handler.responses[-2]
        self.assertEqual(code, 200)
        self.assertTrue(resp["ok"] and resp["coalesced_read"] and resp["packed"])
        self.assertEqual(len(resp["file_specs"]), 1)
        spec = resp["file_specs"][0]
        self.assertRegex(spec["name"], r"^discovery_t1_[0-9a-f]{6}\.txt$")
        self.assertTrue("CONST_1" in spec["content"] and "probe-out-row-" in spec["content"])
        self.assertTrue(f"[WMC-FILE-PAD id=F3 file={spec['name']}:" in spec["content"])
        self.assertTrue("with WMC-FILE-PAD F3)" in resp["formatted_reply"])
        self.assertEqual(len(spec["manifest_files"]), 1)
        self.assertTrue(resp["formatted_reply"].startswith("[HIGH]\n"))

        code_fb, resp_fb, _ = handler.responses[-1]
        self.assertEqual(code_fb, 200)
        spec_fb = resp_fb["file_specs"][0]
        self.assertEqual(resp_fb["file_pad"]["file_id"], "F1")
        self.assertTrue(f"[WMC-FILE-PAD id=F1 file={spec_fb['name']}:" in spec_fb["content"])
        written_packs = sorted(p.name for p in self.paths.packs_dir.glob("*.txt"))
        self.assertEqual(written_packs, sorted([spec["name"], spec_fb["name"]]))

    def test_per_chat_and_session_scope_isolation_never_falls_back_to_global_logs(self) -> None:
        with contextlib.redirect_stdout(io.StringIO()):
            res_scoped = BridgeDiagnosticsAndProbeRoutes.run_tests_for_projects(
                self.paths,
                target_projects=["alpha"],
                verbose=False,
                run_static_checks=False,
                use_sandbox=False,
                origin_session_id="gemx:101",
                origin_tab_id=101,
                origin_chat_scope="/app/chat_a",
                bridge_cls=_FailingBridgeCls,
            )
        self.assertFalse(res_scoped["ok"])
        self.assertFalse(self.paths.last_test_run_path.exists())
        self.assertFalse(self.paths.last_test_output_path.exists())
        self.assertTrue(self.paths.with_scope("app_chat_a").last_test_run_path.is_file())

        with contextlib.redirect_stdout(io.StringIO()):
            res_cli = BridgeDiagnosticsAndProbeRoutes.run_tests_for_projects(
                self.paths,
                target_projects=["alpha"],
                verbose=False,
                run_static_checks=False,
                use_sandbox=False,
                bridge_cls=_FailingBridgeCls,
            )
        self.assertFalse(res_cli["ok"])
        self.assertTrue(self.paths.last_test_run_path.is_file())
        self.assertTrue(self.paths.last_test_output_path.is_file())

        chat_b = BridgeDiagnosticsAndProbeRoutes.read_last_test_status(
            self.paths,
            include_output=True,
            session_id="gemx:101",
            tab_id=101,
            chat_scope="/app/chat_b",
            bridge_cls=_FailingBridgeCls,
        )
        self.assertIsNone(chat_b["meta"])
        self.assertFalse(chat_b["exists"])
        self.assertEqual(chat_b["output"], "")
        self.assertEqual(chat_b["traceback_slices"], [])

        sess_b = BridgeDiagnosticsAndProbeRoutes.read_last_test_status(
            self.paths,
            include_output=True,
            session_id="gemx:202",
            bridge_cls=_FailingBridgeCls,
        )
        self.assertIsNone(sess_b["meta"])
        self.assertFalse(sess_b["exists"])
        self.assertEqual(sess_b["output"], "")

        slash_only = BridgeDiagnosticsAndProbeRoutes.read_last_test_status(
            self.paths,
            include_output=True,
            chat_scope="/",
            bridge_cls=_FailingBridgeCls,
        )
        self.assertIsNone(slash_only["meta"])
        self.assertFalse(slash_only["exists"])
        self.assertEqual(slash_only["output"], "")

        for explicit_cli in ("global", "local", "cli:local"):
            cli_view = BridgeDiagnosticsAndProbeRoutes.read_last_test_status(
                self.paths,
                include_output=True,
                session_id=explicit_cli,
                bridge_cls=_FailingBridgeCls,
            )
            self.assertIsNotNone(cli_view["meta"])
            self.assertTrue(cli_view["exists"])
            self.assertIn("AssertionError: 42 != 99", cli_view["output"])

    def test_read_last_test_status_fast_and_memo(self) -> None:
        """Skips TracebackSliceExtractor on include_output=False and memoizes GET /test-output."""
        import json
        import time
        from unittest.mock import patch
        from urllib.parse import quote
        from mxy.tasks.SymbolPatchApplier import SymbolPatchApplier
        from mxy.tasks.TracebackSliceExtractor import TracebackSliceExtractor

        TracebackSliceExtractor.clear_memo_cache()
        for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
            (self.root / "chatx" / sub).mkdir(parents=True, exist_ok=True)
        huge_js = self.root / "chatx" / "lib" / "javascript" / "mxy" / "chatx" / "HugeCtrl.js"
        huge_js.parent.mkdir(parents=True, exist_ok=True)
        filler = "".join(f"  step{idx}(x) {{\n    return x + {idx} + '{'p' * 48}';\n  }}\n" for idx in range(2200))
        huge_js.write_text(
            f"export class HugeCtrl {{\n{filler}  /** Triggers failure. */\n  failStep() {{\n    throw new Error('null batch');\n  }}\n}}\n",
            encoding="utf-8",
        )
        fail_line = 2 + (2200 * 3) + 2
        scoped = self.paths.with_scope("app_chat_fast")
        scoped.scoped_test_runs_dir().mkdir(parents=True, exist_ok=True)
        log_txt = f"  Error: null batch\n      at HugeCtrl.failStep ({'file://' + quote(str(huge_js))}:{fail_line}:11)\n"
        scoped.last_test_output_path.write_text(log_txt, encoding="utf-8")
        st = scoped.last_test_output_path.stat()
        scoped.last_test_run_path.write_text(
            json.dumps({"ok": False, "exit_code": 1, "mtime": round(st.st_mtime, 3), "log_bytes": st.st_size, "origin_chat_scope": "/app/chat_fast"}),
            encoding="utf-8",
        )

        ext_calls = 0
        orig_ext = TracebackSliceExtractor.extract_from_text

        def counting_ext(ext_self: Any, *args: Any, **kwargs: Any) -> Any:
            nonlocal ext_calls
            ext_calls += 1
            return orig_ext(ext_self, *args, **kwargs)

        with (
            patch.object(TracebackSliceExtractor, "extract_from_text", counting_ext),
            patch.object(SymbolPatchApplier, "index_symbols", wraps=SymbolPatchApplier.index_symbols) as spy_idx,
        ):
            t0 = time.monotonic()
            poll = BridgeDiagnosticsAndProbeRoutes.read_last_test_status(self.paths, include_output=False, chat_scope="/app/chat_fast")
            self.assertLess((time.monotonic() - t0) * 1000.0, 50.0)
            self.assertTrue(poll["exists"])
            self.assertFalse(poll["meta"]["ok"])
            self.assertEqual(poll["traceback_slices"], [])
            self.assertNotIn("output", poll)
            self.assertEqual(ext_calls, 0)
            self.assertEqual(spy_idx.call_count, 0)

            out_1 = BridgeDiagnosticsAndProbeRoutes.read_last_test_status(self.paths, include_output=True, chat_scope="/app/chat_fast")
            self.assertEqual(ext_calls, 1)
            self.assertEqual(out_1["traceback_slices"][0]["symbol"], "HugeCtrl.failStep")
            cold_idx_calls = spy_idx.call_count
            self.assertGreaterEqual(cold_idx_calls, 1)

            out_2 = BridgeDiagnosticsAndProbeRoutes.read_last_test_status(self.paths, include_output=True, chat_scope="/app/chat_fast")
            self.assertEqual(ext_calls, 2)
            self.assertEqual(spy_idx.call_count, cold_idx_calls)
            self.assertEqual(out_2["traceback_slices"][0]["symbol"], "HugeCtrl.failStep")

    def test_execute_ack_test_run_scoped_only(self) -> None:
        """Acknowledges matching session/chat shard without touching unscoped root runs."""
        import json

        with contextlib.redirect_stdout(io.StringIO()):
            BridgeDiagnosticsAndProbeRoutes.run_tests_for_projects(
                self.paths, target_projects=["alpha"], run_static_checks=False,
                use_sandbox=False, bridge_cls=_FakeBridgeCls,
            )
            BridgeDiagnosticsAndProbeRoutes.run_tests_for_projects(
                self.paths, target_projects=["alpha"], run_static_checks=False,
                use_sandbox=False, origin_session_id="gemx:51", origin_tab_id=51,
                origin_chat_scope="/app/chat_s1", bridge_cls=_FakeBridgeCls,
            )

        bare = BridgeDiagnosticsAndProbeRoutes.read_last_test_status(self.paths)
        self.assertEqual(bare["meta"]["origin_session_id"], "gemx:51")

        code_miss, res_miss = BridgeDiagnosticsAndProbeRoutes.execute_ack_test_run(
            self.paths, session_id="gemx:99", tab_id=99
        )
        self.assertEqual(code_miss, 200)
        self.assertFalse(res_miss["updated"])

        code_hit, res_hit = BridgeDiagnosticsAndProbeRoutes.execute_ack_test_run(
            self.paths, session_id="gemx:51", tab_id=51
        )
        self.assertEqual(code_hit, 200)
        self.assertTrue(res_hit["updated"])
        scoped_meta = json.loads(self.paths.with_scope("app_chat_s1").last_test_run_path.read_text(encoding="utf-8"))
        root_meta = json.loads(self.paths.last_test_run_path.read_text(encoding="utf-8"))
        self.assertTrue(scoped_meta["acknowledged"])
        self.assertFalse(root_meta["acknowledged"])

    def test_execute_run_tests_disjoint_write_lock(self) -> None:
        """Confirms execute_run_tests_request holds shared TEST lock strictly on requested projects."""
        import threading
        from unittest.mock import patch
        from mxy.tasks.BridgeConcurrencyCoordinator import BridgeConcurrencyCoordinator

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            for proj in ("tasks", "hcip", "alpha", "beta"):
                for sub in ("bin", "data", "docs", "lib", "tests"):
                    (root / proj / sub).mkdir(parents=True, exist_ok=True)
            paths = WorkspacePaths(projects_root=root)

            in_runner = threading.Event()
            finish_runner = threading.Event()

            class _SlowBridgeCls:
                _BRIDGE_RUNTIME_BOX: Dict[str, Any] = {}
                verbose = False

                @staticmethod
                def run_tests_for_projects(*_a: Any, **_kw: Any) -> Dict[str, Any]:
                    in_runner.set()
                    finish_runner.wait(timeout=5.0)
                    return {"ran": True, "ok": True, "exit_code": 0, "projects": ["alpha"], "traceback_slices": []}

            BridgeConcurrencyCoordinator.reset_state(_SlowBridgeCls)
            thr = threading.Thread(
                target=lambda: BridgeDiagnosticsAndProbeRoutes.execute_run_tests_request(
                    paths, raw_projects=["alpha"], origin_session_id="gemx:10", bridge_cls=_SlowBridgeCls
                )
            )
            thr.start()
            self.assertTrue(in_runner.wait(timeout=5.0))
            try:
                ticks = iter([100.0, 100.012])
                with patch("mxy.tasks.BridgeConcurrencyCoordinator.time.monotonic", side_effect=lambda: next(ticks, 100.012)):
                    tok_b, q_ms = BridgeConcurrencyCoordinator.acquire_locks(
                        "/ingest", BridgeConcurrencyCoordinator.MODE_WRITE, ["beta"], "gemx:20", bridge_cls=_SlowBridgeCls
                    )
                self.assertEqual(q_ms, 0)
                BridgeConcurrencyCoordinator.release_locks(tok_b, bridge_cls=_SlowBridgeCls)
            finally:
                finish_runner.set()
                thr.join(timeout=5.0)

    def test_satisfies_oo_granularity_verifier_bounds(self) -> None:
        verifier = OoGranularityVerifier(PROJECTS_ROOT)
        src_path = (
            PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "BridgeDiagnosticsAndProbeRoutes.py"
        )
        violations = verifier.inspect_python_file(
            "tasks/lib/python/mxy/tasks/BridgeDiagnosticsAndProbeRoutes.py",
            src_path.read_text(encoding="utf-8"),
        )
        self.assertEqual(violations, [])

    def test_post_run_tests_validates_and_forwards_incremental_changed_files(self) -> None:
        """Forwards changed_files into SeatbeltTestRunner on scoped runs and rejects non-list values."""
        seen_changed: List[Any] = []

        class _RecordingRunner(_FakeSeatbeltRunner):
            def run_suite(self, **kwargs: Any) -> Dict[str, Any]:
                seen_changed.append(kwargs.get("changed_files"))
                return super().run_suite(**kwargs)

        class _RecordingHandler(_FakeDiagHandler):
            SeatbeltTestRunner = _RecordingRunner

        alpha_lib = self.root / "alpha" / "lib" / "python" / "mxy" / "alpha"
        alpha_tpy = self.root / "alpha" / "tests" / "python" / "mxy" / "alpha"
        alpha_lib.mkdir(parents=True, exist_ok=True)
        alpha_tpy.mkdir(parents=True, exist_ok=True)
        (alpha_lib / "Item.py").write_text("class Item:\n    pass\n", encoding="utf-8")
        (alpha_tpy / "TestItem.py").write_text("import unittest\n", encoding="utf-8")

        handler = _RecordingHandler(self.paths)
        BridgeDiagnosticsAndProbeRoutes.handle_post_route(
            handler,
            "/run-tests",
            {"projects": ["alpha"], "changed_files": "invalid-string"},
            "https://gemini.google.com",
        )
        self.assertEqual(handler.responses[-1][0], 400)

        BridgeDiagnosticsAndProbeRoutes.handle_post_route(
            handler,
            "/run-tests",
            {
                "projects": ["alpha"],
                "run_static_checks": False,
                "changed_files": ["alpha/lib/python/mxy/alpha/Item.py"],
            },
            "https://gemini.google.com",
            req_chat_scope="/app/chat-inc-route",
        )
        code_inc, body_inc, _ = handler.responses[-1]
        self.assertEqual(code_inc, 200)
        self.assertEqual(seen_changed[-1], ["alpha/lib/python/mxy/alpha/Item.py"])
        self.assertEqual(body_inc["test_result"]["test_scope_mode"], "incremental")
        self.assertEqual(body_inc["test_result"]["meta"]["test_scope_mode"], "incremental")

        BridgeDiagnosticsAndProbeRoutes.handle_post_route(
            handler,
            "/run-tests",
            {
                "all_projects": True,
                "run_static_checks": False,
                "changed_files": ["alpha/lib/python/mxy/alpha/Item.py"],
            },
            "https://gemini.google.com",
            req_chat_scope="/app/chat-all-route",
        )
        code_all, body_all, _ = handler.responses[-1]
        self.assertEqual(code_all, 200)
        self.assertIsNone(seen_changed[-1])
        self.assertEqual(body_all["test_result"]["test_scope_mode"], "full")

    def test_monotonic_test_run_id_and_ingest_seq(self) -> None:
        """Exposes monotonic test_run_id and ingest_seq across /run-tests, /test-output, and /ack-test-run."""
        attr = FileAttributionLedger(self.paths)
        self.assertEqual(attr.next_ingest_seq(), 1)
        handler = _FakeDiagHandler(self.paths)

        BridgeDiagnosticsAndProbeRoutes.handle_post_route(
            handler, "/run-tests", {"projects": ["alpha"], "run_static_checks": False},
            "https://gemini.google.com", req_session_id="gemx:42", req_tab_id=42, req_chat_scope="/app/seq_chat",
        )
        code1, body1, _ = handler.responses[-1]
        self.assertEqual(code1, 200)
        self.assertEqual((body1["test_run_id"], body1["ingest_seq"]), (1, 1))
        self.assertEqual((body1["test_result"]["test_run_id"], body1["test_result"]["ingest_seq"]), (1, 1))
        self.assertEqual((body1["test_result"]["meta"]["test_run_id"], body1["test_result"]["meta"]["ingest_seq"]), (1, 1))

        with contextlib.redirect_stdout(io.StringIO()):
            stub_code, stub_body = BridgeDiagnosticsAndProbeRoutes.execute_run_tests_request(
                self.paths, raw_projects=["alpha"], run_static_checks=False, bridge_cls=_StubFailingBridgeCls
            )
        self.assertEqual(stub_code, 200)
        self.assertEqual((stub_body["test_run_id"], stub_body["ingest_seq"]), (2, 1))

        self.assertEqual(attr.next_ingest_seq(), 2)
        BridgeDiagnosticsAndProbeRoutes.handle_get_route(
            handler, "/test-output", "https://gemini.google.com", query_params={"chat_scope": ["/app/seq_chat"]}
        )
        out_body = handler.responses[-1][1]
        self.assertEqual((out_body["test_run_id"], out_body["ingest_seq"], out_body["current_ingest_seq"]), (1, 1, 2))

        BridgeDiagnosticsAndProbeRoutes.handle_post_route(
            handler, "/ack-test-run", {"test_run_id": 999}, "https://gemini.google.com",
            req_session_id="gemx:42", req_tab_id=42, req_chat_scope="/app/seq_chat",
        )
        self.assertFalse(handler.responses[-1][1]["updated"])

        BridgeDiagnosticsAndProbeRoutes.handle_post_route(
            handler, "/ack-test-run", {"test_run_id": 1}, "https://gemini.google.com",
            req_session_id="gemx:42", req_tab_id=42, req_chat_scope="/app/seq_chat",
        )
        self.assertTrue(handler.responses[-1][1]["updated"])
        self.assertEqual(handler.responses[-1][1]["test_run_id"], 1)


if __name__ == "__main__":
    unittest.main()
