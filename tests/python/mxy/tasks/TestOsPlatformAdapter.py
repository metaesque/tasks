#!/usr/bin/env python3
"""Unit tests for cross-OS OsPlatformAdapter seams and AST allowlisting."""

import pkgutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, List, Optional

_TODO_LIB = Path(__file__).resolve().parents[4] / "lib" / "python"
_COMMON_LIB = Path(__file__).resolve().parents[5] / "core" / "lib" / "python"
for _p in (_TODO_LIB, _COMMON_LIB):
    if _p.is_dir() and str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import mxy.tasks  # noqa: E402

mxy.tasks.__path__ = pkgutil.extend_path(mxy.tasks.__path__, mxy.tasks.__name__)

from mxy.tasks.OsPlatformAdapter import OsPlatformAdapter  # noqa: E402


class _DummyProc:
    """Fake Popen handle recording signals, terminates, and kills."""

    def __init__(self, pid: int = 4321, fail_ctrl_break: bool = False) -> None:
        self.pid = pid
        self.fail_ctrl_break = fail_ctrl_break
        self.signals: List[int] = []
        self.terminated = False
        self.killed = False

    def send_signal(self, sig: int) -> None:
        if self.fail_ctrl_break:
            raise OSError("ctrl_break unsupported")
        self.signals.append(sig)

    def terminate(self) -> None:
        self.terminated = True

    def kill(self) -> None:
        self.killed = True


class TestOsPlatformAdapter(unittest.TestCase):
    """Verifies macOS, Linux, and Windows sandbox, process, and UI seams."""

    def test_normalize_os_family_variants(self) -> None:
        self.assertEqual(OsPlatformAdapter.normalize_os_family("darwin"), "macos")
        self.assertEqual(OsPlatformAdapter.normalize_os_family("macOS"), "macos")
        self.assertEqual(OsPlatformAdapter.normalize_os_family("win32"), "windows")
        self.assertEqual(OsPlatformAdapter.normalize_os_family("msys"), "windows")
        self.assertEqual(OsPlatformAdapter.normalize_os_family("linux"), "linux")
        self.assertTrue(OsPlatformAdapter("darwin").supports_pipe_select())
        self.assertFalse(OsPlatformAdapter("win32").supports_pipe_select())

    def test_augment_sanitized_env_windows_keys(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp).resolve()
            win_env = {
                "SYSTEMROOT": r"D:\WinNT",
                "COMSPEC": r"D:\WinNT\System32\cmd.exe",
                "USERPROFILE": r"C:\Users\Sherry",
                "APPDATA": r"C:\Users\Sherry\AppData\Roaming",
                "SECRET_API_KEY": "must-not-copy",
            }
            adp = OsPlatformAdapter("win32", environ=win_env)
            out = adp.augment_sanitized_env({"PATH": r"C:\Py"}, tmp_dir)
            self.assertEqual(out["SYSTEMROOT"], r"D:\WinNT")
            self.assertEqual(out["COMSPEC"], r"D:\WinNT\System32\cmd.exe")
            self.assertEqual(out["TEMP"], str(tmp_dir))
            self.assertEqual(out["TMP"], str(tmp_dir))
            self.assertNotIn("SECRET_API_KEY", out)
            self.assertEqual(
                adp.build_shell_argv("dir"),
                [r"D:\WinNT\System32\cmd.exe", "/d", "/s", "/c", "dir"],
            )

    def test_validate_python_ast_readonly_rules(self) -> None:
        ok, err = OsPlatformAdapter.validate_python_ast_readonly(
            "import json, pathlib\nprint(json.dumps({'ok': True}))"
        )
        self.assertTrue(ok)
        self.assertIsNone(err)

        ok_r, _ = OsPlatformAdapter.validate_python_ast_readonly(
            "with open('README.md', 'r', encoding='utf-8') as fh:\n    print(fh.read(8))"
        )
        self.assertTrue(ok_r)

        for bad_snippet in (
            "import subprocess\nsubprocess.run(['whoami'])",
            "from urllib import request",
            "open('hack.txt', 'w').write('x')",
            "open('hack.txt', mode='a+')",
            "import pathlib\npathlib.Path('a').write_text('x')",
            "import os\nos.unlink('a')",
            "eval('1+1')",
        ):
            valid, reason = OsPlatformAdapter.validate_python_ast_readonly(bad_snippet)
            self.assertFalse(valid, msg=f"Expected rejection for: {bad_snippet}")
            self.assertTrue(bool(reason))

    def test_extract_python_inline_code(self) -> None:
        code = OsPlatformAdapter.extract_python_inline_code(
            [r"C:\Python312\python.exe", "-B", "-c", "print(42)"]
        )
        self.assertEqual(code, "print(42)")
        self.assertIsNone(
            OsPlatformAdapter.extract_python_inline_code(["python3", "script.py", "-c"])
        )
        self.assertIsNone(
            OsPlatformAdapter.extract_python_inline_code(["git", "status"])
        )

    def test_resolve_sandbox_backend_all_os(self) -> None:
        mac = OsPlatformAdapter("darwin")
        self.assertEqual(
            mac.resolve_sandbox_backend(seatbelt_can_apply_fn=lambda: True),
            (True, False, "macos-seatbelt-ro"),
        )
        self.assertEqual(
            mac.resolve_sandbox_backend(
                seatbelt_can_apply_fn=lambda: False,
                seatbelt_inherited_fn=lambda: True,
            ),
            (False, True, "macos-seatbelt-inherited"),
        )

        def _ok_run(argv: List[str], **_kw: Any) -> subprocess.CompletedProcess:
            return subprocess.CompletedProcess(argv, 0, "", "")

        lin = OsPlatformAdapter(
            "linux",
            which_fn=lambda name, **_k: f"/usr/bin/{name}",
            run_fn=_ok_run,
        )
        self.assertEqual(
            lin.resolve_sandbox_backend(),
            (True, False, "linux-bwrap-ro"),
        )
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp).resolve()
            bw = lin.build_bwrap_argv(["git", "status"], td, td, unshare_net=True)
            self.assertEqual(bw[0], "/usr/bin/bwrap")
            self.assertIn("--unshare-net", bw)
            self.assertEqual(bw[-2:], ["git", "status"])

        win = OsPlatformAdapter("win32")
        self.assertEqual(
            win.resolve_sandbox_backend(),
            (True, False, "windows-ast-ro"),
        )

    def test_terminate_process_group_posix_and_win(self) -> None:
        killed_calls = []
        posix_adp = OsPlatformAdapter(
            "darwin",
            killpg_fn=lambda pg, sig: killed_calls.append((pg, int(sig))),
        )
        self.assertEqual(posix_adp.popen_group_kwargs(), {"start_new_session": True})
        res_p = posix_adp.terminate_process_group(_DummyProc(900), pgid=900, force=False)
        self.assertTrue(res_p["ok"])
        self.assertEqual(res_p["method"], "killpg")
        self.assertEqual(len(killed_calls), 1)

        win_adp = OsPlatformAdapter(
            "win32",
            which_fn=lambda name, **_k: r"C:\Windows\System32\taskkill.exe",
            run_fn=lambda argv, **_k: subprocess.CompletedProcess(argv, 0, "OK", ""),
        )
        self.assertIn("creationflags", win_adp.popen_group_kwargs())
        proc_ok = _DummyProc(1234, fail_ctrl_break=False)
        res_brk = win_adp.terminate_process_group(proc_ok, pgid=1234, force=False)
        self.assertEqual(res_brk["method"], "ctrl_break")
        self.assertEqual(len(proc_ok.signals), 1)

        proc_tk = _DummyProc(5678, fail_ctrl_break=True)
        res_tk = win_adp.terminate_process_group(proc_tk, pgid=5678, force=True)
        self.assertTrue(res_tk["ok"])
        self.assertEqual(res_tk["method"], "taskkill")

    def test_read_and_write_clipboard_cross_os(self) -> None:
        recorded = []

        def _win_run(argv: List[str], **kw: Any) -> subprocess.CompletedProcess:
            recorded.append((argv, kw.get("input")))
            return subprocess.CompletedProcess(argv, 0, "clip-body", "")

        win_adp = OsPlatformAdapter(
            "win32",
            which_fn=lambda n, **_k: "powershell.exe" if n == "powershell" else None,
            run_fn=_win_run,
        )
        txt, r_err = win_adp.read_clipboard()
        self.assertIsNone(r_err)
        self.assertEqual(txt, "clip-body")
        ok_w, w_err = win_adp.write_clipboard("hello-win")
        self.assertTrue(ok_w)
        self.assertIsNone(w_err)
        self.assertEqual(recorded[-1][1], "hello-win")

        lin_none = OsPlatformAdapter("linux", which_fn=lambda _n, **_k: None)
        no_txt, err_l = lin_none.read_clipboard()
        self.assertIsNone(no_txt)
        self.assertIn("linux", err_l or "")

    def test_focus_chrome_and_build_editor_argv(self) -> None:
        win_adp = OsPlatformAdapter(
            "win32",
            environ={},
            which_fn=lambda n, **_k: (
                r"C:\Emacs\bin\emacsclientw.exe" if n == "emacsclientw" else None
            ),
        )
        self.assertFalse(win_adp.focus_chrome_window())
        with tempfile.TemporaryDirectory() as tmp:
            target = (Path(tmp).resolve() / "sample.py")
            target.write_text("x = 1\n", encoding="utf-8")
            argv, err = win_adp.build_editor_argv(target, line=17)
            self.assertIsNone(err)
            self.assertEqual(
                argv,
                [r"C:\Emacs\bin\emacsclientw.exe", "-n", "+17", str(target)],
            )

            vs_adp = OsPlatformAdapter(
                "win32",
                environ={"WMC_EDITOR": "code"},
                which_fn=lambda n, **_k: r"C:\VSCode\code.cmd" if n == "code" else None,
            )
            vs_argv, vs_err = vs_adp.build_editor_argv(target, line=9)
            self.assertIsNone(vs_err)
            self.assertEqual(
                vs_argv, [r"C:\VSCode\code.cmd", "-g", f"{target}:9"]
            )
            bad_argv, bad_err = vs_adp.build_editor_argv(Path("rel/file.py"), line=1)
            self.assertIsNone(bad_argv)
            self.assertIsNotNone(bad_err)

    def test_describe_capabilities_snapshot(self) -> None:
        adp = OsPlatformAdapter(
            "win32",
            environ={},
            which_fn=lambda n, **_k: "code.cmd" if n == "code" else None,
        )
        snap = adp.describe_capabilities()
        self.assertEqual(snap["os_family"], "windows")
        self.assertEqual(snap["sandbox_mode"], "windows-ast-ro")
        self.assertFalse(snap["supports_pipe_select"])
        self.assertTrue(snap["editor_available"])
        self.assertEqual(snap["editor_binary"], "code.cmd")


if __name__ == "__main__":
    unittest.main()
