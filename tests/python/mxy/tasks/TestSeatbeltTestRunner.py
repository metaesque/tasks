"""Unit tests for mxy.tasks.SeatbeltTestRunner Seatbelt jail, OO ratchet, & temp roots."""

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from typing import Any, List

PROJECT_ROOT = Path(__file__).resolve().parents[4]
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB_PYTHON = PROJECT_ROOT.parent / "core" / "lib" / "python"
for _lib in (LIB_PYTHON, COMMON_LIB_PYTHON):
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy.tasks.FileAttributionLedger import FileAttributionLedger  # noqa: E402
from mxy.tasks.ProbeRunner import ProbeRunner  # noqa: E402
from mxy.tasks.SeatbeltTestRunner import SeatbeltTestRunner  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class TestSeatbeltTestRunner(unittest.TestCase):
    """Verifies Seatbelt write denial, OO granularity static check, and temp-root fallback."""

    _SYNTHETIC_OO_DEPS = (
        "OoGranularityVerifier.py",
        "SymbolPatchApplier.py",
        "ClassConstantAndImportIndexer.py",
        "JsCallSpanIndexer.py",
        "CodeValidator.py",
        "WorkspacePaths.py",
    )

    def _stage_synthetic_oo_deps(self, include_init: bool = False) -> None:
        """Stage cached OO verifier stub files into the temporary workspace."""
        todo_pkg = self.root / "tasks" / "lib" / "python" / "mxy" / "tasks"
        todo_pkg.mkdir(parents=True, exist_ok=True)
        for mod_name, src in self._OO_DEP_SRCS.items():
            (todo_pkg / mod_name).write_text(src, encoding="utf-8")
        if include_init:
            (todo_pkg / "__init__.py").write_text("", encoding="utf-8")

    @classmethod
    def setUpClass(cls) -> None:
        """Cache static workspace source assets once per test class."""
        cls._RUNNER_SRC = (PROJECT_ROOT / "bin" / "run_tests.py").read_text(encoding="utf-8")
        cls._OO_DEP_SRCS = {
            mod: (PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / mod).read_text(encoding="utf-8")
            for mod in cls._SYNTHETIC_OO_DEPS
        }
        cls._GI_SRC = (
            PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "GitignoreHygieneVerifier.py"
        ).read_text(encoding="utf-8")
        cls._TODO_GI_SRC = (PROJECT_ROOT / ".gitignore").read_text(encoding="utf-8")

    def _inproc_oo_cmd(self, argv: List[str], **_kwargs: Any) -> subprocess.CompletedProcess:
        """Execute OoGranularityVerifier in-process and stub unit runs deterministically."""
        from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier

        if any("OoGranularityVerifier.py" in tok for tok in argv):
            only_files = None
            if "--files" in argv:
                only_files = [f for f in argv[argv.index("--files") + 1].split(",") if f]
            all_p = "--all" in argv
            projs = [
                tok for idx, tok in enumerate(argv[2:], 2)
                if not tok.startswith("-") and argv[idx - 1] not in ("--projects-root", "--files")
            ]
            res = OoGranularityVerifier(self.root).verify_projects(
                projs or None, all_projects=all_p, only_files=only_files
            )
            rep = OoGranularityVerifier.format_report(res)
            return subprocess.CompletedProcess(
                argv, 0 if res["ok"] else 1, stdout=rep if res["ok"] else "", stderr="" if res["ok"] else rep
            )
        proj = argv[-1]
        if proj == "beta":
            return subprocess.CompletedProcess(argv, 1, stdout="FAIL: beta\n", stderr="")
        return subprocess.CompletedProcess(argv, 0, stdout=f"OK ({proj})\n", stderr="")

    def setUp(self) -> None:
        """Create isolated 4-project workspace from cached runner source."""
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for proj in ("alpha", "beta", "tasks", "chatx"):
            for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                (self.root / proj / sub).mkdir(parents=True, exist_ok=True)
        (self.root / "tasks" / "bin" / "run_tests.py").write_text(self._RUNNER_SRC, encoding="utf-8")
        self.paths = WorkspacePaths(projects_root=self.root)
        self.paths.ensure_dirs()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _write_py_test(self, proj: str, test_name: str, body: str) -> Path:
        pkg_dir = self.root / proj / "tests" / "python" / "mxy" / proj
        pkg_dir.mkdir(parents=True, exist_ok=True)
        (pkg_dir / "__init__.py").write_text("", encoding="utf-8")
        target = pkg_dir / f"{test_name}.py"
        target.write_text(body, encoding="utf-8")
        return target

    def test_loopback_tmp_writes_per_project_failure_attribution_and_parent_persistence(self) -> None:
        """Verify per-project failure attribution, fallback runner, & real Seatbelt smoke jail."""
        seen_cmds: List[List[str]] = []

        def attr_exec(argv: List[str], **_kw: Any) -> subprocess.CompletedProcess:
            seen_cmds.append(argv)
            if argv[-1] == "beta":
                return subprocess.CompletedProcess(argv, 1, stdout="FAIL: TestDeliberateFail\n", stderr="")
            return subprocess.CompletedProcess(argv, 0, stdout="OK (alpha)\n", stderr="")

        runner = SeatbeltTestRunner(self.paths, allow_unsandboxed_fallback=True, run_cmd=attr_exec)
        with contextlib.redirect_stdout(io.StringIO()):
            res = runner.run_suite(target_projects=["alpha", "beta"], run_static_checks=False, use_sandbox=True, persist_logs=True)
        self.assertTrue(res["ran"] and not res["ok"])
        self.assertEqual((res["projects"], res["failed_projects"]), (["alpha", "beta"], ["beta"]))
        self.assertTrue(self.paths.last_test_output_path.is_file() and self.paths.last_test_run_path.is_file())
        saved_meta = json.loads(self.paths.last_test_run_path.read_text(encoding="utf-8"))
        self.assertEqual((saved_meta["passed_projects"], saved_meta["failed_projects"]), (["alpha"], ["beta"]))

        (self.root / "tasks" / "bin" / "run_tests.py").unlink(missing_ok=True)
        res_fb = runner.run_suite(target_projects=["alpha"], run_static_checks=False, use_sandbox=True, persist_logs=False)
        self.assertTrue(res_fb["ok"] and res_fb["failed_projects"] == [])
        self.assertTrue(any(str(PROJECT_ROOT / "bin" / "run_tests.py") in tok for tok in seen_cmds[-1]))

        (self.root / "tasks" / "bin" / "run_tests.py").write_text(self._RUNNER_SRC, encoding="utf-8")
        self._write_py_test(
            "alpha", "TestLoopbackAndTmp",
            "import socket, tempfile, threading, unittest\n"
            "class TestLoopbackAndTmp(unittest.TestCase):\n"
            "    def test_loopback_and_tmpdir(self) -> None:\n"
            "        with tempfile.NamedTemporaryFile('w', delete=True) as tf:\n"
            "            tf.write('tmp-ok'); tf.flush()\n"
            "        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)\n"
            "        srv.bind(('127.0.0.1', 0)); srv.listen(1)\n"
            "        port = srv.getsockname()[1]\n"
            "        def accept_once() -> None:\n"
            "            conn, _ = srv.accept(); conn.sendall(b'pong'); conn.close()\n"
            "        threading.Thread(target=accept_once, daemon=True).start()\n"
            "        cli = socket.create_connection(('127.0.0.1', port), timeout=5)\n"
            "        data = cli.recv(16); cli.close(); srv.close()\n"
            "        self.assertEqual(data, b'pong')\n",
        )
        can_sb = ProbeRunner.can_apply_seatbelt()
        victim = self.root / "alpha" / "data" / "illegal_mutation.txt"
        if can_sb:
            self._write_py_test(
                "alpha", "TestIllegalWrite",
                "import unittest\nfrom pathlib import Path\n"
                "class TestIllegalWrite(unittest.TestCase):\n"
                "    def test_write_blocked(self) -> None:\n"
                f"        Path({str(victim)!r}).write_text('hacked', encoding='utf-8')\n",
            )
        old_py_path = os.environ.pop("PYTHONPATH", None)
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                sb_res = SeatbeltTestRunner(self.paths, allow_unsandboxed_fallback=True).run_suite(
                    target_projects=["alpha"], run_static_checks=False, use_sandbox=True, persist_logs=False
                )
        finally:
            if old_py_path is not None:
                os.environ["PYTHONPATH"] = old_py_path
        if can_sb:
            self.assertFalse(sb_res["ok"])
            self.assertEqual(sb_res["sandbox_mode"], "macos-seatbelt-ro")
            self.assertFalse(victim.exists())
            self.assertTrue("LoopbackAndTmp" not in sb_res["output"])
        else:
            self.assertTrue(sb_res["ok"])

    def test_static_check_failure_attribution_and_fail_closed_missing_sandbox(self) -> None:
        (self.root / "chatx" / "bin" / "check_chatx.js").write_text(
            "process.exit(1);\n", encoding="utf-8"
        )
        seen_cmds: List[List[str]] = []

        def fake_exec(argv: List[str], **_kwargs: Any) -> subprocess.CompletedProcess:
            seen_cmds.append(argv)
            if any("check_chatx.js" in tok for tok in argv):
                return subprocess.CompletedProcess(
                    argv, 1, stdout="", stderr="[check-gemx ERROR] bad syntax\n"
                )
            return subprocess.CompletedProcess(argv, 0, stdout="OK\n", stderr="")

        fake_sb = self.root / "fake_sandbox_exec"
        fake_sb.write_text("#!/bin/sh\n", encoding="utf-8")

        runner = SeatbeltTestRunner(
            self.paths,
            sandbox_bin=fake_sb,
            allow_unsandboxed_fallback=False,
            run_cmd=fake_exec,
        )
        with contextlib.redirect_stdout(io.StringIO()):
            res = runner.run_suite(
                target_projects=["chatx"],
                run_static_checks=True,
                use_sandbox=True,
                persist_logs=True,
            )
        self.assertFalse(res["ok"])
        self.assertIn("chatx", res["failed_projects"])
        self.assertFalse(res["project_results"]["chatx"]["ok"])
        self.assertEqual(len(res["static_checks"]), 1)
        self.assertFalse(res["static_checks"][0]["ok"])
        self.assertIn("static failed: check_gemx", res["meta"]["summary"])
        self.assertTrue(any(cmd[0] == str(fake_sb) for cmd in seen_cmds))

        old_sb_env = os.environ.get(ProbeRunner.SEATBELT_ACTIVE_ENV)
        os.environ[ProbeRunner.SEATBELT_ACTIVE_ENV] = "1"
        try:
            missing_runner = SeatbeltTestRunner(
                self.paths,
                sandbox_bin=self.root / "missing_sb",
                allow_unsandboxed_fallback=False,
            )
            closed = missing_runner.run_suite(target_projects=["chatx"], use_sandbox=True)
            self.assertFalse(closed["ok"])
            self.assertEqual(closed["exit_code"], 127)
        finally:
            if old_sb_env is not None:
                os.environ[ProbeRunner.SEATBELT_ACTIVE_ENV] = old_sb_env
            else:
                os.environ.pop(ProbeRunner.SEATBELT_ACTIVE_ENV, None)

    def test_oo_granularity_static_check_runs_and_catches_new_oversized_method(self) -> None:
        """Schedule oo_granularity static check and catch oversized new methods."""
        todo_pkg = self.root / "tasks" / "lib" / "python" / "mxy" / "tasks"
        todo_pkg.mkdir(parents=True, exist_ok=True)
        (todo_pkg / "OoGranularityVerifier.py").write_text("# marker\n", encoding="utf-8")
        alpha_pkg = self.root / "alpha" / "lib" / "python" / "mxy" / "alpha"
        alpha_pkg.mkdir(parents=True, exist_ok=True)
        (alpha_pkg / "BadClass.py").write_text(
            "class BadClass:\n    def huge(self) -> int:\n" + ("        a = 1\n" * 114) + "        return a\n",
            encoding="utf-8",
        )
        runner = SeatbeltTestRunner(self.paths, allow_unsandboxed_fallback=True, run_cmd=self._inproc_oo_cmd)
        with contextlib.redirect_stdout(io.StringIO()):
            res = runner.run_suite(target_projects=["alpha"], run_static_checks=True, use_sandbox=True, persist_logs=True)
        self.assertFalse(res["ok"])
        self.assertIn("alpha", res["failed_projects"])
        self.assertFalse(res["project_results"]["alpha"]["ok"])
        oo_entries = [s for s in res["static_checks"] if s["id"] == "oo_granularity"]
        self.assertEqual(len(oo_entries), 1)
        self.assertFalse(oo_entries[0]["ok"])
        self.assertTrue("METHOD_LINE_CEILING_EXCEEDED" in res["output"])

    def test_persists_sharded_origin_provenance_and_project_results_without_root_leak(self) -> None:
        """Persist sharded origin provenance without leaking to root CLI artifacts."""
        def fake_exec(argv: List[str], **_kw: Any) -> subprocess.CompletedProcess:
            if argv[-1] == "beta":
                return subprocess.CompletedProcess(argv, 1, stdout="FAIL: TestProvenanceFail\n", stderr="")
            return subprocess.CompletedProcess(argv, 0, stdout="OK (alpha)\n", stderr="")

        runner = SeatbeltTestRunner(self.paths, allow_unsandboxed_fallback=True, run_cmd=fake_exec)
        with contextlib.redirect_stdout(io.StringIO()):
            res = runner.run_suite(
                target_projects=["alpha", "beta"], run_static_checks=False,
                use_sandbox=True, persist_logs=True, origin_session_id="gemx:314",
                origin_tab_id=314, origin_chat_scope="/app/chat-prov-1",
            )
        self.assertFalse(res["ok"])
        self.assertTrue(res["project_results"]["alpha"]["ok"] and res["project_results"]["alpha"]["exit_code"] == 0)
        self.assertGreaterEqual(res["project_results"]["alpha"]["duration_sec"], 0.0)
        self.assertFalse(res["project_results"]["beta"]["ok"])
        self.assertNotEqual(res["project_results"]["beta"]["exit_code"], 0)
        self.assertFalse(self.paths.last_test_output_path.exists() or self.paths.last_test_run_path.exists())
        self.assertFalse(self.paths.with_scope("app_other_chat").last_test_run_path.exists())

        shard_paths = self.paths.with_scope("app_chat-prov-1")
        self.assertTrue(shard_paths.last_test_output_path.is_file() and shard_paths.last_test_run_path.is_file())
        saved = json.loads(shard_paths.last_test_run_path.read_text(encoding="utf-8"))
        self.assertEqual((saved["origin_session_id"], saved["origin_tab_id"], saved["origin_chat_scope"]), ("gemx:314", 314, "/app/chat-prov-1"))
        self.assertEqual(saved["log_rel_path"], "tasks/data/.test_runs/app_chat-prov-1/last_test_output.txt")
        self.assertEqual((saved["project_results"]["alpha"]["ok"], saved["project_results"]["beta"]["ok"], saved["acknowledged"]), (True, False, False))

        cli_res = runner.run_suite(target_projects=["alpha"], run_static_checks=False, use_sandbox=True, persist_logs=True)
        self.assertTrue(cli_res["ok"] and self.paths.last_test_output_path.is_file() and self.paths.last_test_run_path.is_file())
        self.assertIsNone(json.loads(self.paths.last_test_run_path.read_text(encoding="utf-8"))["origin_chat_scope"])
        shard_after = json.loads(shard_paths.last_test_run_path.read_text(encoding="utf-8"))
        self.assertEqual((shard_after["ok"], shard_after["origin_chat_scope"]), (False, "/app/chat-prov-1"))

    def test_parallel_executor_canonical_order_quiet_tracebacks_and_failing_stdout(self) -> None:
        """Preserve canonical parallel output order and quiet Python/JS failure tracebacks."""
        barrier, active_threads, lock = threading.Barrier(3), set(), threading.Lock()

        def concurrent_fake_exec(argv: List[str], **_kwargs: Any) -> subprocess.CompletedProcess:
            with lock:
                active_threads.add(threading.get_ident())
            if "check_chatx.js" in " ".join(argv):
                return subprocess.CompletedProcess(argv, 2, stdout="", stderr="[check_gemx] JSDoc missing on Foo.bar\n")
            try:
                barrier.wait(timeout=3.0)
            except threading.BrokenBarrierError:
                pass
            proj_tok = argv[-1]
            if proj_tok == "beta":
                return subprocess.CompletedProcess(argv, 1, stdout="=== Python unit tests for `beta` ===\nTraceback: AssertionError: beta boom\n", stderr="")
            return subprocess.CompletedProcess(argv, 0, stdout=f"=== Python unit tests for `{proj_tok}` ===\nOK ({proj_tok})\n", stderr="")

        (self.root / "chatx" / "bin" / "check_chatx.js").write_text("process.exit(2);\n", encoding="utf-8")
        fake_sb = self.root / "fake_sb"
        fake_sb.write_text("#!/bin/sh\n", encoding="utf-8")
        runner = SeatbeltTestRunner(self.paths, sandbox_bin=fake_sb, allow_unsandboxed_fallback=False, run_cmd=concurrent_fake_exec)
        stdout_buf = io.StringIO()
        with contextlib.redirect_stdout(stdout_buf):
            res_gemx = runner.run_suite(target_projects=["alpha", "beta", "chatx"], run_static_checks=True, use_sandbox=True, verbose=False, persist_logs=True)
        self.assertFalse(res_gemx["ok"])
        self.assertGreaterEqual(len(active_threads), 2)
        out_log = res_gemx["output"]
        self.assertLess(out_log.index("Python unit tests for `alpha`"), out_log.index("Python unit tests for `beta`"))
        self.assertLess(out_log.index("Python unit tests for `beta`"), out_log.index("Python unit tests for `chatx`"))
        self.assertLess(out_log.index("Python unit tests for `chatx`"), out_log.index("Static verifier check_gemx"))
        printed = stdout_buf.getvalue()
        for marker in ("=== FAILING HARNESS: beta ===", "AssertionError: beta boom", "=== FAILING HARNESS: chatx/bin/check_chatx.js ===", "JSDoc missing on Foo.bar"):
            self.assertTrue(marker in printed)
        self.assertTrue("OK (alpha)" not in printed)

        def quiet_fail_exec(argv: List[str], **_kw: Any) -> subprocess.CompletedProcess:
            if argv[-1] == "alpha":
                return subprocess.CompletedProcess(argv, 1, stdout="FAIL: QuietPyTraceback\nAssertionError: 'expected_py' != 'actual_py'\n", stderr="")
            return subprocess.CompletedProcess(argv, 1, stdout="Error: quiet_js_uncaught_boom\n", stderr="")

        quiet_buf = io.StringIO()
        with contextlib.redirect_stdout(quiet_buf):
            live_res = SeatbeltTestRunner(self.paths, allow_unsandboxed_fallback=True, run_cmd=quiet_fail_exec).run_suite(
                target_projects=["alpha", "beta"], run_static_checks=False, use_sandbox=False, verbose=False, persist_logs=True
            )
        self.assertFalse(live_res["ok"])
        persisted_txt = self.paths.last_test_output_path.read_text(encoding="utf-8")
        self.assertTrue("expected_py" in persisted_txt and "quiet_js_uncaught_boom" in persisted_txt)
        self.assertTrue("=== FAILING HARNESS: alpha ===" in quiet_buf.getvalue() and "=== FAILING HARNESS: beta ===" in quiet_buf.getvalue())

    def test_run_suite_sharded_and_oo_bounds(self) -> None:
        """Verify sharded failure attribution and live OO bounds on runner modules."""
        from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier

        runner = SeatbeltTestRunner(
            self.paths, allow_unsandboxed_fallback=True,
            run_cmd=lambda argv, **_kw: subprocess.CompletedProcess(argv, 1, stdout="FAIL: TestShardMod06\nAssertionError: 'shard_ok' != 'shard_boom'\n", stderr=""),
        )
        with contextlib.redirect_stdout(io.StringIO()):
            res = runner.run_suite(
                target_projects=["alpha"], run_static_checks=False,
                use_sandbox=False, verbose=False, persist_logs=False,
            )
        self.assertFalse(res["ok"])
        self.assertIn("alpha", res["failed_projects"])
        self.assertTrue("shard_boom" in res["output"])
        verifier = OoGranularityVerifier(PROJECT_ROOT.parent)
        for mod_name in ("SeatbeltTestRunner.py", "StaticCheckSpecBuilder.py"):
            self.assertEqual(verifier.verify_file(PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / mod_name), [])

    def test_run_suite_streams_live_compacts_fail(self) -> None:
        """Streams concise class rows live while retaining failure diagnostics."""
        self._write_py_test(
            "alpha",
            "TestLiveAndCompact",
            (
                "import time, unittest\n\n"
                "class TestLiveAndCompact(unittest.TestCase):\n"
                "    def test_fast_pass(self) -> None:\n"
                "        print('passing_stdout_should_be_dropped')\n"
                "        self.assertEqual(2 + 2, 4)\n\n"
                "    def test_slow_fail(self) -> None:\n"
                "        print('failing_stdout_must_stay')\n"
                "        time.sleep(0.26)\n"
                "        self.assertEqual('want_val', 'got_val')\n"
            ),
        )
        runner = SeatbeltTestRunner(self.paths, allow_unsandboxed_fallback=True)
        live_stdout = io.StringIO()
        with contextlib.redirect_stdout(live_stdout):
            res = runner.run_suite(
                target_projects=["alpha"],
                run_static_checks=False,
                use_sandbox=False,
                verbose=False,
                persist_logs=True,
                origin_chat_scope="/app/chat-compact",
            )
        self.assertFalse(res["ok"])
        streamed = live_stdout.getvalue()
        self.assertTrue("LiveAndCompact" in streamed and "1/2 pass 1F" in streamed)
        self.assertFalse("passing_stdout_should_be_dropped" in streamed)
        stream_tail = streamed.rstrip("\n").splitlines()[-1]
        self.assertEqual(len(stream_tail), 80)
        self.assertTrue(stream_tail.startswith("=== FAIL: 0/1 project(s) passed "))

        persisted = self.paths.with_scope("app_chat-compact").last_test_output_path.read_text(
            encoding="utf-8"
        )
        self.assertFalse("  fast_pass " in persisted)
        self.assertFalse("passing_stdout_should_be_dropped" in persisted)
        self.assertTrue("LiveAndCompact" in persisted and "1/2 pass 1F" in persisted)
        self.assertTrue(" | failing_stdout_must_stay\n" in persisted)
        self.assertTrue("-" * 80 + "\n" in persisted)
        self.assertTrue("FAIL: LiveAndCompact.slow_fail\n" in persisted)
        self.assertTrue("[SLOW] Top 1 slowest test(s) (> 250,000 \u00b5s):" in persisted)
        self.assertTrue("mxy.alpha : 2 tests in " in persisted)
        self.assertTrue("=== FAIL: 0/1 project(s) passed " in persisted)

    def test_run_suite_verbose_forwards_env_banner(self) -> None:
        """Forwards verbose=True to WMC_TEST_VERBOSE=1 and prints an 80-col PASS banner."""
        seen_env: List[dict] = []
        seen_argv: List[List[str]] = []

        def verbose_exec(argv: List[str], **kw: Any) -> subprocess.CompletedProcess:
            seen_argv.append(argv)
            seen_env.append(dict(kw.get("env") or {}))
            out_txt = "VerbosePass\n  emits_note       100 us .\n" + ("-" * 80) + "\n | verbose_stdout_note_line\n"
            return subprocess.CompletedProcess(argv, 0, stdout=out_txt, stderr="")

        runner = SeatbeltTestRunner(self.paths, allow_unsandboxed_fallback=True, run_cmd=verbose_exec)
        live_stdout = io.StringIO()
        with contextlib.redirect_stdout(live_stdout):
            res = runner.run_suite(
                target_projects=["alpha"], run_static_checks=False,
                use_sandbox=False, verbose=True, persist_logs=False,
            )
        self.assertTrue(res["ok"])
        self.assertEqual(seen_env[0].get("WMC_TEST_VERBOSE"), "1")
        self.assertIn("-v", seen_argv[0])
        out = live_stdout.getvalue()
        self.assertTrue("VerbosePass\n  emits_note " in out and " | verbose_stdout_note_line\n" in out)
        self.assertTrue("-" * 80 + "\n" in out)
        last_ln = out.rstrip("\n").splitlines()[-1]
        self.assertEqual(len(last_ln), 80)
        self.assertTrue(last_ln.startswith("=== PASS: 1/1 project(s) passed "))

    def test_build_static_check_specs_incremental(self) -> None:
        """Pass --files on incremental checks, schedule sync_configs, and scan full Stage-4."""
        from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier

        runner = SeatbeltTestRunner(self.paths, allow_unsandboxed_fallback=True)

        todo_pkg = self.root / "tasks" / "lib" / "python" / "mxy" / "tasks"
        todo_pkg.mkdir(parents=True, exist_ok=True)
        (todo_pkg / "OoGranularityVerifier.py").write_text("# marker\n", encoding="utf-8")
        gemx_root = self.root / "chatx"
        (gemx_root / "bin" / "check_chatx.js").write_text("// check_gemx\n", encoding="utf-8")
        js_pkg = gemx_root / "lib" / "javascript" / "mxy" / "chatx"
        js_pkg.mkdir(parents=True, exist_ok=True)
        (js_pkg / "CleanMod.js").write_text("/** Clean widget class. */\nexport class CleanMod {}\n", encoding="utf-8")
        (js_pkg / "UntouchedBad.js").write_text("export class UntouchedBad {\n" + ("  // pad\n" * 755) + "}\n", encoding="utf-8")

        inc_specs = runner.build_static_check_specs(["chatx"], changed_files=["chatx/lib/javascript/mxy/chatx/CleanMod.js"])
        by_id = {s["id"]: s for s in inc_specs}
        self.assertIn("--files", by_id["oo_granularity"]["argv"])
        if shutil.which("node"):
            self.assertIn("--files", by_id["check_gemx"]["argv"])
        s4_by_id = {s["id"]: s for s in runner.build_static_check_specs(["chatx"], changed_files=None)}
        self.assertNotIn("--files", s4_by_id["oo_granularity"]["argv"])
        if shutil.which("node"):
            self.assertNotIn("--files", s4_by_id["check_gemx"]["argv"])

        oo_inc = OoGranularityVerifier(self.root).verify_projects(["chatx"], only_files=["chatx/lib/javascript/mxy/chatx/CleanMod.js"])
        self.assertTrue(oo_inc["ok"])
        oo_full = OoGranularityVerifier(self.root).verify_projects(["chatx"])
        self.assertFalse(oo_full["ok"])
        self.assertTrue("UntouchedBad.js" in OoGranularityVerifier.format_report(oo_full))

    def test_incremental_changed_files_filtering_and_full_suite_escalation_stamp_mode(self) -> None:
        """Runs only impacted tests when changed_files resolves incrementally and escalates to full."""
        alpha_lib = self.root / "alpha" / "lib" / "python" / "mxy" / "alpha"
        alpha_lib.mkdir(parents=True, exist_ok=True)
        (alpha_lib / "LeafTarget.py").write_text("class LeafTarget:\n    pass\n", encoding="utf-8")
        (alpha_lib / "UnrelatedBroken.py").write_text("class UnrelatedBroken:\n    pass\n", encoding="utf-8")
        self._write_py_test("alpha", "TestLeafTarget", "import unittest\nfrom mxy.alpha.LeafTarget import LeafTarget\n")
        self._write_py_test("alpha", "TestUnrelatedBroken", "import unittest\nfrom mxy.alpha.UnrelatedBroken import UnrelatedBroken\n")

        seen_filters: List[Any] = []

        def filter_exec(argv: List[str], **kw: Any) -> subprocess.CompletedProcess:
            env = kw.get("env") or {}
            f_path = next((v for v in env.values() if isinstance(v, str) and v.endswith("wmc_only_tests.json")), None)
            if f_path and Path(f_path).is_file():
                raw_filter = Path(f_path).read_text(encoding="utf-8")
                seen_filters.append(raw_filter)
                return subprocess.CompletedProcess(argv, 0, stdout="OK (incremental)\n", stderr="")
            seen_filters.append(None)
            return subprocess.CompletedProcess(argv, 1, stdout="FAIL: boom_full_suite_ran\n", stderr="")

        runner = SeatbeltTestRunner(self.paths, allow_unsandboxed_fallback=True, run_cmd=filter_exec)
        with contextlib.redirect_stdout(io.StringIO()):
            inc_res = runner.run_suite(
                target_projects=["alpha"], run_static_checks=False, use_sandbox=False,
                persist_logs=True, origin_chat_scope="/app/chat-inc",
                changed_files=["alpha/lib/python/mxy/alpha/LeafTarget.py"],
            )
            full_res = runner.run_suite(
                target_projects=["alpha"], run_static_checks=False, use_sandbox=False,
                persist_logs=True, origin_chat_scope="/app/chat-full", changed_files=["alpha/Makefile"],
            )
        self.assertTrue(inc_res["ok"] and inc_res["test_scope_mode"] == "incremental")
        self.assertIsNotNone(seen_filters[0])
        self.assertTrue("TestLeafTarget.py" in str(seen_filters[0]))
        self.assertFalse("TestUnrelatedBroken.py" in str(seen_filters[0]))
        self.assertEqual(json.loads(self.paths.with_scope("app_chat-inc").last_test_run_path.read_text(encoding="utf-8"))["test_scope_mode"], "incremental")
        self.assertFalse(full_res["ok"])
        self.assertEqual((full_res["test_scope_mode"], seen_filters[1]), ("full", None))
        self.assertTrue("boom_full_suite_ran" in full_res["output"])
        self.assertEqual(json.loads(self.paths.with_scope("app_chat-full").last_test_run_path.read_text(encoding="utf-8"))["test_scope_mode"], "full")

    def test_gitignore_static_check_and_win_streaming(self) -> None:
        """Schedule scoped vs all GitignoreHygieneVerifier checks and stream Windows pipes."""
        from mxy.tasks.BridgeRequestLogFormatter import BridgeRequestLogFormatter
        from mxy.tasks.GitignoreHygieneVerifier import GitignoreHygieneVerifier
        from mxy.tasks.OsPlatformAdapter import OsPlatformAdapter

        todo_pkg = self.root / "tasks" / "lib" / "python" / "mxy" / "tasks"
        todo_pkg.mkdir(parents=True, exist_ok=True)
        (todo_pkg / "GitignoreHygieneVerifier.py").write_text("# marker\n", encoding="utf-8")
        (self.root / ".gitignore").write_text(".env\n.env.local\n.DS_Store\n*.bak\n*.tmp\n__pycache__/\n", encoding="utf-8")
        (self.root / "tasks" / ".gitignore").write_text(self._TODO_GI_SRC, encoding="utf-8")
        stray_beta = self.root / "beta" / "config" / "prompts" / "stray.md"
        stray_beta.parent.mkdir(parents=True, exist_ok=True)
        stray_beta.write_text("stray\n", encoding="utf-8")

        def gi_exec(argv: List[str], **_kw: Any) -> subprocess.CompletedProcess:
            if any("GitignoreHygieneVerifier.py" in tok for tok in argv):
                projs = [
                    tok for idx, tok in enumerate(argv[2:], 2)
                    if not tok.startswith("-") and argv[idx - 1] != "--projects-root"
                ]
                res = GitignoreHygieneVerifier(self.root).verify_workspace(projs or None)
                rep = GitignoreHygieneVerifier.format_report(res)
                return subprocess.CompletedProcess(argv, 0 if res["ok"] else 1, stdout=rep if res["ok"] else "", stderr="" if res["ok"] else rep)
            return subprocess.CompletedProcess(argv, 0, stdout="OK\n", stderr="")

        runner_gi = SeatbeltTestRunner(self.paths, allow_unsandboxed_fallback=True, run_cmd=gi_exec)
        self.assertTrue(any(s["id"] == "gitignore_hygiene" for s in runner_gi.build_static_check_specs(["chatx"], changed_files=[".gitignore"])))
        gi_scoped = next(s for s in runner_gi.build_static_check_specs(["tasks"], all_projects=False) if s["id"] == "gitignore_hygiene")
        self.assertEqual(gi_scoped["argv"][-1], "tasks")
        gi_all = next(s for s in runner_gi.build_static_check_specs(["tasks"], all_projects=True) if s["id"] == "gitignore_hygiene")
        self.assertEqual(gi_all["argv"][-2:], ["--projects-root", str(self.root)])
        with contextlib.redirect_stdout(io.StringIO()):
            res_scoped = runner_gi.run_suite(target_projects=["tasks"], run_static_checks=True, use_sandbox=False, persist_logs=False)
            res_all = runner_gi.run_suite(all_projects=True, run_static_checks=True, use_sandbox=False, persist_logs=False)
        self.assertTrue(res_scoped["ok"], msg=res_scoped["output"])
        self.assertFalse(res_all["ok"])

        (self.root / "tasks" / "bin" / "run_tests.py").write_text("print('win_stream_ok')\n", encoding="utf-8")
        BridgeRequestLogFormatter.reset_state(start_seq=0, restore_stdout=True)
        mux_buf = io.StringIO()
        win_runner = SeatbeltTestRunner(
            self.paths, sandbox_bin=self.root / "no_macos_sb",
            allow_unsandboxed_fallback=False, os_adapter=OsPlatformAdapter("win32", environ=dict(os.environ)),
        )
        try:
            with contextlib.redirect_stdout(mux_buf):
                stream = BridgeRequestLogFormatter.install_stdout()
                with BridgeRequestLogFormatter.request_scope("POST /run-tests", stream=stream):
                    win_res = win_runner.run_suite(target_projects=["alpha"], run_static_checks=False, use_sandbox=True, persist_logs=True)
        finally:
            BridgeRequestLogFormatter.reset_state(start_seq=0, restore_stdout=True)
        self.assertTrue(win_res["ok"], msg=win_res["output"])
        self.assertEqual(win_res["sandbox_mode"], "windows-ast-ro")
        self.assertTrue(any(ln.startswith("  a| ") for ln in mux_buf.getvalue().splitlines()))
        self.assertTrue("  a| " not in self.paths.last_test_output_path.read_text(encoding="utf-8"))

    def test_run_suite_scopes_sprint_static_checks(self) -> None:
        """Scope unit suites and receipts to active sprint target_projects."""
        todo_pkg = self.root / "tasks" / "lib" / "python" / "mxy" / "tasks"
        todo_pkg.mkdir(parents=True, exist_ok=True)
        (todo_pkg / "OoGranularityVerifier.py").write_text("# marker\n", encoding="utf-8")
        alpha_lib = self.root / "alpha" / "lib" / "python" / "mxy" / "alpha"
        beta_lib = self.root / "beta" / "lib" / "python" / "mxy" / "beta"
        alpha_lib.mkdir(parents=True, exist_ok=True)
        beta_lib.mkdir(parents=True, exist_ok=True)
        (alpha_lib / "CleanTarget.py").write_text('"""Clean class."""\nclass CleanTarget:\n    """Doc."""\n    pass\n', encoding="utf-8")
        (beta_lib / "OversizedSibling.py").write_text("class OversizedSibling:\n" + ("    x = 1\n" * 760), encoding="utf-8")

        active_ledger = {
            "schema_version": 1,
            "sessions": {"gemx:777": {"sprint_id": "SIM-SCOPE", "session_id": "gemx:777", "tab_id": 777, "chat_scope": "/app/chat-sim", "status": "RUNNING"}},
            "sprints": {"SIM-SCOPE": {"sprint_id": "SIM-SCOPE", "status": "RUNNING", "target_projects": ["alpha"]}},
        }
        (self.paths.todo_engine_data_dir / "active_sprint.json").write_text(json.dumps(active_ledger), encoding="utf-8")
        runner = SeatbeltTestRunner(self.paths, allow_unsandboxed_fallback=True, run_cmd=self._inproc_oo_cmd)
        with contextlib.redirect_stdout(io.StringIO()):
            scoped_res = runner.run_suite(
                target_projects=["alpha", "beta"], run_static_checks=True, use_sandbox=False,
                persist_logs=False, origin_chat_scope="/u/1/app/chat-sim",
                changed_files=["alpha/lib/python/mxy/alpha/CleanTarget.py", "beta/lib/python/mxy/beta/OversizedSibling.py"],
            )
            unscoped_res = runner.run_suite(target_projects=["alpha", "beta"], run_static_checks=True, use_sandbox=False, persist_logs=False)
        self.assertTrue(scoped_res["ok"], msg=scoped_res["output"])
        self.assertEqual(scoped_res["projects"], ["alpha"])
        self.assertTrue(scoped_res["project_results"]["beta"]["ok"] and scoped_res["project_results"]["beta"]["skipped_out_of_scope"])
        oo_scoped = [s for s in scoped_res["static_checks"] if s["id"] == "oo_granularity"]
        self.assertEqual(len(oo_scoped), 1)
        self.assertTrue("beta" not in oo_scoped[0]["label"])
        self.assertFalse(unscoped_res["ok"])

    def test_run_suite_monotonic_test_run_id_seq(self) -> None:
        """Stamps monotonic test_run_id and ingest_seq across suite runs and artifacts."""
        attr = FileAttributionLedger(self.paths)
        self.assertEqual((attr.next_ingest_seq(), attr.next_ingest_seq()), (1, 2))
        runner = SeatbeltTestRunner(
            self.paths, allow_unsandboxed_fallback=True,
            run_cmd=lambda argv, **_kw: subprocess.CompletedProcess(argv, 0, stdout="OK\n", stderr=""),
        )
        with contextlib.redirect_stdout(io.StringIO()):
            r1 = runner.run_suite(
                target_projects=["alpha"], run_static_checks=False,
                use_sandbox=False, persist_logs=True, origin_chat_scope="/app/seq-c1",
            )
        self.assertEqual((r1["test_run_id"], r1["ingest_seq"]), (1, 2))
        meta1 = json.loads(self.paths.with_scope("app_seq-c1").last_test_run_path.read_text(encoding="utf-8"))
        self.assertEqual((meta1["test_run_id"], meta1["ingest_seq"]), (1, 2))
        self.assertEqual(attr.next_ingest_seq(), 3)
        with contextlib.redirect_stdout(io.StringIO()):
            r2 = runner.run_suite(
                target_projects=["alpha"], run_static_checks=False,
                use_sandbox=False, persist_logs=True, origin_chat_scope="/app/seq-c1",
            )
            r3 = runner.run_suite(target_projects=[], run_static_checks=False, use_sandbox=False)
        self.assertEqual((r2["test_run_id"], r2["ingest_seq"]), (2, 3))
        self.assertEqual((r3["test_run_id"], r3["ingest_seq"]), (3, 3))

    def test_run_suite_pretestEnvSync(self) -> None:
        """Runs stamp-gated pre-test sync before workers and skips when jailed."""
        from mxy.core import workspace as core_workspace

        venv_dir = self.root / ".venv"
        (venv_dir / "bin").mkdir(parents=True, exist_ok=True)
        (venv_dir / "pyvenv.cfg").write_text("home = /usr/bin\n", encoding="utf-8")
        (venv_dir / "bin" / "python3").write_text("#!/bin/sh\n", encoding="utf-8")
        (self.root / "alpha" / "requirements.txt").write_text("pkg>=1.0\n", encoding="utf-8")

        events: List[str] = []

        def ok_sync_cmd(argv: List[str], **_kw: Any) -> subprocess.CompletedProcess:
            events.append("sync")
            return subprocess.CompletedProcess(argv, 0, stdout="synced\n", stderr="")

        def ok_worker(argv: List[str], **_kw: Any) -> subprocess.CompletedProcess:
            events.append("worker")
            return subprocess.CompletedProcess(argv, 0, stdout="OK\n", stderr="")

        eng = core_workspace.VenvSyncEngine(
            projects_root=self.root,
            which_fn=lambda n: "/opt/bin/uv" if n == "uv" else None,
            run_cmd=ok_sync_cmd,
        )
        old_sb = os.environ.pop(ProbeRunner.SEATBELT_ACTIVE_ENV, None)
        try:
            runner = SeatbeltTestRunner(
                self.paths, allow_unsandboxed_fallback=True, run_cmd=ok_worker, venv_sync=eng
            )
            with contextlib.redirect_stdout(io.StringIO()):
                res = runner.run_suite(
                    target_projects=["alpha"], run_static_checks=False,
                    use_sandbox=False, persist_logs=False,
                )
            self.assertTrue(res["ok"])
            self.assertEqual(events[:2], ["sync", "sync"])
            self.assertEqual(events[-1], "worker")

            (self.root / "alpha" / "requirements.txt").write_text("pkg>=2.0\n", encoding="utf-8")
            events.clear()
            fail_eng = core_workspace.VenvSyncEngine(
                projects_root=self.root,
                which_fn=lambda n: "/opt/bin/uv" if n == "uv" else None,
                run_cmd=lambda argv, **_kw: subprocess.CompletedProcess(
                    argv, 1, stdout="", stderr="conflict on pkg>=2.0"
                ),
            )
            fail_runner = SeatbeltTestRunner(
                self.paths, allow_unsandboxed_fallback=True, run_cmd=ok_worker, venv_sync=fail_eng
            )
            fail_res = fail_runner.run_suite(
                target_projects=["alpha"], run_static_checks=False,
                use_sandbox=False, persist_logs=False,
            )
            self.assertFalse(fail_res["ok"])
            self.assertEqual(fail_res["sandbox_mode"], "env-sync-failed")
            self.assertIn("conflict on pkg>=2.0", fail_res["error"])
            self.assertEqual(events, [])

            os.environ[ProbeRunner.SEATBELT_ACTIVE_ENV] = "1"
            jailed_res = fail_runner.run_suite(
                target_projects=["alpha"], run_static_checks=False,
                use_sandbox=False, persist_logs=False,
            )
            self.assertTrue(jailed_res["ok"])
            self.assertEqual(events, ["worker"])
        finally:
            if old_sb is not None:
                os.environ[ProbeRunner.SEATBELT_ACTIVE_ENV] = old_sb
            else:
                os.environ.pop(ProbeRunner.SEATBELT_ACTIVE_ENV, None)


if __name__ == "__main__":
    unittest.main()
