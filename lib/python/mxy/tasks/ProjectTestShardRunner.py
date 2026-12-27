"""Multi-core intra-project LPT/class-sharded Python unittest and Node --test runner."""

import argparse
import ast
import importlib
import json
import os
import pkgutil
import re
import shutil
import sys
import time
import traceback
import unittest
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Union


def _split_large_py_file(file_path: Path, size_bytes: int) -> List[Tuple[str, int]]:
    try:
        tree = ast.parse(file_path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, SyntaxError):
        return []
    classes: List[Tuple[str, int]] = []
    for node in tree.body:
        if not isinstance(node, ast.ClassDef) or node.name.startswith("_") or not node.bases:
            continue
        has_tests = any(
            isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef)) and s.name.startswith("test")
            for s in node.body
        )
        if has_tests or node.name.startswith("Test"):
            span = max(1, int(node.end_lineno or node.lineno) - int(node.lineno) + 1)
            classes.append((node.name, span))
    if len(classes) < 2:
        return []
    tot = sum(sp for _, sp in classes)
    return [(f"{file_path}::{nm}", max(1, int(round(size_bytes * sp / tot)))) for nm, sp in classes]


def _resolve_only_targets(
    proj: str, proj_root: Path, projects_root: Path,
    only_test_files: Optional[Sequence[Union[str, Path]]], env: Mapping[str, str],
    env_key: str,
) -> Optional[List[Tuple[Path, Optional[str]]]]:
    raw_items: Optional[Sequence[Union[str, Path]]] = only_test_files
    if raw_items is None:
        spec = str(env.get(env_key) or "").strip()
        if not spec:
            return None
        try:
            parsed = json.loads(spec) if spec.startswith("{") else json.loads(Path(spec).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(parsed, dict) or proj not in parsed or not isinstance(parsed[proj], list):
            return None
        raw_items = parsed[proj]

    tests_root = (proj_root / "tests").resolve()
    js_dir = (tests_root / "javascript" / "mxy" / proj).resolve()
    resolved: List[Tuple[Path, Optional[str]]] = []
    seen: set[str] = set()
    for entry in raw_items:
        raw_s = str(entry or "").strip()
        if not raw_s:
            continue
        f_str, cls_name = raw_s.split("::", 1) if "::" in raw_s else (raw_s, None)
        cand_p = Path(f_str)
        bases = [cand_p] if cand_p.is_absolute() else [projects_root / cand_p, proj_root / cand_p, js_dir / cand_p]
        hit = next((b.resolve() for b in bases if b.is_file()), None)
        if hit is None or not hit.is_relative_to(tests_root):
            continue
        key = f"{hit}::{cls_name}" if cls_name else str(hit)
        if key not in seen:
            seen.add(key)
            resolved.append((hit, cls_name))
    return resolved


def _load_module_into_suite(
    suite: unittest.TestSuite, test_top: Path, raw_target: Union[str, Path], keyword: Optional[str] = None,
) -> None:
    raw_s = str(raw_target)
    f_part, cls_name = raw_s.split("::", 1) if "::" in raw_s else (raw_s, None)
    rel_parts = Path(f_part).resolve().relative_to(test_top).with_suffix("").parts
    for depth in range(1, len(rel_parts)):
        pkg_name = ".".join(rel_parts[:depth])
        try:
            pkg = importlib.import_module(pkg_name)
            cand_dir = str((test_top / Path(*rel_parts[:depth])).resolve())
            if hasattr(pkg, "__path__"):
                pkg.__path__ = pkgutil.extend_path(pkg.__path__, pkg_name)
                if cand_dir not in pkg.__path__:
                    pkg.__path__.append(cand_dir)
        except Exception:
            break
    try:
        mod = importlib.import_module(".".join(rel_parts))
        loader = unittest.TestLoader()
        if keyword:
            _ensure_engine_todo_lib()
            res_cls = importlib.import_module("mxy.tasks.SingleTestTargetResolver").SingleTestTargetResolver
            pat = res_cls.validateKeywordRegex(keyword)
            orig_get = loader.getTestCaseNames
            loader.getTestCaseNames = lambda tc: res_cls.filterTestCaseNames(orig_get(tc), pat, tc.__name__)  # type: ignore[method-assign]
        suite.addTests(loader.loadTestsFromTestCase(getattr(mod, cls_name)) if cls_name else loader.loadTestsFromModule(mod))
    except Exception:
        tb = traceback.format_exc()

        class _ImportFailure(unittest.TestCase):
            def runTest(self) -> None:
                self.fail(f"Failed to import {raw_s}:\n{tb}")

        suite.addTest(_ImportFailure())

_ENGINE_TODO_ROOT = Path(__file__).resolve().parents[4]
_ENGINE_TODO_LIB = _ENGINE_TODO_ROOT / "lib" / "python"
_NODE_REPORTER_PATH = _ENGINE_TODO_ROOT / "bin" / "mxy_node_test_reporter.mjs"
_SHARD_META_PREFIX = "__WMC_SHARD_META__:"
_FALLBACK_ROW_RE = re.compile(r"^.+ \.\.\. \d+ \u00b5s (?:\.|s|x|u|FAIL|ERROR)\s*$")


def _ensure_engine_todo_lib() -> None:
    if _ENGINE_TODO_LIB.is_dir() and str(_ENGINE_TODO_LIB) not in sys.path:
        sys.path.append(str(_ENGINE_TODO_LIB))
    import mxy
    import mxy.tasks

    mxy.__path__ = pkgutil.extend_path(mxy.__path__, mxy.__name__)
    eng_wmc = str((_ENGINE_TODO_LIB / "mxy").resolve())
    if _ENGINE_TODO_LIB.is_dir() and eng_wmc not in mxy.__path__:
        mxy.__path__.append(eng_wmc)
    mxy.tasks.__path__ = pkgutil.extend_path(mxy.tasks.__path__, mxy.tasks.__name__)
    eng_todo = str((_ENGINE_TODO_LIB / "mxy" / "tasks").resolve())
    if _ENGINE_TODO_LIB.is_dir() and eng_todo not in mxy.tasks.__path__:
        mxy.tasks.__path__.append(eng_todo)


def _load_class_scheduler() -> Any:
    _ensure_engine_todo_lib()
    return importlib.import_module("mxy.tasks.TestClassScheduler").TestClassScheduler


def _collect_and_save_class_timings(
    projects_root: Path, metas: Sequence[Mapping[str, Any]]
) -> Dict[str, int]:
    merged: Dict[str, int] = {}
    for meta in metas:
        raw_ct = meta.get("class_timings") if isinstance(meta, Mapping) else None
        if not isinstance(raw_ct, Mapping):
            continue
        for cls_name, us_val in raw_ct.items():
            if isinstance(us_val, (int, float)) and int(us_val) > 0:
                merged[str(cls_name)] = max(merged.get(str(cls_name), 0), int(us_val))
    if merged:
        _load_class_scheduler().saveTimings(projects_root, merged)
    return merged


def _format_suite_header(lang: str, proj: str, targets: Sequence[Any], workers: int) -> str:
    _ensure_engine_todo_lib()
    from mxy.tasks.TestLineFormatter import TestLineFormatter

    if len(targets) == 1:
        stem = Path(str(targets[0]).split("::", 1)[0]).stem
        detail = TestLineFormatter.middle_elide(stem, 36)
    else:
        detail = f"{len(targets)} targets, {max(1, int(workers))} workers"
    line = f"=== {lang} tests: mxy.{proj} ({detail}) ==="
    if len(line) > 80:
        line = TestLineFormatter.middle_elide(line, 80)
    return line + "\n"


def _apply_verbose_env(
    env: Dict[str, str], verbose: Optional[bool], keyword: Optional[str] = None,
) -> Dict[str, str]:
    if verbose is not None:
        env["WMC_TEST_VERBOSE"] = "1" if verbose else "0"
    if keyword is not None:
        env[ProjectTestShardRunner.ENV_TEST_KEYWORD] = str(keyword).strip()
    if not str(env.get(ProjectTestShardRunner.ENV_TEST_KEYWORD) or "").strip():
        env.pop(ProjectTestShardRunner.ENV_TEST_KEYWORD, None)
        return env
    _ensure_engine_todo_lib()
    importlib.import_module("mxy.tasks.SingleTestTargetResolver").SingleTestTargetResolver.validateKeywordRegex(env[ProjectTestShardRunner.ENV_TEST_KEYWORD])
    return env



def _multiplex_popen_specs(
    specs: Sequence[Tuple[List[str], Path, Optional[Dict[str, str]]]],
    log_parts: Optional[List[str]], emit_live: bool, meta_prefix: Optional[str],
    live_stream: Optional[Any] = None, sort_classes: bool = False,
    section_groups: Optional[Sequence[Tuple[str, int]]] = None,
) -> Tuple[List[int], List[Dict[str, Any]]]:
    _ensure_engine_todo_lib()
    mux_cls = importlib.import_module("mxy.tasks.TestOutputStreamMux").TestOutputStreamMux
    return mux_cls.multiplexSpecs(
        specs, log_parts=log_parts, emit_live=emit_live, meta_prefix=meta_prefix,
        live_stream=live_stream, sort_classes=sort_classes, section_groups=section_groups,
    )


def _build_python_specs(
    proj: str, proj_root: Path, projects_root: Path, max_shards: Optional[int],
    min_shard_files: int, base_env: Optional[Mapping[str, str]],
    only_test_files: Optional[Sequence[Union[str, Path]]], meta_prefix: Optional[str],
    verbose: Optional[bool] = None, keyword: Optional[str] = None,
) -> Tuple[List[Tuple[List[str], Path, Dict[str, str]]], str]:
    _ensure_engine_todo_lib()
    from mxy.tasks.TestLineFormatter import TestLineFormatter

    env = ProjectTestShardRunner.build_pythonpath_env(proj, proj_root, projects_root, base_env=base_env)
    env["PYTHONUNBUFFERED"] = "1"
    _apply_verbose_env(env, verbose, keyword)
    filt = _resolve_only_targets(proj, proj_root, projects_root, only_test_files, env, ProjectTestShardRunner.ENV_ONLY_TESTS_JSON)
    targets: List[Union[Path, str]] = (
        [(f"{p}::{cn}" if cn else p) for p, cn in filt if p.suffix == ".py"]
        if filt is not None else list(ProjectTestShardRunner.discover_python_test_files(proj, proj_root))
    )
    if not targets:
        return [], ""
    shards = ProjectTestShardRunner.partition_python_shards(
        targets, max_shards=max_shards, min_shard_files=min_shard_files,
        environ=env, projects_root=projects_root,
    )
    test_top, self_script = (proj_root / "tests" / "python").resolve(), str(Path(__file__).resolve())
    kw = str(env.get(ProjectTestShardRunner.ENV_TEST_KEYWORD) or "").strip()
    flags = (["-v"] if TestLineFormatter.is_verbose_enabled(env) else []) + (
        ["--meta-prefix", meta_prefix] if meta_prefix else []
    ) + ([f"--keyword={kw}"] if kw else [])
    specs = [([sys.executable, "-u", self_script, "--py-shard-worker", "--test-top", str(test_top), *flags, *[str(x) for x in shard]], proj_root, env) for shard in shards]
    return specs, _format_suite_header("Python", proj, targets, len(shards))


def _has_unvendored_mv3_imports(proj: str, proj_root: Path, js_test_dir: Path) -> bool:
    if proj == "core" or (proj_root / "lib" / "javascript" / "mxy" / "core").is_dir():
        return False
    scan_dirs = [js_test_dir, (proj_root / "lib" / "javascript" / "mxy" / proj).resolve()]
    for s_dir in scan_dirs:
        if not s_dir.is_dir():
            continue
        for js_file in s_dir.rglob("*.js"):
            txt = js_file.read_text(encoding="utf-8", errors="replace")
            if "/mxy/core/" in txt or "../core/" in txt:
                return True
    return False

def _build_js_specs(
    proj: str, proj_root: Path, max_concurrency: Optional[int],
    base_env: Optional[Mapping[str, str]], only_test_files: Optional[Sequence[Union[str, Path]]],
    meta_prefix: Optional[str], verbose: Optional[bool] = None, keyword: Optional[str] = None,
    min_shard_work_us: Optional[int] = None,
) -> Tuple[List[Tuple[List[str], Path, Dict[str, str]]], str, Optional[str]]:
    env = _apply_verbose_env(dict(base_env if base_env is not None else os.environ), verbose, keyword)
    js_test_dir = (proj_root / "tests" / "javascript" / "mxy" / proj).resolve()
    if not js_test_dir.is_dir() or _has_unvendored_mv3_imports(proj, proj_root.resolve(), js_test_dir):
        return [], "", None
    projects_root = proj_root.resolve().parent
    filt = _resolve_only_targets(proj, proj_root.resolve(), projects_root, only_test_files, env, ProjectTestShardRunner.ENV_ONLY_TESTS_JSON)
    test_files = (
        sorted({p.relative_to(js_test_dir).as_posix() for p, _ in filt if p.suffix.lower() in (".js", ".mjs", ".cjs") and p.is_relative_to(js_test_dir)})
        if filt is not None else sorted(p.relative_to(js_test_dir).as_posix() for p in js_test_dir.rglob("Test*.js"))
    )
    if not test_files:
        return [], "", None
    node_bin = shutil.which("node", path=env.get("PATH"))
    if not node_bin:
        return [], "", f"[WARN] node not found on PATH; skipping JS tests for {proj}.\n"
    if meta_prefix:
        env["WMC_META_PREFIX"] = meta_prefix
    sched = _load_class_scheduler()
    timings = sched.loadTimings(projects_root)
    eff_min = min_shard_work_us if min_shard_work_us is not None else (sched.MIN_SHARD_WORK_US if timings else 0)
    shards = sched.scheduleJsShards(
        test_files, js_test_dir=js_test_dir, proj=proj, projects_root=projects_root,
        timings_us=timings, max_workers=max_concurrency, environ=env, min_shard_work_us=eff_min,
    )
    total_budget = ProjectTestShardRunner.compute_worker_budget(
        len(test_files), max_workers=max_concurrency, environ=env
    )
    per_shard_cap = max(1, total_budget // max(1, len(shards)))
    kw = str(env.get(ProjectTestShardRunner.ENV_TEST_KEYWORD) or "").strip()
    kw_args = [f"--test-name-pattern={kw}"] if kw else []
    rep_args = (
        [f"--test-reporter={_NODE_REPORTER_PATH.resolve().as_uri()}", "--test-reporter-destination=stdout"]
        if _NODE_REPORTER_PATH.is_file() else []
    )
    specs = [
        ([node_bin, "--test", f"--test-concurrency={max(1, min(len(shard), per_shard_cap))}", *kw_args, *rep_args, *shard], js_test_dir, env)
        for shard in shards
    ]
    return specs, _format_suite_header("JavaScript", proj, test_files, len(specs)), None


def _build_js_spec(
    proj: str, proj_root: Path, max_concurrency: Optional[int],
    base_env: Optional[Mapping[str, str]], only_test_files: Optional[Sequence[Union[str, Path]]],
    meta_prefix: Optional[str], verbose: Optional[bool] = None, keyword: Optional[str] = None,
) -> Tuple[Optional[Tuple[List[str], Path, Dict[str, str]]], str, Optional[str]]:
    specs, header, warn = _build_js_specs(
        proj, proj_root, max_concurrency, base_env, only_test_files, meta_prefix, verbose=verbose, keyword=keyword
    )
    return (specs[0] if specs else None), header, warn


class ProjectTestShardRunner:
    """Partitions Python suites via LPT byte/class sharding, filters targets, & bounds Node concurrency."""

    DEFAULT_PY_SHARD_MIN_FILES = 2
    DEFAULT_MAX_WORKERS = 10
    LARGE_SUITE_THRESHOLD = 16
    LARGE_SUITE_MAX_WORKERS = 6
    LARGE_PY_TEST_FILE_BYTES = 45 * 1024
    ENV_TEST_WORKERS = "WMC_TEST_WORKERS"
    ENV_SUITE_AUTO_WORKERS = "WMC_SUITE_AUTO_WORKERS"
    ENV_ONLY_TESTS_JSON = "WMC_ONLY_TESTS_JSON"

    ENV_TEST_KEYWORD = "WMC_TEST_KEYWORD"

    @classmethod
    def compute_worker_budget(
        cls, task_count: int, max_workers: Optional[int] = None, environ: Optional[Mapping[str, str]] = None,
    ) -> int:
        """Compute 5-to-10 worker count via TestClassScheduler honoring explicit overrides."""
        return _load_class_scheduler().computeWorkerBudget(
            task_count, max_workers=max_workers, environ=environ
        )

    @classmethod
    def configure_suite_env(cls, base_env: Mapping[str, str], project_count: int = 1) -> Dict[str, str]:
        """Copy base_env and assign bounded 5-to-10 WMC_TEST_WORKERS budget when unset."""
        env = dict(base_env)
        if not str(env.get(cls.ENV_TEST_WORKERS) or "").strip():
            sched = _load_class_scheduler()
            cpu_cap = max(
                sched.MIN_PARALLEL_WORKERS,
                min(sched.MAX_PARALLEL_WORKERS, max(1, os.cpu_count() or 8)),
            )
            eff_projs = max(1, int(project_count))
            per_proj = max(sched.MIN_PARALLEL_WORKERS, cpu_cap // eff_projs) if eff_projs == 1 else max(2, cpu_cap // eff_projs)
            env[cls.ENV_TEST_WORKERS] = str(min(sched.MAX_PARALLEL_WORKERS, per_proj))
            env[cls.ENV_SUITE_AUTO_WORKERS] = "1"
        return env

    @classmethod
    def discover_python_test_files(cls, proj: str, proj_root: Path) -> List[Path]:
        """Return deterministically sorted Test*.py paths under <proj>/tests/python/mxy/<proj>."""
        test_start = (proj_root / "tests" / "python" / "mxy" / proj).resolve()
        if not test_start.is_dir():
            return []
        return sorted(
            (p.resolve() for p in test_start.rglob("Test*.py") if p.is_file()),
            key=lambda p: p.relative_to(test_start).as_posix(),
        )

    @classmethod
    def expand_python_test_targets(
        cls, test_files: Sequence[Union[Path, str]], split_threshold_bytes: int = LARGE_PY_TEST_FILE_BYTES,
    ) -> List[Tuple[Union[Path, str], int]]:
        """Expand Test*.py files into atomic TestFile.py::ClassName targets with weights."""
        _ = split_threshold_bytes
        sched = _load_class_scheduler()
        weighted: List[Tuple[Union[Path, str], int]] = []
        for item in test_files:
            raw_s = str(item)
            if "::" in raw_s:
                f_part = Path(raw_s.split("::", 1)[0])
                weighted.append((raw_s, max(1, f_part.stat().st_size // 2) if f_part.is_file() else 1))
                continue
            p_obj = item if isinstance(item, Path) else Path(raw_s)
            if not p_obj.is_file():
                weighted.append((item, 1))
                continue
            discovered = sched.discoverPythonClasses([p_obj])
            weighted.extend(discovered if discovered else [(item, max(1, p_obj.stat().st_size))])
        return weighted

    @classmethod
    def partition_python_shards(
        cls, test_files: Sequence[Union[Path, str]], max_shards: Optional[int] = None,
        min_shard_files: int = DEFAULT_PY_SHARD_MIN_FILES, environ: Optional[Mapping[str, str]] = None,
        split_threshold_bytes: int = LARGE_PY_TEST_FILE_BYTES,
        projects_root: Optional[Path] = None, timings_us: Optional[Mapping[str, int]] = None,
        min_shard_work_us: Optional[int] = None,
    ) -> List[List[Union[Path, str]]]:
        """Pack atomic Python TestClass targets into warm LPT duration-balanced shards."""
        _ = split_threshold_bytes
        ordered = list(test_files)
        if not ordered:
            return []
        sched = _load_class_scheduler()
        orig_by_str: Dict[str, Union[Path, str]] = {str(t): t for t in ordered}
        cache = dict(timings_us) if timings_us is not None else (
            sched.loadTimings(projects_root) if projects_root is not None else {}
        )
        eff_min = min_shard_work_us if min_shard_work_us is not None else (sched.MIN_SHARD_WORK_US if cache else 0)
        shards = sched.scheduleLptShards(
            ordered,
            projects_root=projects_root,
            timings_us=cache,
            max_workers=max_shards,
            environ=environ,
            expand_py_classes=True,
            min_shard_work_us=eff_min,
        )
        flat = [u for s in shards for u in s]
        has_splits = any("::" in u for u in flat)
        if len(flat) < max(2, int(min_shard_files)) and not (has_splits and len(flat) >= 2):
            return [[orig_by_str.get(u, u) for u in flat]]
        return [[orig_by_str.get(u, u) for u in s] for s in shards]

    @classmethod
    def build_pythonpath_env(
        cls, proj: str, proj_root: Path, projects_root: Path, base_env: Optional[Mapping[str, str]] = None,
    ) -> Dict[str, str]:
        """Build env with active project, tests/python, and sibling PYTHONPATH."""
        _ensure_engine_todo_lib()
        res_cls = importlib.import_module("mxy.tasks.SingleTestTargetResolver").SingleTestTargetResolver
        env = res_cls(projects_root).buildPythonpathEnv(proj, base_env=base_env)
        paths = [p for p in str(env.get("PYTHONPATH") or "").split(os.pathsep) if p.strip()]
        proj_lib, tests_py = (proj_root / "lib" / "python").resolve(), (proj_root / "tests" / "python").resolve()
        if proj_lib.is_dir() and str(proj_lib) not in paths:
            paths.insert(0, str(proj_lib))
        if tests_py.is_dir() and str(tests_py) not in paths:
            paths.insert(1 if (paths and paths[0] == str(proj_lib)) else 0, str(tests_py))
        if paths:
            env["PYTHONPATH"] = os.pathsep.join(paths)
        return env

    @classmethod
    def multiplex_commands(
        cls, specs: Sequence[Tuple[List[str], Path, Optional[Dict[str, str]]]],
        log_parts: Optional[List[str]] = None, emit_live: bool = True,
        meta_prefix: Optional[str] = None, live_stream: Optional[Any] = None,
        sort_classes: bool = False,
    ) -> Tuple[List[int], List[Dict[str, Any]]]:
        """Multiplex concurrent subprocess pipes with optional alphabetical class sorting."""
        return _multiplex_popen_specs(specs, log_parts, emit_live, meta_prefix, live_stream=live_stream, sort_classes=sort_classes)

    @staticmethod
    def stream_and_capture(
        cmd: List[str], cwd: Path, env: Optional[Dict[str, str]] = None, emit_live: bool = True,
    ) -> Tuple[int, str]:
        """Run cmd via newline-bounded pipe multiplexing and return (exit_code, output)."""
        chunks: List[str] = []
        rcs, _ = _multiplex_popen_specs([(cmd, cwd, env)], chunks, emit_live, None)
        return (rcs[0] if rcs else 1), "".join(chunks)

    @classmethod
    def run_python_suite(
        cls, proj: str, proj_root: Path, projects_root: Path, quiet: bool, log_parts: List[str],
        emit_live: bool = True, max_shards: Optional[int] = None,
        min_shard_files: int = DEFAULT_PY_SHARD_MIN_FILES, base_env: Optional[Mapping[str, str]] = None,
        only_test_files: Optional[Sequence[Union[str, Path]]] = None, verbose: Optional[bool] = None,
        keyword: Optional[str] = None, sort_classes: bool = False,
    ) -> bool:
        """Run project Python suite across atomic TestClass LPT shards."""
        specs, header = _build_python_specs(proj, proj_root, projects_root, max_shards, min_shard_files, base_env, only_test_files, _SHARD_META_PREFIX, verbose=verbose, keyword=keyword)
        if not specs:
            return True
        if emit_live:
            sys.stdout.write(header)
            sys.stdout.flush()
        log_parts.append(header)
        rcs, metas = cls.multiplex_commands(specs, log_parts=log_parts, emit_live=emit_live, meta_prefix=_SHARD_META_PREFIX, sort_classes=sort_classes)
        _collect_and_save_class_timings(projects_root, metas)
        return all(rc == 0 for rc in rcs) and all(int(m.get("failed") or 0) == 0 for m in metas)

    @classmethod
    def run_project_suite(
        cls, proj: str, proj_root: Path, projects_root: Path, quiet: bool, log_parts: List[str],
        emit_live: bool = True, base_env: Optional[Mapping[str, str]] = None,
        only_test_files: Optional[Sequence[Union[str, Path]]] = None, emit_empty_summary: bool = False,
        live_stream: Optional[Any] = None, verbose: Optional[bool] = None, keyword: Optional[str] = None,
        sort_classes: bool = False,
    ) -> Dict[str, Any]:
        """Run project Python and JS suites with warm LPT shards and timing cache."""
        _ensure_engine_todo_lib()
        from mxy.tasks.TestLineFormatter import TestLineFormatter

        out_stream = live_stream if live_stream is not None else sys.stdout
        t0_ns = time.perf_counter_ns()
        py_specs, py_hdr = _build_python_specs(proj, proj_root, projects_root, None, cls.DEFAULT_PY_SHARD_MIN_FILES, base_env, only_test_files, _SHARD_META_PREFIX, verbose=verbose, keyword=keyword)
        js_specs, js_hdr, js_warn = _build_js_specs(proj, proj_root, None, base_env, only_test_files, _SHARD_META_PREFIX, verbose=verbose, keyword=keyword)
        if js_warn:
            if emit_live:
                sys.stderr.write(js_warn)
            log_parts.append(js_warn)

        def _emit_out(txt: str) -> None:
            if emit_live:
                out_stream.write(txt)
                if hasattr(out_stream, "flush"):
                    out_stream.flush()
            log_parts.append(txt)

        all_specs = list(py_specs) + list(js_specs)
        if not all_specs and js_warn is None:
            if emit_empty_summary:
                _emit_out(TestLineFormatter.format_project_summary(proj, 0, 0.0, True))
            return {"ok": True, "ran": False, "tests": 0, "failed": 0, "duration_sec": 0.0, "timings": [], "class_timings": {}}

        if sort_classes:
            groups = ([(py_hdr, len(py_specs))] if py_specs else []) + ([(js_hdr, len(js_specs))] if js_specs else [])
            rcs, metas = _multiplex_popen_specs(
                all_specs, log_parts=log_parts, emit_live=emit_live, meta_prefix=_SHARD_META_PREFIX,
                live_stream=out_stream, sort_classes=True, section_groups=groups,
            )
        else:
            rcs, metas = [], []
            for hdr, grp_specs in ((py_hdr, py_specs), (js_hdr, js_specs)):
                if not grp_specs:
                    continue
                _emit_out(hdr)
                g_rcs, g_metas = _multiplex_popen_specs(
                    grp_specs, log_parts=log_parts, emit_live=emit_live,
                    meta_prefix=_SHARD_META_PREFIX, live_stream=out_stream, sort_classes=False,
                )
                rcs.extend(g_rcs)
                metas.extend(g_metas)
        class_timings = _collect_and_save_class_timings(projects_root, metas)
        total_tests = sum(int(m.get("tests") or 0) for m in metas)
        failed_tests = sum(int(m.get("failed") or 0) for m in metas)
        timings = [(str(p[0]), int(p[1])) for m in metas for p in (m.get("timings") or []) if isinstance(p, (list, tuple)) and len(p) == 2]
        elapsed_sec = max(0.0, (time.perf_counter_ns() - t0_ns) / 1_000_000_000.0)
        ok = (js_warn is None) and all(rc == 0 for rc in rcs) and failed_tests == 0
        _emit_out(TestLineFormatter.format_slowest_hotspots(timings) + TestLineFormatter.format_project_summary(proj, total_tests, elapsed_sec, ok))
        return {"ok": ok, "ran": True, "tests": total_tests, "failed": failed_tests, "duration_sec": elapsed_sec, "timings": timings, "class_timings": class_timings}

    @classmethod
    def run_js_suite(
        cls, proj: str, proj_root: Path, log_parts: List[str], emit_live: bool = True,
        max_concurrency: Optional[int] = None, base_env: Optional[Mapping[str, str]] = None,
        only_test_files: Optional[Sequence[Union[str, Path]]] = None, verbose: Optional[bool] = None,
        keyword: Optional[str] = None, sort_classes: bool = False,
    ) -> bool:
        """Run project Node.js test suite across parallel LPT shards with cached timings."""
        js_specs, header, warn_msg = _build_js_specs(proj, proj_root, max_concurrency, base_env, only_test_files, _SHARD_META_PREFIX, verbose=verbose, keyword=keyword)
        if warn_msg:
            if emit_live:
                sys.stderr.write(warn_msg)
            log_parts.append(warn_msg)
            return False
        if not js_specs:
            return True
        if emit_live:
            sys.stdout.write(header)
            sys.stdout.flush()
        log_parts.append(header)
        rcs, metas = cls.multiplex_commands(js_specs, log_parts=log_parts, emit_live=emit_live, meta_prefix=_SHARD_META_PREFIX, sort_classes=sort_classes)
        _collect_and_save_class_timings(proj_root.resolve().parent, metas)
        return all(rc == 0 for rc in rcs) and all(int(m.get("failed") or 0) == 0 for m in metas)

    @classmethod
    def run_py_shard_worker_cli(cls, argv: Optional[Sequence[str]] = None) -> int:
        """Execute a Python shard worker subprocess via StreamTestResult."""
        ap = argparse.ArgumentParser(add_help=False)
        ap.add_argument("--py-shard-worker", action="store_true")
        ap.add_argument("--test-top", required=True)
        ap.add_argument("--quiet", action="store_true")
        ap.add_argument("-v", "--verbose", action="store_true")
        ap.add_argument("-k", "--keyword", default="")
        ap.add_argument("--meta-prefix", default="")
        ap.add_argument("files", nargs="+")
        ns = ap.parse_args(list(argv) if argv is not None else sys.argv[1:])

        if ns.verbose:
            os.environ["WMC_TEST_VERBOSE"] = "1"
        kw = str(ns.keyword or os.environ.get(cls.ENV_TEST_KEYWORD) or "").strip() or None
        test_top = Path(ns.test_top).resolve()
        if str(test_top) not in sys.path:
            sys.path.insert(0, str(test_top))
        _ensure_engine_todo_lib()
        from mxy.tasks.StreamTestResult import StreamTestResult

        suite = unittest.TestSuite()
        for raw_f in ns.files:
            _load_module_into_suite(suite, test_top, raw_f, keyword=kw)
        res = StreamTestResult.run_suite(
            suite, stream=sys.stdout, buffer=True,
            meta_prefix=str(ns.meta_prefix or "").strip() or None,
            verbose=True if ns.verbose else None,
        )
        return 0 if res.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(ProjectTestShardRunner.run_py_shard_worker_cli())
