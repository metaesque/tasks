#!/usr/bin/env python3
"""Zero-CWD CLI to extract <=76-col @@PROMPT spans, switch tabs, or jump to quarantine."""

import argparse
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR.parent
LIB_PYTHON_DIR = PROJECT_ROOT / "lib" / "python"
COMMON_LIB_PYTHON_DIR = PROJECT_ROOT.parent / "core" / "lib" / "python"

for _sys_dir in (COMMON_LIB_PYTHON_DIR, LIB_PYTHON_DIR):
    if _sys_dir.is_dir() and str(_sys_dir) not in sys.path:
        sys.path.insert(0, str(_sys_dir))

from mxy.core.workspace.BaseWorkspacePaths import BaseWorkspacePaths  # noqa: E402
from mxy.core.workspace.PromptLoader import PromptLoader  # noqa: E402
from mxy.tasks.BridgeComposerQueueService import BridgeComposerQueueService  # noqa: E402
from mxy.tasks.EmacsPromptExtractor import EmacsPromptExtractor  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI argument parser for Emacs @@PROMPT staging, tabs, and quarantine."""
    ap = argparse.ArgumentParser(
        description="Stage or send <=76-col @@PROMPT spans, switch tabs, or locate quarantine via hodo-serve."
    )
    ap.add_argument("--projects-root", default=None, help="Explicit path to PROJECTS_ROOT")
    ap.add_argument("--bridge-url", default="http://127.0.0.1:8766", help="hodo-serve base URL")
    ap.add_argument("--buffer-file", default=None, help="Path to buffer file containing @@PROMPT")
    ap.add_argument("--line", type=int, default=1, help="1-based cursor line in buffer-file")
    ap.add_argument("--stdin", action="store_true", help="Read buffer or prompt text from stdin")
    ap.add_argument("--text", default=None, help="Explicit outbound prompt text")
    ap.add_argument("--template", action="store_true", help="Print a 76-col @@PROMPT template")
    ap.add_argument("--handoff", action="store_true", help="Stage ACOK Two-Step Handoff prompt")
    ap.add_argument("--list-tabs", action="store_true", help="List open Gemini Chrome tabs")
    ap.add_argument("--switch-tab", default=None, help="Switch active Gemini tab by #seq, id, or scope")
    ap.add_argument(
        "--latest-quarantine",
        action="store_true",
        help="Print absolute path to newest active quarantine ERRORS.txt inside PROJECTS_ROOT",
    )
    ap.add_argument("--mode", choices=("stage", "send"), default=None, help="Stage or auto-send")
    ap.add_argument("--target", choices=("current", "new"), default=None, help="Target Gemini tab")
    ap.add_argument("--gear", default=None, help="Thinking gear tag (XHIGH, HIGH, MED, LOW, or NONE)")
    ap.add_argument("--model", default=None, help="Explicit Gemini model override (such as carbon or neon)")
    ap.add_argument("--file", action="append", default=[], help="Workspace file or shorthand")
    ap.add_argument("--pack-name", default=None, help="Optional multi-file pack name")
    ap.add_argument("--chat-scope", default=None, help="Target Gemini pathname scope")
    ap.add_argument("--tab-id", default=None, help="Explicit Chrome tab ID")
    ap.add_argument(
        "--focus-browser",
        action="store_true",
        help="Focus Chrome window/tab on delivery (default keeps focus in Emacs)",
    )
    ap.add_argument("--direct", action="store_true", help="Write directly to local queue store")
    return ap


def _compose_handoff_prompt(paths: WorkspacePaths) -> str:
    loader = PromptLoader(paths.projects_root)
    capsule_hint = loader.read_prompt_template(
        "snippets/acok_handoff_capsule",
        strict=False,
        default_template=(
            "Emit a 6-Block Lossless Handoff Capsule file covering: "
            "1-sentence turn arc, open P{t}.{k} user questions, prose-locked "
            "decisions and math, rejected options and why, disk mutation receipt, "
            "and @chat:id#TurnK escape pointers, followed by a self-contained "
            "[ATTACH] block targeting a new chat."
        ),
    )
    return f"[HIGH]\n\n### ACOK TWO-STEP CLEAN-ROOM HANDOFF REQUEST\n{capsule_hint.strip()}\n"


def _post_json(bridge_url: str, route: str, payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    raw = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        bridge_url.rstrip("/") + route,
        data=raw,
        headers={
            "Content-Type": "application/json",
            "X-WMC-Hodo-Client": "hodo-emacs-cli",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=5.0) as resp:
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


def find_latest_quarantine_errors(paths: WorkspacePaths) -> Path:
    """Locate the newest contained ERRORS.txt file under tasks/data/.quarantine."""
    q_root = paths.todo_engine_data_dir / ".quarantine"
    candidates: List[Path] = []
    if q_root.is_dir():
        direct = q_root / "ERRORS.txt"
        if direct.is_file() and not direct.is_symlink():
            candidates.append(direct)
        for child in q_root.iterdir():
            if not child.is_dir() or child.is_symlink():
                continue
            scoped = child / "ERRORS.txt"
            if scoped.is_file() and not scoped.is_symlink():
                candidates.append(scoped)
    safe_hits: List[Path] = []
    for cand in candidates:
        rel = paths.format_rel(cand)
        resolved = BaseWorkspacePaths.resolve_contained_path(paths.projects_root, rel)
        if resolved is not None and resolved.is_file():
            safe_hits.append(resolved)
    if not safe_hits:
        raise ValueError("No active quarantine ERRORS.txt found under tasks/data/.quarantine.")
    safe_hits.sort(key=lambda p: (p.stat().st_mtime_ns, str(p)), reverse=True)
    return safe_hits[0]


def _merge_file_lists(cli_files: Sequence[str], span_files: Sequence[str]) -> List[str]:
    merged: List[str] = []
    for item in list(span_files) + list(cli_files):
        tok = str(item or "").strip()
        if tok and tok not in merged:
            merged.append(tok)
    return merged


def _resolve_prompt_request(
    args: argparse.Namespace, paths: WorkspacePaths, stdin_stream: Any
) -> Dict[str, Any]:
    files: List[str] = list(args.file or [])
    target = args.target or "current"
    mode = args.mode or "stage"
    chat_scope, tab_id = args.chat_scope, args.tab_id
    focus_browser, pack_name = bool(args.focus_browser), args.pack_name
    cli_model_spec = EmacsPromptExtractor.resolve_home_row_model(getattr(args, "model", None))
    cli_model = cli_model_spec["model"] if cli_model_spec else None

    if args.handoff:
        req: Dict[str, Any] = {
            "prompt": _compose_handoff_prompt(paths), "mode": mode, "target": target,
            "gear": args.gear or "HIGH", "files": files, "pack_name": pack_name,
            "chat_scope": chat_scope, "tab_id": tab_id, "focus_browser": focus_browser,
            "source_label": "emacs-handoff",
        }
        if cli_model:
            req["model"] = cli_model
            req["allow_family_switch"] = True
        return req

    if args.buffer_file or args.stdin:
        raw_src = (
            Path(args.buffer_file).expanduser().read_text(encoding="utf-8")
            if args.buffer_file
            else stdin_stream.read()
        )
        if "@@PROMPT" in raw_src:
            span, err = EmacsPromptExtractor.extract_span_at_line(
                raw_src, line_no=args.line, kind="PROMPT", paths=paths
            )
            if err is not None or span is None:
                raise ValueError(err or "Failed to extract @@PROMPT span.")
            attrs = span["attrs"]
            eff_model = cli_model or attrs.get("model")
            req = {
                "prompt": span["body"], "mode": args.mode or attrs.get("mode") or "stage",
                "target": args.target or attrs.get("target") or "current",
                "gear": args.gear or attrs.get("gear") or "MED",
                "files": _merge_file_lists(files, list(attrs.get("files") or [])),
                "pack_name": pack_name or attrs.get("pack_name"),
                "chat_scope": chat_scope or attrs.get("chat_scope"),
                "tab_id": tab_id if tab_id is not None else attrs.get("tab_id"),
                "focus_browser": focus_browser or bool(attrs.get("focus_browser")),
                "source_label": "emacs-span",
            }
            if eff_model:
                req["model"] = eff_model
                req["allow_family_switch"] = True
            elif attrs.get("allow_family_switch"):
                req["allow_family_switch"] = True
            return req
        hr = EmacsPromptExtractor.parse_home_row_header(raw_src)
        eff_model = cli_model or (hr["model"] if hr else None)
        req = {
            "prompt": hr["prompt_body"] if hr else raw_src, "mode": mode, "target": target,
            "gear": args.gear or (hr["effective_gear"] if hr else "HIGH"),
            "files": files, "pack_name": pack_name, "chat_scope": chat_scope,
            "tab_id": tab_id, "focus_browser": focus_browser, "source_label": "emacs-stdin",
        }
        if eff_model:
            req["model"] = eff_model
            req["allow_family_switch"] = True
        return req

    if args.text is not None:
        raw_txt = str(args.text)
        hr = EmacsPromptExtractor.parse_home_row_header(raw_txt)
        eff_model = cli_model or (hr["model"] if hr else None)
        req = {
            "prompt": hr["prompt_body"] if hr else raw_txt, "mode": mode, "target": target,
            "gear": args.gear or (hr["effective_gear"] if hr else "NONE"),
            "files": files, "pack_name": pack_name, "chat_scope": chat_scope,
            "tab_id": tab_id, "focus_browser": focus_browser, "source_label": "cli-text",
        }
        if eff_model:
            req["model"] = eff_model
            req["allow_family_switch"] = True
        return req
    raise ValueError(
        "Provide --buffer-file, --stdin, --text, --handoff, --template, --list-tabs, --switch-tab, or --latest-quarantine."
    )


def _handle_tab_or_quarantine_cli(
    args: argparse.Namespace, paths: WorkspacePaths, out: Any
) -> Optional[int]:
    if args.latest_quarantine:
        err_path = find_latest_quarantine_errors(paths)
        print(str(err_path), file=out)
        return 0

    if args.list_tabs:
        if not args.direct:
            http_res = _post_json(args.bridge_url, "/composer-queue", {"action": "list_tabs"})
            if http_res is not None:
                for ln in http_res.get("lines") or ():
                    print(ln, file=out)
                return 0
        svc = BridgeComposerQueueService(paths, stdout=out)
        for ln in svc.format_tabs_lines():
            print(ln, file=out)
        return 0

    if args.switch_tab is not None:
        if not args.direct:
            http_res = _post_json(
                args.bridge_url,
                "/composer-queue",
                {
                    "action": "switch_tab",
                    "selector": args.switch_tab,
                    "focus_browser": bool(args.focus_browser),
                    "source_label": "emacs-tab",
                },
            )
            if http_res is not None:
                rec = http_res["item"]
                line = BridgeComposerQueueService.format_banner_line(
                    f"  + [tab-switch #{rec['seq']}] ",
                    f"queued -> {rec['target_selector']} (raise={rec['focus_browser']})",
                )
                print(line, file=out)
                return 0
        BridgeComposerQueueService(paths, stdout=out).switch_tab(
            args.switch_tab,
            focus_browser=bool(args.focus_browser),
            source_label="emacs-tab",
        )
        return 0
    return None


def main(
    argv: Optional[Sequence[str]] = None,
    stdout: Optional[Any] = None,
    stderr: Optional[Any] = None,
    stdin: Optional[Any] = None,
) -> int:
    """Execute the zero-CWD gemx_prompt CLI and return POSIX exit status."""
    out = stdout if stdout is not None else sys.stdout
    err_out = stderr if stderr is not None else sys.stderr
    in_stream = stdin if stdin is not None else sys.stdin
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    paths = WorkspacePaths(
        projects_root=Path(args.projects_root).resolve() if args.projects_root else None
    )

    if args.template:
        tpl = EmacsPromptExtractor.format_prompt_span(
            body=args.text or "",
            gear=args.gear or "HIGH",
            target=args.target or "current",
        )
        out.write(tpl)
        return 0

    try:
        fast_rc = _handle_tab_or_quarantine_cli(args, paths, out)
        if fast_rc is not None:
            return fast_rc

        req_spec = _resolve_prompt_request(args, paths, in_stream)
        if not args.direct:
            http_res = _post_json(
                args.bridge_url,
                "/composer-queue",
                {"action": "enqueue", **req_spec},
            )
            if http_res is not None:
                rec = http_res["item"]
                line = BridgeComposerQueueService.format_banner_line(
                    f"  + [composer #{rec['seq']}] ",
                    f"queued {rec['mode'].upper()} -> {rec['target_selector']} "
                    f"(focus={rec['focus_browser']})",
                )
                print(line, file=out)
                return 0
        BridgeComposerQueueService(paths, stdout=out).enqueue_item(**req_spec)
        return 0
    except ValueError as exc:
        print(f"ERROR: {exc}", file=err_out)
        return 1


if __name__ == "__main__":
    sys.exit(main())
