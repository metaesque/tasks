"""Cross-OS sandbox, process-group, clipboard, focus, and editor adapter."""

import ast
import os
import shutil
import signal
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple


class OsPlatformAdapter:
    """Encapsulates macOS, Linux, and Windows host execution and UI seams."""

    OS_MACOS = "macos"
    OS_LINUX = "linux"
    OS_WINDOWS = "windows"

    MODE_MACOS_SEATBELT = "macos-seatbelt-ro"
    MODE_MACOS_INHERITED = "macos-seatbelt-inherited"
    MODE_LINUX_BWRAP = "linux-bwrap-ro"
    MODE_WINDOWS_AST = "windows-ast-ro"
    MODE_UNSANDBOXED = "unsandboxed-fallback"
    MODE_UNAVAILABLE = "unavailable"

    WIN_CREATE_NEW_PROCESS_GROUP = 0x00000200
    WIN_CTRL_BREAK_EVENT = 1
    WIN_PASSTHROUGH_ENV_KEYS = (
        "SYSTEMROOT",
        "WINDIR",
        "COMSPEC",
        "PATHEXT",
        "USERPROFILE",
        "HOMEDRIVE",
        "HOMEPATH",
        "APPDATA",
        "LOCALAPPDATA",
        "PROGRAMFILES",
        "PROGRAMFILES(X86)",
        "PROGRAMDATA",
        "NUMBER_OF_PROCESSORS",
        "PROCESSOR_ARCHITECTURE",
    )
    AST_FORBIDDEN_IMPORTS = frozenset(
        {
            "ctypes",
            "ftplib",
            "http",
            "multiprocessing",
            "pty",
            "requests",
            "shutil",
            "smtplib",
            "socket",
            "ssl",
            "subprocess",
            "tempfile",
            "urllib",
            "webbrowser",
            "winreg",
        }
    )
    AST_FORBIDDEN_ATTRS = frozenset(
        {
            "chmod",
            "chown",
            "kill",
            "killpg",
            "link",
            "makedirs",
            "mkdir",
            "popen",
            "putenv",
            "remove",
            "removedirs",
            "rename",
            "replace",
            "rmdir",
            "spawnl",
            "spawnle",
            "spawnlp",
            "spawnv",
            "spawnve",
            "spawnvp",
            "startfile",
            "symlink",
            "system",
            "truncate",
            "unlink",
            "unsetenv",
            "utime",
            "write_bytes",
            "write_text",
        }
    )
    AST_FORBIDDEN_CALLS = frozenset(
        {"__import__", "compile", "delattr", "eval", "exec", "input", "setattr"}
    )

    def __init__(
        self,
        platform_name: Optional[str] = None,
        environ: Optional[Mapping[str, str]] = None,
        which_fn: Optional[Callable[..., Optional[str]]] = None,
        run_fn: Optional[Callable[..., subprocess.CompletedProcess]] = None,
        popen_fn: Optional[Callable[..., Any]] = None,
        killpg_fn: Optional[Callable[[int, int], None]] = None,
    ) -> None:
        """Bind OS family and injectable env, lookup, and subprocess seams."""
        self.os_family = self.normalize_os_family(platform_name or sys.platform)
        self._environ = environ if environ is not None else os.environ
        self._which_fn = which_fn or shutil.which
        self._run_fn = run_fn or subprocess.run
        self._popen_fn = popen_fn or subprocess.Popen
        self._killpg_fn = killpg_fn or getattr(os, "killpg", None)
        self._bwrap_cache: Dict[str, bool] = {}

    @classmethod
    def normalize_os_family(cls, raw_platform: str) -> str:
        """Normalize sys.platform or friendly OS string into canonical family."""
        low = str(raw_platform or "").strip().lower()
        if low.startswith(("win", "nt", "msys", "cygwin")):
            return cls.OS_WINDOWS
        if low.startswith("darwin") or low in ("macos", "mac", "osx"):
            return cls.OS_MACOS
        return cls.OS_LINUX

    def _is_windows(self) -> bool:
        """Return True when active OS family is Windows."""
        return self.os_family == self.OS_WINDOWS

    def supports_pipe_select(self) -> bool:
        """Return True when selectors/select work on anonymous subprocess pipes."""
        return self.os_family != self.OS_WINDOWS

    def augment_sanitized_env(
        self, env: Dict[str, str], tmp_dir: Path
    ) -> Dict[str, str]:
        """Populate OS-required environment keys for sanitized child processes."""
        out = dict(env)
        resolved_tmp = str(tmp_dir.resolve())
        out["TMPDIR"] = resolved_tmp
        out["TEMP"] = resolved_tmp
        out["TMP"] = resolved_tmp
        if not self._is_windows():
            return out
        for key in self.WIN_PASSTHROUGH_ENV_KEYS:
            val = self._environ.get(key) or self._environ.get(key.lower())
            if val:
                out[key] = str(val)
        out.setdefault("SYSTEMROOT", r"C:\Windows")
        out.setdefault("COMSPEC", r"C:\Windows\System32\cmd.exe")
        out.setdefault("PATHEXT", ".COM;.EXE;.BAT;.CMD;.PY")
        out.setdefault("USERPROFILE", out.get("HOME", str(Path.home())))
        return out

    def build_shell_argv(self, command: str) -> List[str]:
        """Build shell command argv using cmd.exe on Windows or bash/sh on POSIX."""
        if self._is_windows():
            comspec = str(
                self._environ.get("COMSPEC")
                or self._environ.get("ComSpec")
                or "cmd.exe"
            )
            return [comspec, "/d", "/s", "/c", command]
        shell_bin = self._which_fn("bash") or "/bin/sh"
        return [str(shell_bin), "-c", command]

    @classmethod
    def validate_python_ast_readonly(
        cls, code_text: str
    ) -> Tuple[bool, Optional[str]]:
        """Validate a Python -c snippet AST for strictly read-only execution."""
        try:
            tree = ast.parse(code_text or "", filename="<probe_inline>")
        except SyntaxError as exc:
            return False, f"Python AST syntax error at line {exc.lineno}: {exc.msg}"

        for node in ast.walk(tree):
            err = cls._inspect_ast_node(node)
            if err is not None:
                return False, err
        return True, None

    @classmethod
    def _inspect_ast_node(cls, node: ast.AST) -> Optional[str]:
        """Inspect a single Python AST node and return violation message or None."""
        if isinstance(node, ast.Import):
            for alias in node.names:
                root_mod = alias.name.split(".", 1)[0]
                if root_mod in cls.AST_FORBIDDEN_IMPORTS:
                    return f"Forbidden import in read-only AST mode: {alias.name}"
        elif isinstance(node, ast.ImportFrom):
            root_mod = (node.module or "").split(".", 1)[0]
            if root_mod in cls.AST_FORBIDDEN_IMPORTS:
                return f"Forbidden import in read-only AST mode: {node.module}"
        elif isinstance(node, ast.Attribute):
            if node.attr in cls.AST_FORBIDDEN_ATTRS:
                return f"Forbidden attribute access in read-only AST mode: .{node.attr}"
        elif isinstance(node, ast.Call):
            return cls._inspect_ast_call(node)
        return None

    @classmethod
    def _inspect_ast_call(cls, call: ast.Call) -> Optional[str]:
        """Verify open() write modes and dynamic execution builtins on ast.Call."""
        fn_name = ""
        if isinstance(call.func, ast.Name):
            fn_name = call.func.id
        elif isinstance(call.func, ast.Attribute):
            fn_name = call.func.attr
        if fn_name in cls.AST_FORBIDDEN_CALLS:
            return f"Forbidden builtin call in read-only AST mode: {fn_name}()"
        if fn_name == "open":
            mode_val = "r"
            if len(call.args) >= 2:
                arg1 = call.args[1]
                if not isinstance(arg1, ast.Constant) or not isinstance(arg1.value, str):
                    return "open() mode must be a literal read-only string."
                mode_val = arg1.value
            for kw in call.keywords:
                if kw.arg in ("mode", "opener"):
                    if kw.arg == "opener":
                        return "open(opener=...) is forbidden in read-only AST mode."
                    if not isinstance(kw.value, ast.Constant) or not isinstance(
                        kw.value.value, str
                    ):
                        return "open(mode=...) must be a literal read-only string."
                    mode_val = kw.value.value
            if any(ch in mode_val for ch in ("w", "a", "x", "+")):
                return f"Write-capable open() mode {mode_val!r} is forbidden."
        return None

    @classmethod
    def extract_python_inline_code(cls, argv: Sequence[str]) -> Optional[str]:
        """Extract inline code string when argv invokes python -c <code>, else None."""
        if len(argv) < 3:
            return None
        prog = Path(str(argv[0]).replace("\\", "/")).stem.lower()
        if not prog.startswith("python"):
            return None
        for idx in range(1, len(argv) - 1):
            tok = str(argv[idx])
            if tok == "-c":
                return str(argv[idx + 1])
            if not tok.startswith("-"):
                return None
        return None

    def _can_apply_bwrap(self, bwrap_bin: Optional[str] = None) -> bool:
        """Probe once per binary path whether Linux bubblewrap can create a ro jail."""
        if self.os_family != self.OS_LINUX:
            return False
        resolved = bwrap_bin or self._which_fn("bwrap")
        if not resolved:
            return False
        key = str(resolved)
        if key in self._bwrap_cache:
            return self._bwrap_cache[key]
        true_bin = self._which_fn("true") or "/bin/true"
        try:
            res = self._run_fn(
                [key, "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", str(true_bin)],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            )
            ok = int(res.returncode) == 0
        except (OSError, subprocess.SubprocessError):
            ok = False
        self._bwrap_cache[key] = ok
        return ok

    def build_bwrap_argv(
        self,
        inner_argv: Sequence[str],
        tmp_dir: Path,
        cwd: Path,
        unshare_net: bool = True,
        extra_deny_dirs: Sequence[str] = (),
        bwrap_bin: Optional[str] = None,
    ) -> List[str]:
        """Wrap inner_argv in a Linux bubblewrap read-only filesystem jail."""
        resolved_bwrap = str(bwrap_bin or self._which_fn("bwrap") or "bwrap")
        real_tmp = str(tmp_dir.resolve())
        real_cwd = str(cwd.resolve())
        cmd: List[str] = [
            resolved_bwrap,
            "--die-with-parent",
            "--ro-bind",
            "/",
            "/",
            "--dev",
            "/dev",
            "--proc",
            "/proc",
            "--bind",
            real_tmp,
            real_tmp,
        ]
        home = Path.home()
        hide_candidates = [
            str(home / ".ssh"),
            str(home / ".aws"),
            str(home / ".gnupg"),
            str(home / ".config" / "gcloud"),
            str(home / ".config" / "gh"),
            *extra_deny_dirs,
        ]
        for raw_dir in dict.fromkeys(hide_candidates):
            p = Path(str(raw_dir))
            if p.is_dir() and not str(p.resolve()).startswith(real_tmp):
                cmd.extend(["--tmpfs", str(p.resolve())])
        if unshare_net:
            cmd.append("--unshare-net")
        cmd.extend(["--chdir", real_cwd, "--", *[str(a) for a in inner_argv]])
        return cmd

    def resolve_sandbox_backend(
        self,
        use_sandbox: bool = True,
        allow_unsandboxed_fallback: bool = False,
        seatbelt_can_apply_fn: Optional[Callable[[], bool]] = None,
        seatbelt_inherited_fn: Optional[Callable[[], bool]] = None,
    ) -> Tuple[bool, bool, str]:
        """Resolve (sandbox_active, inherited_jail, mode_label) across OS families."""
        if not use_sandbox:
            return False, False, self.MODE_UNSANDBOXED
        if self.os_family == self.OS_MACOS:
            if seatbelt_can_apply_fn is not None and seatbelt_can_apply_fn():
                return True, False, self.MODE_MACOS_SEATBELT
            if seatbelt_inherited_fn is not None and seatbelt_inherited_fn():
                return False, True, self.MODE_MACOS_INHERITED
            if allow_unsandboxed_fallback:
                return False, False, self.MODE_UNSANDBOXED
            return False, False, self.MODE_UNAVAILABLE
        if self.os_family == self.OS_LINUX:
            if self._can_apply_bwrap():
                return True, False, self.MODE_LINUX_BWRAP
            if allow_unsandboxed_fallback:
                return False, False, self.MODE_UNSANDBOXED
            return False, False, self.MODE_UNAVAILABLE
        return True, False, self.MODE_WINDOWS_AST

    def popen_group_kwargs(self) -> Dict[str, Any]:
        """Return subprocess.Popen kwargs placing child in an isolated group."""
        if self._is_windows():
            flag = int(
                getattr(
                    subprocess,
                    "CREATE_NEW_PROCESS_GROUP",
                    self.WIN_CREATE_NEW_PROCESS_GROUP,
                )
            )
            return {"creationflags": flag}
        return {"start_new_session": True}

    def terminate_process_group(
        self, proc: Any, pgid: int = 0, force: bool = False
    ) -> Dict[str, Any]:
        """Terminate a spawned process group safely on POSIX or Windows."""
        pid = int(getattr(proc, "pid", 0) or pgid or 0)
        if self._is_windows():
            return self._terminate_windows_group(proc, pid, force=force)
        sig = signal.SIGKILL if force else signal.SIGTERM
        eff_pgid = int(pgid or pid)
        try:
            if eff_pgid > 0 and callable(self._killpg_fn):
                self._killpg_fn(eff_pgid, sig)
                return {"ok": True, "method": "killpg", "signal_blocked": False}
            if proc is not None:
                (proc.kill() if force else proc.terminate())
                return {"ok": True, "method": "proc", "signal_blocked": False}
        except ProcessLookupError:
            return {"ok": True, "method": "already_exited", "signal_blocked": False}
        except PermissionError:
            if proc is not None:
                try:
                    (proc.kill() if force else proc.terminate())
                    return {"ok": True, "method": "proc_fallback", "signal_blocked": False}
                except ProcessLookupError:
                    return {"ok": True, "method": "already_exited", "signal_blocked": False}
                except PermissionError:
                    return {"ok": False, "method": "blocked", "signal_blocked": True}
            return {"ok": False, "method": "blocked", "signal_blocked": True}
        return {"ok": False, "method": "none", "signal_blocked": False}

    def _terminate_windows_group(
        self, proc: Any, pid: int, force: bool = False
    ) -> Dict[str, Any]:
        """Send CTRL_BREAK_EVENT and/or taskkill /T /F to a Windows process tree."""
        if not force and proc is not None and hasattr(proc, "send_signal"):
            ctrl_brk = int(getattr(signal, "CTRL_BREAK_EVENT", self.WIN_CTRL_BREAK_EVENT))
            try:
                proc.send_signal(ctrl_brk)
                return {"ok": True, "method": "ctrl_break", "signal_blocked": False}
            except OSError:
                pass
        taskkill = self._which_fn("taskkill") or "taskkill"
        if pid > 0:
            try:
                res = self._run_fn(
                    [str(taskkill), "/PID", str(pid), "/T", "/F"],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=5,
                    check=False,
                )
                if int(res.returncode) == 0:
                    return {"ok": True, "method": "taskkill", "signal_blocked": False}
            except (OSError, subprocess.SubprocessError):
                pass
        if proc is not None:
            try:
                (proc.kill() if force else proc.terminate())
                return {"ok": True, "method": "proc_terminate", "signal_blocked": False}
            except OSError:
                pass
        return {"ok": False, "method": "failed", "signal_blocked": False}

    def read_clipboard(self) -> Tuple[Optional[str], Optional[str]]:
        """Read UTF-8 plaintext from the OS clipboard without macOS-only crashes."""
        last_err = f"No clipboard reader available for {self.os_family}."
        for argv in self._clipboard_read_candidates():
            try:
                res = self._run_fn(
                    argv,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=5,
                    check=False,
                )
                if int(res.returncode) == 0:
                    return res.stdout or "", None
                last_err = (res.stderr or res.stdout or f"exit {res.returncode}").strip()
            except (OSError, subprocess.SubprocessError) as exc:
                last_err = str(exc)
        return None, last_err

    def write_clipboard(self, text: str) -> Tuple[bool, Optional[str]]:
        """Write UTF-8 plaintext to the OS clipboard across macOS, Windows, and Linux."""
        payload = text if isinstance(text, str) else str(text)
        last_err = f"No clipboard writer available for {self.os_family}."
        for argv in self._clipboard_write_candidates():
            try:
                res = self._run_fn(
                    argv,
                    input=payload,
                    capture_output=True,
                    text=True,
                    timeout=5,
                    check=False,
                )
                if int(res.returncode) == 0:
                    return True, None
                last_err = (res.stderr or res.stdout or f"exit {res.returncode}").strip()
            except (OSError, subprocess.SubprocessError) as exc:
                last_err = str(exc)
        return False, last_err

    def _clipboard_read_candidates(self) -> List[List[str]]:
        """Return ordered clipboard-read command candidates for active OS family."""
        if self.os_family == self.OS_MACOS:
            p = self._which_fn("pbpaste") or "/usr/bin/pbpaste"
            return [[str(p)]]
        if self.os_family == self.OS_WINDOWS:
            out: List[List[str]] = []
            for ps in ("powershell", "pwsh"):
                found = self._which_fn(ps)
                if found:
                    out.append([str(found), "-NoProfile", "-Command", "Get-Clipboard -Raw"])
            return out or [["powershell.exe", "-NoProfile", "-Command", "Get-Clipboard -Raw"]]
        cands: List[List[str]] = []
        for spec in (
            ("wl-paste", ["--no-newline"]),
            ("xclip", ["-selection", "clipboard", "-o"]),
            ("xsel", ["--clipboard", "--output"]),
        ):
            found = self._which_fn(spec[0])
            if found:
                cands.append([str(found), *spec[1]])
        return cands

    def _clipboard_write_candidates(self) -> List[List[str]]:
        """Return ordered clipboard-write command candidates for active OS family."""
        if self.os_family == self.OS_MACOS:
            p = self._which_fn("pbcopy") or "/usr/bin/pbcopy"
            return [[str(p)]]
        if self.os_family == self.OS_WINDOWS:
            out: List[List[str]] = []
            for ps in ("powershell", "pwsh"):
                found = self._which_fn(ps)
                if found:
                    out.append(
                        [str(found), "-NoProfile", "-Command", "$input | Set-Clipboard"]
                    )
            clip_bin = self._which_fn("clip")
            if clip_bin:
                out.append([str(clip_bin)])
            return out or [["clip.exe"]]
        cands: List[List[str]] = []
        for spec in (
            ("wl-copy", []),
            ("xclip", ["-selection", "clipboard"]),
            ("xsel", ["--clipboard", "--input"]),
        ):
            found = self._which_fn(spec[0])
            if found:
                cands.append([str(found), *spec[1]])
        return cands

    def focus_chrome_window(
        self,
        app_name: str = "Google Chrome",
        osascript_runner: Optional[Callable[[List[str]], bool]] = None,
    ) -> bool:
        """Raise Google Chrome on macOS or return False cleanly on non-macOS hosts."""
        argv = ["osascript", "-e", f'tell application "{app_name}" to activate']
        if osascript_runner is not None:
            return bool(osascript_runner(argv))
        if self.os_family != self.OS_MACOS:
            return False
        osa = self._which_fn("osascript")
        if not osa:
            return False
        try:
            res = self._run_fn(
                [str(osa), argv[1], argv[2]],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            )
            return int(res.returncode) == 0
        except (OSError, subprocess.SubprocessError):
            return False

    def build_editor_argv(
        self, target_path: Path, line: int = 1
    ) -> Tuple[Optional[List[str]], Optional[str]]:
        """Resolve cross-OS non-blocking editor argv for target_path and line."""
        raw_str = str(target_path)
        win_abs = self._is_windows() and (
            (len(raw_str) >= 3 and raw_str[0].isalpha() and raw_str[1] == ":" and raw_str[2] in ("/", "\\"))
            or raw_str.startswith("\\\\")
        )
        if not (target_path.is_absolute() or win_abs):
            return None, "Target path passed to editor launcher must be absolute."
        safe_line = max(1, int(line or 1))
        resolved_str = raw_str

        custom_ed = str(self._environ.get("WMC_EDITOR") or "").strip()
        if custom_ed:
            found_ed = self._which_fn(custom_ed) or (
                custom_ed if Path(custom_ed).is_file() else None
            )
            if found_ed:
                stem = Path(str(found_ed).replace("\\", "/")).stem.lower()
                if stem in ("code", "code-insiders", "codium", "cursor"):
                    return [str(found_ed), "-g", f"{resolved_str}:{safe_line}"], None
                return [str(found_ed), "-n", f"+{safe_line}", resolved_str], None

        emacs_bins = (
            ("emacsclientw", "emacsclient")
            if self._is_windows()
            else ("emacsclient",)
        )
        for cand in emacs_bins:
            found = self._which_fn(cand)
            if found:
                return [str(found), "-n", f"+{safe_line}", resolved_str], None

        if self._is_windows():
            for vs_cand in ("code", "cursor"):
                found_vs = self._which_fn(vs_cand)
                if found_vs:
                    return [str(found_vs), "-g", f"{resolved_str}:{safe_line}"], None
        return None, "emacsclient binary not found on PATH."

    def describe_capabilities(
        self,
        seatbelt_can_apply_fn: Optional[Callable[[], bool]] = None,
        seatbelt_inherited_fn: Optional[Callable[[], bool]] = None,
    ) -> Dict[str, Any]:
        """Return JSON-serializable host OS, sandbox, clipboard, and editor status."""
        sb_active, sb_inherited, sb_mode = self.resolve_sandbox_backend(
            use_sandbox=True,
            allow_unsandboxed_fallback=True,
            seatbelt_can_apply_fn=seatbelt_can_apply_fn,
            seatbelt_inherited_fn=seatbelt_inherited_fn,
        )
        dummy_abs = Path("C:/probe.txt") if self._is_windows() else Path("/probe.txt")
        ed_argv, _ = self.build_editor_argv(dummy_abs, line=1)
        return {
            "os_family": self.os_family,
            "platform": sys.platform,
            "sandbox_mode": sb_mode,
            "sandbox_active": sb_active,
            "sandbox_inherited": sb_inherited,
            "supports_pipe_select": self.supports_pipe_select(),
            "clipboard_read_available": bool(self._clipboard_read_candidates()),
            "clipboard_write_available": bool(self._clipboard_write_candidates()),
            "editor_available": ed_argv is not None,
            "editor_binary": ed_argv[0] if ed_argv else None,
        }
