"""Child watermark freshness evaluator and single-screen service diagnostics."""

import datetime
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .DaemonCodeWatchdog import DaemonCodeWatchdog
from .DaemonLogRotator import DaemonLogRotator
from .RuntimeVersionInspector import RuntimeVersionInspector

CmdResult = Tuple[int, str, str]
HttpResult = Tuple[int, str]


class ServiceDiagnosticReporter:
    """Evaluates supervised child freshness and runs unified diagnostics."""

    DEFAULT_BRIDGE_HOST: str = "127.0.0.1"
    DEFAULT_BRIDGE_PORT: int = 8766
    DEFAULT_HTTP_TIMEOUT_SEC: float = 2.0
    DEFAULT_MAX_LOG_ERRORS: int = 8
    _ERROR_LINE_RE = re.compile(
        r"\b(ERROR|CRITICAL|FATAL|FAILED|Traceback|Exception|Errno)\b|code=STALE",
        re.IGNORECASE,
    )

    def __init__(
        self,
        projects_root: Path,
        service_manager: Optional[Any] = None,
        logs_dir: Optional[Path] = None,
        run_cmd_fn: Optional[Callable[[Sequence[str]], CmdResult]] = None,
        http_get_fn: Optional[Callable[[str, float], HttpResult]] = None,
        clock_fn: Callable[[], float] = time.time,
        mono_clock_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        """Bind workspace root, service manager seam, and injectable probes."""
        self._projects_root = Path(projects_root).expanduser().resolve()
        self._service_manager = service_manager
        self._logs_dir = (
            Path(logs_dir).expanduser().resolve()
            if logs_dir is not None
            else DaemonLogRotator.defaultLogsDir(self._projects_root)
        )
        self._run_cmd_fn = (
            run_cmd_fn if run_cmd_fn is not None else self._defaultRunCmd
        )
        self._http_get_fn = (
            http_get_fn if http_get_fn is not None else self._defaultHttpGet
        )
        self._clock_fn = clock_fn
        self._mono_clock_fn = mono_clock_fn

    @staticmethod
    def _defaultRunCmd(cmd: Sequence[str]) -> CmdResult:
        """Run a read-only subprocess command without shell interpolation."""
        try:
            proc = subprocess.run(
                [str(part) for part in cmd],
                capture_output=True,
                text=True,
                timeout=30.0,
                check=False,
            )
            return int(proc.returncode), proc.stdout or "", proc.stderr or ""
        except (OSError, subprocess.SubprocessError) as exc:
            return 1, "", str(exc)

    @staticmethod
    def _defaultHttpGet(url: str, timeout_sec: float) -> HttpResult:
        """Execute a bounded loopback HTTP GET and return (status, body)."""
        try:
            with urllib.request.urlopen(url, timeout=timeout_sec) as resp:
                body = resp.read().decode("utf-8", errors="replace")
                return int(resp.status), body
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
            return int(exc.code), raw
        except (OSError, urllib.error.URLError) as exc:
            return 0, str(exc)

    @classmethod
    def defaultStatePath(cls, log_path: Path | str) -> Path:
        """Map a daemon log path to its sibling .state.json sidecar path."""
        lp = Path(log_path).expanduser()
        if lp.suffix:
            return lp.with_suffix(".state.json")
        return lp.parent / f"{lp.name}.state.json"

    @classmethod
    def readChildState(
        cls,
        state_path: Optional[Path | str],
        expected_supervisor_pid: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Load persisted supervised child watermark JSON when valid."""
        if state_path is None:
            return {}
        sp = Path(state_path).expanduser()
        if not sp.is_file():
            return {}
        try:
            parsed = json.loads(sp.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(parsed, dict):
            return {}
        sup_pid = parsed.get("supervisor_pid")
        if (
            expected_supervisor_pid is not None
            and isinstance(sup_pid, int)
            and sup_pid > 0
            and int(sup_pid) != int(expected_supervisor_pid)
        ):
            return {}
        return parsed

    @staticmethod
    def parsePsLstartNs(raw_text: str) -> int:
        """Parse ps lstart timestamp output into epoch nanoseconds, or 0."""
        norm = " ".join(str(raw_text or "").strip().split())
        if not norm:
            return 0
        for fmt in ("%a %b %d %H:%M:%S %Y", "%Y-%m-%d %H:%M:%S"):
            try:
                dt = datetime.datetime.strptime(norm, fmt)
                return max(0, int(dt.timestamp() * 1_000_000_000))
            except (ValueError, OSError, OverflowError):
                continue
        try:
            dt_iso = datetime.datetime.fromisoformat(norm)
            return max(0, int(dt_iso.timestamp() * 1_000_000_000))
        except (ValueError, OSError, OverflowError):
            return 0

    @classmethod
    def probePidStartNs(
        cls,
        pid: Optional[int],
        run_cmd_fn: Optional[Callable[[Sequence[str]], CmdResult]] = None,
    ) -> int:
        """Query OS process start time in nanoseconds via ps -p pid -o lstart=."""
        if pid is None or int(pid) <= 0:
            return 0
        runner = run_cmd_fn if run_cmd_fn is not None else cls._defaultRunCmd
        rc, out, _err = runner(["ps", "-p", str(int(pid)), "-o", "lstart="])
        if rc != 0:
            return 0
        return cls.parsePsLstartNs(out)

    @classmethod
    def _extractStateRefNs(
        cls,
        spec: Mapping[str, Any],
        pid: Optional[int],
    ) -> Tuple[int, Optional[int]]:
        """Extract watermark ns and child_pid from a sibling child state file."""
        raw_state_path = spec.get("state_path")
        if raw_state_path is None and spec.get("log_path") is not None:
            raw_state_path = cls.defaultStatePath(spec["log_path"])
        state = cls.readChildState(raw_state_path, expected_supervisor_pid=pid)
        if not state:
            return 0, None
        st_base = int(state.get("baseline_latest_mtime_ns") or 0)
        st_spawn = int(state.get("spawned_at_ns") or 0)
        child_pid = state.get("child_pid")
        norm_child = int(child_pid) if isinstance(child_pid, int) and child_pid > 0 else None
        return max(st_base, st_spawn), norm_child

    @classmethod
    def evaluateCodeFreshness(
        cls,
        spec: Mapping[str, Any],
        is_online: bool,
        http_payload: Mapping[str, Any],
        pid: Optional[int] = None,
        clock_fn: Callable[[], float] = time.time,
        run_cmd_fn: Optional[Callable[[Sequence[str]], CmdResult]] = None,
    ) -> Tuple[str, bool, int, int]:
        """Evaluate watched .py mtime freshness honoring live child watermarks."""
        dog = DaemonCodeWatchdog(watch_paths=spec["watch_paths"])
        latest_ns = dog.latestMtimeNs()
        if not is_online:
            return "OFFLINE", False, latest_ns, 0

        wd_ns = 0
        watchdog_info = http_payload.get("watchdog")
        if isinstance(watchdog_info, Mapping):
            wd_ns = int(watchdog_info.get("baseline_latest_mtime_ns") or 0)
        started_ns = int(http_payload.get("started_at_ns") or 0)
        state_ns, child_pid = cls._extractStateRefNs(spec, pid)
        ref_ns = max(wd_ns, started_ns, state_ns)

        if ref_ns <= 0 and http_payload.get("started_at_epoch"):
            ref_ns = int(float(http_payload["started_at_epoch"]) * 1_000_000_000)
        if ref_ns <= 0 and http_payload.get("uptime_sec") is not None:
            started_s = float(clock_fn()) - float(http_payload["uptime_sec"])
            ref_ns = int(max(0.0, started_s) * 1_000_000_000)
        if ref_ns <= 0:
            eff_pid = child_pid or pid or http_payload.get("pid")
            try:
                ref_ns = (
                    cls.probePidStartNs(int(eff_pid), run_cmd_fn=run_cmd_fn)
                    if eff_pid
                    else 0
                )
            except (TypeError, ValueError):
                ref_ns = 0
        plist_path = spec.get("plist_path")
        if ref_ns <= 0 and isinstance(plist_path, Path) and plist_path.is_file():
            try:
                ref_ns = int(plist_path.stat().st_mtime_ns)
            except OSError:
                ref_ns = 0

        if ref_ns > 0 and latest_ns > ref_ns:
            return "STALE", False, latest_ns, ref_ns
        return "FRESH", True, latest_ns, ref_ns

    def _getServiceManager(self) -> Any:
        """Return injected LaunchdServiceManager or construct one lazily."""
        if self._service_manager is not None:
            return self._service_manager
        from .LaunchdServiceManager import LaunchdServiceManager

        self._service_manager = LaunchdServiceManager(
            projects_root=self._projects_root,
            logs_dir=self._logs_dir,
            run_cmd_fn=self._run_cmd_fn,
            http_get_fn=self._http_get_fn,
            clock_fn=self._clock_fn,
        )
        return self._service_manager

    def _resolvePythonExe(self) -> str:
        """Resolve virtualenv Python executable for read-only CLI checks."""
        mgr = self._service_manager
        if mgr is not None and hasattr(mgr, "resolvePythonExe"):
            return Path(mgr.resolvePythonExe()).as_posix()
        for cand in (
            self._projects_root / ".venv" / "bin" / "python3",
            self._projects_root / "venv" / "bin" / "python3",
        ):
            abs_c = Path(os.path.abspath(str(cand)))
            if abs_c.is_file() and os.access(abs_c, os.X_OK):
                return abs_c.as_posix()
        return Path(os.path.abspath(sys.executable)).as_posix()

    def probeBridgeStatus(
        self,
        host: str = DEFAULT_BRIDGE_HOST,
        port: int = DEFAULT_BRIDGE_PORT,
        timeout_sec: float = DEFAULT_HTTP_TIMEOUT_SEC,
    ) -> Dict[str, Any]:
        """Probe port-8766 /status for latency, versions, ops, locks, & watchdog."""
        url = f"http://{host}:{int(port)}/status"
        t0 = float(self._mono_clock_fn())
        code, raw = self._http_get_fn(url, timeout_sec)
        latency_ms = max(0.0, (float(self._mono_clock_fn()) - t0) * 1000.0)

        payload: Dict[str, Any] = {}
        if code == 200:
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    payload = parsed
            except ValueError:
                payload = {}

        inspector = RuntimeVersionInspector(self._projects_root)
        running_ver = str(
            payload.get("running_bridge_version")
            or payload.get("bridge_version")
            or payload.get("version")
            or ""
        )
        disk_bridge = payload.get("disk_bridge_version") or inspector.read_disk_bridge_version()
        disk_gemx = payload.get("disk_gemx_version") or inspector.read_disk_gemx_version()
        active_ops = payload.get("active_operations")
        ops_count = len(active_ops) if isinstance(active_ops, list) else (
            1 if payload.get("active_operation") else 0
        )
        leases = payload.get("leases") if isinstance(payload.get("leases"), Mapping) else {}
        lease_holders = leases.get("holders") if isinstance(leases.get("holders"), list) else []
        locks_held = int(leases.get("active_count") or len(lease_holders))
        version_drift = bool(running_ver and disk_bridge and running_ver != disk_bridge)
        wd_obj = payload.get("watchdog") if isinstance(payload.get("watchdog"), Mapping) else {}
        raw_blocked = wd_obj.get("reload_blocked_reason")
        blocked_reason = (
            str(raw_blocked).strip() if raw_blocked not in (None, "") else None
        )

        return {
            "ok": code == 200 and not version_drift and blocked_reason is None,
            "url": url,
            "http_code": int(code),
            "latency_ms": round(latency_ms, 2),
            "running_version": running_ver or None,
            "disk_bridge_version": disk_bridge,
            "disk_gemx_version": disk_gemx,
            "version_drift": version_drift,
            "active_ops": ops_count,
            "active_leases": locks_held,
            "reload_blocked": blocked_reason is not None,
            "reload_blocked_reason": blocked_reason,
            "error": "" if code == 200 else str(raw)[:160],
        }

    def _buildReadOnlyCheckSpecs(self) -> List[Tuple[str, Optional[List[str]]]]:
        """Assemble read-only check_gemx, sync_vendor, and bump_version specs."""
        py_exe = self._resolvePythonExe()
        root = self._projects_root
        gemx_cmd: Optional[List[str]] = None
        for rel, runner in (
            ("chatx/bin/check_gemx.py", py_exe),
            ("chatx/bin/check_gemx.mjs", "node"),
            ("chatx/bin/check_chatx.js", "node"),
        ):
            cand = root / rel
            if cand.is_file():
                gemx_cmd = [runner, cand.as_posix()]
                break
        if gemx_cmd is None and (root / "chatx" / "Makefile").is_file():
            gemx_cmd = ["make", "--no-print-directory", "-C", (root / "chatx").as_posix(), "check"]

        sync_script = root / "core" / "bin" / "sync_vendor.py"
        sync_cmd = (
            [py_exe, sync_script.as_posix(), "--check", "--allow-pinned"]
            if sync_script.is_file()
            else None
        )
        bump_script = root / "tasks" / "bin" / "bump_version.py"
        bump_cmd = (
            [py_exe, bump_script.as_posix(), "--check"]
            if bump_script.is_file()
            else None
        )
        return [
            ("check_gemx", gemx_cmd),
            ("sync_vendor", sync_cmd),
            ("bump_version", bump_cmd),
        ]

    @staticmethod
    def _summarizeOutput(out: str, err: str) -> str:
        """Extract a concise single-line summary from subprocess output."""
        for text in (err, out):
            lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
            if lines:
                return lines[-1][:120]
        return "ok"

    def runReadOnlyChecks(self) -> List[Dict[str, Any]]:
        """Execute read-only check_gemx, sync_vendor, and bump_version checks."""
        results: List[Dict[str, Any]] = []
        for name, cmd in self._buildReadOnlyCheckSpecs():
            if cmd is None:
                results.append(
                    {
                        "name": name,
                        "ok": True,
                        "status": "SKIP",
                        "exit_code": 0,
                        "duration_ms": 0.0,
                        "summary": "script not present",
                    }
                )
                continue
            t0 = float(self._mono_clock_fn())
            rc, out, err = self._run_cmd_fn(cmd)
            dur_ms = max(0.0, (float(self._mono_clock_fn()) - t0) * 1000.0)
            ok = int(rc) == 0
            results.append(
                {
                    "name": name,
                    "ok": ok,
                    "status": "PASS" if ok else "FAIL",
                    "exit_code": int(rc),
                    "duration_ms": round(dur_ms, 1),
                    "summary": self._summarizeOutput(out, err),
                }
            )
        return results

    @classmethod
    def extractRecentLogErrors(
        cls,
        log_entries: Sequence[Mapping[str, Any]],
        max_errors: int = DEFAULT_MAX_LOG_ERRORS,
    ) -> List[Dict[str, str]]:
        """Scan bounded service log tails and return recent error lines."""
        cap = max(1, int(max_errors))
        found: List[Dict[str, str]] = []
        for entry in log_entries:
            slug = str(entry.get("slug") or "bridge")
            tail = str(entry.get("tail") or "")
            for raw_line in tail.splitlines():
                line = raw_line.strip()
                if line and cls._ERROR_LINE_RE.search(line):
                    found.append({"slug": slug, "line": line[:140]})
        return found[-cap:]

    def diagnose(
        self,
        names: Optional[Iterable[str]] = None,
        log_lines: int = 80,
        include_checks: bool = True,
        max_log_errors: int = DEFAULT_MAX_LOG_ERRORS,
    ) -> Dict[str, Any]:
        """Collect single-screen launchd, port-8766, check, and log diagnostics."""
        mgr = self._getServiceManager()
        svc_status = mgr.status(names)
        bridge_probe = self.probeBridgeStatus()
        checks = self.runReadOnlyChecks() if include_checks else []
        logs_payload = mgr.readLogs(names, max_lines=log_lines)
        recent_errors = self.extractRecentLogErrors(
            logs_payload.get("services") or (), max_errors=max_log_errors
        )
        checks_ok = all(bool(c.get("ok")) for c in checks)
        overall_ok = bool(svc_status.get("ok")) and bool(bridge_probe.get("ok")) and checks_ok
        return {
            "ok": overall_ok,
            "action": "diagnose",
            "services": svc_status.get("services") or [],
            "bridge": bridge_probe,
            "checks": checks,
            "recent_errors": recent_errors,
        }

    @classmethod
    def formatReport(cls, report: Mapping[str, Any]) -> str:
        """Render a compact <= 80-column single-screen ASCII diagnostic report."""
        verdict = "HEALTHY" if report.get("ok") else "DEGRADED"
        lines: List[str] = [f"[wmc-services DIAGNOSE] {verdict}", "Services:"]
        for svc in report.get("services") or ():
            pid_txt = str(svc["pid"]) if svc.get("pid") is not None else "-"
            child_pid = svc.get("child_pid")
            pid_col = f"pid={pid_txt}" + (f"/child={child_pid}" if child_pid else "")
            http_txt = (
                f"HTTP {svc.get('http_code')} {svc.get('http_route')}"
                if svc.get("http_ok")
                else f"HTTP DOWN ({svc.get('http_code', 0)})"
            )
            lines.append(
                f"  - {svc.get('slug')} ({svc.get('port')}) | {svc.get('state')} "
                f"{pid_col} | {http_txt} | code={svc.get('freshness')}"
            )
            if svc.get("reload_blocked_reason"):
                lines.append(
                    f"    reload_blocked: {str(svc['reload_blocked_reason'])[:60]}"
                )

        bridge = report.get("bridge") or {}
        b_ver = bridge.get("running_version") or "-"
        d_ver = bridge.get("disk_bridge_version") or "-"
        drift = " DRIFT" if bridge.get("version_drift") else ""
        lines.append(
            f"Bridge 8766: HTTP {bridge.get('http_code', 0)} "
            f"{bridge.get('latency_ms', 0.0):.1f}ms | ver={b_ver}/{d_ver}{drift} | "
            f"ops={bridge.get('active_ops', 0)} leases={bridge.get('active_leases', 0)}"
        )
        if bridge.get("reload_blocked_reason"):
            lines.append(
                f"  reload_blocked: {str(bridge['reload_blocked_reason'])[:62]}"
            )

        checks = report.get("checks") or []
        if checks:
            lines.append("Checks:")
            for chk in checks:
                lines.append(
                    f"  - [{chk.get('status')}] {chk.get('name')} "
                    f"({chk.get('duration_ms', 0.0):.0f}ms): {chk.get('summary', '')}"
                )

        errs = report.get("recent_errors") or []
        lines.append(f"Recent Log Errors ({len(errs)}):")
        if not errs:
            lines.append("  - none")
        else:
            for item in errs:
                lines.append(f"  - [{item.get('slug')}] {item.get('line', '')[:64]}")
        return "\n".join(lines) + "\n"
