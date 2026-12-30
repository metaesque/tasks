"""Unit tests for mxy.tasks.GcalSyncer."""

import datetime
import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional

PROJECT_ROOT = Path(__file__).resolve().parents[4]
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
if str(LIB_PYTHON) not in sys.path:
    sys.path.insert(0, str(LIB_PYTHON))

from mxy.tasks.GcalSyncer import GcalSyncer  # noqa: E402
from mxy.tasks.TaskItem import TaskItem  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class _FakeReq:
    """Minimal Google API executable request stub."""

    def __init__(self, result: Any) -> None:
        self._result = result

    def execute(self) -> Any:
        return self._result


class _FakeCalendarsApi:
    """Records calendar creation calls for GcalSyncer unit tests."""

    def __init__(self, state: Dict[str, Any]) -> None:
        self._state = state

    def insert(self, body: Dict[str, Any]) -> _FakeReq:
        self._state["calendars_inserted"].append(body)
        cal_id = f"cal-{len(self._state['calendars']) + 1}"
        self._state["calendars"].append({"id": cal_id, "summary": body["summary"]})
        return _FakeReq({"id": cal_id, "summary": body["summary"]})


class _FakeCalendarListApi:
    """Serves paginated secondary calendar list responses."""

    def __init__(self, state: Dict[str, Any]) -> None:
        self._state = state

    def list(self, pageToken: Optional[str] = None) -> _FakeReq:
        return _FakeReq({"items": list(self._state["calendars"])})


class _FakeEventsApi:
    """Records list, insert, patch, and delete calls on a mock calendar."""

    def __init__(self, state: Dict[str, Any]) -> None:
        self._state = state

    def list(
        self,
        calendarId: str,
        privateExtendedProperty: str = "",
        showDeleted: bool = False,
        pageToken: Optional[str] = None,
    ) -> _FakeReq:
        return _FakeReq({"items": list(self._state["events"])})

    def insert(self, calendarId: str, body: Dict[str, Any]) -> _FakeReq:
        self._state["inserted"].append((calendarId, body))
        ev = dict(body)
        ev["id"] = f"ev-new-{len(self._state['inserted'])}"
        self._state["events"].append(ev)
        return _FakeReq(ev)

    def patch(self, calendarId: str, eventId: str, body: Dict[str, Any]) -> _FakeReq:
        self._state["patched"].append((calendarId, eventId, body))
        return _FakeReq({"id": eventId, **body})

    def delete(self, calendarId: str, eventId: str) -> _FakeReq:
        self._state["deleted"].append((calendarId, eventId))
        return _FakeReq({})


class _FakeGcalService:
    """In-memory Google Calendar v3 service double."""

    def __init__(
        self,
        calendars: Optional[List[Dict[str, Any]]] = None,
        events: Optional[List[Dict[str, Any]]] = None,
    ) -> None:
        self.state: Dict[str, Any] = {
            "calendars": list(calendars or ()),
            "events": list(events or ()),
            "calendars_inserted": [],
            "inserted": [],
            "patched": [],
            "deleted": [],
        }

    def calendarList(self) -> _FakeCalendarListApi:
        return _FakeCalendarListApi(self.state)

    def calendars(self) -> _FakeCalendarsApi:
        return _FakeCalendarsApi(self.state)

    def events(self) -> _FakeEventsApi:
        return _FakeEventsApi(self.state)


def _make_task(
    task_id: str,
    title: str = "Execute step",
    done: bool = False,
    scheduled: bool = True,
    start: Optional[datetime.date] = None,
    end: Optional[datetime.date] = None,
    is_gate: bool = False,
) -> TaskItem:
    """Construct a scheduled TaskItem fixture for GcalSyncer tests."""
    s_dt = start or datetime.date(2027, 1, 10)
    e_dt = end or (s_dt + datetime.timedelta(days=1))
    return TaskItem(
        task_id=task_id,
        section="Phase 2",
        done=done,
        raw_text=title,
        short_title=title,
        clean_desc=f"Details for {title}",
        scheduled=scheduled,
        calc_start=s_dt if scheduled else None,
        calc_end=e_dt if scheduled else None,
        is_gate=is_gate,
    )


def _make_tickler(tickler_id: str, due: str = "2027-01-15") -> Dict[str, Any]:
    """Construct a normalized TicklerLoader-style dict for tests."""
    due_dt = datetime.date.fromisoformat(due)
    end_dt = due_dt + datetime.timedelta(days=1)
    return {
        "tickler_id": tickler_id,
        "kind": "tickler",
        "due": due,
        "start_date": due,
        "end_date": end_dt.isoformat(),
        "start": {"date": due},
        "end": {"date": end_dt.isoformat()},
        "summary": f"[TICKLER] [{tickler_id}] Review deadline",
        "description": "Review deadline\n\nProvenance: curated_ticklers.json",
        "action": "Review deadline",
        "colorId": "6",
    }


class TestGcalSyncer(unittest.TestCase):
    """Verify GcalSyncer credentials lookup, hashing, sync, prune, and dry-run."""

    def test_init_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            paths = WorkspacePaths(projects_root=Path(td))
            syncer = GcalSyncer(paths)
            self.assertEqual(syncer.calendar_summary, "HCIP Execution")

    def test_resolve_credentials_precedence(self) -> None:
        """Prefer 0600 ~/.config/mxy over ~/.config/hcip and workspace dirs."""
        with tempfile.TemporaryDirectory() as td:
            root = (Path(td) / "projects").resolve()
            home = (Path(td) / "home").resolve()
            paths = WorkspacePaths(projects_root=root)
            paths.ensure_dirs()
            ws_cred = paths.todo_engine_data_dir / "gcal_credentials.json"
            ws_cred.write_text('{"ws": true}', encoding="utf-8")
            syncer = GcalSyncer(paths, home_dir=home)
            self.assertEqual(syncer.resolve_credentials_path(), ws_cred)

            hcip_dir = home / ".config" / "hcip"
            hcip_dir.mkdir(parents=True)
            hcip_cred = hcip_dir / "gcal_credentials.json"
            hcip_cred.write_text('{"hcip": true}', encoding="utf-8")
            self.assertEqual(syncer.resolve_credentials_path(), hcip_cred)

            mxy_dir = home / ".config" / "mxy"
            mxy_dir.mkdir(parents=True)
            mxy_cred = mxy_dir / "gcal_credentials.json"
            mxy_cred.write_text('{"mxy": true}', encoding="utf-8")
            if os.name == "posix":
                os.chmod(mxy_cred, 0o644)
                with self.assertRaises(PermissionError):
                    syncer.resolve_credentials_path()
                os.chmod(mxy_cred, 0o600)
            self.assertEqual(syncer.resolve_credentials_path(), mxy_cred)

    def test_resolve_token_precedence(self) -> None:
        """Look up gcal_token.json in 0600 ~/.config/mxy first with fallbacks."""
        with tempfile.TemporaryDirectory() as td:
            root = (Path(td) / "projects").resolve()
            home = (Path(td) / "home").resolve()
            paths = WorkspacePaths(projects_root=root)
            paths.ensure_dirs()
            syncer = GcalSyncer(paths, home_dir=home)
            expected_write = (home / ".config" / "mxy" / "gcal_token.json").resolve()
            self.assertEqual(syncer.resolve_token_path(), (None, expected_write))

            hcip_tok = home / ".config" / "hcip" / "gcal_token.json"
            hcip_tok.parent.mkdir(parents=True)
            hcip_tok.write_text('{"token": "legacy"}', encoding="utf-8")
            self.assertEqual(syncer.resolve_token_path(), (hcip_tok, expected_write))

            mxy_tok = home / ".config" / "mxy" / "gcal_token.json"
            mxy_tok.parent.mkdir(parents=True)
            mxy_tok.write_text('{"token": "mxy"}', encoding="utf-8")
            if os.name == "posix":
                os.chmod(mxy_tok, 0o644)
                with self.assertRaises(PermissionError):
                    syncer.resolve_token_path()
                os.chmod(mxy_tok, 0o600)
            self.assertEqual(syncer.resolve_token_path(), (mxy_tok, expected_write))

    def test_sync_tasks_insert(self) -> None:
        """Create calendar and insert open tasks and ticklers while skipping done."""
        with tempfile.TemporaryDirectory() as td:
            paths = WorkspacePaths(projects_root=Path(td))
            svc = _FakeGcalService()
            tasks = [
                _make_task("T1", "File incorporation"),
                _make_task("T2", "Already done", done=True),
                _make_task("T3", "Unscheduled", scheduled=False),
            ]
            ticklers = [_make_tickler("tickler.dmarc-grad", "2027-01-15")]
            summary = GcalSyncer(paths).sync_tasks(tasks, ticklers=ticklers, service=svc)
            self.assertEqual(
                summary,
                {"created": 2, "updated": 0, "skipped": 0, "pruned": 0, "dry_run": False},
            )
            self.assertEqual(len(svc.state["calendars_inserted"]), 1)
            self.assertEqual(len(svc.state["inserted"]), 2)
            inserted_ids = [
                body["extendedProperties"]["private"]["hcipTaskId"]
                for _, body in svc.state["inserted"]
            ]
            self.assertEqual(inserted_ids, ["T1", "tickler.dmarc-grad"])
            for _, body in svc.state["inserted"]:
                digest = body["extendedProperties"]["private"]["mxyPayloadHash"]
                self.assertEqual(len(digest), 64)
                self.assertEqual(digest, GcalSyncer.compute_payload_hash(body))

    def test_sync_tasks_skip(self) -> None:
        """Skip patch calls when remote mxyPayloadHash matches computed hash."""
        with tempfile.TemporaryDirectory() as td:
            paths = WorkspacePaths(projects_root=Path(td))
            task = _make_task("T1", "Stable milestone")
            existing_body = GcalSyncer.build_task_event(task)
            existing_body["id"] = "ev-1"
            svc = _FakeGcalService(
                calendars=[{"id": "cal-1", "summary": "HCIP Execution"}],
                events=[existing_body],
            )
            summary = GcalSyncer(paths).sync_tasks([task], service=svc)
            self.assertEqual(
                summary,
                {"created": 0, "updated": 0, "skipped": 1, "pruned": 0, "dry_run": False},
            )
            self.assertEqual(svc.state["patched"], [])
            self.assertEqual(svc.state["inserted"], [])

    def test_sync_tasks_patch(self) -> None:
        """Patch remote events whose payload hash differs or is missing."""
        with tempfile.TemporaryDirectory() as td:
            paths = WorkspacePaths(projects_root=Path(td))
            task = _make_task("T1", "Updated title")
            stale_remote = {
                "id": "ev-1",
                "summary": "[T1] Old title",
                "extendedProperties": {
                    "private": {
                        "hcipManaged": "true",
                        "hcipTaskId": "T1",
                        "mxyPayloadHash": "0" * 64,
                    }
                },
            }
            svc = _FakeGcalService(
                calendars=[{"id": "cal-1", "summary": "HCIP Execution"}],
                events=[stale_remote],
            )
            summary = GcalSyncer(paths).sync_tasks([task], service=svc)
            self.assertEqual(
                summary,
                {"created": 0, "updated": 1, "skipped": 0, "pruned": 0, "dry_run": False},
            )
            self.assertEqual(len(svc.state["patched"]), 1)
            cal_id, ev_id, body = svc.state["patched"][0]
            self.assertEqual((cal_id, ev_id), ("cal-1", "ev-1"))
            self.assertEqual(
                body["extendedProperties"]["private"]["mxyPayloadHash"],
                GcalSyncer.compute_payload_hash(body),
            )

    def test_sync_tasks_prune(self) -> None:
        """Prune stale hcipManaged events when prune_stale is True and keep when False."""
        with tempfile.TemporaryDirectory() as td:
            paths = WorkspacePaths(projects_root=Path(td))
            open_task = _make_task("T1", "Still open")
            done_task = _make_task("T2", "Completed now", done=True)
            open_ev = {**GcalSyncer.build_task_event(open_task), "id": "ev-open"}
            done_ev = {
                "id": "ev-done",
                "extendedProperties": {
                    "private": {"hcipManaged": "true", "hcipTaskId": "T2"}
                },
            }
            orphan_ev = {
                "id": "ev-orphan",
                "extendedProperties": {
                    "private": {"hcipManaged": "true", "hcipTaskId": "tickler.removed"}
                },
            }
            svc_keep = _FakeGcalService(
                calendars=[{"id": "cal-1", "summary": "HCIP Execution"}],
                events=[open_ev, done_ev, orphan_ev],
            )
            res_keep = GcalSyncer(paths).sync_tasks(
                [open_task, done_task], prune_stale=False, service=svc_keep
            )
            self.assertEqual(res_keep["pruned"], 0)
            self.assertEqual(svc_keep.state["deleted"], [])

            svc_prune = _FakeGcalService(
                calendars=[{"id": "cal-1", "summary": "HCIP Execution"}],
                events=[open_ev, done_ev, orphan_ev],
            )
            res_prune = GcalSyncer(paths).sync_tasks(
                [open_task, done_task], prune_stale=True, service=svc_prune
            )
            self.assertEqual(
                res_prune,
                {"created": 0, "updated": 0, "skipped": 1, "pruned": 2, "dry_run": False},
            )
            deleted_ids = sorted(ev_id for _, ev_id in svc_prune.state["deleted"])
            self.assertEqual(deleted_ids, ["ev-done", "ev-orphan"])

    def test_sync_tasks_dryrun(self) -> None:
        """Report create/update/skip/prune counts without remote API mutations."""
        with tempfile.TemporaryDirectory() as td:
            paths = WorkspacePaths(projects_root=Path(td))
            t_keep = _make_task("T1", "Unchanged")
            t_edit = _make_task("T2", "Changed title")
            t_new = _make_task("T3", "Brand new")
            keep_ev = {**GcalSyncer.build_task_event(t_keep), "id": "ev-1"}
            edit_ev = {
                "id": "ev-2",
                "extendedProperties": {
                    "private": {
                        "hcipManaged": "true",
                        "hcipTaskId": "T2",
                        "mxyPayloadHash": "stale",
                    }
                },
            }
            stale_ev = {
                "id": "ev-old",
                "extendedProperties": {
                    "private": {"hcipManaged": "true", "hcipTaskId": "T9"}
                },
            }
            svc = _FakeGcalService(
                calendars=[{"id": "cal-1", "summary": "HCIP Execution"}],
                events=[keep_ev, edit_ev, stale_ev],
            )
            summary = GcalSyncer(paths).sync_tasks(
                [t_keep, t_edit, t_new],
                ticklers=[_make_tickler("tickler.new")],
                dry_run=True,
                prune_stale=True,
                service=svc,
            )
            self.assertEqual(
                summary,
                {"created": 2, "updated": 1, "skipped": 1, "pruned": 1, "dry_run": True},
            )
            self.assertEqual(svc.state["calendars_inserted"], [])
            self.assertEqual(svc.state["inserted"], [])
            self.assertEqual(svc.state["patched"], [])
            self.assertEqual(svc.state["deleted"], [])

            svc_empty = _FakeGcalService()
            summary_empty = GcalSyncer(paths).sync_tasks(
                [t_new], dry_run=True, service=svc_empty
            )
            self.assertEqual(
                summary_empty,
                {"created": 1, "updated": 0, "skipped": 0, "pruned": 0, "dry_run": True},
            )
            self.assertEqual(svc_empty.state["calendars_inserted"], [])
            self.assertEqual(svc_empty.state["inserted"], [])

    def test_makefile_gcaldry(self) -> None:
        """Verify zero-variable gcal-dry target in tasks/Makefile."""
        mk_text = (PROJECT_ROOT / "Makefile").read_text(encoding="utf-8")
        expected = 'gcal-dry:'
        cmd = 'sync_todos.py" --no-ingest --gcal --gcal-dry-run'
        self.assertTrue(expected in mk_text, f"Missing {expected!r} in Makefile")
        self.assertTrue(cmd in mk_text, f"Missing {cmd!r} in Makefile")


if __name__ == "__main__":
    unittest.main()
