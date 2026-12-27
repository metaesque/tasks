"""Unit tests for mxy.tasks.ServiceSupervisor across darwin, linux, and windows."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import List, Sequence, Tuple

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB_PYTHON = PROJECTS_ROOT / "core" / "lib" / "python"
for _lib in (LIB_PYTHON, COMMON_LIB_PYTHON):
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.ServiceSupervisor import ServiceSupervisor  # noqa: E402


class TestServiceSupervisor(unittest.TestCase):
    """Single-SUT tests with 100% dependency-injected OS command runners."""

    @staticmethod
    def _seedWorkspace(root: Path) -> None:
        """Create minimal todo and audiox files for unit rendering and mtime."""
        (root / "tasks" / "bin").mkdir(parents=True, exist_ok=True)
        (root / "tasks" / "lib").mkdir(parents=True, exist_ok=True)
        (root / "core" / "lib").mkdir(parents=True, exist_ok=True)
        (root / "audio" / "bin").mkdir(parents=True, exist_ok=True)
        (root / "audio" / "lib").mkdir(parents=True, exist_ok=True)
        (root / "tasks" / "bin" / "chatx_bridge.py").write_text("x = 1\n", encoding="utf-8")
        (root / "tasks" / "bin" / "mxy_services.py").write_text("x = 1\n", encoding="utf-8")
        (root / "tasks" / "lib" / "Core.py").write_text("x = 1\n", encoding="utf-8")

    def test_install_darwin(self) -> None:
        """Delegates darwin install to launchd with zero live launchctl calls."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self._seedWorkspace(root)
            calls: List[List[str]] = []

            def fake_cmd(cmd: Sequence[str]) -> Tuple[int, str, str]:
                argv = [str(c) for c in cmd]
                calls.append(argv)
                if argv[:2] == ["launchctl", "bootout"]:
                    return 3, "", "No such process"
                return 0, "", ""

            sup = ServiceSupervisor(
                projects_root=root,
                platform_name="darwin",
                units_dir=root / "agents",
                logs_dir=root / "logs",
                run_cmd_fn=fake_cmd,
                uid_fn=lambda: 501,
                euid_fn=lambda: 501,
                sleep_fn=lambda _s: None,
            )
            res = sup.install(["gemx"])
            self.assertTrue(res["ok"])
            self.assertEqual(res["platform"], "darwin")
            self.assertTrue(Path(res["services"][0]["unit_path"]).is_file())
            self.assertTrue(any(c[:2] == ["launchctl", "bootstrap"] for c in calls))

    def test_install_linux(self) -> None:
        """Writes systemd --user unit and calls systemctl --user without root."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self._seedWorkspace(root)
            calls: List[List[str]] = []

            def fake_cmd(cmd: Sequence[str]) -> Tuple[int, str, str]:
                calls.append([str(c) for c in cmd])
                return 0, "", ""

            sup = ServiceSupervisor(
                projects_root=root,
                platform_name="linux",
                units_dir=root / "systemd_user",
                logs_dir=root / "logs",
                run_cmd_fn=fake_cmd,
                uid_fn=lambda: 1000,
                euid_fn=lambda: 1000,
            )
            res = sup.install(["gemx"])
            self.assertTrue(res["ok"])
            unit_p = Path(res["services"][0]["unit_path"])
            self.assertTrue(unit_p.is_file())
            unit_text = unit_p.read_text(encoding="utf-8")
            self.assertTrue(
                "LimitNOFILE=24576" in unit_text,
                f"Missing LimitNOFILE in {len(unit_text)}B",
            )
            self.assertEqual(
                calls,
                [
                    ["systemctl", "--user", "daemon-reload"],
                    ["systemctl", "--user", "enable", "--now", "metaxy-chatx-bridge.service"],
                ],
            )

    def test_install_root(self) -> None:
        """Refuses linux user-unit mutations when euid=0 with zero commands."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self._seedWorkspace(root)
            calls: List[List[str]] = []
            sup = ServiceSupervisor(
                projects_root=root,
                platform_name="linux",
                units_dir=root / "systemd_user",
                logs_dir=root / "logs",
                run_cmd_fn=lambda c: (calls.append(list(c)) or (0, "", "")),
                uid_fn=lambda: 0,
                euid_fn=lambda: 0,
            )
            res = sup.install(["gemx"])
            self.assertFalse(res["ok"])
            self.assertEqual(calls, [])

    def test_status_linux(self) -> None:
        """Parses systemctl --user show and surfaces watchdog.reload_blocked_reason."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self._seedWorkspace(root)
            mod_ns = (root / "tasks" / "lib" / "Core.py").stat().st_mtime_ns

            def fake_cmd(_cmd: Sequence[str]) -> Tuple[int, str, str]:
                return (
                    0,
                    "LoadState=loaded\nActiveState=active\nSubState=running\nMainPID=4321\nExecMainStatus=0\n",
                    "",
                )

            def fake_http(_url: str, _t: float) -> Tuple[int, str]:
                return (
                    200,
                    json.dumps(
                        {
                            "ok": True,
                            "started_at_ns": mod_ns + 50_000_000,
                            "watchdog": {
                                "baseline_latest_mtime_ns": mod_ns + 50_000_000,
                                "reload_blocked_reason": "Green-test gate blocked reload: todo",
                            },
                        }
                    ),
                )

            sup = ServiceSupervisor(
                projects_root=root,
                platform_name="linux",
                units_dir=root / "systemd_user",
                logs_dir=root / "logs",
                run_cmd_fn=fake_cmd,
                http_get_fn=fake_http,
                uid_fn=lambda: 1000,
            )
            st = sup.status(["gemx"])
            self.assertFalse(st["ok"])
            svc = st["services"][0]
            self.assertEqual(svc["pid"], 4321)
            self.assertEqual(svc["state"], "running")
            self.assertEqual(
                svc["reload_blocked_reason"],
                "Green-test gate blocked reload: todo",
            )

    def test_flow_windows_lifecycle(self) -> None:
        """Verifies windows install, status, stop, and uninstall via fake runner."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self._seedWorkspace(root)
            units = root / "win_services"
            calls: List[List[str]] = []

            def fake_cmd(cmd: Sequence[str]) -> Tuple[int, str, str]:
                argv = [str(c) for c in cmd]
                calls.append(argv)
                if argv[0] == "powershell.exe":
                    (units / "metaxy-chatx-bridge.pid").write_text("9012\n", encoding="utf-8")
                    return 0, "9012\n", ""
                if argv[0] == "tasklist":
                    return 0, '"python.exe","9012","Console","1","20,000 K"\n', ""
                return 0, "", ""

            mod_ns = (root / "tasks" / "lib" / "Core.py").stat().st_mtime_ns
            sup = ServiceSupervisor(
                projects_root=root,
                platform_name="win32",
                units_dir=units,
                logs_dir=root / "logs",
                run_cmd_fn=fake_cmd,
                http_get_fn=lambda _u, _t: (200, json.dumps({"started_at_ns": mod_ns + 10_000})),
            )
            self.assertTrue(sup.install(["gemx"])["ok"])
            self.assertTrue((units / "metaxy-chatx-bridge.ps1").is_file())
            self.assertTrue((units / "metaxy-chatx-bridge.cmd").is_file())

            st = sup.status(["gemx"])
            self.assertTrue(st["ok"])
            self.assertEqual(st["services"][0]["pid"], 9012)

            self.assertTrue(sup.stop(["gemx"])["ok"])
            self.assertTrue(any(c[:3] == ["taskkill", "/PID", "9012"] for c in calls))
            self.assertTrue(sup.uninstall(["gemx"])["ok"])
            self.assertFalse((units / "metaxy-chatx-bridge.ps1").exists())

    def test_readLogs(self) -> None:
        """Reads bounded log tail on linux without launching OS daemons."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self._seedWorkspace(root)
            logs = root / "logs"
            logs.mkdir(parents=True, exist_ok=True)
            (logs / "chatx-bridge.log").write_text("line1\nline2\n", encoding="utf-8")
            sup = ServiceSupervisor(
                projects_root=root,
                platform_name="linux",
                units_dir=root / "u",
                logs_dir=logs,
                run_cmd_fn=lambda _c: (0, "", ""),
            )
            res = sup.readLogs(["gemx"], max_lines=10)
            self.assertTrue(res["ok"])
            self.assertEqual(res["services"][0]["tail"], "line1\nline2\n")

    def test_flow_oo_granularity(self) -> None:
        """Verifies ServiceSupervisor passes OoGranularityVerifier bounds."""
        mod_path = (
            PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "ServiceSupervisor.py"
        )
        verifier = OoGranularityVerifier(PROJECTS_ROOT)
        self.assertEqual(verifier.verify_file(mod_path), [])


if __name__ == "__main__":
    unittest.main()
