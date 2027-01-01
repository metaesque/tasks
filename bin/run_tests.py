#!/usr/bin/env python3
"""Zero-CWD streaming unit test runner for MetaClaw Python and Node projects."""

import argparse
import datetime
import importlib
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR.parent
PROJECTS_ROOT_DEFAULT = PROJECT_ROOT.parent
LIB_PYTHON_DIR = PROJECT_ROOT / "lib" / "python"
COMMON_LIB_DIR = PROJECTS_ROOT_DEFAULT / "core" / "lib" / "python"

if (COMMON_LIB_DIR / "mxy" / "core").is_dir():
    _common_s = str(COMMON_LIB_DIR)
    if _common_s in sys.path:
        sys.path.remove(_common_s)
    sys.path.insert(0, _common_s)
if (LIB_PYTHON_DIR / "mxy" / "tasks" / "SingleTestTargetResolver.py").is_file():
    _todo_s = str(LIB_PYTHON_DIR)
    if _todo_s in sys.path:
        sys.path.remove(_todo_s)
    sys.path.insert(0, _todo_s)

from mxy import tasks  # noqa: E402  # ProjectTestShardRunner, SingleTestTargetResolver

_ENGINE_TODO_PKG = str((LIB_PYTHON_DIR / "mxy" / "tasks").resolve())
if hasattr(tasks, "__path__") and _ENGINE_TODO_PKG not in tasks.__path__:
    tasks.__path__.append(_ENGINE_TODO_PKG)

_REQUIRED_EXPORTS = (
    "CliTestPlanner",
    "IncrementalTestImpactResolver",
    "ProjectTestShardRunner",
    "SingleTestTargetResolver",
    "TestLineFormatter",
    "WorkspacePaths",
)
_LOADED_EXPORT_MODS = {
    _name: importlib.import_module(f"mxy.tasks.{_name}")
    for _name in _REQUIRED_EXPORTS
}
for _export_name, _export_mod in _LOADED_EXPORT_MODS.items():
    if not isinstance(getattr(tasks, _export_name, None), type):
        setattr(tasks, _export_name, getattr(_export_mod, _export_name))

ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def _max_parallel_workers(task_count: int) -> int:
    """Return bounded 5-to-10 worker pool size capped by task_count."""
    return tasks.ProjectTestShardRunner.compute_worker_budget(task_count)


def run_python_suite(
    proj: str,
    proj_root: Path,
    projects_root: Path,
    quiet: bool,
    log_parts: List[str],
    base_env: Optional[Dict[str, str]] = None,
    verbose: Optional[bool] = None,
    only_test_files: Optional[Sequence[Union[str, Path]]] = None,
    keyword: Optional[str] = None,
    sort_classes: bool = False,
) -> bool:
    """Run project Python suite in Concise AI Mode (or Verbose Mode with -v)."""
    return tasks.ProjectTestShardRunner.run_python_suite(
        proj,
        proj_root,
        projects_root,
        quiet,
        log_parts,
        emit_live=True,
        base_env=base_env,
        only_test_files=only_test_files,
        verbose=verbose,
        keyword=keyword,
        sort_classes=sort_classes,
    )


def run_js_suite(
    proj: str,
    proj_root: Path,
    log_parts: List[str],
    base_env: Optional[Dict[str, str]] = None,
    verbose: Optional[bool] = None,
    only_test_files: Optional[Sequence[Union[str, Path]]] = None,
    keyword: Optional[str] = None,
    sort_classes: bool = False,
) -> bool:
    """Run project Node.js suite in Concise AI Mode (or Verbose Mode with -v)."""
    return tasks.ProjectTestShardRunner.run_js_suite(
        proj,
        proj_root,
        log_parts,
        emit_live=True,
        base_env=base_env,
        only_test_files=only_test_files,
        verbose=verbose,
        keyword=keyword,
        sort_classes=sort_classes,
    )


def persist_test_run_artifacts(
    paths: Any,
    overall_ok: bool,
    ran_projects: List[str],
    failed_projects: List[str],
    duration_sec: float,
    log_parts: List[str],
) -> None:
    """Atomically write ANSI-stripped last_test_output.txt and JSON metadata."""
    try:
        paths.todo_engine_data_dir.mkdir(parents=True, exist_ok=True)
        clean_log = ANSI_ESCAPE_RE.sub("", "".join(log_parts)).rstrip() + "\n"
        if not overall_ok:
            compacted = tasks.TestLineFormatter.compact_failure_log(clean_log)
            if compacted:
                clean_log = compacted
        out_txt = paths.last_test_output_path
        tmp_txt = Path(str(out_txt) + ".tmp")
        tmp_txt.write_text(clean_log, encoding="utf-8")
        tmp_txt.replace(out_txt)

        passed_projects = [p for p in ran_projects if p not in failed_projects]
        now_dt = datetime.datetime.now()
        status_tag = "PASS" if overall_ok else "FAIL"
        proj_list = (
            ", ".join(failed_projects if not overall_ok else ran_projects) or "none"
        )
        summary = (
            f"{status_tag}: {len(passed_projects)}/{len(ran_projects)} project(s) passed "
            f"in {duration_sec:.2f}s ({proj_list})"
        )
        meta = {
            "timestamp": now_dt.isoformat(timespec="seconds"),
            "mtime": round(out_txt.stat().st_mtime, 3),
            "ok": overall_ok,
            "exit_code": 0 if overall_ok else 1,
            "duration_sec": round(duration_sec, 3),
            "projects": ran_projects,
            "passed_projects": passed_projects,
            "failed_projects": failed_projects,
            "log_rel_path": paths.format_rel(out_txt),
            "log_bytes": out_txt.stat().st_size,
            "summary": summary,
        }
        out_json = paths.last_test_run_path
        tmp_json = Path(str(out_json) + ".tmp")
        tmp_json.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
        tmp_json.replace(out_json)
    except OSError:
        pass


def buildArgumentParser() -> argparse.ArgumentParser:
    """Build CLI argument parser for project, file, TestClass, -k, --affected, and --slowest."""
    ap = argparse.ArgumentParser(
        description=(
            "Execute Python (unittest) and JavaScript (node --test) suites "
            "across wmc projects in 5-to-10-worker parallel Concise AI Mode."
        )
    )
    ap.add_argument(
        "projects",
        nargs="*",
        default=None,
        help="Project names, Test*.py/Test*.js paths, ::ClassName, or bare TestClass targets (default: todo)",
    )
    ap.add_argument(
        "--all",
        action="store_true",
        help="Dynamically run tests across all formal sibling projects",
    )
    ap.add_argument(
        "-k",
        "--keyword",
        default=None,
        metavar="REGEX",
        help="Only run Python unittest methods or Node tests matching REGEX",
    )
    ap.add_argument(
        "--affected",
        nargs="+",
        action="append",
        default=None,
        metavar="REL_PATH",
        help="Run only tests impacted by workspace-relative changed file path(s)",
    )
    ap.add_argument(
        "--slowest",
        type=int,
        default=None,
        metavar="N",
        help="Print top N slowest test classes and methods before the summary banner",
    )
    ap.add_argument("--projects-root", default=None, help="Override PROJECTS_ROOT path")
    ap.add_argument("-q", "--quiet", action="store_true", help="Minimal test output")
    ap.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Verbose mode: print per-class headers, per-method timings, and captured stdio via WMC_TEST_VERBOSE=1",
    )
    ap.add_argument(
        "--sort-classes",
        action="store_true",
        help="Buffer worker stdout and flush classes in deterministic alphabetical order",
    )
    ap.add_argument(
        "--no-banner",
        action="store_true",
        help="Suppress trailing 80-col PASS/FAIL summary banner (used by parent harness)",
    )
    ap.add_argument(
        "--no-log",
        action="store_true",
        help="Do not overwrite tasks/data/last_test_output.txt and last_test_run.json",
    )
    ap.add_argument(
        "--no-env-sync",
        action="store_true",
        help="Skip stamp-gated .venv uv/pip requirements sync before running tests",
    )
    return ap


def executeProjectSpecs(
    project_specs: Sequence[Dict[str, Any]],
    projects_root: Path,
    quiet: bool,
    verbose: bool,
    keyword_str: Optional[str],
    log_parts: List[str],
    sort_classes: bool = False,
    timing_collector: Optional[Dict[str, Any]] = None,
) -> Tuple[bool, List[str], List[str]]:
    """Execute resolved full-project or single-test specs sequentially."""
    overall_ok = True
    ran_projects: List[str] = [str(s["project"]) for s in project_specs]
    failed_projects: List[str] = []
    is_verb = True if verbose else None
    suite_env = tasks.ProjectTestShardRunner.configure_suite_env(
        os.environ, project_count=1
    )
    if verbose:
        suite_env[tasks.TestLineFormatter.ENV_TEST_VERBOSE] = "1"
    if keyword_str:
        suite_env[tasks.ProjectTestShardRunner.ENV_TEST_KEYWORD] = keyword_str

    emit_empty = len(project_specs) == 1
    for spec in project_specs:
        proj = str(spec["project"])
        proj_root = Path(spec["project_root"]).resolve()
        only_files = (
            None
            if spec["full_project"]
            else [*(spec["only_py_targets"] or []), *(spec["only_js_targets"] or [])]
        )
        res = tasks.ProjectTestShardRunner.run_project_suite(
            proj,
            proj_root,
            projects_root,
            quiet=quiet,
            log_parts=log_parts,
            emit_live=True,
            base_env=suite_env,
            only_test_files=only_files,
            emit_empty_summary=emit_empty,
            verbose=is_verb,
            keyword=keyword_str,
            sort_classes=sort_classes,
        )
        if timing_collector is not None:
            cls_map = timing_collector.setdefault("class_timings", {})
            for cls_nm, us_val in (res.get("class_timings") or {}).items():
                cls_map[str(cls_nm)] = max(int(cls_map.get(str(cls_nm), 0)), int(us_val))
            timing_collector.setdefault("timings", []).extend(res.get("timings") or [])
        if not res["ok"]:
            overall_ok = False
            failed_projects.append(proj)
    return overall_ok, ran_projects, failed_projects


def ensureWorkspaceEnvSynced(
    projects_root: Path, skip_sync: bool = False
) -> Optional[str]:
    """Re-sync .venv when requirements.stamp mismatches outside Seatbelt."""
    if skip_sync or os.environ.get("WMC_SEATBELT_ACTIVE") == "1":
        return None
    try:
        from mxy.core import workspace as core_workspace
    except ImportError:
        return None
    eng = core_workspace.VenvSyncEngine(projects_root=projects_root)
    res = eng.ensureSynced(create_if_missing=False)
    if not res.get("ok"):
        return str(res.get("error") or "Pre-test .venv requirements sync failed.")
    return None

def main(argv: Optional[Sequence[str]] = None) -> None:
    """Parse CLI flags, resolve targets, run test suites, and save logs."""
    args = buildArgumentParser().parse_args(list(argv) if argv is not None else None)
    try:
        compiled_kw = tasks.SingleTestTargetResolver.validateKeywordRegex(args.keyword)
        slowest_limit = tasks.CliTestPlanner.validateSlowestLimit(args.slowest)
    except ValueError as exc:
        sys.stderr.write(f"[ERROR] {exc}\n")
        sys.exit(2)
    keyword_str = compiled_kw.pattern if compiled_kw is not None else None

    projects_root = (
        Path(args.projects_root).expanduser().resolve()
        if args.projects_root
        else PROJECTS_ROOT_DEFAULT.resolve()
    )
    sync_err = ensureWorkspaceEnvSynced(
        projects_root, skip_sync=bool(args.no_env_sync)
    )
    if sync_err:
        sys.stderr.write(f"[ERROR] {sync_err}\n")
        sys.exit(1)
    paths = tasks.WorkspacePaths(projects_root=projects_root)
    explicit_projects = list(args.projects) if args.projects else []
    affected_notices: List[str] = []
    if args.affected:
        planned = tasks.CliTestPlanner.planAffectedSpecs(
            projects_root,
            args.affected,
            explicit_projects=explicit_projects,
            all_projects=bool(args.all),
        )
        project_specs = list(planned["project_specs"])
        affected_notices = list(planned["notices"])
    else:
        resolver = tasks.SingleTestTargetResolver(projects_root)
        raw_targets = explicit_projects if explicit_projects else ["tasks"]
        resolved = resolver.resolveTargets(raw_targets, all_projects=bool(args.all))
        if resolved["unmatched"]:
            sys.stderr.write(
                f"[ERROR] Unmatched test target(s): {', '.join(resolved['unmatched'])}\n"
            )
            sys.exit(1)
        project_specs = list(resolved["project_specs"])

    t0 = time.monotonic()
    log_parts: List[str] = []
    if not project_specs:
        warn_none = "[WARN] No matching project directories found.\n"
        sys.stderr.write(warn_none)
        log_parts.append(warn_none)
        sys.exit(0)

    for notice in affected_notices:
        sys.stdout.write(notice)
        sys.stdout.flush()
        log_parts.append(notice)

    timing_collector: Dict[str, Any] = {"class_timings": {}, "timings": []}
    overall_ok, ran_projects, failed_projects = executeProjectSpecs(
        project_specs,
        projects_root,
        args.quiet,
        args.verbose,
        keyword_str,
        log_parts,
        sort_classes=bool(args.sort_classes),
        timing_collector=timing_collector,
    )
    elapsed = time.monotonic() - t0
    if slowest_limit is not None and ran_projects:
        slow_report = tasks.CliTestPlanner.formatSlowestReport(
            slowest_limit,
            timing_collector["class_timings"],
            timing_collector["timings"],
        )
        if slow_report:
            sys.stdout.write(slow_report)
            sys.stdout.flush()
            log_parts.append(slow_report)
    if ran_projects and not args.no_banner:
        passed_projs = [p for p in ran_projects if p not in failed_projects]
        proj_lbl = (
            ", ".join(failed_projects if not overall_ok else ran_projects) or "none"
        )
        detail = (
            f"{len(passed_projs)}/{len(ran_projects)} project(s) passed "
            f"in {elapsed:.2f}s ({proj_lbl})"
        )
        banner = tasks.TestLineFormatter.format_summary_banner(overall_ok, detail)
        sys.stdout.write(banner)
        sys.stdout.flush()
        log_parts.append(banner)

    if not args.no_log and ran_projects:
        persist_test_run_artifacts(
            paths, overall_ok, ran_projects, failed_projects, elapsed, log_parts
        )
    sys.exit(0 if overall_ok else 1)


if __name__ == "__main__":
    main()
