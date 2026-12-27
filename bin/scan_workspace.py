#!/usr/bin/env python3
"""
scan_workspace.py (v1.5) - Token-concise workspace scanner, packer, and verifier.

Examples:
  python3 tasks/bin/scan_workspace.py -w hcip compactorx -o ~/Downloads/workspace_scan.md
  python3 tasks/bin/scan_workspace.py -w --ignore-missing --pack ~/Downloads/handoff_pack.txt Makefile
  python3 tasks/bin/scan_workspace.py -w --pack ~/Downloads/handoff_pack.txt -l files.txt
  python3 tasks/bin/scan_workspace.py --unpack ~/Downloads/handoff_pack.txt -o /tmp/unpacked
  python3 tasks/bin/scan_workspace.py --unpack ~/Downloads/handoff_pack.txt --verify-only
"""

import argparse
import sys
from pathlib import Path
from typing import List, Optional, Sequence

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PROJECTS_ROOT_DEFAULT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB = PROJECTS_ROOT_DEFAULT / "core" / "lib" / "python"
for _lib in (LIB_PYTHON, COMMON_LIB):
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy import tasks  # OsPlatformAdapter, PackCodec, WorkspaceTreeScanner  # noqa: E402
from mxy.core import log  # TextTable  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    """Build CLI argument parser for workspace scanning, packing, and unpacking."""
    parser = argparse.ArgumentParser(
        description="Generate a token-concise workspace inventory, pack files, or unpack verified packs."
    )
    parser.add_argument(
        "subdirs",
        nargs="*",
        help="Optional subdirectories (or file paths when using --pack) to narrow focus to.",
    )
    parser.add_argument(
        "-r",
        "--root",
        type=str,
        default=None,
        help="Explicit base directory to scan (defaults to current directory unless -w is set).",
    )
    parser.add_argument(
        "-w",
        "--workspace",
        action="store_true",
        help=f"Anchor base directory at PROJECTS_ROOT ({PROJECTS_ROOT_DEFAULT}) regardless of CWD.",
    )
    parser.add_argument(
        "-o",
        "--output",
        type=str,
        default=None,
        help="Output file for inventory scan, or destination directory when using --unpack.",
    )
    parser.add_argument(
        "-c",
        "--copy",
        action="store_true",
        help="Copy generated Markdown inventory (or packed bundle) to system clipboard.",
    )
    parser.add_argument(
        "--expand-caches",
        action="store_true",
        help="List individual files inside cache/archive dirs (_uid_attachments, out_rfqs, etc.).",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="Include dotfiles, .bak backups, and *_bundle{,_all}.txt files.",
    )
    parser.add_argument(
        "--pack",
        type=str,
        default=None,
        metavar="OUT_FILE",
        help="Pack the listed file paths into a single uploadable text bundle at OUT_FILE.",
    )
    parser.add_argument(
        "--unpack",
        type=str,
        default=None,
        metavar="PACK_FILE",
        help="Verify digests and unpack a METACLAW multi-file pack into -o/--output DEST_DIR.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Verify pack paths and SHA-256 digests without writing files when using --unpack.",
    )
    parser.add_argument(
        "--verify-only",
        action="store_true",
        help="Verify pack manifest, line/byte counts, and SHA-256 digests without unpacking.",
    )
    parser.add_argument(
        "-l",
        "--listfile",
        action="append",
        default=[],
        metavar="LIST_FILE",
        help="Read newline-delimited file paths to pack (ignores '#' comments and blank lines).",
    )
    parser.add_argument(
        "--ignore-missing",
        action="store_true",
        help="Skip missing or non-file paths with a stderr [SKIP] note when using --pack.",
    )
    parser.add_argument(
        "-q",
        "--quiet",
        action="store_true",
        help="Suppress TextTable summary and Output: receipt when writing files.",
    )
    return parser


def _rel_output_path(out_path: Path, base_dir: Path) -> str:
    """Return path relative to workspace root or base_dir when possible."""
    resolved = out_path.resolve()
    for anchor in (PROJECTS_ROOT_DEFAULT.resolve(), base_dir.resolve()):
        try:
            return resolved.relative_to(anchor).as_posix()
        except ValueError:
            continue
    return resolved.as_posix()


def _emit_write_summary(
    action: str,
    items: int,
    byte_count: int,
    out_path: Path,
    base_dir: Path,
    quiet: bool = False,
) -> None:
    """Emit aligned TextTable summary and Output: receipt for a written file or dir."""
    if quiet:
        return
    rel = _rel_output_path(out_path, base_dir)
    tbl = log.TextTable(
        [
            {"key": "action", "label": "ACTION", "width": 10, "align": "left"},
            {"key": "items", "label": "ITEMS", "width": 7, "align": "right"},
            {"key": "bytes", "label": "BYTES", "width": 11, "align": "right"},
            {"key": "output", "label": "PATH", "width": 44, "align": "left"},
        ],
        sep="  ",
    )
    tbl.writeRows(
        [{"action": action, "items": f"{items:,}", "bytes": f"{byte_count:,}", "output": rel}]
    )
    print(f"Output: {rel}", flush=True)


def _collect_pack_targets(positional: List[str], listfiles: List[str], base_dir: Path) -> List[str]:
    """Combine listfile entries and positional file paths in deterministic order."""
    targets: List[str] = []
    for raw_lf in listfiles:
        lf_cand = Path(raw_lf).expanduser()
        lf_path = lf_cand.resolve() if lf_cand.is_absolute() else (base_dir / lf_cand).resolve()
        if not lf_path.is_file():
            if lf_cand.exists() and lf_cand.is_file():
                lf_path = lf_cand.resolve()
            else:
                raise FileNotFoundError(f"Listfile not found: {raw_lf}")
        targets.extend(tasks.WorkspaceTreeScanner.read_listfile(lf_path))
    targets.extend(positional)
    return targets


def copy_to_clipboard(
    text: str, os_adapter: Optional[tasks.OsPlatformAdapter] = None
) -> None:
    """Copy text to the OS clipboard via OsPlatformAdapter or exit with an error."""
    adp = os_adapter or tasks.OsPlatformAdapter()
    ok, err = adp.write_clipboard(text)
    if not ok:
        sys.exit(f"[ERROR] Failed to copy to clipboard: {err}")


def _run_pack(args: argparse.Namespace, base_dir: Path) -> int:
    """Execute --pack mode and emit write summary and optional clipboard copy."""
    try:
        pack_targets = _collect_pack_targets(args.subdirs, args.listfile, base_dir)
    except FileNotFoundError as exc:
        sys.exit(f"[ERROR] {exc}")
    if not pack_targets:
        sys.exit("[ERROR] Pass one or more file paths (or -l/--listfile) when using --pack.")
    try:
        count, total_b, out_p = tasks.WorkspaceTreeScanner.pack_files(
            base_dir,
            pack_targets,
            Path(args.pack),
            ignore_missing=args.ignore_missing,
        )
    except FileNotFoundError as exc:
        sys.exit(f"[ERROR] {exc}")
    _emit_write_summary("pack", count, total_b, out_p, base_dir, quiet=args.quiet)
    if args.copy:
        copy_to_clipboard(out_p.read_text(encoding="utf-8"))
        if not args.quiet:
            print("[OK] Copied packed bundle to clipboard.")
    return 0


def _run_unpack(args: argparse.Namespace, base_dir: Path) -> int:
    """Execute --unpack mode with SHA-256 verification and safe path checks."""
    if not args.verify_only and not args.output:
        sys.exit("[ERROR] --unpack requires -o/--output <DEST_DIR> (or pass --verify-only).")
    pack_path = Path(args.unpack).expanduser()
    dest_dir = Path(args.output).expanduser() if args.output else None
    try:
        res = tasks.PackCodec.unpackPack(
            pack_path,
            dest_dir=dest_dir,
            dry_run=bool(args.dry_run),
            verify_only=bool(args.verify_only),
        )
    except (FileNotFoundError, ValueError, OSError) as exc:
        sys.exit(f"[ERROR] {exc}")
    action_lbl = "verify" if args.verify_only else ("dry-run" if args.dry_run else "unpack")
    receipt_target = dest_dir if dest_dir is not None else pack_path
    _emit_write_summary(
        action_lbl,
        int(res["file_count"]),
        int(res["total_bytes"]),
        receipt_target,
        base_dir,
        quiet=args.quiet,
    )
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Run workspace scan, multi-file pack, or digest-verified unpack."""
    args = build_parser().parse_args(argv)
    if args.pack and args.unpack:
        sys.exit("[ERROR] Cannot combine --pack and --unpack in one invocation.")
    if args.root:
        base_dir = Path(args.root).expanduser().resolve()
    elif args.workspace:
        base_dir = PROJECTS_ROOT_DEFAULT
    else:
        base_dir = Path.cwd().resolve()

    if args.unpack:
        return _run_unpack(args, base_dir)
    if args.pack:
        return _run_pack(args, base_dir)

    scanner = tasks.WorkspaceTreeScanner(
        expand_caches=args.expand_caches,
        include_backups=args.all,
    )
    try:
        report = scanner.scan(base_dir, focus_subdirs=args.subdirs or None)
    except FileNotFoundError as exc:
        sys.exit(f"[ERROR] {exc}")

    if args.output:
        out_path = Path(args.output).expanduser().resolve()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(report, encoding="utf-8")
        _emit_write_summary(
            "scan",
            len(report.splitlines()),
            out_path.stat().st_size,
            out_path,
            base_dir,
            quiet=args.quiet,
        )
    else:
        sys.stdout.write(report)

    if args.copy:
        copy_to_clipboard(report)
        if args.output and not args.quiet:
            print("[OK] Copied inventory to clipboard.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
