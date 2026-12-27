#!/usr/bin/env python3
"""Zero-CWD CLI for MetaClaw macOS launchd bridge daemons and log inspection."""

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

from mxy.tasks.LaunchdServiceManager import LaunchdServiceManager  # noqa: E402
from mxy.tasks.ProcessWatchSupervisor import ProcessWatchSupervisor  # noqa: E402
from mxy.tasks.ServerLogParser import ServerLogParser  # noqa: E402
from mxy.tasks.ServiceDiagnosticReporter import ServiceDiagnosticReporter  # noqa: E402
from mxy.tasks.ServiceSupervisor import ServiceSupervisor  # noqa: E402


def _addSharedServiceArgs(sub: argparse.ArgumentParser) -> None:
    """Attach optional service filter positional list and --json output flag."""
    sub.add_argument(
        "services",
        nargs="*",
        help="Optional service names (gemx, audiox, or all).",
    )
    sub.add_argument(
        "--json",
        action="store_true",
        help="Emit structured JSON payload instead of human table output.",
    )


def _addSubparsers(ap: argparse.ArgumentParser) -> None:
    """Register lifecycle, diagnose, logs, and audiox supervisor subcommands."""
    subs = ap.add_subparsers(dest="command", required=True)
    for cmd_name, desc in (
        ("install", "Write user-scope service units/scripts and start bridges."),
        ("uninstall", "Stop bridge daemons and remove user-scope units/scripts."),
        ("start", "Start installed user-scope bridge daemons."),
        ("stop", "Stop running user-scope bridge daemons."),
        ("restart", "Restart user-scope bridge daemons immediately."),
        ("status", "Probe supervisor PIDs, HTTP health, freshness, and watchdog."),
    ):
        _addSharedServiceArgs(subs.add_parser(cmd_name, help=desc))

    diag_sub = subs.add_parser(
        "diagnose",
        help="Run single-screen supervisor, port-8766, check, and log diagnostics.",
    )
    _addSharedServiceArgs(diag_sub)
    diag_sub.add_argument(
        "-n",
        "--lines",
        type=int,
        default=80,
        help="Trailing log lines scanned per service for errors (default: 80).",
    )
    diag_sub.add_argument(
        "--no-checks",
        action="store_true",
        help="Skip read-only check_gemx, sync_vendor, and bump_version checks.",
    )

    logs_sub = subs.add_parser(
        "logs", help="Print bounded daemon log tails or transaction-grouped regex search."
    )
    _addSharedServiceArgs(logs_sub)
    logs_sub.add_argument(
        "-n",
        "--lines",
        "--limit",
        dest="lines",
        type=int,
        default=None,
        help="Max tail lines (default: 60) or max matched blocks with -g (default: 10).",
    )
    logs_sub.add_argument(
        "-g",
        "--grep",
        default=None,
        metavar="REGEX",
        help="Filter transaction-grouped a|..Z| and daemon blocks matching REGEX.",
    )
    logs_sub.add_argument(
        "-i",
        "--ignore-case",
        action="store_true",
        help="Case-insensitive regex matching for -g/--grep.",
    )
    logs_sub.add_argument(
        "--full",
        action="store_true",
        help="Disable middle-line condensation when using -g/--grep.",
    )

    sup_sub = subs.add_parser(
        "supervise-audio",
        help="Supervise audiox prep_interview_audio.py --serve with mtime auto-reload.",
    )
    sup_sub.add_argument("--project", dest="sup_project", default="hcip")
    sup_sub.add_argument("--host", default=ServiceSupervisor.DEFAULT_HOST)
    sup_sub.add_argument("--port", type=int, default=ServiceSupervisor.AUDIOX_PORT)
    sup_sub.add_argument("--audio-root", default=None)
    sup_sub.add_argument("--log-file", default=None)
    sup_sub.add_argument("--state-file", default=None)

def buildParser() -> argparse.ArgumentParser:
    """Construct zero-CWD argument parser for mxy_services.py subcommands."""
    ap = argparse.ArgumentParser(
        description="Manage cross-OS user-scope daemons for GemX and AudioX bridges."
    )
    ap.add_argument(
        "--projects-root",
        default=None,
        help="Explicit workspace PROJECTS_ROOT override (defaults to script anchor).",
    )
    ap.add_argument(
        "--platform",
        choices=("darwin", "linux", "windows"),
        default=None,
        help="Optional OS supervisor backend override (darwin, linux, windows).",
    )
    ap.add_argument(
        "--units-dir",
        default=None,
        help="Optional user-scope service units directory override.",
    )
    ap.add_argument(
        "--launch-agents-dir",
        default=None,
        help="Optional LaunchAgents directory override for isolated testing.",
    )
    ap.add_argument(
        "--logs-dir",
        default=None,
        help="Optional bounded daemon logs directory override.",
    )
    ap.add_argument(
        "--project",
        default="hcip",
        help="Default domain project slug passed to bridges (default: hcip).",
    )
    _addSubparsers(ap)
    return ap


def _resolveProjectsRoot(raw_override: Optional[str]) -> Path:
    """Return canonical PROJECTS_ROOT anchored to __file__ when omitted."""
    if raw_override:
        return Path(raw_override).expanduser().resolve()
    return DEFAULT_PROJECTS_ROOT


def _buildManager(args: argparse.Namespace) -> ServiceSupervisor:
    """Instantiate cross-OS ServiceSupervisor from parsed CLI arguments."""
    root = _resolveProjectsRoot(args.projects_root)
    units_dir = (
        Path(args.units_dir).expanduser().resolve()
        if getattr(args, "units_dir", None)
        else None
    )
    agents_dir = (
        Path(args.launch_agents_dir).expanduser().resolve()
        if getattr(args, "launch_agents_dir", None)
        else None
    )
    logs_dir = (
        Path(args.logs_dir).expanduser().resolve() if args.logs_dir else None
    )
    return ServiceSupervisor(
        projects_root=root,
        platform_name=getattr(args, "platform", None),
        units_dir=units_dir,
        launch_agents_dir=agents_dir,
        logs_dir=logs_dir,
        default_project=args.project,
    )


def _renderLifecycleReceipt(payload: Dict[str, Any], out: Any) -> None:
    """Format human-readable lifecycle results with Output path receipts."""
    action = str(payload.get("action", "")).upper()
    verdict = "OK" if payload.get("ok") else "FAILED"
    out.write(f"[wmc-services {action}] {verdict}\n")
    for svc in payload.get("services", []):
        mark = "OK" if svc.get("ok") else "ERR"
        out.write(f"  [{mark}] {svc.get('label')} ({svc.get('slug')})\n")
        unit_path = svc.get("unit_path") or svc.get("plist_path")
        if unit_path:
            out.write(f"    Output: {unit_path}\n")
        if svc.get("log_path"):
            out.write(f"    Output: {svc['log_path']}\n")
        if svc.get("error"):
            out.write(f"    Error : {svc['error']}\n")


def _renderStatusReceipt(payload: Dict[str, Any], out: Any) -> None:
    """Format supervisor PID, HTTP probe, freshness, watchdog, and receipts."""
    verdict = "HEALTHY" if payload.get("ok") else "DEGRADED"
    out.write(f"[wmc-services STATUS] {verdict}\n")
    for svc in payload.get("services", []):
        pid_txt = str(svc["pid"]) if svc.get("pid") is not None else "-"
        child_pid = svc.get("child_pid")
        pid_col = f"pid={pid_txt}" + (f"/child={child_pid}" if child_pid else "")
        http_txt = (
            f"HTTP {svc['http_code']} {svc['http_route']}"
            if svc.get("http_ok")
            else f"HTTP DOWN ({svc.get('http_code', 0)})"
        )
        out.write(
            f"  - {svc['slug']} ({svc['host']}:{svc['port']}) | "
            f"state={svc['state']} {pid_col} | {http_txt} | "
            f"code={svc['freshness']}\n"
        )
        if svc.get("reload_blocked_reason"):
            out.write(f"    reload_blocked: {svc['reload_blocked_reason']}\n")
        unit_path = svc.get("unit_path") or svc.get("plist_path")
        if unit_path:
            out.write(f"    Output: {unit_path}\n")
        out.write(f"    Output: {svc['log_path']}\n")


def _renderLogsReceipt(payload: Dict[str, Any], out: Any) -> None:
    """Format bounded log tails or regex-matched blocks with Output path receipts."""
    for svc in payload.get("services", []):
        hdr_extra = (
            f"{svc.get('matched_count', 0)} block(s) matched"
            if payload.get("grep")
            else f"{svc['size_bytes']} bytes"
        )
        out.write(
            f"=== {svc['label']} ({hdr_extra}) ===\n"
            f"Output: {svc['log_path']}\n"
        )
        body = svc.get("rendered") if payload.get("grep") else (svc.get("tail") or "")
        if body:
            out.write(body if body.endswith("\n") else f"{body}\n")
        else:
            out.write("(log empty or not created yet)\n")

def _searchServiceLogs(
    mgr: LaunchdServiceManager,
    names: Optional[Sequence[str]],
    pattern: str,
    ignore_case: bool = False,
    full: bool = False,
    limit: Optional[int] = None,
) -> Dict[str, Any]:
    """Run ServerLogParser regex block search across requested daemon logs."""
    eff_limit = (
        int(limit) if limit is not None else ServerLogParser.DEFAULT_MATCH_LIMIT
    )
    entries: List[Dict[str, Any]] = []
    for spec in mgr.serviceSpecs(names):
        res = ServerLogParser.searchFile(
            spec["log_path"],
            pattern=pattern,
            ignore_case=ignore_case,
            full=full,
            limit=eff_limit,
        )
        entries.append(
            {
                "slug": spec["slug"],
                "label": spec["label"],
                **res,
            }
        )
    return {
        "ok": True,
        "action": "logs",
        "grep": pattern,
        "ignore_case": bool(ignore_case),
        "full": bool(full),
        "limit": eff_limit,
        "services": entries,
    }


def _buildReporter(
    args: argparse.Namespace, mgr: LaunchdServiceManager
) -> ServiceDiagnosticReporter:
    """Instantiate ServiceDiagnosticReporter bound to resolved root and mgr."""
    root = _resolveProjectsRoot(args.projects_root)
    logs_dir = Path(args.logs_dir).expanduser().resolve() if args.logs_dir else None
    return ServiceDiagnosticReporter(
        projects_root=root,
        service_manager=mgr,
        logs_dir=logs_dir,
    )


def _runSuperviseAudiox(
    args: argparse.Namespace, mgr: LaunchdServiceManager
) -> int:
    """Launch ProcessWatchSupervisor for audiox-bridge with state watermark."""
    root = _resolveProjectsRoot(args.projects_root)
    audio_root = Path(args.audio_root).expanduser() if args.audio_root else None
    log_path = Path(args.log_file).expanduser() if args.log_file else None
    state_path = Path(args.state_file).expanduser() if args.state_file else None
    sup = ProcessWatchSupervisor.forAudioxBridge(
        projects_root=root,
        python_exe=mgr.resolvePythonExe(),
        project=args.sup_project or args.project,
        port=args.port,
        audio_root=audio_root,
        log_path=log_path,
        state_path=state_path,
    )
    sup.installSignalHandlers()
    return sup.run()


def main(
    argv: Optional[Sequence[str]] = None,
    stdout: Optional[Any] = None,
    stderr: Optional[Any] = None,
    manager_factory: Optional[Callable[[argparse.Namespace], LaunchdServiceManager]] = None,
    reporter_factory: Optional[
        Callable[[argparse.Namespace, LaunchdServiceManager], ServiceDiagnosticReporter]
    ] = None,
) -> int:
    """Execute wmc_services CLI and return POSIX exit status."""
    out = stdout if stdout is not None else sys.stdout
    err = stderr if stderr is not None else sys.stderr
    args = buildParser().parse_args(argv)
    mgr = (manager_factory or _buildManager)(args)

    if args.command == "supervise-audio":
        return _runSuperviseAudiox(args, mgr)

    if args.command == "diagnose":
        names = args.services if getattr(args, "services", None) else None
        rep = (reporter_factory or _buildReporter)(args, mgr)
        payload = rep.diagnose(
            names=names,
            log_lines=int(getattr(args, "lines", 80)),
            include_checks=not bool(getattr(args, "no_checks", False)),
        )
        if getattr(args, "json", False):
            out.write(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
        else:
            out.write(ServiceDiagnosticReporter.formatReport(payload))
        return 0 if payload.get("ok", False) else 1

    try:
        names = args.services if getattr(args, "services", None) else None
        if args.command == "install":
            payload = mgr.install(names)
        elif args.command == "uninstall":
            payload = mgr.uninstall(names)
        elif args.command == "start":
            payload = mgr.start(names)
        elif args.command == "stop":
            payload = mgr.stop(names)
        elif args.command == "restart":
            payload = mgr.restart(names)
        elif args.command == "status":
            payload = mgr.status(names)
        elif args.command == "logs":
            if getattr(args, "grep", None):
                payload = _searchServiceLogs(
                    mgr,
                    names=names,
                    pattern=str(args.grep),
                    ignore_case=bool(getattr(args, "ignore_case", False)),
                    full=bool(getattr(args, "full", False)),
                    limit=args.lines,
                )
            else:
                eff_lines = int(args.lines) if args.lines is not None else 60
                payload = mgr.readLogs(names, max_lines=eff_lines)
        else:
            err.write(f"Unsupported command: {args.command}\n")
            return 2
    except ValueError as exc:
        err.write(f"[ERROR] {exc}\n")
        return 2

    if getattr(args, "json", False):
        out.write(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
    elif args.command == "status":
        _renderStatusReceipt(payload, out)
    elif args.command == "logs":
        _renderLogsReceipt(payload, out)
    else:
        _renderLifecycleReceipt(payload, out)
    return 0 if payload.get("ok", False) else 1


if __name__ == "__main__":
    raise SystemExit(main())
