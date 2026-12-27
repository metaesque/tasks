"""Persistent accumulating operator runbook store and CLI handler for sprints."""

from __future__ import annotations

import datetime
import json
import re
import threading
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from mxy.core import workspace  # AtomicFileWriter
from .CaptureDirectiveValidator import CaptureDirectiveValidator
from .WorkspacePaths import WorkspacePaths


class OperatorRunbookStore:
    """Accumulates per-sprint manual_actions in JSON and OPERATOR_RUNBOOK.md."""

    SCHEMA_VERSION = 1
    JSON_FILENAME = "operator_runbook.json"
    MARKDOWN_FILENAME = "OPERATOR_RUNBOOK.md"
    _LOCK = threading.RLock()

    def __init__(
        self,
        paths: WorkspacePaths,
        json_path: Optional[Path] = None,
        markdown_path: Optional[Path] = None,
        clock_fn: Optional[Callable[[], str]] = None,
    ) -> None:
        """Bind WorkspacePaths, runbook JSON/Markdown paths, and UTC clock seam."""
        self.paths: WorkspacePaths = paths
        data_dir = self.paths.projects_root / "tasks" / "data"
        self.json_path: Path = (
            Path(json_path).expanduser().resolve()
            if json_path is not None
            else (data_dir / self.JSON_FILENAME)
        )
        self.markdown_path: Path = (
            Path(markdown_path).expanduser().resolve()
            if markdown_path is not None
            else (data_dir / self.MARKDOWN_FILENAME)
        )
        self._clock_fn = clock_fn or self._utc_now_iso

    @staticmethod
    def _utc_now_iso() -> str:
        """Return current UTC timestamp formatted as YYYY-MM-DDTHH:MM:SSZ."""
        return datetime.datetime.now(datetime.timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )

    @staticmethod
    def _fence_for_content(text: str, min_ticks: int = 3) -> str:
        """Return a backtick fence strictly longer than any run inside text."""
        tick = chr(96)
        longest = max((len(m.group(0)) for m in re.finditer(r"`+", text or "")), default=0)
        return tick * max(min_ticks, longest + 1)

    @staticmethod
    def _action_key(item: Mapping[str, Any]) -> Tuple[str, str]:
        """Build case-insensitive deduplication key from action title and command."""
        return (
            str(item.get("title") or "").strip().lower(),
            str(item.get("command") or "").strip().lower(),
        )

    @classmethod
    def _compute_entry_status(cls, actions: Sequence[Mapping[str, Any]]) -> str:
        """Derive sprint runbook status from normalized action checklist items."""
        if not actions:
            return "DONE"
        return "DONE" if all(bool(a.get("done")) for a in actions) else "PENDING"

    def load(self) -> Dict[str, Any]:
        """Load tasks/data/operator_runbook.json or return an empty runbook dict."""
        with self._LOCK:
            empty: Dict[str, Any] = {
                "schema_version": self.SCHEMA_VERSION,
                "updated_at": None,
                "sprints": [],
            }
            if not self.json_path.is_file():
                return empty
            try:
                loaded = json.loads(self.json_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return empty
            if not isinstance(loaded, dict) or not isinstance(loaded.get("sprints"), list):
                return empty
            sprints = [dict(s) for s in loaded["sprints"] if isinstance(s, Mapping) and s.get("sprint_id")]
            return {
                "schema_version": self.SCHEMA_VERSION,
                "updated_at": loaded.get("updated_at"),
                "sprints": sprints,
            }

    def _save_and_render(self, payload: Dict[str, Any]) -> str:
        """Atomically persist operator_runbook.json and OPERATOR_RUNBOOK.md."""
        payload["schema_version"] = self.SCHEMA_VERSION
        self.json_path.parent.mkdir(parents=True, exist_ok=True)
        self.markdown_path.parent.mkdir(parents=True, exist_ok=True)
        workspace.AtomicFileWriter.writeJsonAtomic(self.json_path, payload, indent=2)
        rendered = self.render_runbook_markdown(payload)
        workspace.AtomicFileWriter.writeTextAtomic(self.markdown_path, rendered)
        return rendered

    def upsert_sprint_actions(
        self,
        sprint_id: str,
        title: str = "",
        manual_actions: Any = None,
        completed_batches: Optional[Sequence[str]] = None,
    ) -> Dict[str, Any]:
        """Accumulate or merge manual_actions for sprint_id without clobbering history."""
        norm_actions, err = CaptureDirectiveValidator.validate_manual_actions(
            manual_actions, "[OPERATOR_RUNBOOK]", "manual_actions"
        )
        if err is not None or norm_actions is None:
            raise ValueError(err or "Invalid manual_actions.")
        clean_sid = str(sprint_id or "sprint").strip() or "sprint"
        clean_title = str(title or clean_sid).strip() or clean_sid
        batches = [
            str(b).strip()
            for b in (completed_batches or ())
            if isinstance(b, str) and str(b).strip()
        ]
        now_iso = self._clock_fn()

        with self._LOCK:
            data = self.load()
            sprints: List[Dict[str, Any]] = data["sprints"]
            existing_idx = next(
                (
                    i
                    for i, s in enumerate(sprints)
                    if str(s.get("sprint_id") or "").strip().lower() == clean_sid.lower()
                ),
                None,
            )
            prior = sprints[existing_idx] if existing_idx is not None else None
            merged_actions: List[Dict[str, Any]] = []
            index_by_key: Dict[Tuple[str, str], int] = {}
            for old_act in (prior.get("actions") or ()) if isinstance(prior, Mapping) else ():
                if not isinstance(old_act, Mapping) or not str(old_act.get("title") or "").strip():
                    continue
                rec = {
                    "title": str(old_act["title"]).strip(),
                    "command": str(old_act.get("command") or "").strip(),
                    "note": str(old_act.get("note") or "").strip(),
                    "done": bool(old_act.get("done", False)),
                    "done_at": old_act.get("done_at"),
                }
                index_by_key[self._action_key(rec)] = len(merged_actions)
                merged_actions.append(rec)

            for inc in norm_actions:
                key = self._action_key(inc)
                if key in index_by_key:
                    cur = merged_actions[index_by_key[key]]
                    if inc.get("note") and not cur.get("note"):
                        cur["note"] = inc["note"]
                else:
                    index_by_key[key] = len(merged_actions)
                    merged_actions.append(
                        {
                            "title": inc["title"],
                            "command": inc.get("command") or "",
                            "note": inc.get("note") or "",
                            "done": False,
                            "done_at": None,
                        }
                    )

            eff_batches = batches or list((prior or {}).get("completed_batches") or [])
            status = self._compute_entry_status(merged_actions)
            done_at = (
                (prior or {}).get("done_at") or now_iso
                if status == "DONE"
                else None
            )
            entry: Dict[str, Any] = {
                "sprint_id": str((prior or {}).get("sprint_id") or clean_sid),
                "title": clean_title if title else str((prior or {}).get("title") or clean_title),
                "status": status,
                "completed_at": str((prior or {}).get("completed_at") or now_iso),
                "updated_at": now_iso,
                "done_at": done_at,
                "completed_batches": eff_batches,
                "actions": merged_actions,
            }
            if existing_idx is not None:
                sprints[existing_idx] = entry
            else:
                sprints.append(entry)
            data["updated_at"] = now_iso
            self._save_and_render(data)
            return dict(entry)

    def mark_done(self, sprint_id: str) -> Optional[Dict[str, Any]]:
        """Mark all operator actions for sprint_id completed and refresh Markdown."""
        want = str(sprint_id or "").strip().lower()
        if not want:
            return None
        with self._LOCK:
            data = self.load()
            target = next(
                (
                    s
                    for s in data["sprints"]
                    if str(s.get("sprint_id") or "").strip().lower() == want
                ),
                None,
            )
            if target is None:
                return None
            now_iso = self._clock_fn()
            for act in target.get("actions") or ():
                if isinstance(act, dict):
                    if not act.get("done"):
                        act["done_at"] = now_iso
                    act["done"] = True
            target["status"] = "DONE"
            target["done_at"] = target.get("done_at") or now_iso
            target["updated_at"] = now_iso
            data["updated_at"] = now_iso
            self._save_and_render(data)
            return dict(target)

    def mark_all_done(self) -> List[Dict[str, Any]]:
        """Mark all pending sprints and operator actions done and refresh Markdown."""
        with self._LOCK:
            data = self.load()
            now_iso = self._clock_fn()
            updated: List[Dict[str, Any]] = []
            for entry in data["sprints"]:
                acts = [a for a in (entry.get("actions") or ()) if isinstance(a, dict)]
                was_pending = (
                    str(entry.get("status") or "").upper() != "DONE"
                    or any(not a.get("done") for a in acts)
                )
                if not was_pending:
                    continue
                for act in acts:
                    if not act.get("done"):
                        act["done_at"] = now_iso
                    act["done"] = True
                entry["status"] = "DONE"
                entry["done_at"] = entry.get("done_at") or now_iso
                entry["updated_at"] = now_iso
                updated.append(dict(entry))
            if updated:
                data["updated_at"] = now_iso
                self._save_and_render(data)
            return updated

    def list_sprints(
        self, pending_only: bool = False, sprint_id: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """Return newest-first accumulated sprint entries with pending/done counts."""
        want = str(sprint_id or "").strip().lower()
        rows: List[Dict[str, Any]] = []
        for raw in reversed(self.load()["sprints"]):
            sid = str(raw.get("sprint_id") or "")
            if want and sid.lower() != want:
                continue
            acts = [dict(a) for a in (raw.get("actions") or ()) if isinstance(a, Mapping)]
            done_cnt = sum(1 for a in acts if a.get("done"))
            pend_cnt = len(acts) - done_cnt
            status = "DONE" if pend_cnt == 0 else "PENDING"
            if pending_only and pend_cnt == 0:
                continue
            rows.append(
                {
                    **raw,
                    "status": status,
                    "action_count": len(acts),
                    "pending_count": pend_cnt,
                    "done_count": done_cnt,
                    "actions": acts,
                }
            )
        return rows

    @classmethod
    def _render_action_bullets(cls, actions: Sequence[Mapping[str, Any]]) -> List[str]:
        """Render Markdown checklist bullets and fenced commands for action items."""
        if not actions:
            return ["No manual follow-up actions required."]
        lines: List[str] = []
        for item in actions:
            box = "x" if item.get("done") else " "
            lines.append(f"- [{box}] {item.get('title') or ''}")
            cmd = str(item.get("command") or "").strip()
            if cmd:
                fence = cls._fence_for_content(cmd, min_ticks=3)
                lines.extend([f"  {fence}sh", *[f"  {ln}" for ln in cmd.splitlines()], f"  {fence}"])
            note = str(item.get("note") or "").strip()
            if note:
                lines.append(f"  - Note: {note}")
        return lines

    @classmethod
    def render_last_sprint_markdown(cls, entry: Mapping[str, Any]) -> str:
        """Render single-sprint LAST_SPRINT_ACTIONS.md checklist from an entry."""
        title = str(entry.get("title") or entry.get("sprint_id") or "sprint")
        sid = str(entry.get("sprint_id") or "sprint")
        stamp = str(entry.get("updated_at") or entry.get("completed_at") or "")
        lines = [
            f"# Post-Sprint Manual Action Checklist: {title}",
            "",
            f"- Sprint ID: {sid}",
            f"- Completed At: {stamp}",
        ]
        batches = [str(b) for b in (entry.get("completed_batches") or ()) if str(b).strip()]
        if batches:
            lines.append(f"- Completed Batches: {', '.join(batches)}")
        lines.extend(["", "## Manual Actions", ""])
        lines.extend(cls._render_action_bullets(entry.get("actions") or ()))
        return "\n".join(lines).rstrip() + "\n"

    def render_runbook_markdown(self, payload: Optional[Mapping[str, Any]] = None) -> str:
        """Render accumulating OPERATOR_RUNBOOK.md newest-first across all sprints."""
        data = dict(payload) if isinstance(payload, Mapping) else self.load()
        sprints = [s for s in (data.get("sprints") or ()) if isinstance(s, Mapping)]
        pending_sprints = sum(
            1 for s in sprints if any(not a.get("done") for a in (s.get("actions") or ()))
        )
        lines = [
            "# MetaClaw Persistent Operator Runbook",
            "",
            f"- Total Sprints Recorded: {len(sprints)}",
            f"- Sprints With Pending Actions: {pending_sprints}",
            f"- Updated At: {data.get('updated_at') or '-'}",
            "",
        ]
        if not sprints:
            lines.append("No post-sprint manual actions recorded yet.")
            return "\n".join(lines).rstrip() + "\n"
        for entry in reversed(sprints):
            acts = [a for a in (entry.get("actions") or ()) if isinstance(a, Mapping)]
            st = self._compute_entry_status(acts)
            sid = entry.get("sprint_id") or "sprint"
            title = entry.get("title") or sid
            lines.extend(
                [
                    f"## [{st}] {sid}: {title}",
                    "",
                    f"- Completed At: {entry.get('completed_at') or '-'}",
                ]
            )
            batches = [str(b) for b in (entry.get("completed_batches") or ()) if str(b).strip()]
            if batches:
                lines.append(f"- Completed Batches: {', '.join(batches)}")
            if entry.get("done_at") and st == "DONE":
                lines.append(f"- Verified Done At: {entry['done_at']}")
            lines.append("")
            lines.extend(self._render_action_bullets(acts))
            lines.append("")
        return "\n".join(lines).rstrip() + "\n"

    @classmethod
    def _execute_cli_ack(
        cls,
        paths: WorkspacePaths,
        store: OperatorRunbookStore,
        ack_target: Optional[str],
        ack_all: bool,
        sprint_id: Optional[str],
        json_output: bool,
        out: Any,
        err: Any,
    ) -> int:
        """Handle 'chatx_sprint.py actions --ack <sprint_id|--all>' CLI operations."""
        raw_ack = str(ack_target or "").strip()
        if ack_all or raw_ack.lower() == "--all":
            updated_list = store.mark_all_done()
            res = {
                "ok": True,
                "command": "actions",
                "op": "ack",
                "all": True,
                "acknowledged_count": len(updated_list),
                "sprints": updated_list,
                "runbook_md_path": paths.format_rel(store.markdown_path),
                "runbook_json_path": paths.format_rel(store.json_path),
            }
            if json_output:
                out.write(json.dumps(res, indent=2) + "\n")
            else:
                out.write(
                    f"[RUNBOOK ACK] Marked {len(updated_list)} sprint(s) done.\n"
                )
            return 0
        clean_sid = (
            raw_ack if raw_ack and raw_ack != "__FLAG__" else str(sprint_id or "").strip()
        )
        if not clean_sid:
            msg = "actions --ack requires a target sprint_id or --all."
            if json_output:
                out.write(json.dumps({"ok": False, "error": msg}, indent=2) + "\n")
            else:
                err.write(msg + "\n")
            return 1
        updated = store.mark_done(clean_sid)
        if updated is None:
            msg = f"Sprint not found in operator runbook: {clean_sid}"
            if json_output:
                out.write(json.dumps({"ok": False, "error": msg}, indent=2) + "\n")
            else:
                err.write(msg + "\n")
            return 1
        res = {
            "ok": True,
            "command": "actions",
            "op": "ack",
            "all": False,
            "sprint": updated,
            "runbook_md_path": paths.format_rel(store.markdown_path),
            "runbook_json_path": paths.format_rel(store.json_path),
        }
        if json_output:
            out.write(json.dumps(res, indent=2) + "\n")
        else:
            out.write(
                f"[RUNBOOK ACK] {updated['sprint_id']} "
                f"({len(updated.get('actions') or ())} action(s) marked done)\n"
            )
        return 0

    @classmethod
    def execute_cli_actions(
        cls,
        paths: WorkspacePaths,
        action_op: str = "list",
        sprint_id: Optional[str] = None,
        pending_only: bool = False,
        ack: Optional[str] = None,
        ack_all: bool = False,
        json_output: bool = False,
        out: Any = None,
        err: Any = None,
    ) -> int:
        """Execute 'chatx_sprint.py actions [list|done|--ack]' CLI subcommands."""
        store = cls(paths)
        if ack is not None or ack_all:
            return cls._execute_cli_ack(
                paths, store, ack, bool(ack_all), sprint_id, json_output, out, err
            )
        op = str(action_op or "list").strip().lower()
        if op == "done":
            clean_sid = str(sprint_id or "").strip()
            if not clean_sid:
                msg = "actions done requires a target sprint_id."
                if json_output:
                    out.write(json.dumps({"ok": False, "error": msg}, indent=2) + "\n")
                else:
                    err.write(msg + "\n")
                return 1
            updated = store.mark_done(clean_sid)
            if updated is None:
                msg = f"Sprint not found in operator runbook: {clean_sid}"
                if json_output:
                    out.write(json.dumps({"ok": False, "error": msg}, indent=2) + "\n")
                else:
                    err.write(msg + "\n")
                return 1
            res = {
                "ok": True,
                "command": "actions",
                "op": "done",
                "sprint": updated,
                "runbook_md_path": paths.format_rel(store.markdown_path),
                "runbook_json_path": paths.format_rel(store.json_path),
            }
            if json_output:
                out.write(json.dumps(res, indent=2) + "\n")
            else:
                out.write(
                    f"[RUNBOOK DONE] {updated['sprint_id']} "
                    f"({len(updated.get('actions') or ())} action(s) marked done)\n"
                )
            return 0

        rows = store.list_sprints(pending_only=pending_only, sprint_id=sprint_id)
        payload = {
            "ok": True,
            "command": "actions",
            "op": "list",
            "pending_only": bool(pending_only),
            "sprint_count": len(rows),
            "pending_sprint_count": sum(1 for r in rows if r["pending_count"] > 0),
            "runbook_md_path": paths.format_rel(store.markdown_path),
            "runbook_json_path": paths.format_rel(store.json_path),
            "sprints": rows,
        }
        if json_output:
            out.write(json.dumps(payload, indent=2) + "\n")
            return 0
        if not rows:
            out.write("No operator runbook actions found.\n")
            return 0
        for row in rows:
            out.write(
                f"[{row['status']}] {row['sprint_id']} ({row['done_count']}/{row['action_count']} done) - {row['title']}\n"
            )
            for act in row["actions"]:
                box = "x" if act.get("done") else " "
                cmd_sfx = f" :: {act['command']}" if act.get("command") else ""
                out.write(f"  [{box}] {act['title']}{cmd_sfx}\n")
        return 0
