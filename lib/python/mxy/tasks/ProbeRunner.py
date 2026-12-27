"""Sandboxed read-only [PROBE] parser, hot-reloading allowlist classifier, and executor."""

import copy
import hashlib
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

_COMMON_LIB_PYTHON = Path(__file__).resolve().parents[5] / "core" / "lib" / "python"
if _COMMON_LIB_PYTHON.is_dir() and str(_COMMON_LIB_PYTHON) not in sys.path:
    sys.path.insert(0, str(_COMMON_LIB_PYTHON))

from mxy.core.workspace.PromptLoader import PromptLoader  # noqa: E402
from mxy.tasks.KvPadBuilder import KvPadBuilder  # noqa: E402
from mxy.tasks.OsPlatformAdapter import OsPlatformAdapter  # noqa: E402
from mxy.tasks.ProjectBundler import ProjectBundler  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402

_DOL = chr(36)
_BT = chr(96)


class ProbeRunner:
    """Parses [PROBE] blocks, hot-reloads config/probe/allowlist.json, and runs in Seatbelt."""

    TIER_AUTO_SAFE = "AUTO_SAFE"
    TIER_APPROVAL_REQUIRED = "APPROVAL_REQUIRED"
    TIER_CATASTROPHIC_RISK = "CATASTROPHIC_RISK"
    TIER_HUMAN = "HUMAN"

    PROFILE_LOCAL_STRICT = "local_strict"
    PROFILE_LOCALHOST_LOOPBACK = "localhost_loopback"
    PROFILE_DAEMON_SOCKET = "daemon_socket"
    PROFILE_NET_RO = "net_ro"
    PROFILE_GCLOUD_RO = "gcloud_ro"

    SEATBELT_ACTIVE_ENV = "WMC_SEATBELT_ACTIVE"

    MAX_STEPS_PER_BLOCK = 16
    DEFAULT_MAX_ROUNDS = 3
    DEFAULT_TIMEOUT_SEC = 15.0
    MAX_COMBINED_OUTPUT_BYTES = 24 * 1024
    HEAD_KEEP_BYTES = 16 * 1024
    TAIL_KEEP_BYTES = 8 * 1024

    DEFAULT_SANDBOX_BIN = Path("/usr/bin/sandbox-exec")
    MACOS_TAILSCALE_APP_BIN = Path("/Applications/Tailscale.app/Contents/MacOS/Tailscale")
    SNIPPET_MACRO_RE = re.compile(r"\{\{SNIPPET:([A-Za-z0-9_.-]+)\}\}")
    DAEMON_STARTUP_PATH: str = os.environ.get("PATH", "")

    DENIED_JAIL_BINARIES = frozenset(
        {
            "crontab",
            "curl",
            "docker",
            "gcloud",
            "halt",
            "kill",
            "killall",
            "launchctl",
            "nc",
            "ncat",
            "open",
            "orb",
            "osascript",
            "pbcopy",
            "pbpaste",
            "pkill",
            "reboot",
            "rsync",
            "scp",
            "sftp",
            "shutdown",
            "ssh",
            "tailscale",
            "wget",
        }
    )

    GCLOUD_MUTATING_VERBS = frozenset(
        {
            "activate-service-account",
            "add-iam-policy-binding",
            "copy",
            "cp",
            "create",
            "delete",
            "deploy",
            "disable",
            "enable",
            "export",
            "import",
            "move",
            "mv",
            "patch",
            "remove",
            "remove-iam-policy-binding",
            "reset",
            "restart",
            "restore",
            "rm",
            "rollback",
            "rsync",
            "scp",
            "set",
            "set-iam-policy",
            "sign-url",
            "ssh",
            "start",
            "stop",
            "undeploy",
            "update",
        }
    )

    DEFAULT_FOLLOWUP_DIRECTIVE: str = PromptLoader().readPromptTemplate("probe_followup")

    DEFAULT_ROUND_CAP_DIRECTIVE: str = PromptLoader().readPromptTemplate("probe_round_cap")

    DEFAULT_ALLOWLIST_SPEC: Dict[str, Any] = {
        "schema_version": 2,
        "sandbox_jailed_local": False,
        "gcloud_ro": {
            "enabled": True,
            "denied_root_groups": [
                "auth",
                "components",
                "docker",
                "emulators",
                "feedback",
                "init",
                "interactive",
                "survey",
            ],
            "denied_flags": [
                "--account",
                "--access-token-file",
                "--configuration",
                "--credential-file-override",
                "--impersonate-service-account",
            ],
        },
        "network_readonly_binaries": ["dig", "host", "nslookup"],
        "daemon_subcommand_binaries": {
            "docker": [
                "images",
                "info",
                "inspect",
                "logs",
                "network",
                "port",
                "ps",
                "stats",
                "top",
                "version",
                "volume",
            ],
            "orb": ["config", "info", "list", "logs", "status", "version"],
            "tailscale": ["ip", "netcheck", "ping", "status", "version"],
        },
        "simple_binaries": [
            "ls",
            "stat",
            "wc",
            "head",
            "tail",
            "shasum",
            "file",
            "du",
            "df",
            "uname",
            "sw_vers",
            "which",
            "ps",
            "lsof",
            "pwd",
            "jq",
            "tree",
        ],
        "flag_guarded_binaries": {
            "grep": {"deny_flags": [], "deny_prefixes": []},
            "rg": {
                "deny_flags": ["--pre", "--pre-glob"],
                "deny_prefixes": ["--pre=", "--pre-glob="],
            },
            "find": {
                "deny_flags": [
                    "-delete",
                    "-exec",
                    "-execdir",
                    "-ok",
                    "-okdir",
                    "-fprint",
                    "-fls",
                ],
                "deny_prefixes": [],
            },
        },
        "subcommand_binaries": {
            "git": {
                "allowed_global_flags": ["--no-pager", "-p", "--paginate"],
                "global_path_flags": ["-C"],
                "allowed_subcommands": [
                    "status",
                    "diff",
                    "log",
                    "show",
                    "rev-parse",
                    "ls-files",
                    "branch",
                ],
                "deny_arg_prefixes": ["--output", "--ext-diff", "--exec"],
                "subcommand_allowed_flags": {
                    "branch": [
                        "--show-current",
                        "-a",
                        "--all",
                        "-r",
                        "--remotes",
                        "-v",
                        "-vv",
                        "--list",
                    ]
                },
            },
            "tailscale": {
                "allowed_global_flags": [],
                "global_path_flags": [],
                "allowed_subcommands": ["status", "version", "ip", "netcheck", "ping"],
                "deny_arg_prefixes": [],
                "subcommand_allowed_flags": {},
            },
        },
        "workspace_scripts": [
            {
                "runners": ["python3", "python"],
                "script": "tasks/bin/run_tests.py",
                "exec_profile": "localhost_loopback",
                "required_flags": [],
                "denied_flags": [],
            },
            {
                "runners": ["python3", "python"],
                "script": "tasks/bin/scan_workspace.py",
                "required_flags": [],
                "denied_flags": ["-o", "--output", "--pack", "-c", "--copy"],
            },
            {
                "runners": ["python3", "python"],
                "script": "core/bin/sync_vendor.py",
                "required_flags": ["--check"],
                "denied_flags": ["--apply", "--prune"],
            },
            {
                "runners": ["node"],
                "script": "chatx/bin/check_chatx.js",
                "required_flags": [],
                "denied_flags": [],
            },
            {
                "runners": ["node"],
                "script": "hcip/bin/audit_and_bundle_sim.js",
                "required_flags": ["--audit"],
                "denied_flags": ["--bundle", "--pack", "--migrate"],
            },
        ],
        "sensitive_path_fragments": [
            "/.ssh",
            "/.aws",
            "/.gnupg",
            "/.netrc",
            "/.config/hcip",
            "/.config/gcloud",
            "/.config/gh",
            "/.gcloud_probe_ro",
            "/library/keychains",
            "/library/cookies",
        ],
    }

    CATASTROPHIC_CMD_RE = re.compile(
        r"(?:^|\s)(?:sudo|su)\b"
        r"|(?:^|[;|&(\n])\s*(?:/usr/bin/|/bin/)?rm\s+(?:-[A-Za-z]*[rf][A-Za-z]*|--recursive|--force)\b"
        r"|\b(?:mkfs|diskutil\s+erase|dd\s+if=|srm)\b"
    )
    TOKEN_REDACT_RE = re.compile(
        r"((?:API_KEY|SECRET|TOKEN|PASSWORD)\s*[=:]\s*['\"]?)([^\s'\"\n]{6,})(['\"]?)",
        re.IGNORECASE,
    )
    OAUTH_BEARER_RE = re.compile(r"\bya29\.[A-Za-z0-9_.-]{16,}\b")

    _CAN_APPLY_SEATBELT_CACHE: Dict[Tuple[int, str], Tuple[bool, str]] = {}
    _NET_SANDBOX_CACHE: Dict[Tuple[int, str], bool] = {}
    _SIGNAL_SANDBOX_CACHE: Dict[Tuple[int, str], bool] = {}

    def __init__(
        self,
        paths: WorkspacePaths,
        sandbox_bin: Optional[Path] = None,
        allow_unsandboxed_fallback: bool = False,
        allowlist_path: Optional[Path] = None,
        startup_path: Optional[str] = None,
        os_adapter: Optional[OsPlatformAdapter] = None,
    ) -> None:
        """Bind workspace paths, allowlist path, startup PATH, Seatbelt binary, and OS adapter."""
        self.paths = paths
        self.sandbox_bin = sandbox_bin if sandbox_bin is not None else self.DEFAULT_SANDBOX_BIN
        self.allow_unsandboxed_fallback = allow_unsandboxed_fallback
        self.os_adapter: OsPlatformAdapter = os_adapter or OsPlatformAdapter()
        self.allowlist_path: Path = (
            Path(allowlist_path).expanduser().resolve()
            if allowlist_path is not None
            else self.paths.probe_allowlist_path
        )
        self.startup_path: str = (
            str(startup_path)
            if startup_path is not None
            else (self.DAEMON_STARTUP_PATH or os.environ.get("PATH", ""))
        )
        self._allowlist_mtime: float = -1.0
        self._allowlist_cache: Dict[str, Any] = copy.deepcopy(self.DEFAULT_ALLOWLIST_SPEC)

    DEFAULT_MAX_ROUNDS = 1

    def gcloud_probe_ro_dir(self) -> Path:
        """Return isolated directory holding metaclaw-probe-ro key and metadata."""
        return self.paths.projects_root / "tasks" / "data" / ".gcloud_probe_ro"

    def has_gcloud_probe_credentials(self) -> bool:
        """Return True if isolated read-only GCP service-account key is provisioned."""
        return (self.gcloud_probe_ro_dir() / "sa_key.json").is_file()

    def load_allowlist(self) -> Dict[str, Any]:
        """Load and hot-reload config/probe/allowlist.json whenever its mtime changes."""
        if not self.allowlist_path.is_file():
            if self._allowlist_mtime != 0.0:
                self._allowlist_cache = copy.deepcopy(self.DEFAULT_ALLOWLIST_SPEC)
                self._allowlist_mtime = 0.0
            return self._allowlist_cache

        try:
            st = self.allowlist_path.stat()
        except OSError:
            return self._allowlist_cache

        if st.st_mtime == self._allowlist_mtime:
            return self._allowlist_cache

        try:
            parsed = json.loads(self.allowlist_path.read_text(encoding="utf-8"))
            if not isinstance(parsed, dict):
                raise ValueError("Top-level allowlist JSON must be an object.")
            merged = copy.deepcopy(self.DEFAULT_ALLOWLIST_SPEC)
            for key in (
                "sandbox_jailed_local",
                "gcloud_ro",
                "network_readonly_binaries",
                "daemon_subcommand_binaries",
                "simple_binaries",
                "flag_guarded_binaries",
                "subcommand_binaries",
                "workspace_scripts",
                "sensitive_path_fragments",
            ):
                if key in parsed:
                    merged[key] = parsed[key]
            self._allowlist_cache = merged
            self._allowlist_mtime = st.st_mtime
        except Exception as exc:
            print(
                f"  [WARN] Invalid JSON in {self.allowlist_path}; retaining prior allowlist ({exc})",
                file=sys.stderr,
            )
        return self._allowlist_cache

    @staticmethod
    def _has_unescaped_trailing_backslash(line: str) -> bool:
        """Return True if line ends with an odd number of trailing backslashes."""
        from mxy.tasks.ProbeBlockLexer import ProbeBlockLexer

        return ProbeBlockLexer.has_unescaped_trailing_backslash(line)

    @classmethod
    def collapse_command_continuations(cls, raw_cmd: str) -> str:
        """Join physical trailing-backslash continuation lines inside a single command string."""
        from mxy.tasks.ProbeBlockLexer import ProbeBlockLexer

        return ProbeBlockLexer.collapse_command_continuations(raw_cmd)

    MAX_STEPS_PER_BLOCK = 24

    @classmethod
    def extract_probe_envelope_lines(cls, raw_block: str) -> List[str]:
        """Isolate lines inside [PROBE]...[/PROBE] and strip block or single-line [READ] specs."""
        from mxy.tasks.ProbeBlockLexer import ProbeBlockLexer

        pairs, err = ProbeBlockLexer.extract_envelope_lines(raw_block)
        if err is not None or pairs is None:
            return []
        return [str(ln) for _, ln in pairs]

    @classmethod
    def join_probe_block_lines(cls, raw_block: str) -> List[str]:
        """Join quote-aware and trailing-backslash continuations on isolated [PROBE] entries."""
        from mxy.tasks.ProbeBlockLexer import ProbeBlockLexer

        return ProbeBlockLexer.join_probe_block_lines(raw_block)

    def resolve_allowlisted_binary_dirs(
        self, tmp_dir: Optional[Path] = None
    ) -> Tuple[List[str], Tuple[str, ...]]:
        """Resolve allowlisted binaries via startup PATH; return (env_dirs, sbpl_read_dirs)."""
        from mxy.tasks.ProbeSeatbeltExecutor import ProbeSeatbeltExecutor

        return ProbeSeatbeltExecutor.resolve_allowlisted_binary_dirs(
            self.load_allowlist(), self.startup_path, tmp_dir=tmp_dir
        )

    def _render_followup_directive(
        self, probe_round: Optional[int], max_rounds: int = DEFAULT_MAX_ROUNDS
    ) -> str:
        """Load and expand config/prompts/probe_{followup,round_cap}.md."""
        is_capped = probe_round is not None and probe_round >= max_rounds
        prompt_stem = "probe_round_cap" if is_capped else "probe_followup"
        default_tmpl = (
            self.DEFAULT_ROUND_CAP_DIRECTIVE if is_capped else self.DEFAULT_FOLLOWUP_DIRECTIVE
        )
        disp_round = probe_round if (probe_round is not None and probe_round >= 1) else 1

        loader = PromptLoader(
            projects_root=self.paths.projects_root,
            prompts_dir=self.paths.prompts_dir,
        )
        return loader.renderPrompt(
            prompt_stem,
            variables={"PROBE_ROUND": disp_round, "MAX_ROUNDS": max_rounds},
            strict=False,
            default_template=default_tmpl,
        )

    @staticmethod
    def has_unquoted_shell_syntax(raw_cmd: str) -> bool:
        """Return True if raw_cmd contains unquoted pipes, redirects, chaining, or subshells."""
        in_single = False
        in_double = False
        escaped = False
        n = len(raw_cmd)

        for idx, ch in enumerate(raw_cmd):
            if escaped:
                escaped = False
                continue
            if ch == "\\" and not in_single:
                escaped = True
                continue
            if ch == "'" and not in_double:
                in_single = not in_single
                continue
            if ch == '"' and not in_single:
                in_double = not in_double
                continue

            if not in_single:
                if ch == _BT:
                    return True
                if ch == _DOL and idx + 1 < n and raw_cmd[idx + 1] == "(":
                    return True

            if not in_single and not in_double:
                if ch in ("|", "&", ";", ">", "<", "\n"):
                    return True

        return False

    @classmethod
    def _split_jailed_pipeline_segments(cls, raw_cmd: str) -> Optional[List[List[str]]]:
        """Split a shell pipeline/chain into argv segments, rejecting subshells & file writes."""
        cleaned = re.sub(r"\b2>&1\b|(?:1|2)?>>?\s*/dev/null\b", " ", raw_cmd)
        in_single = False
        in_double = False
        escaped = False
        n = len(cleaned)
        segments_raw: List[str] = []
        buf: List[str] = []
        idx = 0

        while idx < n:
            ch = cleaned[idx]
            if escaped:
                buf.append(ch)
                escaped = False
                idx += 1
                continue
            if ch == "\\" and not in_single:
                buf.append(ch)
                escaped = True
                idx += 1
                continue
            if ch == "'" and not in_double:
                in_single = not in_single
                buf.append(ch)
                idx += 1
                continue
            if ch == '"' and not in_single:
                in_double = not in_double
                buf.append(ch)
                idx += 1
                continue

            if not in_single:
                if ch == _BT or (ch == _DOL and idx + 1 < n and cleaned[idx + 1] == "("):
                    return None

            if not in_single and not in_double:
                if ch in (">", "<", "\n"):
                    return None
                if ch in ("|", ";"):
                    if idx + 1 < n and cleaned[idx : idx + 2] == "||":
                        idx += 2
                    else:
                        idx += 1
                    seg_str = "".join(buf).strip()
                    if not seg_str:
                        return None
                    segments_raw.append(seg_str)
                    buf = []
                    continue
                if ch == "&":
                    if idx + 1 < n and cleaned[idx : idx + 2] == "&&":
                        seg_str = "".join(buf).strip()
                        if not seg_str:
                            return None
                        segments_raw.append(seg_str)
                        buf = []
                        idx += 2
                        continue
                    return None

            buf.append(ch)
            idx += 1

        tail_seg = "".join(buf).strip()
        if tail_seg:
            segments_raw.append(tail_seg)
        if not segments_raw:
            return None

        parsed_segments: List[List[str]] = []
        for s_raw in segments_raw:
            try:
                seg_argv = shlex.split(s_raw, posix=True)
            except ValueError:
                return None
            if not seg_argv:
                return None
            parsed_segments.append(seg_argv)
        return parsed_segments

    @staticmethod
    def _references_sensitive_path(arg: str, fragments: Tuple[str, ...]) -> bool:
        """Return True if a CLI argument targets credential directories or .env files."""
        expanded = str(Path(arg).expanduser()).replace("\\", "/").lower()
        for frag in fragments:
            if frag in expanded or expanded.endswith(frag):
                return True
        leaf = Path(expanded).name
        if leaf == ".env" or leaf.startswith(".env."):
            return True
        return False

    def _resolve_workspace_subdir(self, cwd_rel: str) -> Tuple[Optional[Path], Optional[str]]:
        """Validate that cwd_rel resolves to an existing directory inside projects_root."""
        clean = cwd_rel.strip().strip("'").strip('"')
        if not clean or clean == ".":
            return self.paths.projects_root, None
        if clean.startswith(("/", "~")) or "\\" in clean:
            return None, f"Probe cwd must be relative to PROJECTS_ROOT: {cwd_rel!r}"

        cand = (self.paths.projects_root / clean).resolve()
        try:
            cand.relative_to(self.paths.projects_root)
        except ValueError:
            return None, f"Probe cwd escapes PROJECTS_ROOT: {cwd_rel!r}"
        if not cand.is_dir():
            return None, f"Probe cwd directory does not exist: {clean}"
        return cand, None

    def _evaluate_gcloud_argv(
        self, argv: List[str], spec: Dict[str, Any]
    ) -> Tuple[bool, str, str]:
        """Validate read-only gcloud command bound to isolated metaclaw-probe-ro SA."""
        g_cfg = spec.get("gcloud_ro") or {}
        if not g_cfg.get("enabled", True):
            return False, "gcloud auto-probe disabled in allowlist.json", self.PROFILE_GCLOUD_RO

        denied_flags = tuple(str(f) for f in (g_cfg.get("denied_flags") or []))
        for tok in argv[1 :]:
            if tok in denied_flags or any(tok.startswith(f"{df}=") for df in denied_flags):
                return (
                    False,
                    f"gcloud identity-override flag '{tok}' is forbidden; probe uses metaclaw-probe-ro",
                    self.PROFILE_GCLOUD_RO,
                )

        non_flags = [t for t in argv[1 :] if not t.startswith("-")]
        while non_flags and non_flags[0] in ("alpha", "beta", "preview"):
            non_flags.pop(0)
        if not non_flags:
            return False, "Missing gcloud subcommand", self.PROFILE_GCLOUD_RO

        denied_roots = {str(g).strip() for g in (g_cfg.get("denied_root_groups") or [])}
        root_grp = non_flags[0].lower()
        if root_grp in denied_roots:
            return (
                False,
                f"gcloud group '{root_grp}' requires user approval",
                self.PROFILE_GCLOUD_RO,
            )

        cmd_words = [
            w.lower()
            for w in non_flags
            if "://" not in w and "/" not in w and "@" not in w and ":" not in w
        ]
        if "secrets" in cmd_words and "access" in cmd_words:
            return (
                False,
                "gcloud secrets payload access requires user approval",
                self.PROFILE_GCLOUD_RO,
            )
        if "storage" in cmd_words and "cat" in cmd_words:
            return (
                False,
                "gcloud storage object content read ('cat') requires user approval",
                self.PROFILE_GCLOUD_RO,
            )
        for verb in cmd_words[1 :]:
            if verb in self.GCLOUD_MUTATING_VERBS:
                return (
                    False,
                    f"gcloud mutating verb '{verb}' requires user approval",
                    self.PROFILE_GCLOUD_RO,
                )

        if not self.has_gcloud_probe_credentials():
            return (
                False,
                "Read-only GCP probe SA not yet provisioned (run python3 tasks/bin/setup_gcloud_probe_ro.py)",
                self.PROFILE_GCLOUD_RO,
            )
        return (
            True,
            "Read-only GCP service account (metaclaw-probe-ro)",
            self.PROFILE_GCLOUD_RO,
        )

    def _is_auto_safe_argv(
        self, argv: List[str], base_cwd: Path
    ) -> Tuple[bool, str, str]:
        """Verify whether a single argv vector satisfies declarative Tier-0 rules."""
        if not argv:
            return False, "Empty command", self.PROFILE_LOCAL_STRICT

        spec = self.load_allowlist()
        sensitive_frags = tuple(
            str(s).lower() for s in (spec.get("sensitive_path_fragments") or [])
        )

        first = argv[0]
        if "=" in first and not first.startswith(("/", ".")):
            return (
                False,
                "Inline environment assignment requires user approval",
                self.PROFILE_LOCAL_STRICT,
            )

        for tok in argv[1 :]:
            if self._references_sensitive_path(tok, sensitive_frags):
                return (
                    False,
                    f"Argument '{tok}' references a protected credential path",
                    self.PROFILE_LOCAL_STRICT,
                )

        prog = Path(first).name

        if prog == "gcloud":
            return self._evaluate_gcloud_argv(argv, spec)

        net_ro_bins = {str(b).strip() for b in (spec.get("network_readonly_binaries") or [])}
        if prog in net_ro_bins:
            return True, f"Read-only DNS/network lookup ({prog})", self.PROFILE_NET_RO

        daemon_bins = spec.get("daemon_subcommand_binaries") or {}
        if isinstance(daemon_bins, dict) and prog in daemon_bins:
            allowed_dsubs = {str(s).strip() for s in (daemon_bins[prog] or [])}
            non_flag_args = [t for t in argv[1 :] if not t.startswith("-")]
            if not non_flag_args:
                return False, f"Missing {prog} subcommand", self.PROFILE_DAEMON_SOCKET
            sub0 = non_flag_args[0]
            if sub0 in ("network", "volume") and len(non_flag_args) >= 2:
                if non_flag_args[1] not in ("ls", "list", "inspect"):
                    return (
                        False,
                        f"{prog} {sub0} '{non_flag_args[1]}' requires user approval",
                        self.PROFILE_DAEMON_SOCKET,
                    )
            if sub0 in allowed_dsubs:
                return (
                    True,
                    f"Read-only daemon query ({prog} {sub0})",
                    self.PROFILE_DAEMON_SOCKET,
                )
            return (
                False,
                f"{prog} subcommand '{sub0}' requires user approval",
                self.PROFILE_DAEMON_SOCKET,
            )

        simple_bins = {str(b) for b in (spec.get("simple_binaries") or [])}
        if prog in simple_bins:
            return True, f"Read-only allowlist ({prog})", self.PROFILE_LOCAL_STRICT

        flag_guarded = spec.get("flag_guarded_binaries") or {}
        if isinstance(flag_guarded, dict) and prog in flag_guarded:
            fg_rule = flag_guarded[prog] or {}
            deny_flags = {str(f) for f in (fg_rule.get("deny_flags") or [])}
            deny_prefixes = tuple(str(p) for p in (fg_rule.get("deny_prefixes") or []))
            for tok in argv[1 :]:
                if tok in deny_flags or (deny_prefixes and tok.startswith(deny_prefixes)):
                    return (
                        False,
                        f"{prog} flag '{tok}' requires user approval",
                        self.PROFILE_LOCAL_STRICT,
                    )
            return True, f"Read-only allowlist ({prog})", self.PROFILE_LOCAL_STRICT

        subcmd_bins = spec.get("subcommand_binaries") or {}
        if isinstance(subcmd_bins, dict) and prog in subcmd_bins:
            sb_rule = subcmd_bins[prog] or {}
            allowed_globals = {str(f) for f in (sb_rule.get("allowed_global_flags") or [])}
            path_flags = {str(f) for f in (sb_rule.get("global_path_flags") or [])}
            allowed_subs = {str(s) for s in (sb_rule.get("allowed_subcommands") or [])}
            deny_prefixes = tuple(str(p) for p in (sb_rule.get("deny_arg_prefixes") or []))
            sub_flag_map = sb_rule.get("subcommand_allowed_flags") or {}

            idx = 1
            while idx < len(argv) and argv[idx].startswith("-"):
                flag = argv[idx]
                if flag in path_flags and idx + 1 < len(argv):
                    sub_cand = (base_cwd / argv[idx + 1]).resolve()
                    try:
                        sub_cand.relative_to(self.paths.projects_root)
                    except ValueError:
                        return (
                            False,
                            f"{prog} {flag} path escapes PROJECTS_ROOT",
                            self.PROFILE_LOCAL_STRICT,
                        )
                    idx += 2
                    continue
                if flag in allowed_globals:
                    idx += 1
                    continue
                return (
                    False,
                    f"{prog} global flag '{flag}' requires user approval",
                    self.PROFILE_LOCAL_STRICT,
                )

            if idx >= len(argv):
                return False, f"Missing {prog} subcommand", self.PROFILE_LOCAL_STRICT
            subcmd = argv[idx]
            tail_args = argv[idx + 1 :]
            if subcmd not in allowed_subs:
                return (
                    False,
                    f"{prog} subcommand '{subcmd}' requires user approval",
                    self.PROFILE_LOCAL_STRICT,
                )
            for ta in tail_args:
                if deny_prefixes and ta.startswith(deny_prefixes):
                    return (
                        False,
                        f"{prog} flag '{ta}' requires user approval",
                        self.PROFILE_LOCAL_STRICT,
                    )
            if isinstance(sub_flag_map, dict) and subcmd in sub_flag_map:
                allowed_sub_flags = {str(f) for f in (sub_flag_map[subcmd] or [])}
                if not tail_args or any(ta not in allowed_sub_flags for ta in tail_args):
                    return (
                        False,
                        f"{prog} {subcmd} arguments require user approval",
                        self.PROFILE_LOCAL_STRICT,
                    )
            prof = (
                self.PROFILE_DAEMON_SOCKET
                if prog == "tailscale"
                else self.PROFILE_LOCAL_STRICT
            )
            return True, f"Read-only allowlist ({prog} {subcmd})", prof

        ws_scripts = spec.get("workspace_scripts") or []
        if isinstance(ws_scripts, list) and len(argv) >= 2 and not argv[1].startswith("-"):
            script_cand = (base_cwd / argv[1]).resolve()
            rest = set(argv[2 :])
            for entry in ws_scripts:
                if not isinstance(entry, dict):
                    continue
                runners = {str(r) for r in (entry.get("runners") or [])}
                rel_script = str(entry.get("script") or "").strip()
                if not rel_script or prog not in runners:
                    continue
                expected_script = (self.paths.projects_root / rel_script).resolve()
                if script_cand != expected_script:
                    continue
                req_flags = [str(f) for f in (entry.get("required_flags") or [])]
                den_flags = [str(f) for f in (entry.get("denied_flags") or [])]
                if any(rf not in rest for rf in req_flags):
                    continue
                eff_script_prof = str(entry.get("exec_profile") or "").strip() or (
                    self.PROFILE_LOCALHOST_LOOPBACK
                    if rel_script == "tasks/bin/run_tests.py"
                    else self.PROFILE_LOCAL_STRICT
                )
                if any(
                    df in rest or any(tok.startswith(f"{df}=") for tok in rest)
                    for df in den_flags
                ):
                    return (
                        False,
                        f"Script '{rel_script}' flag requires user approval",
                        eff_script_prof,
                    )
                return True, f"Read-only allowlist ({rel_script})", eff_script_prof

        # Sandbox-first local execution when enabled and macOS Seatbelt binary is present
        if bool(spec.get("sandbox_jailed_local")) and self.sandbox_bin.is_file():
            if prog not in self.DENIED_JAIL_BINARIES:
                return (
                    True,
                    f"Jailed read-only Seatbelt execution ({prog})",
                    self.PROFILE_LOCAL_STRICT,
                )

        return (
            False,
            f"Non-allowlisted command ('{prog}') — requires user review & approval",
            self.PROFILE_LOCAL_STRICT,
        )

    def _evaluate_jailed_shell_pipeline(
        self, raw_cmd: str, base_cwd: Path, spec: Dict[str, Any]
    ) -> Tuple[bool, str]:
        """Allow multi-stage shell pipelines inside zero-network/zero-write Seatbelt jail."""
        if not bool(spec.get("sandbox_jailed_local")) or not self.sandbox_bin.is_file():
            return False, "Uses shell pipeline/redirection — requires user review & approval"

        segments = self._split_jailed_pipeline_segments(raw_cmd)
        if not segments:
            return False, "Uses subshell or file redirection — requires user review & approval"

        sensitive_frags = tuple(
            str(s).lower() for s in (spec.get("sensitive_path_fragments") or [])
        )
        for seg_argv in segments:
            prog = Path(seg_argv[0]).name
            if "=" in seg_argv[0] and not seg_argv[0].startswith(("/", ".")):
                return False, "Inline environment assignment in pipeline requires approval"
            if prog in self.DENIED_JAIL_BINARIES:
                return False, f"Pipeline stage '{prog}' requires single-command validation"
            for tok in seg_argv[1 :]:
                if self._references_sensitive_path(tok, sensitive_frags):
                    return False, f"Argument '{tok}' references a protected credential path"
            if prog in ("git", "find", "rg"):
                ok_seg, reason_seg, _p = self._is_auto_safe_argv(seg_argv, base_cwd)
                if not ok_seg:
                    return False, reason_seg

        return True, "Jailed read-only Seatbelt pipeline (zero-network, zero-write)"

    def classify_command(
        self, raw_cmd: str, base_cwd: Optional[Path] = None
    ) -> Dict[str, Any]:
        """Classify a single diagnostic command into AUTO_SAFE, APPROVAL_REQUIRED, or CATASTROPHIC_RISK."""
        clean = self.collapse_command_continuations(raw_cmd).strip()
        effective_cwd = base_cwd or self.paths.projects_root

        if not clean:
            return {
                "tier": self.TIER_APPROVAL_REQUIRED,
                "uses_shell_syntax": False,
                "argv": [],
                "exec_profile": self.PROFILE_LOCAL_STRICT,
                "reason": "Empty command",
            }

        if self.CATASTROPHIC_CMD_RE.search(clean):
            return {
                "tier": self.TIER_CATASTROPHIC_RISK,
                "uses_shell_syntax": self.has_unquoted_shell_syntax(clean),
                "argv": [],
                "exec_profile": self.PROFILE_LOCAL_STRICT,
                "reason": "High-danger destructive or privilege-escalation command detected",
            }

        spec = self.load_allowlist()
        uses_shell = self.has_unquoted_shell_syntax(clean)
        if uses_shell:
            pipe_ok, pipe_reason = self._evaluate_jailed_shell_pipeline(
                clean, effective_cwd, spec
            )
            return {
                "tier": self.TIER_AUTO_SAFE if pipe_ok else self.TIER_APPROVAL_REQUIRED,
                "uses_shell_syntax": True,
                "argv": [],
                "exec_profile": self.PROFILE_LOCAL_STRICT,
                "reason": pipe_reason,
            }

        try:
            argv = shlex.split(clean, posix=True)
        except ValueError as exc:
            return {
                "tier": self.TIER_APPROVAL_REQUIRED,
                "uses_shell_syntax": True,
                "argv": [],
                "exec_profile": self.PROFILE_LOCAL_STRICT,
                "reason": f"Unbalanced quotes ({exc}) — requires user edit",
            }

        is_safe, reason, exec_prof = self._is_auto_safe_argv(argv, effective_cwd)
        return {
            "tier": self.TIER_AUTO_SAFE if is_safe else self.TIER_APPROVAL_REQUIRED,
            "uses_shell_syntax": False,
            "argv": argv,
            "exec_profile": exec_prof,
            "reason": reason,
        }

    def _parse_probe_step_line(
        self,
        entry_kind: str,
        entry_text: str,
        resolved_cwd: Path,
        hypotheses: List[str],
        steps: List[Dict[str, Any]],
    ) -> None:
        """Append one lexed HYPOTHESIS, ASK, or CMD entry onto hypotheses or steps."""
        body = entry_text.strip()
        if not body:
            return
        if entry_kind == "HYPOTHESIS":
            hypotheses.append(body)
            return
        if entry_kind == "ASK":
            steps.append(
                {
                    "index": len(steps) + 1,
                    "kind": "ASK",
                    "raw": body,
                    "tier": self.TIER_HUMAN,
                    "uses_shell_syntax": False,
                    "exec_profile": self.PROFILE_LOCAL_STRICT,
                    "reason": "Human/UI observation required",
                }
            )
            return
        if entry_kind == "CMD":
            verdict = self.classify_command(body, base_cwd=resolved_cwd)
            steps.append(
                {
                    "index": len(steps) + 1,
                    "kind": "CMD",
                    "raw": body,
                    "tier": verdict["tier"],
                    "uses_shell_syntax": verdict["uses_shell_syntax"],
                    "exec_profile": verdict["exec_profile"],
                    "reason": verdict["reason"],
                }
            )

    def parse_probe_block(self, raw_block: str) -> Dict[str, Any]:
        """Parse a [PROBE] block fail-closed into hypotheses, validated cwd, and <= 24 steps."""
        from mxy.tasks.ProbeBlockLexer import ProbeBlockLexer

        cwd_rel = "."
        resolved_cwd = self.paths.projects_root
        hypotheses: List[str] = []
        steps: List[Dict[str, Any]] = []

        lexed = ProbeBlockLexer.lex_block(raw_block)
        if not lexed["ok"]:
            return {
                "ok": False,
                "error": lexed["error"] or "Invalid [PROBE] syntax.",
                "cwd_rel": cwd_rel,
                "hypotheses": [],
                "steps": [],
            }

        for entry in lexed["entries"]:
            kind = entry["kind"]
            text = entry["text"]
            if kind == "CWD":
                cwd_rel = text.strip() or "."
                cand_cwd, cwd_err = self._resolve_workspace_subdir(cwd_rel)
                if cwd_err is not None or cand_cwd is None:
                    return {
                        "ok": False,
                        "error": cwd_err or "Invalid cwd",
                        "cwd_rel": cwd_rel,
                        "hypotheses": hypotheses,
                        "steps": [],
                    }
                resolved_cwd = cand_cwd
                continue
            self._parse_probe_step_line(kind, text, resolved_cwd, hypotheses, steps)

        if not steps:
            return {
                "ok": False,
                "error": "No 'cmd:' or 'ask:' steps found inside [PROBE] block.",
                "cwd_rel": cwd_rel,
                "hypotheses": hypotheses,
                "steps": [],
            }
        if len(steps) > self.MAX_STEPS_PER_BLOCK:
            return {
                "ok": False,
                "error": (
                    f"[PROBE] block contains {len(steps)} steps "
                    f"(maximum {self.MAX_STEPS_PER_BLOCK} per turn)."
                ),
                "cwd_rel": cwd_rel,
                "hypotheses": hypotheses,
                "steps": steps,
            }

        tiers = {s["tier"] for s in steps}
        if self.TIER_CATASTROPHIC_RISK in tiers:
            overall = self.TIER_CATASTROPHIC_RISK
        elif self.TIER_HUMAN in tiers or self.TIER_APPROVAL_REQUIRED in tiers:
            overall = self.TIER_APPROVAL_REQUIRED
        else:
            overall = self.TIER_AUTO_SAFE

        return {
            "ok": True,
            "error": None,
            "cwd_rel": (
                self.paths.format_rel(resolved_cwd)
                if resolved_cwd != self.paths.projects_root
                else "."
            ),
            "resolved_cwd": str(resolved_cwd),
            "hypotheses": hypotheses,
            "steps": steps,
            "overall_tier": overall,
            "auto_executable": all(
                s["kind"] == "CMD" and s["tier"] == self.TIER_AUTO_SAFE for s in steps
            ),
        }

    @classmethod
    def can_apply_seatbelt(cls, sandbox_bin: Path = DEFAULT_SANDBOX_BIN) -> bool:
        """Return True if sandbox-exec exists and XNU allows sandbox_apply in this process."""
        from mxy.tasks.ProbeSeatbeltExecutor import ProbeSeatbeltExecutor

        return ProbeSeatbeltExecutor.can_apply_seatbelt(sandbox_bin, cache_owner=cls)

    @classmethod
    def is_inherited_seatbelt_jail(cls, sandbox_bin: Path = DEFAULT_SANDBOX_BIN) -> bool:
        """Return True when sandbox_bin exists and XNU already jailed the parent process."""
        from mxy.tasks.ProbeSeatbeltExecutor import ProbeSeatbeltExecutor

        return ProbeSeatbeltExecutor.is_inherited_seatbelt_jail(sandbox_bin, cache_owner=cls)

    @classmethod
    def _supports_seatbelt_net_clause(cls, sandbox_bin: Path) -> bool:
        """Probe once per (pid, sandbox_bin) whether sandbox-exec accepts remote ip filters."""
        from mxy.tasks.ProbeSeatbeltExecutor import ProbeSeatbeltExecutor

        return ProbeSeatbeltExecutor.supports_seatbelt_net_clause(sandbox_bin, cache_owner=cls)

    @classmethod
    def _supports_seatbelt_signal_clause(cls, sandbox_bin: Path) -> bool:
        """Probe once per (pid, sandbox_bin) whether '(deny signal (target others))' works."""
        from mxy.tasks.ProbeSeatbeltExecutor import ProbeSeatbeltExecutor

        return ProbeSeatbeltExecutor.supports_seatbelt_signal_clause(sandbox_bin, cache_owner=cls)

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
    ) -> str:
        """Build macOS Seatbelt SBPL profile scoped to the step's capability profile."""
        from mxy.tasks.ProbeSeatbeltExecutor import ProbeSeatbeltExecutor

        return ProbeSeatbeltExecutor.build_seatbelt_profile(
            allowed_tmp_dir=allowed_tmp_dir,
            home_dir=home_dir,
            include_net_deny=include_net_deny,
            allow_localhost_net=allow_localhost_net,
            allow_docker_socket=allow_docker_socket,
            extra_deny_read_paths=extra_deny_read_paths,
            include_signal_deny=include_signal_deny,
            extra_allow_read_paths=extra_allow_read_paths,
            sensitive_fragments=cls.DEFAULT_ALLOWLIST_SPEC.get("sensitive_path_fragments"),
        )

    @classmethod
    def _build_sanitized_env(
        cls,
        tmp_dir: Path,
        seatbelt_active: bool = False,
        extra_path_dirs: Optional[Sequence[str]] = None,
        startup_path: Optional[str] = None,
    ) -> Dict[str, str]:
        """Construct minimal secret-free environment dictionary for probe child processes."""
        from mxy.tasks.ProbeSeatbeltExecutor import ProbeSeatbeltExecutor

        eff_startup = (
            startup_path
            if startup_path is not None
            else (cls.DAEMON_STARTUP_PATH or os.environ.get("PATH", ""))
        )
        return ProbeSeatbeltExecutor.build_sanitized_env(
            tmp_dir=tmp_dir,
            default_spec=cls.DEFAULT_ALLOWLIST_SPEC,
            seatbelt_active=seatbelt_active,
            extra_path_dirs=extra_path_dirs,
            startup_path=eff_startup,
        )

    @classmethod
    def sanitize_and_cap_output(cls, raw_output: str) -> Tuple[str, bool]:
        """Redact exposed secrets/tokens and cap combined command output to 24 KB."""
        from mxy.tasks.ProbeSeatbeltExecutor import ProbeSeatbeltExecutor

        return ProbeSeatbeltExecutor.sanitize_and_cap_output(raw_output)

    def format_probe_reply(
        self,
        cwd_rel: str,
        sandbox_mode: str,
        results: List[Dict[str, Any]],
        gear_tag: str = "[HIGH]",
        probe_round: Optional[int] = None,
        max_rounds: int = DEFAULT_MAX_ROUNDS,
    ) -> str:
        """Render structured Markdown reply + Track B directive ready for composer staging."""
        fence = _BT * 4
        round_meta = (
            f", round: `{probe_round}/{max_rounds}`"
            if (probe_round is not None and probe_round >= 1)
            else ""
        )
        lines = [
            gear_tag,
            f"### `[PROBE]` Execution Results (`cwd: {cwd_rel}`, mode: `{sandbox_mode}`{round_meta})",
            "",
        ]
        for item in results:
            idx = item["index"]
            kind = item["kind"]
            raw = item["raw"]
            if kind == "ASK":
                lines.append(f"#### {idx}. `ask: {raw}` (User Observation)")
                ans = str(item.get("output") or "(No observation entered)").strip()
                lines.append(ans)
                lines.append("")
            else:
                rc = item.get("returncode")
                dur = item.get("duration_ms", 0)
                status = f"exit {rc}" if rc is not None else "skipped"
                lines.append(f"#### {idx}. `cmd: {raw}` ({status}, {dur} ms)")
                out_body = str(item.get("output") or "(empty stdout/stderr)").rstrip()
                lines.append(f"{fence}text")
                lines.append(out_body)
                lines.append(fence)
                lines.append("")

        lines.append("---")
        lines.append(self._render_followup_directive(probe_round, max_rounds))
        lines.append("")

        return "\n".join(lines).rstrip() + "\n"

    def _pack_probe_response(
        self,
        res: Dict[str, Any],
        gear_tag: str,
        probe_round: Optional[int],
        max_rounds: int,
        threshold_bytes: int = 12 * 1024,
        pack_filename: str = "probe_output_pack.txt",
        file_pad_id: Optional[Any] = None,
    ) -> None:
        """Promote >= threshold_bytes probe replies into probe_output_pack.txt with WMC-FILE-PAD."""
        full_reply = str(res.get("formatted_reply") or "")
        raw_bytes = len(full_reply.encode("utf-8"))
        if raw_bytes < threshold_bytes:
            res.update({"packed": False, "pack_rel_path": None, "file_pad": None, "file_specs": []})
            return

        raw_packs = self.paths.packs_dir
        pack_dir: Path = raw_packs() if callable(raw_packs) else raw_packs
        pack_dir.mkdir(parents=True, exist_ok=True)
        pack_path = pack_dir / pack_filename
        pack_rel = self.paths.format_rel(pack_path)
        results = list(res.get("results") or [])
        manifest_rows, bullets = [], []
        for it in results:
            lbl = f"{it.get('kind', 'CMD').lower()}: {it.get('raw', '')}"
            out_s = str(it.get("output") or "")
            b_len, l_cnt = len(out_s.encode("utf-8")), out_s.count("\n")
            st = "obs" if it.get("kind") == "ASK" else f"exit {it.get('returncode')}, {it.get('duration_ms', 0)} ms"
            bullets.append(f"- #{it.get('index')}: {lbl} ({st}, {b_len:,} B)")
            manifest_rows.append(f"  - #{it.get('index'):<3} {lbl[:50]:<50} | {l_cnt:>5} lines | {b_len:>8,} B")

        hdr = (
            f"# METACLAW PROBE OUTPUT PACK\n# Steps     : {len(results)} executed ({raw_bytes:,} reply bytes)\n"
            "# Manifest  :\n" + ("\n".join(manifest_rows) + "\n\n" if manifest_rows else "\n")
        )
        m_fp = re.fullmatch(r"F([1-9]\d*)", str(file_pad_id or "").strip().upper())
        fpad_num = int(m_fp.group(1)) if m_fp else 1
        padded, file_pad = KvPadBuilder.append_eof_pad_to_text(hdr + full_reply, file_id=fpad_num, file_name=pack_filename)
        tmp_p = pack_dir / f".{pack_filename}.{os.getpid()}.tmp"
        tmp_p.write_text(padded, encoding="utf-8")
        tmp_p.replace(pack_path)
        p_bytes = len(padded.encode("utf-8"))
        sha12 = hashlib.sha256(padded.replace("\r\n", "\n").encode("utf-8")).hexdigest()[:12]
        try:
            from mxy.tasks.WorkspaceSessionBroker import WorkspaceSessionBroker
            WorkspaceSessionBroker(self.paths.with_scope(None)).cache_served_files(
                [pack_rel], content_by_rel={pack_rel: padded}, source_route="/probe"
            )
        except Exception:
            pass
        spec = {
            "name": pack_filename, "rel_path": pack_rel, "content": padded,
            "mime_type": "text/plain", "bytes": p_bytes, "lines": padded.count("\n"),
            "sha256_12": sha12, "packed": True, "file_pad": file_pad,
        }
        r_lbl = f", round: {probe_round}/{max_rounds}" if (probe_round and probe_round >= 1) else ""
        summary_lines = [
            gear_tag,
            f"### [PROBE] Execution Results (cwd: {res.get('cwd_rel', '.')}, mode: {res.get('sandbox_mode', 'sandbox')}{r_lbl} — packed into {pack_filename}, {raw_bytes:,} bytes)",
            f"- Attached pack: {pack_filename} ({p_bytes:,} bytes with WMC-FILE-PAD {file_pad.get('file_id', f'F{fpad_num}')})",
            *bullets, "", "---", self._render_followup_directive(probe_round, max_rounds),
        ]
        res.update({
            "packed": True, "pack_rel_path": pack_rel, "file_pad": file_pad,
            "file_specs": [spec], "inline_formatted_reply": full_reply,
            "formatted_reply": "\n".join(summary_lines).strip() + "\n",
        })

    def _format_fast_allowlist_error(self, rejected_steps: List[Dict[str, Any]]) -> str:
        """Build an explicit <5ms allowlist error naming rejected binaries and allowed tools."""
        from mxy.tasks.ProbeSeatbeltExecutor import ProbeSeatbeltExecutor

        spec = self.load_allowlist()
        allowed_bins = sorted(set(ProbeSeatbeltExecutor.collect_allowlisted_binary_names(spec)))
        details = "; ".join(
            f"step #{s['index']} ({s['reason']})" for s in rejected_steps[:4]
        )
        return (
            f"Allowlist fast-fail: {details}. Allowed [PROBE] binaries: "
            f"{', '.join(allowed_bins)}. Use [READ] for workspace file slices or [EXEC] "
            "for operator-approved host commands."
        )

    def _execute_step(
        self, step: Dict[str, Any], parsed: Dict[str, Any], resolved_cwd: Path,
        approved_map: Dict[int, str], human_map: Dict[int, str], allow_catastrophic: bool,
        sandbox_active: bool, inherited_seatbelt: bool, sandbox_label: str,
        extra_deny: Tuple[str, ...], timeout_sec: float,
    ) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
        """Execute one ASK or CMD probe step and return (step_result, error_payload)."""
        from mxy.tasks.ProbeSeatbeltExecutor import ProbeSeatbeltExecutor

        idx = step["index"]
        if step["kind"] == "ASK":
            return {
                "index": idx, "kind": "ASK", "raw": step["raw"], "returncode": 0,
                "duration_ms": 0, "truncated": False, "output": str(human_map.get(idx, "")).strip(),
            }, None
        raw_eff = str(approved_map[idx]).strip() if idx in approved_map else step["raw"]
        effective_cmd = self.collapse_command_continuations(raw_eff).strip()
        if not effective_cmd:
            return {
                "index": idx, "kind": "CMD", "raw": step["raw"], "returncode": None,
                "duration_ms": 0, "truncated": False, "output": "(Skipped by user)",
            }, None
        recheck = self.classify_command(effective_cmd, base_cwd=resolved_cwd)
        if recheck["tier"] == self.TIER_CATASTROPHIC_RISK and not allow_catastrophic:
            return None, {
                "ok": False, "requires_interaction": True, "overall_tier": self.TIER_CATASTROPHIC_RISK,
                "error": f"Step #{idx} triggered catastrophic-risk guard ({recheck['reason']}). Edit the command or explicitly override.",
                "parsed": parsed,
            }
        step_res, parse_err = ProbeSeatbeltExecutor.execute_cmd_step(
            self, idx, effective_cmd, recheck, resolved_cwd,
            sandbox_active, inherited_seatbelt, extra_deny, timeout_sec, sandbox_mode=sandbox_label,
        )
        if parse_err is not None or step_res is None:
            return None, {
                "ok": False, "requires_interaction": True, "overall_tier": self.TIER_APPROVAL_REQUIRED,
                "error": parse_err or "Command parse error.", "parsed": parsed,
            }
        return step_res, None

    def execute_probe(
        self, raw_block: str, allow_non_allowlist: bool = False, allow_catastrophic: bool = False,
        approved_commands: Optional[Dict[int, str]] = None, human_responses: Optional[Dict[int, str]] = None,
        use_sandbox: bool = True, timeout_sec: float = DEFAULT_TIMEOUT_SEC, gear_tag: str = "[HIGH]",
        probe_round: Optional[int] = None, max_rounds: int = DEFAULT_MAX_ROUNDS,
    ) -> Dict[str, Any]:
        """Validate and execute a [PROBE] block, fast-failing non-allowlisted binaries in <5ms."""
        t0 = time.perf_counter()
        parsed = self.parse_probe_block(raw_block)
        if not parsed["ok"]:
            return {"ok": False, "requires_interaction": False, "error": parsed["error"], "parsed": parsed}

        steps: List[Dict[str, Any]] = parsed["steps"]
        resolved_cwd = Path(parsed["resolved_cwd"])
        approved_map, human_map = approved_commands or {}, human_responses or {}
        has_ask = any(s["kind"] == "ASK" for s in steps)
        missing_ask = any(s["kind"] == "ASK" and not str(human_map.get(s["index"], "")).strip() for s in steps)

        if not allow_non_allowlist:
            rejected = [s for s in steps if s["kind"] == "CMD" and s["tier"] != self.TIER_AUTO_SAFE]
            for idx_k, raw_ov in approved_map.items():
                eff_ov = self.collapse_command_continuations(str(raw_ov)).strip()
                if eff_ov:
                    ov_v = self.classify_command(eff_ov, base_cwd=resolved_cwd)
                    if ov_v["tier"] != self.TIER_AUTO_SAFE:
                        rejected.append({"index": idx_k, "kind": "CMD", "raw": eff_ov, **ov_v})
            if rejected:
                return {
                    "ok": False, "requires_interaction": True, "allowlist_rejected": True,
                    "fast_fail_ms": round((time.perf_counter() - t0) * 1000.0, 3),
                    "overall_tier": parsed["overall_tier"],
                    "error": self._format_fast_allowlist_error(rejected), "parsed": parsed,
                }
        if has_ask and (not allow_non_allowlist or (missing_ask and not approved_map)):
            return {
                "ok": False, "requires_interaction": True, "overall_tier": parsed["overall_tier"],
                "error": "Awaiting user observation input for 'ask:' step(s).", "parsed": parsed,
            }

        sb_active, sb_inh, sb_mode = self.os_adapter.resolve_sandbox_backend(
            use_sandbox=use_sandbox, allow_unsandboxed_fallback=self.allow_unsandboxed_fallback,
            seatbelt_can_apply_fn=lambda: self.can_apply_seatbelt(self.sandbox_bin),
            seatbelt_inherited_fn=lambda: self.is_inherited_seatbelt_jail(self.sandbox_bin),
        )
        if sb_mode == OsPlatformAdapter.MODE_UNAVAILABLE:
            return {
                "ok": False, "requires_interaction": False,
                "error": f"Read-only sandbox binary unavailable at {self.sandbox_bin}.", "parsed": parsed,
            }
        sb_label = "unsandboxed-user-approved" if sb_mode == OsPlatformAdapter.MODE_UNSANDBOXED else sb_mode
        results, extra_deny = [], (str(self.gcloud_probe_ro_dir().resolve()),)
        for step in steps:
            s_res, s_err = self._execute_step(
                step, parsed, resolved_cwd, approved_map, human_map, allow_catastrophic,
                sb_active, sb_inh, sb_label, extra_deny, timeout_sec,
            )
            if s_err is not None or s_res is None:
                return s_err or {"ok": False, "requires_interaction": True, "error": "Step failed.", "parsed": parsed}
            results.append(s_res)

        formatted = self.format_probe_reply(
            parsed["cwd_rel"], sb_label, results, gear_tag=gear_tag, probe_round=probe_round, max_rounds=max_rounds,
        )
        return {
            "ok": True, "requires_interaction": False, "overall_tier": parsed["overall_tier"],
            "sandbox_mode": sb_label, "cwd_rel": parsed["cwd_rel"],
            "results": results, "formatted_reply": formatted, "parsed": parsed,
        }
