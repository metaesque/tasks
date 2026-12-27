"""Per-class LPT test scheduler, duration cache, and concise summary formatter."""

import ast
import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Union


class TestClassScheduler:
    """Schedules atomic TestClass units across 5-10 LPT workers with cached timings."""

    MIN_PARALLEL_WORKERS: int = 5
    MAX_PARALLEL_WORKERS: int = 10
    DEFAULT_TIMING_US: int = 50_000
    MIN_SHARD_WORK_US: int = 200_000
    MAX_ROW_COLS: int = 80
    CLASS_COL_WIDTH: int = 48
    COUNT_COL_WIDTH: int = 17
    DUR_COL_WIDTH: int = 7
    CACHE_REL_PARTS: Tuple[str, ...] = ("tasks", "data", ".test_runs", "class_timings.json")
    ENV_TEST_WORKERS: str = "WMC_TEST_WORKERS"
    ENV_SUITE_AUTO_WORKERS: str = "WMC_SUITE_AUTO_WORKERS"
    ENV_TEST_VERBOSE: str = "WMC_TEST_VERBOSE"
    _TRUTHY_VERBOSE = frozenset({"1", "true", "yes", "on"})
    _TEST_CLASS_PREFIX_RE = re.compile(r"^Test(?=[A-Z0-9_])")
    _WMC_PKG_PREFIX_RE = re.compile(
        r"^(?:tests\.(?:python|javascript)\.)?mxy\.[A-Za-z0-9_.-]+\."
    )
    CONCISE_ROW_RE = re.compile(
        r"^(?P<cls>[A-Za-z0-9_][A-Za-z0-9_.-]*)\s+\.\.\.\s+"
        r"(?P<passed>\d+)/(?P<total>\d+)\s*(?:pass|p)"
        r"(?:\s+(?P<failed>\d+)F)?(?:\s+(?P<skipped>\d+)s)?\s+"
        r"(?P<dur>\d+(?:\.\d+)?(?:us|ms|s))\s+(?P<status>[\.FsE])\s*$"
    )

    @classmethod
    def _middleElide(cls, text: str, max_chars: int) -> str:
        """Middle-elide text to at most max_chars characters using three dots."""
        raw = str(text or "")
        cap = max(8, int(max_chars))
        if len(raw) <= cap:
            return raw
        keep = cap - 3
        head = (keep + 1) // 2
        tail = keep // 2
        return f"{raw[:head]}...{raw[len(raw) - tail:]}"

    @classmethod
    def _normalizeClassLabel(cls, raw_name: str) -> str:
        """Strip package prefixes and leading Test prefix from class label."""
        clean = cls._WMC_PKG_PREFIX_RE.sub("", str(raw_name or "").strip()).lstrip("_")
        if not clean:
            return "TestSuite"
        return cls._TEST_CLASS_PREFIX_RE.sub("", clean) or clean

    @classmethod
    def _extractPyClasses(cls, file_path: Path) -> List[Tuple[str, int]]:
        """Parse top-level Python test classes and line spans from file_path."""
        try:
            tree = ast.parse(file_path.read_text(encoding="utf-8", errors="replace"))
        except (OSError, SyntaxError):
            return []
        found: List[Tuple[str, int]] = []
        for node in tree.body:
            if not isinstance(node, ast.ClassDef) or node.name.startswith("_") or not node.bases:
                continue
            has_tests = any(
                isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef))
                and st.name.startswith("test")
                for st in node.body
            )
            if has_tests or node.name.startswith("Test"):
                span = max(1, int(node.end_lineno or node.lineno) - int(node.lineno) + 1)
                found.append((node.name, span))
        return found

    @classmethod
    def isConciseMode(
        cls,
        verbose: Optional[bool] = None,
        environ: Optional[Mapping[str, str]] = None,
    ) -> bool:
        """Return True for default Concise AI Mode unless verbose mode is enabled."""
        if verbose is not None:
            return not bool(verbose)
        env = environ if environ is not None else os.environ
        raw = str(env.get(cls.ENV_TEST_VERBOSE) or "").strip().lower()
        return raw not in cls._TRUTHY_VERBOSE

    @classmethod
    def computeWorkerBudget(
        cls,
        task_count: int,
        max_workers: Optional[int] = None,
        environ: Optional[Mapping[str, str]] = None,
    ) -> int:
        """Compute 5-to-10 parallel worker count honoring explicit overrides."""
        env = environ if environ is not None else os.environ
        n_tasks = max(1, int(task_count))
        raw_env = str(env.get(cls.ENV_TEST_WORKERS) or "").strip()
        is_auto = str(env.get(cls.ENV_SUITE_AUTO_WORKERS) or "").strip() == "1"
        cpu_total = max(1, int(os.cpu_count() or 8))
        default_cap = max(
            cls.MIN_PARALLEL_WORKERS, min(cls.MAX_PARALLEL_WORKERS, cpu_total)
        )
        if max_workers is not None:
            cap = max(1, min(cls.MAX_PARALLEL_WORKERS, int(max_workers)))
        elif raw_env.isdigit() and int(raw_env) > 0 and not is_auto:
            cap = max(1, min(cls.MAX_PARALLEL_WORKERS, int(raw_env)))
        else:
            cap = default_cap
        return max(1, min(cap, n_tasks))

    @classmethod
    def discoverPythonClasses(
        cls, test_files: Sequence[Union[Path, str]]
    ) -> List[Tuple[str, int]]:
        """Expand Test*.py paths into atomic TestFile.py::ClassName units with weights."""
        units: List[Tuple[str, int]] = []
        seen: set[str] = set()
        for item in test_files:
            raw_s = str(item).strip()
            if not raw_s:
                continue
            if "::" in raw_s:
                f_part = Path(raw_s.split("::", 1)[0])
                sz = max(1, f_part.stat().st_size) if f_part.is_file() else cls.DEFAULT_TIMING_US
                if raw_s not in seen:
                    seen.add(raw_s)
                    units.append((raw_s, sz))
                continue
            p_obj = Path(raw_s)
            if not p_obj.is_file():
                if raw_s not in seen:
                    seen.add(raw_s)
                    units.append((raw_s, cls.DEFAULT_TIMING_US))
                continue
            sz = max(1, p_obj.stat().st_size)
            classes = cls._extractPyClasses(p_obj)
            if not classes:
                if raw_s not in seen:
                    seen.add(raw_s)
                    units.append((raw_s, sz))
                continue
            total_span = max(1, sum(sp for _, sp in classes))
            for cname, span in classes:
                key = f"{p_obj}::{cname}"
                if key not in seen:
                    seen.add(key)
                    units.append((key, max(1, int(round(sz * span / total_span)))))
        return units

    @classmethod
    def cacheKeyForTarget(
        cls, target: Union[Path, str], projects_root: Optional[Path] = None
    ) -> str:
        """Normalize a test target path or ClassName into a stable cache key."""
        raw = str(target or "").strip()
        if not raw:
            return ""
        f_part, cls_part = raw.split("::", 1) if "::" in raw else (raw, "")
        p_obj = Path(f_part)
        if projects_root is not None:
            try:
                rel = p_obj.resolve().relative_to(Path(projects_root).resolve()).as_posix()
                return f"{rel}::{cls_part}" if cls_part else rel
            except (OSError, ValueError):
                pass
        return f"{p_obj.as_posix()}::{cls_part}" if cls_part else p_obj.as_posix()

    @classmethod
    def loadTimings(
        cls, projects_root: Path, cache_path: Optional[Path] = None
    ) -> Dict[str, int]:
        """Load cached per-class duration_us map from gitignored class_timings.json."""
        target = (
            Path(cache_path)
            if cache_path is not None
            else Path(projects_root).resolve().joinpath(*cls.CACHE_REL_PARTS)
        )
        if not target.is_file():
            return {}
        try:
            raw = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(raw, dict):
            return {}
        entries = raw.get("classes") if isinstance(raw.get("classes"), dict) else raw
        return {
            str(k): max(1, int(v))
            for k, v in entries.items()
            if isinstance(v, (int, float)) and int(v) > 0
        }

    @classmethod
    def saveTimings(
        cls,
        projects_root: Path,
        updates: Mapping[str, int],
        cache_path: Optional[Path] = None,
    ) -> bool:
        """Merge and atomically persist class durations, failing safely in Seatbelt."""
        clean_updates = {
            str(k): max(1, int(v))
            for k, v in (updates or {}).items()
            if str(k).strip() and isinstance(v, (int, float)) and int(v) > 0
        }
        if not clean_updates:
            return False
        target = (
            Path(cache_path)
            if cache_path is not None
            else Path(projects_root).resolve().joinpath(*cls.CACHE_REL_PARTS)
        )
        merged = cls.loadTimings(projects_root, cache_path=target)
        for key, new_us in clean_updates.items():
            prev_us = merged.get(key)
            merged[key] = int(round((prev_us * 0.4) + (new_us * 0.6))) if prev_us else new_us
        payload = {"schema_version": 1, "classes": dict(sorted(merged.items()))}
        tmp_path = target.with_name(f".{target.name}.{os.getpid()}.tmp")
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
            tmp_path.replace(target)
            return True
        except OSError:
            try:
                if tmp_path.exists():
                    tmp_path.unlink()
            except OSError:
                pass
            return False

    @classmethod
    def _groupFastSiblings(
        cls,
        weighted: Sequence[Tuple[str, int, int]],
        min_work_us: int,
        enable_colocate: bool = True,
    ) -> List[Tuple[List[str], int, int]]:
        """Co-locate fast sibling TestClasses from the same file into warm groups."""
        if not enable_colocate or min_work_us <= 0:
            return [([u], w, idx) for u, w, idx in weighted]
        groups: List[Tuple[List[str], int, int]] = []
        fast_by_file: Dict[str, List[Tuple[str, int, int]]] = {}
        for unit, weight, idx in weighted:
            if "::" in unit and weight < min_work_us:
                f_part = unit.split("::", 1)[0]
                fast_by_file.setdefault(f_part, []).append((unit, weight, idx))
            else:
                groups.append(([unit], weight, idx))
        for items in fast_by_file.values():
            cur_units: List[str] = []
            cur_weight = 0
            cur_idx = items[0][2]
            for unit, weight, idx in items:
                if cur_units and cur_weight + weight > min_work_us:
                    groups.append((cur_units, cur_weight, cur_idx))
                    cur_units, cur_weight, cur_idx = [unit], weight, idx
                else:
                    cur_units.append(unit)
                    cur_weight += weight
            if cur_units:
                groups.append((cur_units, cur_weight, cur_idx))
        return groups

    @classmethod
    def _computeWorkAwareShards(
        cls,
        group_count: int,
        total_work_us: int,
        max_workers: Optional[int] = None,
        environ: Optional[Mapping[str, str]] = None,
        min_shard_work_us: Optional[int] = None,
    ) -> int:
        """Bound worker shards by total estimated work so fast batches reuse warm workers."""
        budget = cls.computeWorkerBudget(
            group_count, max_workers=max_workers, environ=environ
        )
        eff_min = (
            cls.MIN_SHARD_WORK_US
            if min_shard_work_us is None
            else max(0, int(min_shard_work_us))
        )
        if eff_min <= 0:
            return max(1, min(budget, group_count))
        work_cap = max(1, int(total_work_us) // eff_min)
        return max(1, min(budget, work_cap, group_count))

    @classmethod
    def _packLptBins(
        cls,
        groups: Sequence[Tuple[List[str], int, int]],
        shard_count: int,
    ) -> List[List[str]]:
        """Pack weighted target groups into shard_count LPT-balanced bins."""
        ordered = sorted(groups, key=lambda rec: (-rec[1], rec[2]))
        if shard_count <= 1:
            return [[u for units, _, _ in ordered for u in units]]
        bins: List[List[str]] = [[] for _ in range(shard_count)]
        loads = [0] * shard_count
        for units, weight, _ in ordered:
            best = min(range(shard_count), key=lambda b: (loads[b], len(bins[b]), b))
            bins[best].extend(units)
            loads[best] += weight
        return [b for b in bins if b]

    @classmethod
    def _lookupJsWeight(
        cls,
        raw_js: str,
        cache: Mapping[str, int],
        js_test_dir: Optional[Path] = None,
        proj: str = "",
        projects_root: Optional[Path] = None,
    ) -> int:
        """Resolve cached microsecond duration or file-size fallback for a JS test file."""
        p_raw = Path(raw_js)
        full_p = (js_test_dir / raw_js) if (js_test_dir is not None and not p_raw.is_absolute()) else p_raw
        c_key = cls.cacheKeyForTarget(full_p, projects_root=projects_root)
        short_cls = cls._normalizeClassLabel(p_raw.stem)
        proj_rel = f"{proj}/tests/javascript/mxy/{proj}/{raw_js}" if proj else ""
        cached = (
            cache.get(c_key)
            or (cache.get(proj_rel) if proj_rel else None)
            or cache.get(raw_js)
            or cache.get(short_cls)
        )
        if cached:
            return max(1, int(cached))
        if full_p.is_file():
            return max(1000, int(full_p.stat().st_size) * 4)
        return cls.DEFAULT_TIMING_US

    @classmethod
    def scheduleLptShards(
        cls,
        targets: Sequence[Union[Path, str]],
        projects_root: Optional[Path] = None,
        timings_us: Optional[Mapping[str, int]] = None,
        max_workers: Optional[int] = None,
        environ: Optional[Mapping[str, str]] = None,
        expand_py_classes: bool = True,
        min_shard_work_us: Optional[int] = None,
    ) -> List[List[str]]:
        """Pack atomic test targets into work-aware LPT warm worker shards."""
        raw_list = [str(t) for t in targets if str(t or "").strip()]
        if not raw_list:
            return []
        is_py_suite = expand_py_classes and all(
            t.split("::", 1)[0].endswith(".py") for t in raw_list
        )
        if is_py_suite:
            units = cls.discoverPythonClasses(raw_list)
        else:
            units = [
                (
                    t,
                    max(1, Path(t.split("::", 1)[0]).stat().st_size)
                    if Path(t.split("::", 1)[0]).is_file()
                    else cls.DEFAULT_TIMING_US,
                )
                for t in raw_list
            ]
        if not units:
            return []
        cache = dict(timings_us) if timings_us is not None else (
            cls.loadTimings(projects_root) if projects_root is not None else {}
        )
        weighted: List[Tuple[str, int, int]] = []
        for idx, (unit, fallback_sz) in enumerate(units):
            c_key = cls.cacheKeyForTarget(unit, projects_root=projects_root)
            short_cls = cls._normalizeClassLabel(
                unit.split("::", 1)[1] if "::" in unit else Path(unit).stem
            )
            dur_w = cache.get(c_key) or cache.get(short_cls) or max(1000, int(fallback_sz) * 4)
            weighted.append((unit, int(dur_w), idx))

        eff_min = (
            cls.MIN_SHARD_WORK_US
            if min_shard_work_us is None
            else max(0, int(min_shard_work_us))
        )
        groups = cls._groupFastSiblings(weighted, eff_min, enable_colocate=is_py_suite)
        total_work = sum(w for _, w, _ in groups)
        shard_count = cls._computeWorkAwareShards(
            len(groups),
            total_work,
            max_workers=max_workers,
            environ=environ,
            min_shard_work_us=eff_min,
        )
        return cls._packLptBins(groups, shard_count)

    @classmethod
    def scheduleJsShards(
        cls,
        js_files: Sequence[Union[Path, str]],
        js_test_dir: Optional[Path] = None,
        proj: str = "",
        projects_root: Optional[Path] = None,
        timings_us: Optional[Mapping[str, int]] = None,
        max_workers: Optional[int] = None,
        environ: Optional[Mapping[str, str]] = None,
        min_shard_work_us: Optional[int] = None,
    ) -> List[List[str]]:
        """Pack JS Test*.js files into bounded parallel LPT shards using cached durations."""
        ordered_files: List[str] = []
        seen: set[str] = set()
        for item in js_files:
            raw_s = str(item or "").strip()
            if raw_s and raw_s not in seen:
                seen.add(raw_s)
                ordered_files.append(raw_s)
        if not ordered_files:
            return []
        cache = dict(timings_us) if timings_us is not None else (
            cls.loadTimings(projects_root) if projects_root is not None else {}
        )
        groups: List[Tuple[List[str], int, int]] = []
        for idx, raw_js in enumerate(ordered_files):
            weight = cls._lookupJsWeight(
                raw_js,
                cache,
                js_test_dir=js_test_dir,
                proj=proj,
                projects_root=projects_root,
            )
            groups.append(([raw_js], weight, idx))
        total_work = sum(w for _, w, _ in groups)
        shard_count = cls._computeWorkAwareShards(
            len(groups),
            total_work,
            max_workers=max_workers,
            environ=environ,
            min_shard_work_us=min_shard_work_us,
        )
        return cls._packLptBins(groups, shard_count)

    @classmethod
    def formatDurationUs(cls, duration_us: int) -> str:
        """Format microsecond duration into a compact <= 7-char string."""
        us = max(0, int(duration_us))
        if us < 1_000:
            return f"{us}us"
        if us < 1_000_000:
            return f"{us / 1_000.0:.1f}ms"
        return f"{us / 1_000_000.0:.2f}s"

    @classmethod
    def formatConciseClassLine(
        cls,
        class_name: str,
        passed: int,
        total: int,
        failed: int = 0,
        skipped: int = 0,
        duration_us: int = 0,
    ) -> str:
        """Format a single <= 80-col concise per-class summary line."""
        norm_cls = cls._normalizeClassLabel(class_name)
        p_cnt = max(0, int(passed))
        f_cnt = max(0, int(failed))
        s_cnt = max(0, int(skipped))
        t_cnt = max(p_cnt + f_cnt + s_cnt, int(total))
        status = "F" if f_cnt > 0 else ("s" if s_cnt > 0 else ".")

        parts = [f"{p_cnt}/{t_cnt} pass"]
        if f_cnt > 0:
            parts.append(f"{f_cnt}F")
        if s_cnt > 0:
            parts.append(f"{s_cnt}s")
        counts_str = " ".join(parts)
        if len(counts_str) > cls.COUNT_COL_WIDTH:
            compact_parts = [f"{p_cnt}/{t_cnt}p"]
            if f_cnt > 0:
                compact_parts.append(f"{f_cnt}F")
            if s_cnt > 0:
                compact_parts.append(f"{s_cnt}s")
            counts_str = " ".join(compact_parts)[: cls.COUNT_COL_WIDTH]

        dur_str = cls.formatDurationUs(duration_us)
        cls_col = f"{cls._middleElide(norm_cls, cls.CLASS_COL_WIDTH):<{cls.CLASS_COL_WIDTH}}"
        row = (
            f"{cls_col} ... {counts_str:>{cls.COUNT_COL_WIDTH}} "
            f"{dur_str:>{cls.DUR_COL_WIDTH}} {status}"
        )
        return row[: cls.MAX_ROW_COLS]

    @classmethod
    def parseConciseClassLine(cls, line: str) -> Optional[Dict[str, Any]]:
        """Parse a concise per-class summary line into structured counts, or None."""
        m = cls.CONCISE_ROW_RE.match(str(line or ""))
        if not m:
            return None
        return {
            "class_name": m.group("cls"),
            "passed": int(m.group("passed")),
            "total": int(m.group("total")),
            "failed": int(m.group("failed") or 0),
            "skipped": int(m.group("skipped") or 0),
            "duration": m.group("dur"),
            "status": m.group("status"),
        }
