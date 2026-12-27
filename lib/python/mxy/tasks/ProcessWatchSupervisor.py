"""Idle-safe child-process watchdog supervisor for zero-edit bridge reload."""

"""Idle-safe child-process watchdog supervisor for zero-edit bridge reload."""

import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

_COMMON_LIB_PYTHON = Path(__file__).resolve().parents[5] / "core" / "lib" / "python"
if _COMMON_LIB_PYTHON.is_dir() and str(_COMMON_LIB_PYTHON) not in sys.path:
    sys.path.insert(0, str(_COMMON_LIB_PYTHON))

from mxy.core import workspace  # AtomicFileWriter  # noqa: E402

from .DaemonCodeWatchdog import DaemonCodeWatchdog  # noqa: E402
from .DaemonLogRotator import DaemonLogRotator  # noqa: E402
from .ServiceDiagnosticReporter import ServiceDiagnosticReporter  # noqa: E402

ProcRow = Tuple[int, int, str]


class ProcessWatchSupervisor:
    """Supervises a bridge child process and respawns on idle .py changes."""

    BUSY_MEDIA_BINS: Tuple[str, ...] = ("ffmpeg", "ffprobe")
    DEFAULT_TERM_TIMEOUT_SEC: float = 5.0
    DEFAULT_BURST_QUIET_SEC: float = 3.0
    DEFAULT_MIN_RESPAWN_INTERVAL_SEC: float = 5.0

    def __init__(
        self,
        cmd: Sequence[str],
        watch_paths: Iterable[Path],
        cwd: Optional[Path] = None,
        log_path: Optional[Path] = None,
        state_path: Optional[Path] = None,
        poll_sec: float = DaemonCodeWatchdog.DEFAULT_POLL_SEC,
        debounce_sec: float = DaemonCodeWatchdog.DEFAULT_DEBOUNCE_SEC,
        burst_quiet_sec: Optional[float] = None,
        min_respawn_interval_sec: Optional[float] = None,
        term_timeout_sec: float = DEFAULT_TERM_TIMEOUT_SEC,
        popen_fn: Optional[Callable[..., Any]] = None,
        list_procs_fn: Optional[Callable[[], List[ProcRow]]] = None,
        watchdog_factory: Optional[Callable[..., DaemonCodeWatchdog]] = None,
        clock_fn: Callable[[], float] = time.time,
        mono_clock_fn: Callable[[], float] = time.monotonic,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        """Configure supervised command, watched Python paths, and OS seams."""
        self._cmd: List[str] = [str(part) for part in cmd]
        self._watch_paths: Tuple[Path, ...] = tuple(
            Path(p).expanduser().resolve() for p in watch_paths
        )
        self._cwd = Path(cwd).expanduser().resolve() if cwd is not None else None
        self._rotator = (
            DaemonLogRotator(Path(log_path)) if log_path is not None else None
        )
        if state_path is not None:
            self._state_path: Optional[Path] = Path(state_path).expanduser().resolve()
        elif log_path is not None:
            self._state_path = (
                ServiceDiagnosticReporter.defaultStatePath(log_path)
                .expanduser()
                .resolve()
            )
        else:
            self._state_path = None
        self._poll_sec = max(0.01, float(poll_sec))
        self._debounce_sec = max(0.0, float(debounce_sec))
        if burst_quiet_sec is None:
            self._burst_quiet_sec = (
                self.DEFAULT_BURST_QUIET_SEC
                if self._debounce_sec >= 0.5
                else self._debounce_sec
            )
        else:
            self._burst_quiet_sec = max(0.0, float(burst_quiet_sec))
        if min_respawn_interval_sec is None:
            self._min_respawn_interval_sec = (
                self.DEFAULT_MIN_RESPAWN_INTERVAL_SEC
                if self._debounce_sec >= 0.5
                else 0.0
            )
        else:
            self._min_respawn_interval_sec = max(0.0, float(min_respawn_interval_sec))
        self._term_timeout_sec = max(0.05, float(term_timeout_sec))
        self._popen_fn = popen_fn if popen_fn is not None else subprocess.Popen
        self._list_procs_fn = (
            list_procs_fn if list_procs_fn is not None else self._defaultListProcs
        )
        self._watchdog_factory = (
            watchdog_factory
            if watchdog_factory is not None
            else DaemonCodeWatchdog
        )
        self._clock_fn = clock_fn
        self._mono_clock_fn = mono_clock_fn
        self._sleep_fn = sleep_fn

        self._lock = threading.Lock()
        self._proc: Optional[Any] = None
        self._stop_requested = False
        self._reload_pending = False
        self._reload_count = 0
        self._last_spawn_mono: Optional[float] = None

    @classmethod
    def forAudioxBridge(
        cls,
        projects_root: Path,
        python_exe: Optional[Path] = None,
        project: str = "hcip",
        port: int = 8765,
        audio_root: Optional[Path] = None,
        log_path: Optional[Path] = None,
        **kwargs: Any,
    ) -> "ProcessWatchSupervisor":
        """Build a supervisor targeting audio/bin/prep_interview_audio.py."""
        root = Path(projects_root).expanduser().resolve()
        py_bin = (
            Path(os.path.abspath(str(Path(python_exe).expanduser())))
            if python_exe is not None
            else Path(os.path.abspath(sys.executable))
        )
        script = root / "audio" / "bin" / "prep_interview_audio.py"
        cmd: List[str] = [
            py_bin.as_posix(),
            script.as_posix(),
            "--serve",
            "--project",
            str(project or "hcip"),
            "--port",
            str(int(port)),
        ]
        if audio_root is not None:
            cmd.extend(["--audio-root", Path(audio_root).expanduser().as_posix()])
        watched = [
            root / "audio" / "lib",
            root / "core" / "lib",
            script,
        ]
        resolved_log = (
            Path(log_path)
            if log_path is not None
            else DaemonLogRotator.defaultLogsDir(root) / "audio-bridge.log"
        )
        return cls(
            cmd=cmd,
            watch_paths=watched,
            cwd=root,
            log_path=resolved_log,
            **kwargs,
        )

    @staticmethod
    def _defaultListProcs() -> List[ProcRow]:
        """Read (pid, ppid, command) tuples from POSIX ps without shell pipes."""
        try:
            res = subprocess.run(
                ["ps", "-axo", "pid=,ppid=,comm="],
                capture_output=True,
                text=True,
                timeout=5.0,
                check=False,
            )
        except OSError:
            return []
        rows: List[ProcRow] = []
        for raw_line in (res.stdout or "").splitlines():
            parts = raw_line.strip().split(None, 2)
            if len(parts) < 3:
                continue
            try:
                rows.append((int(parts[0]), int(parts[1]), parts[2].strip()))
            except ValueError:
                continue
        return rows

    @classmethod
    def _descendantCommands(
        cls, root_pid: int, rows: Sequence[ProcRow]
    ) -> List[str]:
        """Collect executable basenames for all descendants of root_pid."""
        children_by_ppid: dict[int, List[Tuple[int, str]]] = {}
        for pid, ppid, comm in rows:
            children_by_ppid.setdefault(ppid, []).append((pid, comm))

        names: List[str] = []
        queue: List[int] = [int(root_pid)]
        visited: Set[int] = {int(root_pid)}
        while queue:
            cur = queue.pop(0)
            for child_pid, comm in children_by_ppid.get(cur, []):
                if child_pid in visited:
                    continue
                visited.add(child_pid)
                queue.append(child_pid)
                names.append(Path(comm).name.lower())
        return names

    def isChildIdle(self) -> bool:
        """Return True when zero descendant ffmpeg or ffprobe jobs are active."""
        if self._rotator is not None:
            self._rotator.rotateIfNeeded()
        with self._lock:
            proc = self._proc
        if proc is None or proc.poll() is not None:
            return True
        pid = getattr(proc, "pid", None)
        if not isinstance(pid, int) or pid <= 0:
            return True
        descendants = self._descendantCommands(pid, self._list_procs_fn())
        return not any(
            any(name == busy or name.startswith(busy) for busy in self.BUSY_MEDIA_BINS)
            for name in descendants
        )

    def terminateChild(self) -> None:
        """Send SIGTERM to supervised child and escalate to SIGKILL on timeout."""
        with self._lock:
            proc = self._proc
        if proc is None or proc.poll() is not None:
            return
        try:
            proc.terminate()
            proc.wait(timeout=self._term_timeout_sec)
        except subprocess.TimeoutExpired:
            try:
                proc.kill()
                proc.wait(timeout=1.0)
            except Exception:
                pass
        except OSError:
            pass

    def triggerReload(self) -> None:
        """Mark reload latch and terminate current child for clean respawn."""
        with self._lock:
            if self._stop_requested:
                return
            self._reload_pending = True
            self._reload_count += 1
        if self._rotator is not None:
            self._rotator.rotateIfNeeded()
        self.terminateChild()

    def stop(self) -> None:
        """Request permanent supervisor shutdown and terminate active child."""
        with self._lock:
            self._stop_requested = True
            self._reload_pending = False
        self.terminateChild()

    def reloadCount(self) -> int:
        """Return number of code-mtime reloads triggered during this session."""
        with self._lock:
            return self._reload_count

    def statePath(self) -> Optional[Path]:
        """Return resolved child reload watermark sidecar path, if enabled."""
        return self._state_path

    def persistChildState(
        self, child_pid: Optional[int], baseline_mtime_ns: int = 0
    ) -> Optional[Dict[str, Any]]:
        """Atomically persist active child PID and reload watermark metadata."""
        if self._state_path is None:
            return None
        spawned_ns = int(max(0.0, float(self._clock_fn())) * 1_000_000_000)
        with self._lock:
            reloads = self._reload_count
        payload: Dict[str, Any] = {
            "supervisor_pid": int(os.getpid()),
            "child_pid": int(child_pid) if isinstance(child_pid, int) and child_pid > 0 else None,
            "spawned_at_ns": spawned_ns,
            "baseline_latest_mtime_ns": max(int(baseline_mtime_ns), spawned_ns),
            "reload_count": int(reloads),
        }
        try:
            self._state_path.parent.mkdir(parents=True, exist_ok=True)
            workspace.AtomicFileWriter.writeJsonAtomic(self._state_path, payload)
        except OSError:
            return None
        return payload

    def _waitForBurstSettleAndCooldown(self) -> int:
        """Hold respawn until cooldown expires and watched .py mtimes settle."""
        probe_dog = DaemonCodeWatchdog(watch_paths=self._watch_paths)
        last_mtime_ns = probe_dog.latestMtimeNs()
        quiet_since = float(self._mono_clock_fn())
        step_sec = min(0.25, self._poll_sec)

        while True:
            with self._lock:
                if self._stop_requested:
                    return last_mtime_ns
            now_mono = float(self._mono_clock_fn())
            cur_mtime_ns = probe_dog.latestMtimeNs()
            if cur_mtime_ns != last_mtime_ns:
                last_mtime_ns = cur_mtime_ns
                quiet_since = now_mono

            cooldown_rem = 0.0
            if self._last_spawn_mono is not None and self._min_respawn_interval_sec > 0.0:
                cooldown_rem = max(
                    0.0,
                    self._min_respawn_interval_sec - (now_mono - self._last_spawn_mono),
                )
            quiet_rem = max(0.0, self._burst_quiet_sec - (now_mono - quiet_since))
            wait_rem = max(cooldown_rem, quiet_rem)
            if wait_rem <= 0.0:
                return last_mtime_ns
            self._sleep_fn(min(step_sec, wait_rem))

    def installSignalHandlers(self) -> None:
        """Forward SIGTERM and SIGINT on main thread into graceful stop()."""
        if threading.current_thread() is not threading.main_thread():
            return

        def _handle(_signum: int, _frame: Any) -> None:
            self.stop()

        signal.signal(signal.SIGTERM, _handle)
        signal.signal(signal.SIGINT, _handle)

    def _spawnChild(self) -> Any:
        """Launch supervised child subprocess with inherited descriptors."""
        if self._rotator is not None:
            self._rotator.logPath().parent.mkdir(parents=True, exist_ok=True)
            self._rotator.rotateIfNeeded()
        cwd_arg = self._cwd.as_posix() if self._cwd is not None else None
        return self._popen_fn(self._cmd, cwd=cwd_arg)

    def run(self, max_spawns: Optional[int] = None) -> int:
        """Supervise child lifecycle, coalescing bursts and persisting state."""
        spawns = 0
        last_rc = 0
        while True:
            with self._lock:
                if self._stop_requested:
                    return 0
                self._reload_pending = False
            if max_spawns is not None and spawns >= int(max_spawns):
                return last_rc

            eff_debounce = max(self._debounce_sec, self._burst_quiet_sec)
            watchdog = self._watchdog_factory(
                watch_paths=self._watch_paths,
                is_idle_fn=self.isChildIdle,
                on_shutdown_fn=self.triggerReload,
                poll_sec=self._poll_sec,
                debounce_sec=eff_debounce,
            )
            baseline_ns = watchdog.latestMtimeNs()
            proc = self._spawnChild()
            spawns += 1
            self._last_spawn_mono = float(self._mono_clock_fn())
            with self._lock:
                self._proc = proc
                stop_now = self._stop_requested
            if stop_now:
                self.terminateChild()
                return 0
            self.persistChildState(getattr(proc, "pid", None), baseline_ns)

            watchdog.start()
            try:
                rc = proc.wait()
                last_rc = int(rc) if rc is not None else 0
            finally:
                watchdog.stop()
                if self._rotator is not None:
                    self._rotator.rotateIfNeeded()

            with self._lock:
                was_stopped = self._stop_requested
                should_reload = self._reload_pending
            if was_stopped:
                return 0
            if should_reload:
                self._waitForBurstSettleAndCooldown()
                continue
            return last_rc
