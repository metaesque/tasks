"""Unit tests for ProcessWatchSupervisor and zero-CWD mxy_services.py CLI."""

"""Unit tests for ProcessWatchSupervisor and zero-CWD mxy_services.py CLI."""

import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from typing import Any, List, Optional, Sequence, Tuple

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB_PYTHON = PROJECTS_ROOT / "core" / "lib" / "python"
for _lib in (LIB_PYTHON, COMMON_LIB_PYTHON):
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy.tasks.LaunchdServiceManager import LaunchdServiceManager  # noqa: E402
from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.ProcessWatchSupervisor import ProcessWatchSupervisor  # noqa: E402
from mxy.tasks.ServiceDiagnosticReporter import ServiceDiagnosticReporter  # noqa: E402


class _FakeChildProc:
    """In-memory Popen double supporting poll, wait, terminate, and kill."""

    def __init__(
        self,
        pid: int,
        hang_on_term: bool = False,
        on_wait_fn: Optional[Any] = None,
    ) -> None:
        """Initialize fake PID, termination behavior, and wait hook."""
        self.pid = pid
        self._hang_on_term = hang_on_term
        self._on_wait_fn = on_wait_fn
        self._done = threading.Event()
        self.returncode: Optional[int] = None
        self.terminated = False
        self.killed = False

    def poll(self) -> Optional[int]:
        """Return current exit code or None while active."""
        return self.returncode

    def terminate(self) -> None:
        """Record SIGTERM and exit unless configured to hang."""
        self.terminated = True
        if not self._hang_on_term:
            self.returncode = -15
            self._done.set()

    def kill(self) -> None:
        """Record SIGKILL and force immediate process completion."""
        self.killed = True
        self.returncode = -9
        self._done.set()

    def finish(self, code: int = 0) -> None:
        """Complete child execution normally with given exit code."""
        self.returncode = code
        self._done.set()

    def wait(self, timeout: Optional[float] = None) -> int:
        """Block until process completion or raise TimeoutExpired."""
        if self._on_wait_fn is not None:
            hook = self._on_wait_fn
            self._on_wait_fn = None
            hook(self)
        if not self._done.wait(timeout=timeout):
            raise subprocess.TimeoutExpired(cmd="fake", timeout=timeout or 0.1)
        return int(self.returncode or 0)


def _loadServicesCli() -> Any:
    """Load tasks/bin/mxy_services.py dynamically for zero-CWD CLI tests."""
    script = PROJECT_ROOT / "bin" / "mxy_services.py"
    spec = importlib.util.spec_from_file_location("wmc_services_cli_test", script)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestProcessWatchSupervisor(unittest.TestCase):
    """Verifies audiox supervision, ffmpeg idle deferral, and services CLI."""

    @staticmethod
    def _seedWorkspace(root: Path) -> None:
        """Create isolated todo/common/audiox workspace layout in temp dir."""
        for proj in ("core", "tasks", "audio"):
            for sub in ("bin", "data", "docs", "lib", "tests"):
                (root / proj / sub).mkdir(parents=True, exist_ok=True)
        (root / "tasks" / "bin" / "chatx_bridge.py").write_text(
            "print('gemx')\n", encoding="utf-8"
        )
        (root / "tasks" / "bin" / "mxy_services.py").write_text(
            "print('services')\n", encoding="utf-8"
        )
        (root / "audio" / "bin" / "prep_interview_audio.py").write_text(
            "print('audiox')\n", encoding="utf-8"
        )
        (root / "audio" / "lib" / "Engine.py").write_text(
            "e = 1\n", encoding="utf-8"
        )
        (root / "core" / "lib" / "Shared.py").write_text(
            "s = 1\n", encoding="utf-8"
        )

    def test_forAudioxBridge_builds_zero_edit_cmd(self) -> None:
        """Builds prep_interview_audio.py --serve command without --host flag."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self._seedWorkspace(root)
            spawned_cmds: List[List[str]] = []

            def fake_popen(cmd: Sequence[str], cwd: Optional[str] = None) -> Any:
                spawned_cmds.append(list(cmd))
                self.assertEqual(cwd, root.as_posix())
                proc = _FakeChildProc(pid=4100)
                proc.finish(0)
                return proc

            sup = ProcessWatchSupervisor.forAudioxBridge(
                projects_root=root,
                python_exe=Path("/opt/venv/bin/python3"),
                project="hcip",
                port=8765,
                popen_fn=fake_popen,
            )
            rc = sup.run()
            self.assertEqual(rc, 0)
            self.assertEqual(len(spawned_cmds), 1)
            cmd_line = " ".join(spawned_cmds[0])
            self.assertTrue("prep_interview_audio.py --serve" in cmd_line)
            self.assertTrue("--project hcip --port 8765" in cmd_line)
            self.assertFalse("--host" in cmd_line)

    def test_isChildIdle_detects_descendant_ffmpeg(self) -> None:
        """Blocks reload while descendant ffmpeg or ffprobe PIDs exist."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            mod = root / "Engine.py"
            mod.write_text("x = 1\n", encoding="utf-8")

            proc_rows: List[Tuple[int, int, str]] = [
                (500, 1, "/opt/venv/bin/python3"),
                (501, 500, "/bin/sh"),
                (502, 501, "/opt/homebrew/bin/ffmpeg"),
            ]
            active_child = _FakeChildProc(pid=500)
            sup = ProcessWatchSupervisor(
                cmd=["python3", "-V"],
                watch_paths=[root],
                popen_fn=lambda *_a, **_k: active_child,
                list_procs_fn=lambda: list(proc_rows),
            )
            sup._proc = active_child
            self.assertFalse(sup.isChildIdle())

            proc_rows.pop()
            self.assertTrue(sup.isChildIdle())

    def test_terminateChild_escalates_to_kill(self) -> None:
        """Escalates to SIGKILL when child ignores SIGTERM past timeout."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            hanging = _FakeChildProc(pid=707, hang_on_term=True)
            sup = ProcessWatchSupervisor(
                cmd=["python3"],
                watch_paths=[root],
                term_timeout_sec=0.05,
            )
            sup._proc = hanging
            sup.terminateChild()
            self.assertTrue(hanging.terminated)
            self.assertTrue(hanging.killed)

    def test_run_respawns_on_code_mtime_reload(self) -> None:
        """Respawns child when watched .py mutates and child becomes idle."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self._seedWorkspace(root)
            audio_mod = root / "audio" / "lib" / "Engine.py"
            log_path = root / "tasks" / "data" / "logs" / "audio-bridge.log"

            spawns: List[int] = []

            def on_first_wait(_proc: _FakeChildProc) -> None:
                prev_ns = audio_mod.stat().st_mtime_ns
                audio_mod.write_text("e = 2\n", encoding="utf-8")
                st = audio_mod.stat()
                os.utime(audio_mod, ns=(st.st_atime_ns, prev_ns + 30_000_000))

            def fake_popen(_cmd: Sequence[str], cwd: Optional[str] = None) -> Any:
                _ = cwd
                idx = len(spawns) + 1
                spawns.append(idx)
                if idx == 1:
                    return _FakeChildProc(pid=801, on_wait_fn=on_first_wait)
                second = _FakeChildProc(pid=802)
                second.finish(0)
                return second

            sup = ProcessWatchSupervisor.forAudioxBridge(
                projects_root=root,
                log_path=log_path,
                poll_sec=0.02,
                debounce_sec=0.02,
                popen_fn=fake_popen,
                list_procs_fn=lambda: [],
            )
            rc = sup.run(max_spawns=3)
            self.assertEqual(rc, 0)
            self.assertEqual(spawns, [1, 2])
            self.assertEqual(sup.reloadCount(), 1)

    def test_flow_wmc_services_cli_commands(self) -> None:
        """Runs zero-CWD install, status, logs, restart, and uninstall CLI."""
        cli = _loadServicesCli()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self._seedWorkspace(root)
            agents_dir = root / "LaunchAgents"
            logs_dir = root / "tasks" / "data" / "logs"

            def make_mgr(_args: Any) -> LaunchdServiceManager:
                return LaunchdServiceManager(
                    projects_root=root,
                    launch_agents_dir=agents_dir,
                    logs_dir=logs_dir,
                    run_cmd_fn=lambda c: (
                        (0, "state = running\npid = 3210\n", "")
                        if len(c) > 1 and c[1] == "print"
                        else (0, "", "")
                    ),
                    http_get_fn=lambda _u, _t: (200, json.dumps({"ok": True})),
                    uid_fn=lambda: 501,
                )

            out_install = io.StringIO()
            rc_inst = cli.main(
                ["--projects-root", root.as_posix(), "install"],
                stdout=out_install,
                manager_factory=make_mgr,
            )
            self.assertEqual(rc_inst, 0)
            inst_txt = out_install.getvalue()
            self.assertTrue("Output:" in inst_txt)
            self.assertTrue("com.metaxy.chatx-bridge.plist" in inst_txt)

            (logs_dir / "chatx-bridge.log").write_text(
                "ready on 8766\n", encoding="utf-8"
            )
            out_status = io.StringIO()
            rc_stat = cli.main(
                ["status"],
                stdout=out_status,
                manager_factory=make_mgr,
            )
            self.assertEqual(rc_stat, 0)
            stat_txt = out_status.getvalue()
            self.assertTrue("FRESH" in stat_txt and "Output:" in stat_txt)

            out_json = io.StringIO()
            cli.main(
                ["status", "--json"],
                stdout=out_json,
                manager_factory=make_mgr,
            )
            parsed_status = json.loads(out_json.getvalue())
            self.assertTrue(parsed_status["ok"])

            out_logs = io.StringIO()
            rc_logs = cli.main(
                ["logs", "gemx", "--lines", "10"],
                stdout=out_logs,
                manager_factory=make_mgr,
            )
            self.assertEqual(rc_logs, 0)
            logs_txt = out_logs.getvalue()
            self.assertTrue("ready on 8766" in logs_txt and "Output:" in logs_txt)

            out_uninst = io.StringIO()
            rc_un = cli.main(
                ["uninstall"],
                stdout=out_uninst,
                manager_factory=make_mgr,
            )
            self.assertEqual(rc_un, 0)
            self.assertTrue("Output:" in out_uninst.getvalue())

    def test_flow_logs_grep_cli(self) -> None:
        """Verifies mxy_services.py and chatx_server.py logs -g/--grep/--full/-n."""
        svc_cli = _loadServicesCli()
        srv_script = PROJECT_ROOT / "bin" / "chatx_server.py"
        srv_spec = importlib.util.spec_from_file_location("chelax_server_logs_test", srv_script)
        assert srv_spec is not None and srv_spec.loader is not None
        srv_cli = importlib.util.module_from_spec(srv_spec)
        srv_spec.loader.exec_module(srv_cli)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self._seedWorkspace(root)
            logs_dir = root / "tasks" / "data" / "logs"
            logs_dir.mkdir(parents=True, exist_ok=True)
            lines = [
                "[gemclaw-req #1 a START POST /run-tests projects=todo]",
                *[f" a| ok line {i:02d}" for i in range(1, 14)],
                " a| hit_marker_alpha",
                "[gemclaw-req #1 a DONE 200 ok (1.20s)]",
                "[gemclaw-req #2 b START POST /ingest]",
                " b| HIT_MARKER_BETA",
                "[gemclaw-req #2 b DONE 200 ok (0.15s)]",
            ]
            (logs_dir / "chatx-bridge.log").write_text("\n".join(lines) + "\n", encoding="utf-8")

            out_grep = io.StringIO()
            rc_grep = svc_cli.main(
                ["--projects-root", root.as_posix(), "--logs-dir", logs_dir.as_posix(), "logs", "gemx", "-g", "hit_marker", "-i", "-n", "1"],
                stdout=out_grep,
            )
            self.assertEqual(rc_grep, 0)
            grep_txt = out_grep.getvalue()
            self.assertTrue("HIT_MARKER_BETA" in grep_txt)
            self.assertFalse("hit_marker_alpha" in grep_txt)

            out_srv = io.StringIO()
            rc_srv = srv_cli.main(
                ["logs", "--projects-root", root.as_posix(), "--logs-dir", logs_dir.as_posix(), "-g", "hit_marker_alpha"],
                stdout=out_srv,
            )
            self.assertEqual(rc_srv, 0)
            srv_txt = out_srv.getvalue()
            self.assertTrue("lines condensed" in srv_txt)
            self.assertTrue("hit_marker_alpha" in srv_txt)

            out_full = io.StringIO()
            rc_full = srv_cli.main(
                ["logs", "--projects-root", root.as_posix(), "--logs-dir", logs_dir.as_posix(), "-g", "hit_marker_alpha", "--full"],
                stdout=out_full,
            )
            self.assertEqual(rc_full, 0)
            full_txt = out_full.getvalue()
            self.assertFalse("lines condensed" in full_txt)
            self.assertTrue("ok line 01" in full_txt)

            out_err = io.StringIO()
            rc_bad = svc_cli.main(
                ["--projects-root", root.as_posix(), "--logs-dir", logs_dir.as_posix(), "logs", "gemx", "-g", "[bad"],
                stdout=io.StringIO(),
                stderr=out_err,
            )
            self.assertEqual(rc_bad, 2)
            self.assertTrue("Invalid regex" in out_err.getvalue())

    def test_statePath_defaults(self) -> None:
        """Derives sibling .state.json sidecar path from configured log_path."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            log_path = root / "tasks" / "data" / "logs" / "audio-bridge.log"
            sup = ProcessWatchSupervisor(
                cmd=["python3", "-V"],
                watch_paths=[root],
                log_path=log_path,
            )
            self.assertEqual(
                sup.statePath(),
                (root / "tasks" / "data" / "logs" / "audio-bridge.state.json").resolve(),
            )

    def test_persistChildState_writes(self) -> None:
        """Persists child PID and reload watermark readable by reporter."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            log_path = root / "tasks" / "data" / "logs" / "audio-bridge.log"
            sup = ProcessWatchSupervisor(
                cmd=["python3", "-V"],
                watch_paths=[root],
                log_path=log_path,
                clock_fn=lambda: 1700000500.0,
            )
            written = sup.persistChildState(child_pid=6123, baseline_mtime_ns=100)
            self.assertIsNotNone(written)
            loaded = ServiceDiagnosticReporter.readChildState(
                sup.statePath(), expected_supervisor_pid=os.getpid()
            )
            self.assertEqual(loaded["child_pid"], 6123)
            self.assertEqual(loaded["spawned_at_ns"], 1_700_000_500_000_000_000)
            self.assertEqual(
                loaded["baseline_latest_mtime_ns"], 1_700_000_500_000_000_000
            )

    def test_run_coalesces_burst(self) -> None:
        """Coalesces rapid multi-file mtime bursts and enforces respawn cooldown."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self._seedWorkspace(root)
            mod_a = root / "audio" / "lib" / "Engine.py"
            mod_b = root / "core" / "lib" / "Shared.py"
            log_path = root / "tasks" / "data" / "logs" / "audio-bridge.log"

            mono_now = [100.0]
            sleep_calls: List[float] = []
            spawns: List[int] = []
            burst_step = [0]

            def fake_sleep(dt: float) -> None:
                sleep_calls.append(dt)
                mono_now[0] += dt
                burst_step[0] += 1
                if burst_step[0] == 1:
                    prev_ns = mod_b.stat().st_mtime_ns
                    mod_b.write_text("s = 2\n", encoding="utf-8")
                    st = mod_b.stat()
                    os.utime(mod_b, ns=(st.st_atime_ns, prev_ns + 40_000_000))

            class _ImmediateWatchdog:
                """Fake watchdog firing one reload immediately after first start."""

                def __init__(self, watch_paths: Any, on_shutdown_fn: Any, **_kw: Any) -> None:
                    self._paths = watch_paths
                    self._on_shutdown = on_shutdown_fn

                def latestMtimeNs(self) -> int:
                    return max(
                        p.stat().st_mtime_ns
                        for base in self._paths
                        for p in (base.rglob("*.py") if base.is_dir() else [base])
                    )

                def start(self) -> None:
                    if len(spawns) == 1:
                        prev_ns = mod_a.stat().st_mtime_ns
                        mod_a.write_text("e = 9\n", encoding="utf-8")
                        st = mod_a.stat()
                        os.utime(mod_a, ns=(st.st_atime_ns, prev_ns + 30_000_000))
                        self._on_shutdown()

                def stop(self) -> None:
                    return None

            def fake_popen(_cmd: Sequence[str], cwd: Optional[str] = None) -> Any:
                _ = cwd
                idx = len(spawns) + 1
                spawns.append(idx)
                proc = _FakeChildProc(pid=9100 + idx)
                if idx >= 2:
                    proc.finish(0)
                return proc

            sup = ProcessWatchSupervisor.forAudioxBridge(
                projects_root=root,
                log_path=log_path,
                poll_sec=0.2,
                debounce_sec=1.5,
                burst_quiet_sec=1.0,
                min_respawn_interval_sec=2.0,
                popen_fn=fake_popen,
                list_procs_fn=lambda: [],
                watchdog_factory=_ImmediateWatchdog,
                clock_fn=lambda: 1700001000.0,
                mono_clock_fn=lambda: mono_now[0],
                sleep_fn=fake_sleep,
            )
            rc = sup.run(max_spawns=4)
            self.assertEqual(rc, 0)
            self.assertEqual(spawns, [1, 2])
            self.assertEqual(sup.reloadCount(), 1)
            self.assertGreaterEqual(mono_now[0] - 100.0, 2.0)
            self.assertGreaterEqual(sum(sleep_calls), 1.999)
            loaded = ServiceDiagnosticReporter.readChildState(
                sup.statePath(), expected_supervisor_pid=os.getpid()
            )
            self.assertEqual(loaded["child_pid"], 9102)
            self.assertEqual(loaded["reload_count"], 1)

    def test_flow_oo_granularity_bounds(self) -> None:
        """Verifies ProcessWatchSupervisor passes OoGranularityVerifier."""
        mod_path = (
            PROJECT_ROOT
            / "lib"
            / "python"
            / "mxy"
/ "tasks"
            / "ProcessWatchSupervisor.py"
        )
        verifier = OoGranularityVerifier(PROJECTS_ROOT)
        self.assertEqual(verifier.verify_file(mod_path), [])


if __name__ == "__main__":
    unittest.main()
