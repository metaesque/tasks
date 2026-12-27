"""Unit tests for mxy.tasks.ServiceDiagnosticReporter."""

import datetime
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List, Sequence, Tuple

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB_PYTHON = PROJECTS_ROOT / "core" / "lib" / "python"
for _lib in (LIB_PYTHON, COMMON_LIB_PYTHON):
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.ServiceDiagnosticReporter import ServiceDiagnosticReporter  # noqa: E402


class _FakeServiceManager:
    """In-memory LaunchdServiceManager test double for diagnose()."""

    def __init__(self, status_res: Dict[str, Any], logs_res: Dict[str, Any]) -> None:
        """Bind canned status() and readLogs() responses."""
        self._status = status_res
        self._logs = logs_res

    def status(self, _names: Any = None) -> Dict[str, Any]:
        """Return canned launchd status dictionary."""
        return dict(self._status)

    def readLogs(self, _names: Any = None, max_lines: int = 80) -> Dict[str, Any]:
        """Return canned service log tails dictionary."""
        _ = max_lines
        return dict(self._logs)


class TestServiceDiagnosticReporter(unittest.TestCase):
    """Verifies child watermark freshness, ps parsing, and unified diagnostics."""

    @staticmethod
    def _seedWorkspace(root: Path) -> None:
        """Create isolated todo/common/gemx/audiox tree for offline checks."""
        for proj in ("core", "tasks", "chatx", "audio"):
            for sub in ("bin", "data", "docs", "lib", "tests"):
                (root / proj / sub).mkdir(parents=True, exist_ok=True)
        (root / "core" / "bin" / "sync_vendor.py").write_text("pass\n", encoding="utf-8")
        (root / "tasks" / "bin" / "bump_version.py").write_text("pass\n", encoding="utf-8")
        (root / "chatx" / "bin" / "check_gemx.py").write_text("pass\n", encoding="utf-8")
        (root / "tasks" / "lib" / "python" / "mxy" / "tasks").mkdir(parents=True, exist_ok=True)
        (root / "tasks" / "lib" / "python" / "mxy" / "tasks" / "HodoBridgeHandler.py").write_text(
            'BRIDGE_VERSION = "1.14.0"\n', encoding="utf-8"
        )
        (root / "chatx" / "manifest.json").write_text(
            json.dumps({"version": "1.14.0"}), encoding="utf-8"
        )

    def test_defaultStatePath(self) -> None:
        """Maps daemon log file to sibling .state.json sidecar path."""
        lp = Path("/tmp/logs/audio-bridge.log")
        self.assertEqual(
            ServiceDiagnosticReporter.defaultStatePath(lp),
            Path("/tmp/logs/audio-bridge.state.json"),
        )
        no_ext = Path("/tmp/logs/audiox")
        self.assertEqual(
            ServiceDiagnosticReporter.defaultStatePath(no_ext),
            Path("/tmp/logs/audiox.state.json"),
        )

    def test_readChildState(self) -> None:
        """Loads valid child state JSON and rejects mismatched supervisor PID."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            sp = root / "audio-bridge.state.json"
            self.assertEqual(ServiceDiagnosticReporter.readChildState(sp), {})
            sp.write_text("{broken", encoding="utf-8")
            self.assertEqual(ServiceDiagnosticReporter.readChildState(sp), {})

            payload = {
                "supervisor_pid": 4200,
                "child_pid": 4299,
                "spawned_at_ns": 1_700_000_000_000_000_000,
                "baseline_latest_mtime_ns": 1_700_000_000_000_000_500,
            }
            sp.write_text(json.dumps(payload), encoding="utf-8")
            self.assertEqual(
                ServiceDiagnosticReporter.readChildState(sp, expected_supervisor_pid=4200)["child_pid"],
                4299,
            )
            self.assertEqual(
                ServiceDiagnosticReporter.readChildState(sp, expected_supervisor_pid=9999),
                {},
            )

    def test_parsePsLstartNs(self) -> None:
        """Parses standard macOS ps lstart and ISO timestamps into epoch ns."""
        dt = datetime.datetime(2026, 12, 17, 14, 30, 0)
        expected_ns = int(dt.timestamp() * 1_000_000_000)
        lstart = dt.strftime("%a %b %d %H:%M:%S %Y")
        self.assertEqual(ServiceDiagnosticReporter.parsePsLstartNs(lstart), expected_ns)
        self.assertEqual(ServiceDiagnosticReporter.parsePsLstartNs("2026-12-17 14:30:00"), expected_ns)
        self.assertEqual(ServiceDiagnosticReporter.parsePsLstartNs("not-a-date"), 0)

    def test_evaluateCodeFreshness_child(self) -> None:
        """Uses persisted child watermark so child auto-reload reports FRESH."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            mod = root / "Engine.py"
            mod.write_text("x = 1\n", encoding="utf-8")
            code_ns = mod.stat().st_mtime_ns
            log_path = root / "audio-bridge.log"
            state_path = ServiceDiagnosticReporter.defaultStatePath(log_path)
            state_path.write_text(
                json.dumps(
                    {
                        "supervisor_pid": 5001,
                        "child_pid": 5088,
                        "spawned_at_ns": code_ns + 50_000_000,
                        "baseline_latest_mtime_ns": code_ns + 50_000_000,
                    }
                ),
                encoding="utf-8",
            )
            spec = {
                "watch_paths": [root],
                "log_path": log_path,
                "plist_path": root / "missing.plist",
            }
            fresh, ok, latest_ns, ref_ns = ServiceDiagnosticReporter.evaluateCodeFreshness(
                spec=spec,
                is_online=True,
                http_payload={"ok": True},
                pid=5001,
                run_cmd_fn=lambda _c: (0, "Mon Dec 01 00:00:00 2026\n", ""),
            )
            self.assertEqual(fresh, "FRESH")
            self.assertTrue(ok)
            self.assertEqual(latest_ns, code_ns)
            self.assertEqual(ref_ns, code_ns + 50_000_000)

            os.utime(mod, ns=(code_ns, code_ns + 90_000_000))
            stale, ok_stale, _, _ = ServiceDiagnosticReporter.evaluateCodeFreshness(
                spec=spec,
                is_online=True,
                http_payload={"ok": True},
                pid=5001,
            )
            self.assertEqual(stale, "STALE")
            self.assertFalse(ok_stale)

    def test_probePidStartNs(self) -> None:
        """Queries ps -p pid -o lstart= through injected runner."""
        calls: List[List[str]] = []

        def fake_cmd(cmd: Sequence[str]) -> Tuple[int, str, str]:
            calls.append(list(cmd))
            return 0, "Thu Dec 17 12:00:00 2026\n", ""

        ns = ServiceDiagnosticReporter.probePidStartNs(7712, run_cmd_fn=fake_cmd)
        self.assertGreater(ns, 0)
        self.assertEqual(calls, [["ps", "-p", "7712", "-o", "lstart="]])
        self.assertEqual(ServiceDiagnosticReporter.probePidStartNs(None), 0)

    def test_probeBridgeStatus(self) -> None:
        """Measures /status latency, version parity, active ops, and leases."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self._seedWorkspace(root)
            ticks = iter([10.0, 10.0125])

            def fake_http(_url: str, _t: float) -> Tuple[int, str]:
                return 200, json.dumps(
                    {
                        "running_bridge_version": "1.14.0",
                        "active_operations": [{"route": "/ingest"}],
                        "leases": {"active_count": 2},
                    }
                )

            rep = ServiceDiagnosticReporter(
                projects_root=root,
                http_get_fn=fake_http,
                mono_clock_fn=lambda: next(ticks),
            )
            probe = rep.probeBridgeStatus()
            self.assertTrue(probe["ok"])
            self.assertAlmostEqual(probe["latency_ms"], 12.5, places=1)
            self.assertEqual(probe["active_ops"], 1)
            self.assertEqual(probe["active_leases"], 2)
            self.assertFalse(probe["version_drift"])

    def test_probeBridgeStatus_blocked(self) -> None:
        """Surfaces watchdog.reload_blocked_reason and marks bridge degraded."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self._seedWorkspace(root)

            def fake_http(_url: str, _t: float) -> Tuple[int, str]:
                return 200, json.dumps(
                    {
                        "running_bridge_version": "1.14.0",
                        "watchdog": {
                            "reload_blocked": True,
                            "reload_blocked_reason": "Green-test gate blocked reload: todo",
                        },
                    }
                )

            rep = ServiceDiagnosticReporter(projects_root=root, http_get_fn=fake_http)
            probe = rep.probeBridgeStatus()
            self.assertFalse(probe["ok"])
            self.assertTrue(probe["reload_blocked"])
            self.assertEqual(
                probe["reload_blocked_reason"],
                "Green-test gate blocked reload: todo",
            )

    def test_runReadOnlyChecks(self) -> None:
        """Executes check_gemx, sync_vendor, and bump_version read-only commands."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self._seedWorkspace(root)
            invoked: List[List[str]] = []

            def fake_cmd(cmd: Sequence[str]) -> Tuple[int, str, str]:
                argv = [str(c) for c in cmd]
                invoked.append(argv)
                if any("bump_version.py" in a for a in argv):
                    return 1, "", "version mismatch"
                return 0, "all green\n", ""

            rep = ServiceDiagnosticReporter(projects_root=root, run_cmd_fn=fake_cmd)
            checks = rep.runReadOnlyChecks()
            by_name = {c["name"]: c for c in checks}
            self.assertEqual(by_name["check_gemx"]["status"], "PASS")
            self.assertEqual(by_name["sync_vendor"]["status"], "PASS")
            self.assertEqual(by_name["bump_version"]["status"], "FAIL")
            self.assertTrue(any("--allow-pinned" in " ".join(c) for c in invoked))

    def test_extractRecentLogErrors(self) -> None:
        """Filters error lines from log tails and bounds result length."""
        logs = [
            {
                "slug": "chatx-bridge",
                "tail": "INFO ready\nERROR disk full\nTraceback (most recent call last):\n",
            },
            {
                "slug": "audio-bridge",
                "tail": "ok\nstatus code=STALE\n",
            },
        ]
        errs = ServiceDiagnosticReporter.extractRecentLogErrors(logs, max_errors=2)
        self.assertEqual(len(errs), 2)
        self.assertEqual(errs[0]["slug"], "chatx-bridge")
        self.assertEqual(errs[1]["slug"], "audio-bridge")

    def test_diagnose(self) -> None:
        """Aggregates launchd status, port-8766 probe, checks, and log errors."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self._seedWorkspace(root)
            fake_mgr = _FakeServiceManager(
                status_res={
                    "ok": True,
                    "services": [
                        {
                            "slug": "chatx-bridge",
                            "port": 8766,
                            "state": "running",
                            "pid": 1001,
                            "http_ok": True,
                            "http_code": 200,
                            "http_route": "/status",
                            "freshness": "FRESH",
                        }
                    ],
                },
                logs_res={
                    "ok": True,
                    "services": [{"slug": "chatx-bridge", "tail": "INFO boot ok\n"}],
                },
            )
            rep = ServiceDiagnosticReporter(
                projects_root=root,
                service_manager=fake_mgr,
                run_cmd_fn=lambda _c: (0, "OK\n", ""),
                http_get_fn=lambda _u, _t: (
                    200,
                    json.dumps({"running_bridge_version": "1.14.0", "leases": {"active_count": 0}}),
                ),
            )
            res = rep.diagnose()
            self.assertTrue(res["ok"])
            self.assertEqual(len(res["checks"]), 3)
            self.assertEqual(res["recent_errors"], [])

    def test_formatReport(self) -> None:
        """Renders concise single-screen report with services, bridge, and checks."""
        report = {
            "ok": False,
            "services": [
                {
                    "slug": "audio-bridge",
                    "port": 8765,
                    "state": "running",
                    "pid": 2001,
                    "child_pid": 2055,
                    "http_ok": True,
                    "http_code": 200,
                    "http_route": "/status",
                    "freshness": "FRESH",
                }
            ],
            "bridge": {
                "http_code": 200,
                "latency_ms": 4.2,
                "running_version": "1.14.0",
                "disk_bridge_version": "1.14.0",
                "version_drift": False,
                "active_ops": 0,
                "active_leases": 1,
            },
            "checks": [
                {"name": "sync_vendor", "status": "FAIL", "duration_ms": 18.0, "summary": "drift"}
            ],
            "recent_errors": [{"slug": "chatx-bridge", "line": "ERROR timeout"}],
        }
        rendered = ServiceDiagnosticReporter.formatReport(report)
        for needle in (
            "[wmc-services DIAGNOSE] DEGRADED",
            "pid=2001/child=2055",
            "Bridge 8766: HTTP 200 4.2ms",
            "[FAIL] sync_vendor",
            "ERROR timeout",
        ):
            self.assertTrue(
                needle in rendered,
                f"Missing {needle!r} in {len(rendered)}B (head={rendered[:120]!r})",
            )

    def test_formatReport_blocked(self) -> None:
        """Renders watchdog reload_blocked_reason lines in single-screen status."""
        report = {
            "ok": False,
            "services": [
                {
                    "slug": "chatx-bridge",
                    "port": 8766,
                    "state": "running",
                    "pid": 3001,
                    "http_ok": True,
                    "http_code": 200,
                    "http_route": "/status",
                    "freshness": "STALE",
                    "reload_blocked_reason": "Self-check failed (exit 1)",
                }
            ],
            "bridge": {
                "http_code": 200,
                "latency_ms": 3.1,
                "running_version": "1.14.0",
                "disk_bridge_version": "1.14.0",
                "version_drift": False,
                "active_ops": 0,
                "active_leases": 0,
                "reload_blocked_reason": "Green-test gate blocked reload: todo",
            },
            "checks": [],
            "recent_errors": [],
        }
        rendered = ServiceDiagnosticReporter.formatReport(report)
        for needle in (
            "reload_blocked: Self-check failed (exit 1)",
            "reload_blocked: Green-test gate blocked reload: todo",
        ):
            self.assertTrue(
                needle in rendered,
                f"Missing {needle!r} in {len(rendered)}B (head={rendered[:120]!r})",
            )

    def test_flow_oo_granularity(self) -> None:
        """Verifies ServiceDiagnosticReporter satisfies OoGranularityVerifier."""
        mod_path = (
            PROJECT_ROOT
            / "lib"
            / "python"
            / "mxy"
/ "tasks"
            / "ServiceDiagnosticReporter.py"
        )
        verifier = OoGranularityVerifier(PROJECTS_ROOT)
        self.assertEqual(verifier.verify_file(mod_path), [])


if __name__ == "__main__":
    unittest.main()
