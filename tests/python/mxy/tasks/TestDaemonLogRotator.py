"""Unit tests for mxy.tasks.DaemonLogRotator and gemx_bridge watch wiring."""

import importlib.util
import io
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from typing import Any, Dict, List
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB_PYTHON = PROJECTS_ROOT / "core" / "lib" / "python"
for _lib in (LIB_PYTHON, COMMON_LIB_PYTHON):
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy.tasks.BridgeConcurrencyCoordinator import (  # noqa: E402
    BridgeConcurrencyCoordinator,
)
from mxy.tasks.DaemonLogRotator import DaemonLogRotator  # noqa: E402
from mxy.tasks.HodoBridgeHandler import HodoBridgeHandler  # noqa: E402
from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402


class _FakeBridge:
    """Isolated bridge double carrying locks and runtime box for idle checks."""

    _INGEST_LOCK = threading.Lock()
    _BUNDLE_LOCK = threading.Lock()
    _LAUNCH_LOCK = threading.Lock()
    _FIFO_WAITERS: List[threading.Event] = []
    _BRIDGE_RUNTIME_BOX: Dict[str, Any] = {"fifo_busy": False, "active_op": None}


def _loadGemxBridgeCli() -> Any:
    """Import tasks/bin/chatx_bridge.py dynamically for CLI tests."""
    script = PROJECT_ROOT / "bin" / "chatx_bridge.py"
    spec = importlib.util.spec_from_file_location("gemx_bridge_watch_test", script)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestDaemonLogRotator(unittest.TestCase):
    """Verifies bounded copy-truncate rotation, idle gates, and CLI flags."""

    def setUp(self) -> None:
        """Reset fake bridge locks and coordinator state before each test."""
        BridgeConcurrencyCoordinator.reset_state(_FakeBridge)
        _FakeBridge._FIFO_WAITERS = []
        _FakeBridge._BRIDGE_RUNTIME_BOX["fifo_busy"] = False
        _FakeBridge._BRIDGE_RUNTIME_BOX["active_op"] = None
        _FakeBridge._BRIDGE_RUNTIME_BOX["last_ingest_mono"] = None
        _FakeBridge.last_ingest_mono = None  # type: ignore[attr-defined]
        _FakeBridge._CODE_WATCHDOG = None  # type: ignore[attr-defined]

    def tearDown(self) -> None:
        """Reset fake bridge coordinator state after each test."""
        BridgeConcurrencyCoordinator.reset_state(_FakeBridge)

    def test_rotateIfNeeded_cascades_and_truncates(self) -> None:
        """Cascades .1/.2 backups and truncates active inode in place."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            log_file = root / "logs" / "chatx-bridge.log"
            log_file.parent.mkdir(parents=True, exist_ok=True)
            rot = DaemonLogRotator(log_file, max_bytes=300, backup_count=2)

            log_file.write_text("short line\n", encoding="utf-8")
            self.assertFalse(rot.rotateIfNeeded())

            payload_a = "A" * 340 + "\n"
            log_file.write_text(payload_a, encoding="utf-8")
            orig_inode = log_file.stat().st_ino
            self.assertTrue(rot.rotateIfNeeded())
            self.assertEqual(log_file.stat().st_size, 0)
            self.assertEqual(log_file.stat().st_ino, orig_inode)

            b1, b2 = rot.backupPaths()
            self.assertTrue(b1.is_file())
            self.assertFalse(b2.is_file())
            self.assertTrue("AAAA" in b1.read_text(encoding="utf-8"))

            payload_b = "B" * 340 + "\n"
            log_file.write_text(payload_b, encoding="utf-8")
            self.assertTrue(rot.rotateIfNeeded())
            self.assertTrue("BBBB" in b1.read_text(encoding="utf-8"))
            self.assertTrue("AAAA" in b2.read_text(encoding="utf-8"))

    def test_appendText_rotates_over_max_bytes(self) -> None:
        """Creates parent dir, appends UTF-8 entries, and rotates at cap."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            log_file = root / "data" / "logs" / "audio-bridge.log"
            rot = DaemonLogRotator(log_file, max_bytes=280, backup_count=3)

            rot.appendText("hello-one\n")
            self.assertTrue("hello-one" in log_file.read_text(encoding="utf-8"))

            rot.appendText("X" * 300 + "\n")
            self.assertEqual(log_file.stat().st_size, 0)
            b1 = rot.backupPaths()[0]
            self.assertTrue("hello-one" in b1.read_text(encoding="utf-8"))

    def test_readTail_bounds_lines_and_bytes(self) -> None:
        """Returns trailing N lines within max_bytes and empty when absent."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            log_file = root / "bridge.log"
            rot = DaemonLogRotator(log_file)
            self.assertEqual(rot.readTail(), "")

            entries = [f"line-{idx:03d}" for idx in range(1, 25)]
            log_file.write_text("\n".join(entries) + "\n", encoding="utf-8")
            tail = rot.readTail(max_lines=4, max_bytes=512)
            self.assertEqual(
                tail,
                "line-021\nline-022\nline-023\nline-024\n",
            )

    def test_isLaunchdEnv_filters_terminal_xpc(self) -> None:
        """Accepts MetaClaw launchd env vars and rejects macOS Terminal XPC."""
        self.assertFalse(DaemonLogRotator.isLaunchdEnv({}))
        self.assertFalse(DaemonLogRotator.isLaunchdEnv({"XPC_SERVICE_NAME": "0"}))
        self.assertFalse(
            DaemonLogRotator.isLaunchdEnv(
                {"XPC_SERVICE_NAME": "application.com.apple.Terminal.123"}
            )
        )
        self.assertTrue(
            DaemonLogRotator.isLaunchdEnv({"WMC_LAUNCHD_SERVICE": "1"})
        )
        self.assertTrue(
            DaemonLogRotator.isLaunchdEnv(
                {"XPC_SERVICE_NAME": "com.metaxy.chatx-bridge"}
            )
        )

    def test_resolveDynamicWatchRoots_qs_import(self) -> None:
        """Includes qs/lib only when directory exists and mxy.qs is active."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            qs_py = root / "qs" / "lib" / "python"
            qs_py.mkdir(parents=True, exist_ok=True)
            qs_lib = root / "qs" / "lib"

            self.assertEqual(
                DaemonLogRotator.resolveDynamicWatchRoots(
                    root, modules={"sys": sys}, sys_path=[]
                ),
                [],
            )
            self.assertEqual(
                DaemonLogRotator.resolveDynamicWatchRoots(
                    root,
                    modules={"mxy.qs.MemoryStore": object()},
                    sys_path=[],
                ),
                [qs_lib],
            )
            self.assertEqual(
                DaemonLogRotator.resolveDynamicWatchRoots(
                    root, modules={}, sys_path=[qs_py.as_posix()]
                ),
                [qs_lib],
            )

    def test_isBridgeIdle_tracks_locks_and_ops(self) -> None:
        """Reports busy when HTTP requests, locks, FIFO, or RW jobs are active."""
        self.assertTrue(DaemonLogRotator.isBridgeIdle(_FakeBridge, 0))
        self.assertFalse(DaemonLogRotator.isBridgeIdle(_FakeBridge, 1))

        _FakeBridge._INGEST_LOCK.acquire()
        try:
            self.assertFalse(DaemonLogRotator.isBridgeIdle(_FakeBridge, 0))
        finally:
            _FakeBridge._INGEST_LOCK.release()

        _FakeBridge._BRIDGE_RUNTIME_BOX["fifo_busy"] = True
        self.assertFalse(DaemonLogRotator.isBridgeIdle(_FakeBridge, 0))
        _FakeBridge._BRIDGE_RUNTIME_BOX["fifo_busy"] = False

        BridgeConcurrencyCoordinator.set_operation(
            route="/run-tests",
            phase="testing",
            session_id="gemx:1",
            scopes=["todo"],
            bridge_cls=_FakeBridge,
        )
        self.assertFalse(DaemonLogRotator.isBridgeIdle(_FakeBridge, 0))
        BridgeConcurrencyCoordinator.clear_operation(bridge_cls=_FakeBridge)

        tok, _ = BridgeConcurrencyCoordinator.acquire_locks(
            "/run-tests",
            BridgeConcurrencyCoordinator.MODE_TEST,
            ["todo"],
            "gemx:2",
            bridge_cls=_FakeBridge,
        )
        self.assertFalse(DaemonLogRotator.isBridgeIdle(_FakeBridge, 0))
        BridgeConcurrencyCoordinator.release_locks(tok, bridge_cls=_FakeBridge)
        self.assertTrue(DaemonLogRotator.isBridgeIdle(_FakeBridge, 0))

    def test_isBridgeIdle_post_ingest_grace(self) -> None:
        """Holds bridge busy for 5.0s after ingest activity then releases."""
        now = [200.0]
        self.assertTrue(
            DaemonLogRotator.isBridgeIdle(
                _FakeBridge, 0, post_ingest_grace_sec=5.0, clock_fn=lambda: now[0]
            )
        )
        stamp = DaemonLogRotator.recordIngestActivity(
            _FakeBridge, clock_fn=lambda: now[0]
        )
        self.assertEqual(stamp, 200.0)
        self.assertEqual(_FakeBridge.last_ingest_mono, 200.0)  # type: ignore[attr-defined]
        self.assertFalse(
            DaemonLogRotator.isBridgeIdle(
                _FakeBridge, 0, post_ingest_grace_sec=5.0, clock_fn=lambda: now[0]
            )
        )
        now[0] = 204.95
        self.assertFalse(
            DaemonLogRotator.isBridgeIdle(
                _FakeBridge, 0, post_ingest_grace_sec=5.0, clock_fn=lambda: now[0]
            )
        )
        now[0] = 205.0
        self.assertTrue(
            DaemonLogRotator.isBridgeIdle(
                _FakeBridge, 0, post_ingest_grace_sec=5.0, clock_fn=lambda: now[0]
            )
        )

    def test_recordIngestActivity_notifies_dog(self) -> None:
        """Propagates ingest timestamps to subclasses, owners, and watchdogs."""
        notes: List[Any] = []

        class _StubDog:
            def noteIngestActivity(self, ts: Any = None) -> None:
                notes.append(ts)

        bound = type("_BoundBridge", (_FakeBridge,), {})
        bound._CODE_WATCHDOG = _StubDog()  # type: ignore[attr-defined]
        DaemonLogRotator.recordIngestActivity(bound, mono_ts=315.5)
        self.assertEqual(_FakeBridge.last_ingest_mono, 315.5)  # type: ignore[attr-defined]
        self.assertEqual(_FakeBridge._BRIDGE_RUNTIME_BOX["last_ingest_mono"], 315.5)
        self.assertEqual(notes, [315.5])

    def test_flow_gemx_bridge_watch_flags_and_reload(self) -> None:
        """Parses --watch-code/--no-watch-code and closes server before reexec."""
        cli = _loadGemxBridgeCli()
        parsed_default = cli.build_parser().parse_args(["--serve"])
        self.assertIsNone(parsed_default.watch_code)
        self.assertTrue(
            cli.build_parser().parse_args(["--serve", "--watch-code"]).watch_code
        )
        self.assertFalse(
            cli.build_parser()
            .parse_args(["--serve", "--no-watch-code"])
            .watch_code
        )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            for proj in ("core", "hcip", "tasks"):
                for sub in ("bin", "data", "docs", "lib", "tests"):
                    (root / proj / sub).mkdir(parents=True, exist_ok=True)
            watched_py = root / "tasks" / "lib" / "SampleMod.py"
            watched_py.write_text("v = 1\n", encoding="utf-8")
            log_file = root / "tasks" / "data" / "logs" / "chatx-bridge.log"
            log_file.parent.mkdir(parents=True, exist_ok=True)
            log_file.write_text("L" * 600, encoding="utf-8")

            events: List[str] = []

            class _StubServer:
                def server_close(self) -> None:
                    events.append("server_close")

                def shutdown(self) -> None:
                    events.append("shutdown")

            stub_srv = _StubServer()
            hodo_sys_mod = sys.modules["mxy.tasks.HodoBridgeHandler"]
            orig_srv_cls = getattr(hodo_sys_mod, "ThreadingHTTPServer")

            def fake_serve(*_args: Any, **_kwargs: Any) -> None:
                patched_cls = getattr(hodo_sys_mod, "ThreadingHTTPServer")
                self.assertIsNot(patched_cls, orig_srv_cls)
                events.append("serve_enter")

            out_buf = io.StringIO()
            with mock.patch.object(
                HodoBridgeHandler, "serve_forever", side_effect=fake_serve
            ):
                rc = cli.main(
                    [
                        "--projects-root",
                        str(root),
                        "--serve",
                        "--watch-code",
                        "--log-file",
                        str(log_file),
                    ],
                    stdout=out_buf,
                    reexec_fn=lambda exe, argv: events.append(
                        f"reexec:{exe}:{len(argv)}"
                    ),
                    server_hook_fn=lambda reg: reg(stub_srv),
                    force_reload_for_test=True,
                )
            self.assertEqual(rc, 0)
            self.assertIs(getattr(hodo_sys_mod, "ThreadingHTTPServer"), orig_srv_cls)
            self.assertEqual(events[0], "serve_enter")
            self.assertTrue("server_close" in events)
            self.assertTrue(events[-1].startswith("reexec:"))
            close_idx = events.index("server_close")
            self.assertLess(close_idx, len(events) - 1)
            self.assertTrue("reloading" in out_buf.getvalue())

    def test_flow_oo_granularity_bounds(self) -> None:
        """Verifies DaemonLogRotator passes OoGranularityVerifier bounds."""
        mod_path = (
            PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "DaemonLogRotator.py"
        )
        verifier = OoGranularityVerifier(PROJECTS_ROOT)
        self.assertEqual(verifier.verify_file(mod_path), [])


if __name__ == "__main__":
    unittest.main()
