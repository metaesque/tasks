"""Unit tests for mxy.tasks.EmacsClientLauncher containment, Windows editor, & OO bounds."""

import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any, Dict, List

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB_PYTHON = PROJECTS_ROOT / "core" / "lib" / "python"
for _lib in (LIB_PYTHON, COMMON_LIB_PYTHON):
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy.tasks.EmacsClientLauncher import EmacsClientLauncher  # noqa: E402
from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.OsPlatformAdapter import OsPlatformAdapter  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class _FakeProc:
    def __init__(self, pid: int = 4242) -> None:
        self.pid = pid


class TestEmacsClientLauncher(unittest.TestCase):
    """Verify PROJECTS_ROOT containment, symlink blocking, Windows editor, and argv."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve() / "ws"
        self.outside = Path(self.tmp.name).resolve() / "outside"
        self.outside.mkdir(parents=True, exist_ok=True)
        for proj in ("tasks", "chatx", "hcip"):
            for req in WorkspacePaths.FORMAL_PROJECT_DIRS:
                (self.root / proj / req).mkdir(parents=True, exist_ok=True)
        self.paths = WorkspacePaths(projects_root=self.root)
        self.paths.ensure_dirs()
        self.spawned: List[Dict[str, Any]] = []

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _record_popen(self, argv: List[str], **kwargs: Any) -> _FakeProc:
        self.spawned.append({"argv": list(argv), "kwargs": dict(kwargs)})
        return _FakeProc(9001)

    def test_resolve_target_path_containment(self) -> None:
        q_shard = (
            self.paths.todo_engine_data_dir
            / ".quarantine"
            / "gemx_101"
            / "files"
/ "tasks"
            / "Broken.py"
        )
        q_shard.parent.mkdir(parents=True, exist_ok=True)
        q_shard.write_text("x = 1\n", encoding="utf-8")

        secret_out = self.outside / "secret.txt"
        secret_out.write_text("outside\n", encoding="utf-8")
        sym_escape = self.root / "tasks" / "data" / "escape_link.txt"
        os.symlink(secret_out, sym_escape)

        launcher = EmacsClientLauncher(
            self.paths,
            popen_fn=self._record_popen,
            which_fn=lambda _: "/opt/homebrew/bin/emacsclient",
        )
        rel_q = self.paths.format_rel(q_shard)
        resolved, inf_ln, err, code = launcher.resolve_target_path(f"{rel_q}:17")
        self.assertIsNone(err)
        self.assertEqual(code, 200)
        self.assertEqual(inf_ln, 17)
        self.assertEqual(resolved, q_shard.resolve())

        for unsafe in (
            "../outside/secret.txt",
            "/etc/passwd",
            "~/secret.txt",
            "todo\\data\\file.txt",
            "--eval=(kill-emacs)",
            "tasks/data/-bad-flag.txt",
            "tasks/data/escape_link.txt",
        ):
            bad_p, _, bad_err, bad_code = launcher.resolve_target_path(unsafe)
            self.assertIsNone(bad_p, msg=f"Expected rejection for {unsafe!r}")
            self.assertIsNotNone(bad_err)
            self.assertEqual(bad_code, 400)

    def test_resolve_target_path_latest_quarantine(self) -> None:
        q_a = self.paths.todo_engine_data_dir / ".quarantine" / "gemx_1" / "ERRORS.txt"
        q_b = self.paths.todo_engine_data_dir / ".quarantine" / "gemx_2" / "ERRORS.txt"
        q_a.parent.mkdir(parents=True, exist_ok=True)
        q_b.parent.mkdir(parents=True, exist_ok=True)
        q_a.write_text("older shard\n", encoding="utf-8")
        time.sleep(0.01)
        q_b.write_text("newer shard\n", encoding="utf-8")

        launcher = EmacsClientLauncher(
            self.paths,
            popen_fn=self._record_popen,
            which_fn=lambda _: "/usr/local/bin/emacsclient",
        )
        st_sc, pay_sc = launcher.open_target(rel_path=None, line=3, scope_id="gemx_1")
        self.assertEqual(st_sc, 200)
        self.assertEqual(pay_sc["abs_path"], str(q_a.resolve()))
        self.assertEqual(pay_sc["line"], 3)

        st_lat, pay_lat = launcher.open_target(rel_path="", line=1, scope_id="gemx_missing")
        self.assertEqual(st_lat, 200)
        self.assertEqual(pay_lat["abs_path"], str(q_b.resolve()))

    def test_open_target_nonblocking_argv(self) -> None:
        err_file = self.paths.todo_engine_data_dir / ".quarantine" / "s9" / "ERRORS.txt"
        err_file.parent.mkdir(parents=True, exist_ok=True)
        err_file.write_text("validation error\n", encoding="utf-8")
        rel_err = self.paths.format_rel(err_file)

        code, resp = EmacsClientLauncher.execute_request(
            self.paths,
            {"rel_path": f"{rel_err}:24", "tab_id": 9},
            popen_fn=self._record_popen,
            which_fn=lambda _: "/opt/homebrew/bin/emacsclient",
            os_adapter=OsPlatformAdapter(
                "darwin",
                environ={},
                which_fn=lambda _: "/opt/homebrew/bin/emacsclient",
                popen_fn=self._record_popen,
            ),
        )
        self.assertEqual(code, 200)
        self.assertTrue(resp["ok"])
        self.assertEqual(resp["pid"], 9001)
        self.assertEqual(
            self.spawned[0]["argv"],
            ["/opt/homebrew/bin/emacsclient", "-n", "+24", str(err_file.resolve())],
        )
        self.assertTrue(self.spawned[0]["kwargs"]["start_new_session"])
        self.assertEqual(self.spawned[0]["kwargs"]["stdout"], subprocess.DEVNULL)
        for tok in self.spawned[0]["argv"]:
            self.assertNotIn("eval", tok.lower())

    def test_open_target_windows_editor_fallback(self) -> None:
        win_cmd = EmacsClientLauncher.build_command(
            Path("C:/ws/todo/Broken.py"), line=12, emacsclient_bin="emacsclientw.exe"
        )
        self.assertEqual(win_cmd, ["emacsclientw.exe", "-n", "+12", "C:/ws/todo/Broken.py"])

        sample = self.root / "tasks" / "docs" / "NOTE.md"
        sample.write_text("# note\n", encoding="utf-8")
        win_adp = OsPlatformAdapter(
            "win32",
            environ={},
            which_fn=lambda name, **_k: r"C:\VSCode\code.cmd" if name == "code" else None,
            popen_fn=self._record_popen,
        )
        code, resp = EmacsClientLauncher.execute_request(
            self.paths,
            {"rel_path": "tasks/docs/NOTE.md", "line": 7},
            popen_fn=self._record_popen,
            os_adapter=win_adp,
        )
        self.assertEqual(code, 200)
        self.assertTrue(resp["ok"])
        self.assertEqual(
            self.spawned[-1]["argv"],
            [r"C:\VSCode\code.cmd", "-g", f"{sample.resolve()}:7"],
        )
        self.assertIn("creationflags", self.spawned[-1]["kwargs"])
        self.assertNotIn("start_new_session", self.spawned[-1]["kwargs"])

    def test_execute_request_rejects_eval_and_404(self) -> None:
        c_eval, r_eval = EmacsClientLauncher.execute_request(
            self.paths,
            {"rel_path": "AGENTS.md", "eval": "(message \"pwn\")"},
            popen_fn=self._record_popen,
        )
        self.assertEqual(c_eval, 400)
        self.assertIn("eval", r_eval["error"].lower())
        self.assertEqual(self.spawned, [])

        c_bool, _ = EmacsClientLauncher.execute_request(
            self.paths,
            {"rel_path": "AGENTS.md", "line": True},
            popen_fn=self._record_popen,
        )
        self.assertEqual(c_bool, 400)

        c_404, r_404 = EmacsClientLauncher.execute_request(
            self.paths,
            {"rel_path": "tasks/docs/DOES_NOT_EXIST.md"},
            popen_fn=self._record_popen,
        )
        self.assertEqual(c_404, 404)
        self.assertFalse(r_404["ok"])

        c_q404, _ = EmacsClientLauncher.execute_request(
            self.paths, {}, popen_fn=self._record_popen
        )
        self.assertEqual(c_q404, 404)

    def test_isolated_import_and_oo_bounds(self) -> None:
        env = dict(os.environ)
        env["PYTHONPATH"] = str(LIB_PYTHON)
        proc = subprocess.run(
            [
                sys.executable,
                "-c",
                "import mxy.tasks; assert hasattr(mxy.tasks, 'EmacsClientLauncher')",
            ],
            env=env,
            capture_output=True,
            text=True,
            timeout=10.0,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)

        src_path = PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "EmacsClientLauncher.py"
        verifier = OoGranularityVerifier(PROJECTS_ROOT)
        self.assertEqual(verifier.verify_file(src_path), [])


if __name__ == "__main__":
    unittest.main()
