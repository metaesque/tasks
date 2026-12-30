"""HTTP route collaborator for Mode B /ingest, /apply-quarantine, & quarantine overlays."""

import datetime
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from .IngestReceiptAuditor import IngestReceiptAuditor
from .IngestRepairMerger import IngestRepairMerger
from mxy.tasks.AddendumNumberer import AddendumNumberer
from mxy.tasks.AtomicFileStager import AtomicFileStager
from mxy.tasks.BridgePostApplyFinalizer import BridgePostApplyFinalizer
from mxy.tasks.BridgeSecurityGateInspector import BridgeSecurityGateInspector
from mxy.tasks.CaptureParser import CaptureParser
from mxy.tasks.CodeValidator import CodeValidator
from mxy.tasks.FileAttributionLedger import FileAttributionLedger
from mxy.tasks.InterfaceGenerator import InterfaceGenerator
from mxy.tasks.LedgerApplier import LedgerApplier
from mxy.tasks.QuarantineManager import QuarantineManager
from mxy.tasks.SprintStateLedger import SprintStateLedger
from mxy.tasks.TodoDagScheduler import TodoDagScheduler
from mxy.tasks.WorkspacePaths import WorkspacePaths


class BridgeIngestAndQuarantineRoutes:
    """Serves /ingest and /apply-quarantine with FIFO serialization and write gates."""

    _LOCAL_FIFO_LOCK = threading.Lock()
    _LOCAL_INGEST_LOCK = threading.Lock()
    _LOCAL_LAUNCH_LOCK = threading.Lock()

    _SOURCE_TURN_RE = re.compile(r"(?:turn[-_]?|[-_]t)(\d+)\b", re.IGNORECASE)

    @classmethod
    def _parse_turn_number(cls, turn_number: Any, source_label: str = "") -> Optional[int]:
        """Resolve positive 1-indexed turn number from explicit arg or source_label."""
        if turn_number is not None and not isinstance(turn_number, bool):
            try:
                if int(turn_number) > 0:
                    return int(turn_number)
            except (TypeError, ValueError):
                pass
        m = cls._SOURCE_TURN_RE.search(str(source_label or ""))
        return int(m.group(1)) if (m and int(m.group(1)) > 0) else None

    @staticmethod
    def _snapshot_block_pre_shas(paths: WorkspacePaths, blocks: Dict[str, Any]) -> Dict[str, Optional[str]]:
        """Capture pre-write LF-normalized SHA-256 digests for target block paths."""
        attr, pre_shas = FileAttributionLedger(paths.with_scope(None)), {}
        for key in ("FILE", "FILE_PART", "PATCH", "APPEND", "RESOLVED_PATCH_FILES"):
            for entry in blocks.get(key) or ():
                if isinstance(entry, (tuple, list)) and len(entry) >= 2 and isinstance(entry[1], Path):
                    rel = paths.format_rel(entry[1])
                    if rel not in pre_shas:
                        pre_shas[rel] = attr.compute_file_sha256(rel)
        return pre_shas

    @staticmethod
    def _stamp_finish_payload(
        paths: WorkspacePaths, opts: Dict[str, Any], status_code: int, body_dict: Dict[str, Any]
    ) -> Tuple[int, Dict[str, Any]]:
        """Stamp monotonic ingest_seq and optional post-apply test_run_id onto response."""
        if opts.get("ingest_seq") is None:
            opts["ingest_seq"] = FileAttributionLedger(paths.with_scope(None)).next_ingest_seq()
        body_dict["ingest_seq"] = int(opts["ingest_seq"])
        t_res = body_dict.get("test_result")
        if isinstance(t_res, dict) and t_res.get("test_run_id") is not None:
            body_dict["test_run_id"] = int(t_res["test_run_id"])
        return status_code, body_dict

    @classmethod
    def _enter_fifo(
        cls, route: str, eff_sess: Optional[str], t0: float,
        bridge_cls: Any, scopes: Optional[Sequence[str]] = None,
    ) -> int:
        """Acquire FIFO-fair per-project exclusive WRITE locks."""
        from mxy.tasks.BridgeConcurrencyCoordinator import BridgeConcurrencyCoordinator

        _ = t0
        _tok, queued_ms = BridgeConcurrencyCoordinator.acquire_locks(
            route=route, mode=BridgeConcurrencyCoordinator.MODE_WRITE,
            scopes=scopes, session_id=eff_sess, bridge_cls=bridge_cls,
        )
        return queued_ms

    @classmethod
    def _exit_fifo(cls, bridge_cls: Any) -> None:
        """Release held per-project WRITE locks via BridgeConcurrencyCoordinator."""
        from mxy.tasks.BridgeConcurrencyCoordinator import BridgeConcurrencyCoordinator
        BridgeConcurrencyCoordinator.release_locks(bridge_cls=bridge_cls)

    @staticmethod
    def _set_op(
        bridge_cls: Any, route: str, phase: str, session_id: Optional[str] = None,
        tab_id: Optional[Any] = None, started_at_iso: Optional[str] = None,
        started_at_epoch: Optional[float] = None, mono_start: Optional[float] = None,
        scopes: Optional[Sequence[str]] = None,
    ) -> None:
        """Publish thread-scoped active operation snapshot."""
        from mxy.tasks.BridgeConcurrencyCoordinator import BridgeConcurrencyCoordinator

        BridgeConcurrencyCoordinator.set_operation(
            route=route, phase=phase, session_id=session_id, tab_id=tab_id,
            started_at_iso=started_at_iso, started_at_epoch=started_at_epoch,
            mono_start=mono_start, scopes=scopes, bridge_cls=bridge_cls,
        )

    @staticmethod
    def _clear_op(bridge_cls: Any) -> None:
        """Clear calling thread's active operation entry via BridgeConcurrencyCoordinator."""
        from mxy.tasks.BridgeConcurrencyCoordinator import BridgeConcurrencyCoordinator
        BridgeConcurrencyCoordinator.clear_operation(bridge_cls=bridge_cls)

    @staticmethod
    def _resolve_session_and_scope(
        paths: WorkspacePaths, session_id: Optional[str], tab_id: Optional[Any], bridge_cls: Any
    ) -> Tuple[Optional[str], Optional[str]]:
        """Normalize optional session_id and tab_id into (session_id, shard_scope_id)."""
        res_fn = getattr(bridge_cls, "_resolve_session_and_scope", None)
        if callable(res_fn):
            return res_fn(paths, session_id, tab_id)
        eff_sess = SprintStateLedger(paths).normalize_session_id(session_id, tab_id, default_session="") or None
        return eff_sess, (WorkspacePaths.sanitize_scope_id(eff_sess) if eff_sess else None)

    @staticmethod
    def _is_read_only_ingest_blocks(blocks: Dict[str, Any]) -> bool:
        """Return True if parsed blocks contain [READ] and zero other Mode B channels."""
        other = ("FILE", "FILE_PART", "PATCH", "APPEND", "JSON", "TODO", "REM", "ADD", "ATTACH", "SPRINT", "SPRINT_SEED", "SPRINT_UPDATE", "EXEC", "EMAIL_READ", "EMAIL_DRAFT")
        return bool(blocks.get("READ")) and not any(blocks.get(k) for k in other)

    @classmethod
    def evaluate_ingest_write_gates(
        cls, paths: WorkspacePaths, blocks: Dict[str, Any],
        resolved_patch_files: Sequence[Tuple[str, Path, str]], eff_sess: Optional[str],
        base_hashes: Optional[Dict[str, str]], symbol_base_hashes: Optional[Dict[str, str]],
        force_overwrite: bool, allow_high_risk: bool,
        authorized_control_plane_files: Optional[Iterable[str]], is_verbose: bool,
        bridge_cls: Any = None, sprint_id: Optional[str] = None, chat_scope: Optional[str] = None,
    ) -> Optional[Tuple[int, Dict[str, Any]]]:
        """Delegate pre-write compaction, hash-conflict, and high-risk gates."""
        eff_resolved = list(resolved_patch_files) + list(blocks.get("APPEND") or ())
        gate_blocks = {**blocks, "RESOLVED_PATCH_FILES": eff_resolved} if blocks.get("APPEND") else blocks
        return BridgeSecurityGateInspector.evaluate_ingest_write_gates(
            paths, gate_blocks, eff_resolved, eff_sess, base_hashes,
            symbol_base_hashes, force_overwrite, allow_high_risk,
            authorized_control_plane_files, is_verbose, bridge_cls=bridge_cls,
            sprint_id=sprint_id, chat_scope=chat_scope,
        )

    @staticmethod
    def _format_quarantine_failure(
        q_paths: WorkspacePaths, inspection: Dict[str, Any], include_broken_count: bool = False,
        quarantine_mgr: Optional[QuarantineManager] = None,
    ) -> Dict[str, Any]:
        """Build structured quarantine validation failure dictionary with staged files."""
        q_errs = inspection.get("errors") or []
        staged = inspection.get("staged_files")
        if staged is None:
            staged = IngestRepairMerger.listStagedQuarantineFiles(q_paths.with_scope(None), quarantine_mgr, q_errs) if quarantine_mgr else []
        qid = inspection.get("quarantine_id")
        q_meta: Dict[str, Any] = {
            "quarantine_id": qid, "quarantine_dir": q_paths.format_rel(q_paths.quarantine_dir),
            "files_dir": q_paths.format_rel(q_paths.quarantine_files_dir),
            "errors_path": inspection.get("errors_path") or q_paths.format_rel(q_paths.quarantine_errors_path),
            "file_count": inspection.get("file_count", 0), "patch_block_count": inspection.get("patch_block_count", 0),
            "error_count": len(q_errs), "errors": q_errs, "staged_files": list(staged), "staged_quarantine_files": list(staged),
        }
        if include_broken_count:
            q_meta["broken_file_count"] = len({e.get("rel_path") for e in q_errs if e.get("rel_path")})
        return {
            "ok": False, "quarantined": bool(inspection.get("exists", not include_broken_count)),
            "quarantine_id": qid, "quarantine": q_meta, "staged_files": list(staged),
            "staged_quarantine_files": list(staged), "errors": q_errs,
            "error": inspection.get("error_summary") or "Quarantine still contains validation errors.",
        }

    @classmethod
    def _save_quarantine_response(
        cls, paths: WorkspacePaths, quarantine_mgr: QuarantineManager,
        raw_text: str, parse_res: Dict[str, Any], opts: Dict[str, Any],
        extra_error: Optional[str] = None, status_code: int = 400,
        error_text: Optional[str] = None, extra_fields: Optional[Dict[str, Any]] = None,
    ) -> Tuple[int, Dict[str, Any]]:
        """Save quarantine shard with provenance, enrich metadata, and emit audit log."""
        q_info = quarantine_mgr.save_quarantine(
            raw_text, parse_res, source_label=opts["source_label"], extra_error=extra_error,
            chat_scope=opts.get("origin_chat_scope"), session_id=opts.get("eff_sess"),
            tab_id=opts.get("origin_tab_id"), turn_index=opts.get("turn_number"),
        )
        staged = list(q_info["staged_files"]) if "staged_files" in q_info else IngestRepairMerger.listStagedQuarantineFiles(paths, quarantine_mgr, q_info["errors"])
        q_info["staged_quarantine_files"] = staged
        resp: Dict[str, Any] = {
            "ok": False, "quarantined": True, "quarantine": q_info,
            "staged_quarantine_files": staged, "errors": q_info["errors"],
            "error": error_text or extra_error or parse_res.get("error_summary") or "Quarantine failed.",
        }
        if extra_fields:
            resp.update(extra_fields)
        IngestReceiptAuditor.enrichQuarantineResponse(
            resp, q_info, request_id=opts.get("ingest_seq"),
            chat_scope=opts.get("origin_chat_scope"), turn=opts.get("turn_number"),
        )
        return status_code, resp

    @staticmethod
    def _finalize_route_apply(
        paths: WorkspacePaths, targets: Dict[str, Path], active_ver: int,
        counts: Dict[str, int], written_rels: List[str], meta: Dict[str, Any],
        scheduler: TodoDagScheduler, applier: LedgerApplier, indexer: InterfaceGenerator,
        opts: Dict[str, Any], timings_ms: Dict[str, int], route_label: str,
    ) -> Dict[str, Any]:
        """Delegate post-write vendor sync, ledger updates, tests, and indexing."""
        return BridgePostApplyFinalizer.finalize_post_apply(
            paths=paths, targets=targets, active_ver=active_ver, counts=counts, written_rels=written_rels,
            attach_directives=meta.get("attach_directives") or [], sprint_manifests=meta.get("sprint_manifests") or [],
            sprint_seeds=meta.get("sprint_seeds") or [], sprint_updates=meta.get("sprint_updates") or [],
            read_requests=meta.get("read_requests") or [], pending_parts=meta.get("pending_parts") or [],
            sync_common_targets=opts["sync_common_targets"], scheduler=scheduler, applier=applier, indexer=indexer,
            run_tests=opts["run_tests"], stage_drafts=opts["stage_drafts"], is_verbose=opts["is_verbose"],
            route_label=route_label, origin_session_id=opts["eff_sess"], origin_tab_id=opts["origin_tab_id"],
            origin_chat_scope=opts["origin_chat_scope"], phase_timings=timings_ms, bridge_cls=opts["bridge_cls"],
            sprint_id=opts.get("sprint_id"), batch_id=opts.get("batch_id"), turn_number=opts.get("turn_number"),
        )

    @classmethod
    def _run_serialized_route(
        cls, route: str, paths: WorkspacePaths, write_scopes: Sequence[str], opts: Dict[str, Any],
        runner_fn: Callable[[Dict[str, int], Callable[[int, Dict[str, Any]], Tuple[int, Dict[str, Any]]]], Tuple[int, Dict[str, Any]]],
    ) -> Tuple[int, Dict[str, Any]]:
        """Serialize a write route under per-project FIFO locks with timing and seq stamps."""
        t_req_0, started_ep = time.monotonic(), round(time.time(), 3)
        started_iso = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        opts.update({"started_iso": started_iso, "started_ep": started_ep, "t_req_0": t_req_0})
        timings_ms = {"queued_ms": 0, "validate_ms": 0, "write_ms": 0, "interface_inventory_ms": 0, "bundle_ms": 0, "test_ms": 0, "total_ms": 0}

        def finish(status_code: int, body_dict: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
            timings_ms["total_ms"] = int(round((time.monotonic() - t_req_0) * 1000.0))
            body_dict["timings_ms"] = dict(timings_ms)
            return cls._stamp_finish_payload(paths, opts, status_code, body_dict)

        bridge_cls = opts["bridge_cls"]
        cls._set_op(bridge_cls, route=route, phase="queued", session_id=opts["eff_sess"], tab_id=opts["origin_tab_id"], started_at_iso=started_iso, started_at_epoch=started_ep, mono_start=t_req_0, scopes=write_scopes)
        try:
            timings_ms["queued_ms"] = cls._enter_fifo(route, opts["eff_sess"], t_req_0, bridge_cls, scopes=write_scopes)
            try:
                opts["ingest_seq"] = FileAttributionLedger(paths.with_scope(None)).next_ingest_seq()
                return runner_fn(timings_ms, finish)
            finally:
                cls._exit_fifo(bridge_cls)
        finally:
            cls._clear_op(bridge_cls)

    @classmethod
    def _handle_ingest_quarantine_overlay(
        cls, paths: WorkspacePaths, quarantine_mgr: QuarantineManager, applier: LedgerApplier,
        scheduler: TodoDagScheduler, indexer: InterfaceGenerator, targets: Dict[str, Path],
        active_ver: int, raw_text: str, parse_res: Dict[str, Any], opts: Dict[str, Any],
        t_val_0: float, timings_ms: Dict[str, int], finish: Callable[[int, Dict[str, Any]], Tuple[int, Dict[str, Any]]],
    ) -> Tuple[int, Dict[str, Any]]:
        """Overlay a repair capture onto active quarantine shard and promote if clean."""
        _ = parse_res
        q_paths, pre_missing = quarantine_mgr.paths, IngestRepairMerger.snapshotMissingTargets(paths, raw_text)
        inspection = IngestRepairMerger.prepareOverlay(paths, quarantine_mgr, applier.validator, raw_text, opts)
        if not inspection["ok"]:
            timings_ms["validate_ms"] = int(round((time.monotonic() - t_val_0) * 1000.0))
            body = cls._format_quarantine_failure(q_paths, inspection, include_broken_count=True, quarantine_mgr=quarantine_mgr)
            body["quarantined"] = bool(inspection.get("exists", True))
            IngestReceiptAuditor.enrichQuarantineResponse(body, body["quarantine"], request_id=opts.get("ingest_seq"), chat_scope=opts.get("origin_chat_scope"), turn=opts.get("turn_number"))
            return finish(400, body)
        q_blocks = inspection["blocks"]
        oo_debt, hard_oo, oo_ms = IngestRepairMerger.partitionOoViolations(paths, q_blocks.get("FILE") or (), q_blocks.get("RESOLVED_PATCH_FILES") or ())
        timings_ms["oo_check_ms"] = oo_ms
        if hard_oo:
            timings_ms["validate_ms"] = int(round((time.monotonic() - t_val_0) * 1000.0))
            oo_msg, staged = (CaptureParser.format_errors_summary(hard_oo) or hard_oo[0]["message"]), IngestRepairMerger.listStagedQuarantineFiles(paths, quarantine_mgr, hard_oo)
            q_meta = {"quarantine_id": inspection.get("quarantine_id"), "quarantine_dir": q_paths.format_rel(q_paths.quarantine_dir), "files_dir": q_paths.format_rel(q_paths.quarantine_files_dir), "errors_path": q_paths.format_rel(q_paths.quarantine_errors_path), "error_count": len(hard_oo), "errors": hard_oo, "staged_files": staged, "staged_quarantine_files": staged}
            resp_oo = {"ok": False, "quarantined": True, "oo_granularity_failed": True, "oo_backstop_exceeded": True, "quarantine": q_meta, "staged_quarantine_files": staged, "errors": hard_oo, "error": oo_msg}
            IngestReceiptAuditor.enrichQuarantineResponse(resp_oo, q_meta, request_id=opts.get("ingest_seq"), chat_scope=opts.get("origin_chat_scope"), turn=opts.get("turn_number"))
            return finish(422, resp_oo)
        gate_resp = cls._check_cross_chat_sprint_update_gate(paths, q_blocks, opts) or cls.evaluate_ingest_write_gates(
            paths, q_blocks, q_blocks.get("RESOLVED_PATCH_FILES") or [], opts["eff_sess"], opts["base_hashes"], None,
            opts["force_overwrite"], opts["allow_high_risk"], opts["authorized_control_plane_files"], opts["is_verbose"],
            bridge_cls=opts["bridge_cls"], sprint_id=opts.get("sprint_id"), chat_scope=opts.get("origin_chat_scope"),
        )
        if gate_resp is not None:
            timings_ms["validate_ms"] = int(round((time.monotonic() - t_val_0) * 1000.0))
            return finish(gate_resp[0], gate_resp[1])
        opts["pre_write_shas"] = cls._snapshot_block_pre_shas(paths, q_blocks)
        pre_state = IngestReceiptAuditor.snapshotPreState(paths, q_blocks, targets=targets, quarantine_dir=q_paths.quarantine_dir, raw_text=raw_text)
        timings_ms["validate_ms"], t_wr_0 = int(round((time.monotonic() - t_val_0) * 1000.0)), time.monotonic()
        cls._set_op(opts["bridge_cls"], route="/ingest", phase="writing", session_id=opts["eff_sess"], tab_id=opts["origin_tab_id"])
        ok_q, q_res = quarantine_mgr.apply_quarantine(targets, applier.load_state(), source_label=opts["source_label"])
        timings_ms["write_ms"] = int(round((time.monotonic() - t_wr_0) * 1000.0))
        if not ok_q:
            return finish(400, {"ok": False, "quarantined": True, "errors": q_res.get("errors") or [], "error": q_res.get("error_summary") or "Quarantine overlay promotion failed."})
        payload = cls._finalize_route_apply(paths, targets, active_ver, q_res["counts"], q_res["written_files"], q_res, scheduler, applier, indexer, opts, timings_ms, "/ingest")
        IngestRepairMerger.finalizeCommit(paths, q_res["written_files"], pre_missing, payload, opts)
        qid_eff = q_res.get("quarantine_id") or inspection.get("quarantine_id")
        payload.update({"promoted_from_quarantine": True, "archived_to": q_res.get("archived_to"), "oo_debt_items": oo_debt})
        if oo_debt:
            payload["has_oo_debt"] = True
        IngestReceiptAuditor.attachReceiptsAndAudit(
            paths, payload, request_id=opts.get("ingest_seq"), pre_state=pre_state,
            counts=q_res["counts"], written_rels=q_res["written_files"], raw_text=raw_text,
            promoted_from_quarantine=True, quarantine_id=qid_eff, targets=targets,
            sprint_updates=q_res.get("sprint_updates"),
        )
        return finish(200, payload)

    @classmethod
    def _check_cross_chat_sprint_update_gate(
        cls, paths: WorkspacePaths, blocks: Dict[str, Any], opts: Dict[str, Any]
    ) -> Optional[Tuple[int, Dict[str, Any]]]:
        updates, req_sid = (blocks.get("SPRINT_UPDATE") or []), (str(opts.get("sprint_id") or "").strip() or None)
        req_scope, mgr = str(opts.get("origin_chat_scope") or "").strip(), SprintStateLedger(paths)
        if not updates:
            if req_sid:
                mgr.resolve_active_ledger(sprint_id=req_sid, session_id=opts.get("eff_sess"), tab_id=opts.get("origin_tab_id"), chat_scope=req_scope or None)
            return None
        if req_sid:
            safe_sid = mgr.sanitize_sprint_id(req_sid)
            for upd in updates:
                u_sid = str(upd.get("sprint_id") or upd.get("sprintId") or "").strip() if isinstance(upd, dict) else ""
                if u_sid and mgr.sanitize_sprint_id(u_sid) != safe_sid:
                    return 409, {"ok": False, "conflict": True, "error": f"Mismatched sprint_id in [SPRINT_UPDATE] ({u_sid!r} != {req_sid!r})."}
            if mgr.resolve_active_ledger(sprint_id=req_sid, session_id=opts.get("eff_sess"), tab_id=opts.get("origin_tab_id"), chat_scope=req_scope or None) is None:
                direct = mgr.load_ledger(safe_sid) if safe_sid else None
                err_msg = f"Sprint ledger {req_sid!r} not found for [SPRINT_UPDATE]." if direct is None else f"Cross-chat or terminal [SPRINT_UPDATE] refused for sprint {req_sid!r}."
                return 409, {"ok": False, "conflict": True, "error": err_msg}
            return None
        matched = mgr.resolve_active_ledger(session_id=opts.get("eff_sess"), tab_id=opts.get("origin_tab_id"), chat_scope=req_scope or None)
        for upd in updates:
            u_sid = str(upd.get("sprint_id") or upd.get("sprintId") or "").strip() if isinstance(upd, dict) else ""
            if u_sid and (matched is None or mgr.sanitize_sprint_id(u_sid) != matched.get("sprint_id")):
                return 409, {"ok": False, "conflict": True, "error": f"Cross-chat [SPRINT_UPDATE] refused for sprint {u_sid!r}."}
        other_ch = ("FILE", "FILE_PART", "PATCH", "APPEND", "TODO", "REM", "ADD", "JSON", "RFQ", "ATTACH", "SPRINT", "SPRINT_SEED")
        if req_scope and matched is None and not any(bool(blocks.get(k)) for k in other_ch):
            return 409, {"ok": False, "conflict": True, "error": f"Cross-chat [SPRINT_UPDATE] refused: no sprint ledger matches chat_scope {req_scope!r}."}
        return None

    @classmethod
    def _make_scoped_ledger_notifier(
        cls, paths: WorkspacePaths, opts: Dict[str, Any]
    ) -> Callable[[Dict[str, Any], Sequence[str], str], None]:
        def _notify(blocks: Dict[str, Any], written_rels: Sequence[str], source_label: str) -> None:
            if not written_rels and not blocks.get("SPRINT") and not blocks.get("SPRINT_UPDATE"):
                return
            try:
                mgr = SprintStateLedger(paths)
                req_sid = str(opts.get("sprint_id") or "").strip() or None
                req_scope = str(opts.get("origin_chat_scope") or "").strip() or None
                eff_sess, tab_id, upd_list = opts.get("eff_sess"), opts.get("origin_tab_id"), blocks.get("SPRINT_UPDATE")
                if req_sid is None and req_scope is None and eff_sess is None and tab_id is None:
                    cand = mgr.resolve_active_ledger()
                    if cand and str(cand.get("chat_scope") or "").strip() and str(source_label or "").startswith("gemx"):
                        upd_list = None
                mgr.record_external_writes(
                    written_rels=written_rels, source_label=source_label, session_id=eff_sess,
                    sprint_manifests=blocks.get("SPRINT"), sprint_updates=upd_list,
                    sprint_id=req_sid, tab_id=tab_id, chat_scope=req_scope,
                )
                IngestRepairMerger.syncDoneClaims(paths, opts)
            except Exception:
                pass

        return _notify

    @staticmethod
    def _verify_candidate_oo_bounds(
        paths: WorkspacePaths, file_entries: Sequence[Tuple[str, Path, str]],
        resolved_patches: Sequence[Tuple[str, Path, str]]
    ) -> Tuple[List[Dict[str, Any]], int]:
        """Delegate <25ms in-memory OoGranularityVerifier checks to IngestRepairMerger."""
        return IngestRepairMerger.verifyOoBounds(paths, file_entries, resolved_patches)

    @classmethod
    def _resolve_patches_and_oo_debt(
        cls, paths: WorkspacePaths, eff_raw_text: str, parse_res: Dict[str, Any],
        blocks: Dict[str, Any], accepted_new_files: Sequence[Tuple[str, Path, str]],
        validator: CodeValidator, applier: LedgerApplier, quarantine_mgr: QuarantineManager,
        opts: Dict[str, Any], timings_ms: Dict[str, int],
    ) -> Optional[Tuple[int, Dict[str, Any]]]:
        """Resolve surgical patches, evaluate write gates, and partition OO debt."""
        eff_b_hashes = None if opts["force_overwrite"] else opts["base_hashes"]
        if eff_b_hashes:
            blocks["BASE_HASHES"] = eff_b_hashes
        resolved_patch_files, raw_patch_list = list(accepted_new_files), list(blocks.get("PATCH") or [])
        if raw_patch_list:
            p_files, patch_errors = applier.resolve_patches(raw_patch_list, base_hashes=eff_b_hashes)
            if patch_errors:
                p_err = CaptureParser.format_errors_summary(patch_errors) or "Patch failed."
                if any(int(e.get("status_code") or 400) == 409 for e in patch_errors):
                    raw_conf = [{"rel_path": e["rel_path"], "channel": e.get("channel", "PATCH"), "line": e.get("line", 1), "kind": "patch_conflict", "status_code": 409, "message": e["message"]} for e in patch_errors]
                    return 409, {"ok": False, "conflict": True, "conflicts": FileAttributionLedger(paths).enrich_conflicts(raw_conf), "error": p_err}
                return cls._save_quarantine_response(paths, quarantine_mgr, eff_raw_text, parse_res, opts, extra_error=p_err, status_code=400, error_text=p_err)
            resolved_patch_files.extend(p_files)
        if resolved_patch_files:
            blocks["RESOLVED_PATCH_FILES"], blocks["RESOLVED_PATCH_COUNT"] = resolved_patch_files, (len(raw_patch_list) + len(accepted_new_files))
        gate_out = cls.evaluate_ingest_write_gates(
            paths, blocks, resolved_patch_files, opts["eff_sess"], opts["base_hashes"], opts["symbol_base_hashes"],
            opts["force_overwrite"], opts["allow_high_risk"], opts["authorized_control_plane_files"],
            opts["is_verbose"], bridge_cls=opts["bridge_cls"], sprint_id=opts.get("sprint_id"), chat_scope=opts.get("origin_chat_scope"),
        )
        if gate_out is not None:
            return gate_out
        orig_files, orig_patches = list(blocks.get("FILE") or ()), list(resolved_patch_files)
        if opts.get("auto_format"):
            if orig_files:
                blocks["FILE"] = validator.format_ingest_entries(orig_files)
            if orig_patches:
                resolved_patch_files = validator.format_ingest_entries(orig_patches)
                blocks["RESOLVED_PATCH_FILES"] = resolved_patch_files
        oo_debt, hard_oo, oo_ms = IngestRepairMerger.partitionOoViolations(paths, blocks.get("FILE") or (), resolved_patch_files)
        if (oo_debt or hard_oo) and opts.get("auto_format"):
            o_debt, o_hard, _ = IngestRepairMerger.partitionOoViolations(paths, orig_files, orig_patches)
            if not o_hard and not o_debt:
                blocks["FILE"], resolved_patch_files, oo_debt, hard_oo = orig_files, orig_patches, o_debt, o_hard
                if orig_patches:
                    blocks["RESOLVED_PATCH_FILES"] = orig_patches
        timings_ms["oo_check_ms"] = oo_ms
        if hard_oo:
            oo_msg = CaptureParser.format_errors_summary(hard_oo) or hard_oo[0]["message"]
            return cls._save_quarantine_response(
                paths, quarantine_mgr, eff_raw_text, parse_res, opts, extra_error=oo_msg,
                status_code=422, error_text=oo_msg, extra_fields={"oo_granularity_failed": True, "oo_backstop_exceeded": True},
            )
        opts["oo_debt_items"] = oo_debt
        return None

    @classmethod
    def _run_locked_ingest(
        cls, paths: WorkspacePaths, raw_text: str, opts: Dict[str, Any],
        timings_ms: Dict[str, int], finish: Callable[[int, Dict[str, Any]], Tuple[int, Dict[str, Any]]],
    ) -> Tuple[int, Dict[str, Any]]:
        """Validate, gate, soft-commit <1,100L OO debt, and apply Mode B."""
        t_val_0 = time.monotonic()
        cls._set_op(opts["bridge_cls"], route="/ingest", phase="validating", session_id=opts["eff_sess"], tab_id=opts["origin_tab_id"], started_at_iso=opts["started_iso"], started_at_epoch=opts["started_ep"], mono_start=opts["t_req_0"])
        paths.ensure_dirs()
        IngestReceiptAuditor.emitStartLog(
            request_id=opts.get("ingest_seq"), chat_scope=opts.get("origin_chat_scope"),
            turn=opts.get("turn_number"), merge_quarantine=opts.get("merge_quarantine"),
            quarantine_id=opts.get("quarantine_id"),
        )
        pg = IngestReceiptAuditor.evaluatePendingGuard(
            paths, merge_quarantine=opts.get("merge_quarantine"), quarantine_id=opts.get("quarantine_id"),
            scope_id=opts["eff_scope"], chat_scope=opts.get("origin_chat_scope"),
            session_id=opts["eff_sess"], tab_id=opts["origin_tab_id"],
        )
        opts["pending_guard"] = pg
        if pg["mode"] == "reject_stale":
            timings_ms["validate_ms"] = int(round((time.monotonic() - t_val_0) * 1000.0))
            return finish(int(pg.get("status_code") or 409), {"ok": False, "conflict": True, "stale_quarantine": True, "quarantine_id": opts.get("quarantine_id"), "error": pg["error"]})
        IngestRepairMerger.syncDoneClaims(paths, opts)
        opts["pre_missing_targets"] = IngestRepairMerger.snapshotMissingTargets(paths, raw_text)
        validator_cls = getattr(opts["bridge_cls"], "CodeValidator", None) or CodeValidator
        active_ver, targets, validator = paths.detect_active_version(), paths.resolve_targets(), validator_cls()
        parser = CaptureParser(paths, validator)
        stager = AtomicFileStager.for_ingest_context(paths, validator, opts["eff_scope"], opts["eff_sess"], opts["origin_tab_id"], opts["origin_chat_scope"], opts.get("sprint_id"), opts.get("batch_id"), True)
        scheduler, indexer = TodoDagScheduler(validator), InterfaceGenerator(paths.projects_root)
        applier = LedgerApplier(paths, stager, AddendumNumberer(), scheduler, validator)
        applier._notify_sprint_state_ledger = cls._make_scoped_ledger_notifier(paths, opts)  # type: ignore[method-assign]
        should_merge = bool(pg["should_merge"])
        q_scope = pg.get("target_scope") if should_merge else opts["eff_scope"]
        if not should_merge and opts.get("merge_quarantine") is True:
            legacy_scope = opts["eff_scope"] if paths.has_active_quarantine(opts["eff_scope"]) else None
            if paths.has_active_quarantine(legacy_scope):
                should_merge, q_scope = True, legacy_scope
        quarantine_mgr = QuarantineManager(paths, validator, applier, scope_id=q_scope)
        if should_merge:
            return cls._handle_ingest_quarantine_overlay(paths, quarantine_mgr, applier, scheduler, indexer, targets, active_ver, raw_text, {}, opts, t_val_0, timings_ms, finish)
        eff_raw_text, parse_res, accepted_new_files = IngestRepairMerger.prepareIngest(paths, validator, parser, raw_text, opts)
        if parse_res["error_summary"] is None:
            su_gate = cls._check_cross_chat_sprint_update_gate(paths, parse_res["blocks"], opts)
            if su_gate is not None:
                timings_ms["validate_ms"] = int(round((time.monotonic() - t_val_0) * 1000.0))
                return finish(su_gate[0], su_gate[1])
        blocks = dict(parse_res["blocks"])
        if parse_res["error_summary"] is not None:
            timings_ms["validate_ms"] = int(round((time.monotonic() - t_val_0) * 1000.0))
            q_code, q_body = cls._save_quarantine_response(paths, quarantine_mgr, eff_raw_text, parse_res, opts, status_code=400, error_text=parse_res["error_summary"])
            return finish(q_code, q_body)
        if cls._is_read_only_ingest_blocks(blocks):
            timings_ms["validate_ms"] = int(round((time.monotonic() - t_val_0) * 1000.0))
            r_list = list(blocks.get("READ") or [])
            return finish(200, {"ok": True, "read_only_noop": True, "read_paths": r_list, "read_requests": r_list, "counts": {"READ": len(r_list)}, "written_files": [], "touched_projects": [], "message": "Standalone [READ] block requires POST /read-files."})
        from .BridgeEmailService import BridgeEmailService
        email_noop = BridgeEmailService.check_ingest_noop(blocks)
        if email_noop is not None:
            timings_ms["validate_ms"] = int(round((time.monotonic() - t_val_0) * 1000.0))
            return finish(email_noop[0], email_noop[1])
        gate_err = cls._resolve_patches_and_oo_debt(paths, eff_raw_text, parse_res, blocks, accepted_new_files, validator, applier, quarantine_mgr, opts, timings_ms)
        if gate_err is not None:
            timings_ms["validate_ms"] = int(round((time.monotonic() - t_val_0) * 1000.0))
            return finish(gate_err[0], gate_err[1])
        return cls._commit_ingested_blocks(paths, eff_raw_text, parse_res, blocks, targets, active_ver, parser, stager, scheduler, applier, quarantine_mgr, indexer, opts, t_val_0, timings_ms, finish)

    @classmethod
    def _commit_ingested_blocks(
        cls, paths: WorkspacePaths, raw_text: str, parse_res: Dict[str, Any], blocks: Dict[str, Any],
        targets: Dict[str, Path], active_ver: int, parser: CaptureParser, stager: AtomicFileStager,
        scheduler: TodoDagScheduler, applier: LedgerApplier, quarantine_mgr: QuarantineManager,
        indexer: InterfaceGenerator, opts: Dict[str, Any], t_val_0: float, timings_ms: Dict[str, int],
        finish: Callable[[int, Dict[str, Any]], Tuple[int, Dict[str, Any]]],
    ) -> Tuple[int, Dict[str, Any]]:
        """Write validated Mode B channels atomically, persist state, and finalize indexes."""
        opts["pre_write_shas"] = cls._snapshot_block_pre_shas(paths, blocks)
        pre_state = IngestReceiptAuditor.snapshotPreState(paths, blocks, targets=targets, raw_text=raw_text)
        timings_ms["validate_ms"], t_wr_0 = int(round((time.monotonic() - t_val_0) * 1000.0)), time.monotonic()
        cls._set_op(opts["bridge_cls"], route="/ingest", phase="writing", session_id=opts["eff_sess"], tab_id=opts["origin_tab_id"])
        state, f_hash = applier.load_state(), applier.sha256_raw(raw_text)
        counts, written_rels, apply_err = applier.apply_blocks(blocks, targets, state, opts["source_label"])
        if apply_err is not None:
            timings_ms["write_ms"] = int(round((time.monotonic() - t_wr_0) * 1000.0))
            if "HTTP 409" in apply_err:
                return finish(409, {"ok": False, "conflict": True, "error": apply_err})
            q_code, q_body = cls._save_quarantine_response(paths, quarantine_mgr, raw_text, parse_res, opts, extra_error=apply_err, status_code=400, error_text=apply_err)
            return finish(q_code, q_body)
        if blocks.get("SPRINT_SEED"):
            l_lock = getattr(opts["bridge_cls"], "_LAUNCH_LOCK", None) or cls._LOCAL_LAUNCH_LOCK
            with l_lock:
                parser.write_pending_sprint_launch("seed", blocks["SPRINT_SEED"][-1], opts["source_label"])
        pending_parts = stager.inspect_pending_parts(blocks.get("FILE_PART") or [], scope_id=opts["eff_scope"])
        state.setdefault("ingested_files", {})[f_hash] = {"source": opts["source_label"], "ingested_at": datetime.datetime.now().isoformat(timespec="seconds")}
        applier.save_state(state)
        timings_ms["write_ms"] = int(round((time.monotonic() - t_wr_0) * 1000.0))
        meta = {
            "attach_directives": blocks.get("ATTACH"), "sprint_manifests": blocks.get("SPRINT"),
            "sprint_seeds": blocks.get("SPRINT_SEED"), "sprint_updates": blocks.get("SPRINT_UPDATE"),
            "read_requests": blocks.get("READ"), "pending_parts": pending_parts,
        }
        payload = cls._finalize_route_apply(paths, targets, active_ver, counts, written_rels, meta, scheduler, applier, indexer, opts, timings_ms, "/ingest")
        IngestRepairMerger.finalizeCommit(paths, written_rels, opts.get("pre_missing_targets") or set(), payload, opts)
        oo_debt = list(opts.get("oo_debt_items") or [])
        payload["oo_debt_items"] = oo_debt
        if oo_debt:
            payload["has_oo_debt"] = True
        t_res = payload.get("test_result")
        if written_rels and opts.get("sprint_id") and isinstance(t_res, dict) and t_res.get("ok"):
            cp = applier.merger.record_checkpoint(str(opts["sprint_id"]), str(opts.get("source_label") or "batch"), written_files=written_rels)
            if cp.get("ok"):
                payload["checkpoint_ref"] = cp["ref"]
        IngestReceiptAuditor.attachReceiptsAndAudit(
            paths, payload, request_id=opts.get("ingest_seq"), pre_state=pre_state,
            counts=counts, written_rels=written_rels, direct_blocks=blocks, raw_text=raw_text,
            promoted_from_quarantine=False, targets=targets,
            sprint_updates=blocks.get("SPRINT_UPDATE"), pending_guard=opts.get("pending_guard"),
        )
        return finish(200, payload)

    @classmethod
    def execute_ingest(
        cls, paths: WorkspacePaths, raw_text: str, source_label: str = "chatx-bridge",
        base_hashes: Optional[Dict[str, str]] = None, force_overwrite: bool = False,
        allow_high_risk: bool = False, authorized_control_plane_files: Optional[Iterable[str]] = None,
        merge_quarantine: Optional[bool] = None, sync_common_targets: Optional[Sequence[str]] = None,
        run_tests: bool = False, stage_drafts: bool = False, verbose: Optional[bool] = None,
        origin_session_id: Optional[str] = None, origin_tab_id: Optional[Any] = None,
        origin_chat_scope: Optional[str] = None, symbol_base_hashes: Optional[Dict[str, str]] = None,
        sprint_id: Optional[str] = None, batch_id: Optional[str] = None,
        auto_format: bool = False, bridge_cls: Any = None, turn_number: Optional[Any] = None,
        quarantine_id: Optional[str] = None,
    ) -> Tuple[int, Dict[str, Any]]:
        """Coordinate per-project WRITE locks, enforce gates, and apply Mode B."""
        from mxy.tasks.BridgeConcurrencyCoordinator import BridgeConcurrencyCoordinator

        is_verbose = bool(getattr(bridge_cls, "verbose", False)) if verbose is None else bool(verbose)
        eff_sess, eff_scope = cls._resolve_session_and_scope(paths, origin_session_id, origin_tab_id, bridge_cls)
        write_scopes = BridgeConcurrencyCoordinator.infer_ingest_write_scopes(paths, raw_text, merge_quarantine=bool(merge_quarantine or quarantine_id), eff_scope=eff_scope)
        opts: Dict[str, Any] = {
            "source_label": source_label, "base_hashes": base_hashes, "symbol_base_hashes": symbol_base_hashes,
            "force_overwrite": force_overwrite, "allow_high_risk": allow_high_risk,
            "authorized_control_plane_files": authorized_control_plane_files,
            "merge_quarantine": merge_quarantine, "quarantine_id": quarantine_id,
            "sync_common_targets": sync_common_targets, "run_tests": run_tests, "stage_drafts": stage_drafts,
            "auto_format": bool(auto_format), "is_verbose": is_verbose, "eff_sess": eff_sess,
            "eff_scope": eff_scope, "origin_tab_id": origin_tab_id, "origin_chat_scope": origin_chat_scope,
            "sprint_id": sprint_id, "batch_id": batch_id,
            "turn_number": cls._parse_turn_number(turn_number, source_label), "bridge_cls": bridge_cls,
        }
        return cls._run_serialized_route("/ingest", paths, write_scopes, opts, lambda t_ms, fin: cls._run_locked_ingest(paths, raw_text, opts, t_ms, fin))

    @classmethod
    def _run_locked_apply_quarantine(
        cls, paths: WorkspacePaths, opts: Dict[str, Any], timings_ms: Dict[str, int],
        finish: Callable[[int, Dict[str, Any]], Tuple[int, Dict[str, Any]]],
    ) -> Tuple[int, Dict[str, Any]]:
        """Validate active quarantine shard, enforce write gates, and promote if clean."""
        t_val_0 = time.monotonic()
        cls._set_op(opts["bridge_cls"], route="/apply-quarantine", phase="validating", session_id=opts["eff_sess"], tab_id=opts["origin_tab_id"], started_at_iso=opts["started_iso"], started_at_epoch=opts["started_ep"], mono_start=opts["t_req_0"])
        paths.ensure_dirs()
        IngestReceiptAuditor.emitStartLog(request_id=opts.get("ingest_seq"), chat_scope=opts.get("origin_chat_scope"), turn=opts.get("turn_number"), merge_quarantine=True, quarantine_id=opts.get("quarantine_id"))
        q_scope = opts["eff_scope"] if paths.has_active_quarantine(opts["eff_scope"]) else None
        if opts.get("quarantine_id"):
            pg = IngestReceiptAuditor.evaluatePendingGuard(paths, merge_quarantine=True, quarantine_id=opts.get("quarantine_id"), scope_id=opts["eff_scope"], chat_scope=opts.get("origin_chat_scope"), session_id=opts["eff_sess"], tab_id=opts["origin_tab_id"])
            if pg["mode"] == "reject_stale":
                timings_ms["validate_ms"] = int(round((time.monotonic() - t_val_0) * 1000.0))
                return finish(int(pg.get("status_code") or 409), {"ok": False, "conflict": True, "stale_quarantine": True, "quarantine_id": opts.get("quarantine_id"), "error": pg["error"]})
            q_scope = pg.get("target_scope") or q_scope
        active_ver, targets, validator = paths.detect_active_version(), paths.resolve_targets(), CodeValidator()
        stager = AtomicFileStager.for_ingest_context(paths, validator, q_scope, opts["eff_sess"], opts["origin_tab_id"], opts["origin_chat_scope"], opts.get("sprint_id"), opts.get("batch_id"), True)
        scheduler, indexer = TodoDagScheduler(validator), InterfaceGenerator(paths.projects_root)
        applier = LedgerApplier(paths, stager, AddendumNumberer(), scheduler, validator)
        applier._notify_sprint_state_ledger = cls._make_scoped_ledger_notifier(paths, opts)  # type: ignore[method-assign]
        quarantine_mgr = QuarantineManager(paths, validator, applier, scope_id=q_scope)
        inspection = quarantine_mgr.inspect_and_validate_quarantine()
        if not inspection["ok"]:
            timings_ms["validate_ms"] = int(round((time.monotonic() - t_val_0) * 1000.0))
            return finish(400, cls._format_quarantine_failure(quarantine_mgr.paths, inspection, include_broken_count=False, quarantine_mgr=quarantine_mgr))
        blocks = inspection["blocks"]
        for gate_out in (
            cls._check_cross_chat_sprint_update_gate(paths, blocks, opts),
            cls.evaluate_ingest_write_gates(paths, blocks, blocks.get("RESOLVED_PATCH_FILES") or [], opts["eff_sess"], opts["base_hashes"], None, opts["force_overwrite"], opts["allow_high_risk"], opts["authorized_control_plane_files"], opts["is_verbose"], bridge_cls=opts["bridge_cls"], sprint_id=opts.get("sprint_id"), chat_scope=opts.get("origin_chat_scope")),
        ):
            if gate_out is not None:
                timings_ms["validate_ms"] = int(round((time.monotonic() - t_val_0) * 1000.0))
                return finish(gate_out[0], gate_out[1])
        pre_missing = {paths.format_rel(tp) for _, tp, *_ in (blocks.get("FILE") or ()) if isinstance(tp, Path) and not tp.is_file()}
        opts["pre_write_shas"] = cls._snapshot_block_pre_shas(paths, blocks)
        pre_state = IngestReceiptAuditor.snapshotPreState(paths, blocks, targets=targets, quarantine_dir=quarantine_mgr.paths.quarantine_dir)
        timings_ms["validate_ms"], t_wr_0 = int(round((time.monotonic() - t_val_0) * 1000.0)), time.monotonic()
        cls._set_op(opts["bridge_cls"], route="/apply-quarantine", phase="writing", session_id=opts["eff_sess"], tab_id=opts["origin_tab_id"])
        ok_q, q_res = quarantine_mgr.apply_quarantine(targets, applier.load_state(), source_label=opts["source_label"])
        timings_ms["write_ms"] = int(round((time.monotonic() - t_wr_0) * 1000.0))
        if not ok_q:
            return finish(400, {"ok": False, "quarantined": True, "errors": q_res.get("errors") or [], "error": q_res.get("error_summary") or "Quarantine promotion failed."})
        payload = cls._finalize_route_apply(paths, targets, active_ver, q_res["counts"], q_res["written_files"], q_res, scheduler, applier, indexer, opts, timings_ms, "/apply-quarantine")
        IngestRepairMerger.finalizeCommit(paths, q_res["written_files"], pre_missing, payload, opts)
        qid_eff = q_res.get("quarantine_id") or inspection.get("quarantine_id")
        payload.update({"promoted_from_quarantine": True, "archived_to": q_res.get("archived_to")})
        IngestReceiptAuditor.attachReceiptsAndAudit(
            paths, payload, request_id=opts.get("ingest_seq"), pre_state=pre_state,
            counts=q_res["counts"], written_rels=q_res["written_files"], promoted_from_quarantine=True,
            quarantine_id=qid_eff, targets=targets, sprint_updates=q_res.get("sprint_updates"),
        )
        return finish(200, payload)

    @classmethod
    def execute_apply_quarantine(
        cls, paths: WorkspacePaths, source_label: str = "gemx-quarantine",
        base_hashes: Optional[Dict[str, str]] = None, force_overwrite: bool = False,
        allow_high_risk: bool = False, authorized_control_plane_files: Optional[Iterable[str]] = None,
        sync_common_targets: Optional[Sequence[str]] = None, run_tests: bool = False,
        stage_drafts: bool = False, verbose: Optional[bool] = None,
        origin_session_id: Optional[str] = None, origin_tab_id: Optional[Any] = None,
        origin_chat_scope: Optional[str] = None, sprint_id: Optional[str] = None,
        batch_id: Optional[str] = None, bridge_cls: Any = None, turn_number: Optional[Any] = None,
        quarantine_id: Optional[str] = None,
    ) -> Tuple[int, Dict[str, Any]]:
        """Coordinate per-project WRITE locks, validate quarantine shard, and promote."""
        from mxy.tasks.BridgeConcurrencyCoordinator import BridgeConcurrencyCoordinator

        is_verbose = bool(getattr(bridge_cls, "verbose", False)) if verbose is None else bool(verbose)
        eff_sess, eff_scope = cls._resolve_session_and_scope(paths, origin_session_id, origin_tab_id, bridge_cls)
        write_scopes = BridgeConcurrencyCoordinator.infer_quarantine_write_scopes(paths, eff_scope=eff_scope)
        opts: Dict[str, Any] = {
            "source_label": source_label, "base_hashes": base_hashes, "force_overwrite": force_overwrite,
            "allow_high_risk": allow_high_risk, "authorized_control_plane_files": authorized_control_plane_files,
            "sync_common_targets": sync_common_targets, "run_tests": run_tests, "stage_drafts": stage_drafts,
            "is_verbose": is_verbose, "eff_sess": eff_sess, "eff_scope": eff_scope, "origin_tab_id": origin_tab_id,
            "origin_chat_scope": origin_chat_scope, "sprint_id": sprint_id, "batch_id": batch_id,
            "quarantine_id": quarantine_id, "turn_number": cls._parse_turn_number(turn_number, source_label), "bridge_cls": bridge_cls,
        }
        return cls._run_serialized_route("/apply-quarantine", paths, write_scopes, opts, lambda t_ms, fin: cls._run_locked_apply_quarantine(paths, opts, t_ms, fin))

    @classmethod
    def execute_open_in_emacs(
        cls, paths: WorkspacePaths, body: Dict[str, Any],
        popen_fn: Optional[Callable[..., Any]] = None, which_fn: Optional[Callable[[str], Optional[str]]] = None,
    ) -> Tuple[int, Dict[str, Any]]:
        """Validate target containment inside PROJECTS_ROOT and spawn non-blocking emacsclient."""
        from mxy.tasks.EmacsClientLauncher import EmacsClientLauncher
        return EmacsClientLauncher.execute_request(paths, body, popen_fn=popen_fn, which_fn=which_fn)

    @classmethod
    def handle_post_route(
        cls, handler: Any, route: str, body: Dict[str, Any], origin: str,
        req_session_id: Any = None, req_tab_id: Any = None, req_chat_scope: Any = None,
    ) -> bool:
        """Dispatch POST /ingest, /apply-quarantine, and /open-in-emacs HTTP routes."""
        import inspect

        if route not in ("/open-in-emacs", "/ingest", "/apply-quarantine"):
            return False
        bridge_cls = type(handler)
        raw_sess = req_session_id if req_session_id is not None else (body.get("session_id") or body.get("sessionId"))
        raw_tab = req_tab_id if req_tab_id is not None else body.get("tab_id", body.get("tabId"))
        raw_scope = req_chat_scope if req_chat_scope is not None else (body.get("chat_scope") or body.get("chatScope"))
        sess_str, scope_str = (str(raw_sess) if raw_sess is not None else None), (str(raw_scope) if raw_scope is not None else None)
        if route == "/open-in-emacs":
            open_body = {**({"session_id": sess_str} if sess_str else {}), **({"tab_id": raw_tab} if raw_tab is not None else {}), **({"chat_scope": scope_str} if scope_str else {}), **body}
            fn_open = getattr(handler, "execute_open_in_emacs", None)
            code, resp = fn_open(handler.paths, open_body) if callable(fn_open) else cls.execute_open_in_emacs(handler.paths, open_body)
            handler._send_json(code, resp, origin)
            return True

        raw_b, raw_auth, raw_sync = body.get("base_hashes"), body.get("authorized_control_plane_files"), body.get("sync_common_targets")
        sid_str = str(body.get("sprint_id") or body.get("sprintId") or "").strip() or None
        bid_str = str(body.get("batch_id") or body.get("batchId") or "").strip() or None
        raw_turn = next((body.get(k) for k in ("turn_number", "turnNumber", "turn") if body.get(k) is not None), None)
        auto_fmt = bool(body.get("auto_format") or body.get("autoFormat", False))
        merge_opt, qid_opt = IngestReceiptAuditor.parseMergeOptions(body)
        kwargs: Dict[str, Any] = {
            "base_hashes": raw_b if isinstance(raw_b, dict) else None, "force_overwrite": bool(body.get("force_overwrite", False)),
            "allow_high_risk": bool(body.get("allow_high_risk", False)), "authorized_control_plane_files": raw_auth if isinstance(raw_auth, list) else None,
            "sync_common_targets": raw_sync if isinstance(raw_sync, list) else None, "run_tests": bool(body.get("run_tests", False)),
            "stage_drafts": bool(body.get("draft", False)), "verbose": bool(getattr(handler, "verbose", False)),
            "origin_session_id": sess_str, "origin_tab_id": raw_tab, "origin_chat_scope": scope_str,
        }
        if route == "/ingest":
            raw_text = str(body.get("raw_text") or "")
            if not raw_text.strip():
                iseq = FileAttributionLedger(handler.paths.with_scope(None)).next_ingest_seq()
                handler._send_json(400, {"ok": False, "ingest_seq": iseq, "error": "Empty raw_text capture payload."}, origin)
                return True
            raw_sb = body.get("symbol_base_hashes")
            kwargs.update({"raw_text": raw_text, "source_label": str(body.get("source_label") or "chatx-bridge").strip()[:80], "merge_quarantine": merge_opt, "symbol_base_hashes": raw_sb if isinstance(raw_sb, dict) else None})
            fn, fallback = getattr(handler, "execute_ingest", None), cls.execute_ingest
        else:
            kwargs["source_label"] = str(body.get("source_label") or "gemx-quarantine").strip()[:80]
            fn, fallback = getattr(handler, "execute_apply_quarantine", None), cls.execute_apply_quarantine

        is_hodo = getattr(fn, "__qualname__", "") in ("HodoBridgeHandler.execute_ingest", "HodoBridgeHandler.execute_apply_quarantine")
        eff_fn = None if is_hodo else fn
        params = inspect.signature(eff_fn).parameters if callable(eff_fn) else None
        for k_opt, v_opt in (("sprint_id", sid_str), ("batch_id", bid_str), ("turn_number", raw_turn), ("quarantine_id", qid_opt)):
            if v_opt is not None and (params is None or k_opt in params):
                kwargs[k_opt] = v_opt
        if route == "/ingest" and auto_fmt and (params is None or "auto_format" in params):
            kwargs["auto_format"] = True
        if callable(eff_fn):
            code, resp = eff_fn(handler.paths, **kwargs)
        else:
            from mxy.tasks.DaemonLogRotator import DaemonLogRotator
            try:
                code, resp = fallback(handler.paths, bridge_cls=bridge_cls, **kwargs)
            finally:
                DaemonLogRotator.recordIngestActivity(bridge_cls)
        handler._send_json(code, resp, origin)
        return True
