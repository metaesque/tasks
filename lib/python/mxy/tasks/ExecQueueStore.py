"""Persistent human-gated [EXEC] queue store and GET /status peek provider."""

import datetime
import hmac
import json
import os
import secrets
import stat
import sys
import threading
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Union

_TODO_LIB = Path(__file__).resolve().parents[2]
_COMMON_LIB = Path(__file__).resolve().parents[5] / "core" / "lib" / "python"
for _p in (_TODO_LIB, _COMMON_LIB):
    if _p.is_dir() and str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from mxy.core.workspace.AtomicFileWriter import AtomicFileWriter  # noqa: E402
from mxy.tasks.EmacsPromptExtractor import EmacsPromptExtractor  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class ExecQueueStore:
    """Manages pending and historical human-gated [EXEC] items in tasks/data/.exec_queue."""

    SCHEMA_VERSION = 1
    STATUS_PENDING = "PENDING"
    STATUS_RUNNING = "RUNNING"
    STATUS_COMPLETED = "COMPLETED"
    STATUS_SKIPPED = "SKIPPED"
    STATUS_KILLED = "KILLED"
    STATUS_FAILED = "FAILED"
    TERMINAL_STATUSES = frozenset(
        {STATUS_COMPLETED, STATUS_SKIPPED, STATUS_KILLED, STATUS_FAILED}
    )
    ALL_STATUSES = frozenset(
        {
            STATUS_PENDING,
            STATUS_RUNNING,
            STATUS_COMPLETED,
            STATUS_SKIPPED,
            STATUS_KILLED,
            STATUS_FAILED,
        }
    )
    MAX_RETAINED_ITEMS = 200
    _GLOBAL_LOCK = threading.RLock()

    AUTH_TOKEN_FILENAME = ".exec_auth_token"
    EXEC_TOKEN_HEADER = "X-Wmc-Exec-Token"
    VALID_MODES = ("stage", "send")

    def auth_token_path(self) -> Path:
        """Return canonical 0600 CSPRNG secret path at tasks/data/.exec_auth_token."""
        return self.paths.todo_engine_data_dir / self.AUTH_TOKEN_FILENAME

    def ensure_auth_token(self) -> str:
        """Mint or load the 0600 256-bit hex secret at tasks/data/.exec_auth_token."""
        with self._GLOBAL_LOCK:
            tok_path = self.auth_token_path()
            tok_path.parent.mkdir(parents=True, exist_ok=True)
            if tok_path.exists() and not tok_path.is_symlink() and tok_path.is_file():
                try:
                    existing = tok_path.read_text(encoding="utf-8").strip()
                except OSError:
                    existing = ""
                if len(existing) >= 32:
                    try:
                        if stat.S_IMODE(tok_path.stat().st_mode) != 0o600:
                            os.chmod(tok_path, 0o600)
                    except OSError:
                        pass
                    return existing
            if tok_path.is_symlink():
                tok_path.unlink()
            token = secrets.token_hex(32)
            tmp_path = tok_path.parent / f".exec_auth_token.{os.getpid()}.{secrets.token_hex(4)}.tmp"
            fd = os.open(str(tmp_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            try:
                os.write(fd, f"{token}\n".encode("utf-8"))
                os.fsync(fd)
            finally:
                os.close(fd)
            os.chmod(tmp_path, 0o600)
            os.replace(tmp_path, tok_path)
            os.chmod(tok_path, 0o600)
            return token

    def verify_auth_token(self, candidate: Optional[Any]) -> bool:
        """Verify candidate token in constant time against tasks/data/.exec_auth_token."""
        if not isinstance(candidate, str):
            return False
        clean_cand = candidate.strip()
        if not clean_cand:
            return False
        expected = self.ensure_auth_token()
        return hmac.compare_digest(clean_cand.encode("utf-8"), expected.encode("utf-8"))

    def __init__(self, paths: WorkspacePaths) -> None:
        """Bind WorkspacePaths and initialize the .exec_queue directory."""
        self.paths = paths

    @staticmethod
    def utc_now_iso() -> str:
        """Return current UTC timestamp formatted as YYYY-MM-DDTHH:MM:SSZ."""
        return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    def queue_path(self) -> Path:
        """Return canonical JSON ledger path at tasks/data/.exec_queue/exec_queue.json."""
        return self.paths.todo_engine_data_dir / ".exec_queue" / "exec_queue.json"

    @staticmethod
    def normalize_selector(raw_selector: Any) -> Optional[str]:
        """Normalize a #N, integer N, 'next', or exec_id selector token."""
        if raw_selector is None:
            return None
        if isinstance(raw_selector, int) and not isinstance(raw_selector, bool):
            return f"#{raw_selector}" if raw_selector > 0 else None
        s = str(raw_selector).strip()
        if not s or s.lower() == "next":
            return None
        if s.startswith("#") and s[1 :].isdigit():
            return f"#{int(s[1 :])}"
        if s.isdigit():
            return f"#{int(s)}"
        return s

    def _load_unlocked(self) -> Dict[str, Any]:
        q_path = self.queue_path()
        if not q_path.is_file():
            return {"schema_version": self.SCHEMA_VERSION, "next_seq": 1, "items": []}
        try:
            raw = json.loads(q_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"schema_version": self.SCHEMA_VERSION, "next_seq": 1, "items": []}
        if not isinstance(raw, dict):
            return {"schema_version": self.SCHEMA_VERSION, "next_seq": 1, "items": []}
        items = raw.get("items") if isinstance(raw.get("items"), list) else []
        max_seq = max(
            (int(it.get("seq") or 0) for it in items if isinstance(it, dict)),
            default=0,
        )
        next_seq = max(int(raw.get("next_seq") or 1), max_seq + 1)
        return {
            "schema_version": self.SCHEMA_VERSION,
            "next_seq": next_seq,
            "updated_at": raw.get("updated_at") or "",
            "items": [dict(it) for it in items if isinstance(it, dict)],
        }

    def _save_unlocked(self, state: Dict[str, Any]) -> None:
        items: List[Dict[str, Any]] = state.get("items") or []
        if len(items) > self.MAX_RETAINED_ITEMS:
            active = [
                it for it in items if it.get("status") not in self.TERMINAL_STATUSES
            ]
            done = [it for it in items if it.get("status") in self.TERMINAL_STATUSES]
            keep_done = max(0, self.MAX_RETAINED_ITEMS - len(active))
            merged = active + done[-keep_done :] if keep_done > 0 else active
            merged.sort(key=lambda r: int(r.get("seq") or 0))
            state["items"] = merged
        state["updated_at"] = self.utc_now_iso()
        q_path = self.queue_path()
        q_path.parent.mkdir(parents=True, exist_ok=True)
        AtomicFileWriter.write_json_atomic(q_path, state)

    @staticmethod
    def _truncate_preview(text: str, max_len: int = 56) -> str:
        first_ln = " ; ".join(
            ln.strip()
            for ln in (text or "").splitlines()
            if ln.strip() and not ln.strip().startswith("#")
        )
        if len(first_ln) <= max_len:
            return first_ln
        return first_ln[: max(8, max_len - 3)].rstrip() + "..."

    def enqueue_block(
        self,
        raw_or_parsed: Union[str, Mapping[str, Any]],
        source_label: str = "capture",
        chat_scope: Optional[str] = None,
        session_id: Optional[str] = None,
        tab_id: Optional[Any] = None,
        mode: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Validate and append one human-gated [EXEC] item in PENDING state."""
        raw_mode = mode
        if isinstance(raw_or_parsed, Mapping):
            if raw_mode is None:
                if raw_or_parsed.get("mode") is not None:
                    raw_mode = str(raw_or_parsed.get("mode"))
                elif raw_or_parsed.get("should_send") or raw_or_parsed.get("shouldSend"):
                    raw_mode = "send"
            cmd_str = str(raw_or_parsed.get("command") or "").strip()
            cwd_str = str(raw_or_parsed.get("cwd") or ".").strip() or "."
            raw_body = str(raw_or_parsed.get("raw") or raw_or_parsed.get("raw_text") or "")
            if not cmd_str and raw_body:
                parsed, err = EmacsPromptExtractor.parse_exec_payload(
                    raw_body, paths=self.paths
                )
                if err is not None or parsed is None:
                    raise ValueError(err or "Invalid [EXEC] block.")
            else:
                synth = f"cwd: {cwd_str}\n{cmd_str}" if cwd_str != "." else cmd_str
                parsed, err = EmacsPromptExtractor.parse_exec_payload(
                    synth, paths=self.paths
                )
                if err is not None or parsed is None:
                    raise ValueError(err or "Invalid [EXEC] payload.")
                if raw_or_parsed.get("comment"):
                    parsed["comment"] = str(raw_or_parsed["comment"])
                if raw_or_parsed.get("title"):
                    parsed["title"] = str(raw_or_parsed["title"])
        else:
            parsed, err = EmacsPromptExtractor.parse_exec_payload(
                str(raw_or_parsed or ""), paths=self.paths
            )
            if err is not None or parsed is None:
                raise ValueError(err or "Invalid [EXEC] block.")

        eff_mode = str(raw_mode or "stage").strip().lower()
        if eff_mode not in self.VALID_MODES:
            raise ValueError(
                f"Unsupported [EXEC] mode '{raw_mode}' (expected stage or send)."
            )

        with self._GLOBAL_LOCK:
            state = self._load_unlocked()
            seq = int(state["next_seq"])
            state["next_seq"] = seq + 1
            now_iso = self.utc_now_iso()
            exec_id = f"exec-{seq:04d}-{secrets.token_hex(3)}"
            record: Dict[str, Any] = {
                "seq": seq,
                "selector": f"#{seq}",
                "exec_id": exec_id,
                "status": self.STATUS_PENDING,
                "mode": eff_mode,
                "cwd": parsed["cwd"],
                "command": parsed["command"],
                "preview": self._truncate_preview(parsed["command"], 56),
                "comment": parsed.get("comment") or "",
                "title": parsed.get("title") or "",
                "source_label": str(source_label or "capture"),
                "chat_scope": str(chat_scope) if chat_scope else None,
                "session_id": str(session_id) if session_id else None,
                "tab_id": tab_id,
                "created_at": now_iso,
                "updated_at": now_iso,
                "started_at": None,
                "finished_at": None,
                "exit_code": None,
                "pid": None,
                "pgid": None,
                "log_rel_path": None,
                "output_bytes": 0,
                "staged_item_id": None,
                "error": None,
            }
            state["items"].append(record)
            self._save_unlocked(state)
            return dict(record)

    def enqueue_many(
        self,
        items: Sequence[Union[str, Mapping[str, Any]]],
        source_label: str = "capture",
        chat_scope: Optional[str] = None,
        session_id: Optional[str] = None,
        tab_id: Optional[Any] = None,
        mode: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Enqueue a sequence of [EXEC] payloads and return their persisted records."""
        created: List[Dict[str, Any]] = []
        for entry in items:
            created.append(
                self.enqueue_block(
                    entry,
                    source_label=source_label,
                    chat_scope=chat_scope,
                    session_id=session_id,
                    tab_id=tab_id,
                    mode=mode,
                )
            )
        return created

    @staticmethod
    def _match_record(
        items: Sequence[Dict[str, Any]],
        norm_sel: Optional[str],
        default_statuses: Tuple[str, ...] = ("PENDING",),
    ) -> Optional[Dict[str, Any]]:
        if norm_sel is None:
            for it in items:
                if it.get("status") in default_statuses:
                    return it
            return None
        if norm_sel.startswith("#") and norm_sel[1 :].isdigit():
            want_seq = int(norm_sel[1 :])
            for it in items:
                if int(it.get("seq") or 0) == want_seq:
                    return it
            return None
        for it in items:
            if str(it.get("exec_id") or "") == norm_sel:
                return it
        return None

    def list_items(
        self,
        status_filter: Optional[str] = None,
        include_terminal: bool = True,
        limit: int = 50,
    ) -> List[Dict[str, Any]]:
        """List persisted [EXEC] items filtered by optional status or active-only flag."""
        want_st = status_filter.strip().upper() if status_filter else None
        with self._GLOBAL_LOCK:
            items = self._load_unlocked()["items"]
        filtered: List[Dict[str, Any]] = []
        for it in items:
            st = str(it.get("status") or "")
            if want_st and st != want_st:
                continue
            if not include_terminal and st in self.TERMINAL_STATUSES:
                continue
            filtered.append(dict(it))
        if limit > 0 and len(filtered) > limit:
            filtered = filtered[-limit :]
        return filtered

    def get_item(self, selector: Optional[Any] = None) -> Optional[Dict[str, Any]]:
        """Retrieve a queued [EXEC] item by #N / exec_id, or oldest PENDING when None."""
        norm_sel = self.normalize_selector(selector)
        with self._GLOBAL_LOCK:
            items = self._load_unlocked()["items"]
            found = self._match_record(
                items, norm_sel, default_statuses=(self.STATUS_PENDING,)
            )
            return dict(found) if found is not None else None

    def update_item(self, selector: Any, **fields: Any) -> Optional[Dict[str, Any]]:
        """Update mutable status and execution telemetry fields on a queued [EXEC] item."""
        norm_sel = self.normalize_selector(selector)
        with self._GLOBAL_LOCK:
            state = self._load_unlocked()
            target = self._match_record(
                state["items"],
                norm_sel,
                default_statuses=(self.STATUS_RUNNING, self.STATUS_PENDING),
            )
            if target is None:
                return None
            if "status" in fields and fields["status"] is not None:
                up_st = str(fields["status"]).strip().upper()
                if up_st not in self.ALL_STATUSES:
                    raise ValueError(f"Unsupported ExecQueueStore status: {up_st}")
                fields["status"] = up_st
            if "mode" in fields and fields["mode"] is not None:
                up_mode = str(fields["mode"]).strip().lower()
                if up_mode not in self.VALID_MODES:
                    raise ValueError(f"Unsupported [EXEC] mode: {up_mode}")
                fields["mode"] = up_mode
            allowed_keys = {
                "status",
                "mode",
                "started_at",
                "finished_at",
                "exit_code",
                "pid",
                "pgid",
                "log_rel_path",
                "output_bytes",
                "staged_item_id",
                "error",
                "chat_scope",
                "tab_id",
            }
            for k, v in fields.items():
                if k in allowed_keys:
                    target[k] = v
            target["updated_at"] = self.utc_now_iso()
            self._save_unlocked(state)
            return dict(target)

    def mark_skipped(
        self,
        selector: Optional[Any] = None,
        reason: str = "Skipped by operator.",
    ) -> Optional[Dict[str, Any]]:
        """Mark the selected (or oldest PENDING) [EXEC] item SKIPPED without running it."""
        norm_sel = self.normalize_selector(selector)
        with self._GLOBAL_LOCK:
            state = self._load_unlocked()
            target = self._match_record(
                state["items"], norm_sel, default_statuses=(self.STATUS_PENDING,)
            )
            if target is None or target.get("status") != self.STATUS_PENDING:
                return None
            now_iso = self.utc_now_iso()
            target["status"] = self.STATUS_SKIPPED
            target["finished_at"] = now_iso
            target["updated_at"] = now_iso
            target["error"] = reason
            self._save_unlocked(state)
            return dict(target)

    def peek_status_summary(self, max_pending_preview: int = 5) -> Dict[str, Any]:
        """Build lightweight lock-free-friendly [EXEC] queue metadata for GET /status."""
        with self._GLOBAL_LOCK:
            items = self._load_unlocked()["items"]
        pending = [it for it in items if it.get("status") == self.STATUS_PENDING]
        running = [it for it in items if it.get("status") == self.STATUS_RUNNING]

        def compact(rec: Dict[str, Any]) -> Dict[str, Any]:
            return {
                "seq": rec.get("seq"),
                "selector": rec.get("selector"),
                "exec_id": rec.get("exec_id"),
                "status": rec.get("status"),
                "mode": rec.get("mode") or "stage",
                "cwd": rec.get("cwd"),
                "preview": rec.get("preview"),
                "chat_scope": rec.get("chat_scope"),
                "tab_id": rec.get("tab_id"),
                "pid": rec.get("pid"),
                "created_at": rec.get("created_at"),
            }

        return {
            "pending_count": len(pending),
            "running_count": len(running),
            "total_count": len(items),
            "next_pending": compact(pending[0]) if pending else None,
            "running_item": compact(running[0]) if running else None,
            "pending_items": [compact(p) for p in pending[: max(1, max_pending_preview)]],
        }

    def format_list_lines(
        self, include_terminal: bool = False, max_cols: int = 78
    ) -> List[str]:
        """Format <= 78-column queue summary rows for REPL :list and CLI output."""
        eff_cols = max(40, min(int(max_cols), 78))
        rows = self.list_items(include_terminal=include_terminal)
        if not rows:
            return ["  (0 pending [EXEC] items in queue)"]
        lines: List[str] = []
        for it in rows:
            sel = str(it.get("selector") or f"#{it.get('seq')}")
            st = str(it.get("status") or "PENDING")[: 7]
            cwd = str(it.get("cwd") or ".")
            prefix = f"  {sel:<4} [{st:<7}] ({cwd}) "
            rem = max(8, eff_cols - len(prefix))
            prev = self._truncate_preview(str(it.get("command") or ""), rem)
            lines.append((prefix + prev)[: eff_cols])
        return lines
