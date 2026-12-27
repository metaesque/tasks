#!/usr/bin/env python3
"""Zero-CWD CLI for path-scoped per-sprint git sealing, status, log, and push."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR.parent
DEFAULT_PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON_DIR = PROJECT_ROOT / "lib" / "python"
COMMON_LIB_PYTHON_DIR = DEFAULT_PROJECTS_ROOT / "core" / "lib" / "python"

for _sys_dir in (COMMON_LIB_PYTHON_DIR, LIB_PYTHON_DIR):
    if _sys_dir.is_dir() and str(_sys_dir) not in sys.path:
        sys.path.insert(0, str(_sys_dir))

from mxy.tasks.SprintGitSealer import SprintGitSealer  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


def _add_shared_flags(sub: argparse.ArgumentParser) -> None:
    """Attach shared --projects-root and --json flags onto a subparser."""
    sub.add_argument(
        "--projects-root",
        default=argparse.SUPPRESS,
        help="Explicit workspace PROJECTS_ROOT override.",
    )
    sub.add_argument(
        "--json",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Emit structured JSON output.",
    )


def build_parser() -> argparse.ArgumentParser:
    """Build zero-CWD argument parser for wmc_git subcommands."""
    ap = argparse.ArgumentParser(
        prog="mxy_git.py",
        description="Path-scoped per-sprint git sealer, status, log, and OPSEC push.",
    )
    ap.add_argument(
        "--projects-root",
        default=None,
        help="Explicit workspace PROJECTS_ROOT override (defaults to script anchor).",
    )
    ap.add_argument(
        "--json",
        action="store_true",
        default=False,
        help="Emit structured JSON output.",
    )
    subs = ap.add_subparsers(dest="command", required=True)

    p_seal = subs.add_parser(
        "seal",
        help="Stage and commit only sprint-attributed paths onto sprint/<id>.",
    )
    _add_shared_flags(p_seal)
    p_seal.add_argument("sprint_id", help="Target sprint identifier to seal.")
    p_seal.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview attributed paths, OPSEC checks, and commit message without writing.",
    )
    p_seal.add_argument(
        "--ff-main",
        action="store_true",
        default=None,
        help="Fast-forward base branch when worktree is clean.",
    )
    p_seal.add_argument(
        "--no-ff-main",
        action="store_false",
        dest="ff_main",
        help="Disable base branch fast-forward even when enabled in config/vcs.json.",
    )
    p_seal.add_argument("--provider", default=None, help="VCS provider name override.")
    p_seal.add_argument("--remote", default=None, help="Git remote name override.")
    p_seal.add_argument(
        "--extra-path",
        action="append",
        default=[],
        help="Additional workspace-relative path to include in sprint scope.",
    )

    p_status = subs.add_parser(
        "status",
        help="Inspect active branch, VCS config, and sprint seal receipt.",
    )
    _add_shared_flags(p_status)
    p_status.add_argument(
        "sprint_id",
        nargs="?",
        default=None,
        help="Optional sprint identifier to inspect.",
    )

    p_log = subs.add_parser(
        "log",
        help="List newest-first persisted per-sprint seal receipts.",
    )
    _add_shared_flags(p_log)
    p_log.add_argument(
        "-n",
        "--limit",
        type=int,
        default=10,
        help="Maximum number of seal receipts to display (default: 10).",
    )

    p_push = subs.add_parser(
        "push",
        help="Run OPSEC verification and push sprint/<id> to configured remote.",
    )
    _add_shared_flags(p_push)
    p_push.add_argument("sprint_id", help="Sealed sprint identifier to push.")
    p_push.add_argument(
        "--confirm",
        action="store_true",
        help="Explicit confirmation gate required to execute git push.",
    )
    p_push.add_argument(
        "--dry-run",
        action="store_true",
        help="Verify commit tree OPSEC and remote target without pushing.",
    )
    p_push.add_argument("--provider", default=None, help="VCS provider name override.")
    p_push.add_argument("--remote", default=None, help="Git remote name override.")
    return ap


def _render_seal(res: Dict[str, Any], out: Any) -> None:
    """Format human-readable receipt for wmc_git seal."""
    if not res.get("ok"):
        out.write(f"[FAIL] seal {res.get('sprint_id', '')}: {res.get('error', 'failed')}\n")
        for v in res.get("violations") or ():
            out.write(f"  - [{v.get('code')}] {v.get('rel_path')}: {v.get('message')}\n")
        return
    mode = "DRY-RUN" if res.get("dry_run") else "SEALED"
    sha = res.get("commit_sha12") or "preview"
    staged_n = len(res.get("staged_paths") or ())
    del_n = len(res.get("deleted_paths") or ())
    out.write(
        f"[{mode}] {res.get('sprint_id')} -> {res.get('branch')} ({sha}) "
        f"| {staged_n} staged, {del_n} deleted | {res.get('provider')}/{res.get('remote')}\n"
    )
    if res.get("ff_main_applied"):
        out.write("  + Fast-forwarded base branch cleanly.\n")
    elif res.get("ff_main_reason"):
        out.write(f"  - Base branch fast-forward skipped ({res['ff_main_reason']}).\n")


def _render_status(res: Dict[str, Any], out: Any) -> None:
    """Format human-readable status summary for wmc_git status."""
    verdict = "OK" if res.get("ok") else "NO-GIT"
    out.write(
        f"[wmc-git STATUS] {verdict} | branch={res.get('active_branch') or '-'} "
        f"head={res.get('head_sha12') or '-'} dirty={res.get('dirty_count', 0)}\n"
    )
    wts = [
        w for w in (res.get("worktrees") or ())
        if isinstance(w, dict) and w.get("is_git")
    ]
    if len(wts) > 1:
        dirty_ids = ",".join(res.get("dirty_worktrees") or ()) or "none"
        out.write(
            f"  worktrees={len(wts)} total_dirty={res.get('total_dirty_count', 0)} "
            f"dirty_repos={dirty_ids}\n"
        )
    out.write(
        f"  provider={res.get('provider')} remote={res.get('remote')} "
        f"auto_seal={res.get('auto_seal_on_complete')} auto_ff={res.get('auto_ff_main')} "
        f"seals={res.get('total_seals', 0)}\n"
    )
    seal = res.get("seal")
    if isinstance(seal, dict):
        pushed = seal.get("pushed_at") or "local"
        out.write(
            f"  latest={seal.get('sprint_id')} {seal.get('branch')} "
            f"{seal.get('commit_sha12')} pushed={pushed}\n"
        )


def _render_log(seals: List[Dict[str, Any]], out: Any) -> None:
    """Format newest-first persisted sprint seal log rows."""
    if not seals:
        out.write("No sealed sprint commits recorded yet.\n")
        return
    for item in seals:
        pushed = "pushed" if item.get("pushed_at") else "local"
        out.write(
            f"{item.get('commit_sha12', '-'):12s}  {str(item.get('branch') or '-'):28s}  "
            f"{item.get('provider', '-')}/{item.get('remote', '-')}  {pushed}  "
            f"{item.get('sealed_at', '')}\n"
        )


def _render_push(res: Dict[str, Any], out: Any) -> None:
    """Format human-readable receipt for wmc_git push."""
    if not res.get("ok"):
        tag = "GATED" if res.get("gated") else "FAIL"
        out.write(f"[{tag}] push {res.get('sprint_id', '')}: {res.get('error', 'failed')}\n")
        return
    mode = "DRY-RUN" if res.get("dry_run") else "PUSHED"
    out.write(
        f"[{mode}] {res.get('branch')} ({res.get('commit_sha12')}) -> "
        f"{res.get('provider')}/{res.get('remote')}\n"
    )


def main(
    argv: Optional[Sequence[str]] = None,
    stdout: Optional[Any] = None,
    stderr: Optional[Any] = None,
    sealer_factory: Optional[Callable[[WorkspacePaths], SprintGitSealer]] = None,
) -> int:
    """Execute zero-CWD wmc_git CLI and return POSIX exit status."""
    out = stdout if stdout is not None else sys.stdout
    err = stderr if stderr is not None else sys.stderr
    args = build_parser().parse_args(argv)
    root = (
        Path(args.projects_root).expanduser().resolve()
        if args.projects_root
        else DEFAULT_PROJECTS_ROOT
    )
    paths = WorkspacePaths(projects_root=root, domain_project="tasks")
    sealer = (sealer_factory or SprintGitSealer)(paths)
    as_json = bool(getattr(args, "json", False))

    try:
        if args.command == "seal":
            res = sealer.sealSprint(
                args.sprint_id,
                dry_run=bool(args.dry_run),
                ff_main=args.ff_main,
                provider=args.provider,
                remote=args.remote,
                extra_paths=args.extra_path or (),
            )
            if as_json:
                out.write(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
            else:
                _render_seal(res, out if res.get("ok") else err)
            return 0 if res.get("ok") else 1

        if args.command == "status":
            res = sealer.getStatus(sprint_id=args.sprint_id)
            if as_json:
                out.write(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
            else:
                _render_status(res, out)
            return 0 if res.get("ok") else 1

        if args.command == "log":
            seals = sealer.listSeals(limit=int(args.limit))
            if as_json:
                out.write(json.dumps({"ok": True, "seals": seals}, indent=2, ensure_ascii=False) + "\n")
            else:
                _render_log(seals, out)
            return 0

        if args.command == "push":
            res = sealer.pushSprint(
                args.sprint_id,
                confirm=bool(args.confirm),
                provider=args.provider,
                remote=args.remote,
                dry_run=bool(args.dry_run),
            )
            if as_json:
                out.write(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
            else:
                _render_push(res, out if res.get("ok") else err)
            if res.get("ok"):
                return 0
            return 2 if res.get("gated") else 1
    except (OSError, ValueError) as exc:
        if as_json:
            out.write(json.dumps({"ok": False, "error": str(exc)}, indent=2) + "\n")
        else:
            err.write(f"[ERROR] {exc}\n")
        return 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
