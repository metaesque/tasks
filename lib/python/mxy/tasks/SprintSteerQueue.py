"""Per-sprint mid-flight steering queue and atomic .dynamic.md drop-file drainer."""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence

from .WorkspacePaths import WorkspacePaths

_SPRINT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")


class SprintSteerQueue:
    """Manages per-sprint steer.jsonl two-phase settlement and atomic .dynamic.md drains."""

    STATUS_PENDING = "PENDING"
    STATUS_STAGED = "STAGED"
    STATUS_DELIVERED = "DELIVERED"
    ACTIVE_STATUSES = frozenset({STATUS_PENDING, STATUS_STAGED})
    STEER_SUFFIX = ".steer.jsonl"
    DYNAMIC_SUFFIX = ".dynamic.md"
    MAX_NOTE_CHARS = 8000
    _LOCK = threading.Lock()

    def __init__(
        self,
        paths: WorkspacePaths,
        clock_fn: Optional[Callable[[], float]] = None,
    ) -> None:
        """Bind WorkspacePaths and optional wall-clock callable for timestamps."""
        self.paths = paths
        self._clock = clock_fn if clock_fn is not None else time.time

    @classmethod
    def _sanitizeSprintId(cls, raw_id: Any) -> str:
        """Validate and return a safe sprint_id filename stem."""
        clean = str(raw_id or "").strip()
        if not clean or not _SPRINT_ID_RE.match(clean) or ".." in clean:
            raise ValueError(f"Invalid sprint_id for steering queue: {raw_id!r}")
        return clean

    def _utcNowIso(self) -> str:
        """Return UTC ISO-8601 timestamp from injected clock."""
        dt = datetime.datetime.fromtimestamp(float(self._clock()), tz=datetime.timezone.utc)
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")

    def steerPath(self, sprint_id: str) -> Path:
        """Return gitignored tasks/data/sprints/<sprint_id>.steer.jsonl path."""
        sid = self._sanitizeSprintId(sprint_id)
        return self.paths.sprints_dir / f"{sid}{self.STEER_SUFFIX}"

    def dynamicPath(self, sprint_id: str) -> Path:
        """Return gitignored tasks/data/sprints/<sprint_id>.dynamic.md drop-file path."""
        sid = self._sanitizeSprintId(sprint_id)
        return self.paths.sprints_dir / f"{sid}{self.DYNAMIC_SUFFIX}"

    def _readEntriesLocked(self, path: Path) -> List[Dict[str, Any]]:
        """Read valid JSONL steering entries from path under _LOCK."""
        if not path.is_file():
            return []
        entries: List[Dict[str, Any]] = []
        for raw_ln in path.read_text(encoding="utf-8", errors="replace").splitlines():
            clean = raw_ln.strip()
            if not clean:
                continue
            try:
                obj = json.loads(clean)
            except ValueError:
                continue
            if isinstance(obj, dict) and obj.get("text"):
                entries.append(obj)
        return entries

    def _writeEntriesLocked(self, path: Path, entries: Sequence[Mapping[str, Any]]) -> None:
        """Atomically persist steering entries to path under _LOCK."""
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.parent / f".{path.name}.{os.getpid()}.{time.time_ns()}.tmp"
        body = "".join(json.dumps(dict(e), ensure_ascii=False) + "\n" for e in entries)
        tmp.write_text(body, encoding="utf-8")
        tmp.replace(path)

    def loadEntries(self, sprint_id: str) -> List[Dict[str, Any]]:
        """Return all persisted steering entries for sprint_id."""
        path = self.steerPath(sprint_id)
        with self._LOCK:
            return self._readEntriesLocked(path)

    def _appendLocked(self, sprint_id: str, text: str, source: str) -> Dict[str, Any]:
        """Append one validated PENDING entry to steer.jsonl under _LOCK."""
        clean_text = str(text or "").strip()
        if not clean_text:
            raise ValueError("Steering note text must be non-empty.")
        if len(clean_text) > self.MAX_NOTE_CHARS:
            clean_text = clean_text[: self.MAX_NOTE_CHARS].rstrip()
        sid = self._sanitizeSprintId(sprint_id)
        path = self.paths.sprints_dir / f"{sid}{self.STEER_SUFFIX}"
        entries = self._readEntriesLocked(path)
        next_seq = len(entries) + 1
        rec: Dict[str, Any] = {
            "id": f"st_{next_seq:04d}",
            "sprint_id": sid,
            "status": self.STATUS_PENDING,
            "source": str(source or "cli").strip() or "cli",
            "text": clean_text,
            "created_at": self._utcNowIso(),
            "staged_batch_id": None,
            "staged_at": None,
            "delivered_batch_id": None,
            "delivered_at": None,
        }
        entries.append(rec)
        self._writeEntriesLocked(path, entries)
        return rec

    def enqueue(self, sprint_id: str, text: str, source: str = "cli") -> Dict[str, Any]:
        """Append a new PENDING steering note for sprint_id."""
        with self._LOCK:
            return self._appendLocked(sprint_id, text, source=source)

    def drainDynamicFile(self, sprint_id: str) -> Optional[Dict[str, Any]]:
        """Atomically rename, ingest, and unlink <sprint_id>.dynamic.md if present."""
        sid = self._sanitizeSprintId(sprint_id)
        dyn_path = self.paths.sprints_dir / f"{sid}{self.DYNAMIC_SUFFIX}"
        if not dyn_path.is_file():
            return None
        drain_path = (
            self.paths.sprints_dir
            / f"{sid}.dynamic.draining.{os.getpid()}.{time.time_ns()}.tmp"
        )
        try:
            dyn_path.rename(drain_path)
        except FileNotFoundError:
            return None
        except OSError:
            return None
        try:
            raw_text = drain_path.read_text(encoding="utf-8", errors="replace").strip()
            entry: Optional[Dict[str, Any]] = None
            if raw_text:
                with self._LOCK:
                    entry = self._appendLocked(sid, raw_text, source="dynamic_md")
        finally:
            try:
                drain_path.unlink()
            except OSError:
                pass
        return entry

    @staticmethod
    def _collectDoneBatchIds(
        ledger: Optional[Mapping[str, Any]],
        completed_batch_ids: Optional[Sequence[str]],
    ) -> tuple[set[str], bool]:
        """Extract completed batch IDs and terminal sprint flag from ledger and overrides."""
        done_ids: set[str] = {str(b).strip() for b in (completed_batch_ids or ()) if str(b).strip()}
        is_terminal = False
        if isinstance(ledger, Mapping):
            st = str(ledger.get("status") or "").strip().upper()
            is_terminal = st in {"COMPLETED", "SUPERSEDED"}
            batches = ledger.get("batches")
            if isinstance(batches, list):
                for b in batches:
                    if isinstance(b, Mapping):
                        bst = str(b.get("status") or "").strip().upper()
                        bid = str(b.get("id") or "").strip()
                        if bid and bst in {"DONE", "SKIPPED"}:
                            done_ids.add(bid)
        return done_ids, is_terminal

    def _settleEntriesLocked(
        self,
        entries: List[Dict[str, Any]],
        done_ids: set[str],
        is_terminal: bool,
        incoming_batch_id: Optional[str] = None,
    ) -> int:
        """Transition eligible STAGED entries to DELIVERED in place and return count."""
        now_iso = self._utcNowIso()
        settled = 0
        for rec in entries:
            if rec.get("status") != self.STATUS_STAGED:
                continue
            s_bid = str(rec.get("staged_batch_id") or "").strip()
            should_settle = is_terminal or (s_bid and s_bid in done_ids)
            if not should_settle and incoming_batch_id and s_bid and s_bid != incoming_batch_id:
                should_settle = True
            if should_settle:
                rec["status"] = self.STATUS_DELIVERED
                rec["delivered_batch_id"] = s_bid or incoming_batch_id
                rec["delivered_at"] = now_iso
                settled += 1
        return settled

    def reconcileLedger(
        self,
        sprint_id: str,
        ledger: Optional[Mapping[str, Any]] = None,
        completed_batch_ids: Optional[Sequence[str]] = None,
    ) -> int:
        """Settle STAGED entries whose batch finished according to ledger or overrides."""
        path = self.steerPath(sprint_id)
        done_ids, is_terminal = self._collectDoneBatchIds(ledger, completed_batch_ids)
        if not done_ids and not is_terminal:
            return 0
        with self._LOCK:
            entries = self._readEntriesLocked(path)
            if not entries:
                return 0
            settled = self._settleEntriesLocked(entries, done_ids, is_terminal)
            if settled > 0:
                self._writeEntriesLocked(path, entries)
            return settled

    def stageForBatch(
        self,
        sprint_id: str,
        batch_id: str,
        drain_dynamic: bool = True,
        ledger: Optional[Mapping[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Drain .dynamic.md, settle prior batches, and stage PENDING notes for batch_id."""
        sid = self._sanitizeSprintId(sprint_id)
        bid = str(batch_id or "").strip()
        if not bid:
            raise ValueError("batch_id must be non-empty when staging steering notes.")
        drained = self.drainDynamicFile(sid) if drain_dynamic else None
        done_ids, is_terminal = self._collectDoneBatchIds(ledger, None)
        path = self.paths.sprints_dir / f"{sid}{self.STEER_SUFFIX}"
        now_iso = self._utcNowIso()
        with self._LOCK:
            entries = self._readEntriesLocked(path)
            settled = self._settleEntriesLocked(entries, done_ids, is_terminal, incoming_batch_id=bid)
            changed = settled > 0
            for rec in entries:
                if rec.get("status") == self.STATUS_PENDING:
                    rec["status"] = self.STATUS_STAGED
                    rec["staged_batch_id"] = bid
                    rec["staged_at"] = now_iso
                    changed = True
            if changed:
                self._writeEntriesLocked(path, entries)
            staged = [
                dict(r) for r in entries
                if r.get("status") == self.STATUS_STAGED and r.get("staged_batch_id") == bid
            ]
            counts = self._countStatuses(entries)
        return {
            "sprint_id": sid,
            "batch_id": bid,
            "drained_dynamic": drained is not None,
            "settled_count": settled,
            "staged_entries": staged,
            **counts,
        }

    def clear(self, sprint_id: str, include_delivered: bool = False) -> int:
        """Remove pending/staged (or all) steering entries for sprint_id and return count."""
        path = self.steerPath(sprint_id)
        with self._LOCK:
            entries = self._readEntriesLocked(path)
            if not entries:
                return 0
            if include_delivered:
                kept: List[Dict[str, Any]] = []
            else:
                kept = [r for r in entries if r.get("status") == self.STATUS_DELIVERED]
            removed = len(entries) - len(kept)
            if removed > 0:
                self._writeEntriesLocked(path, kept)
            return removed

    @classmethod
    def _countStatuses(cls, entries: Sequence[Mapping[str, Any]]) -> Dict[str, int]:
        """Count pending, staged, delivered, and total steering entries."""
        p_cnt = sum(1 for r in entries if r.get("status") == cls.STATUS_PENDING)
        s_cnt = sum(1 for r in entries if r.get("status") == cls.STATUS_STAGED)
        d_cnt = sum(1 for r in entries if r.get("status") == cls.STATUS_DELIVERED)
        return {
            "pending_count": p_cnt,
            "staged_count": s_cnt,
            "delivered_count": d_cnt,
            "total_count": len(entries),
        }

    def getStatusSummary(
        self,
        sprint_id: str,
        drain_dynamic: bool = True,
        ledger: Optional[Mapping[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Drain .dynamic.md, reconcile ledger deliveries, and return status summary."""
        sid = self._sanitizeSprintId(sprint_id)
        drained = self.drainDynamicFile(sid) if drain_dynamic else None
        settled = self.reconcileLedger(sid, ledger=ledger) if ledger is not None else 0
        entries = self.loadEntries(sid)
        active = [dict(r) for r in entries if r.get("status") in self.ACTIVE_STATUSES]
        previews = [
            f"[{r.get('id')}|{r.get('status')}] "
            + " ".join(str(r.get("text") or "").split())[:96]
            for r in active[:5]
        ]
        return {
            "sprint_id": sid,
            "steer_path": self.paths.format_rel(self.steerPath(sid)),
            "dynamic_path": self.paths.format_rel(self.dynamicPath(sid)),
            "drained_dynamic": drained is not None,
            "settled_count": settled,
            "active_entries": active,
            "previews": previews,
            **self._countStatuses(entries),
        }

    @classmethod
    def formatPreflightBanner(
        cls,
        entries: Sequence[Mapping[str, Any]],
        sprint_id: str = "",
        batch_id: str = "",
    ) -> str:
        """Render prominent backtick-free Markdown banner for top of Pre-Batch Contract."""
        active = [e for e in (entries or ()) if isinstance(e, Mapping) and str(e.get("text") or "").strip()]
        if not active:
            return ""
        scope = ", ".join(p for p in (f"sprint={sprint_id}" if sprint_id else "", f"batch={batch_id}" if batch_id else "") if p)
        hdr = f"### OPERATOR MID-SPRINT STEERING INTERJECTIONS ({scope})" if scope else "### OPERATOR MID-SPRINT STEERING INTERJECTIONS"
        lines = [
            hdr,
            "- **Priority Mid-Flight Guidance:** Incorporate these operator notes before editing batch files:",
        ]
        for rec in active:
            rid = str(rec.get("id") or "steer")
            src = str(rec.get("source") or "cli")
            body = str(rec.get("text") or "").replace("`", "").strip()
            body_lines = [ln.rstrip() for ln in body.splitlines() if ln.strip()]
            first = body_lines[0] if body_lines else ""
            lines.append(f"- **[{rid} | {src}]** {first}")
            for extra in body_lines[1:]:
                lines.append(f"  {extra}")
        return "\n".join(lines) + "\n"

    @classmethod
    def registerCliParser(cls, subparsers: Any, shared_parent: Any) -> Any:
        """Register the steer subcommand on chatx_sprint.py argparse subparsers."""
        p_steer = subparsers.add_parser(
            "steer",
            parents=[shared_parent],
            help="Queue, inspect, or clear mid-sprint steering notes and .dynamic.md drops.",
        )
        p_steer.add_argument(
            "steer_op",
            nargs="?",
            default="status",
            choices=("status", "list", "add", "clear"),
            help="Steer operation: status, list, add, or clear.",
        )
        p_steer.add_argument(
            "steer_args",
            nargs="*",
            default=[],
            help="Optional SPRINT_ID and/or note text.",
        )
        p_steer.add_argument("-s", "--sprint-id", dest="sprint_id", default=None, metavar="ID", help="Target sprint_id (defaults to active/latest).")
        p_steer.add_argument("-m", "--message", "--text", dest="steer_text", default=None, metavar="TEXT", help="Steering note text for add.")
        p_steer.add_argument("-f", "--file", dest="steer_file", default=None, metavar="FILE", help="Read steering note text from FILE for add.")
        p_steer.add_argument("--chat-scope", default=None, metavar="SCOPE", help="Resolve sprint by chat scope.")
        p_steer.add_argument("--session-id", default=None, metavar="SESSION", help="Resolve sprint by session identifier.")
        p_steer.add_argument("--all", dest="clear_all", action="store_true", default=False, help="Also clear DELIVERED entries when running clear.")
        return p_steer

    @classmethod
    def _resolveCliSteerTarget(
        cls,
        ns: argparse.Namespace,
        op: str,
        store: Any,
        resolve_sprint_fn: Callable[..., Optional[str]],
    ) -> tuple[Optional[str], Optional[str]]:
        """Extract (target_sprint_id, note_text) from steer CLI arguments."""
        pos = [str(a) for a in (getattr(ns, "steer_args", None) or ())]
        explicit_sid = getattr(ns, "sprint_id", None)
        note_text = getattr(ns, "steer_text", None)
        note_file = getattr(ns, "steer_file", None)
        if note_file:
            note_text = Path(str(note_file)).expanduser().resolve().read_text(encoding="utf-8")
        if op == "add":
            if not explicit_sid and note_text is None and len(pos) >= 2:
                explicit_sid, note_text = pos[0], " ".join(pos[1:])
            elif note_text is None and len(pos) >= 1:
                note_text = " ".join(pos)
            elif not explicit_sid and len(pos) >= 1:
                explicit_sid = pos[0]
        elif not explicit_sid and pos:
            explicit_sid = pos[0]
        target_sid = resolve_sprint_fn(
            store,
            sprint_id=explicit_sid,
            chat_scope=getattr(ns, "chat_scope", None),
            session_id=getattr(ns, "session_id", None),
        )
        return target_sid, note_text

    @classmethod
    def _writeCliError(cls, msg: str, json_output: bool, out: Any, err: Any) -> int:
        """Write JSON or stderr error message and return exit code 1."""
        if json_output:
            out.write(json.dumps({"ok": False, "error": msg}, indent=2) + "\n")
        else:
            err.write(msg + "\n")
        return 1

    @classmethod
    def executeCliSteer(
        cls,
        ns: argparse.Namespace,
        store: Any,
        resolve_sprint_fn: Callable[..., Optional[str]],
        json_output: bool,
        out: Any,
        err: Any,
    ) -> int:
        """Execute chatx_sprint.py steer status, list, add, or clear subcommand."""
        op = str(getattr(ns, "steer_op", "status") or "status").strip().lower()
        try:
            target_sid, note_text = cls._resolveCliSteerTarget(ns, op, store, resolve_sprint_fn)
        except OSError as exc:
            return cls._writeCliError(str(exc), json_output, out, err)
        if not target_sid:
            return cls._writeCliError("No active or matching sprint found for steer.", json_output, out, err)
        queue = cls(store.paths)
        ledger = store.load_ledger(target_sid)
        try:
            if op == "add":
                entry = queue.enqueue(target_sid, str(note_text or ""), source="cli")
                payload: Dict[str, Any] = {"ok": True, "command": "steer", "steer_op": "add", "sprint_id": target_sid, "entry": entry}
            elif op == "clear":
                cleared = queue.clear(target_sid, include_delivered=bool(getattr(ns, "clear_all", False)))
                payload = {"ok": True, "command": "steer", "steer_op": "clear", "sprint_id": target_sid, "cleared_count": cleared}
            else:
                summary = queue.getStatusSummary(target_sid, drain_dynamic=True, ledger=ledger)
                entries = queue.loadEntries(target_sid)
                payload = {"ok": True, "command": "steer", "steer_op": op, **summary, "entries": entries}
        except ValueError as exc:
            return cls._writeCliError(str(exc), json_output, out, err)

        if json_output:
            out.write(json.dumps(payload, indent=2) + "\n")
            return 0
        if op == "add":
            ent = payload["entry"]
            out.write(f"[STEER QUEUED] {target_sid} {ent['id']} ({ent['status']})\n")
        elif op == "clear":
            out.write(f"[STEER CLEARED] {target_sid} count={payload['cleared_count']}\n")
        else:
            out.write(
                f"[STEER] {target_sid} pending={payload['pending_count']} "
                f"staged={payload['staged_count']} delivered={payload['delivered_count']}\n"
            )
            for rec in payload.get("entries") or []:
                snip = " ".join(str(rec.get("text") or "").split())[:52]
                out.write(f"  - {rec.get('id')} [{rec.get('status')}] ({rec.get('source')}) {snip}\n")
        return 0
