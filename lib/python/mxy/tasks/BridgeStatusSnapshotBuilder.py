"""Uncached GET /status snapshot, live overlay, steer, & quota status builder."""

import math
import re
import threading
import time
from typing import Any, Dict, List, Mapping, Optional, Tuple
from urllib.parse import parse_qs, urlparse

from .ArchiveTurnStatusLookup import ArchiveTurnStatusLookup
from .AtomicFileStager import AtomicFileStager
from .BridgeTabRegistry import BridgeTabRegistry
from .ModelCatalogDriftVerifier import ModelCatalogDriftVerifier
from .RuntimeVersionInspector import RuntimeVersionInspector
from .SprintStateLedger import SprintStateLedger
from .StatusSnapshotCache import StatusSnapshotCache
from .WorkspacePaths import WorkspacePaths

_ACCOUNT_SLOT_PATH_RE = re.compile(r"/u/(\d+)(?:/|$|\?|#)")


class BridgeStatusSnapshotBuilder:
    """Assembles GET /status snapshots, live overlays, steer summaries, & quota state."""

    @staticmethod
    def normalizeAccountSlot(
        raw_slot: Any = None, chat_scope: Optional[str] = None
    ) -> Optional[str]:
        """Normalize an optional /u/{N} account slot integer or path prefix to string."""
        if raw_slot is not None and not isinstance(raw_slot, bool):
            text = str(raw_slot).strip()
            if text.isdigit():
                return str(int(text))
            hit = _ACCOUNT_SLOT_PATH_RE.search(text)
            if hit:
                return str(int(hit.group(1)))
        if chat_scope:
            hit = _ACCOUNT_SLOT_PATH_RE.search(str(chat_scope))
            if hit:
                return str(int(hit.group(1)))
        return None

    @staticmethod
    def coerceOptionalPct(
        raw_val: Any, field_name: str
    ) -> Tuple[Optional[float], Optional[str]]:
        """Validate an optional percentage value in [0.0, 100.0]."""
        if raw_val is None or raw_val == "":
            return None, None
        if isinstance(raw_val, bool):
            return None, f"'{field_name}' must be a number in [0, 100] or null."
        try:
            pct = float(raw_val)
        except (TypeError, ValueError):
            return None, f"'{field_name}' must be a number in [0, 100] or null."
        if not math.isfinite(pct) or pct < 0.0 or pct > 100.0:
            return None, f"'{field_name}' out of range [0, 100]: {raw_val!r}"
        return round(pct, 1), None

    @staticmethod
    def coerceOptionalEpochMs(
        raw_val: Any, field_name: str
    ) -> Tuple[Optional[int], Optional[str]]:
        """Validate an optional positive epoch millisecond (or second) timestamp."""
        if raw_val is None or raw_val == "":
            return None, None
        if isinstance(raw_val, bool):
            return None, f"'{field_name}' must be a positive timestamp or null."
        try:
            num = float(raw_val)
        except (TypeError, ValueError):
            return None, f"'{field_name}' must be a positive timestamp or null."
        if not math.isfinite(num) or num <= 0:
            return None, f"'{field_name}' must be > 0: {raw_val!r}"
        ms = int(round(num)) if num > 1e11 else int(round(num * 1000.0))
        return ms, None

    @classmethod
    def updateQuotaStatus(
        cls,
        body: Mapping[str, Any],
        r_lock: threading.Lock,
        r_box: Dict[str, Any],
    ) -> Tuple[int, Dict[str, Any]]:
        """Validate and store a per-account Gemini usage quota snapshot in memory."""
        if not isinstance(body, Mapping):
            return 400, {"ok": False, "error": "Quota payload must be a JSON object."}
        slot = cls.normalizeAccountSlot(
            body.get("accountSlot", body.get("account_slot")),
            str(body.get("chat_scope") or body.get("url") or ""),
        ) or "0"
        fh_pct, err = cls.coerceOptionalPct(
            body.get("fiveHourPct", body.get("five_hour_pct")), "fiveHourPct"
        )
        if err:
            return 400, {"ok": False, "error": err}
        wk_pct, err = cls.coerceOptionalPct(
            body.get("weeklyPct", body.get("weekly_pct")), "weeklyPct"
        )
        if err:
            return 400, {"ok": False, "error": err}
        fh_rst, err = cls.coerceOptionalEpochMs(
            body.get("fiveHourResetAt", body.get("five_hour_reset_at")), "fiveHourResetAt"
        )
        if err:
            return 400, {"ok": False, "error": err}
        wk_rst, err = cls.coerceOptionalEpochMs(
            body.get("weeklyResetAt", body.get("weekly_reset_at")), "weeklyResetAt"
        )
        if err:
            return 400, {"ok": False, "error": err}
        now_ms = int(round(time.time() * 1000.0))
        sampled_ms, _ = cls.coerceOptionalEpochMs(
            body.get("sampledAt", body.get("sampled_at")), "sampledAt"
        )
        entry: Dict[str, Any] = {
            "accountSlot": int(slot),
            "fiveHourPct": fh_pct,
            "fiveHourResetAt": fh_rst,
            "weeklyPct": wk_pct,
            "weeklyResetAt": wk_rst,
            "wafOrAuthBlocked": bool(body.get("wafOrAuthBlocked", False)),
            "source": str(body.get("source") or "mv3_leader").strip() or "mv3_leader",
            "sampledAt": sampled_ms or now_ms,
            "updatedAt": now_ms,
        }
        with r_lock:
            q_map = r_box.setdefault("quota_by_slot", {})
            q_map[slot] = entry
            r_box["latest_quota_slot"] = slot
        return 200, {
            "ok": True,
            "account_slot": int(slot),
            "snapshot": dict(entry),
            "quota_status": cls.getQuotaStatus(r_lock, r_box, account_slot=slot),
        }

    @classmethod
    def getQuotaStatus(
        cls,
        r_lock: threading.Lock,
        r_box: Dict[str, Any],
        account_slot: Optional[Any] = None,
        chat_scope: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Return per-account Gemini quota snapshot summary for GET /status."""
        req_slot = cls.normalizeAccountSlot(account_slot, chat_scope)
        with r_lock:
            raw_map = r_box.get("quota_by_slot")
            accounts = (
                {str(k): dict(v) for k, v in raw_map.items() if isinstance(v, dict)}
                if isinstance(raw_map, dict)
                else {}
            )
            latest_slot = str(r_box.get("latest_quota_slot") or "")
        chosen_slot = req_slot if (req_slot and req_slot in accounts) else None
        if chosen_slot is None:
            if req_slot is None and latest_slot in accounts:
                chosen_slot = latest_slot
            elif "0" in accounts and req_slot is None:
                chosen_slot = "0"
        primary = (
            dict(accounts[chosen_slot]) if chosen_slot and chosen_slot in accounts else None
        )
        eff_slot = int(req_slot) if req_slot is not None else (int(chosen_slot) if chosen_slot else 0)
        return {"account_slot": eff_slot, "primary": primary, "accounts": accounts}

    @staticmethod
    def _readPollTestStatus(
        handler: Any,
        paths: WorkspacePaths,
        session_id: Optional[str],
        tab_id: Optional[Any],
        chat_scope: Optional[str],
    ) -> Dict[str, Any]:
        """Read scoped last_test_run status with 2-arg double fallback."""
        try:
            return handler.read_last_test_status(
                paths,
                include_output=False,
                session_id=session_id,
                tab_id=tab_id,
                chat_scope=chat_scope,
            )
        except TypeError:
            return handler.read_last_test_status(paths, include_output=False)

    @staticmethod
    def collectDaemonTelemetry(
        handler: Any,
        bridge_cls: Any,
        r_box: Mapping[str, Any],
        watchdog: Optional[Any],
    ) -> Dict[str, Any]:
        """Collect optional started_at_ns and watchdog status snapshot."""
        extra: Dict[str, Any] = {}
        for cand_ns in (
            getattr(handler, "started_at_ns", None),
            getattr(handler, "STARTED_AT_NS", None),
            getattr(bridge_cls, "STARTED_AT_NS", None),
            getattr(bridge_cls, "started_at_ns", None),
            r_box.get("started_at_ns"),
        ):
            if isinstance(cand_ns, int) and not isinstance(cand_ns, bool) and cand_ns > 0:
                extra["started_at_ns"] = int(cand_ns)
                break
        if watchdog is not None:
            status_fn = getattr(watchdog, "status", None)
            wd_snap = status_fn() if callable(status_fn) else watchdog
            if isinstance(wd_snap, Mapping):
                wd_dict = dict(wd_snap)
                raw_reason = wd_dict.get("reload_blocked_reason")
                clean_reason = (
                    str(raw_reason).strip() if raw_reason not in (None, "") else None
                )
                wd_dict["reload_blocked_reason"] = clean_reason
                wd_dict["reload_blocked"] = bool(
                    wd_dict.get("reload_blocked") or clean_reason is not None
                )
                extra["watchdog"] = wd_dict
        return extra

    @staticmethod
    def collectSprintSteerStatus(
        paths: WorkspacePaths,
        sprint_ledger: SprintStateLedger,
        active_index: Mapping[str, Any],
        session_id: Optional[str],
        chat_scope: Optional[str],
        explicit_sprint_id: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """Drain .dynamic.md, reconcile ledger deliveries, and return steering summary."""
        from .SprintSteerQueue import SprintSteerQueue

        ledger: Optional[Dict[str, Any]] = None
        sid = str(explicit_sprint_id or "").strip()
        if sid:
            ledger = sprint_ledger.load_ledger(sid)
        if ledger is None and (session_id or chat_scope):
            ledger = sprint_ledger.resolve_active_ledger(
                session_id=session_id, chat_scope=chat_scope
            )
        if ledger is None and not sid:
            latest = str(active_index.get("latest_sprint_id") or "").strip()
            if latest:
                ledger = sprint_ledger.load_ledger(latest)
                sid = latest
        target_sid = str((ledger or {}).get("sprint_id") or sid).strip()
        if not target_sid:
            return None
        try:
            return SprintSteerQueue(paths).getStatusSummary(
                target_sid, drain_dynamic=True, ledger=ledger
            )
        except ValueError:
            return None

    @classmethod
    def buildUncached(
        cls,
        handler: Any,
        paths: WorkspacePaths,
        bridge_cls: Any,
        coordinator_cls: Any,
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
        from .BridgeComposerQueueService import BridgeComposerQueueService
        from .ExecQueueStore import ExecQueueStore
        from .IngestReceiptAuditor import IngestReceiptAuditor
        from .SprintQueueScheduler import SprintQueueScheduler

        eff_ver = int(active_ver) if active_ver is not None else int(paths.detect_active_version())
        targets = paths.resolve_targets()
        test_info = cls._readPollTestStatus(handler, paths, raw_sess, raw_tab, raw_scope)
        pending_parts = AtomicFileStager(paths, scope_id=eff_scope).inspect_pending_parts(None)
        broker_info = coordinator_cls.get_session_broker(paths, bridge_cls=bridge_cls).get_status_summary(eff_sess)
        lease_info = coordinator_cls.get_lease_registry(paths, bridge_cls=bridge_cls).get_status_summary()
        ver_info = RuntimeVersionInspector(paths.projects_root).inspect_versions(handler.BRIDGE_VERSION)
        quota_info = coordinator_cls.get_quota_status(
            bridge_cls=bridge_cls, account_slot=raw_slot, chat_scope=raw_scope
        )
        pri_quota = quota_info.get("primary") if isinstance(quota_info, Mapping) else None
        cur_5h_pct = pri_quota.get("fiveHourPct") if isinstance(pri_quota, Mapping) else None
        sprint_ledger = SprintStateLedger(paths)
        active_index = sprint_ledger.load_active_index()
        sprint_steer = cls.collectSprintSteerStatus(
            paths, sprint_ledger, active_index, raw_sess, raw_scope, raw_sprint
        )
        sprint_queue = SprintQueueScheduler(paths, ledger_store=sprint_ledger).peekStatusSummary(
            current_5h_pct=cur_5h_pct
        )
        drift_verifier = ModelCatalogDriftVerifier(projects_root=paths.projects_root)
        archive_status = ArchiveTurnStatusLookup.lookupStatus(paths, chat_scope=raw_scope)
        pending_quarantine = IngestReceiptAuditor.buildPendingStatus(
            paths, scope_id=eff_scope, chat_scope=raw_scope, session_id=raw_sess, tab_id=raw_tab
        )
        return {
            "ok": True,
            "version": handler.BRIDGE_VERSION,
            "project": paths.domain_project,
            "active_version": eff_ver,
            "verbose": bool(handler.verbose),
            **ver_info,
            "active_sprint": active_index,
            "sprint_steer": sprint_steer,
            "quota_status": quota_info,
            "archived_turns": archive_status["archived_turns"],
            "saving_turns": archive_status["saving_turns"],
            "archive_status": archive_status,
            "discovered_catalog": drift_verifier.load_discovered_cache(),
            "catalog_drift": drift_verifier.verify_all_cached_slots(),
            "broker_version": broker_info["broker_version"],
            "lease_version": lease_info["lease_version"],
            "session_broker": broker_info,
            "leases": lease_info,
            "has_quarantine": paths.has_active_quarantine(eff_scope) or bool(pending_quarantine),
            "latest_quarantine_scope": paths.resolve_latest_quarantine_scope(),
            "pending_quarantine": pending_quarantine,
            "pending_sprint_launch": handler.peek_pending_sprint_launch(paths),
            "sprint_queue": sprint_queue,
            "composer_queue": BridgeComposerQueueService(paths).peek_status_summary(),
            "exec_queue": ExecQueueStore(paths).peek_status_summary(),
            "pending_parts": pending_parts,
            "has_incomplete_parts": len(pending_parts) > 0,
            "assembled_part_receipts": AtomicFileStager(paths).load_assembled_receipts(),
            "targets": {k: paths.format_rel(v) for k, v in targets.items()},
            "last_test_run": test_info.get("meta"),
        }

    @classmethod
    def beginHttpTiming(
        cls,
        handler: Any,
        method: str,
        raw_path: str,
        coordinator_cls: Any,
    ) -> Tuple[str, Dict[str, List[str]], Optional[str]]:
        """Start wall/CPU request timing and apply /status query heartbeat metadata."""
        parsed = urlparse(str(raw_path or "/"))
        route = parsed.path.rstrip("/") or "/"
        qs = parse_qs(parsed.query)
        q_tab = (qs.get("tab_id") or [None])[0]
        q_sess = (qs.get("session_id") or [None])[0]
        q_scope = (qs.get("chat_scope") or [None])[0]
        banner_scope = q_scope or q_sess or q_tab
        paths = getattr(handler, "paths", None)
        if paths is not None and hasattr(coordinator_cls, "get_tab_registry"):
            reg = coordinator_cls.get_tab_registry(paths, bridge_cls=type(handler))
            started = reg.begin_timing()
            hb = (
                BridgeTabRegistry.extract_heartbeat_from_query(qs)
                if route == "/status"
                else {}
            )
            if route == "/status" and (hb or q_tab or q_sess or q_scope):
                meta = dict(hb)
                if q_tab is not None:
                    meta["tab_id"] = q_tab
                if q_sess:
                    meta["session_id"] = q_sess
                if q_scope:
                    meta["chat_scope"] = q_scope
                reg.update_heartbeat(meta)
            handler._tab_timing = {
                "method": str(method or "GET").upper(),
                "route": route,
                "started": started,
                "tab_id": q_tab,
                "session_id": q_sess,
                "chat_scope": q_scope,
                "heartbeat": hb,
            }
        return route, qs, banner_scope

    @classmethod
    def bindPostTimingBody(
        cls, handler: Any, body: Mapping[str, Any]
    ) -> Tuple[Optional[str], Optional[Any], Optional[str], Optional[str]]:
        """Bind POST provenance and optional heartbeat fields onto active timing."""
        req_sess = body.get("session_id") or body.get("origin_session_id")
        req_tab = (
            body.get("tab_id")
            if body.get("tab_id") is not None
            else body.get("origin_tab_id")
        )
        req_scope = body.get("chat_scope") or body.get("origin_chat_scope")
        banner_scope = WorkspacePaths.resolve_test_scope_id(
            req_scope, req_sess, req_tab
        )
        timing = getattr(handler, "_tab_timing", None)
        if isinstance(timing, dict):
            timing["session_id"] = req_sess
            timing["tab_id"] = req_tab
            timing["chat_scope"] = req_scope
            hb: Dict[str, Any] = {}
            for key in (
                "title",
                "sprint_id",
                "sprint_status",
                "batch_id",
                "page_state",
                "js_heap",
                "heap_mb",
            ):
                if key in body and body.get(key) is not None:
                    hb[key] = body.get(key)
            if hb:
                timing["heartbeat"] = hb
        return req_sess, req_tab, req_scope, banner_scope

    @classmethod
    def finishHttpTiming(
        cls, handler: Any, status_code: int, coordinator_cls: Any
    ) -> Optional[Dict[str, Any]]:
        """Record completed HTTP wall/CPU timing into BridgeTabRegistry."""
        timing = getattr(handler, "_tab_timing", None)
        if not isinstance(timing, dict):
            return None
        handler._tab_timing = None
        paths = getattr(handler, "paths", None)
        if paths is None or not hasattr(coordinator_cls, "get_tab_registry"):
            return None
        reg = coordinator_cls.get_tab_registry(paths, bridge_cls=type(handler))
        return reg.record_request(
            timing["method"],
            timing["route"],
            started_timing=timing.get("started"),
            tab_id=timing.get("tab_id"),
            session_id=timing.get("session_id"),
            chat_scope=timing.get("chat_scope"),
            status_code=int(status_code),
            heartbeat=timing.get("heartbeat") or None,
        )

    @classmethod
    def dispatchGetTabs(
        cls,
        handler: Any,
        route: str,
        qs: Mapping[str, List[str]],
        origin: str,
        coordinator_cls: Any,
    ) -> bool:
        """Dispatch GET /tabs through BridgeTabRegistry.handle_get_route."""
        if route != "/tabs":
            return False
        reg = coordinator_cls.get_tab_registry(
            handler.paths, bridge_cls=type(handler)
        )

        class _SendAdapter:
            def __init__(self, target: Any) -> None:
                self._target = target
                self.server = getattr(target, "server", None)

            def _send_json(
                self, status: int, payload: Dict[str, Any], origin: str = ""
            ) -> None:
                self._target._send_json(status, payload, origin)

        return BridgeTabRegistry.handle_get_route(
            _SendAdapter(handler), route, qs, origin=origin, registry=reg
        )

    @classmethod
    def applyLiveOverlay(
        cls,
        snap: Dict[str, Any],
        handler: Any,
        bridge_cls: Any,
        coordinator_cls: Any,
        cache: StatusSnapshotCache,
        eff_sess: Optional[str],
        raw_tab: Optional[Any],
        raw_slot: Optional[str],
        raw_scope: Optional[str],
    ) -> None:
        """Overlay lock-free in-memory active operations, quota, and watchdog."""
        _rl, _fg, _w, r_box, _pr = coordinator_cls._resolve_runtime_seams(bridge_cls)
        active_ops = coordinator_cls.get_active_operations(bridge_cls=bridge_cls)
        snap["active_operations"] = active_ops
        snap["active_operation"] = coordinator_cls.get_active_operation(
            bridge_cls=bridge_cls, session_id=eff_sess, tab_id=raw_tab
        )
        snap["quota_status"] = coordinator_cls.get_quota_status(
            bridge_cls=bridge_cls, account_slot=raw_slot, chat_scope=raw_scope
        )
        wd = coordinator_cls._resolve_watchdog(bridge_cls, handler=handler)
        snap.update(cls.collectDaemonTelemetry(handler, bridge_cls, r_box, wd))
        in_flight = cache.activeSummary()
        if len(active_ops) > int(in_flight.get("active_count") or 0):
            in_flight["active_count"] = len(active_ops)
        snap["in_flight"] = in_flight
        paths = getattr(handler, "paths", None)
        if paths is not None and hasattr(coordinator_cls, "get_tab_registry"):
            reg = coordinator_cls.get_tab_registry(paths, bridge_cls=bridge_cls)
            snap["tab_telemetry"] = reg.build_status_telemetry(
                tab_id=raw_tab, session_id=eff_sess, chat_scope=raw_scope
            )
