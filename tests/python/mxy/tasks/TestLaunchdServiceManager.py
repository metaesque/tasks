"""Unit tests for mxy.tasks.LaunchdServiceManager plist and launchctl control."""

import json
import os
import plistlib
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Dict, List, Sequence, Tuple

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB_PYTHON = PROJECTS_ROOT / "core" / "lib" / "python"
for _lib in (LIB_PYTHON, COMMON_LIB_PYTHON):
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy.tasks.LaunchdServiceManager import LaunchdServiceManager  # noqa: E402
from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402


class TestLaunchdServiceManager(unittest.TestCase):
    """Verifies isolated LaunchAgent plist writes, launchctl calls, and health."""

    @staticmethod
    def _seedWorkspace(root: Path) -> None:
        """Populate minimal todo/common/audiox workspace tree in temp dir."""
        for proj in ("core", "tasks", "audio"):
            for sub in ("bin", "data", "docs", "lib", "tests"):
                (root / proj / sub).mkdir(parents=True, exist_ok=True)
        (root / "tasks" / "bin" / "chatx_bridge.py").write_text(
            "print('gemx')\n", encoding="utf-8"
        )
        (root / "tasks" / "bin" / "mxy_services.py").write_text(
            "print('svc')\n", encoding="utf-8"
        )
        (root / "audio" / "bin" / "prep_interview_audio.py").write_text(
            "print('audiox')\n", encoding="utf-8"
        )
        (root / "tasks" / "lib" / "ModTodo.py").write_text(
            "t = 1\n", encoding="utf-8"
        )
        (root / "core" / "lib" / "ModCommon.py").write_text(
            "c = 1\n", encoding="utf-8"
        )
        (root / "audio" / "lib" / "ModAudio.py").write_text(
            "a = 1\n", encoding="utf-8"
        )

    def test_resolvePythonExe_prefers_venv(self) -> None:
        """Selects executable .venv/bin/python3 without stripping symlink path."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self._seedWorkspace(root)
            venv_bin = root / ".venv" / "bin"
            venv_bin.mkdir(parents=True, exist_ok=True)
            venv_py = venv_bin / "python3"
            venv_py.symlink_to(sys.executable)

            mgr = LaunchdServiceManager(
                projects_root=root,
                launch_agents_dir=root / "agents",
                logs_dir=root / "tasks" / "data" / "logs",
            )
            resolved = mgr.resolvePythonExe()
            self.assertEqual(resolved.as_posix(), venv_py.as_posix())

    def test_serviceSpecs_filters_aliases(self) -> None:
        """Maps short aliases and full com.metaxy.* labels cleanly."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self._seedWorkspace(root)
            mgr = LaunchdServiceManager(
                projects_root=root,
                launch_agents_dir=root / "agents",
            )
            both = mgr.serviceSpecs()
            self.assertEqual(
                [s["slug"] for s in both], ["chatx-bridge", "audio-bridge"]
            )
            only_audio = mgr.serviceSpecs(["audiox"])
            self.assertEqual([s["slug"] for s in only_audio], ["audio-bridge"])
            only_gemx = mgr.serviceSpecs(["com.metaxy.chatx-bridge", "gemx"])
            self.assertEqual([s["slug"] for s in only_gemx], ["chatx-bridge"])
            with self.assertRaises(ValueError):
                mgr.serviceSpecs(["unknown-daemon"])

    def test_buildPlist_gemx_and_audiox(self) -> None:
        """Populates KeepAlive, RunAtLoad, 24576-FD limits, ports, and log paths."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self._seedWorkspace(root)
            logs_dir = root / "tasks" / "data" / "logs"
            mgr = LaunchdServiceManager(
                projects_root=root,
                launch_agents_dir=root / "agents",
                logs_dir=logs_dir,
                python_exe=Path("/opt/venv/bin/python3"),
            )

            gemx_pl = mgr.buildPlist("gemx")
            self.assertEqual(gemx_pl["Label"], "com.metaxy.chatx-bridge")
            self.assertTrue(gemx_pl["RunAtLoad"])
            self.assertTrue(gemx_pl["KeepAlive"])
            self.assertEqual(gemx_pl["WorkingDirectory"], root.as_posix())
            self.assertEqual(
                gemx_pl["SoftResourceLimits"], {"NumberOfFiles": 24576}
            )
            self.assertEqual(
                gemx_pl["HardResourceLimits"], {"NumberOfFiles": 24576}
            )
            self.assertEqual(
                gemx_pl["EnvironmentVariables"]["WMC_LAUNCHD_SERVICE"], "1"
            )
            gemx_args = " ".join(gemx_pl["ProgramArguments"])
            self.assertTrue("--serve" in gemx_args and "--watch-code" in gemx_args)
            self.assertTrue("8766" in gemx_args)

            audio_pl = mgr.buildPlist("audiox")
            self.assertEqual(audio_pl["Label"], "com.metaxy.audio-bridge")
            self.assertEqual(
                audio_pl["SoftResourceLimits"], {"NumberOfFiles": 24576}
            )
            self.assertEqual(
                audio_pl["HardResourceLimits"], {"NumberOfFiles": 24576}
            )
            audio_args = " ".join(audio_pl["ProgramArguments"])
            self.assertTrue("supervise-audio" in audio_args)
            self.assertTrue("8765" in audio_args)

    def test_install_writes_plists_and_boots(self) -> None:
        """Writes valid XML plists in temp LaunchAgents dir and bootstraps jobs."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self._seedWorkspace(root)
            agents_dir = root / "LaunchAgents"
            logs_dir = root / "tasks" / "data" / "logs"
            cmds: List[List[str]] = []

            def fake_cmd(cmd: Sequence[str]) -> Tuple[int, str, str]:
                cmds.append([str(c) for c in cmd])
                if len(cmd) >= 2 and cmd[1] == "bootout":
                    return 3, "", "No such process"
                return 0, "ok", ""

            mgr = LaunchdServiceManager(
                projects_root=root,
                launch_agents_dir=agents_dir,
                logs_dir=logs_dir,
                run_cmd_fn=fake_cmd,
                uid_fn=lambda: 501,
            )
            res = mgr.install()
            self.assertTrue(res["ok"])
            self.assertEqual(len(res["services"]), 2)

            for item in res["services"]:
                plist_file = Path(item["plist_path"])
                log_file = Path(item["log_path"])
                self.assertTrue(plist_file.is_file())
                self.assertTrue(log_file.is_file())
                parsed = plistlib.loads(plist_file.read_bytes())
                self.assertEqual(parsed["Label"], item["label"])

            flat_cmds = [" ".join(c) for c in cmds]
            self.assertTrue(
                any("launchctl bootstrap gui/501" in c for c in flat_cmds)
            )
            self.assertTrue(
                any(
                    "launchctl kickstart -k gui/501/com.metaxy.chatx-bridge" in c
                    for c in flat_cmds
                )
            )

    def test_install_rejects_root_and_polls_unload(self) -> None:
        """Refuses euid==0 sudo calls and polls unload after bootout."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self._seedWorkspace(root)
            agents_dir = root / "LaunchAgents"
            root_cmds: List[List[str]] = []

            sudo_mgr = LaunchdServiceManager(
                projects_root=root,
                launch_agents_dir=agents_dir,
                run_cmd_fn=lambda c: (root_cmds.append(list(c)) or (0, "", "")),
                uid_fn=lambda: 501,
                euid_fn=lambda: 0,
            )
            for action_fn in (
                lambda: sudo_mgr.install(["chatx"]),
                lambda: sudo_mgr.uninstall(["gemx"]),
                lambda: sudo_mgr.start(["gemx"]),
                lambda: sudo_mgr.stop(["gemx"]),
                lambda: sudo_mgr.restart(["gemx"]),
            ):
                res = action_fn()
                self.assertFalse(res["ok"])
                self.assertIn("euid=0", res["error"])
            self.assertEqual(root_cmds, [])
            self.assertFalse(agents_dir.exists())

            sleeps: List[float] = []
            events: List[str] = []
            print_After_bootout = [0]
            in_bootout = [False]

            def delayed_unload_cmd(cmd: Sequence[str]) -> Tuple[int, str, str]:
                op = str(cmd[1])
                events.append(op)
                if op == "bootout":
                    in_bootout[0] = True
                    return 0, "", ""
                if op == "print" and in_bootout[0]:
                    print_After_bootout[0] += 1
                    if print_After_bootout[0] < 3:
                        return 0, "state = shutting down\npid = 1234\n", ""
                    return 113, "", "Could not find service"
                if op == "bootstrap":
                    self.assertGreaterEqual(print_After_bootout[0], 3)
                    return 0, "", ""
                return 0, "", ""

            mgr = LaunchdServiceManager(
                projects_root=root,
                launch_agents_dir=agents_dir,
                run_cmd_fn=delayed_unload_cmd,
                uid_fn=lambda: 501,
                euid_fn=lambda: 501,
                sleep_fn=lambda s: sleeps.append(s),
            )
            ok_res = mgr.install(["gemx"])
            self.assertTrue(ok_res["ok"])
            self.assertTrue(ok_res["services"][0]["unloaded_before_bootstrap"])
            self.assertEqual(len(sleeps), 2)
            b_idx = events.index("bootstrap")
            self.assertEqual(events[:b_idx], ["bootout", "print", "print", "print"])

    def test_uninstall_boots_out_and_unlinks(self) -> None:
        """Boots out LaunchAgents and deletes plist files from agents_dir."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self._seedWorkspace(root)
            agents_dir = root / "LaunchAgents"
            cmds: List[List[str]] = []

            mgr = LaunchdServiceManager(
                projects_root=root,
                launch_agents_dir=agents_dir,
                run_cmd_fn=lambda c: (cmds.append(list(c)) or (0, "", "")),
                uid_fn=lambda: 501,
            )
            mgr.install(["gemx"])
            plist_file = agents_dir / "com.metaxy.chatx-bridge.plist"
            self.assertTrue(plist_file.is_file())

            out = mgr.uninstall(["gemx"])
            self.assertTrue(out["ok"])
            self.assertTrue(out["services"][0]["plist_removed"])
            self.assertFalse(plist_file.exists())

    def test_start_stop_and_restart_cmds(self) -> None:
        """Issues bootstrap/kickstart on start/restart and keeps plist on stop."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self._seedWorkspace(root)
            agents_dir = root / "LaunchAgents"
            loaded_box = [False]
            cmds: List[List[str]] = []

            def fake_cmd(cmd: Sequence[str]) -> Tuple[int, str, str]:
                argv = [str(c) for c in cmd]
                cmds.append(argv)
                if argv[1] == "print":
                    return (0, "state = running\npid = 4422\n", "") if loaded_box[0] else (113, "", "not found")
                if argv[1] == "bootstrap":
                    loaded_box[0] = True
                if argv[1] == "bootout":
                    loaded_box[0] = False
                return 0, "", ""

            mgr = LaunchdServiceManager(
                projects_root=root,
                launch_agents_dir=agents_dir,
                run_cmd_fn=fake_cmd,
                uid_fn=lambda: 502,
            )
            missing_start = mgr.start(["gemx"])
            self.assertFalse(missing_start["ok"])

            mgr.install(["gemx"])
            stop_res = mgr.stop(["gemx"])
            self.assertTrue(stop_res["ok"])
            self.assertTrue(
                (agents_dir / "com.metaxy.chatx-bridge.plist").is_file()
            )

            start_res = mgr.start(["gemx"])
            self.assertTrue(start_res["ok"])
            self.assertTrue(loaded_box[0])

            restart_res = mgr.restart(["gemx"])
            self.assertTrue(restart_res["ok"])
            self.assertTrue(
                any(c[:3] == ["launchctl", "kickstart", "-k"] for c in cmds)
            )

    def test_status_fresh_and_stale_code(self) -> None:
        """Detects running PID, HTTP health, and FRESH vs STALE Python mtimes."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self._seedWorkspace(root)
            agents_dir = root / "LaunchAgents"
            mod_todo = root / "tasks" / "lib" / "ModTodo.py"
            base_ns = mod_todo.stat().st_mtime_ns + 50_000_000

            def fake_cmd(cmd: Sequence[str]) -> Tuple[int, str, str]:
                if cmd[1] == "print":
                    return (
                        0,
                        "{\n\tstate = running\n\tpid = 9182\n\tlast exit code = 0\n}\n",
                        "",
                    )
                return 0, "", ""

            http_map: Dict[str, Tuple[int, str]] = {
                "8766/status": (
                    200,
                    json.dumps(
                        {"ok": True, "watchdog": {"baseline_latest_mtime_ns": base_ns}}
                    ),
                ),
                "8765/status": (404, "not found"),
                "8765/ping": (
                    200,
                    json.dumps({"ok": True, "started_at_ns": base_ns}),
                ),
            }

            def fake_http(url: str, _timeout: float) -> Tuple[int, str]:
                for suffix, resp in http_map.items():
                    if url.endswith(suffix):
                        return resp
                return 0, "unreachable"

            mgr = LaunchdServiceManager(
                projects_root=root,
                launch_agents_dir=agents_dir,
                run_cmd_fn=fake_cmd,
                http_get_fn=fake_http,
                uid_fn=lambda: 501,
            )
            mgr.install()
            st_fresh = mgr.status()
            self.assertTrue(st_fresh["ok"])
            for svc in st_fresh["services"]:
                self.assertEqual(svc["pid"], 9182)
                self.assertTrue(svc["http_ok"])
                self.assertEqual(svc["freshness"], "FRESH")
                self.assertTrue(svc["code_fresh"])

            mod_todo.write_text("t = 2\n", encoding="utf-8")
            cur_st = mod_todo.stat()
            os.utime(mod_todo, ns=(cur_st.st_atime_ns, base_ns + 50_000_000))

            st_stale = mgr.status(["gemx"])
            self.assertFalse(st_stale["ok"])
            gemx_entry = st_stale["services"][0]
            self.assertEqual(gemx_entry["freshness"], "STALE")
            self.assertFalse(gemx_entry["code_fresh"])

    def test_status_prefers_max_started_at_ns(self) -> None:
        """Uses max(baseline_latest_mtime_ns, started_at_ns) to avoid false STALE."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self._seedWorkspace(root)
            agents_dir = root / "LaunchAgents"
            mod_todo = root / "tasks" / "lib" / "ModTodo.py"
            old_ns = mod_todo.stat().st_mtime_ns - 500_000_000
            boot_ns = mod_todo.stat().st_mtime_ns + 10_000_000

            payload_box: Dict[str, object] = {
                "ok": True,
                "started_at_ns": boot_ns,
                "watchdog": {
                    "baseline_latest_mtime_ns": old_ns,
                    "reload_blocked_reason": None,
                },
            }

            def fake_cmd(cmd: Sequence[str]) -> Tuple[int, str, str]:
                if cmd[1] == "print":
                    return 0, "state = running\npid = 7310\n", ""
                return 0, "", ""

            def fake_http(url: str, _timeout: float) -> Tuple[int, str]:
                if url.endswith("8766/status"):
                    return 200, json.dumps(payload_box)
                return 0, "offline"

            mgr = LaunchdServiceManager(
                projects_root=root,
                launch_agents_dir=agents_dir,
                run_cmd_fn=fake_cmd,
                http_get_fn=fake_http,
                uid_fn=lambda: 501,
            )
            mgr.install(["gemx"])
            plist_p = agents_dir / "com.metaxy.chatx-bridge.plist"
            os.utime(plist_p, ns=(old_ns, old_ns))

            st_boot = mgr.status(["gemx"])
            self.assertTrue(st_boot["ok"])
            svc_boot = st_boot["services"][0]
            self.assertEqual(svc_boot["freshness"], "FRESH")
            self.assertEqual(svc_boot["daemon_ref_mtime_ns"], boot_ns)
            self.assertIsNone(svc_boot["reload_blocked_reason"])

            cur_st = mod_todo.stat()
            os.utime(mod_todo, ns=(cur_st.st_atime_ns, boot_ns + 40_000_000))
            payload_box["watchdog"] = {
                "baseline_latest_mtime_ns": old_ns,
                "reload_blocked_reason": "Self-check failed (exit 1): SyntaxError",
            }
            st_blocked = mgr.status(["gemx"])
            self.assertFalse(st_blocked["ok"])
            svc_blocked = st_blocked["services"][0]
            self.assertEqual(svc_blocked["freshness"], "STALE")
            self.assertEqual(
                svc_blocked["reload_blocked_reason"],
                "Self-check failed (exit 1): SyntaxError",
            )

    def test_status_pid_lstart_fallback(self) -> None:
        """Falls back to OS PID start time via ps when /status omits started_at_ns."""
        import datetime

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self._seedWorkspace(root)
            agents_dir = root / "LaunchAgents"
            mod_audio = root / "audio" / "lib" / "ModAudio.py"
            code_dt = datetime.datetime(2026, 12, 14, 11, 0, 0)
            plist_dt = datetime.datetime(2026, 12, 10, 9, 0, 0)
            proc_dt = datetime.datetime(2026, 12, 14, 11, 30, 0)
            stale_dt = datetime.datetime(2026, 12, 14, 12, 0, 0)

            code_ns = int(code_dt.timestamp() * 1_000_000_000)
            plist_ns = int(plist_dt.timestamp() * 1_000_000_000)
            stale_ns = int(stale_dt.timestamp() * 1_000_000_000)
            proc_lstart = proc_dt.strftime("%a %b %d %H:%M:%S %Y")
            for seeded_py in root.rglob("*.py"):
                os.utime(seeded_py, ns=(code_ns, code_ns))
            ps_calls: List[List[str]] = []

            def fake_cmd(cmd: Sequence[str]) -> Tuple[int, str, str]:
                argv = [str(c) for c in cmd]
                if argv[0] == "ps":
                    ps_calls.append(argv)
                    return 0, f"{proc_lstart}\n", ""
                if argv[1] == "print":
                    return 0, "state = running\npid = 8844\n", ""
                if argv[1] == "bootout":
                    return 3, "", "No such process"
                return 0, "", ""

            mgr = LaunchdServiceManager(
                projects_root=root,
                launch_agents_dir=agents_dir,
                run_cmd_fn=fake_cmd,
                http_get_fn=lambda _u, _t: (200, json.dumps({"ok": True})),
                uid_fn=lambda: 501,
                euid_fn=lambda: 501,
            )
            mgr.install(["audiox"])
            plist_p = agents_dir / "com.metaxy.audio-bridge.plist"
            os.utime(plist_p, ns=(plist_ns, plist_ns))

            st = mgr.status(["audiox"])
            self.assertTrue(st["ok"])
            svc = st["services"][0]
            self.assertEqual(svc["freshness"], "FRESH")
            self.assertTrue(svc["code_fresh"])
            self.assertEqual(
                ps_calls, [["ps", "-p", "8844", "-o", "lstart="]]
            )
            self.assertEqual(
                svc["daemon_ref_mtime_ns"],
                int(proc_dt.timestamp() * 1_000_000_000),
            )

            os.utime(mod_audio, ns=(stale_ns, stale_ns))
            st_stale = mgr.status(["audiox"])
            self.assertFalse(st_stale["ok"])
            self.assertEqual(st_stale["services"][0]["freshness"], "STALE")

    def test_status_offline_when_stopped(self) -> None:
        """Reports OFFLINE and unhealthy when launchctl and HTTP are down."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self._seedWorkspace(root)
            mgr = LaunchdServiceManager(
                projects_root=root,
                launch_agents_dir=root / "agents",
                run_cmd_fn=lambda _c: (113, "", "Could not find service"),
                http_get_fn=lambda _u, _t: (0, "Connection refused"),
            )
            st = mgr.status(["audiox"])
            self.assertFalse(st["ok"])
            svc = st["services"][0]
            self.assertFalse(svc["loaded"])
            self.assertFalse(svc["http_ok"])
            self.assertEqual(svc["freshness"], "OFFLINE")

    def test_readLogs_returns_bounded_tail(self) -> None:
        """Reads bounded log tail lines and explicit Output paths."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self._seedWorkspace(root)
            logs_dir = root / "tasks" / "data" / "logs"
            logs_dir.mkdir(parents=True, exist_ok=True)
            gemx_log = logs_dir / "chatx-bridge.log"
            gemx_log.write_text("one\ntwo\nthree\nfour\n", encoding="utf-8")

            mgr = LaunchdServiceManager(
                projects_root=root,
                launch_agents_dir=root / "agents",
                logs_dir=logs_dir,
            )
            res = mgr.readLogs(["gemx"], max_lines=2)
            self.assertTrue(res["ok"])
            entry = res["services"][0]
            self.assertEqual(entry["log_path"], gemx_log.as_posix())
            self.assertTrue(entry["exists"])
            self.assertEqual(entry["tail"], "three\nfour\n")

    def test_status_child_watermark_fresh(self) -> None:
        """Uses supervised child watermark to avoid false STALE on older parent PID."""
        import datetime

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self._seedWorkspace(root)
            agents_dir = root / "LaunchAgents"
            logs_dir = root / "tasks" / "data" / "logs"
            mod_audio = root / "audio" / "lib" / "ModAudio.py"

            parent_dt = datetime.datetime(2026, 12, 14, 9, 0, 0)
            code_dt = datetime.datetime(2026, 12, 14, 11, 0, 0)
            child_dt = datetime.datetime(2026, 12, 14, 11, 5, 0)
            newer_dt = datetime.datetime(2026, 12, 14, 11, 10, 0)

            code_ns = int(code_dt.timestamp() * 1_000_000_000)
            child_ns = int(child_dt.timestamp() * 1_000_000_000)
            newer_ns = int(newer_dt.timestamp() * 1_000_000_000)
            parent_lstart = parent_dt.strftime("%a %b %d %H:%M:%S %Y")
            for seeded_py in root.rglob("*.py"):
                os.utime(seeded_py, ns=(code_ns, code_ns))

            ps_calls: List[List[str]] = []

            def fake_cmd(cmd: Sequence[str]) -> Tuple[int, str, str]:
                argv = [str(c) for c in cmd]
                if argv[0] == "ps":
                    ps_calls.append(argv)
                    return 0, f"{parent_lstart}\n", ""
                if argv[1] == "print":
                    return 0, "state = running\npid = 8844\n", ""
                if argv[1] == "bootout":
                    return 3, "", "No such process"
                return 0, "", ""

            mgr = LaunchdServiceManager(
                projects_root=root,
                launch_agents_dir=agents_dir,
                logs_dir=logs_dir,
                run_cmd_fn=fake_cmd,
                http_get_fn=lambda _u, _t: (200, json.dumps({"ok": True})),
                uid_fn=lambda: 501,
                euid_fn=lambda: 501,
            )
            mgr.install(["audiox"])
            state_file = logs_dir / "audio-bridge.state.json"
            state_file.write_text(
                json.dumps(
                    {
                        "supervisor_pid": 8844,
                        "child_pid": 8912,
                        "spawned_at_ns": child_ns,
                        "baseline_latest_mtime_ns": child_ns,
                        "reload_count": 2,
                    }
                ),
                encoding="utf-8",
            )

            st_fresh = mgr.status(["audiox"])
            self.assertTrue(st_fresh["ok"])
            svc = st_fresh["services"][0]
            self.assertEqual(svc["freshness"], "FRESH")
            self.assertTrue(svc["code_fresh"])
            self.assertEqual(svc["child_pid"], 8912)
            self.assertEqual(svc["state_path"], state_file.as_posix())
            self.assertEqual(svc["daemon_ref_mtime_ns"], child_ns)
            self.assertEqual(ps_calls, [])

            os.utime(mod_audio, ns=(newer_ns, newer_ns))
            st_stale = mgr.status(["audiox"])
            self.assertFalse(st_stale["ok"])
            self.assertEqual(st_stale["services"][0]["freshness"], "STALE")

            os.utime(mod_audio, ns=(code_ns, code_ns))
            state_file.write_text(
                json.dumps(
                    {
                        "supervisor_pid": 9999,
                        "child_pid": 9998,
                        "spawned_at_ns": child_ns,
                        "baseline_latest_mtime_ns": child_ns,
                    }
                ),
                encoding="utf-8",
            )
            st_mismatch = mgr.status(["audiox"])
            self.assertFalse(st_mismatch["ok"])
            self.assertIsNone(st_mismatch["services"][0]["child_pid"])
            self.assertEqual(st_mismatch["services"][0]["freshness"], "STALE")

    def test_flow_wmc_services_supervisor(self) -> None:
        """Verifies wmc_services wires ServiceSupervisor and renders blocks."""
        import importlib.util
        import io

        from mxy.tasks.ServiceSupervisor import ServiceSupervisor

        cli_path = PROJECT_ROOT / "bin" / "mxy_services.py"
        spec = importlib.util.spec_from_file_location("wmc_test_services_cli", cli_path)
        self.assertIsNotNone(spec)
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self._seedWorkspace(root)
            units = root / "systemd_user"
            args = mod.buildParser().parse_args(
                [
                    "--projects-root", root.as_posix(),
                    "--platform", "linux",
                    "--units-dir", units.as_posix(),
                    "status", "gemx",
                ]
            )
            mgr = mod._buildManager(args)
            self.assertIsInstance(mgr, ServiceSupervisor)
            self.assertEqual(mgr.osFamily(), "linux")

            out_buf = io.StringIO()
            err_buf = io.StringIO()

            def fake_factory(_ns: object) -> ServiceSupervisor:
                return ServiceSupervisor(
                    projects_root=root,
                    platform_name="linux",
                    units_dir=units,
                    logs_dir=root / "logs",
                    run_cmd_fn=lambda _c: (
                        0,
                        "LoadState=loaded\nActiveState=active\nSubState=running\nMainPID=5512\n",
                        "",
                    ),
                    http_get_fn=lambda _u, _t: (
                        200,
                        json.dumps(
                            {
                                "ok": True,
                                "started_at_ns": 9_000_000_000_000_000_000,
                                "watchdog": {
                                    "reload_blocked_reason": "Self-check failed (exit 1)"
                                },
                            }
                        ),
                    ),
                    uid_fn=lambda: 1000,
                )

            rc = mod.main(
                ["--projects-root", root.as_posix(), "--platform", "linux", "status", "gemx"],
                stdout=out_buf,
                stderr=err_buf,
                manager_factory=fake_factory,
            )
            self.assertEqual(rc, 1)
            rendered = out_buf.getvalue()
            self.assertTrue(
                "reload_blocked: Self-check failed (exit 1)" in rendered,
                f"Missing reload_blocked in {len(rendered)}B (head={rendered[:140]!r})",
            )

    def test_flow_oo_granularity_bounds(self) -> None:
        """Verifies LaunchdServiceManager passes OoGranularityVerifier."""
        mod_path = (
            PROJECT_ROOT
            / "lib"
            / "python"
            / "mxy"
/ "tasks"
            / "LaunchdServiceManager.py"
        )
        verifier = OoGranularityVerifier(PROJECTS_ROOT)
        self.assertEqual(verifier.verify_file(mod_path), [])


if __name__ == "__main__":
    unittest.main()
