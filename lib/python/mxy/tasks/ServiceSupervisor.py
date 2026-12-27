"""Cross-OS user-scope service supervisor for MetaClaw HTTP bridges."""

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

_COMMON_LIB_PYTHON = Path(__file__).resolve().parents[5] / "core" / "lib" / "python"
if _COMMON_LIB_PYTHON.is_dir() and str(_COMMON_LIB_PYTHON) not in sys.path:
    sys.path.insert(0, str(_COMMON_LIB_PYTHON))

from mxy.core import workspace  # AtomicFileWriter  # noqa: E402

from .DaemonLogRotator import DaemonLogRotator  # noqa: E402
from .LaunchdServiceManager import LaunchdServiceManager  # noqa: E402
from .OsPlatformAdapter import OsPlatformAdapter  # noqa: E402
from .ServiceDiagnosticReporter import ServiceDiagnosticReporter  # noqa: E402
from .ServiceUnitRenderer import ServiceUnitRenderer  # noqa: E402

CmdResult = Tuple[int, str, str]
HttpResult = Tuple[int, str]


class ServiceSupervisor:
    """Manages macOS launchd, Linux systemd --user, and Windows bridge services."""

    DEFAULT_HOST: str = ServiceUnitRenderer.DEFAULT_HOST
    GEMX_PORT: int = ServiceUnitRenderer.GEMX_PORT
    AUDIOX_PORT: int = ServiceUnitRenderer.AUDIOX_PORT

    def __init__(
        self,
        projects_root: Path,
        platform_name: Optional[str] = None,
        units_dir: Optional[Path] = None,
        launch_agents_dir: Optional[Path] = None,
        logs_dir: Optional[Path] = None,
        python_exe: Optional[Path] = None,
        default_project: str = "hcip",
        run_cmd_fn: Optional[Callable[[Sequence[str]], CmdResult]] = None,
        http_get_fn: Optional[Callable[[str, float], HttpResult]] = None,
        clock_fn: Callable[[], float] = time.time,
        uid_fn: Optional[Callable[[], int]] = None,
        euid_fn: Optional[Callable[[], int]] = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        """Bind workspace paths, OS family, and injectable command/HTTP seams."""
        self._projects_root = Path(projects_root).expanduser().resolve()
        self._os_family = ServiceUnitRenderer.normalizePlatform(
            platform_name if platform_name is not None else sys.platform
        )
        raw_units = units_dir if units_dir is not None else launch_agents_dir
        self._units_dir = (
            Path(raw_units).expanduser().resolve()
            if raw_units is not None
            else ServiceUnitRenderer.defaultUnitsDir(self._os_family)
        )
        self._logs_dir = (
            Path(logs_dir).expanduser().resolve()
            if logs_dir is not None
            else DaemonLogRotator.defaultLogsDir(self._projects_root)
        )
        self._explicit_python = Path(python_exe) if python_exe is not None else None
        self._default_project = str(default_project or "hcip").strip() or "hcip"
        self._run_cmd_fn = run_cmd_fn if run_cmd_fn is not None else self._defaultRunCmd
        self._http_get_fn = http_get_fn if http_get_fn is not None else self._defaultHttpGet
        self._clock_fn = clock_fn
        default_uid = getattr(os, "getuid", lambda: 1000)
        self._uid_fn: Callable[[], int] = uid_fn if uid_fn is not None else default_uid
        default_euid = (
            os.geteuid
            if (uid_fn is None and hasattr(os, "geteuid"))
            else self._uid_fn
        )
        self._euid_fn: Callable[[], int] = euid_fn if euid_fn is not None else default_euid
        self._sleep_fn = sleep_fn
        self._launchd_mgr: Optional[LaunchdServiceManager] = None

    @staticmethod
    def _defaultRunCmd(cmd: Sequence[str]) -> CmdResult:
        """Run a non-shell subprocess command and return (rc, stdout, stderr)."""
        try:
            proc = subprocess.run(
                [str(part) for part in cmd],
                capture_output=True,
                text=True,
                timeout=15.0,
                check=False,
            )
            return int(proc.returncode), proc.stdout or "", proc.stderr or ""
        except (OSError, subprocess.SubprocessError) as exc:
            return 1, "", str(exc)

    @staticmethod
    def _defaultHttpGet(url: str, timeout_sec: float) -> HttpResult:
        """Perform a bounded loopback HTTP GET and return (status, body)."""
        try:
            with urllib.request.urlopen(url, timeout=timeout_sec) as resp:
                return int(resp.status), resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
            return int(exc.code), raw
        except (OSError, urllib.error.URLError) as exc:
            return 0, str(exc)

    @staticmethod
    def _writeTextAtomic(target: Path, text: str) -> None:
        """Persist UTF-8 unit or script text atomically via AtomicFileWriter."""
        target.parent.mkdir(parents=True, exist_ok=True)
        afw = workspace.AtomicFileWriter
        if hasattr(afw, "writeText"):
            afw.writeText(target, text)
        elif hasattr(afw, "write_text_atomic"):
            afw.write_text_atomic(target, text)
        else:
            tmp = target.with_suffix(target.suffix + ".tmp")
            tmp.write_text(text, encoding="utf-8")
            os.replace(tmp, target)

    def _darwinManager(self) -> LaunchdServiceManager:
        """Return lazily constructed LaunchdServiceManager sharing all seams."""
        if self._launchd_mgr is None:
            self._launchd_mgr = LaunchdServiceManager(
                projects_root=self._projects_root,
                launch_agents_dir=self._units_dir,
                logs_dir=self._logs_dir,
                python_exe=self._explicit_python,
                default_project=self._default_project,
                run_cmd_fn=self._run_cmd_fn,
                http_get_fn=self._http_get_fn,
                clock_fn=self._clock_fn,
                uid_fn=self._uid_fn,
                euid_fn=self._euid_fn,
                sleep_fn=self._sleep_fn,
            )
        return self._launchd_mgr

    def _rejectIfRoot(self, action: str) -> Optional[Dict[str, Any]]:
        """Refuse user-scope POSIX service mutations when invoked as root."""
        if self._os_family == "windows":
            return None
        if int(self._euid_fn()) != 0 and int(self._uid_fn()) != 0:
            return None
        return {
            "ok": False,
            "action": action,
            "platform": self._os_family,
            "error": (
                "Refusing to manage user services as root/sudo (euid=0); "
                "run without sudo as your normal user."
            ),
            "services": [],
        }

    def _stampDarwinPayload(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Attach platform and unit_path aliases onto LaunchdServiceManager output."""
        out = dict(payload)
        out["platform"] = "darwin"
        for svc in out.get("services") or ():
            if isinstance(svc, dict) and "unit_path" not in svc and svc.get("plist_path"):
                svc["unit_path"] = svc["plist_path"]
        return out

    def osFamily(self) -> str:
        """Return normalized host OS family (darwin, linux, or windows)."""
        return self._os_family

    def resolvePythonExe(self) -> Path:
        """Locate workspace virtualenv Python for the active OS family."""
        if self._os_family == "darwin":
            return self._darwinManager().resolvePythonExe()
        return ServiceUnitRenderer.resolvePythonExe(
            self._projects_root, self._explicit_python, self._os_family
        )

    def serviceSpecs(
        self, names: Optional[Iterable[str]] = None
    ) -> List[Dict[str, Any]]:
        """Resolve requested service names or aliases into ordered specs."""
        if self._os_family == "darwin":
            specs = self._darwinManager().serviceSpecs(names)
            for spec in specs:
                spec.setdefault("unit_path", spec["plist_path"])
                spec.setdefault("platform", "darwin")
            return specs
        catalog = ServiceUnitRenderer.buildServiceCatalog(
            projects_root=self._projects_root,
            units_dir=self._units_dir,
            logs_dir=self._logs_dir,
            python_exe=self.resolvePythonExe(),
            default_project=self._default_project,
            os_family=self._os_family,
        )
        return ServiceUnitRenderer.resolveServiceSpecs(catalog, names)

    def renderUnit(self, service_name: str) -> Dict[str, Any]:
        """Render the native unit or launcher script artifact for service_name."""
        spec = self.serviceSpecs([service_name])[0]
        if self._os_family == "darwin":
            return {
                "platform": "darwin",
                "unit_path": Path(spec["unit_path"]).as_posix(),
                "content": ServiceUnitRenderer.renderLaunchdXml(spec, self._projects_root),
            }
        if self._os_family == "windows":
            scripts = ServiceUnitRenderer.renderWindowsScripts(spec, self._projects_root)
            return {
                "platform": "windows",
                "unit_path": Path(spec["unit_path"]).as_posix(),
                "cmd_path": Path(spec["cmd_path"]).as_posix(),
                "content": scripts["ps1"],
                "cmd_content": scripts["cmd"],
            }
        return {
            "platform": "linux",
            "unit_path": Path(spec["unit_path"]).as_posix(),
            "content": ServiceUnitRenderer.renderSystemdUnit(spec, self._projects_root),
        }

    def _probeHttpHealth(
        self, host: str, port: int, routes: Sequence[str]
    ) -> Dict[str, Any]:
        """Probe loopback /status then /ping and return parsed JSON metadata."""
        scheme = "http" + "://"
        last_code, last_err = 0, ""
        for route in routes:
            code, raw = self._http_get_fn(f"{scheme}{host}:{port}{route}", 2.0)
            last_code = code
            if code == 200:
                parsed: Dict[str, Any] = {}
                try:
                    obj = json.loads(raw)
                    if isinstance(obj, dict):
                        parsed = obj
                except ValueError:
                    parsed = {}
                return {
                    "http_ok": True,
                    "http_code": code,
                    "http_route": route,
                    "payload": parsed,
                }
            last_err = raw[:160]
        return {
            "http_ok": False,
            "http_code": last_code,
            "http_route": None,
            "payload": {},
            "error": last_err,
        }

    def _readWindowsPid(self, pid_path: Path) -> Optional[int]:
        """Read positive integer PID from Windows sidecar file, or None."""
        if not pid_path.is_file():
            return None
        try:
            pid = int(pid_path.read_text(encoding="utf-8").strip())
            return pid if pid > 0 else None
        except (OSError, ValueError):
            return None

    def _probeLinuxUnit(self, unit_name: str) -> Dict[str, Any]:
        """Inspect user-scope systemd unit state and MainPID via systemctl."""
        rc, out, _err = self._run_cmd_fn(
            [
                "systemctl", "--user", "show", unit_name,
                "--property=LoadState,ActiveState,SubState,MainPID,ExecMainStatus",
                "--no-pager",
            ]
        )
        if rc != 0:
            return {"loaded": False, "state": "not-loaded", "pid": None, "last_exit": None}
        kv: Dict[str, str] = {}
        for line in out.splitlines():
            if "=" in line:
                key, val = line.split("=", 1)
                kv[key.strip()] = val.strip()
        loaded = kv.get("LoadState") == "loaded"
        active = kv.get("ActiveState", "inactive")
        sub = kv.get("SubState", "")
        state = "running" if (active == "active" and sub in ("running", "")) else active
        raw_pid = kv.get("MainPID", "0")
        pid = int(raw_pid) if raw_pid.isdigit() and int(raw_pid) > 0 else None
        last_exit = kv.get("ExecMainStatus") or None
        return {"loaded": loaded, "state": state, "pid": pid, "last_exit": last_exit}

    def _probeWindowsProcess(self, pid_path: Path) -> Dict[str, Any]:
        """Check Windows background PID sidecar liveness via injected tasklist."""
        pid = self._readWindowsPid(pid_path)
        if pid is None:
            return {"loaded": False, "state": "stopped", "pid": None, "last_exit": None}
        rc, out, _err = self._run_cmd_fn(
            ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"]
        )
        alive = rc == 0 and f'"{pid}"' in out
        return {
            "loaded": alive,
            "state": "running" if alive else "stopped",
            "pid": pid if alive else None,
            "last_exit": None,
        }

    def install(self, names: Optional[Iterable[str]] = None) -> Dict[str, Any]:
        """Write OS service units/scripts, prepare logs, and start services."""
        if self._os_family == "darwin":
            return self._stampDarwinPayload(self._darwinManager().install(names))
        root_err = self._rejectIfRoot("install")
        if root_err is not None:
            return root_err
        specs = self.serviceSpecs(names)
        self._units_dir.mkdir(parents=True, exist_ok=True)
        self._logs_dir.mkdir(parents=True, exist_ok=True)
        results: List[Dict[str, Any]] = []
        all_ok = True
        for spec in specs:
            log_path: Path = spec["log_path"]
            if not log_path.exists():
                log_path.write_text("", encoding="utf-8")
            DaemonLogRotator(log_path).rotateIfNeeded()
            unit_path: Path = spec["unit_path"]
            if self._os_family == "linux":
                self._writeTextAtomic(
                    unit_path, ServiceUnitRenderer.renderSystemdUnit(spec, self._projects_root)
                )
                self._run_cmd_fn(["systemctl", "--user", "daemon-reload"])
                rc, _out, err = self._run_cmd_fn(
                    ["systemctl", "--user", "enable", "--now", spec["unit_name"]]
                )
            else:
                scripts = ServiceUnitRenderer.renderWindowsScripts(spec, self._projects_root)
                self._writeTextAtomic(unit_path, scripts["ps1"])
                self._writeTextAtomic(spec["cmd_path"], scripts["cmd"])
                rc, _out, err = self._run_cmd_fn(
                    ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", unit_path.as_posix()]
                )
            svc_ok = rc == 0
            all_ok = all_ok and svc_ok
            results.append(
                {
                    "slug": spec["slug"],
                    "label": spec["label"],
                    "ok": svc_ok,
                    "unit_path": unit_path.as_posix(),
                    "plist_path": unit_path.as_posix(),
                    "log_path": log_path.as_posix(),
                    "error": err.strip() if not svc_ok else "",
                }
            )
        return {
            "ok": all_ok,
            "action": "install",
            "platform": self._os_family,
            "python_exe": self.resolvePythonExe().as_posix(),
            "services": results,
        }

    def uninstall(self, names: Optional[Iterable[str]] = None) -> Dict[str, Any]:
        """Stop services and remove user-scope units or Windows scripts."""
        if self._os_family == "darwin":
            return self._stampDarwinPayload(self._darwinManager().uninstall(names))
        root_err = self._rejectIfRoot("uninstall")
        if root_err is not None:
            return root_err
        results: List[Dict[str, Any]] = []
        for spec in self.serviceSpecs(names):
            unit_path: Path = spec["unit_path"]
            if self._os_family == "linux":
                self._run_cmd_fn(["systemctl", "--user", "disable", "--now", spec["unit_name"]])
                removed = unit_path.exists()
                if removed:
                    unit_path.unlink()
                self._run_cmd_fn(["systemctl", "--user", "daemon-reload"])
            else:
                pid_path: Path = spec["pid_path"]
                pid = self._readWindowsPid(pid_path)
                if pid is not None:
                    self._run_cmd_fn(["taskkill", "/PID", str(pid), "/T", "/F"])
                removed = False
                for p in (unit_path, spec["cmd_path"], pid_path):
                    if p.exists():
                        p.unlink()
                        removed = True
            results.append(
                {
                    "slug": spec["slug"],
                    "label": spec["label"],
                    "ok": True,
                    "unit_path": unit_path.as_posix(),
                    "plist_path": unit_path.as_posix(),
                    "log_path": spec["log_path"].as_posix(),
                    "unit_removed": removed,
                }
            )
        return {"ok": True, "action": "uninstall", "platform": self._os_family, "services": results}

    def _runUnitLifecycle(
        self, action: str, names: Optional[Iterable[str]] = None
    ) -> Dict[str, Any]:
        """Run start, stop, or restart across linux or windows services."""
        root_err = self._rejectIfRoot(action)
        if root_err is not None:
            return root_err
        results: List[Dict[str, Any]] = []
        all_ok = True
        for spec in self.serviceSpecs(names):
            unit_path: Path = spec["unit_path"]
            rc, err = 0, ""
            if self._os_family == "linux":
                if action == "start" and not unit_path.is_file():
                    rc, err = 1, f"Missing unit: {unit_path.as_posix()}"
                else:
                    rc, _out, err = self._run_cmd_fn(
                        ["systemctl", "--user", action, spec["unit_name"]]
                    )
            else:
                pid_path: Path = spec["pid_path"]
                if action in ("stop", "restart"):
                    pid = self._readWindowsPid(pid_path)
                    if pid is not None:
                        self._run_cmd_fn(["taskkill", "/PID", str(pid), "/T", "/F"])
                    if pid_path.exists():
                        pid_path.unlink()
                if action in ("start", "restart"):
                    if not unit_path.is_file():
                        rc, err = 1, f"Missing script: {unit_path.as_posix()}"
                    else:
                        rc, _out, err = self._run_cmd_fn(
                            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", unit_path.as_posix()]
                        )
            svc_ok = rc == 0 or action == "stop"
            all_ok = all_ok and svc_ok
            results.append(
                {
                    "slug": spec["slug"],
                    "label": spec["label"],
                    "ok": svc_ok,
                    "unit_path": unit_path.as_posix(),
                    "plist_path": unit_path.as_posix(),
                    "log_path": spec["log_path"].as_posix(),
                    "error": err.strip() if not svc_ok else "",
                }
            )
        return {"ok": all_ok, "action": action, "platform": self._os_family, "services": results}

    def start(self, names: Optional[Iterable[str]] = None) -> Dict[str, Any]:
        """Start installed user-scope services for the active OS."""
        if self._os_family == "darwin":
            return self._stampDarwinPayload(self._darwinManager().start(names))
        return self._runUnitLifecycle("start", names)

    def stop(self, names: Optional[Iterable[str]] = None) -> Dict[str, Any]:
        """Stop running user-scope services while keeping installed units."""
        if self._os_family == "darwin":
            return self._stampDarwinPayload(self._darwinManager().stop(names))
        return self._runUnitLifecycle("stop", names)

    def restart(self, names: Optional[Iterable[str]] = None) -> Dict[str, Any]:
        """Restart user-scope services immediately for the active OS."""
        if self._os_family == "darwin":
            return self._stampDarwinPayload(self._darwinManager().restart(names))
        return self._runUnitLifecycle("restart", names)

    def status(self, names: Optional[Iterable[str]] = None) -> Dict[str, Any]:
        """Probe OS supervisor state, HTTP health, freshness, and watchdog blocks."""
        if self._os_family == "darwin":
            return self._stampDarwinPayload(self._darwinManager().status(names))
        entries: List[Dict[str, Any]] = []
        all_healthy = True
        for spec in self.serviceSpecs(names):
            unit_path: Path = spec["unit_path"]
            proc_info = (
                self._probeLinuxUnit(spec["unit_name"])
                if self._os_family == "linux"
                else self._probeWindowsProcess(spec["pid_path"])
            )
            http_info = self._probeHttpHealth(
                spec["host"], spec["port"], spec["health_routes"]
            )
            running = bool(
                proc_info["pid"] is not None
                or proc_info["state"] == "running"
                or http_info["http_ok"]
            )
            payload = http_info["payload"]
            freshness, code_fresh, latest_ns, ref_ns = (
                ServiceDiagnosticReporter.evaluateCodeFreshness(
                    spec=spec,
                    is_online=running and http_info["http_ok"],
                    http_payload=payload,
                    pid=proc_info["pid"],
                    clock_fn=self._clock_fn,
                    run_cmd_fn=self._run_cmd_fn,
                )
            )
            wd_obj = payload.get("watchdog") if isinstance(payload, Mapping) else None
            raw_blocked = wd_obj.get("reload_blocked_reason") if isinstance(wd_obj, Mapping) else None
            blocked_reason = str(raw_blocked).strip() if raw_blocked not in (None, "") else None
            svc_ok = bool(
                running and http_info["http_ok"] and code_fresh and blocked_reason is None
            )
            all_healthy = all_healthy and svc_ok
            entries.append(
                {
                    "slug": spec["slug"],
                    "label": spec["label"],
                    "platform": self._os_family,
                    "host": spec["host"],
                    "port": spec["port"],
                    "installed": unit_path.is_file(),
                    "unit_path": unit_path.as_posix(),
                    "plist_path": unit_path.as_posix(),
                    "log_path": spec["log_path"].as_posix(),
                    "loaded": proc_info["loaded"],
                    "state": proc_info["state"],
                    "pid": proc_info["pid"],
                    "child_pid": None,
                    "last_exit": proc_info["last_exit"],
                    "http_ok": http_info["http_ok"],
                    "http_code": http_info["http_code"],
                    "http_route": http_info["http_route"],
                    "freshness": freshness,
                    "code_fresh": code_fresh,
                    "latest_code_mtime_ns": latest_ns,
                    "daemon_ref_mtime_ns": ref_ns,
                    "reload_blocked_reason": blocked_reason,
                    "healthy": svc_ok,
                }
            )
        return {
            "ok": all_healthy,
            "action": "status",
            "platform": self._os_family,
            "services": entries,
        }

    def readLogs(
        self,
        names: Optional[Iterable[str]] = None,
        max_lines: int = DaemonLogRotator.DEFAULT_TAIL_LINES,
    ) -> Dict[str, Any]:
        """Return bounded log tails and explicit file paths across OSes."""
        if self._os_family == "darwin":
            return self._stampDarwinPayload(self._darwinManager().readLogs(names, max_lines=max_lines))
        logs: List[Dict[str, Any]] = []
        for spec in self.serviceSpecs(names):
            log_path: Path = spec["log_path"]
            exists = log_path.is_file()
            tail = DaemonLogRotator(log_path).readTail(max_lines=max_lines) if exists else ""
            logs.append(
                {
                    "slug": spec["slug"],
                    "label": spec["label"],
                    "log_path": log_path.as_posix(),
                    "exists": exists,
                    "size_bytes": int(log_path.stat().st_size) if exists else 0,
                    "tail": tail,
                }
            )
        return {"ok": True, "action": "logs", "platform": self._os_family, "services": logs}
