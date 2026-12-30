#!/usr/bin/env python3
"""
sync_todos.py (v4.12) - Thin OO CLI Orchestrator for the MetaClaw todo Project.

Delegates path sandboxing, 5-backtick capture parsing, multi-error quarantine
unpacking, overlay repair and promotion (-Q / --quarantine), multi-part assembly,
[READ] and [SPRINT] / [SPRINT_UPDATE] validation, --sprint launch queueing,
--issue black-box diagnostic recording, Seatbelt test execution, HTTP companion
serving, DAG scheduling, SVG/ICS rendering, and persisted inventory/telemetry
refreshes to mxy.tasks.*.
"""

import argparse
import datetime
import subprocess
import sys
import webbrowser
from pathlib import Path
from typing import List, Optional

SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR.parent
LIB_PYTHON_DIR = PROJECT_ROOT / "lib" / "python"
COMMON_LIB_PYTHON_DIR = PROJECT_ROOT.parent / "core" / "lib" / "python"

for _sys_dir in (COMMON_LIB_PYTHON_DIR, LIB_PYTHON_DIR):
    if _sys_dir.is_dir() and str(_sys_dir) not in sys.path:
        sys.path.insert(0, str(_sys_dir))

from mxy.tasks.AddendumNumberer import AddendumNumberer  # noqa: E402
from mxy.tasks.AtomicFileStager import AtomicFileStager  # noqa: E402
from mxy.tasks.CaptureParser import CaptureParser  # noqa: E402
from mxy.tasks.CodeValidator import CodeValidator  # noqa: E402
from mxy.tasks.GcalSyncer import GcalSyncer  # noqa: E402
from mxy.tasks.HodoBridgeHandler import HodoBridgeHandler  # noqa: E402
from mxy.tasks.InterfaceGenerator import InterfaceGenerator  # noqa: E402
from mxy.tasks.IssueBundleRecorder import IssueBundleRecorder  # noqa: E402
from mxy.tasks.LedgerApplier import LedgerApplier  # noqa: E402
from mxy.tasks.QuarantineManager import QuarantineManager  # noqa: E402
from mxy.tasks.TicklerLoader import TicklerLoader  # noqa: E402
from mxy.tasks.TodoDagScheduler import TodoDagScheduler  # noqa: E402
from mxy.tasks.TodoDashboardRenderer import TodoDashboardRenderer  # noqa: E402
from mxy.tasks.TodoIcsWriter import TodoIcsWriter  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402
from mxy.tasks.OsPlatformAdapter import OsPlatformAdapter  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    """Build CLI argument parser for Mode B capture ingestion and companion serving."""
    ap = argparse.ArgumentParser(
        description=(
            "Ingest 5-backtick [FILE:path]/[FILE:path PART=k/N]/[JSON]/[TODO]/[REM]/[ADD]/"
            "[READ]/[ATTACH]/[SPRINT]/[SPRINT_UPDATE] captures anchored at PROJECTS_ROOT, "
            "queue Stage-0 sprints (--sprint), record diagnostic issue bundles (--issue), "
            "unpack/promote quarantined blocks (-Q), run HTTP bridge (--serve), and refresh inventories/SVG."
        )
    )
    ap.add_argument("--projects-root", default=None, help="Explicit path to workspace/src/projects")
    ap.add_argument("--project", default="hcip", help="Domain project name (default: hcip)")
    ap.add_argument("--data-dir", default=None, help="Explicit override path to <project>/data")
    ap.add_argument("--downloads-dir", default="~/Downloads", help="Downloads folder to scan")
    ap.add_argument("--file", default=None, help="Specific capture file to validate and ingest")
    ap.add_argument(
        "--sprint",
        default=None,
        help="Validate a Stage-0 seed or full [SPRINT] manifest file and queue pending_sprint_launch.json",
    )
    ap.add_argument(
        "--issue",
        default=None,
        help="Record a sanitized black-box diagnostic issue bundle into tasks/data/issues/ with note",
    )
    ap.add_argument(
        "--clipboard",
        action="store_true",
        help="Ingest capture block from system clipboard",
    )
    ap.add_argument(
        "-Q",
        "--quarantine",
        action="store_true",
        help="Validate and promote repaired files/channels from tasks/data/.quarantine/",
    )
    ap.add_argument(
        "--quarantine-check",
        action="store_true",
        help="Dry-run validate all files in tasks/data/.quarantine/ without promoting",
    )
    ap.add_argument(
        "-t",
        "--test",
        action="store_true",
        help="Run unit tests for touched projects after ingest or quarantine promotion",
    )
    ap.add_argument(
        "--no-ingest",
        action="store_true",
        help="Rebuild SVG/ICS, inventories, and telemetry only",
    )
    ap.add_argument(
        "--serve",
        action="store_true",
        help="Run localhost HTTP companion bridge (default 127.0.0.1:8766) for gemx",
    )
    ap.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Stream full unit-test and probe command output in --serve / --test mode",
    )
    ap.add_argument(
        "--host",
        default=HodoBridgeHandler.DEFAULT_HOST,
        help="Bind host for --serve (default: 127.0.0.1)",
    )
    ap.add_argument(
        "--port",
        type=int,
        default=HodoBridgeHandler.DEFAULT_PORT,
        help="Bind port for --serve (default: 8766)",
    )
    ap.add_argument(
        "--draft",
        action="store_true",
        help="Invoke mail/bin/dispatch_rfqs.py <project> draft on <project>/data/mail/draft_output.json",
    )
    ap.add_argument(
        "--draft-overwrite",
        action="store_true",
        help="Pass --overwrite when staging Gmail reply drafts via --draft",
    )
    ap.add_argument("--stage", dest="draft", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument(
        "--stage-overwrite", dest="draft_overwrite", action="store_true", help=argparse.SUPPRESS
    )
    ap.add_argument(
        "--normalize-addendum",
        action="store_true",
        help="Normalize symbolic delta tags in <project>_master_v<N>_addendum.md",
    )
    ap.add_argument("--todo-file", default=None, help="Override target TODO markdown path")
    ap.add_argument("--rem-file", default=None, help="Override target Playbook markdown path")
    ap.add_argument("--add-file", default=None, help="Override target Addendum markdown path")
    ap.add_argument("--json-file", default=None, help="Override target draft JSON output path")
    ap.add_argument("--open", action="store_true", help="Open dashboard HTML in browser")
    ap.add_argument("--no-open", action="store_true", help="Suppress browser open")
    ap.add_argument("--gcal", action="store_true", help="Sync scheduled tasks to Google Calendar")
    ap.add_argument(
        "--gcal-dry-run",
        action="store_true",
        help="Preview Google Calendar sync counts without mutating remote events",
    )
    return ap


def _print_quarantine_errors(paths: WorkspacePaths, errors: List[dict]) -> None:
    """Print Emacs-clickable file:line: message diagnostics for quarantined blocks."""
    print(
        f"  [QUARANTINE VALIDATION FAILED] {len(errors)} error(s) remaining:",
        file=sys.stderr,
    )
    for err in errors:
        jump = err.get("jump_path") or paths.format_rel(paths.quarantine_dir)
        line_no = err.get("line") or 1
        print(f"    {jump}:{line_no}: {err.get('message')}", file=sys.stderr)
    if paths.quarantine_errors_path.is_file():
        print(
            f"  ! Error jump list : {paths.format_rel(paths.quarantine_errors_path)}",
            file=sys.stderr,
        )


def _run_sprint_launch_queue(
    paths: WorkspacePaths,
    parser: CaptureParser,
    indexer: InterfaceGenerator,
    sprint_arg: str,
    active_ver: int,
) -> None:
    """Validate --sprint <file>, refresh interfaces/inventories, and write pending_sprint_launch.json."""
    sprint_path = Path(sprint_arg).expanduser().resolve()
    if not sprint_path.is_file():
        sys.exit(f"ERROR: Sprint file not found: {sprint_path}")

    raw_sprint = sprint_path.read_text(encoding="utf-8-sig", errors="replace")
    kind, payload, s_err = parser.parse_sprint_launch_text(raw_sprint)
    if s_err is not None or kind is None or payload is None:
        sys.exit(f"ERROR: Invalid sprint file ({sprint_path.name}): {s_err}")

    formal = WorkspacePaths.discover_formal_projects(paths.projects_root)
    if formal:
        indexer.generate_workspace_interface(formal)
        indexer.generate_workspace_inventory(formal)
    else:
        for proj_name in payload.get("target_projects") or []:
            proj_dir = paths.projects_root / proj_name
            if proj_dir.is_dir():
                if (proj_dir / "lib").is_dir() or (proj_dir / "bin").is_dir():
                    indexer.generate_project_interface(proj_name)
                indexer.generate_project_inventory(proj_name)
        indexer.generate_workspace_inventory([])

    indexer.refresh_workspace_telemetry(active_ver)
    rec = parser.write_pending_sprint_launch(
        kind=kind,
        payload=payload,
        source_file=paths.format_rel(sprint_path),
    )
    print(
        f"  + Queued [SPRINT] {kind} '{rec['sprint_id']}' ({rec['launch_id']}) "
        f"-> {paths.format_rel(paths.pending_sprint_launch_path)}"
    )
    print("  + Open or keep a Gemini tab active with hodo-serve running for GemX auto-claim.")

def _stage_parsed_sprint_launches(
    paths: WorkspacePaths,
    parser: CaptureParser,
    sprint_manifests: List[dict],
    sprint_seeds: List[dict],
    source_label: str,
) -> None:
    """Write pending_sprint_launch.json for parsed [SPRINT] manifests or Stage-0 seeds."""
    if sprint_manifests:
        man_rec = parser.write_pending_sprint_launch(
            "manifest", sprint_manifests[-1], source_file=source_label
        )
        print(
            f"  + Queued [SPRINT] manifest '{man_rec['sprint_id']}' ({man_rec['launch_id']}) "
            f"-> {paths.format_rel(paths.pending_sprint_launch_path)}"
        )
    if sprint_seeds:
        seed_rec = parser.write_pending_sprint_launch(
            "seed", sprint_seeds[-1], source_file=source_label
        )
        print(
            f"  + Queued Stage-0 [SPRINT] seed '{seed_rec['sprint_id']}' ({seed_rec['launch_id']}) "
            f"-> {paths.format_rel(paths.pending_sprint_launch_path)}"
        )


def _report_queued_exec_count(counts: dict, source_label: str) -> None:
    exec_cnt = int(counts.get("EXEC", 0) or 0)
    if exec_cnt > 0:
        print(
            f"  + Queued {exec_cnt} human-only [EXEC] item(s) from {source_label} "
            "(inspect with :list or chatx_exec.py --list)."
        )

def read_clipboard_capture(
    os_adapter: Optional[OsPlatformAdapter] = None,
) -> str:
    """Read UTF-8 capture text from the OS clipboard via OsPlatformAdapter."""
    adp = os_adapter or OsPlatformAdapter()
    text, err = adp.read_clipboard()
    if err is not None or text is None:
        sys.exit(f"ERROR: Failed to read clipboard: {err}")
    return text

def main() -> None:
    """CLI entrypoint orchestrating Mode B ingest, quarantine, sprint launch, and bridge serving."""
    args = build_parser().parse_args()

    paths = WorkspacePaths(
        projects_root=Path(args.projects_root) if args.projects_root else None,
        domain_project=args.project,
        explicit_data_dir=args.data_dir,
    )
    paths.ensure_dirs()

    if args.serve:
        HodoBridgeHandler.serve_forever(
            paths, host=args.host, port=args.port, verbose=args.verbose
        )
        return

    if args.issue is not None:
        issue_res = IssueBundleRecorder(paths).record_issue_bundle(
            note=str(args.issue),
            source="cli-hodo",
        )
        print(
            f"  + Recorded diagnostic issue bundle ({issue_res['bytes']} B) "
            f"-> {issue_res['rel_path']}"
        )
        print(
            f"  + Updated latest issue pointer -> {issue_res['latest_rel_path']} "
            f"(attach via {issue_res['shorthand']})"
        )
        return

    active_ver = paths.detect_active_version()
    validator = CodeValidator()
    parser = CaptureParser(paths, validator)
    indexer = InterfaceGenerator(paths.projects_root)

    if args.sprint:
        _run_sprint_launch_queue(paths, parser, indexer, args.sprint, active_ver)
        return

    targets = paths.resolve_targets(
        args.todo_file, args.rem_file, args.add_file, args.json_file
    )

    stager = AtomicFileStager(paths, validator)
    numberer = AddendumNumberer()
    scheduler = TodoDagScheduler(validator)
    applier = LedgerApplier(paths, stager, numberer, scheduler, validator)
    quarantine_mgr = QuarantineManager(paths, validator, applier)
    state = applier.load_state()

    if args.quarantine_check:
        report = quarantine_mgr.inspect_and_validate_quarantine()
        if not report["ok"]:
            _print_quarantine_errors(paths, report["errors"])
            sys.exit(1)
        print(
            f"  + Quarantine clean: {report['file_count']} file(s) validated in "
            f"{paths.format_rel(paths.quarantine_dir)} (promote with 'hodo -Q')."
        )
        return

    print(f"Projects Root : {paths.projects_root}")
    print(f"TODO State Dir: {paths.todo_engine_data_dir}")
    print(f"Domain TODOs  : {paths.domain_todo_dir}")
    print(
        f"Target Files  : TODO={paths.format_rel(targets['TODO'])} | "
        f"REM={paths.format_rel(targets['REM'])} | ADD={paths.format_rel(targets['ADD'])} | "
        f"JSON={paths.format_rel(targets['JSON'])}"
    )

    if args.normalize_addendum:
        numberer.normalize_file_in_place(targets["ADD"])

    capture_attempted = False
    capture_valid = True
    capture_had_draft_payload = False
    wrote_new_draft_payload = False
    written_rels: List[str] = []

    if args.quarantine:
        capture_attempted = True
        ok_q, q_res = quarantine_mgr.apply_quarantine(targets, state)
        if not ok_q:
            _print_quarantine_errors(paths, q_res.get("errors") or [])
            sys.exit(1)
        counts = q_res["counts"]
        written_rels = q_res["written_files"]
        file_draft_rels = [r for r in written_rels if r.endswith("/data/mail/draft_output.json")]
        wrote_new_draft_payload = counts.get("JSON", 0) > 0 or bool(file_draft_rels)
        capture_had_draft_payload = wrote_new_draft_payload
        print(
            f"  + Promoted quarantine ({len(written_rels)} file(s)) -> official workspace paths "
            f"(archived to {q_res.get('archived_to')})."
        )
        _report_queued_exec_count(counts, "quarantine")
        _stage_parsed_sprint_launches(
            paths,
            parser,
            q_res.get("sprint_manifests") or [],
            q_res.get("sprint_seeds") or [],
            "quarantine",
        )
        if q_res.get("sprint_updates"):
            print(f"  + Validated {len(q_res['sprint_updates'])} [SPRINT_UPDATE] directive(s).")
    elif not args.no_ingest:
        cand_path: Optional[Path] = None
        raw_text: Optional[str] = None
        source_label: Optional[str] = None
        rename_done = False

        if args.file:
            cand_path = Path(args.file).expanduser().resolve()
            if not cand_path.exists():
                sys.exit(f"ERROR: File not found: {cand_path}")
            raw_text = cand_path.read_text(encoding="utf-8-sig", errors="replace")
            source_label = cand_path.name
            rename_done = not cand_path.name.lower().endswith((".done", ".quarantined"))
        elif args.clipboard:
            os_adp = OsPlatformAdapter()
            raw_text = read_clipboard_capture(os_adp)
            source_label = f"{os_adp.os_family} clipboard"
        else:
            dl_dir = Path(args.downloads_dir).expanduser().resolve()
            watermark = float(state.get("last_ingested_download_mtime", 0.0) or 0.0)
            cand_path = parser.find_newest_download(dl_dir, watermark_mtime=watermark)
            if cand_path is not None:
                raw_text = cand_path.read_text(encoding="utf-8-sig", errors="replace")
                source_label = cand_path.name
                rename_done = True
            else:
                print(f"  i No new unprocessed gemini-code*.txt/.md files found in {dl_dir}.")

        if raw_text is not None and source_label is not None:
            capture_attempted = True
            f_hash = applier.sha256_raw(raw_text)
            parse_res = parser.parse_with_quarantine(raw_text)
            blocks = parse_res["blocks"]
            err_reason = parse_res["error_summary"]
            cand_mtime = (
                cand_path.stat().st_mtime if (cand_path and cand_path.exists()) else 0.0
            )

            if err_reason is not None:
                capture_valid = False
                q_info = quarantine_mgr.save_quarantine(
                    raw_text, parse_res, source_label=source_label
                )
                _print_quarantine_errors(paths, q_info["errors"])
                print(
                    f"  + Unpacked {q_info['file_count']} file(s) "
                    f"({q_info['broken_file_count']} broken) -> {q_info['files_dir']}/",
                    file=sys.stderr,
                )
                print(
                    "  + Fix broken file(s) in Emacs, then run: hodo -Q",
                    file=sys.stderr,
                )
                if cand_path is not None and not args.file:
                    if cand_mtime > float(state.get("last_ingested_download_mtime", 0.0) or 0.0):
                        state["last_ingested_download_mtime"] = cand_mtime
                    if rename_done and cand_path.exists():
                        q_dl_path = Path(str(cand_path) + ".quarantined")
                        cand_path.rename(q_dl_path)
                        print(
                            f"  + Marked broken download -> {q_dl_path.name}",
                            file=sys.stderr,
                        )
                    applier.save_state(state)
            else:
                has_json_chan = bool(blocks.get("JSON"))
                if f_hash in state.get("ingested_files", {}) and not blocks.get("FILE_PART"):
                    if args.file:
                        if blocks.get("FILE"):
                            _, written_rels = stager.write_files(blocks["FILE"], source_label)
                        if has_json_chan:
                            wrote_new_draft_payload = stager.write_draft_json(
                                blocks["JSON"], targets["JSON"], source_label
                            )
                    if args.file or args.clipboard:
                        _stage_parsed_sprint_launches(
                            paths,
                            parser,
                            blocks.get("SPRINT") or [],
                            blocks.get("SPRINT_SEED") or [],
                            source_label,
                        )
                    print(f"  i Capture {source_label} already ingested earlier (0 duplicate appends).")
                else:
                    counts, written_rels, apply_err = applier.apply_blocks(
                        blocks, targets, state, source_label
                    )
                    if apply_err is not None:
                        capture_valid = False
                        q_info = quarantine_mgr.save_quarantine(
                            raw_text,
                            parse_res,
                            source_label=source_label,
                            extra_error=apply_err,
                        )
                        _print_quarantine_errors(paths, q_info["errors"])
                        print(
                            f"  + Quarantined payload -> {q_info['quarantine_dir']}/ "
                            "(fix and run 'hodo -Q')",
                            file=sys.stderr,
                        )
                    else:
                        wrote_new_draft_payload = counts.get("JSON", 0) > 0
                        _report_queued_exec_count(counts, source_label)
                        _stage_parsed_sprint_launches(
                            paths,
                            parser,
                            blocks.get("SPRINT") or [],
                            blocks.get("SPRINT_SEED") or [],
                            source_label,
                        )
                        if blocks.get("SPRINT_UPDATE"):
                            print(
                                f"  + Validated {len(blocks['SPRINT_UPDATE'])} "
                                f"[SPRINT_UPDATE] directive(s) from {source_label}."
                            )
                        if blocks.get("READ"):
                            print(
                                f"  + Validated [READ] request ({len(blocks['READ'])} file(s)) "
                                f"from {source_label}."
                            )
                        state["ingested_files"][f_hash] = {
                            "source": source_label,
                            "ingested_at": datetime.datetime.now().isoformat(timespec="seconds"),
                        }

                file_draft_rels = [
                    r for r in written_rels if r.endswith("/data/mail/draft_output.json")
                ]
                capture_had_draft_payload = has_json_chan or bool(file_draft_rels)
                if file_draft_rels:
                    wrote_new_draft_payload = True

                if capture_valid:
                    if cand_mtime > float(state.get("last_ingested_download_mtime", 0.0) or 0.0):
                        state["last_ingested_download_mtime"] = cand_mtime
                    if rename_done and cand_path and cand_path.exists():
                        done_path = Path(str(cand_path) + ".done")
                        cand_path.rename(done_path)
                        print(f"  + Renamed processed capture -> {done_path.name}")
                    applier.save_state(state)

    draft_file_rels = [r for r in written_rels if r.endswith("/data/mail/draft_output.json")]
    effective_json_target = (
        (paths.projects_root / draft_file_rels[-1]).resolve()
        if draft_file_rels
        else targets["JSON"]
    )

    if wrote_new_draft_payload and not args.draft:
        print("  i Tip: pass '--draft' (hodo --draft) to stage Gmail reply drafts.")

    if args.draft:
        if capture_attempted and not capture_valid:
            sys.exit("  [ABORTED --draft] Capture failed validation; refusing to stage stale JSON.")
        elif capture_attempted and not capture_had_draft_payload:
            print("  i Skipping --draft: capture had zero [JSON] or draft_output.json payloads.")
        else:
            rc = applier.run_rfq_draft_command(
                effective_json_target, overwrite_drafts=args.draft_overwrite
            )
            if rc != 0:
                sys.exit(rc)

    tasks = scheduler.parse_todos_file(targets["TODO"])
    scheduler.compute_schedule(tasks)

    dash_path = paths.domain_todo_dir / f"{args.project}_todo_dashboard.html"
    ics_path = paths.domain_todo_dir / f"{args.project}_todos.ics"
    TodoDashboardRenderer().write_html_dashboard(tasks, dash_path, targets["TODO"])
    TodoIcsWriter().write_ics_calendar(tasks, ics_path)
    cal_summary = TodoIcsWriter.DEFAULT_CALENDAR_SUMMARY

    touched_projects = sorted(
        {
            r.split("/", 1)[0]
            for r in written_rels
            if "/" in r and r.split("/", 1)[0] != "config"
        }
    )
    any_iface = False
    any_inv = False
    for proj_name in touched_projects:
        proj_dir = paths.projects_root / proj_name
        if not proj_dir.is_dir():
            continue
        if (proj_dir / "lib").is_dir() or (proj_dir / "bin").is_dir():
            indexer.generate_project_interface(proj_name)
            any_iface = True
        indexer.generate_project_inventory(proj_name)
        any_inv = True

    if args.no_ingest:
        formal_projs = WorkspacePaths.discover_formal_projects(paths.projects_root)
        if (paths.projects_root / "WORKSPACE_INTERFACE.md").exists() and formal_projs:
            indexer.generate_workspace_interface(formal_projs)
        indexer.generate_workspace_inventory(formal_projs if formal_projs else [])
    else:
        if any_iface and (paths.projects_root / "WORKSPACE_INTERFACE.md").exists():
            indexer.generate_workspace_interface()
        if any_inv and paths.workspace_inventory_path.exists():
            indexer.generate_workspace_inventory()

    manifest_p = indexer.refresh_workspace_telemetry(active_ver, written_rel_paths=written_rels)

    if args.test and capture_valid:
        test_targets = touched_projects if touched_projects else ["tasks"]
        test_res = HodoBridgeHandler.run_tests_for_projects(
            paths, test_targets, verbose=args.verbose
        )
        if not test_res.get("ok", True):
            sys.exit(int(test_res.get("exit_code") or 1))

    open_t = [t for t in tasks if not t.done]
    ready_t = [t for t in open_t if not t.open_blockers]
    slipped_t = [t for t in open_t if t.slip_days > 0]

    print(
        f"  + Parsed {len(tasks)} tasks ({len(open_t)} open, "
        f"{len(ready_t)} ready now, {len(slipped_t)} deadline slips)"
    )
    print(f"  + Visual DAG & Gantt : {dash_path}")
    print(f"  + iCalendar (.ics)   : {ics_path}")
    if manifest_p is not None:
        print(f"  + Project Telemetry  : {manifest_p}")

    if args.gcal or args.gcal_dry_run:
        ticklers = TicklerLoader(paths).load()
        GcalSyncer(paths, calendar_summary=cal_summary).sync_tasks(
            tasks,
            ticklers=ticklers,
            dry_run=bool(args.gcal_dry_run),
        )
    if args.open and not args.no_open:
        webbrowser.open(dash_path.as_uri())


if __name__ == "__main__":
    main()
