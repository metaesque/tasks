"""Idle-safe Python source mtime watchdog for automatic daemon hot-reload."""

import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, FrozenSet, Iterable, List, Optional, Sequence, Set, Tuple

from .ReloadTestGate import ReloadTestGate


class DaemonCodeWatchdog:
    """Polls workspace Python mtimes and triggers debounced idle-safe re-exec."""

    DEFAULT_POLL_SEC: float = 2.0
    DEFAULT_DEBOUNCE_SEC: float = 1.5
    DEFAULT_SELF_CHECK_TIMEOUT_SEC: float = 10.0
    SKIP_DIR_NAMES: FrozenSet[str] = frozenset(
        {
            ".git",
            "__pycache__",
            "node_modules",
            ".quarantine",
            ".quarantine.prev",
            ".partial_files",
            ".test_runs",
            ".packs",
            ".venv",
            "venv",
            "_legacy_archive",
        }
    )

    def __init__(
        self,
        watch_paths: Iterable[Path],
        roots_fn: Optional[Callable[[], Iterable[Path]]] = None,
        is_idle_fn: Optional[Callable[[], bool]] = None,
        on_shutdown_fn: Optional[Callable[[], None]] = None,
        reexec_fn: Optional[Callable[[str, List[str]], None]] = None,
        clock_fn: Callable[[], float] = time.monotonic,
        stat_ns_fn: Optional[Callable[[Path], int]] = None,
        poll_sec: float = DEFAULT_POLL_SEC,
        debounce_sec: float = DEFAULT_DEBOUNCE_SEC,
        executable: Optional[str] = None,
        argv: Optional[Sequence[str]] = None,
        self_check_fn: Optional[Callable[[], Any]] = None,
        self_check_cmd: Optional[Sequence[str]] = None,
        enable_self_check: bool = False,
        self_check_timeout_sec: float = DEFAULT_SELF_CHECK_TIMEOUT_SEC,
        post_ingest_grace_sec: float = 5.0,
        last_ingest_mono_fn: Optional[Callable[[], Optional[float]]] = None,
        in_flight_fn: Optional[Callable[[], bool]] = None,
        test_gate_fn: Optional[Callable[[], Any]] = None,
        projects_root: Optional[Path] = None,
        enable_test_gate: bool = False,
    ) -> None:
        """Initialize baseline .py mtime snapshot and injectable runtime seams."""
        self._static_paths: Tuple[Path, ...] = tuple(
            Path(p).expanduser().resolve() for p in watch_paths
        )
        self._roots_fn = roots_fn
        self._is_idle_fn = is_idle_fn if is_idle_fn is not None else (lambda: True)
        self._on_shutdown_fn = on_shutdown_fn
        self._reexec_fn = reexec_fn if reexec_fn is not None else os.execv
        self._clock_fn = clock_fn
        self._stat_ns_fn = stat_ns_fn if stat_ns_fn is not None else self._defaultStatNs
        self._poll_sec = max(0.01, float(poll_sec))
        self._debounce_sec = max(0.0, float(debounce_sec))
        self._post_ingest_grace_sec = max(0.0, float(post_ingest_grace_sec))
        self._last_ingest_mono_fn = last_ingest_mono_fn
        self._in_flight_fn = in_flight_fn
        self._executable = str(executable) if executable else sys.executable
        raw_argv = list(argv) if argv is not None else list(sys.argv)
        self._argv: List[str] = [str(a) for a in raw_argv]
        self._self_check_fn = self_check_fn
        self._self_check_cmd: Optional[List[str]] = (
            [str(part) for part in self_check_cmd]
            if self_check_cmd is not None
            else (
                self.buildSelfCheckArgv(self._executable, self._argv)
                if enable_self_check
                else None
            )
        )
        self._self_check_timeout_sec = max(0.2, float(self_check_timeout_sec))
        self._test_gate_fn = test_gate_fn
        self._test_gate: Optional[ReloadTestGate] = (
            ReloadTestGate(projects_root)
            if (test_gate_fn is None and enable_test_gate and projects_root is not None)
            else None
        )
        self._initState()

    DEFAULT_POST_INGEST_GRACE_SEC: float = 5.0

    def _initState(self) -> None:
        """Initialize lock-protected baseline mtimes and reload-gate state."""
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._started_mono = float(self._clock_fn())
        self._known_roots: Set[str] = set()
        self._baseline: Dict[str, int] = {}
        self._pending_sig: Optional[Tuple[Tuple[str, int], ...]] = None
        self._blocked_sig: Optional[Tuple[Tuple[str, int], ...]] = None
        self._blocked_by: Optional[str] = None
        self._blocked_test_sig: Any = None
        self._reload_blocked_reason: Optional[str] = None
        self._test_gate_ok: bool = True
        self._last_delta_at: Optional[float] = None
        self._last_ingest_mono: Optional[float] = None
        self._in_flight_tokens: Set[str] = set()
        self._in_flight_seq: int = 0
        self._deferred_in_flight: bool = False
        self._changed_files: List[str] = []
        self._reload_requested = False
        self._reexec_called = False
        for root_path in self._resolveWatchRoots():
            self._known_roots.add(root_path.as_posix())
            self._baseline.update(self._scanTarget(root_path))

    @staticmethod
    def buildSelfCheckArgv(executable: str, argv: Sequence[str]) -> List[str]:
        """Build subprocess --self-check argv from daemon executable and argv."""
        if not argv:
            return [str(executable), "--self-check"]
        cmd: List[str] = [str(executable), str(argv[0])]
        items = [str(a) for a in argv[1:]]
        idx = 0
        while idx < len(items):
            tok = items[idx]
            if tok in ("--projects-root", "--project") and idx + 1 < len(items):
                cmd.extend([tok, items[idx + 1]])
                idx += 2
                continue
            if tok.startswith(("--projects-root=", "--project=")):
                cmd.append(tok)
            idx += 1
        if "--self-check" not in cmd:
            cmd.append("--self-check")
        return cmd

    def runSelfCheck(self) -> Tuple[bool, str]:
        """Run optional self-check canary before allowing daemon shutdown/re-exec."""
        if self._self_check_fn is not None:
            try:
                outcome = self._self_check_fn()
            except Exception as exc:
                return False, f"Self-check callback raised {type(exc).__name__}: {exc}"
            if isinstance(outcome, tuple) and len(outcome) >= 2:
                ok_flag = bool(outcome[0])
                msg = str(outcome[1] or "").strip()
                return ok_flag, ("" if ok_flag else (msg or "Self-check failed."))
            ok_bool = bool(outcome)
            return ok_bool, ("" if ok_bool else "Self-check returned False.")

        if self._self_check_cmd is None:
            return True, ""

        try:
            proc = subprocess.run(
                list(self._self_check_cmd),
                capture_output=True,
                text=True,
                timeout=self._self_check_timeout_sec,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return (
                False,
                f"Self-check timed out after {self._self_check_timeout_sec:.1f}s.",
            )
        except OSError as exc:
            return False, f"Self-check exec error: {exc}"

        if proc.returncode == 0:
            return True, ""
        combined = f"{proc.stderr or ''}\n{proc.stdout or ''}".strip()
        tail_lines = [ln.strip() for ln in combined.splitlines() if ln.strip()]
        detail = tail_lines[-1][:220] if tail_lines else "no output"
        return False, f"Self-check failed (exit {proc.returncode}): {detail}"

    @staticmethod
    def _defaultStatNs(file_path: Path) -> int:
        """Return file modification timestamp in integer nanoseconds."""
        return int(file_path.stat().st_mtime_ns)

    def _resolveWatchRoots(self) -> List[Path]:
        """Return deduplicated canonical static and dynamic watch paths."""
        seen: Set[str] = set()
        ordered: List[Path] = []
        candidates: List[Path] = list(self._static_paths)
        if self._roots_fn is not None:
            for extra in self._roots_fn():
                if extra is not None:
                    candidates.append(Path(extra).expanduser().resolve())
        for item in candidates:
            key = item.as_posix()
            if key not in seen:
                seen.add(key)
                ordered.append(item)
        return ordered

    def _scanTarget(self, target: Path) -> Dict[str, int]:
        """Collect canonical .py file mtime_ns entries under a file or folder."""
        found: Dict[str, int] = {}
        try:
            if target.is_file():
                if target.suffix == ".py" and not target.name.startswith("."):
                    found[target.as_posix()] = self._stat_ns_fn(target)
                return found
            if not target.is_dir():
                return found
        except OSError:
            return found

        for dirpath, dirnames, filenames in os.walk(target, followlinks=False):
            dirnames[:] = sorted(
                d
                for d in dirnames
                if d not in self.SKIP_DIR_NAMES and not d.startswith(".")
            )
            base = Path(dirpath)
            for fname in sorted(filenames):
                if not fname.endswith(".py") or fname.startswith("."):
                    continue
                fpath = base / fname
                try:
                    found[fpath.as_posix()] = self._stat_ns_fn(fpath)
                except OSError:
                    continue
        return found

    def _scanByRoot(self) -> List[Tuple[str, Dict[str, int]]]:
        """Scan each active watch root into (root_key, file_mtime_map) pairs."""
        results: List[Tuple[str, Dict[str, int]]] = []
        for root_path in self._resolveWatchRoots():
            results.append((root_path.as_posix(), self._scanTarget(root_path)))
        return results

    @staticmethod
    def _diffMaps(baseline: Dict[str, int], current: Dict[str, int]) -> List[str]:
        """Return sorted POSIX paths that were added, deleted, or modified."""
        changed: Set[str] = set()
        for path_key, base_ns in baseline.items():
            cur_ns = current.get(path_key)
            if cur_ns is None or cur_ns != base_ns:
                changed.add(path_key)
        for path_key in current:
            if path_key not in baseline:
                changed.add(path_key)
        return sorted(changed)

    def snapshot(self) -> Dict[str, int]:
        """Return a fresh canonical path-to-mtime_ns dictionary across roots."""
        merged: Dict[str, int] = {}
        for _root_key, entries in self._scanByRoot():
            merged.update(entries)
        return merged

    def latestMtimeNs(self) -> int:
        """Return maximum observed st_mtime_ns across watched Python files."""
        snap = self.snapshot()
        return max(snap.values()) if snap else 0

    def diffSnapshot(self, current: Optional[Dict[str, int]] = None) -> List[str]:
        """Seed newly discovered dynamic roots and return changed .py paths."""
        if current is None:
            per_root = self._scanByRoot()
            merged: Dict[str, int] = {}
            with self._lock:
                for root_key, entries in per_root:
                    if root_key not in self._known_roots:
                        self._known_roots.add(root_key)
                        self._baseline.update(entries)
                    merged.update(entries)
                return self._diffMaps(self._baseline, merged)
        with self._lock:
            return self._diffMaps(self._baseline, current)

    def noteIngestActivity(self, mono_ts: Optional[float] = None) -> float:
        """Record monotonic post-ingest timestamp to hold off hot-reload."""
        stamp = float(self._clock_fn()) if mono_ts is None else float(mono_ts)
        with self._lock:
            self._last_ingest_mono = stamp
        return stamp

    def beginInFlight(self, label: str = "op") -> str:
        """Mark a sprint test or batch ingest mid-flight to defer hot-reload."""
        clean = str(label or "op").strip() or "op"
        with self._lock:
            self._in_flight_seq += 1
            token = f"{clean}-{self._in_flight_seq}"
            self._in_flight_tokens.add(token)
            return token

    def endInFlight(self, token: Optional[str]) -> bool:
        """Release an in-flight token so pending hot-reloads may proceed."""
        if not token:
            return False
        with self._lock:
            key = str(token)
            if key in self._in_flight_tokens:
                self._in_flight_tokens.discard(key)
                return True
            return False

    def _hasInFlightWork(self) -> bool:
        """Return True when tracked tokens or in_flight_fn report active work."""
        with self._lock:
            if self._in_flight_tokens:
                return True
        if self._in_flight_fn is not None:
            try:
                return bool(self._in_flight_fn())
            except Exception:
                return False
        return False

    def _isInIngestGrace(self, now: float) -> bool:
        """Return True while within post_ingest_grace_sec of last ingest."""
        if self._post_ingest_grace_sec <= 0.0:
            return False
        with self._lock:
            last_mono = self._last_ingest_mono
        if self._last_ingest_mono_fn is not None:
            ext_mono = self._last_ingest_mono_fn()
            if ext_mono is not None:
                ext_f = float(ext_mono)
                last_mono = ext_f if last_mono is None else max(last_mono, ext_f)
        if last_mono is None:
            return False
        elapsed = now - last_mono
        return 0.0 <= elapsed < self._post_ingest_grace_sec

    def _runTestGate(self) -> Tuple[bool, str, Any]:
        """Run optional green-test gate and return (ok, reason, state_sig)."""
        if self._test_gate_fn is not None:
            try:
                outcome = self._test_gate_fn()
            except Exception as exc:
                return False, f"Green-test gate raised {type(exc).__name__}: {exc}", None
            if isinstance(outcome, tuple) and len(outcome) >= 2:
                ok_flag = bool(outcome[0])
                msg = str(outcome[1] or "").strip()
                return ok_flag, ("" if ok_flag else (msg or "Green-test gate failed.")), None
            ok_bool = bool(outcome)
            return ok_bool, ("" if ok_bool else "Green-test gate returned False."), None
        if self._test_gate is None:
            return True, "", None
        verdict = self._test_gate.evaluate()
        return bool(verdict["ok"]), str(verdict["reason"]), verdict["signature"]

    def _isBlockedLatched(self, sig: Tuple[Tuple[str, int], ...]) -> bool:
        """Return True when sig remains latched on an unchanged failure."""
        if self._blocked_sig != sig:
            return False
        if self._blocked_by == "test_gate":
            if self._test_gate is not None:
                return self._test_gate.stateSignature() == self._blocked_test_sig
            return False
        return True

    def _evaluateReloadGates(self) -> Tuple[bool, Optional[str], str, Any]:
        """Verify both pre-exec self-check canary and green-test reload gate."""
        ok_canary, canary_reason = self.runSelfCheck()
        if not ok_canary:
            return False, "self_check", (canary_reason or "Self-check failed."), None
        ok_tests, test_reason, gate_sig = self._runTestGate()
        if not ok_tests:
            return False, "test_gate", (test_reason or "Green-test gate failed."), gate_sig
        return True, None, "", gate_sig

    def pollOnce(self) -> bool:
        """Execute one mtime check tick and trigger shutdown when settled/idle."""
        per_root = self._scanByRoot()
        cur_map: Dict[str, int] = {}
        with self._lock:
            if self._reload_requested:
                return True
            for root_key, entries in per_root:
                if root_key not in self._known_roots:
                    self._known_roots.add(root_key)
                    self._baseline.update(entries)
                cur_map.update(entries)
            changed = self._diffMaps(self._baseline, cur_map)
            if not changed:
                self._pending_sig = None
                self._blocked_sig = None
                self._blocked_by = None
                self._blocked_test_sig = None
                self._reload_blocked_reason = None
                self._test_gate_ok = True
                self._deferred_in_flight = False
                self._last_delta_at = None
                self._changed_files = []
                return False
            sig = tuple((p, cur_map.get(p, -1)) for p in changed)
            now = float(self._clock_fn())
            if sig != self._pending_sig:
                self._pending_sig = sig
                self._blocked_sig = None
                self._blocked_by = None
                self._blocked_test_sig = None
                self._last_delta_at = now
                self._changed_files = list(changed)
            if self._isBlockedLatched(sig):
                return False
            anchor = self._last_delta_at if self._last_delta_at is not None else now
            if (now - anchor) < self._debounce_sec:
                return False

        if self._hasInFlightWork():
            with self._lock:
                self._deferred_in_flight = True
            return False
        with self._lock:
            self._deferred_in_flight = False
        if self._isInIngestGrace(now) or not bool(self._is_idle_fn()):
            return False

        ok_gates, blocked_by, block_reason, gate_sig = self._evaluateReloadGates()
        if not ok_gates:
            with self._lock:
                if self._pending_sig == sig:
                    self._blocked_sig = sig
                    self._blocked_by = blocked_by
                    self._blocked_test_sig = gate_sig
                self._test_gate_ok = blocked_by != "test_gate"
                self._reload_blocked_reason = block_reason
            return False

        with self._lock:
            if self._reload_requested:
                return True
            self._blocked_sig = None
            self._blocked_by = None
            self._blocked_test_sig = None
            self._reload_blocked_reason = None
            self._test_gate_ok = True
            self._reload_requested = True
            self._stop_event.set()

        if self._on_shutdown_fn is not None:
            self._on_shutdown_fn()
        return True

    def _runLoop(self) -> None:
        """Background daemon poll loop waking every poll_sec until stopped."""
        while not self._stop_event.wait(timeout=self._poll_sec):
            try:
                if self.pollOnce():
                    return
            except Exception:
                continue

    def start(self) -> None:
        """Start background daemon watchdog thread if not already active."""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop_event.clear()
            thr = threading.Thread(
                target=self._runLoop,
                name="wmc-code-watchdog",
                daemon=True,
            )
            self._thread = thr
        thr.start()

    def stop(self, join_timeout: float = 2.0) -> None:
        """Signal background poll loop to stop and join if off-thread."""
        self._stop_event.set()
        with self._lock:
            thr = self._thread
        if (
            thr is not None
            and thr.is_alive()
            and thr is not threading.current_thread()
        ):
            thr.join(timeout=max(0.05, float(join_timeout)))

    def isReloadRequested(self) -> bool:
        """Return True once debounced code mutation and idle gates succeeded."""
        with self._lock:
            return self._reload_requested

    def changedFiles(self) -> List[str]:
        """Return copy of changed Python file paths observed by the watchdog."""
        with self._lock:
            return list(self._changed_files)

    def reexec(self) -> None:
        """Replace current process image via injected reexec_fn when safe."""
        if self._hasInFlightWork():
            with self._lock:
                self._deferred_in_flight = True
            return
        with self._lock:
            if self._reexec_called or self._reload_blocked_reason is not None:
                return
        ok_gates, blocked_by, block_reason, gate_sig = self._evaluateReloadGates()
        if not ok_gates:
            with self._lock:
                self._blocked_by = blocked_by
                self._blocked_test_sig = gate_sig
                self._test_gate_ok = blocked_by != "test_gate"
                self._reload_blocked_reason = block_reason
            return
        if self._hasInFlightWork():
            with self._lock:
                self._deferred_in_flight = True
            return
        with self._lock:
            if self._reexec_called or self._reload_blocked_reason is not None:
                return
            self._deferred_in_flight = False
            self._test_gate_ok = True
            self._reexec_called = True
            exe = self._executable
            exec_argv = [exe, *self._argv]
        self._reexec_fn(exe, exec_argv)

    def reexecIfRequested(self) -> bool:
        """Invoke reexec on the caller thread when reload was triggered."""
        if not self.isReloadRequested():
            return False
        if self._hasInFlightWork():
            with self._lock:
                self._deferred_in_flight = True
            return False
        self.reexec()
        with self._lock:
            return self._reexec_called

    def status(self) -> Dict[str, Any]:
        """Return structured watchdog health, canary, and grace telemetry."""
        now = float(self._clock_fn())
        in_grace = self._isInIngestGrace(now)
        in_flight = self._hasInFlightWork()
        with self._lock:
            alive = self._thread is not None and self._thread.is_alive()
            baseline_count = len(self._baseline)
            baseline_latest = max(self._baseline.values()) if self._baseline else 0
            changed = list(self._changed_files)
            dirty = len(changed) > 0
            reload_req = self._reload_requested
            blocked_reason = self._reload_blocked_reason
            test_gate_ok = self._test_gate_ok
            deferred_in_flight = bool(self._deferred_in_flight or (dirty and in_flight))
            in_flight_count = len(self._in_flight_tokens)
            last_ingest = self._last_ingest_mono
            roots = sorted(self._known_roots)
        return {
            "watching": alive,
            "watched_files": baseline_count,
            "baseline_latest_mtime_ns": baseline_latest,
            "dirty": dirty,
            "reload_requested": reload_req,
            "reload_blocked": blocked_reason is not None,
            "reload_blocked_reason": blocked_reason,
            "test_gate_ok": test_gate_ok,
            "in_flight": in_flight,
            "in_flight_count": in_flight_count,
            "deferred_in_flight": deferred_in_flight,
            "in_ingest_grace": in_grace,
            "post_ingest_grace_sec": self._post_ingest_grace_sec,
            "last_ingest_mono": last_ingest,
            "changed_files": changed,
            "watch_roots": roots,
            "poll_sec": self._poll_sec,
            "debounce_sec": self._debounce_sec,
            "started_mono": self._started_mono,
        }
