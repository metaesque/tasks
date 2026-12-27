"""Headless black-box diagnostic issue bundle and UI anomaly snapshot recorder."""

import datetime
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence

from mxy.core.workspace.AtomicFileWriter import AtomicFileWriter
from mxy.tasks.ProjectBundler import ProjectBundler
from mxy.tasks.SprintStateLedger import SprintStateLedger
from mxy.tasks.WorkspacePaths import WorkspacePaths


class IssueBundleRecorder:
    """Writes sanitized UI anomaly snapshots and single-file black-box issue bundles."""

    SCHEMA_VERSION = 1
    MAX_UI_SNAPSHOT_BYTES = 16384
    MAX_FLIGHT_EVENTS = 50
    MAX_TEST_TAIL_LINES = 80
    MAX_CONSOLE_ENTRIES = 40
    LATEST_UI_SNAPSHOT_FILENAME = "LATEST_UI_SNAPSHOT.json"

    _SLUG_CLEAN_RE = re.compile(r"[^a-z0-9]+")
    _EMAIL_REDACT_RE = re.compile(r"\b[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}\b", re.IGNORECASE)

    def __init__(self, paths: WorkspacePaths) -> None:
        """Bind WorkspacePaths for tasks/data/issues/ and tasks/data/ui_snapshots/."""
        self.paths: WorkspacePaths = paths

    @staticmethod
    def utc_now() -> datetime.datetime:
        """Return timezone-aware UTC datetime."""
        return datetime.datetime.now(datetime.timezone.utc)

    @classmethod
    def sanitize_slug(cls, raw_text: str, default_slug: str = "report") -> str:
        """Convert free-form note or reason text into a bounded lowercase filename slug."""
        low = str(raw_text or "").strip().lower()
        cleaned = cls._SLUG_CLEAN_RE.sub("-", low).strip("-")
        if not cleaned:
            return default_slug
        return cleaned[:36].rstrip("-") or default_slug

    @classmethod
    def redact_sensitive_text(cls, raw_text: str, label: str = "issue_bundle.txt") -> str:
        """Redact secrets and plain email addresses from diagnostic text."""
        safe = ProjectBundler.redact_bundle_secrets(str(raw_text or ""), label)
        return cls._EMAIL_REDACT_RE.sub("[redacted-email]", safe)

    @classmethod
    def _sanitize_json_obj(cls, obj: Any) -> Any:
        if isinstance(obj, str):
            return cls.redact_sensitive_text(obj)
        if isinstance(obj, list):
            return [cls._sanitize_json_obj(item) for item in obj]
        if isinstance(obj, Mapping):
            return {str(k): cls._sanitize_json_obj(v) for k, v in obj.items()}
        return obj

    def latest_ui_snapshot_path(self) -> Path:
        """Return path to tasks/data/ui_snapshots/LATEST_UI_SNAPSHOT.json."""
        return self.paths.ui_snapshots_dir / self.LATEST_UI_SNAPSHOT_FILENAME

    @staticmethod
    def _serialized_json_bytes(payload: Any) -> int:
        """Compute exact UTF-8 byte length matching AtomicFileWriter.write_json_atomic(indent=2)."""
        return len((json.dumps(payload, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))

    def save_ui_snapshot(
        self,
        snapshot: Mapping[str, Any],
        reason: str = "manual_snap",
        session_id: Optional[str] = None,
        tab_id: Optional[Any] = None,
        chat_scope: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Sanitize, bound, and persist a UI anomaly DOM skeleton snapshot."""
        self.paths.ui_snapshots_dir.mkdir(parents=True, exist_ok=True)
        now = self.utc_now()
        stamp = now.strftime("%Y%m%d_%H%M%S")
        slug = self.sanitize_slug(reason or str(snapshot.get("reason") or "ui"), "ui")
        norm_sess = SprintStateLedger.normalize_session_id(
            session_id, tab_id, default_session="cli:local"
        )

        sanitized_snap = self._sanitize_json_obj(dict(snapshot))
        nodes = list(sanitized_snap.get("nodes") or [])
        truncated = bool(sanitized_snap.get("truncated", False))

        envelope: Dict[str, Any] = {
            "schema_version": self.SCHEMA_VERSION,
            "captured_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "reason": self.redact_sensitive_text(reason or "manual_snap")[:120],
            "session_id": norm_sess,
            "tab_id": tab_id if not isinstance(tab_id, bool) else None,
            "chat_scope": str(chat_scope or "").strip()[:160],
            "snapshot": {
                **sanitized_snap,
                "nodes": nodes,
                "truncated": truncated,
            },
        }

        while (
            envelope["snapshot"]["nodes"]
            and self._serialized_json_bytes(envelope) > self.MAX_UI_SNAPSHOT_BYTES
        ):
            envelope["snapshot"]["nodes"].pop()
            envelope["snapshot"]["truncated"] = True

        out_name = f"ui_snap_{stamp}_{slug}.json"
        out_path = self.paths.ui_snapshots_dir / out_name
        AtomicFileWriter.write_json_atomic(out_path, envelope, indent=2)
        AtomicFileWriter.write_json_atomic(self.latest_ui_snapshot_path(), envelope, indent=2)

        size_bytes = out_path.stat().st_size
        return {
            "ok": True,
            "rel_path": self.paths.format_rel(out_path),
            "latest_rel_path": self.paths.format_rel(self.latest_ui_snapshot_path()),
            "bytes": size_bytes,
            "node_count": len(envelope["snapshot"]["nodes"]),
            "truncated": bool(envelope["snapshot"]["truncated"]),
            "session_id": norm_sess,
        }

    def _collect_quarantine_diagnostic(self) -> Dict[str, Any]:
        q_dir = self.paths.quarantine_dir
        manifest_p = q_dir / "manifest.json"
        errors_p = self.paths.quarantine_errors_path
        if not q_dir.is_dir() or (not manifest_p.is_file() and not errors_p.is_file()):
            return {"active": False}

        info: Dict[str, Any] = {
            "active": True,
            "quarantine_rel": self.paths.format_rel(q_dir),
        }
        if manifest_p.is_file():
            try:
                m_data = json.loads(manifest_p.read_text(encoding="utf-8"))
                if isinstance(m_data, dict):
                    info["source_label"] = m_data.get("source_label")
                    info["error_count"] = len(m_data.get("errors") or [])
                    info["errors"] = (m_data.get("errors") or [])[:12]
            except Exception:
                pass
        if errors_p.is_file():
            try:
                err_txt = errors_p.read_text(encoding="utf-8", errors="replace")
                info["errors_txt_tail"] = "\n".join(err_txt.splitlines()[:40])
            except OSError:
                pass
        return self._sanitize_json_obj(info)

    def _collect_last_test_diagnostic(self) -> Dict[str, Any]:
        run_p = self.paths.last_test_run_path
        out_p = self.paths.last_test_output_path
        diag: Dict[str, Any] = {"present": False}
        if run_p.is_file():
            try:
                meta = json.loads(run_p.read_text(encoding="utf-8"))
                if isinstance(meta, dict):
                    diag["present"] = True
                    diag["meta"] = meta
            except Exception:
                pass
        if out_p.is_file():
            try:
                raw_out = out_p.read_text(encoding="utf-8", errors="replace")
                tail = "\n".join(raw_out.strip().splitlines()[-self.MAX_TEST_TAIL_LINES :])
                diag["present"] = True
                diag["output_tail"] = self.redact_sensitive_text(tail)
            except OSError:
                pass
        return diag

    def _summarize_sprint_ledger(
        self,
        session_id: Optional[str],
        tab_id: Optional[Any],
        chat_scope: Optional[str],
        sprint_id: Optional[str],
    ) -> Optional[Dict[str, Any]]:
        ledger_mgr = SprintStateLedger(self.paths)
        ledger = ledger_mgr.resolve_active_ledger(
            sprint_id=sprint_id,
            session_id=session_id,
            tab_id=tab_id,
            chat_scope=chat_scope,
        )
        if ledger is None:
            return None
        batches_slim = [
            {
                "id": b.get("id"),
                "title": b.get("title"),
                "status": b.get("status"),
                "tests_passed": b.get("tests_passed"),
                "expected_files": b.get("expected_files"),
            }
            for b in (ledger.get("batches") or [])
            if isinstance(b, Mapping)
        ]
        return {
            "sprint_id": ledger.get("sprint_id"),
            "title": ledger.get("title"),
            "status": ledger.get("status"),
            "session_id": ledger.get("session_id"),
            "current_batch_index": ledger.get("current_batch_index"),
            "batches": batches_slim,
            "updated_at": ledger.get("updated_at"),
        }

    def record_issue_bundle(
        self,
        note: str = "",
        source: str = "cli",
        session_id: Optional[str] = None,
        tab_id: Optional[Any] = None,
        chat_scope: Optional[str] = None,
        sprint_id: Optional[str] = None,
        page_state: str = "",
        ui_snapshot: Optional[Mapping[str, Any]] = None,
        flight_events: Optional[Sequence[Mapping[str, Any]]] = None,
        console_errors: Optional[Sequence[Any]] = None,
        extra_context: Optional[Mapping[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Write timestamped black-box issue bundle + LATEST_ISSUE.txt for @issue:latest."""
        self.paths.issues_dir.mkdir(parents=True, exist_ok=True)
        now = self.utc_now()
        stamp = now.strftime("%Y%m%d_%H%M%S")
        iso_now = now.strftime("%Y-%m-%dT%H:%M:%SZ")
        clean_note = self.redact_sensitive_text(note.strip() or "Diagnostic issue capture")
        slug = self.sanitize_slug(clean_note, "issue")
        norm_sess = SprintStateLedger.normalize_session_id(
            session_id, tab_id, default_session=f"{source}:local"
        )

        saved_snap_meta: Optional[Dict[str, Any]] = None
        effective_ui_snap: Optional[Any] = None
        latest_snap_p = self.latest_ui_snapshot_path()
        if isinstance(ui_snapshot, Mapping) and ui_snapshot:
            saved_snap_meta = self.save_ui_snapshot(
                ui_snapshot,
                reason=clean_note[:60],
                session_id=norm_sess,
                tab_id=tab_id,
                chat_scope=chat_scope,
            )
            try:
                effective_ui_snap = json.loads(latest_snap_p.read_text(encoding="utf-8"))
            except Exception:
                effective_ui_snap = self._sanitize_json_obj(dict(ui_snapshot))
        elif latest_snap_p.is_file():
            try:
                effective_ui_snap = json.loads(latest_snap_p.read_text(encoding="utf-8"))
            except Exception:
                effective_ui_snap = None

        bounded_flights = self._sanitize_json_obj(
            list(flight_events or [])[-self.MAX_FLIGHT_EVENTS :]
        )
        bounded_console = self._sanitize_json_obj(
            list(console_errors or [])[-self.MAX_CONSOLE_ENTRIES :]
        )
        sprint_summary = self._summarize_sprint_ledger(
            session_id=norm_sess,
            tab_id=tab_id,
            chat_scope=chat_scope,
            sprint_id=sprint_id,
        )
        quarantine_diag = self._collect_quarantine_diagnostic()
        test_diag = self._collect_last_test_diagnostic()
        safe_extra = self._sanitize_json_obj(dict(extra_context or {}))

        sections: List[str] = [
            "# METACLAW BLACK-BOX DIAGNOSTIC ISSUE BUNDLE",
            f"- Recorded At : {iso_now}",
            f"- Source      : {self.redact_sensitive_text(source)}",
            f"- Session ID  : {norm_sess}",
            f"- Tab ID      : {tab_id if not isinstance(tab_id, bool) else None}",
            f"- Chat Scope  : {self.redact_sensitive_text(str(chat_scope or ''))}",
            f"- Page State  : {self.redact_sensitive_text(page_state or 'UNKNOWN')}",
            f"- Operator Note: {clean_note}",
            "",
            "## 1. Active Sprint Ledger Summary",
            json.dumps(sprint_summary or {"active_sprint": None}, indent=2, ensure_ascii=False),
            "",
            "## 2. Latest Unit Test Provenance & Output Tail",
            json.dumps(
                test_diag.get("meta") or {"present": False}, indent=2, ensure_ascii=False
            ),
        ]
        if test_diag.get("output_tail"):
            sections.extend(["", "### Test Output Tail", str(test_diag["output_tail"])])

        sections.extend(
            [
                "",
                "## 3. Quarantine Diagnostic State",
                json.dumps(quarantine_diag, indent=2, ensure_ascii=False),
                "",
                "## 4. Flight Event Ring Buffer",
                json.dumps(bounded_flights, indent=2, ensure_ascii=False),
                "",
                "## 5. Console & Runtime Errors",
                json.dumps(bounded_console, indent=2, ensure_ascii=False),
                "",
                "## 6. Sanitized UI Anomaly Snapshot",
                json.dumps(effective_ui_snap or {"present": False}, indent=2, ensure_ascii=False),
            ]
        )
        if safe_extra:
            sections.extend(
                [
                    "",
                    "## 7. Additional Context",
                    json.dumps(safe_extra, indent=2, ensure_ascii=False),
                ]
            )

        bundle_body = self.redact_sensitive_text("\n".join(sections).rstrip() + "\n")
        issue_filename = f"issue_{stamp}_{slug}.txt"
        issue_path = self.paths.issues_dir / issue_filename
        latest_path = self.paths.latest_issue_bundle_path

        AtomicFileWriter.write_text_atomic(issue_path, bundle_body)
        AtomicFileWriter.write_text_atomic(latest_path, bundle_body)

        size_b = issue_path.stat().st_size
        return {
            "ok": True,
            "issue_id": f"issue_{stamp}_{slug}",
            "rel_path": self.paths.format_rel(issue_path),
            "latest_rel_path": self.paths.format_rel(latest_path),
            "shorthand": "@issue:latest",
            "bytes": size_b,
            "session_id": norm_sess,
            "ui_snapshot": saved_snap_meta,
        }
