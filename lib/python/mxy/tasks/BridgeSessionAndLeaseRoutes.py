"""HTTP route collaborator for multi-session working-set sync and predictive file leases."""

import threading
from typing import Any, Dict, List, Optional, Tuple

from .ArchiveTurnStatusLookup import ArchiveTurnStatusLookup
from mxy.tasks.LeaseRegistry import LeaseRegistry
from mxy.tasks.WorkspacePaths import WorkspacePaths
from mxy.tasks.WorkspaceSessionBroker import WorkspaceSessionBroker


class BridgeSessionAndLeaseRoutes:
    """Serves /session-sync and /release-leases across WorkspaceSessionBroker & LeaseRegistry."""

    _STATE_LOCK = threading.Lock()
    _BROKERS: Dict[str, WorkspaceSessionBroker] = {}
    _LEASES: Dict[str, LeaseRegistry] = {}

    @classmethod
    def get_session_broker(
        cls, paths: WorkspacePaths, bridge_cls: Any = None
    ) -> WorkspaceSessionBroker:
        """Return singleton WorkspaceSessionBroker bound to paths.projects_root."""
        getter = getattr(bridge_cls, "_get_session_broker", None)
        if callable(getter):
            return getter(paths)
        root_key = str(paths.projects_root.resolve())
        with cls._STATE_LOCK:
            inst = cls._BROKERS.get(root_key)
            if inst is None:
                inst = WorkspaceSessionBroker(paths.with_scope(None))
                cls._BROKERS[root_key] = inst
            return inst

    @classmethod
    def get_lease_registry(cls, paths: WorkspacePaths, bridge_cls: Any = None) -> LeaseRegistry:
        """Return singleton LeaseRegistry bound to paths.projects_root."""
        getter = getattr(bridge_cls, "_get_lease_registry", None)
        if callable(getter):
            return getter(paths)
        root_key = str(paths.projects_root.resolve())
        with cls._STATE_LOCK:
            inst = cls._LEASES.get(root_key)
            if inst is None:
                inst = LeaseRegistry(paths.with_scope(None))
                cls._LEASES[root_key] = inst
            return inst

    @staticmethod
    def _as_clean_str_list(val: Any) -> Optional[List[str]]:
        """Normalize an optional JSON list into trimmed non-empty strings or None."""
        if not isinstance(val, list):
            return None
        return [str(x).strip() for x in val if isinstance(x, str) and str(x).strip()]

    @classmethod
    def execute_session_sync_request(
        cls, paths: WorkspacePaths, body: Dict[str, Any], bridge_cls: Any = None
    ) -> Tuple[int, Dict[str, Any]]:
        """Synchronize session Read/Write sets, compaction state, and file leases."""
        broker = cls.get_session_broker(paths, bridge_cls=bridge_cls)
        leases = cls.get_lease_registry(paths, bridge_cls=bridge_cls)
        req_sess = body.get("session_id") or body.get("origin_session_id")
        req_tab = body.get("tab_id") if body.get("tab_id") is not None else body.get("origin_tab_id")
        req_scope = body.get("chat_scope") or body.get("origin_chat_scope")
        sprint_id = str(body.get("sprint_id") or "").strip() or None
        batch_id = str(body.get("batch_id") or "").strip() or None
        status_str = str(body.get("status") or "").strip() or None
        raw_turn = body.get("turn_count")
        turn_cnt = int(raw_turn) if isinstance(raw_turn, int) and not isinstance(raw_turn, bool) else None
        raw_comp = body.get("compacted")
        compacted = raw_comp if isinstance(raw_comp, bool) else None
        raw_comp_t = body.get("compacted_at_turn")
        comp_turn = int(raw_comp_t) if isinstance(raw_comp_t, int) and not isinstance(raw_comp_t, bool) else None

        scope_str = str(req_scope) if req_scope is not None else None
        sess_snap = broker.sync_session(
            session_id=str(req_sess) if req_sess is not None else None,
            tab_id=req_tab,
            chat_scope=scope_str,
            sprint_id=sprint_id,
            turn_count=turn_cnt,
            compacted=compacted,
            compacted_at_turn=comp_turn,
            read_files=cls._as_clean_str_list(body.get("read_files")),
            planned_writes=cls._as_clean_str_list(body.get("planned_writes")),
            in_flight_writes=cls._as_clean_str_list(body.get("in_flight_writes")),
        )
        norm_sid = sess_snap["session_id"]

        done_files = cls._as_clean_str_list(body.get("completed_files"))
        if done_files:
            leases.release_files(norm_sid, done_files)

        exp_files = cls._as_clean_str_list(body.get("expected_files"))
        raw_ttl = body.get("ttl_sec")
        ttl_val = float(raw_ttl) if isinstance(raw_ttl, (int, float)) and not isinstance(raw_ttl, bool) else None
        lease_res: Optional[Dict[str, Any]] = None
        if exp_files is not None:
            lease_res = leases.acquire_or_renew(
                session_id=norm_sid, expected_files=exp_files, sprint_id=sprint_id,
                batch_id=batch_id, status=status_str or "RUNNING", ttl_sec=ttl_val,
                force=bool(body.get("force_lease", False)),
            )
        elif status_str:
            lease_res = leases.set_session_status(norm_sid, status_str, ttl_sec=ttl_val)

        archive_status = ArchiveTurnStatusLookup.lookupStatus(
            paths,
            chat_id=str(body.get("chat_id") or "").strip() or None,
            chat_scope=scope_str,
            account=str(body.get("account") or ""),
        )
        return 200, {
            "ok": True,
            "session": sess_snap,
            "lease": lease_res,
            "lease_conflicts": (lease_res.get("conflicts") or []) if lease_res else [],
            "broker_version": sess_snap["broker_version"],
            "lease_version": leases.get_status_summary()["lease_version"],
            "archived_turns": archive_status["archived_turns"],
            "saving_turns": archive_status["saving_turns"],
            "archive_status": archive_status,
        }

    @classmethod
    def execute_release_leases_request(
        cls, paths: WorkspacePaths, body: Dict[str, Any], bridge_cls: Any = None
    ) -> Tuple[int, Dict[str, Any]]:
        """Release completed file leases or reap all session state on tab close."""
        broker = cls.get_session_broker(paths, bridge_cls=bridge_cls)
        leases = cls.get_lease_registry(paths, bridge_cls=bridge_cls)
        req_sess = body.get("session_id") or body.get("origin_session_id")
        req_tab = body.get("tab_id") if body.get("tab_id") is not None else body.get("origin_tab_id")
        reason = str(body.get("reason") or "released").strip()
        file_list = cls._as_clean_str_list(body.get("files"))
        sess_arg = str(req_sess) if req_sess is not None else None

        if file_list:
            res = leases.release_files(sess_arg, file_list, tab_id=req_tab)
        else:
            res = leases.release_session(sess_arg, tab_id=req_tab, reason=reason)

        removed_session = False
        if bool(body.get("remove_session")) or reason == "tab_closed":
            removed_session = broker.remove_session(sess_arg, tab_id=req_tab)
        res["removed_session"] = removed_session
        res["broker_version"] = broker.get_status_summary()["broker_version"]
        return 200, res

    @classmethod
    def handle_post_route(
        cls, handler: Any, route: str, body: Dict[str, Any], origin: str
    ) -> bool:
        """Dispatch POST /session-sync and /release-leases routes."""
        bridge_cls = type(handler)
        if route == "/session-sync":
            fn = getattr(handler, "execute_session_sync_request", None)
            code, resp = (
                fn(handler.paths, body)
                if callable(fn)
                else cls.execute_session_sync_request(handler.paths, body, bridge_cls=bridge_cls)
            )
            handler._send_json(code, resp, origin)
            return True

        if route == "/release-leases":
            fn = getattr(handler, "execute_release_leases_request", None)
            code, resp = (
                fn(handler.paths, body)
                if callable(fn)
                else cls.execute_release_leases_request(handler.paths, body, bridge_cls=bridge_cls)
            )
            handler._send_json(code, resp, origin)
            return True

        return False
