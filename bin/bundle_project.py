#!/usr/bin/env python3
"""Zero-CWD CLI to generate {INTERFACE,CLI,INVENTORY}.md, workspace indexes, and bundles."""

import argparse
import sys
from pathlib import Path
from typing import List, Optional, Sequence

SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR.parent
PROJECTS_ROOT_DEFAULT = PROJECT_ROOT.parent
LIB_PYTHON_DIR = PROJECT_ROOT / "lib" / "python"
COMMON_LIB_DIR = PROJECTS_ROOT_DEFAULT / "core" / "lib" / "python"

for _lib_dir in (LIB_PYTHON_DIR, COMMON_LIB_DIR):
    if _lib_dir.is_dir() and str(_lib_dir) not in sys.path:
        sys.path.insert(0, str(_lib_dir))

from mxy import tasks  # IncrementalIndexCache, InterfaceGenerator, ProjectBundler, WorkspaceDocStitcher  # noqa: E402
from mxy.core import log  # TextTable  # noqa: E402


def _rel_output_path(projects_root: Path, target: Path) -> str:
    """Return workspace-relative POSIX path when inside projects_root."""
    resolved = target.resolve()
    root = projects_root.resolve()
    try:
        return resolved.relative_to(root).as_posix()
    except ValueError:
        return resolved.as_posix()


def _build_artifact_table() -> log.TextTable:
    """Build streaming TextTable for generated index and bundle artifacts."""
    return log.TextTable(
        [
            {"key": "kind", "label": "ARTIFACT", "width": 19, "align": "left"},
            {"key": "path", "label": "PATH", "width": 44, "align": "left"},
            {"key": "size", "label": "BYTES", "width": 11, "align": "right"},
            {"key": "note", "label": "STATUS", "width": 10, "align": "left"},
        ],
        sep="  ",
    )


def _emit_artifact_row(
    table: log.TextTable,
    projects_root: Path,
    kind: str,
    path: Path,
    note: str = "written",
    quiet: bool = False,
) -> str:
    """Stream one aligned artifact row and return its workspace-relative path."""
    rel = _rel_output_path(projects_root, path)
    if not quiet:
        table.writeRow(
            {
                "kind": kind,
                "path": rel,
                "size": f"{path.stat().st_size:,}",
                "note": note,
            }
        )
    return rel


def _emit_output_receipts(receipts: Sequence[str], quiet: bool = False) -> None:
    """Print deduplicated workspace-relative Output: receipts for written files."""
    if quiet:
        return
    seen = set()
    for rel in receipts:
        if rel in seen:
            continue
        seen.add(rel)
        print(f"Output: {rel}", flush=True)


def _print_project_index_paths(
    projects_root: Path,
    iface_path: Path,
    cli_path: Path,
    inv_path: Path,
    cached: bool = False,
    table: Optional[log.TextTable] = None,
    quiet: bool = False,
) -> List[str]:
    """Stream formatted per-project index rows and return relative paths."""
    tbl = table or _build_artifact_table()
    note = "[cached]" if cached else "written"
    rels = [
        _emit_artifact_row(tbl, projects_root, "Interface Index", iface_path, note, quiet),
        _emit_artifact_row(tbl, projects_root, "CLI Reference", cli_path, note, quiet),
        _emit_artifact_row(tbl, projects_root, "Project Inventory", inv_path, note, quiet),
    ]
    return rels


def _run_interface_only(
    projects_root: Path,
    indexer: tasks.InterfaceGenerator,
    targets: List[str],
    all_formal: bool,
    quiet: bool = False,
    force: bool = False,
) -> None:
    """Refresh target project docs and stitch root WORKSPACE_* in O(Projects)."""
    valid_targets: List[str] = []
    for proj in targets:
        if not (projects_root / proj).is_dir():
            print(
                f"  [SKIP] Project folder not found: {projects_root / proj}",
                file=sys.stderr,
                flush=True,
            )
            continue
        valid_targets.append(proj)

    table = _build_artifact_table()
    if not quiet:
        table.writeHeader()
    written_rels: List[str] = []

    def _emit_project(item: dict) -> None:
        cached = bool(item.get("skipped"))
        rels = _print_project_index_paths(
            projects_root,
            item["interface_path"],
            item["cli_path"],
            item["inventory_path"],
            cached=cached,
            table=table,
            quiet=quiet,
        )
        if not cached:
            written_rels.extend(rels)

    if all_formal and not force:
        sync_res = indexer.syncWorkspaceIndexes(
            valid_targets, on_project_done=_emit_project
        )
    else:
        stitcher = tasks.WorkspaceDocStitcher(projects_root)
        cache = tasks.IncrementalIndexCache(projects_root)
        sync_res = stitcher.refreshAndStitch(
            targets=valid_targets,
            force=force,
            all_formal=all_formal,
            indexer=indexer,
            cache=cache,
            on_project_done=_emit_project,
        )
    ws_iface = sync_res["workspace_interface"]
    ws_cli = sync_res["workspace_cli"]
    ws_inv = sync_res["workspace_inventory"]

    indexer.refresh_workspace_telemetry()
    for label, ws_path in (
        ("Workspace Index", ws_iface),
        ("Workspace CLI", ws_cli),
        ("Workspace Inventory", ws_inv),
    ):
        written_rels.append(
            _emit_artifact_row(table, projects_root, label, ws_path, "written", quiet)
        )
    _emit_output_receipts(written_rels, quiet=quiet)


def build_parser() -> argparse.ArgumentParser:
    """Build argument parser for bundle_project.py."""
    ap = argparse.ArgumentParser(
        description=(
            "Generate per-project docs/{INTERFACE,CLI,INVENTORY}.md, "
            "WORKSPACE_{INTERFACE,CLI,INVENTORY}.md, <proj>_bundle.txt (slim), "
            "<proj>_bundle_all.txt (with tests), and <proj>_data.txt (curated data)."
        )
    )
    ap.add_argument(
        "projects",
        nargs="*",
        default=[],
        help="Project names under PROJECTS_ROOT (default: all discovered formal projects)",
    )
    ap.add_argument(
        "--all",
        action="store_true",
        help="Dynamically process all formal {bin,data,docs,lib,tests} sibling projects",
    )
    ap.add_argument("--projects-root", default=None, help="Override PROJECTS_ROOT path")
    ap.add_argument(
        "--interface-only",
        action="store_true",
        help=(
            "Only regenerate target INTERFACE.md, CLI.md, INVENTORY.md, "
            "and stitch WORKSPACE_INTERFACE.md, WORKSPACE_CLI.md, WORKSPACE_INVENTORY.md"
        ),
    )
    ap.add_argument(
        "--force",
        action="store_true",
        help="Force regeneration of target project docs even when source trees are unchanged",
    )
    ap.add_argument(
        "--no-data",
        action="store_true",
        help="Skip generating <proj>/<proj>_data.txt curated data bundles",
    )
    ap.add_argument(
        "--with-tests",
        action="store_true",
        help="Compatibility flag (both <proj>_bundle.txt and <proj>_bundle_all.txt are always built)",
    )
    ap.add_argument(
        "-d",
        "--copy-downloads",
        action="store_true",
        help="Also copy generated bundles into ~/Downloads",
    )
    ap.add_argument(
        "-q",
        "--quiet",
        action="store_true",
        help="Suppress TextTable summary and Output: receipt lines",
    )
    return ap


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Generate per-project INTERFACE/CLI/INVENTORY.md, workspace indexes, and bundles."""
    args = build_parser().parse_args(argv)
    projects_root = (
        Path(args.projects_root).expanduser().resolve()
        if args.projects_root
        else PROJECTS_ROOT_DEFAULT.resolve()
    )
    indexer = tasks.InterfaceGenerator(projects_root)
    all_formal = args.all or not args.projects
    targets = indexer.discover_formal_projects() if all_formal else args.projects

    if args.interface_only:
        _run_interface_only(
            projects_root,
            indexer,
            targets,
            all_formal,
            quiet=args.quiet,
            force=args.force,
        )
        return 0

    bundler = tasks.ProjectBundler(projects_root)
    table = _build_artifact_table()
    if not args.quiet:
        table.writeHeader()
    written_rels: List[str] = []
    bundle_note = "written+dl" if args.copy_downloads else "written"

    for proj in targets:
        if not (projects_root / proj).is_dir():
            print(f"  [SKIP] Project folder not found: {projects_root / proj}", file=sys.stderr)
            continue
        cli_path = indexer.generateProjectCli(proj)
        inv_path = indexer.generate_project_inventory(proj)
        slim_path, all_path = bundler.bundle_project_pair(
            proj, copy_to_downloads=args.copy_downloads
        )
        data_path = (
            None
            if args.no_data
            else bundler.bundle_project_data(proj, copy_to_downloads=args.copy_downloads)
        )
        iface_path = projects_root / proj / "docs" / "INTERFACE.md"
        written_rels.extend(
            _print_project_index_paths(
                projects_root, iface_path, cli_path, inv_path, cached=False, table=table, quiet=args.quiet
            )
        )
        written_rels.append(_emit_artifact_row(table, projects_root, "Slim Bundle", slim_path, bundle_note, args.quiet))
        written_rels.append(_emit_artifact_row(table, projects_root, "Full Bundle", all_path, bundle_note, args.quiet))
        if data_path is not None:
            written_rels.append(_emit_artifact_row(table, projects_root, "Data Bundle", data_path, bundle_note, args.quiet))

    pub_projs = tasks.IncrementalIndexCache(projects_root)._filterPublicProjects(
        indexer.discover_formal_projects()
    )
    ws_iface = indexer.generate_workspace_interface(
        project_names=pub_projs, refresh_project_interfaces=not all_formal
    )
    ws_cli = indexer.generateWorkspaceCli(
        project_names=pub_projs, refresh_project_clis=not all_formal
    )
    ws_inv = indexer.generate_workspace_inventory(project_names=pub_projs)
    indexer.refresh_workspace_telemetry()
    for label, ws_path in (
        ("Workspace Index", ws_iface),
        ("Workspace CLI", ws_cli),
        ("Workspace Inventory", ws_inv),
    ):
        written_rels.append(_emit_artifact_row(table, projects_root, label, ws_path, "written", args.quiet))
    _emit_output_receipts(written_rels, quiet=args.quiet)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
