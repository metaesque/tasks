"""Interactive /exec-queue bridge REPL for mxy work shell (alias sh)."""

from __future__ import annotations

import json
import shlex
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple
from urllib import error as url_error
from urllib import request as url_request

from .ExecQueueStore import ExecQueueStore
from .ExecRunner import ExecRunner
from .WorkspacePaths import WorkspacePaths

ExecHttpPostFn = Callable[
    [str, Mapping[str, Any], Mapping[str, str]],
    Tuple[int, Dict[str, Any]],
]


class WorkExecShell:
    """Interactive REPL attaching to 127.0.0.1:8766 /exec-queue or local store."""

    DEFAULT_BRIDGE_URL: str = "http://127.0.0.1:8766"
    EXEC_QUEUE_ROUTE: str = "/exec-queue"
    CLIENT_HEADER_VALUE: str = "mxy-work-shell"
    DEFAULT_HTTP_TIMEOUT_SEC: float = 30.0
    MAX_PREVIEW_LINES: int = 8

    def __init__(
        self,
        projects_root: Optional[Path | str] = None,
        bridge_url: str = DEFAULT_BRIDGE_URL,
        local_mode: bool = False,
        http_post_fn: Optional[ExecHttpPostFn] = None,
        store: Optional[ExecQueueStore] = None,
        runner: Optional[ExecRunner] = None,
    ) -> None:
        """Bind workspace paths, bridge URL, local fallback, and HTTP seam."""
        self.paths = WorkspacePaths(projects_root=projects_root)
        self.bridge_url = str(bridge_url or self.DEFAULT_BRIDGE_URL).rstrip("/")
        self.local_mode = bool(local_mode)
        self._http_post_fn = http_post_fn or self._defaultHttpPost
        self.store = store or ExecQueueStore(self.paths)
        self._runner = runner

    @classmethod
    def registerParser(cls, sub: Any) -> Any:
        """Register the shell subcommand (alias sh) on a work CLI parser."""
        p_sh = sub.add_parser(
            "shell",
            aliases=["sh"],
            help="Attach interactive /exec-queue bridge REPL (inspect/approve/skip).",
        )
        p_sh.add_argument(
            "--bridge-url",
            default=cls.DEFAULT_BRIDGE_URL,
            help="Companion bridge base URL (default http://127.0.0.1:8766).",
        )
        p_sh.add_argument(
            "--local",
            action="store_true",
            help="Use local ExecQueueStore and ExecRunner without HTTP bridge.",
        )
        p_sh.add_argument(
            "--once",
            action="store_true",
            help="Print current queue snapshot once and exit without prompting.",
        )
        p_sh.add_argument(
            "--all",
            dest="include_terminal",
            action="store_true",
            help="Include completed, skipped, killed, and failed items.",
        )
        p_sh.add_argument(
            "--json",
            action="store_true",
            help="Emit machine-readable JSON output.",
        )
        return p_sh

    @classmethod
    def _defaultHttpPost(
        cls,
        url: str,
        payload: Mapping[str, Any],
        headers: Mapping[str, str],
    ) -> Tuple[int, Dict[str, Any]]:
        """POST authenticated JSON payload to localhost /exec-queue route."""
        body = json.dumps(payload).encode("utf-8")
        req = url_request.Request(
            url,
            data=body,
            headers=dict(headers),
            method="POST",
        )
        try:
            with url_request.urlopen(
                req, timeout=cls.DEFAULT_HTTP_TIMEOUT_SEC
            ) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                parsed = json.loads(raw) if raw.strip() else {"ok": True}
                return int(resp.status), parsed
        except url_error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            try:
                parsed = json.loads(raw) if raw.strip() else {}
            except ValueError:
                parsed = {"ok": False, "error": raw or str(exc)}
            return int(exc.code), parsed
        except url_error.URLError as exc:
            return 0, {"ok": False, "error": str(exc.reason or exc)}

    def _buildHeaders(self) -> Dict[str, str]:
        """Build authenticated host headers for /exec-queue requests."""
        return {
            "Content-Type": "application/json",
            "X-Chatx-Client": self.CLIENT_HEADER_VALUE,
            ExecQueueStore.EXEC_TOKEN_HEADER: self.store.ensure_auth_token(),
        }

    def _getRunner(self, stdout: Optional[Any] = None) -> ExecRunner:
        """Return injected or lazily constructed local ExecRunner."""
        if self._runner is not None:
            return self._runner
        return ExecRunner(self.paths, store=self.store, stdout=stdout)

    def _postBridge(self, payload: Mapping[str, Any]) -> Dict[str, Any]:
        """Send one authenticated POST to bridge /exec-queue and normalize result."""
        endpoint = f"{self.bridge_url}{self.EXEC_QUEUE_ROUTE}"
        code, resp = self._http_post_fn(endpoint, payload, self._buildHeaders())
        if not isinstance(resp, dict):
            resp = {"ok": False, "error": f"Invalid bridge response (HTTP {code})"}
        ok = 200 <= code < 300 and bool(resp.get("ok", True))
        out = dict(resp)
        out["ok"] = ok
        out["http_status"] = code
        if not ok and not out.get("error"):
            out["error"] = f"Bridge POST /exec-queue failed (HTTP {code})"
        return out

    @staticmethod
    def _selectFromItems(
        items: Sequence[Mapping[str, Any]], selector: Optional[str]
    ) -> Optional[Dict[str, Any]]:
        """Match one exec item by #N, exec_id, or oldest pending item."""
        norm = ExecQueueStore.normalize_selector(selector)
        if norm is None:
            for it in items:
                if str(it.get("status") or "").upper() == ExecQueueStore.STATUS_PENDING:
                    return dict(it)
            return dict(items[0]) if items else None
        if norm.startswith("#") and norm[1:].isdigit():
            want_seq = int(norm[1:])
            for it in items:
                if int(it.get("seq") or 0) == want_seq:
                    return dict(it)
            return None
        for it in items:
            if str(it.get("exec_id") or "") == norm:
                return dict(it)
        return None

    def dispatchAction(
        self,
        action: str,
        selector: Optional[str] = None,
        reason: str = "",
        include_terminal: bool = False,
        stdout: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """Execute list, inspect, run, send, skip, or kill via bridge or local."""
        act = str(action or "list").strip().lower()
        if self.local_mode:
            return self._dispatchLocal(
                act, selector, reason, include_terminal, stdout=stdout
            )
        if act == "list":
            return self._postBridge(
                {"action": "list", "include_terminal": bool(include_terminal)}
            )
        if act == "inspect":
            listed = self._postBridge(
                {"action": "list", "include_terminal": bool(selector or include_terminal)}
            )
            if not listed.get("ok"):
                return listed
            found = self._selectFromItems(listed.get("items") or [], selector)
            if found is None:
                return {"ok": False, "error": f"No matching [EXEC] item for {selector or 'next'}."}
            return {"ok": True, "item": found}
        body: Dict[str, Any] = {"action": act}
        if selector:
            body["selector"] = selector
        if act == "skip" and reason:
            body["reason"] = reason
        return self._postBridge(body)

    def _dispatchLocal(
        self,
        action: str,
        selector: Optional[str],
        reason: str,
        include_terminal: bool,
        stdout: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """Execute queue action directly against local ExecQueueStore/ExecRunner."""
        try:
            if action == "list":
                items = self.store.list_items(include_terminal=include_terminal)
                return {"ok": True, "items": items}
            if action == "inspect":
                item = self.store.get_item(selector)
                if item is None:
                    return {"ok": False, "error": f"No matching [EXEC] item for {selector or 'next'}."}
                return {"ok": True, "item": item}
            if action == "skip":
                msg = reason or "Skipped in mxy work shell."
                skipped = self.store.mark_skipped(selector, reason=msg)
                if skipped is None:
                    return {"ok": False, "error": f"No PENDING [EXEC] item for {selector or 'next'}."}
                return {"ok": True, "item": skipped}
            runner = self._getRunner(stdout=stdout)
            if action == "kill":
                return runner.kill_running(selector)
            if action in ("run", "send"):
                req_mode = "send" if action == "send" else None
                return runner.run_item(selector=selector, mode=req_mode)
            return {"ok": False, "error": f"Unsupported shell action: {action}"}
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}

    @classmethod
    def formatHelpLines(cls) -> List[str]:
        """Return concise <= 80-col one-keystroke help rows without backticks."""
        return [
            "mxy work shell commands (default selector: oldest PENDING item):",
            "  l | list [all]            List pending (or all) [EXEC] queue items",
            "  i | inspect [#N]          Inspect full command, cwd, mode, and scope",
            "  a | r | approve [#N]      Approve and run item (honors queued mode)",
            "  s | send [#N]             Run item and stream receipt to chat scope",
            "  k | skip [#N] [reason]    Mark pending item SKIPPED without running",
            "  x | kill [#N]             Terminate active running process group",
            "  ? | help                  Show this command summary",
            "  q | quit                  Exit interactive shell",
        ]

    @classmethod
    def formatQueueLines(cls, items: Sequence[Mapping[str, Any]]) -> List[str]:
        """Format compact queue summary lines for shell display."""
        if not items:
            return ["  (0 [EXEC] items in queue)"]
        lines: List[str] = []
        for it in items:
            sel = str(it.get("selector") or f"#{it.get('seq') or '?'}")
            st = str(it.get("status") or "PENDING")[:9]
            mode = str(it.get("mode") or "stage")
            cwd = str(it.get("cwd") or ".")
            scope = str(it.get("chat_scope") or "-")
            prev = str(it.get("preview") or it.get("command") or "").strip()
            if len(prev) > 44:
                prev = prev[:41].rstrip() + "..."
            lines.append(f"  {sel:<4} [{st:<9}] ({mode}, {cwd}, {scope}) {prev}")
        return lines

    @classmethod
    def formatInspectLines(cls, item: Mapping[str, Any]) -> List[str]:
        """Format detailed inspection view for one [EXEC] queue card."""
        sel = str(item.get("selector") or f"#{item.get('seq') or '?'}")
        lines = [
            f"[EXEC {sel}] {item.get('exec_id') or ''} ({item.get('status') or 'PENDING'})",
            f"  cwd        : {item.get('cwd') or '.'}",
            f"  mode       : {item.get('mode') or 'stage'}",
            f"  chat_scope : {item.get('chat_scope') or '(none)'}",
            f"  tab_id     : {item.get('tab_id') if item.get('tab_id') is not None else '(none)'}",
            f"  source     : {item.get('source_label') or 'capture'}",
        ]
        if item.get("title"):
            lines.append(f"  title      : {item.get('title')}")
        if item.get("comment"):
            lines.append(f"  comment    : {item.get('comment')}")
        lines.append("  command    :")
        for cmd_ln in str(item.get("command") or "").splitlines():
            lines.append(f"    {cmd_ln}")
        return lines

    @classmethod
    def formatReceiptLines(cls, result: Mapping[str, Any]) -> List[str]:
        """Format structured execution receipt with chat_scope and output tail."""
        item = result.get("item") if isinstance(result.get("item"), Mapping) else {}
        comp = (
            result.get("composer_item")
            if isinstance(result.get("composer_item"), Mapping)
            else {}
        )
        sel = str(item.get("selector") or result.get("selector") or "?")
        status = str(item.get("status") or ("OK" if result.get("ok") else "ERROR"))
        tag = "[OK]" if result.get("ok") else "[ERROR]"
        rc = result.get("exit_code", item.get("exit_code"))
        dur = result.get("duration_sec")
        out_b = result.get("output_bytes", item.get("output_bytes", 0))
        scope = item.get("chat_scope") or comp.get("chat_scope") or "(none)"
        staged_id = comp.get("item_id") or item.get("staged_item_id") or "(none)"
        changed = list(result.get("changed_files") or [])
        summary = f"{tag} [EXEC {sel}] {status}"
        if rc is not None:
            summary += f" exit={rc}"
        if dur is not None:
            summary += f" ({float(dur):.2f}s, {out_b}B)"
        lines = [
            summary,
            f"  chat_scope : {scope}",
            f"  receipt_id : {staged_id}",
        ]
        if changed:
            lines.append(f"  changed    : {len(changed)} file(s)")
        raw_out = str(result.get("output") or "").strip("\r\n")
        if raw_out:
            tail = raw_out.splitlines()[-cls.MAX_PREVIEW_LINES :]
            lines.append("  output     :")
            for ln in tail:
                lines.append(f"    | {ln}")
        if result.get("error"):
            lines.append(f"  error      : {result.get('error')}")
        return lines

    def handleLine(
        self,
        raw_line: str,
        stdout: Optional[Any] = None,
        stderr: Optional[Any] = None,
        as_json: bool = False,
    ) -> Tuple[bool, int]:
        """Parse and dispatch one interactive REPL command line."""
        out = stdout if stdout is not None else sys.stdout
        err = stderr if stderr is not None else sys.stderr
        stripped = (raw_line or "").strip()
        if not stripped or stripped.startswith("#"):
            return True, 0
        try:
            tokens = shlex.split(stripped)
        except ValueError as exc:
            print(f"[ERROR] {exc}", file=err)
            return True, 1
        cmd = tokens[0].lower()
        rest = tokens[1:]
        if cmd in ("q", "quit", "exit"):
            return False, 0
        if cmd in ("?", "h", "help"):
            for ln in self.formatHelpLines():
                print(ln, file=out)
            return True, 0
        if cmd in ("l", "ls", "list"):
            inc = bool(rest and rest[0].lower() in ("all", "-a", "--all"))
            res = self.dispatchAction("list", include_terminal=inc, stdout=out)
            return True, self._emitResult("list", res, out, err, as_json)
        if cmd in ("i", "inspect", "show"):
            sel = rest[0] if rest else None
            res = self.dispatchAction("inspect", selector=sel, stdout=out)
            return True, self._emitResult("inspect", res, out, err, as_json)
        if cmd in ("a", "approve", "r", "run"):
            sel = rest[0] if rest else None
            res = self.dispatchAction("run", selector=sel, stdout=out)
            return True, self._emitResult("run", res, out, err, as_json)
        if cmd in ("s", "send"):
            sel = rest[0] if rest else None
            res = self.dispatchAction("send", selector=sel, stdout=out)
            return True, self._emitResult("send", res, out, err, as_json)
        if cmd in ("k", "skip"):
            sel = rest[0] if rest and (rest[0].startswith("#") or rest[0].isdigit() or rest[0].startswith("exec-")) else None
            reason = " ".join(rest[1:] if sel else rest).strip()
            res = self.dispatchAction("skip", selector=sel, reason=reason, stdout=out)
            return True, self._emitResult("skip", res, out, err, as_json)
        if cmd in ("x", "kill"):
            sel = rest[0] if rest else None
            res = self.dispatchAction("kill", selector=sel, stdout=out)
            return True, self._emitResult("kill", res, out, err, as_json)
        print(f"[ERROR] Unknown shell command: {cmd} (type ? for help)", file=err)
        return True, 1

    def _emitResult(
        self,
        kind: str,
        res: Mapping[str, Any],
        out: Any,
        err: Any,
        as_json: bool,
    ) -> int:
        """Render action output in JSON or human-readable form."""
        if as_json:
            print(json.dumps(res, indent=2), file=out)
            return 0 if res.get("ok") else 1
        if not res.get("ok"):
            print(f"[ERROR] {res.get('error') or 'Action failed.'}", file=err)
            return 1
        if kind == "list":
            for ln in self.formatQueueLines(res.get("items") or []):
                print(ln, file=out)
            return 0
        if kind == "inspect":
            for ln in self.formatInspectLines(res.get("item") or {}):
                print(ln, file=out)
            return 0
        for ln in self.formatReceiptLines(res):
            print(ln, file=out)
        return 0

    def runShell(
        self,
        stdin: Optional[Any] = None,
        stdout: Optional[Any] = None,
        stderr: Optional[Any] = None,
        once: bool = False,
        include_terminal: bool = False,
        as_json: bool = False,
    ) -> int:
        """Run one-shot snapshot or interactive /exec-queue approval REPL."""
        inp = stdin if stdin is not None else sys.stdin
        out = stdout if stdout is not None else sys.stdout
        err = stderr if stderr is not None else sys.stderr
        init_res = self.dispatchAction(
            "list", include_terminal=include_terminal, stdout=out
        )
        rc = self._emitResult("list", init_res, out, err, as_json)
        if once:
            return rc
        is_tty = bool(hasattr(inp, "isatty") and inp.isatty())
        while True:
            if is_tty and not as_json:
                print("mxy-sh> ", end="", file=out, flush=True)
            try:
                line = inp.readline()
            except KeyboardInterrupt:
                print("", file=out)
                return 0
            if line == "":
                return 0
            keep_going, _ = self.handleLine(
                line, stdout=out, stderr=err, as_json=as_json
            )
            if not keep_going:
                return 0
