#!/usr/bin/env python3
"""Zero-CWD single-stack IPv4 MetaClaw Chrome launcher with silent debugger flag."""

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Optional, Sequence

PROJECTS_ROOT = Path(__file__).resolve().parents[2]
for _lib in (
    PROJECTS_ROOT / "tasks" / "lib" / "python",
    PROJECTS_ROOT / "core" / "lib" / "python",
):
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy.tasks.LocalIpv4Forwarder import LocalIpv4Forwarder  # noqa: E402
from mxy.tasks.NetworkEgressDoctor import NetworkEgressDoctor  # noqa: E402
from mxy.tasks.TailscaleCoexistenceManager import TailscaleCoexistenceManager  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    """Build argument parser for launch_chrome.py."""
    parser = argparse.ArgumentParser(
        prog="launch_chrome.py",
        description="Run network preflight, ensure AF_INET forwarder + PAC, and launch Chrome.",
    )
    parser.add_argument("--config", default=None, help="Override network_coexistence.json path.")
    parser.add_argument("--chrome-bin", default=None, help="Explicit Google Chrome binary path.")
    parser.add_argument("--url", default=None, help="Initial URL to open in Chrome.")
    parser.add_argument("--user-data-dir", default=None, help="Optional Chrome user-data-dir.")
    parser.add_argument("--skip-preflight", action="store_true", help="Skip NetworkEgressDoctor.")
    parser.add_argument("--strict-preflight", action="store_true", help="Abort if preflight fails.")
    parser.add_argument("--no-forwarder", action="store_true", help="Skip AF_INET forwarder (DIRECT PAC).")
    parser.add_argument("--serve-forwarder", action="store_true", help="Run AF_INET forwarder foreground.")
    parser.add_argument("--dry-run", action="store_true", help="Print plan and argv without launching.")
    parser.add_argument("--json", action="store_true", help="Emit structured JSON output.")
    return parser


def _ensure_forwarder_running(
    forwarder: LocalIpv4Forwarder, cfg_arg: Optional[str], dry_run: bool
) -> dict:
    """Verify or spawn background AF_INET forwarder process."""
    if forwarder.isListening():
        return {"started": False, "listening": True, "host": forwarder.host, "port": forwarder.port}
    if dry_run:
        return {"started": False, "listening": False, "host": forwarder.host, "port": forwarder.port}
    cmd = [sys.executable, str(Path(__file__).resolve()), "--serve-forwarder"]
    if cfg_arg:
        cmd.extend(["--config", cfg_arg])
    subprocess.Popen(
        cmd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        if forwarder.isListening(timeout=0.2):
            return {"started": True, "listening": True, "host": forwarder.host, "port": forwarder.port}
        time.sleep(0.05)
    return {"started": True, "listening": False, "host": forwarder.host, "port": forwarder.port}


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Execute preflight, start/verify forwarder + PAC, and launch Chrome."""
    ns = build_parser().parse_args(argv)
    cfg_path = Path(ns.config).resolve() if ns.config else None
    forwarder = LocalIpv4Forwarder(projects_root=PROJECTS_ROOT, config_path=cfg_path)
    if ns.serve_forwarder:
        server = forwarder.createServer(bind_and_activate=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            return 0
        finally:
            server.server_close()
        return 0

    preflight = None
    if not ns.skip_preflight:
        doctor = NetworkEgressDoctor(projects_root=PROJECTS_ROOT, config_path=cfg_path)
        preflight = doctor.runDiagnostics()
        if not ns.json:
            print(NetworkEgressDoctor.formatReport(preflight), end="")
        if ns.strict_preflight and not preflight.get("ok"):
            return 1

    manager = TailscaleCoexistenceManager(projects_root=PROJECTS_ROOT, config_path=cfg_path)
    use_fwd = not ns.no_forwarder
    pac_path = manager.pacOutputPath() if ns.dry_run else manager.writePacFile(use_ipv4_forwarder=use_fwd)
    fwd_state = (
        {"enabled": False}
        if ns.no_forwarder
        else _ensure_forwarder_running(forwarder, ns.config, dry_run=ns.dry_run)
    )
    user_dir = Path(ns.user_data_dir).resolve() if ns.user_data_dir else None
    chrome_argv = forwarder.buildChromeLaunchCommand(
        pac_path=pac_path,
        chrome_bin=ns.chrome_bin,
        url=ns.url,
        user_data_dir=user_dir,
    )

    launched_pid: Optional[int] = None
    if not ns.dry_run:
        proc = subprocess.Popen(
            chrome_argv,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        launched_pid = int(proc.pid)

    result = {
        "ok": True,
        "dry_run": bool(ns.dry_run),
        "pac_path": str(pac_path),
        "forwarder": fwd_state,
        "chrome_argv": chrome_argv,
        "pid": launched_pid,
        "preflight": preflight,
    }
    if ns.json:
        print(json.dumps(result, indent=2))
    else:
        mode_tag = "DRY-RUN" if ns.dry_run else f"LAUNCHED pid={launched_pid}"
        print(f"[{mode_tag}] PAC={pac_path}")
        print("CMD: " + " ".join(chrome_argv))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
