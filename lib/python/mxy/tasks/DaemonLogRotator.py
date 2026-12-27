"""Bounded copy-truncate log rotation and idle inspection for bridge daemons."""

import os
import sys
import time
from pathlib import Path
from typing import Any, Callable, List, Mapping, Optional, Sequence

from .BridgeConcurrencyCoordinator import BridgeConcurrencyCoordinator


class DaemonLogRotator:
    """Manages size-bounded daemon logs, launchd detection, and idle checks."""

    DEFAULT_MAX_BYTES: int = 5 * 1024 * 1024
    DEFAULT_BACKUP_COUNT: int = 3
    DEFAULT_TAIL_LINES: int = 80
    DEFAULT_TAIL_MAX_BYTES: int = 65536
    COPY_CHUNK_BYTES: int = 65536
    DEFAULT_POST_INGEST_GRACE_SEC: float = 5.0
    LAUNCHD_ENV_FLAG: str = "WMC_LAUNCHD_SERVICE"
    LAUNCHD_LABEL_PREFIX: str = "com.metaxy."

    def __init__(
        self,
        log_path: Path,
        max_bytes: int = DEFAULT_MAX_BYTES,
        backup_count: int = DEFAULT_BACKUP_COUNT,
    ) -> None:
        """Configure target log path, byte ceiling, and backup retention."""
        self._log_path = Path(log_path).expanduser().resolve()
        self._max_bytes = max(256, int(max_bytes))
        self._backup_count = max(1, int(backup_count))

    def logPath(self) -> Path:
        """Return canonical resolved path to the active log file."""
        return self._log_path

    def backupPaths(self) -> List[Path]:
        """Return ordered backup paths from .1 through .backup_count."""
        base = self._log_path.as_posix()
        return [Path(f"{base}.{idx}") for idx in range(1, self._backup_count + 1)]

    @classmethod
    def _copyFile(cls, src: Path, dst: Path) -> None:
        """Stream binary contents from src into dst in bounded chunks."""
        dst.parent.mkdir(parents=True, exist_ok=True)
        with src.open("rb") as reader, dst.open("wb") as writer:
            while True:
                chunk = reader.read(cls.COPY_CHUNK_BYTES)
                if not chunk:
                    break
                writer.write(chunk)

    def rotateIfNeeded(self) -> bool:
        """Cascade backups and truncate active log in-place when over cap."""
        try:
            if not self._log_path.is_file():
                return False
            cur_size = self._log_path.stat().st_size
        except OSError:
            return False
        if cur_size <= self._max_bytes:
            return False

        base = self._log_path.as_posix()
        for idx in range(self._backup_count - 1, 0, -1):
            older = Path(f"{base}.{idx}")
            newer = Path(f"{base}.{idx + 1}")
            if older.is_file():
                older.replace(newer)

        first_backup = Path(f"{base}.1")
        self._copyFile(self._log_path, first_backup)
        with self._log_path.open("r+b") as stream:
            stream.truncate(0)
        return True

    def appendText(self, text: str) -> None:
        """Append UTF-8 text to active log and rotate if size exceeds cap."""
        self._log_path.parent.mkdir(parents=True, exist_ok=True)
        with self._log_path.open("a", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
        self.rotateIfNeeded()

    def readTail(
        self,
        max_lines: int = DEFAULT_TAIL_LINES,
        max_bytes: int = DEFAULT_TAIL_MAX_BYTES,
    ) -> str:
        """Read bounded trailing lines and bytes from the active log file."""
        if not self._log_path.is_file():
            return ""
        cap_lines = max(1, int(max_lines))
        cap_bytes = max(256, int(max_bytes))
        try:
            with self._log_path.open("rb") as handle:
                handle.seek(0, os.SEEK_END)
                total = handle.tell()
                offset = max(0, total - cap_bytes)
                handle.seek(offset, os.SEEK_SET)
                raw = handle.read(cap_bytes)
        except OSError:
            return ""
        decoded = raw.decode("utf-8", errors="replace")
        lines = decoded.splitlines()
        if offset > 0 and len(lines) > cap_lines:
            lines = lines[1:]
        kept = lines[-cap_lines:]
        if not kept:
            return ""
        suffix = "\n" if decoded.endswith("\n") else ""
        return "\n".join(kept) + suffix

    @classmethod
    def defaultLogsDir(cls, projects_root: Path) -> Path:
        """Return canonical tasks/data/logs directory under projects_root."""
        return Path(projects_root).expanduser().resolve() / "tasks" / "data" / "logs"

    @classmethod
    def isLaunchdEnv(cls, env: Optional[Mapping[str, str]] = None) -> bool:
        """Return True when running inside a MetaClaw macOS launchd job."""
        environ = env if env is not None else os.environ
        flag = str(environ.get(cls.LAUNCHD_ENV_FLAG, "")).strip().lower()
        if flag in {"1", "true", "yes", "on"}:
            return True
        xpc_name = str(environ.get("XPC_SERVICE_NAME", "")).strip()
        return xpc_name.startswith(cls.LAUNCHD_LABEL_PREFIX)

    @classmethod
    def resolveDynamicWatchRoots(
        cls,
        projects_root: Path,
        modules: Optional[Mapping[str, Any]] = None,
        sys_path: Optional[Sequence[str]] = None,
    ) -> List[Path]:
        """Return optional sibling lib dirs (such as qs/lib) once imported."""
        root = Path(projects_root).expanduser().resolve()
        qs_lib = root / "qs" / "lib"
        if not qs_lib.is_dir():
            return []
        active_mods = modules if modules is not None else sys.modules
        has_qs_mod = any(
            name == "mxy.qs" or name.startswith("mxy.qs.")
            for name in list(active_mods.keys())
        )
        if has_qs_mod:
            return [qs_lib]
        active_paths = sys_path if sys_path is not None else sys.path
        qs_py = (qs_lib / "python").as_posix()
        for entry in list(active_paths):
            try:
                if Path(entry).expanduser().resolve().as_posix() == qs_py:
                    return [qs_lib]
            except OSError:
                continue
        return []

    @classmethod
    def recordIngestActivity(
        cls,
        bridge_cls: Any,
        mono_ts: Optional[float] = None,
        clock_fn: Callable[[], float] = time.monotonic,
    ) -> float:
        """Stamp monotonic post-ingest timestamp on bridge_cls and watchdog."""
        stamp = float(clock_fn()) if mono_ts is None else float(mono_ts)
        rt_box = getattr(bridge_cls, "_BRIDGE_RUNTIME_BOX", None)
        if isinstance(rt_box, dict):
            rt_box["last_ingest_mono"] = stamp
        for base in getattr(bridge_cls, "__mro__", (bridge_cls,)):
            if "_BRIDGE_RUNTIME_BOX" in getattr(base, "__dict__", {}):
                try:
                    setattr(base, "last_ingest_mono", stamp)
                except (AttributeError, TypeError):
                    pass
        try:
            setattr(bridge_cls, "last_ingest_mono", stamp)
        except (AttributeError, TypeError):
            pass
        dog = getattr(bridge_cls, "_CODE_WATCHDOG", None)
        note_fn = getattr(dog, "noteIngestActivity", None)
        if callable(note_fn):
            note_fn(mono_ts)
        return stamp

    @classmethod
    def isBridgeIdle(
        cls,
        bridge_cls: Any,
        in_flight_requests: int = 0,
        post_ingest_grace_sec: float = DEFAULT_POST_INGEST_GRACE_SEC,
        clock_fn: Callable[[], float] = time.monotonic,
    ) -> bool:
        """Return True when zero requests, locks, jobs, or ingest grace hold."""
        if int(in_flight_requests) > 0:
            return False
        for lock_attr in ("_INGEST_LOCK", "_BUNDLE_LOCK", "_LAUNCH_LOCK"):
            lock_obj = getattr(bridge_cls, lock_attr, None)
            if lock_obj is not None and bool(lock_obj.locked()):
                return False

        rt_box = getattr(bridge_cls, "_BRIDGE_RUNTIME_BOX", None)
        if isinstance(rt_box, dict):
            if bool(rt_box.get("fifo_busy")) or rt_box.get("active_op") is not None:
                return False
        fifo_waiters = getattr(bridge_cls, "_FIFO_WAITERS", None)
        if isinstance(fifo_waiters, list) and len(fifo_waiters) > 0:
            return False

        if BridgeConcurrencyCoordinator.get_active_operations(bridge_cls=bridge_cls):
            return False
        coord_box = BridgeConcurrencyCoordinator._state_box(bridge_cls)
        with coord_box["_rw_lock"]:
            if coord_box["_rw_active"] or coord_box["_rw_waiters"]:
                return False

        grace_sec = max(0.0, float(post_ingest_grace_sec))
        if grace_sec > 0.0:
            last_mono = getattr(bridge_cls, "last_ingest_mono", None)
            if isinstance(rt_box, dict) and rt_box.get("last_ingest_mono") is not None:
                rt_mono = float(rt_box["last_ingest_mono"])
                last_mono = rt_mono if last_mono is None else max(float(last_mono), rt_mono)
            if last_mono is not None:
                elapsed = float(clock_fn()) - float(last_mono)
                if 0.0 <= elapsed < grace_sec:
                    return False
        return True
