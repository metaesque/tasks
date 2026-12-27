"""Workspace unit-test and MetaMedia canary health sweep scheduler."""

import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, TextIO, Tuple

_COMMON_LIB_PYTHON = Path(__file__).resolve().parents[5] / "core" / "lib" / "python"
if _COMMON_LIB_PYTHON.is_dir() and str(_COMMON_LIB_PYTHON) not in sys.path:
    sys.path.insert(0, str(_COMMON_LIB_PYTHON))

from mxy.core import log  # ProgressColumn, ProgressTable  # noqa: E402
from mxy.core import workspace  # BaseWorkspacePaths  # noqa: E402

from .TestHealthLedger import TestHealthLedger  # noqa: E402

CmdResult = Tuple[int, str, str]


class ContinuousTestScheduler:
    """Runs workspace unit tests and MetaMedia canaries with ProgressTable."""

    DEFAULT_INTERVAL_SEC: float = 3600.0
    DEFAULT_PROJECT_TIMEOUT_SEC: float = 180.0
    _TESTS_COUNT_RE = re.compile(r"mxy\.[A-Za-z0-9_]+\s*:\s*(\d+)\s+tests")

    def __init__(
        self,
        projects_root: Optional[Path | str] = None,
        ledger: Optional[TestHealthLedger] = None,
        python_exe: Optional[Path | str] = None,
        run_cmd_fn: Optional[Callable[[Sequence[str], Optional[Dict[str, str]]], CmdResult]] = None,
        clock_fn: Callable[[], float] = time.time,
        mono_clock_fn: Callable[[], float] = time.monotonic,
        sleep_fn: Callable[[float], None] = time.sleep,
        stream: Optional[TextIO] = None,
        quiet: bool = False,
        json_mode: bool = False,
    ) -> None:
        """Bind workspace root, TestHealthLedger, subprocess runner, & ProgressTable."""
        self._root = workspace.BaseWorkspacePaths.resolveWorkspaceRoot(
            anchor_file=Path(__file__),
            projects_root=projects_root,
        )
        self._ledger = ledger or TestHealthLedger(
            projects_root=self._root, clock_fn=clock_fn
        )
        self._python_exe = (
            Path(os.path.abspath(str(Path(python_exe).expanduser()))).as_posix()
            if python_exe is not None
            else Path(os.path.abspath(sys.executable)).as_posix()
        )
        self._run_cmd_fn = (
            run_cmd_fn if run_cmd_fn is not None else self._defaultRunCmd
        )
        self._clock_fn = clock_fn
        self._mono_clock_fn = mono_clock_fn
        self._sleep_fn = sleep_fn
        self._stream = stream
        self._quiet = bool(quiet)
        self._json_mode = bool(json_mode)

    @classmethod
    def _defaultRunCmd(
        cls,
        cmd: Sequence[str],
        env: Optional[Dict[str, str]] = None,
    ) -> CmdResult:
        """Execute a bounded subprocess without shell interpolation."""
        try:
            proc = subprocess.run(
                [str(part) for part in cmd],
                env=env,
                capture_output=True,
                text=True,
                timeout=cls.DEFAULT_PROJECT_TIMEOUT_SEC,
                check=False,
            )
            return int(proc.returncode), proc.stdout or "", proc.stderr or ""
        except (OSError, subprocess.SubprocessError) as exc:
            return 1, "", str(exc)

    def discoverProjects(
        self, projects: Optional[Sequence[str]] = None
    ) -> List[str]:
        """Return ordered formal workspace projects filtered by optional list."""
        formal = workspace.BaseWorkspacePaths.discoverFormalProjects(self._root)
        if not projects:
            return formal
        wanted = [str(p).strip() for p in projects if str(p).strip()]
        if not wanted or "all" in {w.lower() for w in wanted}:
            return formal
        formal_set = set(formal)
        return [p for p in wanted if p in formal_set]

    @classmethod
    def _parseTestCount(cls, raw_output: str) -> int:
        """Sum executed test counts from run_tests.py output lines."""
        total = 0
        for match in cls._TESTS_COUNT_RE.finditer(raw_output or ""):
            try:
                total += int(match.group(1))
            except ValueError:
                continue
        return total

    @staticmethod
    def _tailSummary(out: str, err: str, ok: bool) -> str:
        """Extract concise single-line summary from test subprocess output."""
        for text in (err if not ok else out, out if not ok else err):
            lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
            if lines:
                return lines[-1][:140]
        return "ok" if ok else "failed"

    def runProjectTests(self, project: str) -> Dict[str, Any]:
        """Execute one project's unit tests via tasks/bin/run_tests.py subprocess."""
        runner_script = self._root / "tasks" / "bin" / "run_tests.py"
        cmd = [
            self._python_exe,
            runner_script.as_posix(),
            project,
            "--projects-root",
            self._root.as_posix(),
            "--no-banner",
            "--no-log",
        ]
        t0 = float(self._mono_clock_fn())
        rc, out, err = self._run_cmd_fn(cmd, None)
        dur = max(0.0, float(self._mono_clock_fn()) - t0)
        ok = int(rc) == 0
        combined = f"{out}\n{err}"
        return {
            "project": project,
            "status": TestHealthLedger.STATUS_PASS if ok else TestHealthLedger.STATUS_FAIL,
            "ok": ok,
            "test_count": self._parseTestCount(combined),
            "duration_sec": round(dur, 3),
            "summary": self._tailSummary(out, err, ok),
        }

    def runCanaries(
        self,
        mode: str = "offline",
        only_domain: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Run MetaMedia CanaryHealthAdapter via subprocess with zero cross-imports."""
        adapter_script = (
            self._root
            / "media"
            / "lib"
            / "python"
            / "mxy"
/ "media"
            / "sites"
            / "CanaryHealthAdapter.py"
        )
        if not adapter_script.is_file():
            return {"ok": True, "mode": mode, "domains": [], "skipped": True}

        cmd = [
            self._python_exe,
            adapter_script.as_posix(),
            "--mode",
            str(mode or "offline"),
            "--json",
        ]
        if only_domain:
            cmd.extend(["--domain", str(only_domain)])
        env = dict(os.environ)
        py_paths = [
            (self._root / "core" / "lib" / "python").as_posix(),
            (self._root / "media" / "lib" / "python").as_posix(),
        ]
        if env.get("PYTHONPATH"):
            py_paths.append(env["PYTHONPATH"])
        env["PYTHONPATH"] = os.pathsep.join(py_paths)

        rc, out, err = self._run_cmd_fn(cmd, env)
        try:
            parsed = json.loads(out or "{}")
            if isinstance(parsed, dict) and isinstance(parsed.get("domains"), list):
                return parsed
        except ValueError:
            pass
        return {
            "ok": False,
            "mode": mode,
            "domains": [],
            "error": (err or out or f"exit {rc}").strip()[:180],
        }

    def _makeProgressTable(self, total_steps: int) -> log.ProgressTable:
        """Construct aligned mxy.core.log.ProgressTable for health sweep."""
        cols = [
            log.ProgressColumn.indexColumn(total=total_steps),
            log.ProgressColumn("kind", label="kind", width=7, align="left"),
            log.ProgressColumn("target", label="target", width=16, align="left"),
            log.ProgressColumn("status", label="status", width=16, align="left"),
            log.ProgressColumn("detail", label="detail", width=18, align="left"),
            log.ProgressColumn.elapsedColumn(),
        ]
        return log.ProgressTable(
            title="Workspace Health Sweep",
            total=total_steps,
            columns=cols,
            every=1,
            stream=self._stream,
            json_mode=self._json_mode,
            quiet=self._quiet,
            clock=self._mono_clock_fn,
            eager_header=True,
        )

    def runOnce(
        self,
        projects: Optional[Sequence[str]] = None,
        include_canaries: bool = True,
        canary_mode: str = "offline",
        only_domain: Optional[str] = None,
        record_ledger: bool = True,
    ) -> Dict[str, Any]:
        """Execute one workspace test + MetaMedia canary sweep and record JSONL."""
        target_projects = self.discoverProjects(projects)
        total_steps = len(target_projects) + (1 if include_canaries else 0)
        table = self._makeProgressTable(max(1, total_steps))
        t0 = float(self._mono_clock_fn())

        proj_results: List[Dict[str, Any]] = []
        for proj in target_projects:
            res = self.runProjectTests(proj)
            proj_results.append(res)
            table.step(
                kind="unit",
                target=proj,
                status=res["status"],
                detail=f"{res['test_count']}t {res['duration_sec']:.1f}s",
            )

        canary_rows: List[Dict[str, Any]] = []
        canary_meta: Dict[str, Any] = {}
        if include_canaries:
            canary_meta = self.runCanaries(mode=canary_mode, only_domain=only_domain)
            canary_rows = list(canary_meta.get("domains") or ())
            broken = sum(
                1
                for r in canary_rows
                if str(r.get("verdict") or "").upper() == TestHealthLedger.STATUS_PARSER_BROKEN
            )
            amber = sum(
                1
                for r in canary_rows
                if str(r.get("verdict") or "").upper() == TestHealthLedger.STATUS_UPSTREAM_REMOVED
            )
            c_status = (
                "PARSER_BROKEN"
                if broken > 0
                else ("UPSTREAM_REMOVED" if amber > 0 else "HEALTHY")
            )
            table.step(
                kind="canary",
                target="media",
                status=c_status,
                detail=f"{len(canary_rows)}d brk={broken} rm={amber}",
            )

        elapsed = max(0.0, float(self._mono_clock_fn()) - t0)
        if record_ledger:
            record = self._ledger.recordRun(
                projects=proj_results,
                canaries=canary_rows,
                kind="sweep",
                duration_sec=elapsed,
            )
        else:
            record = {
                "ok": all(r["ok"] for r in proj_results) and bool(canary_meta.get("ok", True)),
                "duration_sec": round(elapsed, 3),
                "projects": proj_results,
                "canaries": canary_rows,
            }
        return {
            "ok": bool(record["ok"]),
            "duration_sec": round(elapsed, 3),
            "history_path": self._ledger.historyPath().as_posix(),
            "record": record,
        }

    def runLoop(
        self,
        interval_sec: float = DEFAULT_INTERVAL_SEC,
        max_cycles: Optional[int] = None,
        stop_event: Optional[threading.Event] = None,
        **run_kwargs: Any,
    ) -> List[Dict[str, Any]]:
        """Run periodic health sweeps until stop_event or max_cycles is reached."""
        results: List[Dict[str, Any]] = []
        wait_sec = max(0.0, float(interval_sec))
        cycles = 0
        while True:
            if stop_event is not None and stop_event.is_set():
                break
            if max_cycles is not None and cycles >= int(max_cycles):
                break
            results.append(self.runOnce(**run_kwargs))
            cycles += 1
            if max_cycles is not None and cycles >= int(max_cycles):
                break
            if stop_event is not None:
                if stop_event.wait(wait_sec):
                    break
            elif wait_sec > 0.0:
                self._sleep_fn(wait_sec)
        return results
