"""Sandboxed localhost HTTP companion bridge (v1.13.5) for gemx auto-ingest, quarantine, probes, & sprints."""

import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple
from urllib.parse import parse_qs, urlparse

_COMMON_LIB_PYTHON = Path(__file__).resolve().parents[5] / "core" / "lib" / "python"
if _COMMON_LIB_PYTHON.is_dir() and str(_COMMON_LIB_PYTHON) not in sys.path:
    sys.path.insert(0, str(_COMMON_LIB_PYTHON))

from mxy.core.workspace.AtomicFileWriter import AtomicFileWriter  # noqa: E402
from mxy.core.workspace.VendorSyncEngine import VendorSyncEngine  # noqa: E402,F401
from mxy.tasks.BridgeDiagnosticsAndProbeRoutes import BridgeDiagnosticsAndProbeRoutes  # noqa: E402
from mxy.tasks.BridgeEmailService import BridgeEmailService  # noqa: E402
from mxy.tasks.BridgeIngestAndQuarantineRoutes import BridgeIngestAndQuarantineRoutes  # noqa: E402
from mxy.tasks.BridgePackAndWorkspaceRoutes import BridgePackAndWorkspaceRoutes  # noqa: E402
from mxy.tasks.BridgeRawFileService import BridgeRawFileService  # noqa: E402
from mxy.tasks.BridgeRuntimeCoordinator import BridgeRuntimeCoordinator  # noqa: E402
from mxy.tasks.BridgeSecurityGateInspector import BridgeSecurityGateInspector  # noqa: E402
from mxy.tasks.BridgeSprintAndSessionRoutes import BridgeSprintAndSessionRoutes  # noqa: E402
from mxy.tasks.BridgeWorkspaceCatalog import BridgeWorkspaceCatalog  # noqa: E402
from mxy.tasks.GeminiChatArchiveService import GeminiChatArchiveService  # noqa: E402
from mxy.tasks.IssueBundleRecorder import IssueBundleRecorder  # noqa: E402
from mxy.tasks.LeaseRegistry import LeaseRegistry  # noqa: E402
from mxy.tasks.ProbeRunner import ProbeRunner  # noqa: E402
from mxy.tasks.SeatbeltTestRunner import SeatbeltTestRunner  # noqa: E402
from mxy.tasks.SprintStateLedger import SprintStateLedger  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402
from mxy.tasks.WorkspaceSessionBroker import WorkspaceSessionBroker  # noqa: E402
from .BridgeStatusSnapshotBuilder import BridgeStatusSnapshotBuilder  # noqa: E402


class HodoBridgeHandler(BaseHTTPRequestHandler):
    """Serves /ping, /status, /workspace-files, /prompts, /test-output, /batch-preflight, /read-*, /pack, /archive-*, /ingest, /apply-quarantine, /run-tests, & /probe."""

    BRIDGE_VERSION = "1.13.63"
    STARTED_AT_NS: int = time.time_ns()
    _CODE_WATCHDOG: Optional[Any] = None
    DEFAULT_HOST = "127.0.0.1"
    DEFAULT_PORT = 8766
    CLIENT_HEADER = "X-WMC-Hodo-Client"
    SERVER_NAME = "ChelaX Server"
    CLIENT_HEADER_NAMES = BridgeSecurityGateInspector.CLIENT_HEADER_NAMES
    EXPECTED_CLIENT_PREFIX = "gemx"
    MAX_POST_BYTES = 16 * 1024 * 1024
    MAX_READ_FILE_BYTES = BridgeWorkspaceCatalog.MAX_READ_FILE_BYTES
    MAX_READ_SINGLE_FILE_BYTES = BridgePackAndWorkspaceRoutes.MAX_READ_SINGLE_FILE_BYTES
    MAX_READ_BATCH_BYTES = BridgePackAndWorkspaceRoutes.MAX_READ_BATCH_BYTES
    DOWNLOADS_PACK_MAX_AGE_DAYS = BridgeWorkspaceCatalog.DOWNLOADS_PACK_MAX_AGE_DAYS
    MAX_DOWNLOADS_PACKS = BridgeWorkspaceCatalog.MAX_DOWNLOADS_PACKS
    ALLOWED_ORIGINS = ("https://gemini.google.com",)
    SILENT_POLL_ROUTES = frozenset({"/ping", "/status", "/tabs"})
    NON_STALE_TRIGGER_DOC_NAMES: Set[str] = BridgeWorkspaceCatalog.NON_STALE_TRIGGER_DOC_NAMES
    BINARY_EXTENSIONS: Set[str] = BridgePackAndWorkspaceRoutes.BINARY_EXTENSIONS
    BINARY_MIME_MAP: Dict[str, str] = BridgePackAndWorkspaceRoutes.BINARY_MIME_MAP
    KNOWN_MULTI_PROJECT_BASENAMES: Set[str] = BridgePackAndWorkspaceRoutes.KNOWN_MULTI_PROJECT_BASENAMES
    PROTECTED_CONTROL_PLANE_RELS: Set[str] = BridgeSecurityGateInspector.PROTECTED_CONTROL_PLANE_RELS

    _INGEST_LOCK = threading.Lock()
    _BUNDLE_LOCK = threading.Lock()
    _LAUNCH_LOCK = threading.Lock()
    _CACHE_LOCK = threading.Lock()
    _REQ_COUNTER_LOCK = threading.Lock()
    _SHA_CACHE: Dict[str, Tuple[int, int, str]] = {}
    _MANIFEST_CACHE: Dict[str, Tuple[int, int, List[Dict[str, Any]]]] = {}
    _PROBE_RUNNERS: Dict[str, ProbeRunner] = {}

    paths: WorkspacePaths
    verbose: bool = False
    downloads_dir: Optional[Path] = None

    _FIFO_GUARD = threading.Lock()
    _FIFO_WAITERS: List[threading.Event] = []
    _BRIDGE_RUNTIME_BOX: Dict[str, Any] = {"fifo_busy": False, "active_op": None, "_REQ_SEQ": 0}

    last_ingest_mono: Optional[float] = None

    @classmethod
    def execute_count_tokens_request(cls, paths: WorkspacePaths, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
        """Count Gemini tokens via BridgePackAndWorkspaceRoutes and GeminiTokenCounter."""
        return BridgePackAndWorkspaceRoutes.execute_count_tokens_request(paths, body)

    @classmethod
    def execute_batch_preflight_request(cls, paths: WorkspacePaths, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
        """Compute sub-40ms OO headroom, PATCH/FILE mode, and impacted tests for batch files."""
        from mxy.tasks.BridgeBatchPreflightInspector import BridgeBatchPreflightInspector

        return BridgeBatchPreflightInspector.execute_request(paths, body)

    @staticmethod
    def _make_sprint_ledger(paths: WorkspacePaths) -> SprintStateLedger:
        """Instantiate SprintStateLedger bound to paths."""
        return BridgeRuntimeCoordinator.make_sprint_ledger(paths)

    @staticmethod
    def _make_issue_recorder(paths: WorkspacePaths) -> IssueBundleRecorder:
        """Instantiate IssueBundleRecorder bound to paths."""
        return BridgeRuntimeCoordinator.make_issue_recorder(paths)

    @classmethod
    def _get_session_broker(cls, paths: WorkspacePaths) -> WorkspaceSessionBroker:
        """Return singleton WorkspaceSessionBroker bound to paths.projects_root."""
        return BridgeRuntimeCoordinator.get_session_broker(paths, bridge_cls=cls)

    @classmethod
    def _get_lease_registry(cls, paths: WorkspacePaths) -> LeaseRegistry:
        """Return singleton LeaseRegistry bound to paths.projects_root."""
        return BridgeRuntimeCoordinator.get_lease_registry(paths, bridge_cls=cls)

    @classmethod
    def _get_probe_runner(cls, paths: WorkspacePaths, allow_unsandboxed_fallback: bool = False) -> ProbeRunner:
        """Return cached ProbeRunner per workspace root so allowlist mtime hot-reload persists."""
        return BridgeRuntimeCoordinator.get_probe_runner(paths, allow_unsandboxed_fallback=allow_unsandboxed_fallback, bridge_cls=cls)

    @classmethod
    def _resolve_session_and_scope(cls, paths: WorkspacePaths, session_id: Optional[str] = None, tab_id: Optional[Any] = None) -> Tuple[Optional[str], Optional[str]]:
        """Normalize optional session_id and tab_id into (session_id, shard_scope_id)."""
        return BridgeRuntimeCoordinator.resolve_session_and_scope(paths, session_id, tab_id)

    @classmethod
    def _extract_traceback_slices(cls, paths: WorkspacePaths, ok_flag: bool, raw_output: str) -> List[Dict[str, Any]]:
        """Extract deduplicated failing symbol slices when unit tests fail."""
        return BridgeRuntimeCoordinator.extract_traceback_slices(paths, ok_flag, raw_output)

    @staticmethod
    def _write_json_atomic(target_path: Path, payload: Any) -> None:
        """Write indented UTF-8 JSON atomically via AtomicFileWriter."""
        AtomicFileWriter.write_json_atomic(target_path, payload, indent=2)

    @classmethod
    def _enter_mutation_fifo(cls, route: str, session_id: Optional[str] = None) -> int:
        """Acquire unified /ingest, /apply-quarantine, and /run-tests mutex in FIFO order."""
        return BridgeRuntimeCoordinator.enter_mutation_fifo(route, session_id, bridge_cls=cls)

    @classmethod
    def _exit_mutation_fifo(cls) -> None:
        """Release unified mutation/test mutex to the next FIFO waiter."""
        BridgeRuntimeCoordinator.exit_mutation_fifo(bridge_cls=cls)

    @classmethod
    def _set_active_operation(
        cls, route: str, phase: str, session_id: Optional[str] = None, tab_id: Optional[Any] = None,
        started_at_iso: Optional[str] = None, started_at_epoch: Optional[float] = None, mono_start: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Publish lock-free immutable active_operation snapshot read by GET /status."""
        return BridgeRuntimeCoordinator.set_active_operation(
            route, phase, session_id=session_id, tab_id=tab_id,
            started_at_iso=started_at_iso, started_at_epoch=started_at_epoch, mono_start=mono_start, bridge_cls=cls,
        )

    @classmethod
    def _clear_active_operation(cls) -> None:
        """Clear active_operation once the serialized mutation or test route finishes."""
        BridgeRuntimeCoordinator.clear_active_operation(bridge_cls=cls)

    @classmethod
    def _get_active_operation(cls) -> Optional[Dict[str, Any]]:
        """Read current active_operation snapshot completely lock-free for GET /status."""
        return BridgeRuntimeCoordinator.get_active_operation(bridge_cls=cls)

    @classmethod
    def _next_request_seq(cls) -> int:
        """Increment and return monotonic HTTP request sequence counter."""
        with cls._REQ_COUNTER_LOCK:
            seq = int(cls._BRIDGE_RUNTIME_BOX.get("_REQ_SEQ", 0)) + 1
            cls._BRIDGE_RUNTIME_BOX["_REQ_SEQ"] = seq
            return seq

    @staticmethod
    def _summarize_response_payload(route: str, status_code: int, payload: Dict[str, Any]) -> str:
        """Format a concise single-line response outcome tag for DONE banners."""
        if status_code >= 400 or payload.get("ok") is False:
            err_line = str(payload.get("error") or payload.get("overall_tier") or "error")
            return f"err={err_line.splitlines()[0][:56]}"
        if route == "/run-tests":
            tr = payload.get("test_result") or {}
            return f"{'PASS' if tr.get('ok') else 'FAIL'} {len(tr.get('projects') or [])}p"
        if route in ("/ingest", "/apply-quarantine"):
            return f"written={len(payload.get('written_files') or [])}"
        if route == "/pack":
            return f"specs={len(payload.get('file_specs') or [])}"
        if route in ("/read-files", "/workspace-files", "/batch-preflight"):
            return f"files={len(payload.get('files') or [])}"
        if route == "/probe":
            return f"steps={len(payload.get('results') or [])}"
        if route == "/capabilities":
            sibs = payload.get("siblings") or {}
            return f"siblings={sum(1 for v in sibs.values() if isinstance(v, dict) and v.get('installed'))}/{len(sibs)}"
        return "ok"

    def _begin_request_banner(self, method: str, route: str, scope_hint: Optional[str] = None, emit_banners: bool = True) -> None:
        """Start an a..Z| request scope for non-poll HTTP routes."""
        from mxy.tasks.BridgeRequestLogFormatter import BridgeRequestLogFormatter

        if route in self.SILENT_POLL_ROUTES:
            self._active_req_ctx = None
            return
        self._next_request_seq()
        scope_lbl = WorkspacePaths.sanitize_scope_id(scope_hint) or "local"
        ctx = BridgeRequestLogFormatter.begin_scope(f"{method} {route}", detail=f"scope={scope_lbl}", emit_banners=emit_banners, inherit_existing=False, bind_context=True)
        ctx.update({"method": method, "route": route})
        self._active_req_ctx = ctx

    @staticmethod
    def compute_sha12_text(text: str) -> str:
        """Compute 12-char lowercase hex SHA-256 matching ProjectBundler manifest digests."""
        return BridgeWorkspaceCatalog.compute_sha12_text(text)

    @classmethod
    def parse_bundle_manifest_entries(cls, raw_text: str, paths: Optional[WorkspacePaths] = None) -> List[Dict[str, Any]]:
        """Extract constituent file entries from a METACLAW bundle or pack header."""
        return BridgeWorkspaceCatalog.parse_bundle_manifest_entries(raw_text, paths=paths, bridge_cls=cls)

    @classmethod
    def inspect_high_risk_operations(
        cls, paths: WorkspacePaths, blocks: Dict[str, Any], authorized_control_plane_files: Optional[Iterable[str]] = None
    ) -> List[Dict[str, str]]:
        """Return list of unauthorized control-plane or high-risk code findings across FILE/FILE_PART/PATCH."""
        return BridgeSecurityGateInspector.inspect_high_risk_operations(
            paths, blocks, authorized_control_plane_files=authorized_control_plane_files
        )

    @classmethod
    def load_canonical_prompts(cls, paths: WorkspacePaths) -> Dict[str, Any]:
        """Load canonical config/prompts/*.md templates via shared PromptLoader."""
        return BridgeWorkspaceCatalog.load_canonical_prompts(paths)

    @classmethod
    def load_prompt_registry_response(
        cls, paths: WorkspacePaths, query_params: Optional[Dict[str, List[str]]] = None
    ) -> Tuple[int, Dict[str, Any]]:
        """Load ProjectPromptRegistry snapshot for GET /prompt-registry."""
        return BridgeWorkspaceCatalog.load_prompt_registry_response(paths, query_params)

    @classmethod
    def ensure_fresh_project_bundles(
        cls, paths: WorkspacePaths, project_names: Optional[Iterable[str]] = None, refresh_workspace_inventory: bool = True
    ) -> List[str]:
        """Auto-rebuild stale project bundles and ensure persisted inventories."""
        return BridgeWorkspaceCatalog.ensure_fresh_project_bundles(
            paths, project_names=project_names, refresh_workspace_inventory=refresh_workspace_inventory, bridge_cls=cls
        )

    @classmethod
    def list_workspace_files(cls, paths: WorkspacePaths, downloads_dir: Optional[Path] = None) -> List[Dict[str, Any]]:
        """Collect bundles, inventories, governance docs, configs, RFQ specs, chats, and packs."""
        items = BridgeWorkspaceCatalog.list_workspace_files(paths, downloads_dir=downloads_dir, bridge_cls=cls)
        return [f for f in items if not BridgeSecurityGateInspector.is_exec_auth_token_path(f.get("rel_path") or f.get("name"))]

    @classmethod
    def execute_pack_request(
        cls, paths: WorkspacePaths, raw_files: Any, mode: str = "auto", pack_name: Optional[Any] = None, verbose: Optional[bool] = None
    ) -> Tuple[int, Dict[str, Any]]:
        """Expand shorthands, refresh bundles, and pack or return disambiguated file_specs."""
        cand = raw_files if isinstance(raw_files, (list, tuple, set)) else ([raw_files] if raw_files else [])
        if any(BridgeSecurityGateInspector.is_exec_auth_token_path(f) for f in cand) or BridgeSecurityGateInspector.is_exec_auth_token_path(pack_name):
            return 403, {"ok": False, "error": "Forbidden: .exec_auth_token cannot be packed."}
        return BridgePackAndWorkspaceRoutes.execute_pack_request(
            paths, raw_files=raw_files, mode=mode, pack_name=pack_name, verbose=verbose, bridge_cls=cls
        )

    @classmethod
    def read_last_test_status(
        cls, paths: WorkspacePaths, include_output: bool = False,
        session_id: Optional[str] = None, tab_id: Optional[Any] = None, chat_scope: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Load sharded or unscoped last_test_run.json, optional output, and traceback_slices."""
        return BridgeDiagnosticsAndProbeRoutes.read_last_test_status(
            paths, include_output=include_output, session_id=session_id,
            tab_id=tab_id, chat_scope=chat_scope, bridge_cls=cls,
        )

    @classmethod
    def check_base_hash_conflicts(cls, file_entries: List[Tuple[str, Path, str]], base_hashes: Dict[str, str]) -> List[Dict[str, str]]:
        """Detect files modified externally since the chat bundle was uploaded."""
        return BridgeSecurityGateInspector.check_base_hash_conflicts(file_entries, base_hashes)

    @classmethod
    def run_tests_for_projects(
        cls, paths: WorkspacePaths, target_projects: Optional[Sequence[str]] = None, verbose: Optional[bool] = None,
        all_projects: bool = False, run_static_checks: bool = True, use_sandbox: bool = True, include_output: bool = False,
        origin_session_id: Optional[str] = None, origin_tab_id: Optional[Any] = None, origin_chat_scope: Optional[str] = None,
        changed_files: Optional[Sequence[str]] = None,
    ) -> Dict[str, Any]:
        """Execute jailed unit tests, persist logs, and extract slices."""
        proxy_cls = type("_DiagBridgeProxy", (cls,), {"SeatbeltTestRunner": getattr(cls, "SeatbeltTestRunner", SeatbeltTestRunner)})
        extra_kw = {"changed_files": changed_files} if changed_files is not None else {}
        return BridgeDiagnosticsAndProbeRoutes.run_tests_for_projects(paths, target_projects=target_projects, verbose=verbose, all_projects=all_projects, run_static_checks=run_static_checks, use_sandbox=use_sandbox, include_output=include_output, origin_session_id=origin_session_id, origin_tab_id=origin_tab_id, origin_chat_scope=origin_chat_scope, bridge_cls=proxy_cls, **extra_kw)

    @classmethod
    def execute_run_tests_request(
        cls, paths: WorkspacePaths, raw_projects: Any = None, all_projects: bool = False, run_static_checks: bool = True,
        include_output: bool = False, verbose: Optional[bool] = None, origin_session_id: Optional[str] = None,
        origin_tab_id: Optional[Any] = None, origin_chat_scope: Optional[str] = None, sprint_id: Optional[str] = None, changed_files: Any = None,
    ) -> Tuple[int, Dict[str, Any]]:
        """Serialize POST /run-tests under FIFO mutex and run tests."""
        extra_kw = {"changed_files": changed_files} if changed_files is not None else {}
        return BridgeRuntimeCoordinator._run_tracked_activity(cls, "run-tests", lambda: BridgeDiagnosticsAndProbeRoutes.execute_run_tests_request(paths, raw_projects=raw_projects, all_projects=all_projects, run_static_checks=run_static_checks, include_output=include_output, verbose=verbose, origin_session_id=origin_session_id, origin_tab_id=origin_tab_id, origin_chat_scope=origin_chat_scope, sprint_id=sprint_id, bridge_cls=cls, **extra_kw))

    @classmethod
    def execute_ack_test_run(
        cls, paths: WorkspacePaths, mtime: Optional[Any] = None, session_id: Optional[str] = None,
        tab_id: Optional[Any] = None, chat_scope: Optional[str] = None,
    ) -> Tuple[int, Dict[str, Any]]:
        """Mark sharded and matching root last_test_run.json acknowledged without mutating log mtime."""
        return BridgeDiagnosticsAndProbeRoutes.execute_ack_test_run(
            paths, mtime=mtime, session_id=session_id, tab_id=tab_id, chat_scope=chat_scope, bridge_cls=cls
        )

    @classmethod
    def execute_ui_snapshot_request(cls, paths: WorkspacePaths, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
        """Persist a sanitized <= 16 KB UI anomaly snapshot via IssueBundleRecorder."""
        return BridgeDiagnosticsAndProbeRoutes.execute_ui_snapshot_request(paths, body, bridge_cls=cls)

    @classmethod
    def execute_report_issue_request(cls, paths: WorkspacePaths, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
        """Record a black-box diagnostic issue bundle + LATEST_ISSUE.txt via IssueBundleRecorder."""
        return BridgeDiagnosticsAndProbeRoutes.execute_report_issue_request(paths, body, bridge_cls=cls)

    @classmethod
    def execute_sprint_ledger_request(cls, paths: WorkspacePaths, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
        """Execute headless SprintStateLedger queries and mutations for GemX and OpenClaw."""
        return BridgeSprintAndSessionRoutes.execute_sprint_ledger_request(paths, body, bridge_cls=cls)

    @classmethod
    def peek_pending_sprint_launch(cls, paths: WorkspacePaths) -> Optional[Dict[str, Any]]:
        """Return lightweight metadata for pending_sprint_launch.json without claiming it."""
        return BridgeSprintAndSessionRoutes.peek_pending_sprint_launch(paths, bridge_cls=cls)

    @classmethod
    def execute_read_files_request(
        cls, paths: WorkspacePaths, raw_files: Any = None, raw_text: Optional[str] = None, verbose: Optional[bool] = None
    ) -> Tuple[int, Dict[str, Any]]:
        """Validate 1..12 safe workspace paths or #Symbol slices and return redacted contents."""
        cand = raw_files if isinstance(raw_files, (list, tuple, set)) else ([raw_files] if raw_files else [])
        if any(BridgeSecurityGateInspector.is_exec_auth_token_path(str(f).split("#")[0]) for f in cand) or (raw_text and ".exec_auth_token" in str(raw_text)):
            return 403, {"ok": False, "error": "Forbidden: .exec_auth_token cannot be read."}
        return BridgePackAndWorkspaceRoutes.execute_read_files_request(
            paths, raw_files=raw_files, raw_text=raw_text, verbose=verbose, bridge_cls=cls
        )

    @classmethod
    def execute_claim_sprint_launch(
        cls, paths: WorkspacePaths, expected_launch_id: Optional[str] = None, verbose: Optional[bool] = None
    ) -> Tuple[int, Dict[str, Any]]:
        """Atomically claim and remove tasks/data/pending_sprint_launch.json for one caller."""
        return BridgeSprintAndSessionRoutes.execute_claim_sprint_launch(
            paths, expected_launch_id=expected_launch_id, verbose=verbose, bridge_cls=cls
        )

    @classmethod
    def execute_complete_sprint(
        cls, paths: WorkspacePaths, sprint_id: str = "", title: str = "", manual_actions: Any = None,
        completed_batches: Any = None, verbose: Optional[bool] = None,
    ) -> Tuple[int, Dict[str, Any]]:
        """Persist post-sprint manual action checklist to tasks/data/LAST_SPRINT_ACTIONS.md."""
        return BridgeSprintAndSessionRoutes.execute_complete_sprint(
            paths, sprint_id=sprint_id, title=title, manual_actions=manual_actions,
            completed_batches=completed_batches, verbose=verbose, bridge_cls=cls,
        )

    @classmethod
    def execute_reconcile_sprint(
        cls, paths: WorkspacePaths, sprint_id: Any = "", started_at_epoch: Any = 0.0, expected_files: Any = None,
        verbose: Optional[bool] = None, session_id: Optional[str] = None, tab_id: Optional[Any] = None, chat_scope: Optional[str] = None,
    ) -> Tuple[int, Dict[str, Any]]:
        """Reconcile sprint expected_files, parts, and ledger hashes."""
        return BridgeSprintAndSessionRoutes.execute_reconcile_sprint(paths, sprint_id=sprint_id, started_at_epoch=started_at_epoch, expected_files=expected_files, verbose=verbose, session_id=session_id, tab_id=tab_id, chat_scope=chat_scope, bridge_cls=cls)

    @classmethod
    def execute_probe_request(
        cls, paths: WorkspacePaths, raw_text: str, allow_non_allowlist: bool = False, allow_catastrophic: bool = False,
        approved_commands: Optional[Dict[int, str]] = None, human_responses: Optional[Dict[int, str]] = None,
        use_sandbox: bool = True, gear_tag: str = "[HIGH]", probe_round: Optional[int] = None,
        max_rounds: int = ProbeRunner.DEFAULT_MAX_ROUNDS, verbose: Optional[bool] = None, allow_unsandboxed_fallback: bool = False,
    ) -> Tuple[int, Dict[str, Any]]:
        """Parse and execute a [PROBE] payload via ProbeRunner."""
        return BridgeDiagnosticsAndProbeRoutes.execute_probe_request(paths, raw_text=raw_text, allow_non_allowlist=allow_non_allowlist, allow_catastrophic=allow_catastrophic, approved_commands=approved_commands, human_responses=human_responses, use_sandbox=use_sandbox, gear_tag=gear_tag, probe_round=probe_round, max_rounds=max_rounds, verbose=verbose, allow_unsandboxed_fallback=allow_unsandboxed_fallback, bridge_cls=cls)

    @classmethod
    def execute_session_sync_request(cls, paths: WorkspacePaths, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
        """Synchronize session Read/Write sets, compaction state, and file leases."""
        return BridgeSprintAndSessionRoutes.execute_session_sync_request(paths, body, bridge_cls=cls)

    @classmethod
    def execute_release_leases_request(cls, paths: WorkspacePaths, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
        """Release completed file leases or reap all session state on tab close."""
        return BridgeSprintAndSessionRoutes.execute_release_leases_request(paths, body, bridge_cls=cls)

    @classmethod
    def execute_ingest(
        cls, paths: WorkspacePaths, raw_text: str, source_label: str = "chatx-bridge",
        base_hashes: Optional[Dict[str, str]] = None, force_overwrite: bool = False, allow_high_risk: bool = False,
        authorized_control_plane_files: Optional[Iterable[str]] = None, merge_quarantine: bool = False,
        sync_common_targets: Optional[Sequence[str]] = None, run_tests: bool = False, stage_drafts: bool = False,
        verbose: Optional[bool] = None, origin_session_id: Optional[str] = None, origin_tab_id: Optional[Any] = None,
        origin_chat_scope: Optional[str] = None, symbol_base_hashes: Optional[Dict[str, str]] = None, sprint_id: Optional[str] = None,
    ) -> Tuple[int, Dict[str, Any]]:
        """Serialize /ingest via FIFO mutex, gate, and apply Mode B."""
        from mxy.tasks.DaemonLogRotator import DaemonLogRotator
        try:
            return BridgeRuntimeCoordinator._run_tracked_activity(cls, "ingest", lambda: BridgeIngestAndQuarantineRoutes.execute_ingest(paths, raw_text=raw_text, source_label=source_label, base_hashes=base_hashes, force_overwrite=force_overwrite, allow_high_risk=allow_high_risk, authorized_control_plane_files=authorized_control_plane_files, merge_quarantine=merge_quarantine, sync_common_targets=sync_common_targets, run_tests=run_tests, stage_drafts=stage_drafts, verbose=verbose, origin_session_id=origin_session_id, origin_tab_id=origin_tab_id, origin_chat_scope=origin_chat_scope, symbol_base_hashes=symbol_base_hashes, sprint_id=sprint_id, bridge_cls=cls))
        finally:
            DaemonLogRotator.recordIngestActivity(cls)

    @classmethod
    def execute_apply_quarantine(
        cls, paths: WorkspacePaths, source_label: str = "gemx-quarantine", base_hashes: Optional[Dict[str, str]] = None,
        force_overwrite: bool = False, allow_high_risk: bool = False, authorized_control_plane_files: Optional[Iterable[str]] = None,
        sync_common_targets: Optional[Sequence[str]] = None, run_tests: bool = False, stage_drafts: bool = False,
        verbose: Optional[bool] = None, origin_session_id: Optional[str] = None, origin_tab_id: Optional[Any] = None,
        origin_chat_scope: Optional[str] = None, sprint_id: Optional[str] = None,
    ) -> Tuple[int, Dict[str, Any]]:
        """Serialize /apply-quarantine, validate shard, and promote."""
        from mxy.tasks.DaemonLogRotator import DaemonLogRotator

        try:
            return BridgeIngestAndQuarantineRoutes.execute_apply_quarantine(paths, source_label=source_label, base_hashes=base_hashes, force_overwrite=force_overwrite, allow_high_risk=allow_high_risk, authorized_control_plane_files=authorized_control_plane_files, sync_common_targets=sync_common_targets, run_tests=run_tests, stage_drafts=stage_drafts, verbose=verbose, origin_session_id=origin_session_id, origin_tab_id=origin_tab_id, origin_chat_scope=origin_chat_scope, sprint_id=sprint_id, bridge_cls=cls)
        finally:
            DaemonLogRotator.recordIngestActivity(cls)

    @classmethod
    def execute_open_in_emacs(cls, paths: WorkspacePaths, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
        """Validate workspace containment and launch non-blocking emacsclient via BridgeIngestAndQuarantineRoutes."""
        return BridgeIngestAndQuarantineRoutes.execute_open_in_emacs(paths, body)

    @classmethod
    def create_server(
        cls, paths: WorkspacePaths, host: str = DEFAULT_HOST, port: int = DEFAULT_PORT,
        verbose: bool = False, downloads_dir: Optional[Path] = None,
    ) -> ThreadingHTTPServer:
        """Instantiate a ThreadingHTTPServer bound to WorkspacePaths on 127.0.0.1."""
        resolved_dl = Path(downloads_dir).expanduser().resolve() if downloads_dir is not None else None
        bound_cls = type("BoundHodoBridgeHandler", (cls,), {"paths": paths, "verbose": bool(verbose), "downloads_dir": resolved_dl})
        BridgeRuntimeCoordinator._bind_status_cache(bound_cls, paths)
        return ThreadingHTTPServer((host, port), bound_cls)

    @classmethod
    def serve_forever(
        cls, paths: WorkspacePaths, host: str = DEFAULT_HOST, port: int = DEFAULT_PORT,
        verbose: bool = False, downloads_dir: Optional[Path] = None,
    ) -> None:
        """Run the localhost ChelaX Server HTTP companion daemon and stdin REPL."""
        from mxy.tasks.BridgeInteractiveRepl import BridgeInteractiveRepl
        from mxy.tasks.BridgeRequestLogFormatter import BridgeRequestLogFormatter

        paths.ensure_dirs()
        BridgeRequestLogFormatter.install_stdout()
        effective_dl = Path(downloads_dir).expanduser().resolve() if downloads_dir is not None else (Path.home() / "Downloads").resolve()
        srv = cls.create_server(paths, host=host, port=port, verbose=verbose, downloads_dir=effective_dl)
        repl = BridgeInteractiveRepl(paths, bridge_cls=cls)
        repl.start()
        verb_note = ", verbose=on" if verbose else ""
        print(f"[{cls.SERVER_NAME} v{cls.BRIDGE_VERSION}] Listening on http://{host}:{port} (root={paths.projects_root}, domain={paths.domain_project}{verb_note})", flush=True)
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            print(f"\n[{cls.SERVER_NAME}] Shutting down cleanly.")
        finally:
            repl.stop()
            srv.server_close()

    def log_message(self, format: str, *args: Any) -> None:
        """Suppress noisy per-poll HTTP access logs on stderr."""
        return

    def _is_origin_allowed(self) -> Tuple[bool, str]:
        """Validate Origin request header against Gemini and unpacked MV3 origins."""
        origin = str(self.headers.get("Origin") or "").strip()
        if not origin:
            return True, ""
        if origin in self.ALLOWED_ORIGINS or origin.startswith("chrome-extension://"):
            return True, origin
        return False, origin

    def _send_cors_headers(self, allow_origin: str) -> None:
        """Emit CORS response headers when an allowed Origin is present."""
        if allow_origin:
            self.send_header("Access-Control-Allow-Origin", allow_origin)
            self.send_header("Vary", "Origin")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", ", ".join(("Content-Type", *self.CLIENT_HEADER_NAMES)))

    def _send_json(self, status_code: int, payload: Dict[str, Any], allow_origin: str = "") -> None:
        """Serialize UTF-8 JSON, write response, and close request scope."""
        from mxy.tasks.BridgeRequestLogFormatter import BridgeRequestLogFormatter
        from mxy.tasks.DaemonLogRotator import DaemonLogRotator

        raw = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
        client_aborted = False
        try:
            self.send_response(status_code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self._send_cors_headers(allow_origin)
            self.end_headers()
            self.wfile.write(raw)
        except (BrokenPipeError, ConnectionResetError):
            client_aborted = True
        finally:
            BridgeStatusSnapshotBuilder.finishHttpTiming(self, status_code, BridgeRuntimeCoordinator)
            ctx = getattr(self, "_active_req_ctx", None)
            if isinstance(ctx, dict) and str(ctx.get("route") or "") in ("/ingest", "/apply-quarantine"):
                DaemonLogRotator.recordIngestActivity(type(self))
            if isinstance(ctx, dict) and not ctx.get("done"):
                summary = self._summarize_response_payload(str(ctx.get("route") or "/"), status_code, payload)
                summary = f"{summary}, client_disconnected" if client_aborted else summary
                if "letter" in ctx and "stream" in ctx:
                    BridgeRequestLogFormatter.end_scope(ctx, status=str(status_code), detail=summary)
                else:
                    ctx["done"], seq = True, max(1, int(ctx.get("seq") or 1))
                    dur = max(0.0, time.monotonic() - float(ctx.get("t0") or time.monotonic()))
                    act = f"{ctx.get('method', 'POST')} {ctx.get('route', '/')} -> {status_code}"
                    print(BridgeRequestLogFormatter.format_banner("DONE", seq, BridgeRequestLogFormatter.slot_for_seq(seq), act, detail=summary, duration_sec=dur), flush=True)

    def _read_json_body(self) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        """Read and validate a bounded JSON object POST body."""
        length = int(self.headers.get("Content-Length") or "0")
        if length <= 0:
            return {}, None
        if length > self.MAX_POST_BYTES:
            return None, f"Payload exceeds {self.MAX_POST_BYTES} byte limit."
        raw = self.rfile.read(length).decode("utf-8", errors="replace")
        try:
            parsed = json.loads(raw)
            return (parsed, None) if isinstance(parsed, dict) else (None, "JSON request body must be an object.")
        except json.JSONDecodeError as exc:
            return None, f"Invalid JSON request body: {exc}"

    def _build_status_payload(self, qs: Dict[str, List[str]], active_ver: Optional[int] = None) -> Dict[str, Any]:
        """Assemble lock-free GET /status response snapshot scoped to caller query params."""
        snap = BridgeRuntimeCoordinator.build_status_payload(self, qs, active_ver)
        snap.setdefault("started_at_ns", int(self.STARTED_AT_NS))
        return snap

    def do_OPTIONS(self) -> None:
        """Handle CORS preflight OPTIONS requests."""
        allowed, origin = self._is_origin_allowed()
        if not allowed:
            self._send_json(403, {"ok": False, "error": f"Forbidden Origin: {origin}"})
            return
        try:
            self.send_response(204)
            self._send_cors_headers(origin)
            self.end_headers()
        except (BrokenPipeError, ConnectionResetError):
            return

    def do_GET(self) -> None:
        """Serve /ping, /status, /tabs, /capabilities, /raw-file, and GET routes."""
        from mxy.tasks.CapabilityDiscoveryService import CapabilityDiscoveryService
        from mxy.tasks.BridgePromptsCatalogRoute import BridgePromptsCatalogRoute
        route, qs, q_scope = BridgeStatusSnapshotBuilder.beginHttpTiming(self, "GET", self.path, BridgeRuntimeCoordinator)
        allowed, origin = self._is_origin_allowed()
        if not allowed:
            self._begin_request_banner("GET", route, q_scope)
            self._send_json(403, {"ok": False, "error": f"Forbidden Origin: {origin}"})
            return
        self.workspace_paths = self.paths
        if BridgeRawFileService.handle_get_route(self, route, qs, origin=origin, bridge_cls=type(self)):
            BridgeStatusSnapshotBuilder.finishHttpTiming(self, 200, BridgeRuntimeCoordinator)
            return
        if route == "/status":
            self._send_json(200, self._build_status_payload(qs, None), origin)
            return
        if BridgeStatusSnapshotBuilder.dispatchGetTabs(self, route, qs, origin, BridgeRuntimeCoordinator):
            return
        ver = self.paths.detect_active_version()
        if route == "/ping":
            ping_body = {"ok": True, "service": "hodo-bridge", "server_name": self.SERVER_NAME, "version": self.BRIDGE_VERSION, "project": self.paths.domain_project, "active_version": ver, "verbose": bool(self.verbose), "started_at_ns": int(self.STARTED_AT_NS)}
            self._send_json(200, ping_body, origin)
            return
        self._begin_request_banner("GET", route, q_scope)
        if route == "/capabilities":
            self._send_json(*CapabilityDiscoveryService.execute_request(self.paths, bridge_version=self.BRIDGE_VERSION), origin)
            return
        if BridgeEmailService.handle_get_route(self, route, qs, origin=origin) or BridgePromptsCatalogRoute.handle_get_route(self, route, qs, origin=origin) or BridgePackAndWorkspaceRoutes.handle_get_route(self, route, qs, origin, ver) or BridgeDiagnosticsAndProbeRoutes.handle_get_route(self, route, origin, query_params=qs):
            return
        self._send_json(404, {"ok": False, "error": f"Unknown endpoint: {route}"}, origin)

    def do_POST(self) -> None:
        """Serve /ingest, /probe, /run-tests, queues, and POST routes."""
        route, _qs, _sc = BridgeStatusSnapshotBuilder.beginHttpTiming(self, "POST", self.path, BridgeRuntimeCoordinator)
        allowed, origin = self._is_origin_allowed()
        if not allowed:
            self._begin_request_banner("POST", route, None)
            self._send_json(403, {"ok": False, "error": f"Forbidden Origin: {origin}"})
            return
        ok_cli, cli_detail = BridgeSecurityGateInspector.validate_client_header(self.headers)
        if not ok_cli:
            self._begin_request_banner("POST", route, None)
            self._send_json(403, {"ok": False, "error": cli_detail}, origin)
            return
        body, err = self._read_json_body()
        if err is not None or body is None:
            self._begin_request_banner("POST", route, None)
            self._send_json(400, {"ok": False, "error": err or "Bad request"}, origin)
            return
        req_session_id, req_tab_id, req_chat_scope, banner_scope = BridgeStatusSnapshotBuilder.bindPostTimingBody(self, body)
        if route in ("/composer-queue", "/exec-queue"):
            import io
            from mxy.tasks.BridgeComposerQueueService import BridgeComposerQueueService
            from mxy.tasks.BridgeRequestLogFormatter import BridgeRequestLogFormatter
            is_idle = BridgeRequestLogFormatter.is_idle_queue_request(route, body)
            q_buf = io.StringIO() if is_idle else None
            if not is_idle:
                self._begin_request_banner("POST", route, banner_scope)
            st_q, pay_q = BridgeComposerQueueService.execute_composer_queue_request(self.paths, body, stdout=q_buf) if route == "/composer-queue" else BridgeComposerQueueService.execute_exec_queue_request(self.paths, body, headers=self.headers)
            if is_idle and not BridgeRequestLogFormatter.is_idle_queue_request(route, body, st_q, pay_q):
                self._begin_request_banner("POST", route, banner_scope)
                if q_buf and q_buf.getvalue():
                    sys.stdout.write(q_buf.getvalue())
            self._send_json(st_q, pay_q, origin)
            return
        self._begin_request_banner("POST", route, banner_scope)
        if route in ("/read-file", "/read-files", "/pack") and (BridgeSecurityGateInspector.is_exec_auth_token_path(body.get("rel_path") or body.get("path") or body.get("pack_name")) or any(BridgeSecurityGateInspector.is_exec_auth_token_path(str(x).split("#")[0]) for x in (body.get("files") or ()) if isinstance(body.get("files"), list)) or ".exec_auth_token" in str(body.get("raw_text") or "")):
            self._send_json(403, {"ok": False, "error": "Forbidden: .exec_auth_token is host-only."}, origin)
            return
        if route == "/batch-preflight":
            self._send_json(*self.execute_batch_preflight_request(self.paths, body), origin)
            return
        if route in ("/archive-chat", "/archive-turn"):
            self._send_json(*GeminiChatArchiveService.handle_post_route(self.paths, route, body), origin)
            return
        if BridgeEmailService.handle_post_route(self, route, body, origin, req_session_id, req_tab_id, req_chat_scope) or BridgeRuntimeCoordinator._dispatch_tracked_post(self, route, body, origin, req_session_id, req_tab_id, req_chat_scope):
            return
        self._send_json(404, {"ok": False, "error": f"Unknown endpoint: {route}"}, origin)
