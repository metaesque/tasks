"""Strictly human-triggered process-group [EXEC] runner and post-exec hash refresher."""

import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

_TODO_LIB = Path(__file__).resolve().parents[2]
_COMMON_LIB = Path(__file__).resolve().parents[5] / "core" / "lib" / "python"
for _p in (_TODO_LIB, _COMMON_LIB):
    if _p.is_dir() and str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from mxy.core.workspace.AtomicFileWriter import AtomicFileWriter  # noqa: E402
from mxy.core.workspace.BaseWorkspacePaths import BaseWorkspacePaths  # noqa: E402
from mxy.tasks.BridgeComposerQueueService import BridgeComposerQueueService  # noqa: E402
from mxy.tasks.BridgeConcurrencyCoordinator import BridgeConcurrencyCoordinator  # noqa: E402
from mxy.tasks.BridgeRuntimeCoordinator import BridgeRuntimeCoordinator  # noqa: E402
from mxy.tasks.BridgeWorkspaceCatalog import BridgeWorkspaceCatalog  # noqa: E402
from mxy.tasks.ExecQueueStore import ExecQueueStore  # noqa: E402
from mxy.tasks.KvPadBuilder import KvPadBuilder  # noqa: E402
from mxy.tasks.OsPlatformAdapter import OsPlatformAdapter  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402
from mxy.tasks.WorkspaceSessionBroker import WorkspaceSessionBroker  # noqa: E402


class ExecRunner:
    """Executes human-approved [EXEC] commands in a killable process group and stages output."""

    INLINE_MAX_BYTES = 10240
    MAX_BANNER_COLS = 78
    SKIP_SCAN_DIRS = frozenset(
        {
            ".git",
            "node_modules",
            "__pycache__",
            ".quarantine",
            ".quarantine.prev",
            ".partial_files",
            ".packs",
            ".exec_logs",
            ".exec_queue",
            ".composer_queue",
            ".test_runs",
        }
    )
    _PROC_LOCK = threading.RLock()
    _ACTIVE_PROCS: Dict[str, Dict[str, Any]] = {}

    def __init__(
        self,
        paths: WorkspacePaths,
        store: Optional[ExecQueueStore] = None,
        composer_service: Optional[BridgeComposerQueueService] = None,
        stdout: Optional[Any] = None,
        popen_fn: Optional[Callable[..., Any]] = None,
        killpg_fn: Optional[Callable[[int, int], None]] = None,
        bridge_cls: Any = None,
        os_adapter: Optional[OsPlatformAdapter] = None,
        env: Optional[Mapping[str, str]] = None,
    ) -> None:
        """Bind WorkspacePaths, queue stores, and cross-OS subprocess/signal seams."""
        self.paths = paths
        self.stdout = stdout
        self.store = store or ExecQueueStore(paths)
        self.composer = composer_service or BridgeComposerQueueService(paths, stdout=stdout)
        self.popen_fn = popen_fn or subprocess.Popen
        default_killpg = getattr(os, "killpg", None)
        self.killpg_fn = killpg_fn if killpg_fn is not None else default_killpg
        self.os_adapter = os_adapter or OsPlatformAdapter(
            popen_fn=self.popen_fn, killpg_fn=self.killpg_fn
        )
        self.bridge_cls = bridge_cls
        self.base_env: Optional[Dict[str, str]] = dict(env) if env is not None else None

    @staticmethod
    def _safe_fileno(stream: Any) -> int:
        if stream is None:
            return -1
        try:
            fd = int(stream.fileno())
            return fd if fd >= 0 else -1
        except (AttributeError, OSError, ValueError):
            return -1

    def logs_dir(self) -> Path:
        """Return persistent execution log directory at tasks/data/.exec_logs."""
        return self.paths.todo_engine_data_dir / ".exec_logs"

    def _emit_banner(self, prefix: str, detail: str) -> None:
        out = self.stdout if self.stdout is not None else sys.stdout
        line = BridgeComposerQueueService.format_banner_line(
            prefix, detail, self.MAX_BANNER_COLS
        )
        print(line, file=out, flush=True)

    def _emit_raw_line(self, raw_line: str) -> None:
        out = self.stdout if self.stdout is not None else sys.stdout
        clean = raw_line.rstrip("\r\n")
        print(f"    | {clean}", file=out, flush=True)

    def _resolve_shell_argv(self, command: str) -> List[str]:
        """Resolve cross-OS shell argv via OsPlatformAdapter."""
        return self.os_adapter.build_shell_argv(command)

    @classmethod
    def build_exec_env(
        cls,
        base_env: Optional[Mapping[str, str]] = None,
        executable: Optional[str] = None,
    ) -> Dict[str, str]:
        """Build child env prepending lexical and resolved active venv bin onto PATH."""
        env = dict(base_env if base_env is not None else os.environ)
        exe_str = str(executable or sys.executable)
        lex_bin = str(Path(os.path.abspath(exe_str)).parent)
        try:
            res_bin = str(Path(exe_str).resolve().parent)
        except OSError:
            res_bin = lex_bin
        ordered: List[str] = []
        for cand in (lex_bin, res_bin):
            if cand and cand not in ordered:
                ordered.append(cand)
        for raw_entry in str(env.get("PATH") or "").split(os.pathsep):
            clean = raw_entry.strip()
            if clean and clean not in ordered:
                ordered.append(clean)
        env["PATH"] = os.pathsep.join(ordered)
        return env

    def _snapshot_workspace_mtimes(self) -> Dict[str, Tuple[int, int]]:
        root = self.paths.projects_root
        snap: Dict[str, Tuple[int, int]] = {}
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [
                d for d in dirnames if d not in self.SKIP_SCAN_DIRS and not d.startswith(".")
            ]
            base_p = Path(dirpath)
            for fname in filenames:
                if fname.startswith(".") or fname.endswith((".bak", ".tmp", ".pyc")):
                    continue
                fp = base_p / fname
                try:
                    st = fp.stat()
                except OSError:
                    continue
                rel = self.paths.format_rel(fp)
                snap[rel] = (int(st.st_mtime_ns), int(st.st_size))
        return snap

    def refresh_workspace_state(
        self,
        pre_snapshot: Mapping[str, Tuple[int, int]],
        session_id: Optional[str] = None,
        tab_id: Optional[Any] = None,
        chat_scope: Optional[str] = None,
    ) -> List[str]:
        """Bump workspace generation and refresh WorkspaceSessionBroker hashes post-exec."""
        post_snapshot = self._snapshot_workspace_mtimes()
        changed_rels = sorted(
            rel
            for rel, sig in post_snapshot.items()
            if pre_snapshot.get(rel) != sig
        )
        BridgeConcurrencyCoordinator.bump_workspace_generation(bridge_cls=self.bridge_cls)
        broker = BridgeRuntimeCoordinator.get_session_broker(
            self.paths, bridge_cls=self.bridge_cls
        )
        eff_sess = WorkspaceSessionBroker.normalize_session_id(
            session_id=session_id, tab_id=tab_id, default_session="cli:local"
        )
        if changed_rels:
            broker.record_committed_writes(
                changed_rels, writer_session_id=eff_sess, tab_id=tab_id
            )
            broker.record_reads(
                eff_sess, changed_rels, tab_id=tab_id, chat_scope=chat_scope
            )
            summary = broker.get_status_summary()
            raw_sessions = summary.get("sessions") if isinstance(summary, dict) else None
            if isinstance(raw_sessions, dict):
                for peer_sid in list(raw_sessions.keys()):
                    broker.record_reads(str(peer_sid), changed_rels)
            elif isinstance(raw_sessions, list):
                for entry in raw_sessions:
                    peer_sid = entry.get("session_id") if isinstance(entry, dict) else None
                    if peer_sid:
                        broker.record_reads(str(peer_sid), changed_rels)
        return changed_rels

    @classmethod
    def format_exec_reply(
        cls,
        record: Mapping[str, Any],
        output_text: str,
        duration_sec: float,
        log_rel_path: Optional[str] = None,
    ) -> Tuple[str, List[Dict[str, Any]]]:
        """Format inline (<=10,240B) or WMC-FILE-PAD attachment (>10,240B) composer payload."""
        sel = str(record.get("selector") or f"#{record.get('seq') or 1}")
        seq_num = int(record.get("seq") or 1)
        cwd = str(record.get("cwd") or ".")
        cmd = str(record.get("command") or "").strip()
        exit_code = record.get("exit_code")
        status_lbl = str(record.get("status") or "COMPLETED")
        norm_out = (output_text or "").replace("\r\n", "\n").replace("\r", "\n")
        out_bytes = len(norm_out.encode("utf-8"))
        ticks4 = "\x60" * 4

        header = (
            f"### [EXEC {sel}] Result ({status_lbl}, exit={exit_code}, "
            f"cwd={cwd}, {duration_sec:.2f}s, {out_bytes}B)"
        )
        if out_bytes <= cls.INLINE_MAX_BYTES:
            body_out = norm_out.rstrip("\n") if norm_out.strip() else "(empty stdout/stderr)"
            prompt = (
                f"{header}\n\n"
                f"{ticks4}text\n"
                f"$ {cmd}\n"
                f"{body_out}\n"
                f"{ticks4}\n"
            )
            return prompt, []

        attach_name = f"exec_{seq_num:04d}_output.txt"
        full_doc = f"# EXEC {sel} ({cwd})\n$ {cmd}\n# exit={exit_code}\n\n{norm_out}"
        padded_txt, pad_meta = KvPadBuilder.append_eof_pad_to_text(
            full_doc, file_id=seq_num, file_name=attach_name
        )
        spec: Dict[str, Any] = {
            "name": attach_name,
            "upload_name": attach_name,
            "rel_path": log_rel_path or f"tasks/data/.exec_logs/{attach_name}",
            "content": padded_txt,
            "bytes": len(padded_txt.encode("utf-8")),
            "mime_type": "text/plain",
            "sha256_12": BridgeWorkspaceCatalog.compute_sha12_text(padded_txt),
            "file_pad": pad_meta,
        }
        tail_lines = "\n".join(norm_out.rstrip("\n").split("\n")[-12 :])
        prompt = (
            f"{header}\n\n"
            f"Output exceeded {cls.INLINE_MAX_BYTES} bytes and is attached in "
            f"{attach_name} with WMC-FILE-PAD trailer.\n\n"
            f"{ticks4}text\n"
            f"$ {cmd}\n"
            f"... [tail preview] ...\n"
            f"{tail_lines}\n"
            f"{ticks4}\n"
        )
        return prompt, [spec]

    def _read_fd_live(
        self, fd: int, proc: Any, exec_id: str, log_fh: Any, chunks: List[str]
    ) -> None:
        import codecs
        import select

        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        pending_line = ""
        while True:
            with self._PROC_LOCK:
                cur_entry = self._ACTIVE_PROCS.get(exec_id)
                if cur_entry and cur_entry.get("signal_blocked"):
                    break
            ready, _, _ = select.select([fd], [], [], 0.04)
            if not ready:
                if proc.poll() is not None:
                    ready, _, _ = select.select([fd], [], [], 0.0)
                    if not ready:
                        break
                else:
                    continue
            try:
                raw_bytes = os.read(fd, 4096)
            except OSError:
                break
            if not raw_bytes:
                break
            decoded = decoder.decode(raw_bytes, final=False)
            chunks.append(decoded)
            log_fh.write(decoded)
            log_fh.flush()
            combined = pending_line + decoded
            parts = combined.splitlines(keepends=True)
            pending_line = ""
            for part in parts:
                if part.endswith(("\n", "\r")):
                    self._emit_raw_line(part)
                else:
                    pending_line = part
        tail = decoder.decode(b"", final=True)
        if tail:
            chunks.append(tail)
            log_fh.write(tail)
            log_fh.flush()
            pending_line += tail
        if pending_line:
            self._emit_raw_line(pending_line)

    def _reap_process(
        self, proc: Any, entry: Optional[Dict[str, Any]]
    ) -> Tuple[int, bool]:
        was_killed = bool(entry and entry.get("killed"))
        sig_blocked = bool(entry and entry.get("signal_blocked"))
        sigterm_code = -int(getattr(signal, "SIGTERM", 15))
        sigkill_code = -int(getattr(signal, "SIGKILL", getattr(signal, "SIGTERM", 9)))
        if sig_blocked:
            polled = proc.poll()
            rc = int(polled) if polled is not None else sigterm_code
            return rc, True
        try:
            rc = int(proc.wait(timeout=1.0))
        except subprocess.TimeoutExpired:
            pgid = int((entry or {}).get("pgid") or 0)
            self.os_adapter.terminate_process_group(proc, pgid=pgid, force=True)
            try:
                rc = int(proc.wait(timeout=1.0))
            except subprocess.TimeoutExpired:
                rc = sigkill_code
        return rc, was_killed

    def _stream_process_output(
        self, proc: Any, exec_id: str, log_path: Path
    ) -> Tuple[int, str, bool]:
        chunks: List[str] = []
        log_path.parent.mkdir(parents=True, exist_ok=True)
        stream = getattr(proc, "stdout", None)
        fd = self._safe_fileno(stream) if self.os_adapter.supports_pipe_select() else -1
        with log_path.open("w", encoding="utf-8") as log_fh:
            if fd >= 0:
                self._read_fd_live(fd, proc, exec_id, log_fh, chunks)
            elif stream is not None:
                while True:
                    raw_part = stream.readline()
                    if not raw_part:
                        break
                    txt = (
                        raw_part.decode("utf-8", errors="replace")
                        if isinstance(raw_part, (bytes, bytearray))
                        else str(raw_part)
                    )
                    chunks.append(txt)
                    log_fh.write(txt)
                    log_fh.flush()
                    self._emit_raw_line(txt)
        if stream is not None and hasattr(stream, "close"):
            try:
                stream.close()
            except OSError:
                pass
        with self._PROC_LOCK:
            entry = self._ACTIVE_PROCS.pop(exec_id, None)
        rc, was_killed = self._reap_process(proc, entry)
        return rc, "".join(chunks), was_killed

    def _resolve_exec_cwd_path(self, cwd_rel: str) -> Path:
        if not cwd_rel or cwd_rel == ".":
            return self.paths.projects_root
        resolved = BaseWorkspacePaths.resolve_contained_path(
            self.paths.projects_root, cwd_rel
        )
        if resolved is None or not resolved.is_dir():
            raise ValueError(f"EXEC cwd directory does not exist: {cwd_rel}")
        return resolved

    def _spawn_tracked_process(
        self, item: Mapping[str, Any], cwd_path: Path, log_rel: str
    ) -> Tuple[Any, str, str]:
        exec_id = str(item["exec_id"])
        sel = str(item["selector"])
        self._emit_banner(
            f"  > [exec {sel}] ", f"START (cwd={item['cwd']}) {item['preview']}"
        )
        group_kwargs = self.os_adapter.popen_group_kwargs()
        proc = self.popen_fn(
            self._resolve_shell_argv(str(item["command"])),
            cwd=str(cwd_path),
            env=self.build_exec_env(self.base_env),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            **group_kwargs,
        )
        pid = int(getattr(proc, "pid", 0) or 0)
        getpgid = getattr(os, "getpgid", None)
        if pid > 0 and callable(getpgid) and self.os_adapter.supports_pipe_select():
            try:
                pgid = int(getpgid(pid))
            except OSError:
                pgid = pid
        else:
            pgid = max(0, pid)
        with self._PROC_LOCK:
            self._ACTIVE_PROCS[exec_id] = {
                "proc": proc,
                "pid": pid,
                "pgid": pgid,
                "selector": sel,
                "killed": False,
                "signal_blocked": False,
            }
        self.store.update_item(
            sel,
            status=ExecQueueStore.STATUS_RUNNING,
            started_at=ExecQueueStore.utc_now_iso(),
            pid=pid,
            pgid=pgid,
            log_rel_path=log_rel,
        )
        return proc, exec_id, sel

    def _finalize_completed_item(
        self,
        item: Mapping[str, Any],
        sel: str,
        rc: int,
        out_text: str,
        was_killed: bool,
        dur: float,
        log_rel: str,
        changed_rels: List[str],
        stage_opts: Mapping[str, Any],
    ) -> Dict[str, Any]:
        final_status = (
            ExecQueueStore.STATUS_KILLED
            if was_killed
            else (
                ExecQueueStore.STATUS_COMPLETED
                if rc == 0
                else ExecQueueStore.STATUS_FAILED
            )
        )
        out_bytes = len(out_text.encode("utf-8"))
        updated = self.store.update_item(
            sel,
            status=final_status,
            finished_at=ExecQueueStore.utc_now_iso(),
            exit_code=rc,
            output_bytes=out_bytes,
            log_rel_path=log_rel,
        ) or dict(item)

        staged_rec: Optional[Dict[str, Any]] = None
        if stage_opts.get("stage_output", True):
            reply_prompt, file_specs = self.format_exec_reply(
                updated, out_text, dur, log_rel_path=log_rel
            )
            staged_rec = self.composer.enqueue_item(
                prompt=reply_prompt,
                mode=str(stage_opts.get("mode") or "stage"),
                target="current",
                gear=str(stage_opts.get("gear") or "NONE"),
                file_specs=file_specs,
                chat_scope=stage_opts.get("chat_scope"),
                tab_id=stage_opts.get("tab_id"),
                focus_browser=bool(stage_opts.get("focus_browser", False)),
                source_label=f"exec:{sel}",
            )
            updated = self.store.update_item(
                sel, staged_item_id=staged_rec["item_id"]
            ) or updated

        self._emit_banner(
            f"  + [exec {sel}] ",
            f"{final_status} exit={rc} ({dur:.2f}s, {out_bytes}B, "
            f"{len(changed_rels)} changed)",
        )
        return {
            "ok": rc == 0 and not was_killed,
            "item": updated,
            "exit_code": rc,
            "killed": was_killed,
            "duration_sec": dur,
            "output": out_text,
            "output_bytes": out_bytes,
            "changed_files": changed_rels,
            "composer_item": staged_rec,
        }

    def run_item(
        self,
        selector: Optional[Any] = None,
        mode: Optional[str] = None,
        gear: str = "NONE",
        focus_browser: bool = False,
        chat_scope: Optional[str] = None,
        tab_id: Optional[Any] = None,
        session_id: Optional[str] = None,
        stage_output: bool = True,
    ) -> Dict[str, Any]:
        """Execute a pending human-gated [EXEC] item in its own process group."""
        item = self.store.get_item(selector)
        if item is None:
            raise ValueError("No matching PENDING [EXEC] item found to run.")
        if item.get("status") == ExecQueueStore.STATUS_RUNNING:
            raise ValueError(f"[EXEC] {item.get('selector')} is already RUNNING.")

        seq = int(item["seq"])
        exec_id = str(item["exec_id"])
        cwd_path = self._resolve_exec_cwd_path(str(item.get("cwd") or "."))
        eff_scope = chat_scope or item.get("chat_scope")
        eff_tab = tab_id if tab_id is not None else item.get("tab_id")
        eff_sess = session_id or item.get("session_id")
        queued_mode = str(item.get("mode") or "stage").strip().lower()
        req_mode = str(mode).strip().lower() if mode is not None else None
        eff_mode = "send" if (req_mode == "send" or queued_mode == "send") else (req_mode or "stage")
        log_path = self.logs_dir() / f"exec_{seq:04d}_{exec_id[-6 :]}.log"
        log_rel = self.paths.format_rel(log_path)

        pre_snap = self._snapshot_workspace_mtimes()
        t0 = time.monotonic()
        proc, _, sel = self._spawn_tracked_process(item, cwd_path, log_rel)
        rc, out_text, was_killed = self._stream_process_output(proc, exec_id, log_path)
        dur = round(max(0.0, time.monotonic() - t0), 3)
        changed_rels = self.refresh_workspace_state(
            pre_snap, session_id=eff_sess, tab_id=eff_tab, chat_scope=eff_scope
        )
        return self._finalize_completed_item(
            item,
            sel,
            rc,
            out_text,
            was_killed,
            dur,
            log_rel,
            changed_rels,
            {
                "mode": eff_mode,
                "gear": gear,
                "focus_browser": focus_browser,
                "chat_scope": eff_scope,
                "tab_id": eff_tab,
                "stage_output": stage_output,
            },
        )

    def run_ad_hoc(
        self,
        command: str,
        cwd: str = ".",
        mode: str = "stage",
        stage_output: bool = False,
        focus_browser: bool = False,
        chat_scope: Optional[str] = None,
        tab_id: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """Enqueue and immediately execute a human ad-hoc !<cmd> or @@EXEC command."""
        rec = self.store.enqueue_block(
            {"cwd": cwd, "command": command, "mode": mode},
            source_label="human-adhoc",
            chat_scope=chat_scope,
            tab_id=tab_id,
            mode=mode,
        )
        return self.run_item(
            selector=rec["selector"],
            mode=mode,
            focus_browser=focus_browser,
            chat_scope=chat_scope,
            tab_id=tab_id,
            stage_output=stage_output,
        )

    def kill_running(self, selector: Optional[Any] = None) -> Dict[str, Any]:
        """Terminate the active process group for selector (or the latest running item)."""
        norm_sel = ExecQueueStore.normalize_selector(selector)
        with self._PROC_LOCK:
            target_id: Optional[str] = None
            target_entry: Optional[Dict[str, Any]] = None
            for eid, info in reversed(list(self._ACTIVE_PROCS.items())):
                if norm_sel is None or info.get("selector") == norm_sel or eid == norm_sel:
                    target_id = eid
                    target_entry = info
                    break
            if target_entry is None or target_id is None:
                return {"ok": False, "error": "No active running [EXEC] process found."}
            target_entry["killed"] = True
            pgid = int(target_entry.get("pgid") or 0)
            proc = target_entry.get("proc")
            sel = str(target_entry.get("selector") or target_id)

        term_res = self.os_adapter.terminate_process_group(proc, pgid=pgid, force=False)
        signal_blocked = bool(term_res.get("signal_blocked"))
        if signal_blocked:
            with self._PROC_LOCK:
                if target_id in self._ACTIVE_PROCS:
                    self._ACTIVE_PROCS[target_id]["signal_blocked"] = True
        mode_lbl = (
            "sandbox stream detach" if signal_blocked else f"process group pgid={pgid}"
        )
        self._emit_banner(f"  ! [exec {sel}] ", f"sent {mode_lbl}")
        return {"ok": True, "selector": sel, "exec_id": target_id, "pgid": pgid}

    @classmethod
    def execute_http_action(
        cls,
        paths: WorkspacePaths,
        action: str,
        body: Mapping[str, Any],
        stdout: Optional[Any] = None,
        bridge_cls: Any = None,
    ) -> Tuple[int, Dict[str, Any]]:
        """Execute host-authenticated POST /exec-queue run, send, or kill actions."""
        runner = cls(paths, stdout=stdout, bridge_cls=bridge_cls)
        act = str(action or "").strip().lower()
        selector = body.get("selector") if "selector" in body else body.get("exec_id")
        try:
            if act == "kill":
                res_k = runner.kill_running(selector)
                return (200 if res_k.get("ok") else 404), res_k
            req_mode: Optional[str] = (
                "send"
                if act == "send"
                else (str(body["mode"]).strip().lower() if body.get("mode") else None)
            )
            if body.get("command") and not selector:
                res = runner.run_ad_hoc(
                    command=str(body["command"]),
                    cwd=str(body.get("cwd") or "."),
                    mode=req_mode or "stage",
                    stage_output=bool(body.get("stage_output", True)),
                    focus_browser=bool(body.get("focus_browser", False)),
                    chat_scope=str(body["chat_scope"]) if body.get("chat_scope") else None,
                    tab_id=body.get("tab_id"),
                )
            else:
                res = runner.run_item(
                    selector=selector,
                    mode=req_mode,
                    gear=str(body.get("gear") or "NONE"),
                    focus_browser=bool(body.get("focus_browser", False)),
                    chat_scope=str(body["chat_scope"]) if body.get("chat_scope") else None,
                    tab_id=body.get("tab_id"),
                    session_id=str(body["session_id"]) if body.get("session_id") else None,
                    stage_output=bool(body.get("stage_output", True)),
                )
            AtomicFileWriter.write_json_atomic(
                paths.todo_engine_data_dir / ".exec_logs" / "last_exec_run.json",
                {
                    "selector": res["item"]["selector"],
                    "status": res["item"]["status"],
                    "exit_code": res["exit_code"],
                    "output_bytes": res["output_bytes"],
                    "changed_files": res["changed_files"],
                },
            )
            return 200, res
        except ValueError as exc:
            return 400, {"ok": False, "error": str(exc)}
