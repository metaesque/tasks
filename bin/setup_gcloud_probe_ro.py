#!/usr/bin/env python3
"""Zero-CWD CLI bootstrapper for the isolated metaclaw-probe-ro GCP service account."""

import argparse
import json
import sys
from pathlib import Path
from typing import Optional, Sequence

PROJECT_ROOT = Path(__file__).resolve().parents[1]
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
if str(LIB_PYTHON) not in sys.path:
    sys.path.insert(0, str(LIB_PYTHON))

from mxy.tasks.GcloudProbeConfigurator import GcloudProbeConfigurator  # noqa: E402
from mxy.tasks.ProbeRunner import ProbeRunner  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    """Build CLI argument parser for metaclaw-probe-ro GCP setup & verification."""
    parser = argparse.ArgumentParser(
        description="Provision or verify isolated read-only GCP service account for [PROBE]."
    )
    parser.add_argument(
        "--host-project",
        default=GcloudProbeConfigurator.DEFAULT_HOST_PROJECT,
        help="GCP project hosting the metaclaw-probe-ro service account (default: holst-scripts).",
    )
    parser.add_argument(
        "--org-id",
        default=GcloudProbeConfigurator.DEFAULT_ORG_ID,
        help="GCP Organization ID to grant read-only viewer roles (default: 421485013789).",
    )
    parser.add_argument(
        "--default-project",
        default=GcloudProbeConfigurator.DEFAULT_TARGET_PROJECT,
        help="Default project when --project is omitted in gcloud probes (default: metarotica).",
    )
    parser.add_argument(
        "--admin-account",
        default="admin@example.com",
        help="Admin gcloud account used only during one-time setup (default: admin@example.com).",
    )
    parser.add_argument(
        "--rotate-key",
        action="store_true",
        help="Mint a fresh sa_key.json even if one already exists locally.",
    )
    parser.add_argument(
        "--verify-only",
        action="store_true",
        help="Skip IAM provisioning and verify existing sa_key.json inside macOS Seatbelt.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print planned gcloud IAM commands without executing them.",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Provision or verify metaclaw-probe-ro and run Seatbelt smoke check."""
    args = build_parser().parse_args(argv)
    paths = WorkspacePaths()
    cfg = GcloudProbeConfigurator(paths)

    sa_label = cfg.format_sa_email(cfg.DEFAULT_SA_NAME, args.host_project)
    if not args.verify_only:
        res = cfg.provision(
            host_project=args.host_project,
            org_id=args.org_id if args.org_id else None,
            default_project=args.default_project,
            admin_account=args.admin_account,
            rotate_key=args.rotate_key,
            dry_run=args.dry_run,
        )
        print(json.dumps(res, indent=2))
        if args.dry_run:
            return 0
        sa_label = res["sa_email"]

    runner = ProbeRunner(paths)
    smoke = cfg.verify_probe_smoke(runner, target_project=args.default_project)
    if not smoke.get("ok") or smoke["results"][0]["returncode"] != 0:
        print(f"[WARN] Smoke verification returned: {smoke}", file=sys.stderr)
        return 1
    proj_num = smoke["results"][0]["output"].strip()
    print(f"[OK] Verified Seatbelt gcloud probe as {sa_label} (projectNumber={proj_num}).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
