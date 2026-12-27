"""HTTP route collaborator for Seatbelt test runs, issue bundles, UI snapshots, & probes."""

import datetime
import hashlib
import json
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

_COMMON_LIB_PYTHON = Path(__file__).resolve().parents[5] / "core" / "lib" / "python"
if _COMMON_LIB_PYTHON.is_dir() and str(_COMMON_LIB_PYTHON) not in sys.path:
    sys.path.insert(0, str(_COMMON_LIB_PYTHON))

"""HTTP route collaborator for Seatbelt test runs, issue bundles, UI snapshots, & probes."""
from .BridgeTestStatusStore import BridgeTestStatusStore
from .IssueBundleRecorder import IssueBundleRecorder
from .ProbeRunner import ProbeRunner
from .SeatbeltTestRunner import SeatbeltTestRunner
from .SprintStateLedger import SprintStateLedger
from .WorkspacePaths import WorkspacePaths


class BridgeDiagnosticsAndProbeRoutes:
    """Serves /run-tests, /test-output, /ack-test-run, /probe, /ui-snapshot, & /report-issue."""

    _PROBE_RUNNERS: Dict[str, ProbeRunner] = {}

    PROBE_PACK_THRESHOLD_BYTES = 12 * 1024
    PROBE_PACK_FILENAME = "probe_output_pack.txt"

    @classmethod
    def normalize_file_pad_id(cls, raw_id: Any) -> str:
        """Validate optional F{n} file_pad_id (n >= 1) and default to 'F1'."""
        from mxy.tasks.BridgeReadFilesService import BridgeReadFilesService

        return BridgeReadFilesService.normalize_file_pad_id(raw_id)

    @classmethod
    def _get_probe_runner(
        cls, paths: WorkspacePaths, allow_unsandboxed_fallback: bool = False, bridge_cls: Any = None
    ) -> ProbeRunner:
        """Return cached ProbeRunner per workspace root so allowlist mtime hot-reload persists."""
        getter = getattr(bridge_cls, "_get_probe_runner", None)
        if callable(getter):
            return getter(paths, allow_unsandboxed_fallback=allow_unsandboxed_fallback)
        key = f"{paths.projects_root}::{allow_unsandboxed_fallback}"
        runner = cls._PROBE_RUNNERS.get(key)
        if runner is None:
            runner = ProbeRunner(paths, allow_unsandboxed_fallback=allow_unsandboxed_fallback)
            cls._PROBE_RUNNERS[key] = runner
        return runner

    @classmethod
    def read_last_test_status(
        cls, paths: WorkspacePaths, include_output: bool = False,
        session_id: Optional[str] = None, tab_id: Optional[Any] = None,
        chat_scope: Optional[str] = None, bridge_cls: Any = None,
    ) -> Dict[str, Any]:
        """Load sharded per-chat/session test status without unscoped fallback."""
        return BridgeTestStatusStore.readLastTestStatus(
            paths, include_output=include_output, session_id=session_id,
            tab_id=tab_id, chat_scope=chat_scope, bridge_cls=bridge_cls,
        )

    @staticmethod
    def _emit_failing_harness_fallback(suite_res: Dict[str, Any], raw_log: str) -> None:
        """Print failing harness stdout banner if a custom runner stub omitted failing_harnesses."""
        if "failing_harnesses" in suite_res:
            return
        failed_lbl = ", ".join(
            suite_res.get("failed_projects") or suite_res.get("projects") or ["suite"]
        )
        rc_val = int(suite_res.get("exit_code") or 1)
        SeatbeltTestRunner._print_failing_harness(
            failed_lbl, raw_log or str(suite_res.get("output_tail") or ""), rc_val
        )

    @classmethod
    def run_tests_for_projects(
        cls, paths: WorkspacePaths, target_projects: Optional[Sequence[str]] = None,
        verbose: Optional[bool] = None, all_projects: bool = False, run_static_checks: bool = True,
        use_sandbox: bool = True, include_output: bool = False, origin_session_id: Optional[str] = None,
        origin_tab_id: Optional[Any] = None, origin_chat_scope: Optional[str] = None,
        changed_files: Optional[Sequence[str]] = None, skip_oo_granularity: bool = False,
        bridge_cls: Any = None,
    ) -> Dict[str, Any]:
        """Execute Seatbelt-jailed unit tests, persist logs, and extract traceback_slices."""
        is_verbose = bool(getattr(bridge_cls, "verbose", False)) if verbose is None else bool(verbose)
        runner_cls = getattr(bridge_cls, "SeatbeltTestRunner", None) or SeatbeltTestRunner
        runner = runner_cls(paths)
        scope_lbl = "--all" if all_projects else " ".join(target_projects or ())
        print(f"  > [test] SeatbeltTestRunner ({scope_lbl or 'none'})", flush=True)

        extra_kw: Dict[str, Any] = {"changed_files": list(changed_files)} if changed_files and not all_projects else {}
        if skip_oo_granularity and not all_projects:
            extra_kw["skip_oo_granularity"] = True
        suite_res = runner.run_suite(
            target_projects=target_projects, all_projects=all_projects,
            run_static_checks=run_static_checks, use_sandbox=use_sandbox,
            verbose=is_verbose, persist_logs=True, origin_session_id=origin_session_id,
            origin_tab_id=origin_tab_id, origin_chat_scope=origin_chat_scope, **extra_kw,
        )
        tid, iseq = BridgeTestStatusStore.ensureTestSeqStamps(paths, suite_res, allocate_if_missing=True)
        if not suite_res.get("ran"):
            msg = f"  ! [test] ERROR: {suite_res['error']}" if suite_res.get("error") else "  i [test] Skipped (no testable code projects touched)."
            print(msg, flush=True)
            return suite_res

        test_scope = WorkspacePaths.resolve_test_scope_id(origin_chat_scope, origin_session_id, origin_tab_id) or paths.scope_id
        scoped_out = paths.with_scope(test_scope).last_test_output_path
        rel_log = suite_res.get("rel_log_path") or paths.format_rel(scoped_out)
        projs, elapsed = suite_res.get("projects") or [], float(suite_res.get("duration_sec") or 0.0)
        sb_lbl, passed = suite_res.get("sandbox_mode", "sandbox"), bool(suite_res.get("ok"))
        raw_log = str(suite_res.get("output") or "")
        if not passed and not raw_log and scoped_out.is_file():
            raw_log = scoped_out.read_text(encoding="utf-8", errors="replace")

        if passed:
            print(f"  + [test] PASS ({sb_lbl}) in {elapsed:.2f}s ({', '.join(projs)})", flush=True)
        else:
            cls._emit_failing_harness_fallback(suite_res, raw_log)
            failed = suite_res.get("failed_projects") or projs
            print(f"  ! [test] FAIL (exit {suite_res.get('exit_code')}, {sb_lbl}) in {elapsed:.2f}s ({', '.join(failed)}) -> {rel_log}", flush=True)

        meta_obj = suite_res.get("meta")
        scope_mode = suite_res.get("test_scope_mode") or (meta_obj.get("test_scope_mode") if isinstance(meta_obj, dict) else None) or "full"
        result: Dict[str, Any] = {
            "ran": True, "ok": passed, "exit_code": int(suite_res.get("exit_code") or 0),
            "test_run_id": tid, "ingest_seq": iseq,
            "projects": projs, "failed_projects": list(suite_res.get("failed_projects") or []),
            "project_results": dict(suite_res.get("project_results") or {}),
            "static_checks": list(suite_res.get("static_checks") or []),
            "sandbox_mode": sb_lbl, "test_scope_mode": scope_mode, "duration_sec": elapsed,
            "meta": meta_obj, "rel_log_path": rel_log, "output_tail": suite_res.get("output_tail") or "",
            "traceback_slices": BridgeTestStatusStore.extractTracebackSlices(paths, passed, raw_log, bridge_cls=bridge_cls),
        }
        if include_output:
            result["output"] = raw_log
        return result

    @staticmethod
    def _validate_run_tests_projects(
        raw_projects: Any, all_projects: bool
    ) -> Tuple[Optional[List[str]], Optional[Tuple[int, Dict[str, Any]]]]:
        """Validate requested project slugs list for POST /run-tests."""
        if all_projects:
            return [], None
        if raw_projects is None:
            return ["tasks"], None
        if not isinstance(raw_projects, list):
            return None, (400, {"ok": False, "error": "'projects' must be a list of strings."})

        projects: List[str] = []
        for idx, item in enumerate(raw_projects, 1):
            if not isinstance(item, str) or not item.strip():
                return None, (
                    400, {"ok": False, "error": f"projects[{idx}] must be a non-empty string."}
                )
            tok = item.strip()
            if "/" in tok or "\\" in tok or ".." in tok:
                return None, (400, {"ok": False, "error": f"Invalid project slug: {tok!r}"})
            if tok not in projects:
                projects.append(tok)
        return projects, None

    @classmethod
    def _run_serialized_test_suite(
        cls, paths: WorkspacePaths, projects: List[str], all_projects: bool,
        run_static_checks: bool, include_output: bool, verbose: Optional[bool],
        eff_sess: Optional[str], origin_tab_id: Optional[Any], origin_chat_scope: Optional[str],
        sprint_id: Optional[str], ledger_mgr: SprintStateLedger, bridge_cls: Any,
        changed_files: Optional[Sequence[str]] = None, skip_oo_granularity: bool = False,
    ) -> Tuple[Dict[str, Any], Dict[str, int]]:
        """Acquire shared per-project TEST locks, publish status, and run jailed tests."""
        import inspect
        from mxy.tasks.BridgeConcurrencyCoordinator import BridgeConcurrencyCoordinator

        t_req_0 = time.monotonic()
        started_iso = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        started_ep = round(time.time(), 3)
        run_fn = getattr(bridge_cls, "run_tests_for_projects", None)
        is_hodo_default = getattr(run_fn, "__qualname__", "") == "HodoBridgeHandler.run_tests_for_projects"
        scopes = [BridgeConcurrencyCoordinator.WILDCARD_SCOPE] if all_projects else (list(projects) or [BridgeConcurrencyCoordinator.ROOT_SCOPE])
        run_kw: Dict[str, Any] = {
            "target_projects": projects, "verbose": verbose, "all_projects": all_projects,
            "run_static_checks": run_static_checks, "use_sandbox": True, "include_output": include_output,
            "origin_session_id": eff_sess, "origin_tab_id": origin_tab_id, "origin_chat_scope": origin_chat_scope,
        }
        if changed_files and not all_projects:
            run_kw["changed_files"] = list(changed_files)
        if skip_oo_granularity and not all_projects:
            run_kw["skip_oo_granularity"] = True

        BridgeConcurrencyCoordinator.set_operation(
            route="/run-tests", phase="queued", session_id=eff_sess, tab_id=origin_tab_id,
            started_at_iso=started_iso, started_at_epoch=started_ep, mono_start=t_req_0, scopes=scopes, bridge_cls=bridge_cls,
        )
        try:
            tok, queued_ms = BridgeConcurrencyCoordinator.acquire_locks(
                route="/run-tests", mode=BridgeConcurrencyCoordinator.MODE_TEST,
                scopes=scopes, session_id=eff_sess, bridge_cls=bridge_cls,
            )
            try:
                BridgeConcurrencyCoordinator.set_operation(
                    route="/run-tests", phase="testing", session_id=eff_sess, tab_id=origin_tab_id,
                    started_at_iso=started_iso, started_at_epoch=started_ep, mono_start=t_req_0, scopes=scopes, bridge_cls=bridge_cls,
                )
                t_test_0 = time.monotonic()
                if callable(run_fn) and not is_hodo_default:
                    params = inspect.signature(run_fn).parameters
                    call_kw = run_kw if ("skip_oo_granularity" in params or any(p.kind == p.VAR_KEYWORD for p in params.values())) else {k: v for k, v in run_kw.items() if k != "skip_oo_granularity"}
                    test_res = run_fn(paths, **call_kw)
                else:
                    eff_bridge = type("_DiagBridgeProxy", (bridge_cls,), {"SeatbeltTestRunner": getattr(bridge_cls, "SeatbeltTestRunner", SeatbeltTestRunner)}) if isinstance(bridge_cls, type) else bridge_cls
                    test_res = cls.run_tests_for_projects(paths, bridge_cls=eff_bridge, **run_kw)
                test_ms = int(round((time.monotonic() - t_test_0) * 1000.0))
                total_ms = int(round((time.monotonic() - t_req_0) * 1000.0))
                if sprint_id and test_res.get("ran") and not all_projects:
                    ledger_mgr.record_batch_test_result(sprint_id, passed=bool(test_res.get("ok")))
            finally:
                BridgeConcurrencyCoordinator.release_locks(tok, bridge_cls=bridge_cls)
        finally:
            BridgeConcurrencyCoordinator.clear_operation(bridge_cls=bridge_cls)
        return test_res, {"queued_ms": queued_ms, "test_ms": test_ms, "total_ms": total_ms}

    @classmethod
    def execute_run_tests_request(
        cls, paths: WorkspacePaths, raw_projects: Any = None, all_projects: bool = False,
        run_static_checks: bool = True, include_output: bool = False, verbose: Optional[bool] = None,
        origin_session_id: Optional[str] = None, origin_tab_id: Optional[Any] = None,
        origin_chat_scope: Optional[str] = None, sprint_id: Optional[str] = None,
        changed_files: Any = None, skip_oo_granularity: bool = False, bridge_cls: Any = None,
    ) -> Tuple[int, Dict[str, Any]]:
        """Serialize POST /run-tests under FIFO mutex, publish active_operation, and run tests."""
        projects, proj_err = cls._validate_run_tests_projects(raw_projects, bool(all_projects))
        if proj_err is not None or projects is None:
            return proj_err or (400, {"ok": False, "error": "Invalid projects."})
        if changed_files is not None and not isinstance(changed_files, (list, tuple)):
            return 400, {"ok": False, "error": "'changed_files' must be a list of strings."}
        norm_changed = (
            list(dict.fromkeys(s.strip() for s in changed_files if isinstance(s, str) and s.strip()))
            if changed_files and not all_projects else None
        )
        ledger_mgr = SprintStateLedger(paths)
        eff_sess = ledger_mgr.normalize_session_id(origin_session_id, origin_tab_id, default_session="") or None
        test_res, timings_ms = cls._run_serialized_test_suite(
            paths, projects, bool(all_projects), bool(run_static_checks), bool(include_output),
            verbose, eff_sess, origin_tab_id, origin_chat_scope, sprint_id, ledger_mgr, bridge_cls,
            changed_files=norm_changed, skip_oo_granularity=bool(skip_oo_granularity),
        )
        tid, iseq = BridgeTestStatusStore.ensureTestSeqStamps(paths, test_res, allocate_if_missing=True)
        tb_slices = list(test_res.get("traceback_slices") or [])
        base_out = {"test_run_id": tid, "ingest_seq": iseq, "test_result": test_res, "traceback_slices": tb_slices, "timings_ms": timings_ms}
        if not test_res.get("ran") and test_res.get("error"):
            return 500, {"ok": False, "error": str(test_res["error"]), **base_out}
        return 200, {"ok": True, **base_out}

    @classmethod
    def execute_ack_test_run(
        cls, paths: WorkspacePaths, mtime: Optional[Any] = None,
        session_id: Optional[str] = None, tab_id: Optional[Any] = None,
        chat_scope: Optional[str] = None, bridge_cls: Any = None, test_run_id: Optional[Any] = None
    ) -> Tuple[int, Dict[str, Any]]:
        """Mark target sharded (or explicit CLI) last_test_run.json acknowledged."""
        return BridgeTestStatusStore.executeAckTestRun(
            paths, mtime=mtime, session_id=session_id, tab_id=tab_id,
            chat_scope=chat_scope, bridge_cls=bridge_cls, test_run_id=test_run_id,
        )

    @classmethod
    def execute_ui_snapshot_request(
        cls, paths: WorkspacePaths, body: Dict[str, Any], bridge_cls: Any = None
    ) -> Tuple[int, Dict[str, Any]]:
        """Persist a sanitized <= 16 KB UI anomaly snapshot via IssueBundleRecorder."""
        _ = bridge_cls
        raw_snap = body.get("snapshot")
        if not isinstance(raw_snap, dict):
            return 400, {"ok": False, "error": "'snapshot' must be a JSON object."}
        res = IssueBundleRecorder(paths).save_ui_snapshot(
            snapshot=raw_snap,
            reason=str(body.get("reason") or raw_snap.get("reason") or "manual_snap"),
            session_id=body.get("session_id"), tab_id=body.get("tab_id"),
            chat_scope=body.get("chat_scope")
        )
        return 200, res

    @classmethod
    def execute_report_issue_request(
        cls, paths: WorkspacePaths, body: Dict[str, Any], bridge_cls: Any = None
    ) -> Tuple[int, Dict[str, Any]]:
        """Record a black-box diagnostic issue bundle + LATEST_ISSUE.txt via IssueBundleRecorder."""
        _ = bridge_cls
        raw_snap = body.get("ui_snapshot")
        raw_flights = body.get("flight_events")
        raw_console = body.get("console_errors")
        raw_extra = body.get("extra_context")
        res = IssueBundleRecorder(paths).record_issue_bundle(
            note=str(body.get("note") or ""), source=str(body.get("source") or "gemx-hud"),
            session_id=body.get("session_id"), tab_id=body.get("tab_id"),
            chat_scope=body.get("chat_scope"), sprint_id=body.get("sprint_id"),
            page_state=str(body.get("page_state") or ""),
            ui_snapshot=raw_snap if isinstance(raw_snap, dict) else None,
            flight_events=raw_flights if isinstance(raw_flights, list) else None,
            console_errors=raw_console if isinstance(raw_console, list) else None,
            extra_context=raw_extra if isinstance(raw_extra, dict) else None
        )
        print(
            f"  + [issue] Recorded diagnostic bundle ({res['bytes']} B) -> {res['rel_path']}",
            flush=True,
        )
        return 200, res

    @staticmethod
    def _log_probe_results(res: Dict[str, Any], is_verbose: bool) -> None:
        """Print concise subshell probe step outcomes to stdout."""
        sb_lbl, cwd_lbl = res.get("sandbox_mode", "sandbox"), res.get("cwd_rel", ".")
        for item in res.get("results") or []:
            if item.get("kind") == "ASK":
                print(f"  > [probe] ask: {item.get('raw')} -> user observation recorded", flush=True)
            else:
                print(
                    f"  > [probe] ({sb_lbl}, cwd={cwd_lbl}) cmd: {item.get('raw')} "
                    f"-> exit {item.get('returncode')} ({item.get('duration_ms', 0)} ms)",
                    flush=True,
                )
                if is_verbose and item.get("output"):
                    sys.stdout.write(str(item["output"]).rstrip() + "\n")
                    sys.stdout.flush()

    @classmethod
    def _maybe_pack_probe_response(
        cls,
        paths: WorkspacePaths,
        runner: ProbeRunner,
        res: Dict[str, Any],
        gear_tag: str,
        probe_round: Optional[int],
        max_rounds: int,
        probe_body: str = "",
        turn_number: Optional[Any] = None,
        scope_hint: Optional[str] = None,
        file_pad_id: Optional[Any] = None,
        bridge_cls: Any = None,
    ) -> None:
        """Delegate >= 12 KB probe packing with probe_t{turn}_{scope6}.txt."""
        from mxy.tasks.BridgeReadFilesService import BridgeReadFilesService

        threshold = int(getattr(bridge_cls, "PROBE_PACK_THRESHOLD_BYTES", cls.PROBE_PACK_THRESHOLD_BYTES))
        pack_name = BridgeReadFilesService.format_scoped_pack_filename(
            "probe", probe_body, turn_number=turn_number,
            fallback_turn=probe_round, scope_hint=scope_hint or paths.scope_id,
        )
        norm_fpad = cls.normalize_file_pad_id(file_pad_id)
        runner._pack_probe_response(
            res, gear_tag=gear_tag, probe_round=probe_round,
            max_rounds=max_rounds, threshold_bytes=threshold,
            pack_filename=pack_name, file_pad_id=norm_fpad,
        )

    @classmethod
    def execute_probe_request(
        cls, paths: WorkspacePaths, raw_text: str, allow_non_allowlist: bool = False,
        allow_catastrophic: bool = False, approved_commands: Optional[Dict[int, str]] = None,
        human_responses: Optional[Dict[int, str]] = None, use_sandbox: bool = True,
        gear_tag: str = "[HIGH]", probe_round: Optional[int] = None,
        max_rounds: int = ProbeRunner.DEFAULT_MAX_ROUNDS, verbose: Optional[bool] = None,
        allow_unsandboxed_fallback: bool = False, turn_number: Optional[Any] = None,
        chat_scope: Optional[str] = None, session_id: Optional[str] = None,
        read_files: Optional[Sequence[str]] = None, file_pad_id: Optional[Any] = None,
        bridge_cls: Any = None,
    ) -> Tuple[int, Dict[str, Any]]:
        """Execute [PROBE] (and sibling [READ]) with single-pack promotion."""
        from mxy.tasks.BridgeReadFilesService import BridgeReadFilesService

        is_verbose = bool(getattr(bridge_cls, "verbose", False)) if verbose is None else bool(verbose)
        probe_body, parsed_reads, p_err = BridgeReadFilesService.extract_probe_and_read_blocks(paths, raw_text)
        if p_err is not None or probe_body is None:
            return 400, {"ok": False, "requires_interaction": False, "error": p_err or "Invalid [PROBE] payload."}
        eff_reads = list(dict.fromkeys([*parsed_reads, *(read_files or ())]))
        norm_fpad = cls.normalize_file_pad_id(file_pad_id)

        runner = cls._get_probe_runner(paths, allow_unsandboxed_fallback=allow_unsandboxed_fallback, bridge_cls=bridge_cls)
        res = runner.execute_probe(
            probe_body, allow_non_allowlist=allow_non_allowlist,
            allow_catastrophic=allow_catastrophic, approved_commands=approved_commands,
            human_responses=human_responses, use_sandbox=use_sandbox, gear_tag=gear_tag,
            probe_round=probe_round, max_rounds=max_rounds,
        )
        if res.get("ok"):
            eff_scope = chat_scope or session_id or paths.scope_id
            if eff_reads:
                threshold = int(getattr(bridge_cls, "PROBE_PACK_THRESHOLD_BYTES", cls.PROBE_PACK_THRESHOLD_BYTES))
                c_err = BridgeReadFilesService.coalesce_discovery_probe_response(
                    paths, res, eff_reads, gear_tag=gear_tag, probe_round=probe_round,
                    turn_number=turn_number, scope_hint=eff_scope, threshold_bytes=threshold,
                    bridge_cls=bridge_cls, file_pad_id=norm_fpad,
                )
                if c_err is not None:
                    return c_err
            else:
                cls._maybe_pack_probe_response(
                    paths, runner, res, gear_tag, probe_round, max_rounds,
                    probe_body=probe_body, turn_number=turn_number, scope_hint=eff_scope,
                    file_pad_id=norm_fpad, bridge_cls=bridge_cls,
                )
            cls._log_probe_results(res, is_verbose)
            return 200, res
        if res.get("requires_interaction"):
            print(f"  i [probe] Paused for user review/input ({res.get('overall_tier')})", flush=True)
            return 422, res
        return 400, res

    @classmethod
    def handle_get_route(
        cls,
        handler: Any,
        route: str,
        origin: str,
        query_params: Optional[Dict[str, List[str]]] = None,
    ) -> bool:
        """Dispatch GET /test-output route with optional query provenance parameters."""
        if route != "/test-output":
            return False
        qs = query_params
        if qs is None and getattr(handler, "path", None):
            from urllib.parse import parse_qs, urlparse

            qs = parse_qs(urlparse(str(handler.path)).query)
        eff_qs = qs or {}
        q_sess = (eff_qs.get("session_id") or [None])[0]
        q_tab = (eff_qs.get("tab_id") or [None])[0]
        q_scope = (eff_qs.get("chat_scope") or [None])[0]
        fn = getattr(handler, "read_last_test_status", None)
        if callable(fn):
            try:
                payload = fn(
                    handler.paths, include_output=True,
                    session_id=q_sess, tab_id=q_tab, chat_scope=q_scope,
                )
            except TypeError:
                payload = fn(handler.paths, include_output=True)
        else:
            payload = cls.read_last_test_status(
                handler.paths, include_output=True, session_id=q_sess,
                tab_id=q_tab, chat_scope=q_scope, bridge_cls=type(handler),
            )
        handler._send_json(200, payload, origin)
        return True

    @classmethod
    def _dispatch_post_probe(
        cls,
        handler: Any,
        body: Dict[str, Any],
        origin: str,
        session_id: Optional[str] = None,
        chat_scope: Optional[str] = None,
    ) -> None:
        """Validate POST /probe JSON body and call execute_probe_request."""
        raw_text = str(body.get("raw_text") or "")
        if not raw_text.strip():
            handler._send_json(400, {"ok": False, "error": "Empty raw_text probe payload."}, origin)
            return
        raw_app, raw_hum = body.get("approved_commands"), body.get("human_responses")
        approved_map = {int(k): str(v) for k, v in raw_app.items() if str(k).isdigit()} if isinstance(raw_app, dict) else None
        human_map = {int(k): str(v) for k, v in raw_hum.items() if str(k).isdigit()} if isinstance(raw_hum, dict) else None
        raw_round, raw_max = body.get("probe_round"), body.get("max_rounds")
        probe_round = int(raw_round) if isinstance(raw_round, int) and not isinstance(raw_round, bool) and raw_round >= 1 else None
        max_rounds = int(raw_max) if isinstance(raw_max, int) and not isinstance(raw_max, bool) and raw_max >= 1 else ProbeRunner.DEFAULT_MAX_ROUNDS
        raw_turn = next((body.get(k) for k in ("turn_number", "turnNumber", "turn") if body.get(k) is not None), None)
        raw_reads = body.get("read_files") if isinstance(body.get("read_files"), list) else body.get("readFiles")
        raw_fpad = body.get("file_pad_id") if body.get("file_pad_id") is not None else body.get("filePadId")
        norm_fpad = cls.normalize_file_pad_id(raw_fpad)
        eff_scope = chat_scope or (str(body.get("chat_scope") or body.get("chatScope") or "") or None)
        eff_sess = session_id or (str(body.get("session_id") or body.get("sessionId") or "") or None)
        kw = {
            "raw_text": raw_text, "allow_non_allowlist": bool(body.get("allow_non_allowlist", False)),
            "allow_catastrophic": bool(body.get("allow_catastrophic", False)),
            "approved_commands": approved_map, "human_responses": human_map,
            "use_sandbox": bool(body.get("use_sandbox", True)),
            "gear_tag": str(body.get("gear_tag") or "[HIGH]").strip() or "[HIGH]",
            "probe_round": probe_round, "max_rounds": max_rounds,
            "verbose": bool(getattr(handler, "verbose", False)),
        }
        ext_kw = {
            **kw, "turn_number": raw_turn, "chat_scope": eff_scope,
            "session_id": eff_sess, "file_pad_id": norm_fpad,
        }
        if isinstance(raw_reads, list) and raw_reads:
            ext_kw["read_files"] = [str(x) for x in raw_reads if isinstance(x, str) and x.strip()]
        fn = getattr(handler, "execute_probe_request", None)
        if callable(fn) and getattr(fn, "__qualname__", "") != "HodoBridgeHandler.execute_probe_request":
            try:
                code, resp = fn(handler.paths, **ext_kw)
            except TypeError:
                code, resp = fn(handler.paths, **kw)
        else:
            code, resp = cls.execute_probe_request(handler.paths, bridge_cls=type(handler), **ext_kw)
        handler._send_json(code, resp, origin)

    @classmethod
    def handle_post_route(
        cls, handler: Any, route: str, body: Dict[str, Any], origin: str,
        req_session_id: Any = None, req_tab_id: Any = None, req_chat_scope: Any = None,
    ) -> bool:
        """Dispatch POST /ack-test-run, /ui-snapshot, /report-issue, /run-tests, and /probe."""
        import inspect

        bridge_cls = type(handler)
        sess_str = str(req_session_id) if req_session_id is not None else None
        scope_raw = req_chat_scope if req_chat_scope is not None else body.get("chat_scope")
        scope_str = str(scope_raw) if scope_raw is not None else None

        if route == "/ack-test-run":
            raw_tid = body.get("test_run_id", body.get("testRunId"))
            ack_kw: Dict[str, Any] = {"mtime": body.get("mtime"), "session_id": sess_str, "tab_id": req_tab_id, "chat_scope": scope_str}
            if raw_tid is not None:
                ack_kw["test_run_id"] = raw_tid
            fn = getattr(handler, "execute_ack_test_run", None)
            if callable(fn):
                try:
                    code, resp = fn(handler.paths, **ack_kw)
                except TypeError:
                    code, resp = fn(handler.paths, mtime=body.get("mtime"), session_id=sess_str, tab_id=req_tab_id)
            else:
                code, resp = cls.execute_ack_test_run(handler.paths, bridge_cls=bridge_cls, **ack_kw)
            handler._send_json(code, resp, origin)
            return True

        if route in ("/ui-snapshot", "/report-issue"):
            attr_name = "execute_ui_snapshot_request" if route == "/ui-snapshot" else "execute_report_issue_request"
            fn = getattr(handler, attr_name, None)
            fallback = getattr(cls, attr_name)
            code, resp = fn(handler.paths, body) if callable(fn) else fallback(handler.paths, body, bridge_cls=bridge_cls)
            handler._send_json(code, resp, origin)
            return True

        if route == "/run-tests":
            fn = getattr(handler, "execute_run_tests_request", None)
            is_hodo_fn = getattr(fn, "__qualname__", "") == "HodoBridgeHandler.execute_run_tests_request"
            rt_kw: Dict[str, Any] = {
                "raw_projects": body.get("projects"), "all_projects": bool(body.get("all_projects") or body.get("all", False)),
                "run_static_checks": bool(body.get("run_static_checks", True)), "include_output": bool(body.get("include_output", False)),
                "verbose": bool(getattr(handler, "verbose", False)), "origin_session_id": sess_str,
                "origin_tab_id": req_tab_id, "origin_chat_scope": scope_str, "sprint_id": str(body.get("sprint_id") or "") or None,
            }
            if body.get("changed_files") is not None:
                rt_kw["changed_files"] = body.get("changed_files")
            if bool(body.get("skip_oo_granularity") or body.get("skipOoGranularity", False)):
                rt_kw["skip_oo_granularity"] = True
            if callable(fn) and not is_hodo_fn:
                params = inspect.signature(fn).parameters
                call_kw = rt_kw if ("skip_oo_granularity" in params or any(p.kind == p.VAR_KEYWORD for p in params.values())) else {k: v for k, v in rt_kw.items() if k != "skip_oo_granularity"}
                code, resp = fn(handler.paths, **call_kw)
            else:
                code, resp = cls.execute_run_tests_request(handler.paths, bridge_cls=bridge_cls, **rt_kw)
            handler._send_json(code, resp, origin)
            return True

        if route == "/probe":
            cls._dispatch_post_probe(handler, body, origin, session_id=sess_str, chat_scope=scope_str)
            return True
        return False
