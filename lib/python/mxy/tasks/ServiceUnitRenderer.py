"""Pure cross-OS service catalog and unit/script renderer for bridges."""

import os
import plistlib
import shlex
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence

from .DaemonLogRotator import DaemonLogRotator
from .OsPlatformAdapter import OsPlatformAdapter
from .ServiceDiagnosticReporter import ServiceDiagnosticReporter


class ServiceUnitRenderer:
    """Renders macOS plists, Linux systemd --user units, and Windows scripts."""

    LABEL_PREFIX: str = "com.metaxy."
    UNIT_PREFIX: str = "metaxy-"
    GEMX_SLUG: str = "chatx-bridge"
    AUDIOX_SLUG: str = "audio-bridge"
    DEFAULT_HOST: str = "127.0.0.1"
    GEMX_PORT: int = 8766
    AUDIOX_PORT: int = 8765
    DEFAULT_MAX_OPEN_FILES: int = 24576
    DEFAULT_PATH_ENV: str = (
        "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
    )

    @classmethod
    def normalizePlatform(cls, raw_platform: str) -> str:
        """Map OsPlatformAdapter family tokens onto darwin, linux, or windows."""
        family = OsPlatformAdapter.normalize_os_family(raw_platform)
        if family in ("darwin", "macos"):
            return "darwin"
        if family == "windows":
            return "windows"
        return "linux"

    @classmethod
    def defaultUnitsDir(
        cls, os_family: str, home_dir: Optional[Path] = None
    ) -> Path:
        """Return default user-scope service unit directory for os_family."""
        family = cls.normalizePlatform(os_family)
        home = (
            Path(home_dir).expanduser()
            if home_dir is not None
            else Path.home().expanduser()
        )
        if family == "darwin":
            return home / "Library" / "LaunchAgents"
        if family == "windows":
            return home / "AppData" / "Local" / "MetaClaw" / "services"
        return home / ".config" / "systemd" / "user"

    @classmethod
    def resolvePythonExe(
        cls,
        projects_root: Path,
        explicit_python: Optional[Path] = None,
        os_family: Optional[str] = None,
    ) -> Path:
        """Locate workspace virtualenv Python without stripping symlinks."""
        if explicit_python is not None:
            return Path(os.path.abspath(str(explicit_python.expanduser())))
        family = cls.normalizePlatform(os_family or sys.platform)
        rel_cands = (
            (Path(".venv") / "Scripts" / "python.exe", Path("venv") / "Scripts" / "python.exe")
            if family == "windows"
            else (Path(".venv") / "bin" / "python3", Path("venv") / "bin" / "python3")
        )
        roots = (projects_root, projects_root.parent, projects_root.parent.parent)
        for base in roots:
            for rel in rel_cands:
                abs_cand = Path(os.path.abspath(str(base / rel)))
                if abs_cand.is_file() and (
                    family == "windows" or os.access(abs_cand, os.X_OK)
                ):
                    return abs_cand
        return Path(os.path.abspath(sys.executable))

    @classmethod
    def _unitPaths(
        cls, units_dir: Path, slug: str, family: str
    ) -> Dict[str, Any]:
        """Compute canonical label, unit name, and file paths for one slug."""
        label = f"{cls.LABEL_PREFIX}{slug}"
        if family == "darwin":
            unit_name = f"{label}.plist"
            unit_path = units_dir / unit_name
            return {"label": label, "unit_name": unit_name, "unit_path": unit_path}
        if family == "windows":
            stem = f"{cls.UNIT_PREFIX}{slug}"
            return {
                "label": label,
                "unit_name": f"{stem}.ps1",
                "unit_path": units_dir / f"{stem}.ps1",
                "cmd_path": units_dir / f"{stem}.cmd",
                "pid_path": units_dir / f"{stem}.pid",
            }
        unit_name = f"{cls.UNIT_PREFIX}{slug}.service"
        return {
            "label": label,
            "unit_name": unit_name,
            "unit_path": units_dir / unit_name,
        }

    @classmethod
    def buildServiceCatalog(
        cls,
        projects_root: Path,
        units_dir: Path,
        logs_dir: Optional[Path] = None,
        python_exe: Optional[Path] = None,
        default_project: str = "hcip",
        os_family: str = "darwin",
    ) -> Dict[str, Dict[str, Any]]:
        """Assemble canonical cross-OS specs for gemx-bridge and audiox-bridge."""
        root = Path(projects_root).expanduser().resolve()
        family = cls.normalizePlatform(os_family)
        eff_logs = (
            Path(logs_dir).expanduser().resolve()
            if logs_dir is not None
            else DaemonLogRotator.defaultLogsDir(root)
        )
        py_exe = cls.resolvePythonExe(root, python_exe, family).as_posix()
        gemx_script = (root / "tasks" / "bin" / "chatx_bridge.py").as_posix()
        svc_script = (root / "tasks" / "bin" / "mxy_services.py").as_posix()
        audiox_script = root / "audio" / "bin" / "prep_interview_audio.py"
        proj = str(default_project or "hcip").strip() or "hcip"

        gemx_meta = cls._unitPaths(units_dir, cls.GEMX_SLUG, family)
        gemx_log = eff_logs / f"{cls.GEMX_SLUG}.log"
        audiox_meta = cls._unitPaths(units_dir, cls.AUDIOX_SLUG, family)
        audiox_log = eff_logs / f"{cls.AUDIOX_SLUG}.log"

        return {
            cls.GEMX_SLUG: {
                **gemx_meta,
                "slug": cls.GEMX_SLUG,
                "platform": family,
                "host": cls.DEFAULT_HOST,
                "port": cls.GEMX_PORT,
                "plist_path": gemx_meta["unit_path"],
                "log_path": gemx_log,
                "health_routes": ("/status", "/ping"),
                "program_args": [
                    py_exe, gemx_script, "--projects-root", root.as_posix(),
                    "--project", proj, "--host", cls.DEFAULT_HOST,
                    "--port", str(cls.GEMX_PORT), "--serve", "--watch-code",
                    "--log-file", gemx_log.as_posix(),
                ],
                "watch_paths": [
                    root / "tasks" / "lib", root / "core" / "lib", Path(gemx_script),
                ],
            },
            cls.AUDIOX_SLUG: {
                **audiox_meta,
                "slug": cls.AUDIOX_SLUG,
                "platform": family,
                "host": cls.DEFAULT_HOST,
                "port": cls.AUDIOX_PORT,
                "plist_path": audiox_meta["unit_path"],
                "log_path": audiox_log,
                "state_path": ServiceDiagnosticReporter.defaultStatePath(audiox_log),
                "health_routes": ("/status", "/ping"),
                "program_args": [
                    py_exe, svc_script, "--projects-root", root.as_posix(),
                    "supervise-audio", "--project", proj,
                    "--host", cls.DEFAULT_HOST, "--port", str(cls.AUDIOX_PORT),
                    "--log-file", audiox_log.as_posix(),
                ],
                "watch_paths": [
                    root / "audio" / "lib", root / "core" / "lib",
                    audiox_script, Path(svc_script),
                ],
            },
        }

    @classmethod
    def resolveServiceSpecs(
        cls,
        catalog: Mapping[str, Dict[str, Any]],
        names: Optional[Iterable[str]] = None,
    ) -> List[Dict[str, Any]]:
        """Resolve service names or aliases into ordered catalog spec dicts."""
        ordered = [s for s in (cls.GEMX_SLUG, cls.AUDIOX_SLUG) if s in catalog]
        if names is None:
            return [catalog[s] for s in ordered]
        requested = [str(n).strip() for n in names if str(n).strip()]
        if not requested or "all" in {r.lower() for r in requested}:
            return [catalog[s] for s in ordered]

        aliases: Dict[str, str] = {
            "chatx": cls.GEMX_SLUG, "mchatx": cls.GEMX_SLUG, "gemx": cls.GEMX_SLUG,
            cls.GEMX_SLUG: cls.GEMX_SLUG,
            f"{cls.LABEL_PREFIX}{cls.GEMX_SLUG}": cls.GEMX_SLUG,
            f"{cls.UNIT_PREFIX}{cls.GEMX_SLUG}.service": cls.GEMX_SLUG,
            "audio": cls.AUDIOX_SLUG, "maudio": cls.AUDIOX_SLUG, "audiox": cls.AUDIOX_SLUG,
            cls.AUDIOX_SLUG: cls.AUDIOX_SLUG,
            f"{cls.LABEL_PREFIX}{cls.AUDIOX_SLUG}": cls.AUDIOX_SLUG,
            f"{cls.UNIT_PREFIX}{cls.AUDIOX_SLUG}.service": cls.AUDIOX_SLUG,
        }
        resolved: List[Dict[str, Any]] = []
        seen: set[str] = set()
        for raw in requested:
            slug = aliases.get(raw.lower())
            if slug is None or slug not in catalog:
                raise ValueError(f"Unknown MetaClaw service: {raw!r}")
            if slug not in seen:
                seen.add(slug)
                resolved.append(catalog[slug])
        return resolved

    @classmethod
    def renderLaunchdPlist(
        cls, spec: Mapping[str, Any], projects_root: Path
    ) -> Dict[str, Any]:
        """Construct macOS LaunchAgent plist dictionary for spec."""
        log_posix = Path(spec["log_path"]).as_posix()
        root_posix = Path(projects_root).expanduser().resolve().as_posix()
        fd_limits = {"NumberOfFiles": cls.DEFAULT_MAX_OPEN_FILES}
        return {
            "Label": spec["label"],
            "ProgramArguments": list(spec["program_args"]),
            "WorkingDirectory": root_posix,
            "RunAtLoad": True,
            "KeepAlive": True,
            "ThrottleInterval": 3,
            "ProcessType": "Interactive",
            "SoftResourceLimits": dict(fd_limits),
            "HardResourceLimits": dict(fd_limits),
            "StandardOutPath": log_posix,
            "StandardErrorPath": log_posix,
            "EnvironmentVariables": {
                "PATH": cls.DEFAULT_PATH_ENV,
                "PYTHONUNBUFFERED": "1",
                "WMC_LAUNCHD_SERVICE": "1",
                "WMC_PROJECTS_ROOT": root_posix,
                "WMC_DAEMON_LOG_FILE": log_posix,
            },
        }

    @classmethod
    def renderLaunchdXml(
        cls, spec: Mapping[str, Any], projects_root: Path
    ) -> str:
        """Serialize macOS LaunchAgent plist dictionary into XML text."""
        payload = cls.renderLaunchdPlist(spec, projects_root)
        return plistlib.dumps(payload, fmt=plistlib.FMT_XML, sort_keys=True).decode("utf-8")

    @classmethod
    def renderSystemdUnit(
        cls, spec: Mapping[str, Any], projects_root: Path
    ) -> str:
        """Render a Linux systemd --user .service unit file for spec."""
        root_posix = Path(projects_root).expanduser().resolve().as_posix()
        log_posix = Path(spec["log_path"]).as_posix()
        exec_start = " ".join(shlex.quote(str(a)) for a in spec["program_args"])
        lines = [
            "[Unit]",
            f"Description=MetaClaw {spec['slug']} user bridge",
            "After=network.target",
            "",
            "[Service]",
            "Type=simple",
            f"WorkingDirectory={root_posix}",
            f"ExecStart={exec_start}",
            "Restart=on-failure",
            "RestartSec=3",
            f"LimitNOFILE={cls.DEFAULT_MAX_OPEN_FILES}",
            f"StandardOutput=append:{log_posix}",
            f"StandardError=append:{log_posix}",
            'Environment="PYTHONUNBUFFERED=1"',
            'Environment="WMC_SYSTEMD_SERVICE=1"',
            f'Environment="WMC_PROJECTS_ROOT={root_posix}"',
            f'Environment="WMC_DAEMON_LOG_FILE={log_posix}"',
            "",
            "[Install]",
            "WantedBy=default.target",
            "",
        ]
        return "\n".join(lines)

    @classmethod
    def renderWindowsScripts(
        cls, spec: Mapping[str, Any], projects_root: Path
    ) -> Dict[str, str]:
        """Render user-scope Windows PowerShell and CMD supervisor scripts."""
        root_str = Path(projects_root).expanduser().resolve().as_posix()
        log_str = Path(spec["log_path"]).as_posix()
        pid_str = Path(spec.get("pid_path") or Path(spec["unit_path"]).with_suffix(".pid")).as_posix()
        args: Sequence[str] = list(spec["program_args"])
        exe = str(args[0]) if args else "python.exe"
        ps_args = ", ".join("'" + str(a).replace("'", "''") + "'" for a in args[1:])
        ps1 = "\n".join(
            [
                "$ErrorActionPreference = 'Stop'",
                "$env:PYTHONUNBUFFERED = '1'",
                "$env:WMC_WINDOWS_SERVICE = '1'",
                f"$env:WMC_PROJECTS_ROOT = '{root_str}'",
                f"$env:WMC_DAEMON_LOG_FILE = '{log_str}'",
                f"$exe = '{exe}'",
                f"$argList = @({ps_args})",
                (
                    f"$proc = Start-Process -FilePath $exe -ArgumentList $argList "
                    f"-WorkingDirectory '{root_str}' -WindowStyle Hidden "
                    f"-RedirectStandardOutput '{log_str}' "
                    f"-RedirectStandardError '{log_str}' -PassThru"
                ),
                f"Set-Content -Path '{pid_str}' -Value $proc.Id -Encoding Ascii",
                "Write-Output $proc.Id",
                "",
            ]
        )
        unit_ps1 = Path(spec["unit_path"]).as_posix()
        cmd = "\n".join(
            [
                "@echo off",
                f'powershell.exe -NoProfile -ExecutionPolicy Bypass -File "{unit_ps1}"',
                "",
            ]
        )
        return {"ps1": ps1, "cmd": cmd}
