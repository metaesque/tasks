#!/usr/bin/env python3
"""Zero-CWD CLI for VPN/Tailscale coexistence diagnostics, PAC, and TRAMP config."""

import argparse
import json
import sys
from pathlib import Path
from typing import Optional, Sequence

PROJECTS_ROOT = Path(__file__).resolve().parents[2]
for _lib in (
    PROJECTS_ROOT / "tasks" / "lib" / "python",
    PROJECTS_ROOT / "core" / "lib" / "python",
):
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy import tasks  # NetworkEgressDoctor, TailscaleCoexistenceManager  # noqa: E402
from mxy.core import log  # TextTable  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    """Build argument parser for net_doctor.py."""
    parser = argparse.ArgumentParser(
        prog="net_doctor.py",
        description="Run MetaClaw VPN, IPv6 link-local, loopback, and Tailscale diagnostics.",
    )
    parser.add_argument("--projects-root", default=None, help="Override PROJECTS_ROOT path.")
    parser.add_argument("--config", default=None, help="Override network_coexistence.json path.")
    parser.add_argument("--json", action="store_true", help="Emit structured JSON report.")
    parser.add_argument("-q", "--quiet", action="store_true", help="Suppress non-JSON text output.")
    parser.add_argument("--write-pac", action="store_true", help="Write metaclaw_network.pac.")
    parser.add_argument("--direct", action="store_true", help="Use DIRECT instead of IPv4 forwarder in PAC.")
    parser.add_argument("--ssh-config", action="store_true", help="Print SSH/TRAMP ProxyCommand stanza.")
    parser.add_argument("--strict", action="store_true", help="Exit 1 when any diagnostic check fails.")
    return parser


def _rel_output_path(projects_root: Path, target: Path) -> str:
    """Return workspace-relative POSIX path when inside projects_root."""
    resolved = target.resolve()
    try:
        return resolved.relative_to(projects_root.resolve()).as_posix()
    except ValueError:
        return resolved.as_posix()


def _emit_pac_receipt(projects_root: Path, pac_path: Path, direct: bool) -> None:
    """Emit aligned TextTable summary and workspace-relative Output: receipt for PAC."""
    rel = _rel_output_path(projects_root, pac_path)
    tbl = log.TextTable(
        [
            {"key": "artifact", "label": "ARTIFACT", "width": 12, "align": "left"},
            {"key": "mode", "label": "MODE", "width": 10, "align": "left"},
            {"key": "bytes", "label": "BYTES", "width": 8, "align": "right"},
            {"key": "path", "label": "PATH", "width": 42, "align": "left"},
        ],
        sep="  ",
    )
    tbl.writeRows(
        [
            {
                "artifact": "network_pac",
                "mode": "DIRECT" if direct else "IPV4_FWD",
                "bytes": f"{pac_path.stat().st_size:,}",
                "path": rel,
            }
        ]
    )
    print(f"Output: {rel}", flush=True)


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Run network coexistence diagnostics and optional PAC/SSH generation."""
    ns = build_parser().parse_args(argv)
    root = Path(ns.projects_root).expanduser().resolve() if ns.projects_root else PROJECTS_ROOT
    cfg_path = Path(ns.config).resolve() if ns.config else None
    doctor = tasks.NetworkEgressDoctor(projects_root=root, config_path=cfg_path)
    manager = tasks.TailscaleCoexistenceManager(projects_root=root, config_path=cfg_path)
    report = doctor.runDiagnostics()

    pac_path: Optional[Path] = None
    if ns.write_pac:
        use_fwd = False if ns.direct else None
        pac_path = Path(manager.writePacFile(use_ipv4_forwarder=use_fwd))
    ssh_snippet = manager.renderSshTrampConfig() if ns.ssh_config else None

    if ns.json:
        payload = dict(report)
        if pac_path is not None:
            payload["pac_path"] = str(pac_path)
            payload["pac_rel_path"] = _rel_output_path(root, pac_path)
        if ssh_snippet is not None:
            payload["ssh_tramp_config"] = ssh_snippet
        print(json.dumps(payload, indent=2))
    elif not ns.quiet:
        print(tasks.NetworkEgressDoctor.formatReport(report), end="")
        if pac_path is not None:
            _emit_pac_receipt(root, pac_path, direct=bool(ns.direct))
        if ssh_snippet is not None:
            print("")
            print(ssh_snippet, end="")
    if ns.strict and not report.get("ok"):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
