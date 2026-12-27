"""Unit tests for mxy.tasks.ExecRunner process-group kill, Windows fallback, & staging."""

import io
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB_PYTHON = PROJECTS_ROOT / "core" / "lib" / "python"
for _lib in (LIB_PYTHON, COMMON_LIB_PYTHON):
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy.tasks.BridgeComposerQueueService import BridgeComposerQueueService  # noqa: E402
from mxy.tasks.BridgeConcurrencyCoordinator import BridgeConcurrencyCoordinator  # noqa: E402
from mxy.tasks.BridgeIngestAndQuarantineRoutes import BridgeIngestAndQuarantineRoutes  # noqa: E402
from mxy.tasks.BridgeRuntimeCoordinator import BridgeRuntimeCoordinator  # noqa: E402
from mxy.tasks.ExecQueueStore import ExecQueueStore  # noqa: E402
from mxy.tasks.ExecRunner import ExecRunner  # noqa: E402
from mxy.tasks.KvPadBuilder import KvPadBuilder  # noqa: E402
from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.OsPlatformAdapter import OsPlatformAdapter  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class TestExecRunner(unittest.TestCase):
    """Verify POSIX/Windows process-group kill, PATCH 409 immunity, and 10,240B pad split."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for proj in ("tasks", "chatx", "hcip"):
            for req in WorkspacePaths.FORMAL_PROJECT_DIRS:
                (self.root / proj / req).mkdir(parents=True, exist_ok=True)
        self.paths = WorkspacePaths(projects_root=self.root)
        self.paths.ensure_dirs()
        BridgeConcurrencyCoordinator.reset_state()
        self.out = io.StringIO()
        self.store = ExecQueueStore(self.paths)
        self.composer = BridgeComposerQueueService(self.paths, stdout=self.out)
        self.runner = ExecRunner(
            self.paths, store=self.store, composer_service=self.composer, stdout=self.out
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_run_item_inline_and_hash_refresh(self) -> None:
        mod_rel = "tasks/lib/python/mxy/tasks/SampleCalc.py"
        mod_abs = self.root / mod_rel
        mod_abs.parent.mkdir(parents=True, exist_ok=True)
        mod_abs.write_text(
            "class SampleCalc:\n"
            "    def add(self) -> int:\n"
            "        return 1\n\n"
            "    def mult(self) -> int:\n"
            "        return 2\n",
            encoding="utf-8",
        )
        broker = BridgeRuntimeCoordinator.get_session_broker(self.paths)
        broker.record_reads("gemx:77", [mod_rel], tab_id=77, chat_scope="/app/c77")
        gen_before = BridgeConcurrencyCoordinator.bump_workspace_generation()

        self.store.enqueue_block(
            {
                "cwd": ".",
                "command": (
                    f"{sys.executable} -c \"from pathlib import Path; "
                    f"p = Path('{mod_rel}'); "
                    f"p.write_text(p.read_text().replace('return 1', 'return 10')); "
                    f"print('updated SampleCalc')\""
                ),
            },
            chat_scope="/app/c77",
            session_id="gemx:77",
            tab_id=77,
        )
        res = self.runner.run_item("#1", mode="stage", gear="MED")
        self.assertTrue(res["ok"])
        self.assertIn(mod_rel, res["changed_files"])
        self.assertEqual(res["composer_item"]["file_count"], 0)
        self.assertIn("updated SampleCalc", res["composer_item"]["prompt"])
        self.assertGreater(
            BridgeConcurrencyCoordinator.bump_workspace_generation(), gen_before + 1
        )

        ticks5 = "\x60" * 5
        patch_payload = (
            f"{ticks5}text\n"
            f"[PATCH:{mod_rel}]\n"
            "@@ replace SampleCalc.mult\n"
            "def mult(self) -> int:\n"
            "    return 20\n"
            f"[/PATCH:{mod_rel}]\n"
            f"{ticks5}\n"
        )
        code, ing_res = BridgeIngestAndQuarantineRoutes.execute_ingest(
            self.paths,
            raw_text=patch_payload,
            origin_session_id="gemx:77",
            origin_tab_id=77,
            origin_chat_scope="/app/c77",
        )
        self.assertEqual(code, 200, msg=str(ing_res))
        final_src = mod_abs.read_text(encoding="utf-8")
        self.assertIn("return 10", final_src)
        self.assertIn("return 20", final_src)

    def test_run_item_over_10kb_attaches_pad(self) -> None:
        self.store.enqueue_block(
            f"{sys.executable} -c \"print('Z' * 11500)\"",
            chat_scope="/app/big",
            tab_id=12,
        )
        res = self.runner.run_item("#1", mode="send", focus_browser=True)
        self.assertTrue(res["ok"])
        self.assertGreater(res["output_bytes"], ExecRunner.INLINE_MAX_BYTES)
        comp = res["composer_item"]
        self.assertTrue(comp["should_send"])
        self.assertTrue(comp["focus_browser"])
        self.assertEqual(comp["file_count"], 1)
        spec = comp["file_specs"][0]
        pads = KvPadBuilder.parse_file_eof_pads(spec["content"])
        self.assertEqual(len(pads), 1)

    def test_kill_running_terminates_pgroup(self) -> None:
        import os as _os
        import signal as _signal

        pg_calls = []
        popen_kwargs = {}

        class _FakeProc:
            def __init__(self, r_fd: int, w_fd: int) -> None:
                self.pid = 98765
                self._w_fd = w_fd
                self.stdout = _os.fdopen(r_fd, "rb", buffering=0)
                self._rc = None

            def poll(self):
                return self._rc

            def wait(self, timeout=None):
                _ = timeout
                return -15 if self._rc is None else self._rc

            def close_writer(self) -> None:
                if self._w_fd >= 0:
                    _os.close(self._w_fd)
                    self._w_fd = -1
                self._rc = -15

        holder = {}

        def fake_popen(_argv, **kwargs):
            popen_kwargs.update(kwargs)
            r_fd, w_fd = _os.pipe()
            _os.write(w_fd, b"started\n")
            fp = _FakeProc(r_fd, w_fd)
            holder["proc"] = fp
            return fp

        def fake_killpg(pgid: int, sig: int) -> None:
            pg_calls.append((pgid, sig))
            holder["proc"].close_writer()

        unit_runner = ExecRunner(
            self.paths,
            store=self.store,
            composer_service=self.composer,
            stdout=self.out,
            popen_fn=fake_popen,
            killpg_fn=fake_killpg,
        )
        self.store.enqueue_block("sleep 10")
        result_box = {}

        def _bg_unit() -> None:
            result_box["unit"] = unit_runner.run_item("#1", stage_output=False)

        t_unit = threading.Thread(target=_bg_unit)
        t_unit.start()
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            cur = self.store.get_item("#1")
            if cur and cur.get("status") == "RUNNING":
                break
            time.sleep(0.02)

        self.assertTrue(popen_kwargs.get("start_new_session"))
        kill_res = unit_runner.kill_running("#1")
        self.assertTrue(kill_res["ok"])
        t_unit.join(timeout=3.0)
        self.assertFalse(t_unit.is_alive())
        self.assertEqual(pg_calls, [(98765, _signal.SIGTERM)])
        self.assertTrue(result_box["unit"]["killed"])
        self.assertEqual(result_box["unit"]["item"]["status"], ExecQueueStore.STATUS_KILLED)

        self.store.enqueue_block(
            f"{sys.executable} -c \"import time; print('live', flush=True); time.sleep(1.2)\""
        )
        t_live = threading.Thread(
            target=lambda: result_box.setdefault(
                "live", self.runner.run_item("#2", stage_output=False)
            )
        )
        t_live.start()
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            cur2 = self.store.get_item("#2")
            if cur2 and cur2.get("status") == "RUNNING":
                break
            time.sleep(0.02)
        self.assertTrue(self.runner.kill_running("#2")["ok"])
        t_live.join(timeout=3.0)
        self.assertFalse(t_live.is_alive())
        self.assertEqual(result_box["live"]["item"]["status"], ExecQueueStore.STATUS_KILLED)

    def test_run_item_windows_readline_and_kill(self) -> None:
        win_calls = {}
        sent_signals = []

        class _WinProc:
            def __init__(self) -> None:
                self.pid = 4455
                self._gate = threading.Event()
                self._lines = [b"win-line-1\r\n", b"win-line-2\r\n"]
                self.stdout = self

            def fileno(self) -> int:
                return 99

            def readline(self) -> bytes:
                if self._lines:
                    return self._lines.pop(0)
                self._gate.wait(timeout=2.0)
                return b""

            def close(self) -> None:
                self._gate.set()

            def send_signal(self, sig: int) -> None:
                sent_signals.append(sig)
                self._gate.set()

            def poll(self):
                return 0 if self._gate.is_set() else None

            def wait(self, timeout=None):
                _ = timeout
                return 0

        def fake_win_popen(argv, **kwargs):
            win_calls["argv"] = list(argv)
            win_calls["kwargs"] = dict(kwargs)
            return _WinProc()

        win_adp = OsPlatformAdapter(
            "win32",
            environ={"COMSPEC": r"C:\Windows\System32\cmd.exe"},
            popen_fn=fake_win_popen,
        )
        win_runner = ExecRunner(
            self.paths,
            store=self.store,
            composer_service=self.composer,
            stdout=self.out,
            popen_fn=fake_win_popen,
            killpg_fn=None,
            os_adapter=win_adp,
        )
        self.store.enqueue_block("echo hello")
        out_box = {}
        t_win = threading.Thread(
            target=lambda: out_box.setdefault(
                "res", win_runner.run_item("#1", stage_output=False)
            )
        )
        t_win.start()
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            cur = self.store.get_item("#1")
            if cur and cur.get("status") == "RUNNING":
                break
            time.sleep(0.02)

        k_res = win_runner.kill_running("#1")
        self.assertTrue(k_res["ok"])
        t_win.join(timeout=3.0)
        self.assertIn("creationflags", win_calls["kwargs"])
        self.assertNotIn("start_new_session", win_calls["kwargs"])
        self.assertEqual(win_calls["argv"][0], r"C:\Windows\System32\cmd.exe")
        self.assertEqual(len(sent_signals), 1)
        self.assertIn("win-line-1", out_box["res"]["output"])
        self.assertTrue(out_box["res"]["killed"])

    def test_run_item_honors_queued_mode_and_cli(self) -> None:
        import importlib.util
        import json
        from http.server import BaseHTTPRequestHandler, HTTPServer

        self.store.enqueue_block(
            {"cwd": ".", "command": f"{sys.executable} -c \"print('queued-send')\"", "mode": "send"},
            chat_scope="/app/qsend",
        )
        res = self.runner.run_item("#1", mode="stage")
        self.assertTrue(res["ok"])
        self.assertEqual(res["composer_item"]["mode"], "send")
        self.assertTrue(res["composer_item"]["should_send"])

        self.store.enqueue_block(
            {"cwd": ".", "command": f"{sys.executable} -c \"print('cli-auth')\"", "mode": "send"}
        )
        expected_tok = self.store.ensure_auth_token()
        captured_headers = {}
        paths_ref = self.paths

        class _AuthExecHandler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                raw_len = int(self.headers.get("Content-Length") or "0")
                payload = json.loads(self.rfile.read(raw_len).decode("utf-8"))
                captured_headers.update({k.lower(): v for k, v in self.headers.items()})
                code, out_pay = BridgeComposerQueueService.execute_exec_queue_request(
                    paths_ref, payload, headers=self.headers
                )
                enc = json.dumps(out_pay).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(enc)))
                self.end_headers()
                self.wfile.write(enc)

            def log_message(self, _fmt: str, *_args: object) -> None:
                return

        srv = HTTPServer(("127.0.0.1", 0), _AuthExecHandler)
        port = srv.server_address[1]
        t_srv = threading.Thread(target=srv.serve_forever, daemon=True)
        t_srv.start()
        try:
            spec = importlib.util.spec_from_file_location(
                "gemx_exec_cli", PROJECT_ROOT / "bin" / "chatx_exec.py"
            )
            assert spec is not None and spec.loader is not None
            cli_mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(cli_mod)
            cli_out, cli_err = io.StringIO(), io.StringIO()
            rc = cli_mod.main(
                [
                    "--projects-root",
                    str(self.root),
                    "--bridge-url",
                    f"http://127.0.0.1:{port}",
                    "--run",
                    "#2",
                ],
                stdout=cli_out,
                stderr=cli_err,
            )
            self.assertEqual(rc, 0, msg=cli_err.getvalue())
            self.assertEqual(captured_headers.get("x-wmc-exec-token"), expected_tok)
            self.assertNotIn("origin", captured_headers)
            items = self.composer.list_items(include_terminal=True)
            self.assertEqual(items[-1]["mode"], "send")
        finally:
            srv.shutdown()
            srv.server_close()

    def test_build_exec_env_venv(self) -> None:
        """Verify EXEC env prepends lexical and resolved venv bin without duplicates."""
        import os as _os

        venv_bin = self.root / ".venv" / "bin"
        venv_bin.mkdir(parents=True, exist_ok=True)
        real_bin = self.root / "brew_bin"
        real_bin.mkdir(parents=True, exist_ok=True)
        real_py = real_bin / "python3.14"
        real_py.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        real_py.chmod(0o755)
        venv_py = venv_bin / "python3"
        venv_py.symlink_to(real_py)

        base_path = _os.pathsep.join(
            ["/usr/bin", str(venv_bin), str(real_bin), "/bin", "/usr/bin"]
        )
        env = ExecRunner.build_exec_env(
            base_env={"PATH": base_path, "CUSTOM_FLAG": "keep-me"},
            executable=str(venv_py),
        )
        parts = env["PATH"].split(_os.pathsep)
        self.assertEqual(parts[0], str(venv_bin))
        self.assertEqual(parts[1], str(real_bin))
        self.assertEqual(parts[2:], ["/usr/bin", "/bin"])
        self.assertEqual(env["CUSTOM_FLAG"], "keep-me")

        seen_kwargs = {}

        class _StubProc:
            pid = 1234
            stdout = io.BytesIO(b"ok\n")

            def poll(self):
                return 0

            def wait(self, timeout=None):
                _ = timeout
                return 0

        def _fake_popen(_argv, **kwargs):
            seen_kwargs.update(kwargs)
            return _StubProc()

        custom_runner = ExecRunner(
            self.paths,
            store=self.store,
            composer_service=self.composer,
            stdout=self.out,
            popen_fn=_fake_popen,
            env={"PATH": "/usr/bin:/bin", "WMC_CALLER": "yes"},
        )
        self.store.enqueue_block("echo env-check")
        res = custom_runner.run_item("#1", stage_output=False)
        self.assertTrue(res["ok"])
        passed_env = seen_kwargs.get("env") or {}
        self.assertEqual(passed_env.get("WMC_CALLER"), "yes")
        self.assertEqual(
            passed_env["PATH"].split(_os.pathsep)[0],
            str(Path(_os.path.abspath(sys.executable)).parent),
        )

    def test_run_item_drain(self) -> None:
        """Verify _read_fd_live drains buffered pipe bytes when child exits after timeout."""
        import os as _os
        import select as _select
        from unittest import mock

        r_fd, w_fd = _os.pipe()
        payload = (b"Z" * 11500) + b"\n"
        state = {"closed_w": False}

        class _FastExitProc:
            pid = 43210

            def __init__(self) -> None:
                self.stdout = _os.fdopen(r_fd, "rb", buffering=0)

            def poll(self):
                if not state["closed_w"]:
                    _os.write(w_fd, payload)
                    _os.close(w_fd)
                    state["closed_w"] = True
                return 0

            def wait(self, timeout=None):
                _ = timeout
                return 0

        real_select = _select.select
        calls = {"n": 0}

        def _timeout_first_select(rlist, wlist, xlist, timeout=None):
            calls["n"] += 1
            if calls["n"] == 1:
                return ([], [], [])
            return real_select(rlist, wlist, xlist, timeout)

        try:
            race_runner = ExecRunner(
                self.paths,
                store=self.store,
                composer_service=self.composer,
                stdout=self.out,
                popen_fn=lambda *_a, **_kw: _FastExitProc(),
            )
            self.store.enqueue_block("echo race-drain", chat_scope="/app/race")
            with mock.patch("select.select", side_effect=_timeout_first_select):
                res = race_runner.run_item("#1", mode="send")
            self.assertTrue(res["ok"])
            self.assertGreater(res["output_bytes"], ExecRunner.INLINE_MAX_BYTES)
            self.assertEqual(res["composer_item"]["file_count"], 1)
        finally:
            if not state["closed_w"]:
                _os.close(w_fd)

    def test_satisfies_oo_granularity_bounds(self) -> None:
        verifier = OoGranularityVerifier(PROJECTS_ROOT)
        src_path = PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "ExecRunner.py"
        violations = verifier.inspect_python_file(
            "tasks/lib/python/mxy/tasks/ExecRunner.py",
            src_path.read_text(encoding="utf-8"),
        )
        self.assertEqual(violations, [])


if __name__ == "__main__":
    unittest.main()
