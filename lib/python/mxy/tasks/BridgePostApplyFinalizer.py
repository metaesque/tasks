"""Post-apply vendor sync, broker commit, dashboard, test, and index finalizer."""

import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

_COMMON_LIB_PYTHON = Path(__file__).resolve().parents[5] / "core" / "lib" / "python"
if _COMMON_LIB_PYTHON.is_dir() and str(_COMMON_LIB_PYTHON) not in sys.path:
    sys.path.insert(0, str(_COMMON_LIB_PYTHON))

"""Post-apply vendor sync, broker commit, dashboard, test, and index finalizer."""
from .BridgeDiagnosticsAndProbeRoutes import BridgeDiagnosticsAndProbeRoutes
from .BridgeSessionAndLeaseRoutes import BridgeSessionAndLeaseRoutes
from .BridgeVendorAndIndexSyncer import BridgeVendorAndIndexSyncer
from .BridgeWorkspaceCatalog import BridgeWorkspaceCatalog
from .FileAttributionLedger import FileAttributionLedger
from .InterfaceGenerator import InterfaceGenerator
from .LedgerApplier import LedgerApplier
from .TodoDagScheduler import TodoDagScheduler
from .TodoDashboardRenderer import TodoDashboardRenderer
from .TodoIcsWriter import TodoIcsWriter
from .WorkspacePaths import WorkspacePaths


class BridgePostApplyFinalizer:
    """Finalizes committed Mode B writes across vendor copies, brokers, tests, and indexes."""

    @staticmethod
    def _collect_projects_to_sync(
        paths: WorkspacePaths, src_dir: Path, cfg: Dict[str, Any], written_rels: Sequence[str],
        sync_common_targets: Optional[Sequence[str]]
    ) -> List[str]:
        """Select downstream projects needing @mxy/core JS vendor sync."""
        return BridgeVendorAndIndexSyncer.collectProjectsToSync(
            paths, src_dir, cfg, written_rels, sync_common_targets
        )

    @classmethod
    def auto_sync_common_vendors(
        cls, paths: WorkspacePaths, written_rels: Sequence[str],
        sync_common_targets: Optional[Sequence[str]] = None, bridge_cls: Any = None
    ) -> List[str]:
        """Sync @mxy/core JS vendor copies and stamp sync_vendor attributions."""
        return BridgeVendorAndIndexSyncer.autoSyncCommonVendors(
            paths, written_rels, sync_common_targets=sync_common_targets, bridge_cls=bridge_cls
        )

    @classmethod
    def auto_sync_prompt_catalogs(
        cls, paths: WorkspacePaths, written_rels: Sequence[str]
    ) -> List[str]:
        """Compile MV3 prompts_catalog.json files when config/prompts/ changes."""
        return BridgeVendorAndIndexSyncer.autoSyncPromptCatalogs(paths, written_rels)

    @classmethod
    def should_defer_workspace_interface(
        cls, paths: WorkspacePaths, origin_session_id: Optional[str] = None,
        origin_tab_id: Optional[Any] = None, origin_chat_scope: Optional[str] = None,
        sprint_id: Optional[str] = None, batch_id: Optional[str] = None,
        pending_parts: Optional[Sequence[Dict[str, Any]]] = None
    ) -> bool:
        """Return True during intermediate active-sprint batches; False at Stage-4 or non-sprint."""
        return BridgeVendorAndIndexSyncer.shouldDeferWorkspaceInterface(
            paths, origin_session_id=origin_session_id, origin_tab_id=origin_tab_id,
            origin_chat_scope=origin_chat_scope, sprint_id=sprint_id,
            batch_id=batch_id, pending_parts=pending_parts,
        )

    @classmethod
    def refresh_indexes_after_write(
        cls, paths: WorkspacePaths, indexer: InterfaceGenerator, active_ver: int,
        touched_projects: Sequence[str], eff_written: List[str], route_label: str,
        origin_session_id: Optional[str], origin_tab_id: Optional[Any],
        bridge_cls: Any = None, origin_chat_scope: Optional[str] = None,
        sprint_id: Optional[str] = None, batch_id: Optional[str] = None,
        defer_workspace_interface: Optional[bool] = None,
    ) -> Tuple[int, int]:
        """Refresh project and workspace interface, CLI, and inventory docs."""
        return BridgeVendorAndIndexSyncer.refreshIndexesAfterWrite(
            paths, indexer, active_ver, touched_projects, eff_written, route_label,
            origin_session_id, origin_tab_id, bridge_cls=bridge_cls,
            origin_chat_scope=origin_chat_scope, sprint_id=sprint_id,
            batch_id=batch_id, defer_workspace_interface=defer_workspace_interface,
        )

    @classmethod
    def _update_todos_and_rfq_drafts(
        cls,
        paths: WorkspacePaths,
        targets: Dict[str, Path],
        eff_counts: Dict[str, int],
        eff_written: Sequence[str],
        scheduler: TodoDagScheduler,
        applier: LedgerApplier,
        stage_drafts: bool,
    ) -> Tuple[int, Optional[int]]:
        """Rebuild TODO dashboard and ICS feed when needed and optionally stage RFQ drafts."""
        cache = getattr(cls, "_todo_open_tasks_cache", None)
        if not isinstance(cache, dict):
            cache = {}
            setattr(cls, "_todo_open_tasks_cache", cache)

        todo_path = targets["TODO"]
        dash_path = paths.domain_todo_dir / f"{paths.domain_project}_todo_dashboard.html"
        ics_path = paths.domain_todo_dir / f"{paths.domain_project}_todos.ics"
        todo_rel = paths.format_rel(todo_path)
        todo_st = todo_path.stat() if todo_path.is_file() else None
        cache_key = (
            (str(todo_path.resolve()), todo_st.st_mtime_ns, todo_st.st_size)
            if todo_st is not None
            else None
        )
        artifacts_fresh = (
            dash_path.is_file()
            and ics_path.is_file()
            and (
                todo_st is None
                or (
                    dash_path.stat().st_mtime_ns >= todo_st.st_mtime_ns
                    and ics_path.stat().st_mtime_ns >= todo_st.st_mtime_ns
                )
            )
        )
        needs_rebuild = (
            eff_counts.get("TODO", 0) > 0
            or todo_rel in eff_written
            or not artifacts_fresh
        )
        if not needs_rebuild and cache_key is not None and cache_key in cache:
            open_tasks = cache[cache_key]
        else:
            tasks = scheduler.parse_todos_file(todo_path)
            if needs_rebuild:
                scheduler.compute_schedule(tasks)
                TodoDashboardRenderer().write_html_dashboard(tasks, dash_path, todo_path)
                TodoIcsWriter().write_ics_calendar(tasks, ics_path)
            open_tasks = sum(1 for task in tasks if not task.done)
            post_st = todo_path.stat() if todo_path.is_file() else None
            if post_st is not None:
                if len(cache) >= 64:
                    cache.pop(next(iter(cache)), None)
                cache[(str(todo_path.resolve()), post_st.st_mtime_ns, post_st.st_size)] = open_tasks

        draft_rc: Optional[int] = None
        file_draft_rels = [r for r in eff_written if r.endswith("/data/mail/draft_output.json")]
        if stage_drafts and (eff_counts.get("JSON", 0) > 0 or file_draft_rels):
            eff_json = (
                (paths.projects_root / file_draft_rels[-1]).resolve()
                if file_draft_rels
                else targets["JSON"]
            )
            draft_rc = applier.run_rfq_draft_command(eff_json, overwrite_drafts=False)

        return open_tasks, draft_rc

    @classmethod
    def _maybe_run_post_apply_tests(
        cls, paths: WorkspacePaths, touched_projects: Sequence[str],
        eff_written: Sequence[str], eff_pending_parts: Sequence[Dict[str, Any]],
        run_tests: bool, is_verbose: bool, route_label: str,
        origin_session_id: Optional[str], origin_tab_id: Optional[Any],
        origin_chat_scope: Optional[str], bridge_cls: Any = None,
    ) -> Optional[Dict[str, Any]]:
        """Run jailed unit tests for touched projects when run_tests=True and zero parts pend."""
        if not run_tests or eff_pending_parts:
            return None
        test_targets = list(touched_projects)
        if not test_targets and eff_written:
            test_targets = ["tasks"]
        if not test_targets:
            return None

        set_op = getattr(bridge_cls, "_set_active_operation", None)
        if callable(set_op):
            set_op(
                route=route_label, phase="testing",
                session_id=origin_session_id, tab_id=origin_tab_id,
            )
        changed_list = list(eff_written)
        run_fn = getattr(bridge_cls, "run_tests_for_projects", None)
        if callable(run_fn):
            import inspect

            extra_kw: Dict[str, Any] = {}
            try:
                params = inspect.signature(run_fn).parameters.values()
                if any(
                    p.name == "changed_files" or p.kind == inspect.Parameter.VAR_KEYWORD
                    for p in params
                ):
                    extra_kw["changed_files"] = changed_list
            except (TypeError, ValueError):
                extra_kw["changed_files"] = changed_list
            return run_fn(
                paths, test_targets, verbose=is_verbose,
                origin_session_id=origin_session_id, origin_tab_id=origin_tab_id,
                origin_chat_scope=origin_chat_scope, **extra_kw,
            )
        return BridgeDiagnosticsAndProbeRoutes.run_tests_for_projects(
            paths, test_targets, verbose=is_verbose, changed_files=changed_list,
            origin_session_id=origin_session_id, origin_tab_id=origin_tab_id,
            origin_chat_scope=origin_chat_scope, bridge_cls=bridge_cls,
        )

    @classmethod
    def _sync_vendors_and_commit_session(
        cls, paths: WorkspacePaths, written_rels: Sequence[str],
        sync_common_targets: Optional[Sequence[str]], origin_session_id: Optional[str],
        origin_tab_id: Optional[Any], bridge_cls: Any,
    ) -> Tuple[List[str], int]:
        """Auto-sync common JS vendors and prompt catalogs, then commit symbol_index."""
        eff_written = list(written_rels)
        for v_rel in cls.auto_sync_common_vendors(
            paths, eff_written, sync_common_targets=sync_common_targets, bridge_cls=bridge_cls
        ):
            if v_rel not in eff_written:
                eff_written.append(v_rel)
        for p_rel in cls.auto_sync_prompt_catalogs(paths, eff_written):
            if p_rel not in eff_written:
                eff_written.append(p_rel)

        sym_ms = 0
        if eff_written:
            t_sym = time.monotonic()
            broker_res = BridgeSessionAndLeaseRoutes.get_session_broker(
                paths, bridge_cls=bridge_cls
            ).record_committed_writes(
                eff_written, writer_session_id=origin_session_id, tab_id=origin_tab_id
            )
            elapsed_sym = int(round((time.monotonic() - t_sym) * 1000.0))
            reported_sym = (
                int(broker_res.get("symbol_index_ms") or 0)
                if isinstance(broker_res, dict)
                else 0
            )
            sym_ms = max(elapsed_sym, reported_sym)
            if origin_session_id is not None or origin_tab_id is not None:
                BridgeSessionAndLeaseRoutes.get_lease_registry(
                    paths, bridge_cls=bridge_cls
                ).release_files(origin_session_id, eff_written, tab_id=origin_tab_id)
        return eff_written, sym_ms

    @staticmethod
    def _build_finalized_payload(
        paths: WorkspacePaths, active_ver: int, counts: Dict[str, int],
        eff_written: List[str], touched_projects: List[str],
        attach_directives: List[Dict[str, Any]],
        sprint_manifests: Optional[List[Dict[str, Any]]],
        sprint_seeds: Optional[List[Dict[str, Any]]],
        sprint_updates: Optional[List[Dict[str, Any]]],
        read_requests: Optional[List[str]],
        pending_parts: Optional[List[Dict[str, Any]]],
        open_tasks: int, draft_rc: Optional[int],
        test_result: Optional[Dict[str, Any]], bridge_cls: Any,
    ) -> Dict[str, Any]:
        """Normalize channel counts, compute updated SHA-12 digests, and build response dict."""
        eff_sprints = list(sprint_manifests or [])
        eff_seeds = list(sprint_seeds or [])
        eff_updates = list(sprint_updates or [])
        eff_reads = list(read_requests or [])
        eff_pending = list(pending_parts or [])
        eff_counts = dict(counts)
        eff_counts.setdefault("PATCH", 0)
        eff_counts.setdefault("SPRINT", len(eff_sprints))
        eff_counts.setdefault("SPRINT_SEED", len(eff_seeds))
        eff_counts.setdefault("SPRINT_UPDATE", len(eff_updates))
        eff_counts.setdefault("READ", len(eff_reads))

        sha_fn = getattr(bridge_cls, "compute_sha12_text", None) or BridgeWorkspaceCatalog.compute_sha12_text
        new_hashes = {
            rel_w: sha_fn((paths.projects_root / rel_w).read_text(encoding="utf-8", errors="replace"))
            for rel_w in eff_written
            if (paths.projects_root / rel_w).is_file()
        }
        return {
            "ok": True,
            "active_version": active_ver,
            "counts": eff_counts,
            "written_files": eff_written,
            "updated_sha12": new_hashes,
            "touched_projects": touched_projects,
            "attach_directives": attach_directives,
            "sprint_manifests": eff_sprints,
            "sprint_seeds": eff_seeds,
            "sprint_updates": eff_updates,
            "read_requests": eff_reads,
            "pending_parts": eff_pending,
            "has_incomplete_parts": len(eff_pending) > 0,
            "open_tasks": open_tasks,
            "draft_rc": draft_rc,
            "test_result": test_result,
        }

    @classmethod
    def fast_forward_sprint_baselines(
        cls,
        paths: WorkspacePaths,
        sprint_id: Optional[str] = None,
        session_id: Optional[str] = None,
        tab_id: Optional[Any] = None,
        chat_scope: Optional[str] = None,
    ) -> List[str]:
        """Auto-fast-forward sprint baseline_digests for safe writers."""
        from mxy.tasks.SprintStateLedger import SprintStateLedger

        store = SprintStateLedger(paths)
        ledger = store.resolve_active_ledger(
            sprint_id=sprint_id, session_id=session_id,
            tab_id=tab_id, chat_scope=chat_scope,
        )
        if not isinstance(ledger, dict) or ledger.get("status") in store.TERMINAL_SPRINT_STATUSES:
            return []
        eff_sid = str(ledger.get("sprint_id") or "").strip()
        if not eff_sid:
            return []
        attr_ledger = FileAttributionLedger(paths)
        fast_forwarded: List[str] = []
        mutated = False
        for batch in ledger.get("batches") or ():
            if not isinstance(batch, dict) or batch.get("status") in ("DONE", "SKIPPED"):
                continue
            base_map = batch.get("baseline_digests")
            if not isinstance(base_map, dict) or not base_map:
                continue
            b_id = str(batch.get("id") or "").strip() or None
            recorded_own = {
                str(w.get("rel_path"))
                for w in (batch.get("external_writes") or ())
                if isinstance(w, Mapping) and w.get("rel_path")
            }
            cur_map = dict(batch.get("current_digests") or {})
            for rel, old_sha in list(base_map.items()):
                live_sha = attr_ledger.compute_file_sha256(rel)
                if not live_sha or live_sha == old_sha:
                    continue
                ok_ff, attr = attr_ledger.can_fast_forward_digest(
                    rel, disk_sha=live_sha, active_sprint_id=eff_sid, exclude_batch_id=b_id
                )
                if not ok_ff:
                    continue
                if rel in recorded_own and (attr or {}).get("writer_kind") == FileAttributionLedger.WRITER_SPRINT_INGEST:
                    continue
                base_map[rel] = live_sha
                cur_map[rel] = live_sha
                mutated = True
                if rel not in fast_forwarded:
                    fast_forwarded.append(rel)
            if mutated:
                batch["current_digests"] = cur_map
        if mutated:
            store.save_ledger(ledger)
        return fast_forwarded

    @classmethod
    def record_ingest_attributions_and_baselines(
        cls, paths: WorkspacePaths, written_rels: Sequence[str],
        opts: Mapping[str, Any], ledger: Optional[Dict[str, Any]] = None,
        cur_batch: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Record sprint_ingest attributions and fast-forward sprint baselines."""
        from mxy.tasks.SprintStateLedger import SprintStateLedger

        store = SprintStateLedger(paths)
        eff_led = ledger or store.resolve_active_ledger(
            sprint_id=opts.get("sprint_id"), session_id=opts.get("eff_sess"),
            tab_id=opts.get("origin_tab_id"), chat_scope=opts.get("origin_chat_scope"),
        )
        eff_sid = str(opts.get("sprint_id") or (eff_led or {}).get("sprint_id") or "").strip() or None
        eff_bid = str(opts.get("batch_id") or (cur_batch or {}).get("id") or "").strip() or None
        eff_scope = str(
            opts.get("origin_chat_scope") or (eff_led or {}).get("chat_scope") or ""
        ).strip() or None
        attr_ledger = FileAttributionLedger(paths)
        safe_auto = (FileAttributionLedger.WRITER_SYNC_VENDOR, "sync_prompts")
        ingest_rels = [
            r for r in (written_rels or ())
            if not FileAttributionLedger.is_generated_doc_path(r)
            and (
                (attr_ledger.get_attribution(r) or {}).get("writer_kind") not in safe_auto
                or (attr_ledger.get_attribution(r) or {}).get("sha256")
                != attr_ledger.compute_file_sha256(r)
            )
        ]
        if ingest_rels:
            attr_ledger.record_writes(
                ingest_rels, writer_kind=FileAttributionLedger.WRITER_SPRINT_INGEST,
                sprint_id=eff_sid, chat_scope=eff_scope, batch_id=eff_bid,
                turn=opts.get("turn_number"), pre_sha_by_rel=opts.get("pre_write_shas"),
            )
        cls.fast_forward_sprint_baselines(
            paths, sprint_id=eff_sid, session_id=opts.get("eff_sess"),
            tab_id=opts.get("origin_tab_id"), chat_scope=eff_scope,
        )

    @classmethod
    def finalize_post_apply(
        cls, paths: WorkspacePaths, targets: Dict[str, Path], active_ver: int,
        counts: Dict[str, int], written_rels: List[str],
        attach_directives: List[Dict[str, Any]], scheduler: TodoDagScheduler,
        applier: LedgerApplier, indexer: InterfaceGenerator,
        sprint_manifests: Optional[List[Dict[str, Any]]] = None,
        sprint_seeds: Optional[List[Dict[str, Any]]] = None,
        sprint_updates: Optional[List[Dict[str, Any]]] = None,
        read_requests: Optional[List[Dict[str, Any]] | List[str]] = None,
        pending_parts: Optional[List[Dict[str, Any]]] = None,
        sync_common_targets: Optional[Sequence[str]] = None,
        run_tests: bool = False, stage_drafts: bool = False, is_verbose: bool = False,
        route_label: str = "/ingest", origin_session_id: Optional[str] = None,
        origin_tab_id: Optional[Any] = None, origin_chat_scope: Optional[str] = None,
        phase_timings: Optional[Dict[str, int]] = None, bridge_cls: Any = None,
        sprint_id: Optional[str] = None, batch_id: Optional[str] = None,
        turn_number: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """Sync vendors, update session broker/leases, run jailed tests, and refresh indexes."""
        from mxy.tasks.BridgeConcurrencyCoordinator import BridgeConcurrencyCoordinator

        t_write_tail = time.monotonic()
        if written_rels:
            cls.record_ingest_attributions_and_baselines(
                paths,
                written_rels,
                {
                    "sprint_id": sprint_id, "batch_id": batch_id,
                    "eff_sess": origin_session_id, "origin_tab_id": origin_tab_id,
                    "origin_chat_scope": origin_chat_scope, "turn_number": turn_number,
                },
            )
        eff_written, sym_ms = cls._sync_vendors_and_commit_session(
            paths, written_rels, sync_common_targets, origin_session_id, origin_tab_id, bridge_cls
        )
        BridgeConcurrencyCoordinator.bump_workspace_generation(bridge_cls=bridge_cls)
        touched_projects = sorted(
            {r.split("/", 1)[0] for r in eff_written if "/" in r and r.split("/", 1)[0] != "config"}
        )
        with BridgeConcurrencyCoordinator.index_lock(bridge_cls):
            open_tasks, draft_rc = cls._update_todos_and_rfq_drafts(
                paths, targets, counts, eff_written, scheduler, applier, stage_drafts
            )
        write_tail_ms = int(round((time.monotonic() - t_write_tail) * 1000.0))

        eff_pending = list(pending_parts or [])
        t_test_0 = time.monotonic()
        test_result = cls._maybe_run_post_apply_tests(
            paths, touched_projects, eff_written, eff_pending, run_tests,
            is_verbose, route_label, origin_session_id, origin_tab_id,
            origin_chat_scope, bridge_cls=bridge_cls,
        )
        test_ms = int(round((time.monotonic() - t_test_0) * 1000.0))
        defer_ws_iface = cls.should_defer_workspace_interface(
            paths, origin_session_id=origin_session_id, origin_tab_id=origin_tab_id,
            origin_chat_scope=origin_chat_scope, sprint_id=sprint_id,
            batch_id=batch_id, pending_parts=eff_pending,
        )
        idx_ms, bun_ms = cls.refresh_indexes_after_write(
            paths, indexer, active_ver, touched_projects, eff_written,
            route_label, origin_session_id, origin_tab_id, bridge_cls=bridge_cls,
            origin_chat_scope=origin_chat_scope, sprint_id=sprint_id,
            batch_id=batch_id, defer_workspace_interface=defer_ws_iface,
        )
        cls.fast_forward_sprint_baselines(
            paths, sprint_id=sprint_id, session_id=origin_session_id,
            tab_id=origin_tab_id, chat_scope=origin_chat_scope,
        )
        BridgeConcurrencyCoordinator.bump_workspace_generation(bridge_cls=bridge_cls)
        if phase_timings is not None:
            phase_timings["write_ms"] = int(phase_timings.get("write_ms", 0)) + write_tail_ms
            phase_timings["symbol_index_ms"] = sym_ms
            phase_timings["interface_inventory_ms"] = idx_ms
            phase_timings["bundle_ms"] = bun_ms
            phase_timings["test_ms"] = test_ms

        payload = cls._build_finalized_payload(
            paths, active_ver, counts, eff_written, touched_projects, attach_directives,
            sprint_manifests, sprint_seeds, sprint_updates,
            [str(r) for r in (read_requests or [])], eff_pending,
            open_tasks, draft_rc, test_result, bridge_cls,
        )
        payload["workspace_interface_deferred"] = defer_ws_iface
        return payload
