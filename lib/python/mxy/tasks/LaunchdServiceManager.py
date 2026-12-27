"""User-level macOS launchd LaunchAgent manager for MetaClaw HTTP bridges."""

"""User-level macOS launchd LaunchAgent manager for MetaClaw HTTP bridges."""

import json
import os
import plistlib
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

_COMMON_LIB_PYTHON = Path(__file__).resolve().parents[5] / "core" / "lib" / "python"
if _COMMON_LIB_PYTHON.is_dir() and str(_COMMON_LIB_PYTHON) not in sys.path:
    sys.path.insert(0, str(_COMMON_LIB_PYTHON))

from mxy.core import workspace  # AtomicFileWriter  # noqa: E402

from .DaemonLogRotator import DaemonLogRotator  # noqa: E402
from .ServiceDiagnosticReporter import ServiceDiagnosticReporter  # noqa: E402

CmdResult = Tuple[int, str, str]
HttpResult = Tuple[int, str]


class LaunchdServiceManager:
    """Installs, controls, and probes macOS LaunchAgents for workspace bridges."""

    LABEL_PREFIX: str = "com.metaxy."
    GEMX_SLUG: str = "chatx-bridge"
    AUDIOX_SLUG: str = "audio-bridge"
    DEFAULT_HOST: str = "127.0.0.1"
    GEMX_PORT: int = 8766
    AUDIOX_PORT: int = 8765
    DEFAULT_MAX_OPEN_FILES: int = 24576
    BOOTOUT_POLL_DELAYS_SEC: Tuple[float, ...] = (
        0.02, 0.04, 0.06, 0.08, 0.10, 0.15, 0.15, 0.20, 0.20,
    )
    DEFAULT_PATH_ENV: str = (
        "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
    )
    _PID_RE = re.compile(r"^\s*pid\s*=\s*(\d+)\b", re.MULTILINE)
    _STATE_RE = re.compile(r"^\s*state\s*=\s*([^\r\n]+)", re.MULTILINE)
    _LAST_EXIT_RE = re.compile(
        r"^\s*last exit code\s*=\s*(-?\d+|\([^\r\n]+\))", re.MULTILINE
    )

    def __init__(
        self,
        projects_root: Path,
        launch_agents_dir: Optional[Path] = None,
        logs_dir: Optional[Path] = None,
        python_exe: Optional[Path] = None,
        default_project: str = "hcip",
        run_cmd_fn: Optional[Callable[[Sequence[str]], CmdResult]] = None,
        http_get_fn: Optional[Callable[[str, float], HttpResult]] = None,
        clock_fn: Callable[[], float] = time.time,
        uid_fn: Callable[[], int] = os.getuid,
        euid_fn: Optional[Callable[[], int]] = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        """Initialize workspace anchors and injectable OS/network seams."""
        self._projects_root = Path(projects_root).expanduser().resolve()
        if launch_agents_dir is not None:
            self._agents_dir = Path(launch_agents_dir).expanduser().resolve()
        else:
            self._agents_dir = (
                Path.home() / "Library" / "LaunchAgents"
            ).expanduser()
        if logs_dir is not None:
            self._logs_dir = Path(logs_dir).expanduser().resolve()
        else:
            self._logs_dir = DaemonLogRotator.defaultLogsDir(self._projects_root)
        self._explicit_python = Path(python_exe) if python_exe is not None else None
        self._default_project = str(default_project or "hcip").strip() or "hcip"
        self._run_cmd_fn = (
            run_cmd_fn if run_cmd_fn is not None else self._defaultRunCmd
        )
        self._http_get_fn = (
            http_get_fn if http_get_fn is not None else self._defaultHttpGet
        )
        self._clock_fn = clock_fn
        self._uid_fn = uid_fn
        default_euid = (
            os.geteuid
            if (uid_fn is os.getuid and hasattr(os, "geteuid"))
            else uid_fn
        )
        self._euid_fn: Callable[[], int] = (
            euid_fn if euid_fn is not None else default_euid
        )
        self._sleep_fn = sleep_fn

    @staticmethod
    def _defaultRunCmd(cmd: Sequence[str]) -> CmdResult:
        """Execute a subprocess command without shell interpolation."""
        proc = subprocess.run(
            [str(part) for part in cmd],
            capture_output=True,
            text=True,
            timeout=15.0,
            check=False,
        )
        return int(proc.returncode), proc.stdout or "", proc.stderr or ""

    @staticmethod
    def _defaultHttpGet(url: str, timeout_sec: float) -> HttpResult:
        """Perform a bounded localhost HTTP GET and return (status, body)."""
        try:
            with urllib.request.urlopen(url, timeout=timeout_sec) as resp:
                body = resp.read().decode("utf-8", errors="replace")
                return int(resp.status), body
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
            return int(exc.code), raw
        except (OSError, urllib.error.URLError) as exc:
            return 0, str(exc)

    def _guiDomain(self) -> str:
        """Return launchd GUI user domain target string gui/<uid>."""
        return f"gui/{int(self._uid_fn())}"

    def _serviceTarget(self, label: str) -> str:
        """Return qualified launchctl service target gui/<uid>/<label>."""
        return f"{self._guiDomain()}/{label}"

    def resolvePythonExe(self) -> Path:
        """Locate PROJECTS_ROOT virtualenv Python without stripping symlinks."""
        if self._explicit_python is not None:
            return Path(os.path.abspath(str(self._explicit_python.expanduser())))
        candidates = [
            self._projects_root / ".venv" / "bin" / "python3",
            self._projects_root / "venv" / "bin" / "python3",
            self._projects_root.parent / ".venv" / "bin" / "python3",
            self._projects_root.parent.parent / ".venv" / "bin" / "python3",
        ]
        for cand in candidates:
            abs_cand = Path(os.path.abspath(str(cand)))
            if abs_cand.is_file() and os.access(abs_cand, os.X_OK):
                return abs_cand
        return Path(os.path.abspath(sys.executable))

    def _buildCatalog(self) -> Dict[str, Dict[str, Any]]:
        """Assemble canonical descriptors for gemx-bridge and audiox-bridge."""
        py_exe = self.resolvePythonExe().as_posix()
        gemx_script = (
            self._projects_root / "tasks" / "bin" / "chatx_bridge.py"
        ).as_posix()
        services_script = (
            self._projects_root / "tasks" / "bin" / "mxy_services.py"
        ).as_posix()
        audiox_script = self._projects_root / "audio" / "bin" / "prep_interview_audio.py"

        gemx_label = f"{self.LABEL_PREFIX}{self.GEMX_SLUG}"
        gemx_log = self._logs_dir / f"{self.GEMX_SLUG}.log"
        gemx_plist = self._agents_dir / f"{gemx_label}.plist"

        audiox_label = f"{self.LABEL_PREFIX}{self.AUDIOX_SLUG}"
        audiox_log = self._logs_dir / f"{self.AUDIOX_SLUG}.log"
        audiox_plist = self._agents_dir / f"{audiox_label}.plist"

        return {
            self.GEMX_SLUG: {
                "slug": self.GEMX_SLUG,
                "label": gemx_label,
                "host": self.DEFAULT_HOST,
                "port": self.GEMX_PORT,
                "plist_path": gemx_plist,
                "log_path": gemx_log,
                "health_routes": ("/status", "/ping"),
                "program_args": [
                    py_exe,
                    gemx_script,
                    "--projects-root",
                    self._projects_root.as_posix(),
                    "--project",
                    self._default_project,
                    "--host",
                    self.DEFAULT_HOST,
                    "--port",
                    str(self.GEMX_PORT),
                    "--serve",
                    "--watch-code",
                    "--log-file",
                    gemx_log.as_posix(),
                ],
                "watch_paths": [
                    self._projects_root / "tasks" / "lib",
                    self._projects_root / "core" / "lib",
                    Path(gemx_script),
                ],
            },
            self.AUDIOX_SLUG: {
                "slug": self.AUDIOX_SLUG,
                "label": audiox_label,
                "host": self.DEFAULT_HOST,
                "port": self.AUDIOX_PORT,
                "plist_path": audiox_plist,
                "log_path": audiox_log,
                "state_path": ServiceDiagnosticReporter.defaultStatePath(audiox_log),
                "health_routes": ("/status", "/ping"),
                "program_args": [
                    py_exe,
                    services_script,
                    "--projects-root",
                    self._projects_root.as_posix(),
                    "supervise-audio",
                    "--project",
                    self._default_project,
                    "--host",
                    self.DEFAULT_HOST,
                    "--port",
                    str(self.AUDIOX_PORT),
                    "--log-file",
                    audiox_log.as_posix(),
                ],
                "watch_paths": [
                    self._projects_root / "audio" / "lib",
                    self._projects_root / "core" / "lib",
                    audiox_script,
                    Path(services_script),
                ],
            },
        }

    def serviceSpecs(
        self, names: Optional[Iterable[str]] = None
    ) -> List[Dict[str, Any]]:
        """Resolve requested service names or aliases into ordered spec dicts."""
        catalog = self._buildCatalog()
        ordered_slugs = [self.GEMX_SLUG, self.AUDIOX_SLUG]
        if names is None:
            return [catalog[s] for s in ordered_slugs]
        requested = [str(n).strip() for n in names if str(n).strip()]
        if not requested or "all" in {r.lower() for r in requested}:
            return [catalog[s] for s in ordered_slugs]

        alias_to_slug = {
            "chatx": self.GEMX_SLUG, "mchatx": self.GEMX_SLUG, "gemx": self.GEMX_SLUG,
            self.GEMX_SLUG: self.GEMX_SLUG,
            f"{self.LABEL_PREFIX}{self.GEMX_SLUG}": self.GEMX_SLUG,
            "audio": self.AUDIOX_SLUG, "maudio": self.AUDIOX_SLUG, "audiox": self.AUDIOX_SLUG,
            self.AUDIOX_SLUG: self.AUDIOX_SLUG,
            f"{self.LABEL_PREFIX}{self.AUDIOX_SLUG}": self.AUDIOX_SLUG,
        }
        resolved: List[Dict[str, Any]] = []
        seen: set[str] = set()
        for raw in requested:
            slug = alias_to_slug.get(raw.lower())
            if slug is None:
                raise ValueError(f"Unknown MetaClaw launchd service: {raw!r}")
            if slug not in seen:
                seen.add(slug)
                resolved.append(catalog[slug])
        return resolved

    def buildPlist(self, service_name: str) -> Dict[str, Any]:
        """Construct macOS LaunchAgent plist payload for a single service."""
        spec = self.serviceSpecs([service_name])[0]
        log_posix = spec["log_path"].as_posix()
        fd_limits = {"NumberOfFiles": self.DEFAULT_MAX_OPEN_FILES}
        return {
            "Label": spec["label"],
            "ProgramArguments": list(spec["program_args"]),
            "WorkingDirectory": self._projects_root.as_posix(),
            "RunAtLoad": True,
            "KeepAlive": True,
            "ThrottleInterval": 3,
            "ProcessType": "Interactive",
            "SoftResourceLimits": dict(fd_limits),
            "HardResourceLimits": dict(fd_limits),
            "StandardOutPath": log_posix,
            "StandardErrorPath": log_posix,
            "EnvironmentVariables": {
                "PATH": self.DEFAULT_PATH_ENV,
                "PYTHONUNBUFFERED": "1",
                "WMC_LAUNCHD_SERVICE": "1",
                "WMC_PROJECTS_ROOT": self._projects_root.as_posix(),
                "WMC_DAEMON_LOG_FILE": log_posix,
            },
        }

    @staticmethod
    def _writePlistAtomic(plist_path: Path, payload: Dict[str, Any]) -> None:
        """Serialize XML plist and persist atomically via AtomicFileWriter."""
        plist_path.parent.mkdir(parents=True, exist_ok=True)
        xml_bytes = plistlib.dumps(payload, fmt=plistlib.FMT_XML, sort_keys=True)
        xml_text = xml_bytes.decode("utf-8")
        afw = workspace.AtomicFileWriter
        if hasattr(afw, "writeText"):
            afw.writeText(plist_path, xml_text)
        elif hasattr(afw, "write_text_atomic"):
            afw.write_text_atomic(plist_path, xml_text)
        else:
            tmp_path = plist_path.with_suffix(".plist.tmp")
            tmp_path.write_bytes(xml_bytes)
            os.replace(tmp_path, plist_path)

    def _isLoadedInLaunchd(self, label: str) -> Tuple[bool, str]:
        """Return (is_loaded, raw_stdout) from launchctl print gui/<uid>/<lbl>."""
        rc, out, err = self._run_cmd_fn(
            ["launchctl", "print", self._serviceTarget(label)]
        )
        combined = out if out.strip() else err
        return rc == 0, combined

    def _rejectIfRoot(self, action: str) -> Optional[Dict[str, Any]]:
        """Refuse LaunchAgent mutations when invoked under root or sudo."""
        if int(self._euid_fn()) != 0 and int(self._uid_fn()) != 0:
            return None
        resp: Dict[str, Any] = {
            "ok": False,
            "action": action,
            "error": (
                "Refusing to manage user LaunchAgents as root/sudo (euid=0); "
                "run without sudo as your normal macOS user."
            ),
            "services": [],
        }
        if action == "install":
            resp["python_exe"] = self.resolvePythonExe().as_posix()
        return resp

    def _bootoutAndWaitUnloaded(self, label: str) -> Tuple[int, str, bool]:
        """Boot out label and poll launchctl print until unloaded."""
        b_rc, _b_out, b_err = self._run_cmd_fn(
            ["launchctl", "bootout", self._serviceTarget(label)]
        )
        low_err = (b_err or "").lower()
        if (
            b_rc in (3, 113)
            or "no such process" in low_err
            or "could not find" in low_err
        ):
            return b_rc, b_err, True
        for delay_sec in (0.0, *self.BOOTOUT_POLL_DELAYS_SEC):
            if delay_sec > 0.0:
                self._sleep_fn(delay_sec)
            loaded, raw_print = self._isLoadedInLaunchd(label)
            if not loaded or not raw_print.strip():
                return b_rc, b_err, True
        return b_rc, b_err, False

    def install(
        self, names: Optional[Iterable[str]] = None
    ) -> Dict[str, Any]:
        """Write LaunchAgent plists, prepare bounded logs, and bootstrap jobs."""
        root_err = self._rejectIfRoot("install")
        if root_err is not None:
            return root_err
        specs = self.serviceSpecs(names)
        self._agents_dir.mkdir(parents=True, exist_ok=True)
        self._logs_dir.mkdir(parents=True, exist_ok=True)
        domain = self._guiDomain()
        results: List[Dict[str, Any]] = []
        all_ok = True

        for spec in specs:
            plist_path: Path = spec["plist_path"]
            log_path: Path = spec["log_path"]
            label: str = spec["label"]
            target = self._serviceTarget(label)

            if not log_path.exists():
                log_path.write_text("", encoding="utf-8")
            DaemonLogRotator(log_path).rotateIfNeeded()

            plist_dict = self.buildPlist(spec["slug"])
            self._writePlistAtomic(plist_path, plist_dict)

            _bo_rc, _bo_err, unloaded = self._bootoutAndWaitUnloaded(label)
            b_rc, _b_out, b_err = self._run_cmd_fn(
                ["launchctl", "bootstrap", domain, plist_path.as_posix()]
            )
            k_rc, _k_out, k_err = self._run_cmd_fn(
                ["launchctl", "kickstart", "-k", target]
            )
            svc_ok = b_rc == 0 and k_rc == 0
            all_ok = all_ok and svc_ok
            results.append(
                {
                    "slug": spec["slug"],
                    "label": label,
                    "ok": svc_ok,
                    "plist_path": plist_path.as_posix(),
                    "log_path": log_path.as_posix(),
                    "unloaded_before_bootstrap": unloaded,
                    "bootstrap_rc": b_rc,
                    "kickstart_rc": k_rc,
                    "error": (b_err or k_err).strip() if not svc_ok else "",
                }
            )
        return {
            "ok": all_ok,
            "action": "install",
            "python_exe": self.resolvePythonExe().as_posix(),
            "services": results,
        }

    def uninstall(
        self, names: Optional[Iterable[str]] = None
    ) -> Dict[str, Any]:
        """Boot out LaunchAgents from launchd and delete plist files."""
        root_err = self._rejectIfRoot("uninstall")
        if root_err is not None:
            return root_err
        specs = self.serviceSpecs(names)
        results: List[Dict[str, Any]] = []
        for spec in specs:
            plist_path: Path = spec["plist_path"]
            label: str = spec["label"]
            b_rc, _err, unloaded = self._bootoutAndWaitUnloaded(label)
            removed = False
            if plist_path.exists():
                plist_path.unlink()
                removed = True
            results.append(
                {
                    "slug": spec["slug"],
                    "label": label,
                    "ok": True,
                    "plist_path": plist_path.as_posix(),
                    "log_path": spec["log_path"].as_posix(),
                    "bootout_rc": b_rc,
                    "unloaded": unloaded,
                    "plist_removed": removed,
                }
            )
        return {"ok": True, "action": "uninstall", "services": results}

    def start(self, names: Optional[Iterable[str]] = None) -> Dict[str, Any]:
        """Bootstrap unloaded installed LaunchAgents and kickstart execution."""
        root_err = self._rejectIfRoot("start")
        if root_err is not None:
            return root_err
        specs = self.serviceSpecs(names)
        domain = self._guiDomain()
        results: List[Dict[str, Any]] = []
        all_ok = True
        for spec in specs:
            plist_path: Path = spec["plist_path"]
            label: str = spec["label"]
            target = self._serviceTarget(label)
            loaded, _raw = self._isLoadedInLaunchd(label)
            b_rc = 0
            b_err = ""
            if not loaded:
                if not plist_path.is_file():
                    all_ok = False
                    results.append(
                        {
                            "slug": spec["slug"],
                            "label": label,
                            "ok": False,
                            "plist_path": plist_path.as_posix(),
                            "error": f"Missing plist: {plist_path.as_posix()}",
                        }
                    )
                    continue
                b_rc, _b_out, b_err = self._run_cmd_fn(
                    ["launchctl", "bootstrap", domain, plist_path.as_posix()]
                )
            k_rc, _k_out, k_err = self._run_cmd_fn(
                ["launchctl", "kickstart", target]
            )
            svc_ok = b_rc == 0 and k_rc == 0
            all_ok = all_ok and svc_ok
            results.append(
                {
                    "slug": spec["slug"],
                    "label": label,
                    "ok": svc_ok,
                    "plist_path": plist_path.as_posix(),
                    "log_path": spec["log_path"].as_posix(),
                    "error": (b_err or k_err).strip() if not svc_ok else "",
                }
            )
        return {"ok": all_ok, "action": "start", "services": results}

    def stop(self, names: Optional[Iterable[str]] = None) -> Dict[str, Any]:
        """Boot out running LaunchAgents while keeping installed plist files."""
        root_err = self._rejectIfRoot("stop")
        if root_err is not None:
            return root_err
        specs = self.serviceSpecs(names)
        results: List[Dict[str, Any]] = []
        for spec in specs:
            label: str = spec["label"]
            rc, err, unloaded = self._bootoutAndWaitUnloaded(label)
            results.append(
                {
                    "slug": spec["slug"],
                    "label": label,
                    "ok": True,
                    "plist_path": spec["plist_path"].as_posix(),
                    "log_path": spec["log_path"].as_posix(),
                    "bootout_rc": rc,
                    "unloaded": unloaded,
                    "note": err.strip() if rc != 0 else "",
                }
            )
        return {"ok": True, "action": "stop", "services": results}

    def restart(self, names: Optional[Iterable[str]] = None) -> Dict[str, Any]:
        """Force immediate restart via launchctl kickstart -k (or bootstrap)."""
        root_err = self._rejectIfRoot("restart")
        if root_err is not None:
            return root_err
        specs = self.serviceSpecs(names)
        domain = self._guiDomain()
        results: List[Dict[str, Any]] = []
        all_ok = True
        for spec in specs:
            plist_path: Path = spec["plist_path"]
            label: str = spec["label"]
            target = self._serviceTarget(label)
            loaded, _raw = self._isLoadedInLaunchd(label)
            b_rc = 0
            b_err = ""
            if not loaded and plist_path.is_file():
                b_rc, _b_out, b_err = self._run_cmd_fn(
                    ["launchctl", "bootstrap", domain, plist_path.as_posix()]
                )
            k_rc, _k_out, k_err = self._run_cmd_fn(
                ["launchctl", "kickstart", "-k", target]
            )
            svc_ok = b_rc == 0 and k_rc == 0
            all_ok = all_ok and svc_ok
            results.append(
                {
                    "slug": spec["slug"],
                    "label": label,
                    "ok": svc_ok,
                    "plist_path": plist_path.as_posix(),
                    "log_path": spec["log_path"].as_posix(),
                    "error": (b_err or k_err).strip() if not svc_ok else "",
                }
            )
        return {"ok": all_ok, "action": "restart", "services": results}

    @classmethod
    def _parseLaunchctlPrint(cls, loaded: bool, text: str) -> Dict[str, Any]:
        """Extract running state, PID, and last exit status from print output."""
        if not loaded:
            return {
                "loaded": False,
                "state": "not-loaded",
                "pid": None,
                "last_exit": None,
            }
        state_match = cls._STATE_RE.search(text)
        pid_match = cls._PID_RE.search(text)
        exit_match = cls._LAST_EXIT_RE.search(text)
        state = state_match.group(1).strip() if state_match else "loaded"
        pid = int(pid_match.group(1)) if pid_match else None
        last_exit = exit_match.group(1).strip() if exit_match else None
        return {
            "loaded": True,
            "state": state,
            "pid": pid,
            "last_exit": last_exit,
        }

    def _probeHttpHealth(
        self, host: str, port: int, routes: Sequence[str]
    ) -> Dict[str, Any]:
        """Probe /status then /ping on localhost and parse JSON metadata."""
        scheme = "http" + "://"
        last_code = 0
        last_err = ""
        for route in routes:
            url = f"{scheme}{host}:{port}{route}"
            code, raw = self._http_get_fn(url, 2.0)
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

    def _evaluateCodeFreshness(
        self,
        spec: Dict[str, Any],
        is_online: bool,
        http_payload: Dict[str, Any],
        pid: Optional[int] = None,
    ) -> Tuple[str, bool, int, int]:
        """Delegate Python mtime and child watermark freshness evaluation."""
        return ServiceDiagnosticReporter.evaluateCodeFreshness(
            spec=spec,
            is_online=is_online,
            http_payload=http_payload,
            pid=pid,
            clock_fn=self._clock_fn,
            run_cmd_fn=self._run_cmd_fn,
        )

    def status(self, names: Optional[Iterable[str]] = None) -> Dict[str, Any]:
        """Probe launchctl state, HTTP health, freshness, and watchdog blocks."""
        specs = self.serviceSpecs(names)
        entries: List[Dict[str, Any]] = []
        all_healthy = True
        for spec in specs:
            plist_path, log_path = spec["plist_path"], spec["log_path"]
            state_path = spec.get("state_path")
            loaded, print_out = self._isLoadedInLaunchd(spec["label"])
            lctl = self._parseLaunchctlPrint(loaded, print_out)
            http_info = self._probeHttpHealth(
                spec["host"], spec["port"], spec["health_routes"]
            )
            running = bool(
                lctl["pid"] is not None or lctl["state"] == "running" or http_info["http_ok"]
            )
            payload = http_info["payload"]
            freshness, code_fresh, latest_ns, ref_ns = self._evaluateCodeFreshness(
                spec, running and http_info["http_ok"], payload, pid=lctl["pid"]
            )
            child_state = ServiceDiagnosticReporter.readChildState(
                state_path, expected_supervisor_pid=lctl["pid"]
            )
            raw_child = child_state.get("child_pid")
            child_pid = int(raw_child) if isinstance(raw_child, int) and raw_child > 0 else None
            wd_obj = payload.get("watchdog") if isinstance(payload, dict) else None
            raw_blk = wd_obj.get("reload_blocked_reason") if isinstance(wd_obj, dict) else None
            blocked_reason = str(raw_blk).strip() if raw_blk not in (None, "") else None
            svc_ok = bool(
                running and http_info["http_ok"] and code_fresh and blocked_reason is None
            )
            all_healthy = all_healthy and svc_ok
            entries.append(
                {
                    "slug": spec["slug"],
                    "label": spec["label"],
                    "host": spec["host"],
                    "port": spec["port"],
                    "installed": plist_path.is_file(),
                    "plist_path": plist_path.as_posix(),
                    "log_path": log_path.as_posix(),
                    "state_path": state_path.as_posix() if isinstance(state_path, Path) else None,
                    "loaded": lctl["loaded"],
                    "state": lctl["state"],
                    "pid": lctl["pid"],
                    "child_pid": child_pid,
                    "last_exit": lctl["last_exit"],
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
        return {"ok": all_healthy, "action": "status", "services": entries}

    def readLogs(
        self,
        names: Optional[Iterable[str]] = None,
        max_lines: int = DaemonLogRotator.DEFAULT_TAIL_LINES,
    ) -> Dict[str, Any]:
        """Return bounded log tails and explicit file paths for services."""
        specs = self.serviceSpecs(names)
        logs: List[Dict[str, Any]] = []
        for spec in specs:
            log_path: Path = spec["log_path"]
            rotator = DaemonLogRotator(log_path)
            exists = log_path.is_file()
            size_b = int(log_path.stat().st_size) if exists else 0
            tail = rotator.readTail(max_lines=max_lines) if exists else ""
            logs.append(
                {
                    "slug": spec["slug"],
                    "label": spec["label"],
                    "log_path": log_path.as_posix(),
                    "exists": exists,
                    "size_bytes": size_b,
                    "tail": tail,
                }
            )
        return {"ok": True, "action": "logs", "services": logs}
