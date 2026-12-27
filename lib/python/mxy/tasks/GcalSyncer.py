"""Optional OAuth2 Google Calendar API idempotent upsert for scheduled tasks."""

import sys
from pathlib import Path
from typing import Dict, List

from mxy.tasks.TaskItem import TaskItem
from mxy.tasks.WorkspacePaths import WorkspacePaths


class GcalSyncer:
    """Upserts scheduled TaskItems onto a dedicated secondary Google Calendar."""

    SCOPES = ["https://www.googleapis.com/auth/calendar"]
    DEFAULT_CALENDAR_SUMMARY = "HCIP Execution"

    def __init__(self, paths: WorkspacePaths, calendar_summary: str = "") -> None:
        """Configure workspace credential lookup paths and target calendar summary."""
        self.paths = paths
        self.calendar_summary = calendar_summary or self.DEFAULT_CALENDAR_SUMMARY

    def sync_tasks(self, tasks: List[TaskItem]) -> None:
        """Authenticate via OAuth Desktop credentials and upsert scheduled events."""
        try:
            from google.auth.transport.requests import Request
            from google.oauth2.credentials import Credentials
            from google_auth_oauthlib.flow import InstalledAppFlow
            from googleapiclient.discovery import build
        except ImportError:
            sys.exit(
                "ERROR: Google Calendar API libraries not installed.\n"
                "Run: pip install google-api-python-client google-auth-httplib2 google-auth-oauthlib"
            )

        cfg_dir = Path.home() / ".config" / "hcip"
        cred_candidates = [
            self.paths.todo_engine_data_dir / "gcal_credentials.json",
            self.paths.domain_todo_dir / "gcal_credentials.json",
            self.paths.domain_data_dir / "gcal_credentials.json",
            cfg_dir / "gcal_credentials.json",
        ]
        cred_path = next((p for p in cred_candidates if p.exists()), None)
        if cred_path is None:
            sys.exit(
                f"ERROR: Missing OAuth Desktop client file gcal_credentials.json in {cfg_dir}."
            )

        cfg_dir.mkdir(parents=True, exist_ok=True)
        token_path = cfg_dir / "gcal_token.json"
        creds = (
            Credentials.from_authorized_user_file(str(token_path), self.SCOPES)
            if token_path.exists()
            else None
        )
        if not creds or not creds.valid:
            if creds and creds.expired and creds.refresh_token:
                creds.refresh(Request())
            else:
                flow = InstalledAppFlow.from_client_secrets_file(str(cred_path), self.SCOPES)
                creds = flow.run_local_server(port=0)
            token_path.write_text(creds.to_json(), encoding="utf-8")

        service = build("calendar", "v3", credentials=creds)

        cal_id = None
        page_token = None
        while True:
            cal_list = service.calendarList().list(pageToken=page_token).execute()
            for entry in cal_list.get("items", []):
                if entry.get("summary") == self.calendar_summary:
                    cal_id = entry["id"]
                    break
            page_token = cal_list.get("nextPageToken")
            if cal_id or not page_token:
                break

        if not cal_id:
            created = (
                service.calendars()
                .insert(body={"summary": self.calendar_summary, "timeZone": "America/Edmonton"})
                .execute()
            )
            cal_id = created["id"]
            print(f"  + Created secondary Google Calendar '{self.calendar_summary}' ({cal_id})")

        existing_by_tid: Dict[str, dict] = {}
        page_token = None
        while True:
            ev_resp = (
                service.events()
                .list(
                    calendarId=cal_id,
                    privateExtendedProperty="hcipManaged=true",
                    showDeleted=False,
                    pageToken=page_token,
                )
                .execute()
            )
            for ev in ev_resp.get("items", []):
                tid = ev.get("extendedProperties", {}).get("private", {}).get("hcipTaskId")
                if tid:
                    existing_by_tid[tid] = ev
            page_token = ev_resp.get("nextPageToken")
            if not page_token:
                break

        inserted, patched = 0, 0
        for t in tasks:
            if not t.scheduled or not t.calc_start or not t.calc_end:
                continue
            prefix = "[DONE] " if t.done else ("[GATE] " if t.is_gate else "")
            desc_lines = [
                t.clean_desc,
                "",
                f"Section: {t.section}",
                "Prerequisites: " + (", ".join(t.after_ids) if t.after_ids else "None"),
                "Unlocks: " + (", ".join(t.dependents) if t.dependents else "None"),
            ]
            body = {
                "summary": f"{prefix}[{t.task_id}] {t.short_title}",
                "description": "\n".join(desc_lines),
                "start": {"date": t.calc_start.isoformat()},
                "end": {"date": t.calc_end.isoformat()},
                "colorId": "10" if t.done else ("11" if t.is_gate else ("5" if t.open_blockers else "9")),
                "extendedProperties": {
                    "private": {"hcipManaged": "true", "hcipTaskId": t.task_id[:1024]}
                },
            }
            if t.task_id in existing_by_tid:
                ev_id = existing_by_tid[t.task_id]["id"]
                service.events().patch(calendarId=cal_id, eventId=ev_id, body=body).execute()
                patched += 1
            elif not t.done:
                service.events().insert(calendarId=cal_id, body=body).execute()
                inserted += 1

        print(
            f"  + Google Calendar '{self.calendar_summary}' synced: "
            f"{inserted} created, {patched} updated."
        )
