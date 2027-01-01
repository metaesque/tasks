#!/usr/bin/env python3
"""Zero-CWD CLI for human-only @@EXEC spans and [EXEC] queue inspection/execution."""

import argparse
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, Optional, Sequence

SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR.parent
LIB_PYTHON_DIR = PROJECT_ROOT / "lib" / "python"
COMMON_LIB_PYTHON_DIR = PROJECT_ROOT.parent / "core" / "lib" / "python"

for _sys_dir in (COMMON_LIB_PYTHON_DIR, LIB_PYTHON_DIR):
    if _sys_dir.is_dir() and str(_sys_dir) not in sys.path:
        sys.path.insert(0, str(_sys_dir))

from mxy.tasks.EmacsPromptExtractor import EmacsPromptExtractor  # noqa: E402
from mxy.tasks.ExecQueueStore import ExecQueueStore  # noqa: E402
from mxy.tasks.ExecRunner import ExecRunner  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI argument parser for human-triggered @@EXEC and [EXEC] queue control."""
    ap = argparse.ArgumentParser(
        description="Inspect, run, stage, send, skip, or kill human-only [EXEC] items."
    )
    ap.add_argument("--projects-root", default=None, help="Explicit path to PROJECTS_ROOT")
    ap.add_argument("--bridge-url", default="http://127.0.0.1:8766", help="hodo-serve base URL")
    ap.add_argument("--template", action="store_true", help="Print a 76-col @@EXEC template")
    ap.add_argument("--list", action="store_true", help="List pending [EXEC] queue items")
    ap.add_argument("--all", action="store_true", help="Include completed/skipped items in --list")
    ap.add_argument("--show", nargs="?", const="next", default=None, help="Show [EXEC] #N or next")
    ap.add_argument("--run", nargs="?", const="next", default=None, help="Run #N and stage output")
    ap.add_argument("--send", nargs="?", const="next", default=None, help="Run #N and auto-send")
    ap.add_argument("--skip", nargs="?", const="next", default=None, help="Mark #N SKIPPED")
    ap.add_argument("--kill", nargs="?", const="next", default=None, help="Kill running #N pgroup")
    ap.add_argument("--buffer-file", default=None, help="Buffer file containing an @@EXEC span")
    ap.add_argument("--line", type=int, default=1, help="1-based cursor line in buffer-file")
    ap.add_argument("--cmd", default=None, help="Explicit ad-hoc command to run")
    ap.add_argument("--cwd", default=".", help="Workspace-relative cwd for --cmd or --template")
    ap.add_argument("--mode", choices=("stage", "send"), default=None, help="Stage or send output")
    ap.add_argument("--chat-scope", default=None, help="Target Gemini pathname scope")
    ap.add_argument("--tab-id", default=None, help="Explicit Chrome tab ID")
    ap.add_argument(
        "--focus-browser",
        action="store_true",
        help="Focus Chrome window/tab on delivery (default keeps focus in Emacs)",
    )
    ap.add_argument("--direct", action="store_true", help="Execute locally without HTTP bridge")
    return ap


def _load_local_exec_token(paths: WorkspacePaths) -> str:
    tok_path = ExecQueueStore(paths).auth_token_path()
    if tok_path.is_file() and not tok_path.is_symlink():
        raw_tok = tok_path.read_text(encoding="utf-8").strip()
        if raw_tok:
            return raw_tok
    return ExecQueueStore(paths).ensure_auth_token()


def _post_exec_http(
    bridge_url: str,
    payload: Dict[str, Any],
    paths: Optional[WorkspacePaths] = None,
    auth_token: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    raw = json.dumps(payload).encode("utf-8")
    tok = auth_token or (_load_local_exec_token(paths) if paths is not None else "")
    hdrs = {
        "Content-Type": "application/json",
        "X-WMC-Hodo-Client": "hodo-emacs-cli",
    }
    if tok:
        hdrs[ExecQueueStore.EXEC_TOKEN_HEADER] = tok
    req = urllib.request.Request(
        bridge_url.rstrip("/") + "/exec-queue",
        data=raw,
        headers=hdrs,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=120.0) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        try:
            err_msg = json.loads(body).get("error") or body
        except ValueError:
            err_msg = body
        raise ValueError(err_msg) from exc
    except OSError:
        return None

def _print_staged_receipt(res: Dict[str, Any], out: Any) -> None:
    """Print a <= 78-col receipt line for the staged composer item ID and target scope."""
    comp = res.get("composer_item")
    if not isinstance(comp, dict):
        return
    item_id = str(comp.get("item_id") or "").strip()
    if not item_id:
        return
    scope = str(
        comp.get("chat_scope")
        or comp.get("target_selector")
        or (f"tab:{comp['tab_id']}" if comp.get("tab_id") is not None else "current")
    ).strip()
    verb = "sent" if comp.get("should_send") or comp.get("mode") == "send" else "staged"
    line = f"  + [composer {item_id}] {verb} -> {scope}"
    if len(line) > 78:
        line = line[:75].rstrip() + "..."
    print(line, file=out)

def _run_span_or_cmd(
    args: argparse.Namespace, paths: WorkspacePaths, out: Any
) -> int:
    focus_flag = bool(args.focus_browser)
    eff_mode = args.mode or "stage"
    cmd_text = args.cmd
    cwd_rel = args.cwd or "."
    chat_scope = args.chat_scope
    tab_id = args.tab_id

    if args.buffer_file:
        raw_buf = Path(args.buffer_file).expanduser().read_text(encoding="utf-8")
        span, err = EmacsPromptExtractor.extract_span_at_line(
            raw_buf, line_no=args.line, kind="EXEC", paths=paths
        )
        if err is not None or span is None:
            raise ValueError(err or "No @@EXEC span found in buffer.")
        attrs = span["attrs"]
        spec = span["exec_spec"]
        cmd_text = spec["command"]
        cwd_rel = spec["cwd"]
        eff_mode = args.mode or attrs.get("mode") or "stage"
        focus_flag = focus_flag or bool(attrs.get("focus_browser"))
        chat_scope = chat_scope or attrs.get("chat_scope")
        tab_id = tab_id if tab_id is not None else attrs.get("tab_id")

    if not cmd_text:
        raise ValueError("Provide --buffer-file, --cmd, --list, --show, --run, --send, or --kill.")

    if not args.direct:
        http_res = _post_exec_http(
            args.bridge_url,
            {
                "action": "send" if eff_mode == "send" else "run",
                "command": cmd_text,
                "cwd": cwd_rel,
                "mode": eff_mode,
                "stage_output": True,
                "focus_browser": focus_flag,
                "chat_scope": chat_scope,
                "tab_id": tab_id,
            },
            paths=paths,
        )
        if http_res is not None:
            item = http_res["item"]
            print(
                f"  + [exec {item['selector']}] {item['status']} "
                f"exit={http_res['exit_code']} ({http_res['output_bytes']}B)"[: 78],
                file=out,
            )
            _print_staged_receipt(http_res, out)
            return 0 if http_res.get("ok") else 1

    res = ExecRunner(paths, stdout=out).run_ad_hoc(
        command=cmd_text,
        cwd=cwd_rel,
        mode=eff_mode,
        stage_output=True,
        focus_browser=focus_flag,
        chat_scope=chat_scope,
        tab_id=tab_id,
    )
    _print_staged_receipt(res, out)
    return 0 if res.get("ok") else 1

def _dispatch_queue_flag(
    args: argparse.Namespace, paths: WorkspacePaths, out: Any
) -> Optional[int]:
    store = ExecQueueStore(paths)
    if args.list:
        for ln in store.format_list_lines(include_terminal=bool(args.all), max_cols=78):
            print(ln, file=out)
        return 0
    if args.show is not None:
        item = store.get_item(None if args.show == "next" else args.show)
        if item is None:
            raise ValueError("No matching [EXEC] item found.")
        print(f"  [exec {item['selector']}] [{item['status']}] cwd={item['cwd']}"[: 78], file=out)
        print(item["command"], file=out)
        return 0
    if args.skip is not None:
        sel = None if args.skip == "next" else args.skip
        if not args.direct:
            http_sk = _post_exec_http(
                args.bridge_url,
                {"action": "skip", "selector": sel, "reason": "Skipped via gemx_exec CLI."},
                paths=paths,
            )
            if http_sk is not None:
                sk_it = http_sk["item"]
                print(f"  + [exec {sk_it['selector']}] marked SKIPPED.", file=out)
                return 0
        skipped = store.mark_skipped(sel, reason="Skipped via gemx_exec CLI.")
        if skipped is None:
            raise ValueError("No PENDING [EXEC] item matched selector.")
        print(f"  + [exec {skipped['selector']}] marked SKIPPED.", file=out)
        return 0
    if args.kill is not None:
        sel = None if args.kill == "next" else args.kill
        if not args.direct:
            http_k = _post_exec_http(
                args.bridge_url, {"action": "kill", "selector": sel}, paths=paths
            )
            if http_k is not None:
                print(f"  ! [exec {http_k.get('selector')}] SIGTERM sent.", file=out)
                return 0
        res_k = ExecRunner(paths, stdout=out).kill_running(sel)
        if not res_k.get("ok"):
            raise ValueError(str(res_k.get("error") or "No running [EXEC] process."))
        return 0
    if args.run is not None or args.send is not None:
        act = "send" if args.send is not None else "run"
        raw_sel = args.send if args.send is not None else args.run
        sel = None if raw_sel == "next" else raw_sel
        explicit_mode = "send" if act == "send" else args.mode
        if not args.direct:
            req_body: Dict[str, Any] = {
                "action": act,
                "selector": sel,
                "focus_browser": bool(args.focus_browser),
                "chat_scope": args.chat_scope,
                "tab_id": args.tab_id,
            }
            if explicit_mode is not None:
                req_body["mode"] = explicit_mode
            http_r = _post_exec_http(args.bridge_url, req_body, paths=paths)
            if http_r is not None:
                it = http_r["item"]
                print(
                    f"  + [exec {it['selector']}] {it['status']} exit={http_r['exit_code']}"[: 78],
                    file=out,
                )
                _print_staged_receipt(http_r, out)
                return 0 if http_r.get("ok") else 1
        res = ExecRunner(paths, stdout=out).run_item(
            selector=sel,
            mode=explicit_mode,
            focus_browser=bool(args.focus_browser),
            chat_scope=args.chat_scope,
            tab_id=args.tab_id,
        )
        _print_staged_receipt(res, out)
        return 0 if res.get("ok") else 1
    return None


def main(
    argv: Optional[Sequence[str]] = None,
    stdout: Optional[Any] = None,
    stderr: Optional[Any] = None,
) -> int:
    """Execute the zero-CWD gemx_exec CLI and return POSIX exit status."""
    out = stdout if stdout is not None else sys.stdout
    err_out = stderr if stderr is not None else sys.stderr
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    paths = WorkspacePaths(
        projects_root=Path(args.projects_root).resolve() if args.projects_root else None
    )

    if args.template:
        out.write(EmacsPromptExtractor.format_exec_span(command=args.cmd or "", cwd=args.cwd))
        return 0

    try:
        flag_rc = _dispatch_queue_flag(args, paths, out)
        if flag_rc is not None:
            return flag_rc
        return _run_span_or_cmd(args, paths, out)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=err_out)
        return 1


if __name__ == "__main__":
    sys.exit(main())
