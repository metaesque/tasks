"""macOS XNU Seatbelt capability inspector, SBPL builder, & jailed probe step executor."""

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from mxy.tasks.OsPlatformAdapter import OsPlatformAdapter
from mxy.tasks.ProjectBundler import ProjectBundler


class ProbeSeatbeltExecutor:
    """Builds Seatbelt SBPL profiles, stages clean probe envs, and runs jailed commands."""

    SEATBELT_ACTIVE_ENV = "WMC_SEATBELT_ACTIVE"
    DEFAULT_SANDBOX_BIN = Path("/usr/bin/sandbox-exec")
    MACOS_TAILSCALE_APP_BIN = Path("/Applications/Tailscale.app/Contents/MacOS/Tailscale")

    MAX_COMBINED_OUTPUT_BYTES = 24 * 1024
    HEAD_KEEP_BYTES = 16 * 1024
    TAIL_KEEP_BYTES = 8 * 1024

    TOKEN_REDACT_RE = re.compile(
        r"((?:API_KEY|SECRET|TOKEN|PASSWORD)\s*[=:]\s*['\"]?)([^\s'\"\n]{6,})(['\"]?)",
        re.IGNORECASE,
    )
    OAUTH_BEARER_RE = re.compile(r"\bya29\.[A-Za-z0-9_.-]{16,}\b")

    _CAN_APPLY_CACHE: Dict[Tuple[int, str], Tuple[bool, str]] = {}
    _NET_CACHE: Dict[Tuple[int, str], bool] = {}
    _SIGNAL_CACHE: Dict[Tuple[int, str], bool] = {}

    @staticmethod
    def collect_allowlisted_binary_names(spec: Dict[str, Any]) -> List[str]:
        """Collect unique allowlisted binary basenames from the active allowlist spec."""
        names: List[str] = ["gcloud"]
        for key in ("simple_binaries", "network_readonly_binaries"):
            for item in spec.get(key) or []:
                b_name = Path(str(item or "").strip()).name
                if b_name and b_name not in names:
                    names.append(b_name)
        for key in (
            "flag_guarded_binaries",
            "subcommand_binaries",
            "daemon_subcommand_binaries",
        ):
            mapping = spec.get(key) or {}
            if isinstance(mapping, dict):
                for raw_bin in mapping.keys():
                    b_name = Path(str(raw_bin or "").strip()).name
                    if b_name and b_name not in names:
                        names.append(b_name)
        for ws_entry in spec.get("workspace_scripts") or []:
            if isinstance(ws_entry, dict):
                for runner_name in ws_entry.get("runners") or []:
                    b_name = Path(str(runner_name or "").strip()).name
                    if b_name and b_name not in names:
                        names.append(b_name)
        return names

    @staticmethod
    def _is_outside_standard_system_roots(dir_path: Path) -> bool:
        """Return True if dir_path lies outside /usr and /opt/homebrew."""
        posix_str = str(dir_path).rstrip("/")
        if posix_str in ("/usr", "/opt/homebrew", "/bin", "/sbin"):
            return False
        if posix_str.startswith(("/usr/", "/opt/homebrew/")):
            return False
        return True

    @classmethod
    def _resolve_preferred_python(
        cls,
        startup_path: Optional[str] = None,
        cwd: Optional[Path] = None,
        environ: Optional[Dict[str, str]] = None,
    ) -> Path:
        """Resolve lexical venv python3 ahead of /usr/bin/python3 without resolving symlinks."""
        env_map = environ if environ is not None else os.environ
        venv_raw = str(env_map.get("VIRTUAL_ENV") or "").strip()
        if venv_raw:
            for rel in (("bin", "python3"), ("Scripts", "python.exe")):
                cand = Path(venv_raw).expanduser().joinpath(*rel)
                if cand.is_file():
                    return cand
        cur_py = Path(os.path.abspath(sys.executable))
        if getattr(sys, "prefix", "") != getattr(sys, "base_prefix", "") and cur_py.is_file():
            return cur_py
        roots: List[Path] = []
        if cwd is not None:
            roots.extend([cwd, *cwd.parents[:4]])
        here = Path(__file__).resolve()
        if len(here.parents) > 5:
            roots.extend([here.parents[4], here.parents[5]])
        for base in roots:
            for vdir in (".venv", "venv"):
                cand = base / vdir / "bin" / "python3"
                if cand.is_file():
                    return cand
        if str(cur_py) not in ("/usr/bin/python3", "/usr/bin/python") and cur_py.is_file():
            return cur_py
        found = shutil.which("python3", path=startup_path or env_map.get("PATH", ""))
        if found and found not in ("/usr/bin/python3", "/usr/bin/python"):
            return Path(found)
        return cur_py

    @classmethod
    def _build_candidate_search_dirs(cls, startup_path: str) -> Tuple[List[str], Dict[str, int]]:
        """Assemble ordered candidate binary search directories and rank map."""
        home_dir = Path.home()
        py_dir = str(cls._resolve_preferred_python(startup_path=startup_path).parent)
        candidates: List[str] = [py_dir] if py_dir else []
        for raw_entry in (startup_path or "").split(os.pathsep):
            clean_entry = raw_entry.strip()
            if clean_entry:
                expanded = str(Path(clean_entry).expanduser())
                if expanded not in candidates:
                    candidates.append(expanded)
        for fb_dir in (
            str(home_dir / ".cargo" / "bin"), str(home_dir / ".local" / "bin"),
            "/opt/local/bin", "/opt/homebrew/bin", "/usr/local/bin",
            "/usr/bin", "/bin", "/usr/sbin", "/sbin",
        ):
            if fb_dir not in candidates:
                candidates.append(fb_dir)
        dir_rank: Dict[str, int] = {}
        for rank_idx, raw_cand in enumerate(candidates):
            cand_p = Path(raw_cand)
            dir_rank.setdefault(str(cand_p), rank_idx)
            if cand_p.exists():
                try:
                    dir_rank.setdefault(str(cand_p.resolve()), rank_idx)
                except OSError:
                    pass
        return candidates, dir_rank

    @classmethod
    def resolve_allowlisted_binary_dirs(
        cls,
        spec: Dict[str, Any],
        startup_path: str,
        tmp_dir: Optional[Path] = None,
    ) -> Tuple[List[str], Tuple[str, ...]]:
        """Resolve allowlisted binaries via startup PATH; return (env_dirs, sbpl_read_dirs)."""
        sensitive_frags = tuple(
            str(s).lower() for s in (spec.get("sensitive_path_fragments") or [])
        )
        candidate_dirs, dir_rank = cls._build_candidate_search_dirs(startup_path)
        combined_search_path = os.pathsep.join(candidate_dirs)
        resolved_tmp_str = str(tmp_dir.resolve()) if tmp_dir is not None else ""

        def is_safe_bin_dir(cand_dir: Path) -> bool:
            if not cand_dir.is_absolute():
                return False
            s_norm = str(cand_dir).replace("\\", "/")
            s_low = s_norm.lower()
            if "/.git/" in f"{s_low}/" or s_low.endswith("/.git"):
                return False
            if resolved_tmp_str and (
                s_norm == resolved_tmp_str or s_norm.startswith(f"{resolved_tmp_str}/")
            ):
                return False
            return not any(frag and (frag in s_low or s_low.endswith(frag)) for frag in sensitive_frags)

        env_dirs: List[str] = []
        sbpl_extra_read_dirs: List[str] = []
        for bin_name in cls.collect_allowlisted_binary_names(spec):
            found = shutil.which(bin_name, path=combined_search_path)
            if not found:
                continue
            lexical_file = Path(found).expanduser()
            lexical_parent = (
                lexical_file.parent.resolve()
                if lexical_file.parent.exists()
                else lexical_file.parent
            )
            try:
                real_parent = lexical_file.resolve().parent
            except OSError:
                real_parent = lexical_parent

            for p_cand in (lexical_parent, real_parent):
                if not is_safe_bin_dir(p_cand) or not p_cand.is_dir():
                    continue
                p_str = str(p_cand)
                if p_cand == lexical_parent and p_str not in env_dirs:
                    env_dirs.append(p_str)
                if cls._is_outside_standard_system_roots(p_cand) and p_str not in sbpl_extra_read_dirs:
                    sbpl_extra_read_dirs.append(p_str)

        env_dirs.sort(key=lambda d_str: dir_rank.get(d_str, len(candidate_dirs)))
        return env_dirs, tuple(sbpl_extra_read_dirs)

    @classmethod
    def _probe_seatbelt_apply(
        cls,
        sandbox_bin: Path = DEFAULT_SANDBOX_BIN,
        cache_owner: Any = None,
    ) -> Tuple[bool, str]:
        """Probe once per (pid, sandbox_bin) whether XNU permits applying a Seatbelt profile."""
        cache = getattr(cache_owner, "_CAN_APPLY_SEATBELT_CACHE", None)
        if not isinstance(cache, dict):
            cache = cls._CAN_APPLY_CACHE
        cache_key = (os.getpid(), str(sandbox_bin))
        if cache_key in cache:
            return cache[cache_key]

        if not sandbox_bin.is_file() or not Path("/usr/bin/true").is_file():
            verdict = (False, "missing_binary")
            cache[cache_key] = verdict
            return verdict

        try:
            res = subprocess.run(
                [str(sandbox_bin), "-p", "(version 1)\n(allow default)\n", "/usr/bin/true"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            )
            if res.returncode == 0:
                verdict = (True, "")
            else:
                err_low = f"{res.stderr or ''} {res.stdout or ''}".strip().lower()
                verdict = (False, err_low or f"exit_{res.returncode}")
        except OSError as exc:
            verdict = (False, str(exc).lower())

        cache[cache_key] = verdict
        return verdict

    @classmethod
    def can_apply_seatbelt(
        cls, sandbox_bin: Path = DEFAULT_SANDBOX_BIN, cache_owner: Any = None
    ) -> bool:
        """Return True if sandbox-exec exists and XNU allows sandbox_apply in this process."""
        ok, _err = cls._probe_seatbelt_apply(sandbox_bin, cache_owner=cache_owner)
        return ok

    @classmethod
    def is_inherited_seatbelt_jail(
        cls, sandbox_bin: Path = DEFAULT_SANDBOX_BIN, cache_owner: Any = None
    ) -> bool:
        """Return True when sandbox_bin exists and XNU already jailed the parent process."""
        if not sandbox_bin.is_file():
            return False
        can_apply, err_low = cls._probe_seatbelt_apply(sandbox_bin, cache_owner=cache_owner)
        if can_apply:
            return False
        if os.environ.get(cls.SEATBELT_ACTIVE_ENV) == "1":
            return True
        return "sandbox_apply: operation not permitted" in err_low

    @classmethod
    def supports_seatbelt_net_clause(
        cls, sandbox_bin: Path = DEFAULT_SANDBOX_BIN, cache_owner: Any = None
    ) -> bool:
        """Probe once per (pid, sandbox_bin) whether sandbox-exec accepts remote ip filters."""
        cache = getattr(cache_owner, "_NET_SANDBOX_CACHE", None)
        if not isinstance(cache, dict):
            cache = cls._NET_CACHE
        cache_key = (os.getpid(), str(sandbox_bin))
        if cache_key in cache:
            return cache[cache_key]
        if not cls.can_apply_seatbelt(sandbox_bin, cache_owner=cache_owner):
            cache[cache_key] = False
            return False

        test_profile = (
            "(version 1)\n(allow default)\n"
            '(deny network-outbound (remote ip "*:*"))\n'
            '(allow network-outbound (remote ip "localhost:*"))\n'
        )
        try:
            res = subprocess.run(
                [str(sandbox_bin), "-p", test_profile, "/usr/bin/true"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            )
            supported = res.returncode == 0
        except OSError:
            supported = False
        cache[cache_key] = supported
        return supported

    @classmethod
    def supports_seatbelt_signal_clause(
        cls, sandbox_bin: Path = DEFAULT_SANDBOX_BIN, cache_owner: Any = None
    ) -> bool:
        """Probe once per (pid, sandbox_bin) whether '(deny signal (target others))' works."""
        cache = getattr(cache_owner, "_SIGNAL_SANDBOX_CACHE", None)
        if not isinstance(cache, dict):
            cache = cls._SIGNAL_CACHE
        cache_key = (os.getpid(), str(sandbox_bin))
        if cache_key in cache:
            return cache[cache_key]
        if not cls.can_apply_seatbelt(sandbox_bin, cache_owner=cache_owner):
            cache[cache_key] = False
            return False

        test_profile = "(version 1)\n(allow default)\n(deny signal (target others))\n"
        try:
            res = subprocess.run(
                [str(sandbox_bin), "-p", test_profile, "/usr/bin/true"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            )
            supported = res.returncode == 0
        except OSError:
            supported = False
        cache[cache_key] = supported
        return supported

    @staticmethod
    def _filter_safe_extra_reads(
        extra_allow_read_paths: Tuple[str, ...],
        deny_reads: Sequence[str],
        sensitive_frags: Tuple[str, ...],
    ) -> List[str]:
        """Filter extra_allow_read_paths against protected credential fragments and deny_reads."""
        safe_extra_reads: List[str] = []
        for raw_allow in extra_allow_read_paths or ():
            clean_allow = str(raw_allow or "").strip().rstrip("/")
            if not clean_allow or not clean_allow.startswith("/"):
                continue
            low_allow = clean_allow.lower()
            if any(frag and (frag in low_allow or low_allow.endswith(frag)) for frag in sensitive_frags):
                continue
            if any(clean_allow == dr or clean_allow.startswith(f"{dr}/") for dr in deny_reads if dr):
                continue
            if clean_allow not in safe_extra_reads:
                safe_extra_reads.append(clean_allow)
        return safe_extra_reads

    @classmethod
    def build_seatbelt_profile(
        cls,
        allowed_tmp_dir: Path,
        home_dir: Optional[Path] = None,
        include_net_deny: bool = True,
        allow_localhost_net: bool = False,
        allow_docker_socket: bool = False,
        extra_deny_read_paths: Tuple[str, ...] = (),
        include_signal_deny: bool = False,
        extra_allow_read_paths: Tuple[str, ...] = (),
        sensitive_fragments: Optional[Sequence[str]] = None,
    ) -> str:
        """Build macOS Seatbelt SBPL profile scoped to the step's capability profile."""
        real_tmp = str(allowed_tmp_dir.resolve()).rstrip("/")
        real_home = str((home_dir or Path.home()).resolve()).rstrip("/")

        write_allows = [
            '(literal "/dev/null")',
            '(literal "/dev/zero")',
            '(literal "/dev/dtracehelper")',
            f'(subpath "{real_tmp}")',
        ]
        if allow_docker_socket:
            write_allows.extend([
                '(literal "/var/run/docker.sock")',
                '(literal "/private/var/run/docker.sock")',
                f'(subpath "{real_home}/.orbstack/run")',
            ])

        deny_reads = [
            f"{real_home}/.ssh", f"{real_home}/.aws", f"{real_home}/.gnupg",
            f"{real_home}/.config/hcip", f"{real_home}/.config/gcloud",
            f"{real_home}/.config/gh", f"{real_home}/Library/Keychains",
            f"{real_home}/Library/Cookies",
            f"{real_home}/Library/Application Support/Google/Chrome",
            *extra_deny_read_paths,
        ]
        if not allow_docker_socket:
            deny_reads.append(f"{real_home}/.orbstack/run")

        default_frags = (
            "/.ssh", "/.aws", "/.gnupg", "/.netrc", "/.config/hcip",
            "/.config/gcloud", "/.config/gh", "/.gcloud_probe_ro",
            "/library/keychains", "/library/cookies",
        )
        frags = tuple(str(s).lower() for s in (sensitive_fragments or default_frags))
        safe_extra = cls._filter_safe_extra_reads(extra_allow_read_paths, deny_reads, frags)

        subpath_clauses = " ".join(f'(subpath "{p}")' for p in deny_reads if p)
        literal_denies = [f'(literal "{real_home}/.netrc")']
        if not allow_docker_socket:
            literal_denies.extend([
                '(literal "/var/run/docker.sock")',
                '(literal "/private/var/run/docker.sock")',
            ])

        lines = [
            "(version 1)",
            "(allow default)",
            "(deny file-write*)",
            f"(allow file-write* {' '.join(write_allows)})",
        ]
        if safe_extra:
            lines.append(f"(allow file-read* {' '.join(f'(subpath \"{p}\")' for p in safe_extra)})")
        lines.append(f"(deny file-read* {subpath_clauses} {' '.join(literal_denies)})")
        if include_signal_deny:
            lines.append("(deny signal (target others))")
        if include_net_deny:
            lines.append('(deny network-outbound (remote ip "*:*"))')
            if allow_localhost_net:
                lines.append('(allow network-outbound (remote ip "localhost:*"))')
        return "\n".join(lines) + "\n"

    @classmethod
    def _discover_default_bin_dirs(
        cls,
        default_spec: Dict[str, Any],
        resolved_tmp: str,
        startup_path: Optional[str],
    ) -> List[str]:
        """Discover safe parent directories for allowlisted binaries when extra_path_dirs is omitted."""
        raw_startup = startup_path if startup_path is not None else os.environ.get("PATH", "")
        candidate_dirs, _rank = cls._build_candidate_search_dirs(raw_startup)
        combined_path = os.pathsep.join(candidate_dirs)
        sensitive_frags = tuple(
            str(s).lower() for s in (default_spec.get("sensitive_path_fragments") or [])
        )
        discovered: List[str] = []
        for bin_name in cls.collect_allowlisted_binary_names(default_spec):
            found_bin = shutil.which(bin_name, path=combined_path)
            if not found_bin:
                continue
            parent_p = Path(found_bin).expanduser().parent
            if parent_p.exists():
                parent_p = parent_p.resolve()
            p_str = str(parent_p)
            p_low = p_str.lower()
            if (
                not parent_p.is_absolute()
                or p_str == resolved_tmp
                or p_str.startswith(f"{resolved_tmp}/")
                or "/.git/" in f"{p_low}/"
                or any(f and (f in p_low or p_low.endswith(f)) for f in sensitive_frags)
            ):
                continue
            if p_str not in discovered:
                discovered.append(p_str)
        return discovered

    @classmethod
    def build_sanitized_env(
        cls,
        tmp_dir: Path,
        default_spec: Dict[str, Any],
        seatbelt_active: bool = False,
        extra_path_dirs: Optional[Sequence[str]] = None,
        startup_path: Optional[str] = None,
        os_adapter: Optional[OsPlatformAdapter] = None,
    ) -> Dict[str, str]:
        """Construct minimal secret-free environment dictionary for probe child processes."""
        adp = os_adapter or OsPlatformAdapter()
        pref_py = cls._resolve_preferred_python(startup_path=startup_path)
        resolved_tmp = str(tmp_dir.resolve())
        std_paths: List[str] = []
        for raw_exe in (str(pref_py), sys.executable):
            lex_dir = str(Path(os.path.abspath(raw_exe)).parent)
            try:
                res_dir = str(Path(raw_exe).resolve().parent)
            except OSError:
                res_dir = lex_dir
            for cand_dir in (lex_dir, res_dir):
                if cand_dir and cand_dir not in std_paths:
                    std_paths.append(cand_dir)
        if extra_path_dirs is not None:
            for d_item in extra_path_dirs:
                clean_d = str(d_item or "").strip()
                if clean_d and clean_d not in std_paths:
                    std_paths.append(clean_d)
        else:
            for d_disc in cls._discover_default_bin_dirs(default_spec, resolved_tmp, startup_path):
                if d_disc not in std_paths:
                    std_paths.append(d_disc)
        if adp.os_family == OsPlatformAdapter.OS_WINDOWS:
            sys_root = os.environ.get("SYSTEMROOT") or r"C:\Windows"
            sys_dirs = (
                str(Path(sys_root) / "System32"), str(Path(sys_root)),
                str(Path(sys_root) / "System32" / "Wbem"),
                str(Path(sys_root) / "System32" / "WindowsPowerShell" / "v1.0"),
            )
        else:
            sys_dirs = ("/opt/homebrew/bin", "/opt/local/bin", "/usr/local/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin")
        for sys_dir in sys_dirs:
            if sys_dir not in std_paths:
                std_paths.append(sys_dir)
        env = {
            "PATH": os.pathsep.join(list(dict.fromkeys(std_paths))),
            "HOME": str(Path.home()), "LANG": os.environ.get("LANG", "en_US.UTF-8"),
            "TERM": "dumb", "TMPDIR": resolved_tmp,
            "MPLCONFIGDIR": str((tmp_dir / "mpl").resolve()),
            "XDG_CACHE_HOME": str((tmp_dir / "xdg").resolve()),
            "PYTHONDONTWRITEBYTECODE": "1", "NO_COLOR": "1", "GIT_TERMINAL_PROMPT": "0",
        }
        if seatbelt_active:
            env[cls.SEATBELT_ACTIVE_ENV] = "1"
        return adp.augment_sanitized_env(env, tmp_dir)

    @staticmethod
    def stage_gcloud_ro_env(ro_src: Path, tmp_dir: Path, env: Dict[str, str]) -> None:
        """Stage isolated metaclaw-probe-ro SA key inside tmp_dir for a gcloud step."""
        src_key = ro_src / "sa_key.json"
        if not src_key.is_file():
            return

        staged_root = tmp_dir / "gcloud_ro"
        staged_cfg = staged_root / "config"
        staged_cfg.mkdir(parents=True, exist_ok=True)
        staged_key = staged_root / "sa_key.json"
        shutil.copy2(src_key, staged_key)
        try:
            os.chmod(staged_key, 0o600)
        except OSError:
            pass

        env["CLOUDSDK_CONFIG"] = str(staged_cfg)
        env["CLOUDSDK_AUTH_CREDENTIAL_FILE_OVERRIDE"] = str(staged_key)
        env["CLOUDSDK_CORE_DISABLE_FILE_LOGGING"] = "1"
        env["CLOUDSDK_CORE_DISABLE_PROMPTS"] = "1"
        env["CLOUDSDK_CORE_DISABLE_USAGE_REPORTING"] = "true"

        meta_file = ro_src / "probe_meta.json"
        if meta_file.is_file():
            try:
                meta = json.loads(meta_file.read_text(encoding="utf-8"))
                def_proj = str(meta.get("default_project") or "").strip()
                if def_proj:
                    env["CLOUDSDK_CORE_PROJECT"] = def_proj
            except Exception:
                pass

    @classmethod
    def sanitize_and_cap_output(cls, raw_output: str) -> Tuple[str, bool]:
        """Redact exposed secrets/tokens and cap combined command output to 24 KB."""
        redacted = ProjectBundler.redact_bundle_secrets(raw_output, "probe-output")
        redacted = cls.TOKEN_REDACT_RE.sub(r"\1<REDACTED_SECRET>\3", redacted)
        redacted = cls.OAUTH_BEARER_RE.sub("ya29.<REDACTED_OAUTH_TOKEN>", redacted)
        encoded = redacted.encode("utf-8", errors="replace")
        if len(encoded) <= cls.MAX_COMBINED_OUTPUT_BYTES:
            return redacted, False

        head_txt = encoded[: cls.HEAD_KEEP_BYTES].decode("utf-8", errors="ignore")
        tail_txt = encoded[-cls.TAIL_KEEP_BYTES :].decode("utf-8", errors="ignore")
        omitted = len(encoded) - cls.HEAD_KEEP_BYTES - cls.TAIL_KEEP_BYTES
        combined = (
            f"{head_txt.rstrip()}\n\n"
            f"... [TRUNCATED {omitted:,} BYTES BY PROBE OUTPUT CAP] ...\n\n"
            f"{tail_txt.lstrip()}"
        )
        return combined, True

    @classmethod
    def prepare_exec_argv(
        cls,
        clean_cmd: str,
        uses_shell: bool,
        env: Dict[str, str],
        tailscale_app_bin: Path = MACOS_TAILSCALE_APP_BIN,
        os_adapter: Optional[OsPlatformAdapter] = None,
        cwd: Optional[Path] = None,
    ) -> List[str]:
        """Build final child argv resolving Python, Tailscale, and PATH binaries."""
        adp = os_adapter or OsPlatformAdapter()
        if uses_shell:
            return adp.build_shell_argv(clean_cmd)
        is_win = adp.os_family == OsPlatformAdapter.OS_WINDOWS
        argv = shlex.split(clean_cmd, posix=not is_win)
        if is_win:
            argv = [tok[1:-1] if len(tok) >= 2 and tok[0] == tok[-1] and tok[0] in ("'", '"') else tok for tok in argv]
        if argv:
            raw0 = argv[0]
            prog = Path(raw0.replace("\\", "/")).name
            prog_low = prog.lower()
            if prog_low in ("python3", "python", "python.exe", "python3.exe") and ("/" not in raw0 and "\\" not in raw0):
                argv[0] = str(cls._resolve_preferred_python(startup_path=env.get("PATH"), cwd=cwd))
            elif prog_low == "tailscale" and shutil.which("tailscale", path=env.get("PATH")) is None and tailscale_app_bin.is_file():
                argv[0] = str(tailscale_app_bin)
            elif "/" not in raw0 and "\\" not in raw0:
                resolved_bin = shutil.which(prog, path=env.get("PATH"))
                if resolved_bin:
                    argv[0] = resolved_bin
        return argv

    @staticmethod
    def _invoke_jailed_subprocess(
        runner: Any,
        inner_argv: List[str],
        tmp_dir: Path,
        env: Dict[str, str],
        resolved_cwd: Path,
        exec_prof: str,
        sandbox_active: bool,
        extra_deny: Tuple[str, ...],
        sbpl_read_dirs: Tuple[str, ...],
        timeout_sec: float,
        sandbox_mode: str = OsPlatformAdapter.MODE_MACOS_SEATBELT,
        os_adapter: Optional[OsPlatformAdapter] = None,
    ) -> Tuple[Optional[int], str]:
        """Wrap inner_argv in active OS jail, run with DEVNULL stdin, and return (rc, out)."""
        adp = os_adapter or getattr(runner, "os_adapter", None) or OsPlatformAdapter()
        needs_remote_net = exec_prof in (runner.PROFILE_GCLOUD_RO, runner.PROFILE_NET_RO)
        needs_daemon_sock = exec_prof == runner.PROFILE_DAEMON_SOCKET
        needs_localhost = exec_prof in (
            runner.PROFILE_DAEMON_SOCKET,
            runner.PROFILE_LOCALHOST_LOOPBACK,
        )
        if sandbox_active and sandbox_mode == OsPlatformAdapter.MODE_WINDOWS_AST:
            inline_py = adp.extract_python_inline_code(inner_argv)
            if inline_py is not None:
                ast_ok, ast_err = adp.validate_python_ast_readonly(inline_py)
                if not ast_ok:
                    return 126, f"[AST READONLY BLOCKED] {ast_err}"
            full_argv = list(inner_argv)
        elif sandbox_active and sandbox_mode == OsPlatformAdapter.MODE_LINUX_BWRAP:
            unshare_net = not (needs_remote_net or needs_localhost or needs_daemon_sock)
            full_argv = adp.build_bwrap_argv(
                inner_argv,
                tmp_dir=tmp_dir,
                cwd=resolved_cwd,
                unshare_net=unshare_net,
                extra_deny_dirs=extra_deny,
            )
        elif sandbox_active:
            net_ok = runner._supports_seatbelt_net_clause(runner.sandbox_bin)
            sig_ok = runner._supports_seatbelt_signal_clause(runner.sandbox_bin)
            profile = runner.build_seatbelt_profile(
                tmp_dir,
                include_net_deny=(net_ok and not needs_remote_net),
                allow_localhost_net=needs_localhost,
                allow_docker_socket=needs_daemon_sock,
                extra_deny_read_paths=extra_deny,
                include_signal_deny=sig_ok,
                extra_allow_read_paths=sbpl_read_dirs,
            )
            full_argv = [str(runner.sandbox_bin), "-p", profile, *inner_argv]
        else:
            full_argv = list(inner_argv)

        try:
            proc = subprocess.run(
                full_argv,
                cwd=str(resolved_cwd),
                env=env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=max(1.0, float(timeout_sec)),
                check=False,
            )
            combined_raw = (proc.stdout or "") + (
                f"\n[stderr]\n{proc.stderr}" if proc.stderr else ""
            )
            return proc.returncode, combined_raw
        except subprocess.TimeoutExpired as exc:
            partial = ((exc.stdout or "") if isinstance(exc.stdout, str) else "") + (
                (exc.stderr or "") if isinstance(exc.stderr, str) else ""
            )
            return 124, f"{partial}\n[TIMEOUT] Command exceeded {timeout_sec:.1f}s limit."
        except OSError as exc:
            return 127, f"[EXEC ERROR] {exc}"

    @classmethod
    def execute_cmd_step(
        cls,
        runner: Any,
        idx: int,
        effective_cmd: str,
        recheck: Dict[str, Any],
        resolved_cwd: Path,
        sandbox_active: bool,
        inherited_seatbelt: bool,
        extra_deny: Tuple[str, ...],
        timeout_sec: float,
        sandbox_mode: Optional[str] = None,
    ) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        """Execute one classified probe command inside temporary OS jail and return result."""
        adp = getattr(runner, "os_adapter", None) or OsPlatformAdapter()
        eff_mode = sandbox_mode or (
            OsPlatformAdapter.MODE_WINDOWS_AST
            if adp.os_family == OsPlatformAdapter.OS_WINDOWS and sandbox_active
            else (
                OsPlatformAdapter.MODE_LINUX_BWRAP
                if adp.os_family == OsPlatformAdapter.OS_LINUX and sandbox_active
                else OsPlatformAdapter.MODE_MACOS_SEATBELT
            )
        )
        exec_prof = recheck.get("exec_profile", runner.PROFILE_LOCAL_STRICT)
        t0 = time.monotonic()
        with tempfile.TemporaryDirectory(prefix="wmc_probe_") as tmp_s:
            tmp_dir = Path(tmp_s).resolve()
            env_dirs, sbpl_read_dirs = runner.resolve_allowlisted_binary_dirs(tmp_dir)
            raw_env = runner._build_sanitized_env(
                tmp_dir,
                seatbelt_active=(sandbox_active or inherited_seatbelt),
                extra_path_dirs=env_dirs,
                startup_path=runner.startup_path,
            )
            env = adp.augment_sanitized_env(raw_env, tmp_dir)
            if exec_prof == runner.PROFILE_GCLOUD_RO and not recheck["uses_shell_syntax"]:
                cls.stage_gcloud_ro_env(runner.gcloud_probe_ro_dir(), tmp_dir, env)
            try:
                inner_argv = cls.prepare_exec_argv(
                    effective_cmd, recheck["uses_shell_syntax"], env,
                    tailscale_app_bin=runner.MACOS_TAILSCALE_APP_BIN,
                    os_adapter=adp, cwd=resolved_cwd,
                )
            except ValueError as exc:
                return None, f"Step #{idx} command parse error: {exc}"
            rc, combined_raw = cls._invoke_jailed_subprocess(
                runner, inner_argv, tmp_dir, env, resolved_cwd, exec_prof,
                sandbox_active, extra_deny, sbpl_read_dirs, timeout_sec,
                sandbox_mode=eff_mode, os_adapter=adp,
            )
        dur_ms = int(round((time.monotonic() - t0) * 1000))
        clean_out, was_trunc = runner.sanitize_and_cap_output(combined_raw.strip())
        return {
            "index": idx, "kind": "CMD", "raw": effective_cmd,
            "returncode": rc, "duration_ms": dur_ms,
            "truncated": was_trunc, "output": clean_out,
        }, None
