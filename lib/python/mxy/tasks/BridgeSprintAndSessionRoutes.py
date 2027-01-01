"""HTTP route collaborator for sprint ledgers, launch claims, reconciliation, and actions."""

import datetime
import json
import math
import re
import threading
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from .AtomicFileStager import AtomicFileStager
from .BridgeRuntimeCoordinator import BridgeRuntimeCoordinator
from .BridgeSessionAndLeaseRoutes import BridgeSessionAndLeaseRoutes
from .BridgeWorkspaceCatalog import BridgeWorkspaceCatalog
from .CaptureParser import CaptureParser
from .CorpusPostBatchHookDispatcher import CorpusPostBatchHookDispatcher
from .InterfaceGenerator import InterfaceGenerator
from .OperatorRunbookStore import OperatorRunbookStore
from .SprintQueueScheduler import SprintQueueScheduler
from .SprintStateLedger import SprintStateLedger
from .WorkspacePaths import WorkspacePaths


class BridgeSprintAndSessionRoutes:
    """Serves /sprint-ledger, /reconcile-sprint, /claim-sprint-launch, /complete-sprint, & leases."""

    _LAUNCH_LOCK = threading.Lock()
    _CORPUS_HOOK_LOCK = threading.Lock()
    _CORPUS_HOOKS: Dict[str, Callable[[WorkspacePaths, Dict[str, Any]], Dict[str, Any]]] = {}

    @classmethod
    def _resolve_launch_lock(cls, bridge_cls: Any = None) -> threading.Lock:
        """Return shared pending-launch lock from bridge_cls when provided."""
        return getattr(bridge_cls, "_LAUNCH_LOCK", None) or cls._LAUNCH_LOCK

    @staticmethod
    def _make_sprint_ledger(paths: WorkspacePaths, bridge_cls: Any = None) -> SprintStateLedger:
        """Instantiate SprintStateLedger via bridge_cls seam or directly."""
        factory = getattr(bridge_cls, "_make_sprint_ledger", None)
        if callable(factory):
            return factory(paths)
        return SprintStateLedger(paths)

    @staticmethod
    def _fence_for_content(text: str, min_ticks: int = 3) -> str:
        """Return a backtick fence strictly longer than any backtick run inside text."""
        longest = 0
        for match in re.finditer(r"`+", text):
            if len(match.group(0)) > longest:
                longest = len(match.group(0))
        return "`" * max(min_ticks, longest + 1)

    @classmethod
    def register_corpus_hook(
        cls, hook_slug: str, callback: Callable[[WorkspacePaths, Dict[str, Any]], Dict[str, Any]]
    ) -> str:
        """Register an in-process POST /corpus-hook plugin callback by validated slug."""
        return CorpusPostBatchHookDispatcher.register_hook(hook_slug, callback)

    @classmethod
    def clear_corpus_hooks(cls) -> None:
        """Clear all registered POST /corpus-hook callbacks for isolated tests."""
        with cls._CORPUS_HOOK_LOCK:
            cls._CORPUS_HOOKS.clear()
        CorpusPostBatchHookDispatcher.clear_hooks()

    @classmethod
    def execute_corpus_hook(
        cls, paths: WorkspacePaths, body: Mapping[str, Any], bridge_cls: Any = None
    ) -> Tuple[int, Dict[str, Any]]:
        """Execute a POST /corpus-hook built-in or plugin via CorpusPostBatchHookDispatcher."""
        eff_bridge = bridge_cls if bridge_cls is not None else cls
        return CorpusPostBatchHookDispatcher.execute_hook(
            paths, body, bridge_cls=eff_bridge
        )

    @classmethod
    def peek_pending_sprint_launch(
        cls, paths: WorkspacePaths, bridge_cls: Any = None
    ) -> Optional[Dict[str, Any]]:
        """Return lightweight metadata for pending_sprint_launch.json without claiming it."""
        with cls._resolve_launch_lock(bridge_cls):
            launch_p = paths.pending_sprint_launch_path
            if not launch_p.is_file():
                return None
            try:
                raw = json.loads(launch_p.read_text(encoding="utf-8"))
            except Exception:
                return None
            if not isinstance(raw, dict) or not raw.get("launch_id"):
                return None
            return {
                "launch_id": str(raw.get("launch_id") or ""),
                "created_at": str(raw.get("created_at") or ""),
                "source_file": str(raw.get("source_file") or ""),
                "kind": str(raw.get("kind") or "seed"),
                "sprint_id": str(raw.get("sprint_id") or ""),
                "title": str(raw.get("title") or ""),
            }

    @classmethod
    def execute_claim_sprint_launch(
        cls,
        paths: WorkspacePaths,
        expected_launch_id: Optional[str] = None,
        verbose: Optional[bool] = None,
        bridge_cls: Any = None,
    ) -> Tuple[int, Dict[str, Any]]:
        """Atomically claim and remove tasks/data/pending_sprint_launch.json."""
        is_verbose = bool(getattr(bridge_cls, "verbose", False)) if verbose is None else bool(verbose)
        empty_res = (200, {"ok": True, "claimed": False, "launch": None})
        with cls._resolve_launch_lock(bridge_cls):
            launch_p = paths.pending_sprint_launch_path
            if not launch_p.is_file():
                return empty_res
            try:
                raw_obj = json.loads(launch_p.read_text(encoding="utf-8"))
            except Exception:
                launch_p.unlink(missing_ok=True)
                return empty_res
            if not isinstance(raw_obj, dict) or not raw_obj.get("payload"):
                launch_p.unlink(missing_ok=True)
                return empty_res
            want_id = str(expected_launch_id or "").strip()
            actual_id = str(raw_obj.get("launch_id") or "").strip()
            if want_id and actual_id and want_id != actual_id:
                return empty_res
            try:
                launch_p.unlink(missing_ok=False)
            except FileNotFoundError:
                return empty_res
            claimed_record = raw_obj

        formal_projects = WorkspacePaths.discover_formal_projects(paths.projects_root)
        if formal_projects:
            try:
                indexer = InterfaceGenerator(paths.projects_root)
                need_iface = any(
                    not (paths.projects_root / p / "docs" / "INTERFACE.md").is_file()
                    for p in formal_projects
                    if (paths.projects_root / p / "lib").is_dir() or (paths.projects_root / p / "bin").is_dir()
                )
                indexer.generate_workspace_interface(formal_projects, refresh_project_interfaces=need_iface)
                BridgeWorkspaceCatalog.stitch_workspace_inventory(paths, indexer=indexer)
            except OSError:
                pass
        if is_verbose:
            print(f"  + [sprint-launch] Claimed '{claimed_record.get('sprint_id')}' ({claimed_record.get('launch_id')})", flush=True)
        return 200, {"ok": True, "claimed": True, "launch": claimed_record}

    @classmethod
    def _maybe_auto_bump_sprint(
        cls,
        paths: WorkspacePaths,
        sprint_id: str,
        bridge_cls: Any = None,
    ) -> Dict[str, Any]:
        """Run Stage-4 per-project SemVer patch auto-bump before git sealing."""
        from .FileAttributionLedger import FileAttributionLedger
        from .ProjectSemverBumper import ProjectSemverBumper

        clean_sid = str(sprint_id or "").strip()
        if not clean_sid:
            return {"ok": True, "skipped": True, "reason": "empty_sprint_id", "bumped": [], "updated_files": []}
        root_paths = paths.with_scope(None)
        try:
            ledger = cls._make_sprint_ledger(
                root_paths, bridge_cls=bridge_cls
            ).load_ledger(clean_sid)
            attr = FileAttributionLedger(root_paths)
            rel_paths = attr.list_sprint_paths(clean_sid)
            return ProjectSemverBumper(root_paths).autoBumpSprintProjects(
                clean_sid, ledger=ledger, attr_ledger=attr, rel_paths=rel_paths
            )
        except Exception as exc:
            return {"ok": False, "skipped": True, "sprint_id": clean_sid, "bumped": [], "updated_files": [], "error": str(exc)}

    @classmethod
    def _maybe_auto_seal_sprint(
        cls,
        paths: WorkspacePaths,
        sprint_id: str,
        auto_seal: Optional[bool] = None,
    ) -> Optional[Dict[str, Any]]:
        """Run optional Stage-4 SprintGitSealer fail-soft when enabled."""
        from .SprintGitSealer import SprintGitSealer
        from .VcsConfigStore import VcsConfigStore

        root_paths = paths.with_scope(None)
        want_seal = (
            bool(auto_seal)
            if auto_seal is not None
            else VcsConfigStore(root_paths).isAutoSealEnabled()
        )
        if not want_seal:
            return None
        try:
            return SprintGitSealer(root_paths).sealSprint(sprint_id)
        except Exception as exc:
            return {"ok": False, "skipped": True, "sprint_id": sprint_id, "error": str(exc)}

    @classmethod
    def execute_complete_sprint(
        cls,
        paths: WorkspacePaths,
        sprint_id: str = "",
        title: str = "",
        manual_actions: Any = None,
        completed_batches: Any = None,
        verbose: Optional[bool] = None,
        bridge_cls: Any = None,
        auto_seal: Optional[bool] = None,
    ) -> Tuple[int, Dict[str, Any]]:
        """Accumulate manual actions, auto-bump SemVer, and optionally seal sprint."""
        is_verbose = bool(getattr(bridge_cls, "verbose", False)) if verbose is None else bool(verbose)
        norm_actions, act_err = CaptureParser._validate_manual_actions(
            manual_actions, "[COMPLETE_SPRINT]", "manual_actions"
        )
        if act_err is not None or norm_actions is None:
            return 400, {"ok": False, "error": act_err or "Invalid manual_actions."}
        raw_sid = str(sprint_id or "").strip()
        clean_sid = raw_sid or "sprint"
        clean_title = str(title or clean_sid).strip() or clean_sid
        batch_ids = [
            b.strip()
            for b in (completed_batches if isinstance(completed_batches, list) else [])
            if isinstance(b, str) and b.strip()
        ]
        runbook = OperatorRunbookStore(paths.with_scope(None))
        entry = runbook.upsert_sprint_actions(
            sprint_id=clean_sid,
            title=clean_title,
            manual_actions=norm_actions,
            completed_batches=batch_ids,
        )
        last_md = OperatorRunbookStore.render_last_sprint_markdown(entry)
        out_path = paths.last_sprint_actions_path
        out_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_p = out_path.with_suffix(".md.tmp")
        tmp_p.write_text(last_md, encoding="utf-8")
        tmp_p.replace(out_path)
        rel_out = paths.format_rel(out_path)
        rel_rb_md = paths.format_rel(runbook.markdown_path)
        rel_rb_json = paths.format_rel(runbook.json_path)
        version_bumps = cls._maybe_auto_bump_sprint(
            paths, raw_sid, bridge_cls=bridge_cls
        )
        vcs_seal = cls._maybe_auto_seal_sprint(paths, clean_sid, auto_seal=auto_seal)
        if is_verbose:
            print(
                f"  + [complete-sprint] Wrote {len(norm_actions)} manual action(s) -> "
                f"{rel_out} & {rel_rb_md}",
                flush=True,
            )
        resp: Dict[str, Any] = {
            "ok": True,
            "sprint_id": clean_sid,
            "title": clean_title,
            "rel_path": rel_out,
            "runbook_md_path": rel_rb_md,
            "runbook_json_path": rel_rb_json,
            "action_count": len(norm_actions),
            "manual_actions": norm_actions,
            "version_bumps": version_bumps,
        }
        if vcs_seal is not None:
            resp["vcs_seal"] = vcs_seal
        return 200, resp

    @staticmethod
    def _register_sprint_ledger_op(
        mgr: SprintStateLedger, sprint_id: Optional[str], body: Dict[str, Any]
    ) -> Tuple[int, Dict[str, Any]]:
        """Validate and register or upsert a SprintStateLedger manifest."""
        manifest = body.get("manifest")
        if not isinstance(manifest, dict):
            return 400, {"ok": False, "error": "'manifest' must be a JSON object."}
        if not mgr.sanitize_sprint_id(manifest.get("sprint_id") or sprint_id):
            return 400, {"ok": False, "error": "Missing or invalid sprint_id in manifest."}
        eff_manifest = dict(manifest)
        if sprint_id and not eff_manifest.get("sprint_id"):
            eff_manifest["sprint_id"] = sprint_id
        raw_turn = body.get("manifest_turn_number")
        turn_num = (
            int(raw_turn) if isinstance(raw_turn, int) and not isinstance(raw_turn, bool) else None
        )
        ledger = mgr.register_or_update_sprint(
            eff_manifest, session_id=body.get("session_id"), tab_id=body.get("tab_id"),
            chat_scope=body.get("chat_scope"), manifest_turn_number=turn_num,
            status=str(body.get("status") or "RUNNING")
        )
        return 200, {"ok": True, "has_ledger": True, "ledger": ledger}

    @staticmethod
    def _mutate_existing_sprint_ledger(
        mgr: SprintStateLedger, op: str, target_ledger: Dict[str, Any], body: Dict[str, Any]
    ) -> Tuple[int, Dict[str, Any]]:
        """Execute baseline, update, batch-override, test-result, or complete mutations."""
        sid = target_ledger["sprint_id"]
        req_scope = str(body.get("chat_scope") or body.get("chatScope") or "").strip()
        led_scope = str(target_ledger.get("chat_scope") or "").strip()
        if req_scope and not mgr._scopes_compatible(
            led_scope, req_scope, allow_root_upgrade=bool(str(body.get("sprint_id") or body.get("sprintId") or "").strip())
        ):
            return 409, {"ok": False, "error": f"Cross-chat sprint ledger mutation refused ({req_scope} != {led_scope})."}
        if op == "capture_baseline":
            raw_b_idx = body.get("batch_index")
            b_idx = int(raw_b_idx) if isinstance(raw_b_idx, int) and not isinstance(raw_b_idx, bool) else None
            updated = mgr.capture_batch_baseline(sid, batch_index=b_idx, force_reset=bool(body.get("force_reset", True)))
            return 200, {"ok": True, "has_ledger": updated is not None, "ledger": updated}
        if op == "apply_update":
            upd = body.get("update")
            if not isinstance(upd, dict):
                return 400, {"ok": False, "error": "'update' must be a JSON object."}
            u_sid = str(upd.get("sprint_id") or upd.get("sprintId") or "").strip()
            if u_sid and mgr.sanitize_sprint_id(u_sid) != sid:
                return 409, {"ok": False, "conflict": True, "error": f"Mismatched sprint_id in update ({u_sid!r} != {sid!r})."}
            updated = mgr.apply_sprint_update(sid, upd, chat_scope=req_scope or None)
            if updated is None:
                return 409, {"ok": False, "error": "Sprint update refused due to missing or mismatched ledger."}
            return 200, {"ok": True, "has_ledger": True, "ledger": updated}
        if op in ("start_here", "mark_done", "skip_batch"):
            selector = body.get("batch_id") if body.get("batch_id") is not None else body.get("batch_index")
            updated, m_err = mgr.mutate_batch(
                sid, action=op, batch_selector=selector, session_id=body.get("session_id"),
                tab_id=body.get("tab_id"), chat_scope=req_scope or None,
            )
            if m_err is not None or updated is None:
                return 400, {"ok": False, "error": m_err or "Batch mutation failed."}
            return 200, {"ok": True, "has_ledger": True, "ledger": updated}
        if op == "record_test_result":
            updated = mgr.record_batch_test_result(sid, passed=bool(body.get("passed", False)), batch_selector=body.get("batch_id"))
            return 200, {"ok": True, "has_ledger": updated is not None, "ledger": updated}
        updated = mgr.mark_completed(sid)
        return 200, {"ok": True, "has_ledger": updated is not None, "ledger": updated}

    @staticmethod
    def _execute_vcs_ledger_op(
        paths: WorkspacePaths,
        op: str,
        sprint_id: Optional[str],
        body: Dict[str, Any],
    ) -> Tuple[int, Dict[str, Any]]:
        """Dispatch git_status and git_seal /sprint-ledger operations."""
        from .SprintGitSealer import SprintGitSealer

        sealer = SprintGitSealer(paths.with_scope(None))
        if op == "git_status":
            st = sealer.getStatus(sprint_id=sprint_id)
            return 200, {**st, "vcs_status": st, "vcs_seal": st.get("seal")}
        if not sprint_id:
            return 400, {"ok": False, "error": "sprint_id is required for git_seal."}
        raw_ff = body.get("ff_main") if "ff_main" in body else body.get("ffMain")
        res = sealer.sealSprint(
            sprint_id,
            dry_run=bool(body.get("dry_run") or body.get("dryRun")),
            ff_main=raw_ff if isinstance(raw_ff, bool) else None,
            provider=body.get("provider"),
            remote=body.get("remote"),
            extra_paths=body.get("extra_paths") or body.get("extraPaths") or (),
        )
        code = 200 if res.get("ok") else (422 if res.get("opsec_ok") is False else 400)
        return code, {**res, "vcs_seal": res if res.get("ok") else None}

    @classmethod
    def execute_sprint_ledger_request(
        cls, paths: WorkspacePaths, body: Dict[str, Any], bridge_cls: Any = None
    ) -> Tuple[int, Dict[str, Any]]:
        """Execute headless SprintStateLedger queries and mutations for GemX and OpenClaw."""
        mgr = cls._make_sprint_ledger(paths, bridge_cls=bridge_cls)
        op = str(body.get("op") or "get").strip().lower()
        if op in SprintQueueScheduler.QUEUE_LEDGER_OPS:
            sched = SprintQueueScheduler(paths.with_scope(None), ledger_store=mgr)
            return sched.executeLedgerOp(op, body, bridge_cls=bridge_cls)
        sprint_id = str(body.get("sprint_id") or body.get("sprintId") or "").strip() or None
        if op in ("git_seal", "git_status"):
            return cls._execute_vcs_ledger_op(paths, op, sprint_id, body)
        session_id = body.get("session_id") or body.get("sessionId")
        tab_id = body.get("tab_id") if body.get("tab_id") is not None else body.get("tabId")
        chat_scope = str(body.get("chat_scope") or body.get("chatScope") or "").strip() or None

        if op == "get":
            ledger = mgr.resolve_active_ledger(
                sprint_id=sprint_id, session_id=session_id, tab_id=tab_id, chat_scope=chat_scope
            )
            return 200, {
                "ok": True, "has_ledger": ledger is not None,
                "ledger": ledger, "active_index": mgr.load_active_index(),
            }
        if op in ("register", "upsert"):
            return cls._register_sprint_ledger_op(mgr, sprint_id, body)
        valid_mutations = (
            "capture_baseline", "apply_update", "start_here", "mark_done",
            "skip_batch", "record_test_result", "complete",
        )
        if op not in valid_mutations:
            return 400, {"ok": False, "error": f"Unsupported /sprint-ledger op: {op!r}"}
        if op == "apply_update" and sprint_id and isinstance(body.get("update"), dict):
            u_sid = str(body["update"].get("sprint_id") or body["update"].get("sprintId") or "").strip()
            if u_sid and mgr.sanitize_sprint_id(u_sid) != mgr.sanitize_sprint_id(sprint_id):
                return 409, {"ok": False, "conflict": True, "error": f"Mismatched sprint_id in update ({u_sid!r} != {sprint_id!r})."}

        target_ledger = mgr.resolve_active_ledger(
            sprint_id=sprint_id, session_id=session_id, tab_id=tab_id, chat_scope=chat_scope
        )
        if target_ledger is None:
            safe_sid = mgr.sanitize_sprint_id(sprint_id) if sprint_id else None
            if safe_sid and mgr.load_ledger(safe_sid) is not None:
                return 409, {"ok": False, "conflict": True, "error": f"Cross-chat or terminal sprint ledger mutation refused for {sprint_id!r}."}
            return 404, {"ok": False, "error": "Active sprint ledger not found for requested sprint_id or chat_scope."}
        return cls._mutate_existing_sprint_ledger(mgr, op, target_ledger, body)

    @staticmethod
    def _parse_reconcile_inputs(
        paths: WorkspacePaths, started_at_epoch: Any, expected_files: Any
    ) -> Tuple[float, List[Tuple[str, Path]], Optional[Tuple[int, Dict[str, Any]]]]:
        """Validate started_at_epoch and expected_files list for /reconcile-sprint."""
        norm_epoch = 0.0
        if started_at_epoch is not None and started_at_epoch != "":
            if isinstance(started_at_epoch, bool):
                return 0.0, [], (400, {"ok": False, "error": "'started_at_epoch' must be a number."})
            try:
                parsed_epoch = float(started_at_epoch)
            except (TypeError, ValueError):
                return 0.0, [], (400, {"ok": False, "error": f"Invalid started_at_epoch: {started_at_epoch!r}"})
            if not math.isfinite(parsed_epoch) or parsed_epoch < 0.0:
                return 0.0, [], (400, {"ok": False, "error": f"Invalid started_at_epoch: {started_at_epoch!r}"})
            norm_epoch = parsed_epoch / 1000.0 if parsed_epoch > 1e11 else parsed_epoch
        resolved_expected, seen_rels = [], set()
        if expected_files is not None:
            if not isinstance(expected_files, list):
                return 0.0, [], (400, {"ok": False, "error": "'expected_files' must be a list of workspace-relative paths."})
            for idx, item in enumerate(expected_files, 1):
                if not isinstance(item, str) or not item.strip():
                    return 0.0, [], (400, {"ok": False, "error": f"expected_files[{idx}] must be a non-empty string."})
                target_p, p_err = paths.resolve_safe_file_target(item.strip())
                if p_err is not None or target_p is None:
                    return 0.0, [], (400, {"ok": False, "error": p_err or f"Unsafe path: {item!r}"})
                norm_rel = paths.format_rel(target_p)
                if norm_rel not in seen_rels:
                    seen_rels.add(norm_rel)
                    resolved_expected.append((norm_rel, target_p))
        return norm_epoch, resolved_expected, None

    @staticmethod
    def _evaluate_reconciled_files(
        resolved_expected: Sequence[Tuple[str, Path]],
        pending_by_rel: Dict[str, Dict[str, Any]],
        receipt_by_rel: Dict[str, Dict[str, Any]],
        has_ledger: bool,
        ledger_verified_set: set,
        norm_epoch: float,
    ) -> Tuple[List[str], List[str], Dict[str, str], List[Dict[str, Any]]]:
        """Compute verified_files, missing_files, updated_sha12, and file_states."""
        verified_files, missing_files, updated_sha12, file_states = [], [], {}, []
        for norm_rel, target_p in resolved_expected:
            has_pending, exists = norm_rel in pending_by_rel, target_p.is_file()
            mtime_val, sha12_val, st_mtime = None, None, 0.0
            if exists:
                try:
                    st_mtime = target_p.stat().st_mtime
                    mtime_val = round(st_mtime, 3)
                    raw_disk = target_p.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
                    sha12_val = BridgeWorkspaceCatalog.compute_sha12_text(raw_disk)
                except OSError:
                    exists = False
            rec_entry = receipt_by_rel.get(norm_rel)
            receipt_matched = bool(exists and sha12_val and rec_entry is not None and str(rec_entry.get("sha256_12") or "").lower() == sha12_val)
            if has_ledger:
                mtime_fresh = bool(norm_epoch > 0.0 and exists and (st_mtime + 0.05) >= norm_epoch)
                is_verified = bool(exists and not has_pending and (norm_rel in ledger_verified_set or receipt_matched or mtime_fresh))
            else:
                mtime_fresh = bool(exists and mtime_val is not None and (norm_epoch <= 0.0 or (st_mtime + 0.05) >= norm_epoch))
                is_verified = bool(exists and not has_pending and (mtime_fresh or receipt_matched))
            if is_verified:
                verified_files.append(norm_rel)
                if sha12_val:
                    updated_sha12[norm_rel] = sha12_val
            else:
                missing_files.append(norm_rel)
            file_states.append(
                {
                    "rel_path": norm_rel, "exists": exists, "verified": is_verified,
                    "has_pending_parts": has_pending, "mtime": mtime_val,
                    "sha256_12": sha12_val, "receipt_matched": receipt_matched,
                }
            )
        return verified_files, missing_files, updated_sha12, file_states

    @staticmethod
    def _build_reconcile_response(
        paths: WorkspacePaths, clean_sid: str, norm_epoch: float, has_expected: bool,
        has_ledger: bool, ledger_rec: Dict[str, Any], verified_files: List[str],
        missing_files: List[str], updated_sha12: Dict[str, str], file_states: List[Dict[str, Any]],
        pending_parts: List[Dict[str, Any]], receipts: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """Assemble JSON response dictionary for POST /reconcile-sprint."""
        out: Dict[str, Any] = {
            "ok": True, "has_ledger": has_ledger,
            "sprint_id": str(ledger_rec.get("sprint_id") or clean_sid),
            "started_at_epoch": round(norm_epoch, 3),
            "verified_files": verified_files, "missing_files": missing_files,
            "all_expected_verified": (
                (len(missing_files) == 0) if has_expected
                else bool(has_ledger and ledger_rec.get("all_expected_verified"))
            ),
            "updated_sha12": updated_sha12, "file_states": file_states,
            "pending_parts": pending_parts, "has_incomplete_parts": len(pending_parts) > 0,
            "assembled_part_receipts": receipts, "has_quarantine": paths.quarantine_dir.is_dir(),
            "skip_reprompt_run_tests": bool(
                has_ledger and ledger_rec.get("skip_reprompt_run_tests") and len(pending_parts) == 0
            ),
            "fast_forwarded_batches": list(ledger_rec.get("fast_forwarded_batches") or []),
        }
        if has_ledger:
            led_obj = ledger_rec.get("ledger") if isinstance(ledger_rec.get("ledger"), dict) else {}
            out["status"] = ledger_rec.get("status")
            out["session_id"] = ledger_rec.get("session_id")
            out["tab_id"] = led_obj.get("tab_id")
            out["chat_scope"] = led_obj.get("chat_scope")
            out["current_batch_index"] = ledger_rec.get("current_batch_index")
            out["current_batch_id"] = ledger_rec.get("current_batch_id")
            out["all_batches_complete"] = bool(ledger_rec.get("all_batches_complete"))
            out["unchanged_existing_files"] = list(ledger_rec.get("unchanged_existing_files") or [])
            out["ledger"] = ledger_rec.get("ledger")
        return out

    @classmethod
    def execute_reconcile_sprint(
        cls,
        paths: WorkspacePaths,
        sprint_id: Any = "",
        started_at_epoch: Any = 0.0,
        expected_files: Any = None,
        verbose: Optional[bool] = None,
        session_id: Optional[str] = None,
        tab_id: Optional[Any] = None,
        chat_scope: Optional[str] = None,
        bridge_cls: Any = None,
    ) -> Tuple[int, Dict[str, Any]]:
        """Reconcile sprint expected_files, PART=k/N staging, and ledger hashes."""
        is_verbose = bool(getattr(bridge_cls, "verbose", False)) if verbose is None else bool(verbose)
        clean_sid = str(sprint_id or "").strip()
        norm_epoch, resolved_expected, inp_err = cls._parse_reconcile_inputs(paths, started_at_epoch, expected_files)
        if inp_err is not None:
            return inp_err
        seen_rels = {r for r, _ in resolved_expected}
        ledger_rec = cls._make_sprint_ledger(paths, bridge_cls=bridge_cls).reconcile(
            sprint_id=clean_sid or None, session_id=session_id, tab_id=tab_id, chat_scope=chat_scope,
            started_at_epoch=norm_epoch, expected_files=[r for r, _ in resolved_expected] if expected_files is not None else None,
        )
        has_ledger = bool(ledger_rec.get("has_ledger"))
        if expected_files is None and has_ledger:
            for f_row in ledger_rec.get("files") or []:
                r_str = str(f_row.get("rel_path") or "").strip()
                if r_str and r_str not in seen_rels:
                    tp, p_err = paths.resolve_safe_file_target(r_str)
                    if p_err is None and tp is not None:
                        seen_rels.add(r_str)
                        resolved_expected.append((r_str, tp))
        stager = AtomicFileStager(paths)
        all_pending = stager.inspect_pending_parts(None)
        pending_parts = [p for p in all_pending if str(p.get("rel_path") or "").strip() in seen_rels] if seen_rels else all_pending
        receipts = stager.load_assembled_receipts()
        pending_by_rel = {str(p.get("rel_path") or "").strip(): p for p in pending_parts if p.get("rel_path")}
        receipt_by_rel = {str(r.get("rel_path") or "").strip(): r for r in receipts if r.get("rel_path")}
        ledger_verified_set = set(ledger_rec.get("verified_files") or []) if has_ledger else set()
        verified_files, missing_files, updated_sha12, file_states = cls._evaluate_reconciled_files(
            resolved_expected, pending_by_rel, receipt_by_rel, has_ledger, ledger_verified_set, norm_epoch
        )
        if is_verbose:
            print(f"  > [reconcile-sprint] sprint={clean_sid or ledger_rec.get('sprint_id') or '-'} verified={len(verified_files)}/{len(resolved_expected)} pending_parts={len(pending_parts)}", flush=True)
        out = cls._build_reconcile_response(
            paths, clean_sid, norm_epoch, bool(resolved_expected), has_ledger,
            ledger_rec, verified_files, missing_files, updated_sha12, file_states, pending_parts, receipts,
        )
        return 200, out

    @classmethod
    def execute_session_sync_request(
        cls, paths: WorkspacePaths, body: Dict[str, Any], bridge_cls: Any = None
    ) -> Tuple[int, Dict[str, Any]]:
        """Delegate /session-sync execution to BridgeSessionAndLeaseRoutes."""
        return BridgeSessionAndLeaseRoutes.execute_session_sync_request(
            paths, body, bridge_cls=bridge_cls
        )

    @classmethod
    def execute_release_leases_request(
        cls, paths: WorkspacePaths, body: Dict[str, Any], bridge_cls: Any = None
    ) -> Tuple[int, Dict[str, Any]]:
        """Delegate /release-leases execution to BridgeSessionAndLeaseRoutes."""
        return BridgeSessionAndLeaseRoutes.execute_release_leases_request(
            paths, body, bridge_cls=bridge_cls
        )

    @classmethod
    def _handle_complete_sprint_route(
        cls, handler: Any, body: Dict[str, Any], origin: str, req_session_id: Any, req_tab_id: Any
    ) -> None:
        """Execute POST /complete-sprint, mark COMPLETED, finish, & release leases."""
        from .SprintCompletionFinisher import SprintCompletionFinisher

        bridge_cls, is_verb = type(handler), bool(getattr(handler, "verbose", False))
        sid_done = str(body.get("sprint_id") or "")
        fn = getattr(handler, "execute_complete_sprint", None)
        kw: Dict[str, Any] = dict(sprint_id=sid_done, title=str(body.get("title") or ""), manual_actions=body.get("manual_actions"), completed_batches=body.get("completed_batches"), verbose=is_verb)
        use_custom = callable(fn) and getattr(fn, "__qualname__", "") != "HodoBridgeHandler.execute_complete_sprint"
        code, resp = fn(handler.paths, **kw) if use_custom else cls.execute_complete_sprint(handler.paths, bridge_cls=bridge_cls, auto_seal=False, **kw)
        if code == 200 and sid_done:
            cls._make_sprint_ledger(handler.paths, bridge_cls=bridge_cls).mark_completed(sid_done)
            fin = SprintCompletionFinisher(handler.paths.with_scope(None)).finishSprint(
                sid_done, title=str(resp.get("title") or ""), manual_actions=resp.get("manual_actions"),
                completed_batches=body.get("completed_batches"), version_bumps=resp.get("version_bumps"),
                auto_seal=(bool(body.get("auto_seal")) if "auto_seal" in body else None),
                auto_push=(bool(body.get("auto_push")) if "auto_push" in body else None),
            )
            resp["bak_cleanup"], resp["work_reconcile"], resp["vcs_seal"] = fin["bak_cleanup"], fin["work_reconcile"], fin["vcs_seal"]
            if fin.get("appended_actions"):
                resp["manual_actions"], resp["action_count"] = fin["manual_actions"], len(fin["manual_actions"])
        if req_session_id is not None or req_tab_id is not None:
            sess_str = str(req_session_id) if req_session_id is not None else None
            BridgeSessionAndLeaseRoutes.get_lease_registry(handler.paths, bridge_cls=bridge_cls).release_session(sess_str, tab_id=req_tab_id, reason="sprint_completed")
        handler._send_json(code, resp, origin)

    @classmethod
    def handle_post_route(
        cls, handler: Any, route: str, body: Dict[str, Any], origin: str,
        req_session_id: Any = None, req_tab_id: Any = None, req_chat_scope: Any = None,
    ) -> bool:
        """Dispatch POST sprint-ledger, reconcile, launch-claim, complete, corpus-hook, & leases."""
        if BridgeSessionAndLeaseRoutes.handle_post_route(handler, route, body, origin):
            return True
        bridge_cls, is_verb = type(handler), bool(getattr(handler, "verbose", False))
        if route == "/quota-status":
            code, resp = BridgeRuntimeCoordinator.update_quota_status(body, bridge_cls=bridge_cls)
            handler._send_json(code, resp, origin)
            return True
        raw_sess = req_session_id if req_session_id is not None else (body.get("session_id") or body.get("sessionId"))
        raw_tab = req_tab_id if req_tab_id is not None else body.get("tab_id", body.get("tabId"))
        raw_scope = req_chat_scope if req_chat_scope is not None else (body.get("chat_scope") or body.get("chatScope"))
        sess_str = str(raw_sess) if raw_sess is not None else None
        scope_str = str(raw_scope) if raw_scope is not None else None
        if route in ("/sprint-ledger", "/corpus-hook"):
            eff_body = dict(body)
            if sess_str and not eff_body.get("session_id"):
                eff_body["session_id"] = sess_str
            if raw_tab is not None and eff_body.get("tab_id") is None:
                eff_body["tab_id"] = raw_tab
            if scope_str and not eff_body.get("chat_scope"):
                eff_body["chat_scope"] = scope_str
            attr = "execute_sprint_ledger_request" if route == "/sprint-ledger" else "execute_corpus_hook"
            fn = getattr(handler, attr, None)
            default_fn = cls.execute_sprint_ledger_request if route == "/sprint-ledger" else cls.execute_corpus_hook
            code, resp = fn(handler.paths, eff_body) if callable(fn) else default_fn(handler.paths, eff_body, bridge_cls=bridge_cls)
            handler._send_json(code, resp, origin)
            return True
        if route == "/reconcile-sprint":
            sid_val, ep_val = body.get("sprint_id") or body.get("sprintId") or "", body.get("started_at_epoch", 0.0)
            fn = getattr(handler, "execute_reconcile_sprint", None)
            kw = dict(sprint_id=sid_val, started_at_epoch=ep_val, expected_files=body.get("expected_files"), verbose=is_verb, session_id=sess_str, tab_id=raw_tab, chat_scope=scope_str)
            code, resp = fn(handler.paths, **kw) if callable(fn) else cls.execute_reconcile_sprint(handler.paths, bridge_cls=bridge_cls, **kw)
            handler._send_json(code, resp, origin)
            return True
        if route == "/claim-sprint-launch":
            raw_lid = body.get("launch_id")
            lid_str = str(raw_lid) if raw_lid is not None else None
            fn = getattr(handler, "execute_claim_sprint_launch", None)
            code, resp = fn(handler.paths, expected_launch_id=lid_str, verbose=is_verb) if callable(fn) else cls.execute_claim_sprint_launch(handler.paths, expected_launch_id=lid_str, verbose=is_verb, bridge_cls=bridge_cls)
            handler._send_json(code, resp, origin)
            return True
        if route == "/complete-sprint":
            cls._handle_complete_sprint_route(handler, body, origin, raw_sess, raw_tab)
            return True
        return False
