"""Optional OAuth2 Google Calendar API v3 idempotent sync for tasks and ticklers."""

from __future__ import annotations

import datetime
import hashlib
import json
import os
import stat
import sys
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from .TaskItem import TaskItem
from .WorkspacePaths import WorkspacePaths


class GcalSyncer:
    """Upserts open TaskItems and domain ticklers onto a secondary Google Calendar."""

    SCOPES = ["https://www.googleapis.com/auth/calendar"]
    DEFAULT_CALENDAR_SUMMARY = "HCIP Execution"
    DEFAULT_TIME_ZONE = "America/Edmonton"
    CRED_FILENAME = "gcal_credentials.json"
    TOKEN_FILENAME = "gcal_token.json"
    TICKLER_COLOR_ID = "6"
    DIR_MODE = 0o700
    FILE_MODE = 0o600

    def __init__(
        self,
        paths: WorkspacePaths,
        calendar_summary: str = "",
        home_dir: Optional[Path] = None,
    ) -> None:
        """Configure workspace lookup paths, home directory seam, and calendar name."""
        self.paths = paths
        self.calendar_summary = calendar_summary or self.DEFAULT_CALENDAR_SUMMARY
        self._home_dir = (
            Path(home_dir).expanduser().resolve()
            if home_dir is not None
            else Path.home()
        )

    def _mxy_config_dir(self) -> Path:
        """Return canonical ~/.config/mxy directory for 0600 OAuth credentials."""
        return self._home_dir / ".config" / "mxy"

    def _candidate_paths(self, filename: str) -> List[Path]:
        """Return credential lookup candidates from ~/.config/mxy to workspace dirs."""
        return [
            self._mxy_config_dir() / filename,
            self._home_dir / ".config" / "hcip" / filename,
            self.paths.todo_engine_data_dir / filename,
            self.paths.domain_todo_dir / filename,
            self.paths.domain_data_dir / filename,
        ]

    def _verify_mxy_mode(self, path: Path) -> None:
        """Enforce owner-only 0600/0400 POSIX permissions on ~/.config/mxy files."""
        if os.name != "posix":
            return
        if path.parent.resolve() != self._mxy_config_dir().resolve():
            return
        mode = stat.S_IMODE(path.stat().st_mode)
        if mode & 0o077:
            raise PermissionError(
                f"Insecure permissions {oct(mode)} on {path}; "
                "expected 0600 (run: chmod 600)."
            )

    def resolve_credentials_path(self) -> Optional[Path]:
        """Resolve gcal_credentials.json checking 0600 ~/.config/mxy first."""
        for cand in self._candidate_paths(self.CRED_FILENAME):
            if cand.is_file():
                self._verify_mxy_mode(cand)
                return cand
        return None

    def resolve_token_path(self) -> Tuple[Optional[Path], Path]:
        """Return (existing_token_path, canonical_mxy_write_path) for OAuth tokens."""
        write_target = self._mxy_config_dir() / self.TOKEN_FILENAME
        for cand in self._candidate_paths(self.TOKEN_FILENAME):
            if cand.is_file():
                self._verify_mxy_mode(cand)
                return cand, write_target
        return None, write_target

    def _write_token_0600(self, token_path: Path, payload: str) -> None:
        """Atomically persist OAuth token JSON with 0700 parent dir and 0600 mode."""
        parent = token_path.parent
        parent.mkdir(parents=True, exist_ok=True)
        if os.name == "posix":
            os.chmod(parent, self.DIR_MODE)
        tmp_path = parent / f".{token_path.name}.tmp"
        fd = os.open(str(tmp_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, self.FILE_MODE)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
        finally:
            if os.name == "posix" and tmp_path.exists():
                os.chmod(tmp_path, self.FILE_MODE)
        tmp_path.replace(token_path)
        if os.name == "posix":
            os.chmod(token_path, self.FILE_MODE)

    def _build_service(self) -> Any:
        """Authenticate via OAuth Desktop credentials and return Calendar v3 client."""
        try:
            from google.auth.transport.requests import Request
            from google.oauth2.credentials import Credentials
            from google_auth_oauthlib.flow import InstalledAppFlow
            from googleapiclient.discovery import build
        except ImportError:
            sys.exit(
                "ERROR: Google Calendar API libraries not installed.\n"
                "Run: pip install google-api-python-client google-auth-httplib2 "
                "google-auth-oauthlib"
            )
        cred_path = self.resolve_credentials_path()
        if cred_path is None:
            sys.exit(
                f"ERROR: Missing OAuth Desktop client file {self.CRED_FILENAME} "
                f"in {self._mxy_config_dir()}."
            )
        read_tok, write_tok = self.resolve_token_path()
        creds = (
            Credentials.from_authorized_user_file(str(read_tok), self.SCOPES)
            if read_tok is not None
            else None
        )
        if not creds or not creds.valid:
            if creds and creds.expired and creds.refresh_token:
                creds.refresh(Request())
            else:
                flow = InstalledAppFlow.from_client_secrets_file(
                    str(cred_path), self.SCOPES
                )
                creds = flow.run_local_server(port=0)
            self._write_token_0600(write_tok, creds.to_json())
        return build("calendar", "v3", credentials=creds)

    def _find_or_create_calendar(self, service: Any, dry_run: bool) -> Optional[str]:
        """Locate target secondary calendar ID, creating it unless dry_run is True."""
        page_token = None
        while True:
            cal_list = service.calendarList().list(pageToken=page_token).execute()
            for entry in cal_list.get("items", []):
                if entry.get("summary") == self.calendar_summary:
                    return str(entry["id"])
            page_token = cal_list.get("nextPageToken")
            if not page_token:
                break
        if dry_run:
            return None
        created = (
            service.calendars()
            .insert(
                body={
                    "summary": self.calendar_summary,
                    "timeZone": self.DEFAULT_TIME_ZONE,
                }
            )
            .execute()
        )
        cal_id = str(created["id"])
        print(f"  + Created secondary Google Calendar '{self.calendar_summary}' ({cal_id})")
        return cal_id

    @staticmethod
    def _list_managed_events(service: Any, cal_id: str) -> Dict[str, dict]:
        """Fetch all active hcipManaged=true remote events keyed by managed ID."""
        existing: Dict[str, dict] = {}
        page_token = None
        while True:
            resp = (
                service.events()
                .list(
                    calendarId=cal_id,
                    privateExtendedProperty="hcipManaged=true",
                    showDeleted=False,
                    pageToken=page_token,
                )
                .execute()
            )
            for ev in resp.get("items", []):
                priv = ev.get("extendedProperties", {}).get("private", {})
                tid = priv.get("hcipTaskId") or priv.get("hcipTicklerId") or ev.get("id")
                if tid:
                    existing[str(tid)] = ev
            page_token = resp.get("nextPageToken")
            if not page_token:
                break
        return existing

    @classmethod
    def compute_payload_hash(cls, body: Mapping[str, Any]) -> str:
        """Compute deterministic SHA-256 digest of a Calendar event payload."""
        priv = dict(body.get("extendedProperties", {}).get("private", {}))
        priv.pop("mxyPayloadHash", None)
        canonical = {
            "summary": str(body.get("summary") or ""),
            "description": str(body.get("description") or ""),
            "start": body.get("start") or {},
            "end": body.get("end") or {},
            "colorId": str(body.get("colorId") or ""),
            "private": priv,
        }
        raw = json.dumps(canonical, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    @classmethod
    def build_task_event(cls, task: TaskItem) -> Dict[str, Any]:
        """Build a Google Calendar v3 event body with payload hash for a TaskItem."""
        prefix = "[DONE] " if task.done else ("[GATE] " if task.is_gate else "")
        desc_lines = [
            task.clean_desc,
            "",
            f"Section: {task.section}",
            "Prerequisites: " + (", ".join(task.after_ids) if task.after_ids else "None"),
            "Unlocks: " + (", ".join(task.dependents) if task.dependents else "None"),
        ]
        color = (
            "10" if task.done else ("11" if task.is_gate else ("5" if task.open_blockers else "9"))
        )
        body: Dict[str, Any] = {
            "summary": f"{prefix}[{task.task_id}] {task.short_title}",
            "description": "\n".join(desc_lines),
            "start": {"date": task.calc_start.isoformat()},  # type: ignore[union-attr]
            "end": {"date": task.calc_end.isoformat()},  # type: ignore[union-attr]
            "colorId": color,
            "extendedProperties": {
                "private": {
                    "hcipManaged": "true",
                    "hcipTaskId": task.task_id[:1024],
                    "mxyItemKind": "task",
                }
            },
        }
        body["extendedProperties"]["private"]["mxyPayloadHash"] = cls.compute_payload_hash(body)
        return body

    @classmethod
    def build_tickler_event(cls, tickler: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
        """Build a Google Calendar v3 all-day event body with hash for a tickler."""
        tid = str(tickler.get("tickler_id") or "").strip()
        start_obj = tickler.get("start") if isinstance(tickler.get("start"), Mapping) else {}
        end_obj = tickler.get("end") if isinstance(tickler.get("end"), Mapping) else {}
        start_date = str(
            start_obj.get("date") or tickler.get("start_date") or tickler.get("due") or ""
        ).strip()
        end_date = str(end_obj.get("date") or tickler.get("end_date") or "").strip()
        if not tid or not start_date:
            return None
        if not end_date:
            try:
                end_date = (
                    datetime.date.fromisoformat(start_date[:10]) + datetime.timedelta(days=1)
                ).isoformat()
            except ValueError:
                return None
        action = str(tickler.get("action") or "").strip()
        summary = str(tickler.get("summary") or f"[TICKLER] [{tid}] {action}").strip()
        description = str(tickler.get("description") or action).strip()
        body: Dict[str, Any] = {
            "summary": summary,
            "description": description,
            "start": {"date": start_date[:10]},
            "end": {"date": end_date[:10]},
            "colorId": str(tickler.get("colorId") or cls.TICKLER_COLOR_ID),
            "extendedProperties": {
                "private": {
                    "hcipManaged": "true",
                    "hcipTaskId": tid[:1024],
                    "mxyItemKind": "tickler",
                }
            },
        }
        body["extendedProperties"]["private"]["mxyPayloadHash"] = cls.compute_payload_hash(body)
        return body

    def _collect_desired_events(
        self,
        tasks: Sequence[TaskItem],
        ticklers: Optional[Sequence[Mapping[str, Any]]],
    ) -> Dict[str, Dict[str, Any]]:
        """Build desired active event map across open scheduled tasks and ticklers."""
        desired: Dict[str, Dict[str, Any]] = {}
        for task in tasks:
            if task.done or not task.scheduled or not task.calc_start or not task.calc_end:
                continue
            desired[task.task_id[:1024]] = self.build_task_event(task)
        for tickler in ticklers or ():
            body = self.build_tickler_event(tickler)
            if body is None:
                continue
            tid = body["extendedProperties"]["private"]["hcipTaskId"]
            desired[tid] = body
        return desired

    @staticmethod
    def _reconcile_events(
        service: Any,
        cal_id: Optional[str],
        desired: Mapping[str, Dict[str, Any]],
        existing: Mapping[str, dict],
        dry_run: bool,
        prune_stale: bool,
    ) -> Dict[str, Any]:
        """Insert, hash-skip, patch, and optionally prune remote managed events."""
        created, updated, skipped, pruned = 0, 0, 0, 0
        for tid, body in desired.items():
            new_hash = body["extendedProperties"]["private"]["mxyPayloadHash"]
            if tid in existing:
                old_priv = existing[tid].get("extendedProperties", {}).get("private", {})
                if old_priv.get("mxyPayloadHash") == new_hash:
                    skipped += 1
                    continue
                if not dry_run and cal_id is not None:
                    service.events().patch(
                        calendarId=cal_id, eventId=existing[tid]["id"], body=body
                    ).execute()
                updated += 1
            else:
                if not dry_run and cal_id is not None:
                    service.events().insert(calendarId=cal_id, body=body).execute()
                created += 1
        if prune_stale:
            for tid in sorted(k for k in existing if k not in desired):
                if not dry_run and cal_id is not None:
                    service.events().delete(
                        calendarId=cal_id, eventId=existing[tid]["id"]
                    ).execute()
                pruned += 1
        return {
            "created": created,
            "updated": updated,
            "skipped": skipped,
            "pruned": pruned,
            "dry_run": bool(dry_run),
        }

    def sync_tasks(
        self,
        tasks: List[TaskItem],
        ticklers: Optional[Sequence[Mapping[str, Any]]] = None,
        dry_run: bool = False,
        prune_stale: bool = True,
        service: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """Sync open tasks and ticklers to Google Calendar and return summary counts."""
        svc = service if service is not None else self._build_service()
        cal_id = self._find_or_create_calendar(svc, dry_run=dry_run)
        existing = self._list_managed_events(svc, cal_id) if cal_id is not None else {}
        desired = self._collect_desired_events(tasks, ticklers)
        summary = self._reconcile_events(
            svc, cal_id, desired, existing, dry_run=dry_run, prune_stale=prune_stale
        )
        mode = " [DRY-RUN]" if summary["dry_run"] else ""
        print(
            f"  + Google Calendar '{self.calendar_summary}'{mode} synced: "
            f"{summary['created']} created, {summary['updated']} updated, "
            f"{summary['skipped']} skipped, {summary['pruned']} pruned."
        )
        return summary
