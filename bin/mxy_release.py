#!/usr/bin/env python3
"""Zero-CWD project version manifest, preflight delta, and release tag CLI."""

import argparse
import sys
from pathlib import Path
from typing import Any, Optional, Sequence

_ANCHOR_PROJECTS_ROOT = Path(__file__).resolve().parents[2]
_COMMON_LIB = _ANCHOR_PROJECTS_ROOT / "core" / "lib" / "python"
if _COMMON_LIB.is_dir() and str(_COMMON_LIB) not in sys.path:
    sys.path.insert(0, str(_COMMON_LIB))

from mxy.core import workspace  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    """Build zero-CWD CLI argument parser for wmc_release subcommands."""
    parser = argparse.ArgumentParser(
        description="Manage project.json versions, git preflight deltas, and tags."
    )
    parser.add_argument(
        "--projects-root",
        default=None,
        help="Explicit PROJECTS_ROOT directory (defaults to script anchor).",
    )
    sub = parser.add_subparsers(dest="subcommand", required=True)

    p_chk = sub.add_parser(
        "check", help="Verify project.json and version_targets parity."
    )
    p_chk.add_argument("project", help="Formal project slug to verify.")
    p_chk.add_argument(
        "--version", default=None, help="Optional expected X.Y.Z semantic version."
    )

    p_pre = sub.add_parser(
        "preflight", help="Print git tag delta and release preflight report."
    )
    p_pre.add_argument("project", help="Formal project slug to inspect.")
    p_pre.add_argument(
        "--stage",
        action="store_true",
        help="Write preflight Markdown into tasks/data/.packs/ and print receipt.",
    )
    p_pre.add_argument(
        "--strict",
        action="store_true",
        help="Exit non-zero when lockstep version parity fails.",
    )

    p_init = sub.add_parser(
        "init", help="Initialize declarative <project>/project.json manifest."
    )
    p_init.add_argument("project", help="Formal project slug to initialize.")
    p_init.add_argument(
        "--version", default=None, help="Initial X.Y.Z semantic version."
    )
    p_init.add_argument(
        "--overwrite",
        action="store_true",
        help="Overwrite an existing project.json manifest.",
    )

    p_bump = sub.add_parser(
        "bump", help="Atomically bump project.json and configured version targets."
    )
    p_bump.add_argument("project", help="Formal project slug to bump.")
    p_bump.add_argument("version", help="Target X.Y.Z semantic version.")
    p_bump.add_argument(
        "--create-manifest",
        action="store_true",
        help="Create <project>/project.json if it does not yet exist.",
    )

    p_tag = sub.add_parser(
        "tag", help="Cut a human-gated annotated <project>-v<version> git tag."
    )
    p_tag.add_argument("project", help="Formal project slug to tag.")
    p_tag.add_argument(
        "--version", default=None, help="Optional expected X.Y.Z version override."
    )
    p_tag.add_argument(
        "-m", "--message", default="", help="Annotated git tag message."
    )
    p_tag.add_argument(
        "--confirm",
        action="store_true",
        help="Explicit human confirmation gate required to create git tags.",
    )
    p_tag.add_argument(
        "--allow-dirty",
        action="store_true",
        help="Allow tagging when scoped project files have uncommitted edits.",
    )
    return parser


def _handle_check_and_preflight(
    mgr: Any, args: argparse.Namespace, out: Any, err: Any
) -> int:
    """Execute check or preflight subcommand and print workspace receipts."""
    if args.subcommand == "check":
        res = mgr.check_project_version(args.project, expected_version=args.version)
        checked_rels = sorted(res["targets"].keys()) or [res["manifest_rel_path"]]
        if not res["ok"]:
            detail = ", ".join(res["mismatches"]) or f"invalid version {res['version']}"
            print(
                f"[FAIL] {res['project']} version mismatch ({detail})",
                file=err,
            )
            return 1
        print(
            f"[OK] {res['project']} version {res['version']} verified "
            f"({', '.join(checked_rels)})."
        , file=out)
        return 0

    if args.stage:
        staged = mgr.stage_preflight_report(args.project)
        rep = staged["report"]
        print(staged["markdown"].rstrip(), file=out)
        print(f"[STAGED] {staged['rel_path']}", file=out)
    else:
        rep = mgr.build_preflight_report(args.project)
        print(rep["markdown"].rstrip(), file=out)
    return 1 if (args.strict and not rep["ok"]) else 0


def _handle_mutation_command(
    mgr: Any, args: argparse.Namespace, out: Any
) -> int:
    """Execute init, bump, or human-gated tag subcommand with receipts."""
    if args.subcommand == "init":
        manifest = mgr.init_manifest(
            args.project, version=args.version, overwrite=bool(args.overwrite)
        )
        print(
            f"[OK] Initialized {manifest['manifest_rel_path']} "
            f"at version {manifest['version']}.",
            file=out,
        )
        return 0

    if args.subcommand == "bump":
        res = mgr.bump_version(
            args.project,
            args.version,
            create_manifest=bool(args.create_manifest),
        )
        rels = ", ".join(res["updated_files"]) or "none"
        print(
            f"[OK] Bumped {res['project']} to {res['version']} "
            f"({len(res['updated_files'])} file(s)): {rels}",
            file=out,
        )
        return 0

    tag_res = mgr.create_release_tag(
        args.project,
        version=args.version,
        message=args.message,
        confirm=bool(args.confirm),
        allow_dirty=bool(args.allow_dirty),
    )
    print(
        f"[OK] Created tag {tag_res['tag']} from {tag_res['manifest_rel_path']} "
        f"({tag_res['message']}).",
        file=out,
    )
    return 0


def main(
    argv: Optional[Sequence[str]] = None,
    stdout: Optional[Any] = None,
    stderr: Optional[Any] = None,
) -> int:
    """Execute zero-CWD wmc_release CLI and return POSIX exit status."""
    out = stdout if stdout is not None else sys.stdout
    err = stderr if stderr is not None else sys.stderr
    args = build_parser().parse_args(argv)
    root = (
        Path(args.projects_root).expanduser().resolve()
        if args.projects_root
        else _ANCHOR_PROJECTS_ROOT
    )
    mgr = workspace.ProjectVersionManager(projects_root=root)
    try:
        if args.subcommand in ("check", "preflight"):
            return _handle_check_and_preflight(mgr, args, out, err)
        return _handle_mutation_command(mgr, args, out)
    except PermissionError as exc:
        print(f"[GATED] {exc}", file=err)
        return 2
    except (FileNotFoundError, OSError, RuntimeError, ValueError) as exc:
        print(f"[ERROR] {exc}", file=err)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
