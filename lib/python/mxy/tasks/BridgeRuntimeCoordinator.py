"""Bridge runtime singletons, multi-op telemetry, & /status snapshot builder."""

import re
import threading
import time
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from .BridgeConcurrencyCoordinator import BridgeConcurrencyCoordinator
from .BridgeStatusSnapshotBuilder import BridgeStatusSnapshotBuilder
from .BridgeTabRegistry import BridgeTabRegistry
from .IssueBundleRecorder import IssueBundleRecorder
from .LeaseRegistry import LeaseRegistry
from .ModelCatalogDriftVerifier import ModelCatalogDriftVerifier
from .ProbeRunner import ProbeRunner
from .SprintStateLedger import SprintStateLedger
from .StatusSnapshotCache import StatusSnapshotCache
from .TracebackSliceExtractor import TracebackSliceExtractor
from .WorkspacePaths import WorkspacePaths
from .WorkspaceSessionBroker import WorkspaceSessionBroker

"""Bridge runtime singletons, multi-op telemetry, & /status snapshot builder."""

"""Bridge runtime singletons, multi-op telemetry, & /status snapshot builder."""

import math
import re
import threading
import time
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from mxy.tasks.AtomicFileStager import AtomicFileStager
from mxy.tasks.BridgeConcurrencyCoordinator import BridgeConcurrencyCoordinator
from mxy.tasks.IssueBundleRecorder import IssueBundleRecorder
from mxy.tasks.LeaseRegistry import LeaseRegistry
from mxy.tasks.ModelCatalogDriftVerifier import ModelCatalogDriftVerifier
from mxy.tasks.ProbeRunner import ProbeRunner
from mxy.tasks.RuntimeVersionInspector import RuntimeVersionInspector
from mxy.tasks.SprintStateLedger import SprintStateLedger
from mxy.tasks.TracebackSliceExtractor import TracebackSliceExtractor
from mxy.tasks.WorkspacePaths import WorkspacePaths
from mxy.tasks.WorkspaceSessionBroker import WorkspaceSessionBroker

_ACCOUNT_SLOT_PATH_RE = re.compile(r"/u/(\d+)(?:/|$|\?|#)")


class BridgeRuntimeCoordinator:
    """Coordinates bridge per-project locks, active_operations telemetry, singletons, and /status."""

    _CACHE_LOCK = threading.Lock()
    _FIFO_GUARD = threading.Lock()
    _FIFO_WAITERS: List[threading.Event] = []
    _RUNTIME_BOX: Dict[str, Any] = {"fifo_busy": False, "active_op": None}
    _PROBE_RUNNERS: Dict[str, ProbeRunner] = {}

    _RUNTIME_LOCK = threading.Lock()
    _STATUS_ACTIVITY_ROUTES = frozenset({
        "/run-tests",
        "/ingest",
        "/apply-quarantine",
    })
    _STATUS_MUTATING_ROUTES = frozenset({
        "/ingest",
        "/apply-quarantine",
        "/run-tests",
        "/ack-test-run",
        "/claim-sprint-launch",
        "/complete-sprint",
        "/sprint-ledger",
        "/session-sync",
        "/release-leases",
        "/quota-status",
        "/model-catalog",
        "/corpus-hook",
    })

    @classmethod
    def _resolve_runtime_seams(cls, bridge_cls: Any = None) -> Tuple[
        threading.Lock,
        threading.Lock,
        List[threading.Event],
        Dict[str, Any],
        Dict[str, ProbeRunner],
    ]:
        """Resolve dedicated runtime lock, FIFO state, and probe runners."""
        f_guard = getattr(bridge_cls, "_FIFO_GUARD", None) or cls._FIFO_GUARD
        waiters = getattr(bridge_cls, "_FIFO_WAITERS", None)
        if not isinstance(waiters, list):
            waiters = cls._FIFO_WAITERS
        r_box = getattr(bridge_cls, "_BRIDGE_RUNTIME_BOX", None)
        if not isinstance(r_box, dict):
            r_box = cls._RUNTIME_BOX
        r_lock = (
            cls._RUNTIME_LOCK if bridge_cls is None else getattr(bridge_cls, "_RUNTIME_LOCK", None)
        )
        lock_type = type(cls._RUNTIME_LOCK)
        if not isinstance(r_lock, lock_type):
            with cls._RUNTIME_LOCK:
                cand_lock = r_box.get("_runtime_lock")
                if not isinstance(cand_lock, lock_type):
                    cand_lock = threading.Lock()
                    r_box["_runtime_lock"] = cand_lock
                r_lock = cand_lock
        runners = getattr(bridge_cls, "_PROBE_RUNNERS", None)
        if not isinstance(runners, dict):
            runners = cls._PROBE_RUNNERS
        return r_lock, f_guard, waiters, r_box, runners

    @classmethod
    def _resolve_watchdog(cls, bridge_cls: Any = None, handler: Any = None) -> Optional[Any]:
        """Resolve any attached DaemonCodeWatchdog instance without locking."""
        _rl, _fg, _w, r_box, _pr = cls._resolve_runtime_seams(bridge_cls)
        return (
            getattr(handler, "code_watchdog", None) or getattr(handler, "watchdog", None)
            or getattr(bridge_cls, "_CODE_WATCHDOG", None)
            or getattr(bridge_cls, "code_watchdog", None) or getattr(bridge_cls, "watchdog", None)
            or r_box.get("watchdog")
        )

    @classmethod
    def _get_status_cache(cls, bridge_cls: Any = None) -> StatusSnapshotCache:
        """Return singleton lock-free StatusSnapshotCache for bridge_cls."""
        r_lock, _fg, _w, r_box, _pr = cls._resolve_runtime_seams(bridge_cls)
        existing = r_box.get("status_snapshot_cache")
        if isinstance(existing, StatusSnapshotCache):
            return existing
        with r_lock:
            existing = r_box.get("status_snapshot_cache")
            if isinstance(existing, StatusSnapshotCache):
                return existing
            ttl = float(getattr(bridge_cls, "_STATUS_CACHE_TTL_SEC", 0.0) or 0.0)
            inst = StatusSnapshotCache(ttl_sec=ttl)
            r_box["status_snapshot_cache"] = inst
            return inst

    @classmethod
    def _bind_status_cache(
        cls, bridge_cls: Any, paths: Optional[WorkspacePaths] = None
    ) -> StatusSnapshotCache:
        """Reset status cache for a server and wire watchdog in_flight_fn."""
        _ = paths
        cache = cls._get_status_cache(bridge_cls)
        cache.invalidate()
        wd = cls._resolve_watchdog(bridge_cls)
        if wd is not None and getattr(wd, "_in_flight_fn", None) is None:
            wd._in_flight_fn = lambda: (
                cache.hasActiveWork()
                or bool(cls.get_active_operations(bridge_cls=bridge_cls))
            )
        return cache

    @classmethod
    def _begin_activity_pair(
        cls, bridge_cls: Any, kind: str, meta: Optional[Mapping[str, Any]] = None
    ) -> Tuple[str, Optional[str], Optional[Any]]:
        """Register in-flight work on both StatusSnapshotCache and watchdog."""
        cache = cls._get_status_cache(bridge_cls)
        c_tok = cache.beginActivity(kind, meta=meta)
        wd = cls._resolve_watchdog(bridge_cls)
        w_tok = (
            wd.beginInFlight(kind)
            if (wd is not None and callable(getattr(wd, "beginInFlight", None))) else None
        )
        return c_tok, w_tok, wd

    @classmethod
    def _end_activity_pair(
        cls, bridge_cls: Any, token_pair: Optional[Tuple[str, Optional[str], Optional[Any]]],
        invalidate: bool = True
    ) -> None:
        """Release StatusSnapshotCache and watchdog tokens and invalidate cache."""
        cache = cls._get_status_cache(bridge_cls)
        if token_pair is not None:
            c_tok, w_tok, wd = token_pair
            cache.endActivity(c_tok)
            if w_tok and wd is not None and callable(getattr(wd, "endInFlight", None)):
                wd.endInFlight(w_tok)
        if invalidate:
            cache.invalidate()

    @classmethod
    def _run_tracked_activity(
        cls, bridge_cls: Any, kind: str, fn: Callable[[], Any],
        meta: Optional[Mapping[str, Any]] = None
    ) -> Any:
        """Execute fn while tracking in-flight activity on cache and watchdog."""
        tok = cls._begin_activity_pair(bridge_cls, kind, meta=meta)
        try:
            return fn()
        finally:
            cls._end_activity_pair(bridge_cls, tok, invalidate=True)

    @classmethod
    def _dispatch_tracked_post(
        cls, handler: Any, route: str, body: Dict[str, Any], origin: str, req_session_id: Any,
        req_tab_id: Any, req_chat_scope: Any
    ) -> bool:
        """Dispatch POST route groups with mid-flight activity and cache hygiene."""
        from .BridgeDiagnosticsAndProbeRoutes import BridgeDiagnosticsAndProbeRoutes
        from .BridgeIngestAndQuarantineRoutes import BridgeIngestAndQuarantineRoutes
        from .BridgePackAndWorkspaceRoutes import BridgePackAndWorkspaceRoutes
        from .BridgeSprintAndSessionRoutes import BridgeSprintAndSessionRoutes

        bridge_cls = type(handler)
        tok = (
            cls._begin_activity_pair( bridge_cls, route.lstrip("/"),
            {"route": route, "session_id": req_session_id, "tab_id": req_tab_id}, )
            if route in cls._STATUS_ACTIVITY_ROUTES else None
        )
        try:
            for route_group in (
                BridgePackAndWorkspaceRoutes,
                BridgeSprintAndSessionRoutes,
                BridgeDiagnosticsAndProbeRoutes,
                BridgeIngestAndQuarantineRoutes,
            ):
                if route_group.handle_post_route(
                    handler, route, body, origin, req_session_id, req_tab_id, req_chat_scope
                ):
                    return True
            return False
        finally:
            if tok is not None:
                cls._end_activity_pair(bridge_cls, tok, invalidate=True)
            elif route in cls._STATUS_MUTATING_ROUTES:
                cls._get_status_cache(bridge_cls).invalidate()

    @staticmethod
    def _get_catalog_drift_verifier(paths: WorkspacePaths) -> ModelCatalogDriftVerifier:
        """Instantiate ModelCatalogDriftVerifier bound to paths.projects_root."""
        return ModelCatalogDriftVerifier(projects_root=paths.projects_root)

    @staticmethod
    def _normalize_account_slot(
        raw_slot: Any = None, chat_scope: Optional[str] = None
    ) -> Optional[str]:
        """Delegate /u/{N} account slot normalization to BridgeStatusSnapshotBuilder."""
        return BridgeStatusSnapshotBuilder.normalizeAccountSlot(raw_slot, chat_scope)

    @classmethod
    def update_quota_status(
        cls, body: Mapping[str, Any], bridge_cls: Any = None
    ) -> Tuple[int, Dict[str, Any]]:
        """Validate and store a per-account Gemini usage quota snapshot in memory."""
        c_lock, _fg, _w, r_box, _pr = cls._resolve_runtime_seams(bridge_cls)
        return BridgeStatusSnapshotBuilder.updateQuotaStatus(body, c_lock, r_box)

    @classmethod
    def get_quota_status(
        cls, bridge_cls: Any = None, account_slot: Optional[Any] = None,
        chat_scope: Optional[str] = None
    ) -> Dict[str, Any]:
        """Return per-account Gemini quota snapshot summary for GET /status."""
        c_lock, _fg, _w, r_box, _pr = cls._resolve_runtime_seams(bridge_cls)
        return BridgeStatusSnapshotBuilder.getQuotaStatus(
            c_lock, r_box, account_slot=account_slot, chat_scope=chat_scope
        )

    make_sprint_ledger = SprintStateLedger

    make_issue_recorder = IssueBundleRecorder

    @classmethod
    def get_session_broker(
        cls, paths: WorkspacePaths, bridge_cls: Any = None
    ) -> WorkspaceSessionBroker:
        """Return singleton WorkspaceSessionBroker bound to paths.projects_root."""
        c_lock, _fg, _w, r_box, _pr = cls._resolve_runtime_seams(bridge_cls)
        root_key = str(paths.projects_root.resolve())
        with c_lock:
            brokers = r_box.setdefault("session_brokers", {})
            inst = brokers.get(root_key)
            if inst is None:
                inst = WorkspaceSessionBroker(paths.with_scope(None))
                brokers[root_key] = inst
            return inst

    @classmethod
    def get_lease_registry(cls, paths: WorkspacePaths, bridge_cls: Any = None) -> LeaseRegistry:
        """Return singleton LeaseRegistry bound to paths.projects_root."""
        c_lock, _fg, _w, r_box, _pr = cls._resolve_runtime_seams(bridge_cls)
        root_key = str(paths.projects_root.resolve())
        with c_lock:
            regs = r_box.setdefault("lease_registries", {})
            inst = regs.get(root_key)
            if inst is None:
                inst = LeaseRegistry(paths.with_scope(None))
                regs[root_key] = inst
            return inst

    @classmethod
    def get_tab_registry(
        cls, paths: WorkspacePaths, bridge_cls: Any = None
    ) -> BridgeTabRegistry:
        """Return singleton BridgeTabRegistry bound to paths.projects_root."""
        c_lock, _fg, _w, r_box, _pr = cls._resolve_runtime_seams(bridge_cls)
        root_key = str(paths.projects_root.resolve())
        with c_lock:
            regs = r_box.setdefault("tab_registries", {})
            inst = regs.get(root_key)
            if inst is None:
                inst = BridgeTabRegistry(mono_clock=time.perf_counter)
                regs[root_key] = inst
            return inst

    @classmethod
    def get_probe_runner(
        cls, paths: WorkspacePaths, allow_unsandboxed_fallback: bool = False, bridge_cls: Any = None
    ) -> ProbeRunner:
        """Return cached ProbeRunner per workspace root so allowlist mtime hot-reload persists."""
        _cl, _fg, _w, _rb, runners = cls._resolve_runtime_seams(bridge_cls)
        key = f"{paths.projects_root}::{allow_unsandboxed_fallback}"
        runner = runners.get(key)
        if runner is None:
            runner = ProbeRunner(paths, allow_unsandboxed_fallback=allow_unsandboxed_fallback)
            runners[key] = runner
        return runner

    @classmethod
    def resolve_session_and_scope(
        cls,
        paths: WorkspacePaths,
        session_id: Optional[str] = None,
        tab_id: Optional[Any] = None,
    ) -> Tuple[Optional[str], Optional[str]]:
        """Normalize optional session_id and tab_id into (session_id, shard_scope_id)."""
        eff_sess = SprintStateLedger(paths).normalize_session_id(
            session_id, tab_id, default_session=""
        ) or None
        scope_id = WorkspacePaths.sanitize_scope_id(eff_sess) if eff_sess else None
        return eff_sess, scope_id

    @staticmethod
    def extract_traceback_slices(
        paths: WorkspacePaths,
        ok_flag: bool,
        raw_output: str,
        log_sha12: Optional[str] = None,
        log_bytes: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """Extract or return memoized failing symbol slices on test failure."""
        if ok_flag or not raw_output or not raw_output.strip():
            return []
        return TracebackSliceExtractor(paths.with_scope(None)).extract_from_text(
            raw_output, log_sha12=log_sha12, log_bytes=log_bytes
        )

    @classmethod
    def enter_mutation_fifo(
        cls,
        route: str,
        session_id: Optional[str] = None,
        bridge_cls: Any = None,
        scopes: Optional[Sequence[str]] = None,
        mode: str = BridgeConcurrencyCoordinator.MODE_WRITE,
    ) -> int:
        """Acquire FIFO-fair lock (wildcard WRITE when scopes omitted; per-project when scoped)."""
        _tok, queued_ms = BridgeConcurrencyCoordinator.acquire_locks(
            route=route,
            mode=mode,
            scopes=scopes,
            session_id=session_id,
            bridge_cls=bridge_cls,
        )
        return queued_ms

    @classmethod
    def exit_mutation_fifo(
        cls, bridge_cls: Any = None, token_id: Optional[str] = None
    ) -> None:
        """Release held mutation or test lock to eligible FIFO waiters."""
        BridgeConcurrencyCoordinator.release_locks(
            token_id=token_id, bridge_cls=bridge_cls
        )

    @classmethod
    def set_active_operation(
        cls,
        route: str,
        phase: str,
        session_id: Optional[str] = None,
        tab_id: Optional[Any] = None,
        started_at_iso: Optional[str] = None,
        started_at_epoch: Optional[float] = None,
        mono_start: Optional[float] = None,
        scopes: Optional[Sequence[str]] = None,
        op_id: Optional[str] = None,
        bridge_cls: Any = None,
    ) -> Dict[str, Any]:
        """Publish thread-scoped active operation snapshot read by GET /status."""
        return BridgeConcurrencyCoordinator.set_operation(
            route=route,
            phase=phase,
            session_id=session_id,
            tab_id=tab_id,
            started_at_iso=started_at_iso,
            started_at_epoch=started_at_epoch,
            mono_start=mono_start,
            scopes=scopes,
            op_id=op_id,
            bridge_cls=bridge_cls,
        )

    @classmethod
    def clear_active_operation(
        cls, bridge_cls: Any = None, op_id: Optional[str] = None
    ) -> None:
        """Clear calling thread's active operation entry once route finishes."""
        BridgeConcurrencyCoordinator.clear_operation(
            op_id=op_id, bridge_cls=bridge_cls
        )
        cls._get_status_cache(bridge_cls).invalidate()

    @classmethod
    def get_active_operations(cls, bridge_cls: Any = None) -> List[Dict[str, Any]]:
        """Read ordered list of all currently active operations for GET /status."""
        return BridgeConcurrencyCoordinator.get_active_operations(bridge_cls=bridge_cls)

    @classmethod
    def get_active_operation(
        cls,
        bridge_cls: Any = None,
        session_id: Optional[str] = None,
        tab_id: Optional[Any] = None,
    ) -> Optional[Dict[str, Any]]:
        """Read caller-matched (or oldest) active_operation snapshot for GET /status."""
        return BridgeConcurrencyCoordinator.get_active_operation(
            bridge_cls=bridge_cls, session_id=session_id, tab_id=tab_id
        )

    @classmethod
    def _build_status_payload_uncached(
        cls,
        handler: Any,
        paths: WorkspacePaths,
        bridge_cls: Any,
        raw_sess: Optional[str],
        raw_tab: Optional[Any],
        raw_scope: Optional[str],
        raw_slot: Optional[str],
        raw_sprint: Optional[str],
        eff_sess: Optional[str],
        eff_scope: Optional[str],
        active_ver: Optional[int],
    ) -> Dict[str, Any]:
        """Build fresh GET /status snapshot from workspace state and queues."""
        return BridgeStatusSnapshotBuilder.buildUncached(
            handler, paths, bridge_cls, cls, raw_sess, raw_tab, raw_scope,
            raw_slot, raw_sprint, eff_sess, eff_scope, active_ver,
        )

    @classmethod
    def _apply_live_status_overlay(
        cls,
        snap: Dict[str, Any],
        handler: Any,
        bridge_cls: Any,
        cache: StatusSnapshotCache,
        eff_sess: Optional[str],
        raw_tab: Optional[Any],
        raw_slot: Optional[str],
        raw_scope: Optional[str],
    ) -> None:
        """Overlay lock-free in-memory active operations, quota, and watchdog."""
        BridgeStatusSnapshotBuilder.applyLiveOverlay(
            snap, handler, bridge_cls, cls, cache, eff_sess, raw_tab, raw_slot, raw_scope
        )

    @classmethod
    def build_status_payload(
        cls, handler: Any, qs: Dict[str, List[str]], active_ver: Optional[int] = None
    ) -> Dict[str, Any]:
        """Assemble lock-free GET /status snapshot with multi-op telemetry."""
        paths = handler.paths
        bridge_cls = type(handler)
        raw_sess = (qs.get("session_id") or [None])[0]
        raw_tab = (qs.get("tab_id") or [None])[0]
        raw_scope = (qs.get("chat_scope") or [None])[0]
        raw_slot = (qs.get("account_slot") or [None])[0]
        raw_sprint = (qs.get("sprint_id") or [None])[0]
        eff_sess, eff_scope = cls.resolve_session_and_scope(paths, raw_sess, raw_tab)
        scope_key = (
            f"{paths.projects_root}|{eff_sess or ''}|{raw_tab or ''}|"
            f"{raw_scope or ''}|{raw_slot or ''}|{raw_sprint or ''}"
        )
        cache = cls._get_status_cache(bridge_cls)
        is_active = cache.hasActiveWork() or bool(
            cls.get_active_operations(bridge_cls=bridge_cls)
        )
        if is_active:
            cached = cache.getCached(scope_key)
            if cached is not None:
                cls._apply_live_status_overlay(
                    cached, handler, bridge_cls, cache, eff_sess, raw_tab, raw_slot, raw_scope
                )
                return cached
        return cache.getFastSnapshot(
            lambda: cls._build_status_payload_uncached(
                handler, paths, bridge_cls, raw_sess, raw_tab, raw_scope,
                raw_slot, raw_sprint, eff_sess, eff_scope, active_ver,
            ),
            scope_key=scope_key,
            overlay_fn=lambda snap: cls._apply_live_status_overlay(
                snap, handler, bridge_cls, cache, eff_sess, raw_tab, raw_slot, raw_scope
            ),
            defer_refresh_when_active=True,
        )
