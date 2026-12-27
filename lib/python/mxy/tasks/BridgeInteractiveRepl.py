"""Non-blocking daemon stdin REPL for gemclaw-serve / hodo-serve inside Emacs M-x shell."""

import sys
import threading
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

_TODO_LIB = Path(__file__).resolve().parents[2]
_COMMON_LIB = Path(__file__).resolve().parents[5] / "core" / "lib" / "python"
for _p in (_TODO_LIB, _COMMON_LIB):
    if _p.is_dir() and str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from mxy.tasks.BridgeComposerQueueService import BridgeComposerQueueService  # noqa: E402
from mxy.tasks.BridgeRequestLogFormatter import BridgeRequestLogFormatter  # noqa: E402
from mxy.tasks.ExecQueueStore import ExecQueueStore  # noqa: E402
from mxy.tasks.ExecRunner import ExecRunner  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class BridgeInteractiveRepl:
    """Reads :list, :show, :run, :send, :skip, :kill, :tabs, :tab, and !<cmd> on stdin."""

    MAX_COLS = 78
    INNER_COLS = 73

    def __init__(
        self,
        paths: WorkspacePaths,
        stdin: Optional[Any] = None,
        stdout: Optional[Any] = None,
        runner: Optional[ExecRunner] = None,
        bridge_cls: Any = None,
        osascript_runner: Optional[Callable[[List[str]], bool]] = None,
    ) -> None:
        """Bind WorkspacePaths, multiplexed stdout, ExecRunner, and tab-switch service."""
        self.paths = paths
        self.stdin = stdin if stdin is not None else sys.stdin
        raw_out = stdout if stdout is not None else sys.stdout
        self.stdout = BridgeRequestLogFormatter.install_stdout(raw_out)
        self.store = ExecQueueStore(paths)
        self.composer_service = BridgeComposerQueueService(
            paths, stdout=self.stdout, osascript_runner=osascript_runner
        )
        self.runner = runner or ExecRunner(
            paths, store=self.store, stdout=self.stdout, bridge_cls=bridge_cls
        )
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._workers: List[threading.Thread] = []

    def _line_cap(self) -> int:
        return (
            self.INNER_COLS
            if BridgeRequestLogFormatter.get_active_context() is not None
            else self.MAX_COLS
        )

    def _println(self, text: str) -> None:
        cap = self._line_cap()
        for ln in (text or "").splitlines():
            print(ln[:cap], file=self.stdout, flush=True)

    @classmethod
    def format_help_lines(cls) -> List[str]:
        """Return <= 73-column M-x shell REPL command reference lines."""
        return [
            "  [gemclaw-repl] Human [EXEC], Tab Switcher, & Shell Commands:",
            "    :list [all]        List pending (or all) [EXEC] queue items",
            "    :show [#N]         Show cwd + command for #N (or next pending)",
            "    :run [#N]          Execute #N and stage output in composer",
            "    :send [#N]         Execute #N and auto-send output in Gemini",
            "    :skip [#N] [note]  Mark #N SKIPPED without running",
            "    :kill [#N]         Terminate running [EXEC] process group",
            "    :tabs              List open Gemini tabs reported by relay",
            "    :tab #N|scope [raise] Switch Gemini tab (or raise Chrome)",
            "    !<cmd>             Run ad-hoc shell command in PROJECTS_ROOT",
        ]

    def _spawn_scoped_task(
        self, label: str, fn: Callable[[], Dict[str, Any]], background_exec: bool
    ) -> None:
        if not background_exec:
            with BridgeRequestLogFormatter.request_scope(
                f"REPL {label}", stream=self.stdout
            ) as ctx:
                out = fn()
                ctx["status"] = "ok" if out.get("ok", True) else "err"
            return

        ctx = BridgeRequestLogFormatter.begin_scope(
            f"REPL {label}",
            stream=self.stdout,
            inherit_existing=False,
            bind_context=False,
        )

        def _bg_worker() -> None:
            status = "ok"
            try:
                out = fn()
                if not out.get("ok", True):
                    status = "err"
            except Exception as exc:
                status = "err"
                self._println(f"  ! [gemclaw-repl] {exc}")
            finally:
                BridgeRequestLogFormatter.end_scope(ctx, status=status)

        worker = threading.Thread(
            target=BridgeRequestLogFormatter.wrap_callable(_bg_worker, ctx=ctx),
            daemon=True,
            name="gemclaw-repl-exec",
        )
        self._workers.append(worker)
        worker.start()

    def _handle_show(self, arg_str: str) -> Dict[str, Any]:
        item = self.store.get_item(arg_str.strip() or None)
        if item is None:
            self._println("  [gemclaw-repl] No matching [EXEC] item found.")
            return {"ok": False, "action": "show"}
        hdr = BridgeComposerQueueService.format_banner_line(
            f"  [exec {item['selector']}] ",
            f"status={item['status']} cwd={item['cwd']} src={item['source_label']}",
            self._line_cap(),
        )
        self._println(hdr)
        for cmd_ln in str(item.get("command") or "").splitlines():
            self._println(f"    $ {cmd_ln}")
        return {"ok": True, "action": "show", "item": item}

    def _handle_exec_dispatch(
        self, verb: str, selector_arg: str, mode: str, background_exec: bool
    ) -> Dict[str, Any]:
        sel = selector_arg.strip() or None
        lbl = f":{verb} {sel}" if sel else f":{verb}"

        def _task() -> Dict[str, Any]:
            try:
                return self.runner.run_item(selector=sel, mode=mode, stage_output=True)
            except Exception as exc:
                self._println(f"  ! [gemclaw-repl] {exc}")
                return {"ok": False, "error": str(exc)}

        self._spawn_scoped_task(lbl, _task, background_exec)
        return {"ok": True, "action": mode, "selector": sel}

    def _handle_tab_switch(self, arg_str: str) -> Dict[str, Any]:
        raw = (arg_str or "").strip()
        if not raw:
            self._println("  ! [gemclaw-repl] Usage: :tab #N|tab_id|scope [raise]")
            return {"ok": False, "action": "tab"}
        tokens = raw.split()
        raise_win = False
        if len(tokens) >= 2 and tokens[-1].lower() in ("raise", "focus", "--focus-browser"):
            raise_win = True
            sel = " ".join(tokens[:-1]).strip()
        else:
            sel = raw
        try:
            item = self.composer_service.switch_tab(
                sel,
                focus_browser=raise_win,
                source_label="gemclaw-repl",
                emit_stdout=True,
            )
            return {"ok": True, "action": "tab", "item": item}
        except ValueError as exc:
            self._println(f"  ! [gemclaw-repl] {exc}")
            return {"ok": False, "action": "tab", "error": str(exc)}

    def _handle_bang_command(
        self, raw_cmd: str, background_exec: bool
    ) -> Dict[str, Any]:
        cmd = raw_cmd.strip()
        if not cmd:
            with BridgeRequestLogFormatter.request_scope("REPL !", stream=self.stdout) as ctx:
                self._println("  ! [gemclaw-repl] Usage: !<shell command>")
                ctx["status"] = "err"
            return {"ok": False, "action": "bang"}

        preview = cmd[:36]

        def _task() -> Dict[str, Any]:
            try:
                return self.runner.run_ad_hoc(command=cmd, cwd=".", stage_output=False)
            except Exception as exc:
                self._println(f"  ! [gemclaw-repl] {exc}")
                return {"ok": False, "error": str(exc)}

        self._spawn_scoped_task(f"!{preview}", _task, background_exec)
        return {"ok": True, "action": "bang", "command": cmd}

    def _dispatch_colon_sync(self, verb: str, rest: str) -> Tuple[Dict[str, Any], str]:
        cap = self._line_cap()
        if verb in ("help", "?", "h"):
            for ln in self.format_help_lines():
                self._println(ln)
            return {"ok": True, "action": "help"}, "ok"
        if verb in ("list", "ls"):
            for ln in self.store.format_list_lines(
                include_terminal=(rest.lower() == "all"), max_cols=cap
            ):
                self._println(ln)
            return {"ok": True, "action": "list"}, "ok"
        if verb == "tabs":
            for ln in self.composer_service.format_tabs_lines(max_cols=cap):
                self._println(ln)
            return {"ok": True, "action": "tabs", "tabs": self.composer_service.list_tabs()}, "ok"
        if verb == "tab":
            res_t = self._handle_tab_switch(rest)
            return res_t, ("ok" if res_t.get("ok") else "err")
        if verb == "show":
            res_s = self._handle_show(rest)
            return res_s, ("ok" if res_s.get("ok") else "err")
        if verb == "skip":
            sp_parts = rest.split(None, 1)
            sel = sp_parts[0] if sp_parts else None
            note = sp_parts[1] if len(sp_parts) > 1 else "Skipped via REPL."
            skipped = self.store.mark_skipped(sel, reason=note)
            if skipped is None:
                self._println("  ! [gemclaw-repl] No PENDING [EXEC] item matched selector.")
                return {"ok": False, "action": "skip"}, "err"
            self._println(f"  + [exec {skipped['selector']}] marked SKIPPED.")
            return {"ok": True, "action": "skip", "item": skipped}, "ok"
        if verb == "kill":
            res_k = self.runner.kill_running(rest or None)
            if not res_k.get("ok"):
                self._println(f"  ! [gemclaw-repl] {res_k.get('error')}")
            ok_k = bool(res_k.get("ok"))
            return {"ok": ok_k, "action": "kill", **res_k}, ("ok" if ok_k else "err")
        self._println(f"  ! [gemclaw-repl] Unknown command ':{verb}' (type :help).")
        return {"ok": False, "action": "unknown"}, "err"

    def handle_line(
        self, raw_line: str, background_exec: bool = False
    ) -> Dict[str, Any]:
        """Parse and execute a single REPL command line inside a request scope."""
        s = (raw_line or "").strip()
        if not s:
            return {"ok": True, "action": "noop"}
        if s.startswith("!"):
            return self._handle_bang_command(s[1:], background_exec)
        if not s.startswith(":"):
            with BridgeRequestLogFormatter.request_scope(
                f"REPL {s[:24]}", stream=self.stdout
            ) as ctx:
                self._println("  i [gemclaw-repl] Prefix commands with ':' (:help) or '!' (!pwd).")
                ctx["status"] = "err"
            return {"ok": False, "action": "unknown"}

        parts = s[1:].strip().split(None, 1)
        verb = parts[0].lower() if parts else "help"
        rest = parts[1].strip() if len(parts) > 1 else ""
        if verb == "run":
            return self._handle_exec_dispatch("run", rest, mode="stage", background_exec=background_exec)
        if verb == "send":
            return self._handle_exec_dispatch("send", rest, mode="send", background_exec=background_exec)

        lbl = f":{verb} {rest[:24]}".strip()
        with BridgeRequestLogFormatter.request_scope(
            f"REPL {lbl}", stream=self.stdout
        ) as ctx:
            res, status = self._dispatch_colon_sync(verb, rest)
            ctx["status"] = status
            return res

    def _reader_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                line = self.stdin.readline()
            except (OSError, ValueError):
                break
            if line == "":
                break
            try:
                self.handle_line(line, background_exec=True)
            except Exception as exc:
                self._println(f"  ! [gemclaw-repl] {exc}")

    def start(self) -> Optional[threading.Thread]:
        """Start the non-blocking daemon stdin reader thread if stdin is readable."""
        if self.stdin is None or getattr(self.stdin, "closed", False):
            return None
        if self._thread is not None and self._thread.is_alive():
            return self._thread
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._reader_loop, daemon=True, name="gemclaw-repl"
        )
        self._thread.start()
        return self._thread

    def stop(self, timeout_sec: float = 1.0) -> None:
        """Drain EOF if closed, signal the REPL reader to stop, and join workers."""
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=min(1.0, max(0.1, timeout_sec)))
        self._stop_event.set()
        for w in list(self._workers):
            if w.is_alive():
                w.join(timeout=max(0.05, timeout_sec))
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=max(0.05, timeout_sec))
