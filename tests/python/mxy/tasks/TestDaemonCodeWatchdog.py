"""Unit tests for mxy.tasks.DaemonCodeWatchdog mtime polling and idle reload."""

import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from typing import List, Tuple

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB_PYTHON = PROJECTS_ROOT / "core" / "lib" / "python"
for _lib in (LIB_PYTHON, COMMON_LIB_PYTHON):
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy.tasks.DaemonCodeWatchdog import DaemonCodeWatchdog  # noqa: E402
from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402


class TestDaemonCodeWatchdog(unittest.TestCase):
    """Verifies snapshot scanning, batch debounce, idle deferral, and re-exec."""

    @staticmethod
    def _bumpMtime(target: Path, content: str, delta_ns: int = 10_000_000) -> None:
        """Write updated text and advance st_mtime_ns deterministically."""
        prev_ns = target.stat().st_mtime_ns if target.exists() else 1_700_000_000_000_000_000
        target.write_text(content, encoding="utf-8")
        cur_st = target.stat()
        next_ns = max(cur_st.st_mtime_ns, prev_ns + delta_ns)
        os.utime(target, ns=(cur_st.st_atime_ns, next_ns))

    def test_snapshot_collects_py_and_skips_ignored(self) -> None:
        """Scans .py roots and explicit scripts while ignoring cache/hidden dirs."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            lib_dir = root / "tasks" / "lib"
            cache_dir = lib_dir / "__pycache__"
            hidden_dir = lib_dir / ".hidden"
            venv_dir = root / "tasks" / ".venv"
            bin_script = root / "tasks" / "bin" / "chatx_bridge.py"

            for folder in (lib_dir, cache_dir, hidden_dir, venv_dir, bin_script.parent):
                folder.mkdir(parents=True, exist_ok=True)

            mod_a = lib_dir / "Alpha.py"
            mod_a.write_text("x = 1\n", encoding="utf-8")
            (lib_dir / "notes.md").write_text("# ignored\n", encoding="utf-8")
            (lib_dir / ".secret.py").write_text("s = 1\n", encoding="utf-8")
            (cache_dir / "Alpha.cpython-313.py").write_text("c = 1\n", encoding="utf-8")
            (hidden_dir / "Ghost.py").write_text("g = 1\n", encoding="utf-8")
            (venv_dir / "Site.py").write_text("v = 1\n", encoding="utf-8")
            bin_script.write_text("print('ok')\n", encoding="utf-8")

            dog = DaemonCodeWatchdog(watch_paths=[lib_dir, bin_script, root / "missing"])
            snap = dog.snapshot()
            self.assertEqual(
                sorted(snap.keys()),
                sorted([mod_a.as_posix(), bin_script.as_posix()]),
            )

    def test_diffSnapshot_detects_mod_add_and_del(self) -> None:
        """Detects modified, newly added, and deleted watched .py files."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            pkg = root / "lib"
            pkg.mkdir(parents=True, exist_ok=True)
            mod_a = pkg / "ModA.py"
            mod_b = pkg / "ModB.py"
            mod_a.write_text("a = 1\n", encoding="utf-8")
            mod_b.write_text("b = 1\n", encoding="utf-8")

            dog = DaemonCodeWatchdog(watch_paths=[pkg])
            self.assertEqual(dog.diffSnapshot(), [])

            self._bumpMtime(mod_a, "a = 2\n")
            self.assertEqual(dog.diffSnapshot(), [mod_a.as_posix()])

            mod_c = pkg / "ModC.py"
            mod_c.write_text("c = 3\n", encoding="utf-8")
            mod_b.unlink()
            self.assertEqual(
                dog.diffSnapshot(),
                sorted([mod_a.as_posix(), mod_b.as_posix(), mod_c.as_posix()]),
            )

    def test_diffSnapshot_seeds_dynamic_roots(self) -> None:
        """Seeds lazily discovered roots without false reload then tracks edits."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            todo_lib = root / "todo_lib"
            qs_lib = root / "qs_lib"
            todo_lib.mkdir(parents=True, exist_ok=True)
            qs_lib.mkdir(parents=True, exist_ok=True)
            (todo_lib / "Core.py").write_text("c = 1\n", encoding="utf-8")
            qs_mod = qs_lib / "Memory.py"
            qs_mod.write_text("m = 1\n", encoding="utf-8")

            extra_roots: List[Path] = []
            dog = DaemonCodeWatchdog(
                watch_paths=[todo_lib],
                roots_fn=lambda: list(extra_roots),
            )
            self.assertEqual(dog.diffSnapshot(), [])

            extra_roots.append(qs_lib)
            self.assertEqual(dog.diffSnapshot(), [])

            self._bumpMtime(qs_mod, "m = 2\n")
            self.assertEqual(dog.diffSnapshot(), [qs_mod.as_posix()])

    def test_pollOnce_debounces_multi_file_batch(self) -> None:
        """Resets quiet-period debounce across staggered multi-file batch writes."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            mod_1 = root / "One.py"
            mod_2 = root / "Two.py"
            mod_1.write_text("v = 1\n", encoding="utf-8")
            mod_2.write_text("v = 1\n", encoding="utf-8")

            now = [10.0]
            shutdowns: List[float] = []
            dog = DaemonCodeWatchdog(
                watch_paths=[root],
                clock_fn=lambda: now[0],
                on_shutdown_fn=lambda: shutdowns.append(now[0]),
                debounce_sec=1.5,
            )

            self._bumpMtime(mod_1, "v = 2\n")
            self.assertFalse(dog.pollOnce())

            now[0] = 11.0
            self._bumpMtime(mod_2, "v = 2\n")
            self.assertFalse(dog.pollOnce())

            now[0] = 12.2
            self.assertFalse(dog.pollOnce())
            self.assertEqual(shutdowns, [])

            now[0] = 12.6
            self.assertTrue(dog.pollOnce())
            self.assertEqual(shutdowns, [12.6])
            self.assertEqual(
                dog.changedFiles(),
                sorted([mod_1.as_posix(), mod_2.as_posix()]),
            )

    def test_pollOnce_waits_until_idle_callback(self) -> None:
        """Defers shutdown while HTTP requests or Seatbelt jobs report busy."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            mod = root / "Worker.py"
            mod.write_text("w = 1\n", encoding="utf-8")

            now = [50.0]
            idle_box = [False]
            shutdown_count = [0]
            dog = DaemonCodeWatchdog(
                watch_paths=[root],
                is_idle_fn=lambda: idle_box[0],
                on_shutdown_fn=lambda: shutdown_count.__setitem__(0, shutdown_count[0] + 1),
                clock_fn=lambda: now[0],
                debounce_sec=1.0,
            )

            self._bumpMtime(mod, "w = 2\n")
            self.assertFalse(dog.pollOnce())

            now[0] = 52.0
            self.assertFalse(dog.pollOnce())
            self.assertFalse(dog.isReloadRequested())
            self.assertEqual(shutdown_count[0], 0)

            idle_box[0] = True
            now[0] = 52.5
            self.assertTrue(dog.pollOnce())
            self.assertTrue(dog.isReloadRequested())
            self.assertEqual(shutdown_count[0], 1)

            self.assertTrue(dog.pollOnce())
            self.assertEqual(shutdown_count[0], 1)

    def test_pollOnce_defers_during_ingest_grace(self) -> None:
        """Defers os.execv reload throughout the 5.0s post-ingest grace window."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            mod = root / "IngestGrace.py"
            mod.write_text("g = 1\n", encoding="utf-8")

            now = [100.0]
            shutdowns: List[float] = []
            dog = DaemonCodeWatchdog(
                watch_paths=[root],
                clock_fn=lambda: now[0],
                on_shutdown_fn=lambda: shutdowns.append(now[0]),
                debounce_sec=1.5,
                post_ingest_grace_sec=5.0,
            )

            self._bumpMtime(mod, "g = 2\n")
            dog.noteIngestActivity()
            self.assertTrue(dog.status()["in_ingest_grace"])
            self.assertFalse(dog.pollOnce())

            now[0] = 102.5
            self.assertFalse(dog.pollOnce())
            self.assertFalse(dog.isReloadRequested())
            self.assertEqual(shutdowns, [])

            now[0] = 104.9
            self.assertFalse(dog.pollOnce())
            self.assertEqual(shutdowns, [])

            now[0] = 105.0
            self.assertTrue(dog.pollOnce())
            self.assertTrue(dog.isReloadRequested())
            self.assertFalse(dog.status()["in_ingest_grace"])
            self.assertEqual(shutdowns, [105.0])

    def test_noteIngestActivity_and_callback_grace(self) -> None:
        """Honors external last_ingest_mono_fn grace window before re-exec."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            mod = root / "ExtGrace.py"
            mod.write_text("x = 1\n", encoding="utf-8")

            now = [40.0]
            ext_ingest: List[float] = [40.0]
            dog = DaemonCodeWatchdog(
                watch_paths=[root],
                clock_fn=lambda: now[0],
                debounce_sec=0.5,
                post_ingest_grace_sec=5.0,
                last_ingest_mono_fn=lambda: ext_ingest[0],
            )
            self._bumpMtime(mod, "x = 2\n")
            now[0] = 43.0
            self.assertFalse(dog.pollOnce())
            now[0] = 45.1
            self.assertTrue(dog.pollOnce())

    def test_pollOnce_inFlight(self) -> None:
        """Defer pollOnce hot-reload while beginInFlight token is active."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            mod = root / "InFlightTarget.py"
            mod.write_text("v = 1\n", encoding="utf-8")

            now = [200.0]
            shutdowns: List[float] = []
            dog = DaemonCodeWatchdog(
                watch_paths=[root],
                clock_fn=lambda: now[0],
                on_shutdown_fn=lambda: shutdowns.append(now[0]),
                debounce_sec=0.5,
            )
            tok = dog.beginInFlight("run-tests")
            self._bumpMtime(mod, "v = 2\n")
            self.assertFalse(dog.pollOnce())

            now[0] = 202.0
            self.assertFalse(dog.pollOnce())
            st_busy = dog.status()
            self.assertTrue(st_busy["in_flight"])
            self.assertEqual(st_busy["in_flight_count"], 1)
            self.assertTrue(st_busy["deferred_in_flight"])
            self.assertEqual(shutdowns, [])

            self.assertTrue(dog.endInFlight(tok))
            self.assertFalse(dog.endInFlight(tok))
            now[0] = 202.5
            self.assertTrue(dog.pollOnce())
            st_done = dog.status()
            self.assertFalse(st_done["in_flight"])
            self.assertFalse(st_done["deferred_in_flight"])
            self.assertEqual(shutdowns, [202.5])

    def test_reexec_inFlight(self) -> None:
        """Defer os.execv inside reexec/reexecIfRequested when in_flight_fn is True."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            mod = root / "ReexecGuard.py"
            mod.write_text("r = 1\n", encoding="utf-8")

            busy = [False]
            reexecs: List[str] = []
            dog = DaemonCodeWatchdog(
                watch_paths=[root],
                reexec_fn=lambda exe, _argv: reexecs.append(exe),
                debounce_sec=0.0,
                in_flight_fn=lambda: busy[0],
            )
            self._bumpMtime(mod, "r = 2\n")
            self.assertTrue(dog.pollOnce())

            busy[0] = True
            self.assertFalse(dog.reexecIfRequested())
            self.assertEqual(reexecs, [])
            self.assertTrue(dog.status()["deferred_in_flight"])

            busy[0] = False
            self.assertTrue(dog.reexecIfRequested())
            self.assertEqual(len(reexecs), 1)
            self.assertFalse(dog.status()["deferred_in_flight"])

    def test_reexecIfRequested_invokes_execv_args(self) -> None:
        """Invokes injected reexec_fn once on caller thread with executable/argv."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            mod = root / "Entry.py"
            mod.write_text("e = 1\n", encoding="utf-8")

            calls: List[Tuple[str, List[str]]] = []
            dog = DaemonCodeWatchdog(
                watch_paths=[root],
                reexec_fn=lambda exe, argv: calls.append((exe, list(argv))),
                debounce_sec=0.0,
                executable="/opt/venv/bin/python3",
                argv=["tasks/bin/chatx_bridge.py", "--serve", "--watch-code"],
            )
            self.assertFalse(dog.reexecIfRequested())
            self.assertEqual(calls, [])

            self._bumpMtime(mod, "e = 2\n")
            self.assertTrue(dog.pollOnce())
            self.assertTrue(dog.reexecIfRequested())
            self.assertEqual(
                calls,
                [
                    (
                        "/opt/venv/bin/python3",
                        [
                            "/opt/venv/bin/python3",
                            "tasks/bin/chatx_bridge.py",
                            "--serve",
                            "--watch-code",
                        ],
                    )
                ],
            )
            dog.reexec()
            self.assertEqual(len(calls), 1)

    def test_start_polls_and_triggers_shutdown(self) -> None:
        """Runs background daemon thread and signals main-thread reload cleanly."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            mod = root / "Live.py"
            mod.write_text("k = 1\n", encoding="utf-8")

            done_ev = threading.Event()
            reexec_threads: List[str] = []
            dog = DaemonCodeWatchdog(
                watch_paths=[root],
                on_shutdown_fn=done_ev.set,
                reexec_fn=lambda _exe, _argv: reexec_threads.append(
                    threading.current_thread().name
                ),
                poll_sec=0.02,
                debounce_sec=0.02,
            )
            dog.start()
            try:
                self.assertTrue(dog.status()["watching"])
                self._bumpMtime(mod, "k = 2\n")
                self.assertTrue(done_ev.wait(timeout=3.0))
                self.assertTrue(dog.reexecIfRequested())
                self.assertEqual(
                    reexec_threads, [threading.current_thread().name]
                )
            finally:
                dog.stop()

    def test_status_and_latestMtimeNs_telemetry(self) -> None:
        """Reports watched file count, baseline latest mtime_ns, and dirty flag."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            mod = root / "Telemetry.py"
            mod.write_text("t = 1\n", encoding="utf-8")
            expected_ns = mod.stat().st_mtime_ns

            dog = DaemonCodeWatchdog(watch_paths=[root], debounce_sec=5.0)
            st = dog.status()
            self.assertEqual(st["watched_files"], 1)
            self.assertEqual(st["baseline_latest_mtime_ns"], expected_ns)
            self.assertFalse(st["dirty"])
            self.assertEqual(dog.latestMtimeNs(), expected_ns)

            self._bumpMtime(mod, "t = 2\n", delta_ns=25_000_000)
            self.assertFalse(dog.pollOnce())
            st_dirty = dog.status()
            self.assertTrue(st_dirty["dirty"])
            self.assertGreater(dog.latestMtimeNs(), expected_ns)

    def test_pollOnce_blocks_failed_self_check(self) -> None:
        """Blocks reload and latches dirty signature until self-check passes."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            mod = root / "Handler.py"
            mod.write_text("OK = True\n", encoding="utf-8")

            now = [100.0]
            canary_calls = [0]
            canary_ok = [False]
            shutdowns = [0]
            reexecs: List[str] = []

            def fake_canary() -> Tuple[bool, str]:
                canary_calls[0] += 1
                if canary_ok[0]:
                    return True, ""
                return False, "SyntaxError in Handler.py line 1"

            dog = DaemonCodeWatchdog(
                watch_paths=[root],
                clock_fn=lambda: now[0],
                on_shutdown_fn=lambda: shutdowns.__setitem__(0, shutdowns[0] + 1),
                reexec_fn=lambda exe, _argv: reexecs.append(exe),
                debounce_sec=1.0,
                self_check_fn=fake_canary,
            )

            self._bumpMtime(mod, "broken = (\n")
            self.assertFalse(dog.pollOnce())
            now[0] = 101.5
            self.assertFalse(dog.pollOnce())
            self.assertEqual(canary_calls[0], 1)
            self.assertFalse(dog.isReloadRequested())
            self.assertEqual(shutdowns[0], 0)
            st_blocked = dog.status()
            self.assertTrue(st_blocked["reload_blocked"])
            self.assertEqual(
                st_blocked["reload_blocked_reason"],
                "SyntaxError in Handler.py line 1",
            )

            now[0] = 103.5
            self.assertFalse(dog.pollOnce())
            self.assertEqual(canary_calls[0], 1)
            dog.reexec()
            self.assertEqual(reexecs, [])

            canary_ok[0] = True
            now[0] = 105.0
            self._bumpMtime(mod, "OK = 'healed'\n", delta_ns=30_000_000)
            self.assertFalse(dog.pollOnce())
            now[0] = 106.5
            self.assertTrue(dog.pollOnce())
            self.assertEqual(canary_calls[0], 2)
            self.assertTrue(dog.isReloadRequested())
            self.assertEqual(shutdowns[0], 1)
            st_healed = dog.status()
            self.assertFalse(st_healed["reload_blocked"])
            self.assertIsNone(st_healed["reload_blocked_reason"])
            self.assertTrue(dog.reexecIfRequested())
            self.assertEqual(len(reexecs), 1)

    def test_runSelfCheck_subprocess_canary(self) -> None:
        """Executes subprocess --self-check argv and captures non-zero failures."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            script = root / "fake_bridge.py"
            target = root / "RouteMod.py"
            target.write_text("VALUE = 1\n", encoding="utf-8")
            script.write_text(
                "import importlib.util, sys\n"
                "from pathlib import Path\n"
                "if '--self-check' in sys.argv:\n"
                f"    p = Path({target.as_posix()!r})\n"
                "    compile(p.read_text(encoding='utf-8'), str(p), 'exec')\n"
                "    raise SystemExit(0)\n",
                encoding="utf-8",
            )

            argv = [
                script.as_posix(),
                "--projects-root",
                root.as_posix(),
                "--project",
                "hcip",
                "--serve",
                "--watch-code",
            ]
            built = DaemonCodeWatchdog.buildSelfCheckArgv(sys.executable, argv)
            self.assertEqual(
                built,
                [
                    sys.executable,
                    script.as_posix(),
                    "--projects-root",
                    root.as_posix(),
                    "--project",
                    "hcip",
                    "--self-check",
                ],
            )

            shutdowns = [0]
            reexecs: List[List[str]] = []
            dog = DaemonCodeWatchdog(
                watch_paths=[target],
                on_shutdown_fn=lambda: shutdowns.__setitem__(0, shutdowns[0] + 1),
                reexec_fn=lambda _exe, full_argv: reexecs.append(list(full_argv)),
                debounce_sec=0.0,
                executable=sys.executable,
                argv=argv,
                enable_self_check=True,
            )

            self._bumpMtime(target, "def broken(:\n")
            self.assertFalse(dog.pollOnce())
            self.assertEqual(shutdowns[0], 0)
            reason = str(dog.status()["reload_blocked_reason"] or "")
            self.assertTrue("SyntaxError" in reason, f"Unexpected reason: {reason!r}")

            self._bumpMtime(target, "VALUE = 42\n", delta_ns=40_000_000)
            self.assertTrue(dog.pollOnce())
            self.assertEqual(shutdowns[0], 1)
            self.assertIsNone(dog.status()["reload_blocked_reason"])
            self.assertTrue(dog.reexecIfRequested())
            self.assertEqual(len(reexecs), 1)

    def test_pollOnce_testgate(self) -> None:
        """Blocks reload when green-test gate fails and unblocks once green."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            mod = root / "BridgeMod.py"
            mod.write_text("X = 1\n", encoding="utf-8")

            now = [10.0]
            tests_green = [False]
            shutdowns = [0]
            reexecs: List[str] = []

            def fake_gate() -> Tuple[bool, str]:
                if tests_green[0]:
                    return True, ""
                return False, "Green-test gate blocked reload: todo failed"

            dog = DaemonCodeWatchdog(
                watch_paths=[root],
                clock_fn=lambda: now[0],
                on_shutdown_fn=lambda: shutdowns.__setitem__(0, shutdowns[0] + 1),
                reexec_fn=lambda exe, _argv: reexecs.append(exe),
                debounce_sec=1.0,
                self_check_fn=lambda: (True, ""),
                test_gate_fn=fake_gate,
            )

            self._bumpMtime(mod, "X = 2\n")
            self.assertFalse(dog.pollOnce())
            now[0] = 11.5
            self.assertFalse(dog.pollOnce())
            self.assertEqual(shutdowns[0], 0)
            st_red = dog.status()
            self.assertTrue(st_red["reload_blocked"])
            self.assertFalse(st_red["test_gate_ok"])
            self.assertEqual(
                st_red["reload_blocked_reason"],
                "Green-test gate blocked reload: todo failed",
            )

            tests_green[0] = True
            now[0] = 12.0
            self.assertTrue(dog.pollOnce())
            self.assertEqual(shutdowns[0], 1)
            st_ok = dog.status()
            self.assertFalse(st_ok["reload_blocked"])
            self.assertTrue(st_ok["test_gate_ok"])
            self.assertIsNone(st_ok["reload_blocked_reason"])
            self.assertTrue(dog.reexecIfRequested())
            self.assertEqual(len(reexecs), 1)

    def test_pollOnce_ledger(self) -> None:
        """Uses ReloadTestGate ledger on projects_root to gate and unblock."""
        import json

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            mod = root / "tasks" / "lib" / "Demo.py"
            mod.parent.mkdir(parents=True, exist_ok=True)
            mod.write_text("V = 1\n", encoding="utf-8")
            run_p = root / "tasks" / "data" / "last_test_run.json"
            run_p.parent.mkdir(parents=True, exist_ok=True)
            run_p.write_text(
                json.dumps(
                    {
                        "ok": False,
                        "exit_code": 1,
                        "mtime": 1700001000.0,
                        "projects": ["tasks"],
                        "failed_projects": ["tasks"],
                    }
                ),
                encoding="utf-8",
            )

            dog = DaemonCodeWatchdog(
                watch_paths=[mod],
                debounce_sec=0.0,
                projects_root=root,
                enable_test_gate=True,
                self_check_fn=lambda: (True, ""),
            )
            self._bumpMtime(mod, "V = 2\n")
            self.assertFalse(dog.pollOnce())
            self.assertTrue(dog.status()["reload_blocked"])
            self.assertFalse(dog.status()["test_gate_ok"])

            run_p.write_text(
                json.dumps(
                    {
                        "ok": True,
                        "exit_code": 0,
                        "mtime": 1700001100.0,
                        "projects": ["tasks"],
                        "passed_projects": ["tasks"],
                        "failed_projects": [],
                    }
                ),
                encoding="utf-8",
            )
            st_now = run_p.stat()
            os.utime(run_p, ns=(st_now.st_atime_ns, st_now.st_mtime_ns + 50_000_000))
            self.assertTrue(dog.pollOnce())
            self.assertTrue(dog.status()["test_gate_ok"])
            self.assertIsNone(dog.status()["reload_blocked_reason"])

    def test_reexec_testgate(self) -> None:
        """Blocks os.execv inside reexec if test_gate_fn turns red."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            mod = root / "GateReexec.py"
            mod.write_text("R = 1\n", encoding="utf-8")

            gate_ok = [True]
            reexecs: List[str] = []
            dog = DaemonCodeWatchdog(
                watch_paths=[root],
                reexec_fn=lambda exe, _argv: reexecs.append(exe),
                debounce_sec=0.0,
                test_gate_fn=lambda: (gate_ok[0], "" if gate_ok[0] else "Tests failed"),
            )
            self._bumpMtime(mod, "R = 2\n")
            self.assertTrue(dog.pollOnce())

            gate_ok[0] = False
            self.assertFalse(dog.reexecIfRequested())
            self.assertEqual(reexecs, [])
            self.assertEqual(dog.status()["reload_blocked_reason"], "Tests failed")
            self.assertFalse(dog.status()["test_gate_ok"])

    def test_flow_oo_granularity_bounds(self) -> None:
        """Verifies DaemonCodeWatchdog passes OoGranularityVerifier constraints."""
        mod_path = (
            PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "DaemonCodeWatchdog.py"
        )
        verifier = OoGranularityVerifier(PROJECTS_ROOT)
        self.assertEqual(verifier.verify_file(mod_path), [])


if __name__ == "__main__":
    unittest.main()
