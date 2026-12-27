#!/usr/bin/env python3
"""Zero-CWD per-project SemVer parity verifier and bumper."""

import argparse
import sys
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

_ANCHOR_PROJECTS_ROOT = Path(__file__).resolve().parents[2]
for _rel in ("core/lib/python", "tasks/lib/python"):
    _lib_dir = _ANCHOR_PROJECTS_ROOT / _rel
    if _lib_dir.is_dir() and str(_lib_dir) not in sys.path:
        sys.path.insert(0, str(_lib_dir))

from mxy.core import log, workspace  # ProjectVersionManager, TextTable  # noqa: E402
from mxy import tasks  # ProjectSemverBumper  # noqa: E402

SEMVER_RE = tasks.ProjectSemverBumper.SEMVER_RE


def build_parser() -> argparse.ArgumentParser:
    """Build zero-CWD CLI parser for per-project SemVer check and bump."""
    parser = argparse.ArgumentParser(
        description="Verify intra-project SemVer parity or bump per-project versions."
    )
    parser.add_argument(
        "version",
        nargs="?",
        default=None,
        help="Target X.Y.Z semantic version (mutually exclusive with --bump).",
    )
    parser.add_argument(
        "--projects-root",
        default=None,
        help="Explicit PROJECTS_ROOT directory (defaults to __file__ anchor).",
    )
    parser.add_argument(
        "--project",
        action="append",
        default=None,
        metavar="SLUG",
        help="Formal project slug to check or bump (may be passed multiple times).",
    )
    parser.add_argument(
        "--bump",
        choices=("patch", "minor"),
        default=None,
        help="Programmatically increment patch or minor SemVer per selected project.",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify intra-project version parity independently per project.",
    )
    parser.add_argument(
        "--all-mv3",
        action="store_true",
        help="Include present optional MV3 extensions (compactorx, audiox).",
    )
    parser.add_argument(
        "-q",
        "--quiet",
        action="store_true",
        help="Suppress TextTable summary and Output: receipts.",
    )
    return parser


def select_highest_semver(versions: Iterable[str]) -> Optional[str]:
    """Return highest parsed SemVer string from versions via ProjectSemverBumper."""
    return tasks.ProjectSemverBumper.selectHighestSemver(versions)


def read_versions(
    root: Path,
    include_optional_mv3: bool = False,
    projects: Optional[Sequence[str]] = None,
) -> Dict[str, Optional[str]]:
    """Read current intra-project version strings across selected projects."""
    bumper = tasks.ProjectSemverBumper(root)
    res = bumper.checkWorkspaceParity(
        projects=projects, include_optional_mv3=include_optional_mv3
    )
    merged: Dict[str, Optional[str]] = {}
    for proj_res in res["projects"].values():
        merged.update(proj_res["targets"])
    return merged


def _resolve_bump_projects(
    bumper: tasks.ProjectSemverBumper,
    projects: Optional[Sequence[str]],
    include_optional_mv3: bool,
) -> List[str]:
    """Resolve ordered project slugs to bump for explicit or default scopes."""
    if projects:
        return [str(p).strip() for p in projects if str(p).strip()]
    candidates: List[str] = list(bumper.CORE_PROJECTS)
    if include_optional_mv3:
        candidates.extend(bumper.OPTIONAL_MV3_PROJECTS)
    return [
        proj
        for proj in candidates
        if (bumper.projects_root / proj).is_dir()
        and bool(bumper.resolveProjectTargets(proj))
    ]


def apply_version_bump(
    root: Path,
    new_version: Optional[str] = None,
    projects: Optional[Sequence[str]] = None,
    bump_part: Optional[str] = None,
    include_optional_mv3: bool = True,
) -> List[str]:
    """Atomically bump selected projects and return updated workspace-relative paths."""
    bumper = tasks.ProjectSemverBumper(root)
    scope = _resolve_bump_projects(bumper, projects, include_optional_mv3)
    if not scope:
        raise ValueError("No versioned projects found to bump.")
    updated: List[str] = []
    for proj in scope:
        res = bumper.bumpProject(
            proj, new_version=new_version, bump_part=bump_part
        )
        updated.extend(res["updated_files"])
    return updated


def _emit_bump_summary(rows: Sequence[Tuple[str, str]]) -> None:
    """Emit aligned TextTable summary and workspace-relative Output: receipts."""
    tbl = log.TextTable(
        [
            {"key": "target", "label": "TARGET", "width": 46, "align": "left"},
            {"key": "version", "label": "VERSION", "width": 10, "align": "left"},
            {"key": "status", "label": "STATUS", "width": 8, "align": "left"},
        ],
        sep="  ",
    )
    tbl.writeRows(
        [{"target": rel, "version": ver, "status": "bumped"} for rel, ver in rows]
    )
    for rel, _ver in rows:
        print(f"Output: {rel}", flush=True)


def _run_check(
    bumper: tasks.ProjectSemverBumper,
    projects: Optional[Sequence[str]],
    include_optional_mv3: bool,
    raw_ver: Optional[str],
    quiet: bool,
) -> int:
    """Execute --check across selected projects independently."""
    try:
        res = bumper.checkWorkspaceParity(
            projects=projects,
            include_optional_mv3=include_optional_mv3,
            expected_version=raw_ver,
        )
    except (FileNotFoundError, ValueError) as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1
    if not res["projects"]:
        print("[ERROR] No versioned project files found.", file=sys.stderr)
        return 1
    if not res["ok"]:
        for proj in res["failed_projects"]:
            p_res = res["projects"][proj]
            detail = ", ".join(p_res["mismatches"]) or "invalid SemVer"
            print(
                f"[FAIL] {proj} version mismatch against {p_res['version']}: {detail}",
                file=sys.stderr,
            )
        return 1
    if not quiet:
        parts = [
            f"{proj}={p_res['version']} ({len(p_res['targets'])} file(s))"
            for proj, p_res in res["projects"].items()
        ]
        print(f"[OK] Intra-project SemVer parity verified: {', '.join(parts)}.")
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Run per-project SemVer parity check or atomic bump from CLI."""
    args = build_parser().parse_args(argv)
    root = (
        Path(args.projects_root).expanduser().resolve()
        if args.projects_root
        else _ANCHOR_PROJECTS_ROOT
    )
    raw_ver = str(args.version).strip().lstrip("vV") if args.version else None
    if raw_ver is not None and workspace.ProjectVersionManager.parseSemver(raw_ver) is None:
        print(
            f"[ERROR] Invalid semantic version {args.version!r}; expected X.Y.Z.",
            file=sys.stderr,
        )
        return 2

    bumper = tasks.ProjectSemverBumper(root)
    if args.check:
        if args.bump is not None:
            print("[ERROR] --bump cannot be combined with --check.", file=sys.stderr)
            return 2
        return _run_check(bumper, args.project, bool(args.all_mv3), raw_ver, bool(args.quiet))

    if raw_ver is not None and args.bump is not None:
        print("[ERROR] Provide either X.Y.Z version or --bump, not both.", file=sys.stderr)
        return 2
    if raw_ver is None and args.bump is None:
        print("[ERROR] Provide X.Y.Z version, --bump patch|minor, or --check.", file=sys.stderr)
        return 2

    include_mv3 = bool(args.all_mv3) or (args.project is None and args.bump is None)
    try:
        scope = _resolve_bump_projects(bumper, args.project, include_mv3)
        if not scope:
            raise ValueError("No versioned projects found to bump.")
        rows: List[Tuple[str, str]] = []
        summary_parts: List[str] = []
        for proj in scope:
            res = bumper.bumpProject(proj, new_version=raw_ver, bump_part=args.bump)
            for rel in res["updated_files"]:
                rows.append((rel, res["version"]))
            summary_parts.append(f"{proj}={res['version']} ({len(res['updated_files'])} file(s))")
    except (FileNotFoundError, OSError, ValueError) as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1

    if not args.quiet:
        _emit_bump_summary(rows)
        print(f"[OK] Bumped {len(rows)} file(s): {', '.join(summary_parts)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
