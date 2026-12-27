#!/usr/bin/env python3
"""Zero-CWD CLI for workspace test/canary health sweeps and port-7707 portal."""

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Optional, Sequence

SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR.parent
DEFAULT_PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON_DIR = PROJECT_ROOT / "lib" / "python"
COMMON_LIB_PYTHON_DIR = DEFAULT_PROJECTS_ROOT / "core" / "lib" / "python"

for _sys_dir in (COMMON_LIB_PYTHON_DIR, LIB_PYTHON_DIR):
    if _sys_dir.is_dir() and str(_sys_dir) not in sys.path:
        sys.path.insert(0, str(_sys_dir))

from mxy import tasks  # ContinuousTestScheduler, TestHealthLedger  # noqa: E402
from mxy.tasks import web  # HealthPortalServer  # noqa: E402


def buildParser() -> argparse.ArgumentParser:
    """Construct zero-CWD argument parser for mxy_health.py subcommands."""
    ap = argparse.ArgumentParser(
        description="Run workspace unit-test + MetaMedia canary sweeps and port-7707 dashboard."
    )
    ap.add_argument(
        "--projects-root",
        default=None,
        help="Explicit workspace PROJECTS_ROOT override (defaults to script anchor).",
    )
    ap.add_argument(
        "--history-file",
        default=None,
        help="Optional override path for test_history.jsonl.",
    )
    subs = ap.add_subparsers(dest="command", required=True)

    run_p = subs.add_parser("run", help="Execute one workspace + canary health sweep.")
    run_p.add_argument("projects", nargs="*", help="Optional project filter list.")
    run_p.add_argument(
        "--canary-mode",
        choices=("offline", "live"),
        default="offline",
        help="MetaMedia canary mode (default: offline).",
    )
    run_p.add_argument("--domain", default=None, help="Filter MetaMedia canary domain.")
    run_p.add_argument("--no-canaries", action="store_true", help="Skip MetaMedia canaries.")
    run_p.add_argument("--no-record", action="store_true", help="Do not append JSONL history.")
    run_p.add_argument("-q", "--quiet", action="store_true", help="Suppress ProgressTable rows.")
    run_p.add_argument("--json", action="store_true", help="Emit JSON result payload.")

    sum_p = subs.add_parser("summary", help="Print 7-day workspace and canary health summary.")
    sum_p.add_argument("--days", type=int, default=7, help="Trailing window in days (default: 7).")
    sum_p.add_argument("--json", action="store_true", help="Emit JSON summary payload.")

    loop_p = subs.add_parser("loop", help="Run periodic workspace + canary health sweeps.")
    loop_p.add_argument("projects", nargs="*", help="Optional project filter list.")
    loop_p.add_argument("--interval", type=float, default=3600.0, help="Seconds between sweeps.")
    loop_p.add_argument("--max-cycles", type=int, default=None, help="Optional max sweep cycles.")
    loop_p.add_argument(
        "--canary-mode",
        choices=("offline", "live"),
        default="offline",
        help="MetaMedia canary mode (default: offline).",
    )
    loop_p.add_argument("--no-canaries", action="store_true", help="Skip MetaMedia canaries.")

    srv_p = subs.add_parser("serve", help="Launch port-7707 Borg Health Matrix Dashboard.")
    srv_p.add_argument("--host", default=web.HealthPortalServer.DEFAULT_HOST, help="Bind host.")
    srv_p.add_argument(
        "--port",
        type=int,
        default=web.HealthPortalServer.resolvePort(),
        help="Bind port (default: PORT env or 7707).",
    )
    srv_p.add_argument(
        "--bridge-url",
        default=web.HealthPortalServer.DEFAULT_BRIDGE_URL,
        help="Loopback ChelaX Server bridge URL (default: http://127.0.0.1:8766).",
    )
    return ap


def _resolveRoot(raw: Optional[str]) -> Path:
    """Resolve PROJECTS_ROOT anchored to __file__ when omitted."""
    return Path(raw).expanduser().resolve() if raw else DEFAULT_PROJECTS_ROOT


def main(
    argv: Optional[Sequence[str]] = None,
    stdout: Optional[Any] = None,
) -> int:
    """Execute wmc_health CLI and return POSIX exit code."""
    out = stdout if stdout is not None else sys.stdout
    args = buildParser().parse_args(argv)
    root = _resolveRoot(args.projects_root)
    ledger = tasks.TestHealthLedger(projects_root=root, history_path=args.history_file)

    if args.command == "run":
        sched = tasks.ContinuousTestScheduler(
            projects_root=root,
            ledger=ledger,
            stream=out,
            quiet=bool(args.quiet),
            json_mode=bool(args.json),
        )
        res = sched.runOnce(
            projects=args.projects or None,
            include_canaries=not bool(args.no_canaries),
            canary_mode=args.canary_mode,
            only_domain=args.domain,
            record_ledger=not bool(args.no_record),
        )
        if args.json:
            out.write(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
        else:
            verdict = "PASS" if res["ok"] else "DEGRADED"
            out.write(f"[wmc-health RUN] {verdict} ({res['duration_sec']:.2f}s)\n")
            out.write(f"Output: {res['history_path']}\n")
        return 0 if res["ok"] else 1

    if args.command == "summary":
        portal = web.HealthPortalServer(projects_root=root, ledger=ledger)
        summary = portal.buildSummary(days=int(args.days))
        if args.json:
            out.write(json.dumps(summary, indent=2, ensure_ascii=False) + "\n")
        else:
            kpis = summary["kpis"]
            verdict = "HEALTHY" if summary["ok"] else "DEGRADED"
            out.write(
                f"[wmc-health SUMMARY {summary['days']}d] {verdict} | "
                f"suites={kpis['projects_passing']}/{kpis['project_count']} pass "
                f"(fail={kpis['projects_failing']}) | "
                f"canaries={kpis['domains_healthy']}/{kpis['domain_count']} ok "
                f"(rm={kpis['domains_upstream_removed']} brk={kpis['domains_parser_broken']})\n"
            )
            out.write(f"Output: {summary['history_path']}\n")
        return 0 if summary["ok"] else 1

    if args.command == "loop":
        sched = tasks.ContinuousTestScheduler(projects_root=root, ledger=ledger, stream=out)
        runs = sched.runLoop(
            interval_sec=float(args.interval),
            max_cycles=args.max_cycles,
            projects=args.projects or None,
            include_canaries=not bool(args.no_canaries),
            canary_mode=args.canary_mode,
        )
        return 0 if all(r.get("ok") for r in runs) else 1

    portal = web.HealthPortalServer(
        projects_root=root,
        ledger=ledger,
        bridge_url=args.bridge_url,
    )
    httpd = portal.createHttpServer(host=args.host, port=int(args.port))
    out.write(
        f"[wmc-health SERVE] Serving Workspace Health Matrix at "
        f"http://{args.host}:{int(args.port)}/\n"
    )
    out.flush()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
