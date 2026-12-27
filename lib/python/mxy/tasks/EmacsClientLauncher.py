"""Contained non-blocking cross-OS editor jump launcher for POST /open-in-emacs."""

import os
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

_TODO_LIB = Path(__file__).resolve().parents[2]
_COMMON_LIB = Path(__file__).resolve().parents[5] / "core" / "lib" / "python"
for _p in (_TODO_LIB, _COMMON_LIB):
    if _p.is_dir() and str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from mxy.core.workspace.BaseWorkspacePaths import BaseWorkspacePaths  # noqa: E402
from mxy.tasks.OsPlatformAdapter import OsPlatformAdapter  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class EmacsClientLauncher:
    """Validates workspace-contained file jumps and spawns non-blocking editor."""

    DISALLOWED_BODY_KEYS = frozenset({"eval", "elisp", "expr", "command", "args", "argv"})
    COLON_LINE_SUFFIX_RE = re.compile(r"^(.+):(\d+)$")

    def __init__(
        self,
        paths: WorkspacePaths,
        popen_fn: Optional[Callable[..., Any]] = None,
        which_fn: Optional[Callable[[str], Optional[str]]] = None,
        os_adapter: Optional[OsPlatformAdapter] = None,
    ) -> None:
        """Bind WorkspacePaths and optional subprocess, lookup, and OS adapter seams."""
        self.paths = paths
        self.popen_fn = popen_fn
        self.which_fn = which_fn or shutil.which
        self.os_adapter = os_adapter or OsPlatformAdapter(
            which_fn=self.which_fn, popen_fn=self.popen_fn
        )

    @staticmethod
    def build_command(
        abs_path: Path, line: int = 1, emacsclient_bin: str = "emacsclient"
    ) -> List[str]:
        """Build the strict 4-element zero-eval emacsclient -n +line abs_path argv list."""
        safe_line = max(1, int(line or 1))
        resolved_str = str(abs_path)
        is_win_abs = (
            len(resolved_str) >= 3
            and resolved_str[0].isalpha()
            and resolved_str[1] == ":"
            and resolved_str[2] in ("/", "\\")
        ) or resolved_str.startswith("\\\\")
        if not (abs_path.is_absolute() or is_win_abs):
            raise ValueError("Target path passed to emacsclient must be an absolute path.")
        return [str(emacsclient_bin or "emacsclient"), "-n", f"+{safe_line}", resolved_str]

    def _check_contained_no_external_symlink(self, rel_candidate: str) -> Optional[Path]:
        root_real = self.paths.projects_root.resolve()
        clean = re.sub(r"^(?:\./)+", "", rel_candidate.strip())
        if (
            not clean
            or clean.startswith(("/", "~", "-"))
            or "\\" in clean
            or "\x00" in clean
            or "\n" in clean
            or "\r" in clean
        ):
            return None
        parts = Path(clean).parts
        if not parts or any(p in ("", ".", "..") or p.startswith("-") for p in parts):
            return None

        cur = root_real
        for part in parts:
            cur = cur / part
            if cur.is_symlink():
                try:
                    sym_real = cur.resolve()
                except OSError:
                    return None
                if not sym_real.is_relative_to(root_real):
                    return None

        contained = BaseWorkspacePaths.resolve_contained_path(root_real, clean)
        if contained is None:
            return None
        try:
            real_target = contained.resolve()
        except OSError:
            return None
        if not real_target.is_relative_to(root_real):
            return None
        return real_target

    def _find_latest_quarantine_errors(
        self, scope_id: Optional[str] = None
    ) -> Tuple[Optional[Path], Optional[str]]:
        if scope_id:
            scoped_p = self.paths.with_scope(scope_id).quarantine_errors_path
            if scoped_p.is_file() and not scoped_p.is_symlink():
                scoped_rel = self.paths.format_rel(scoped_p)
                checked = self._check_contained_no_external_symlink(scoped_rel)
                if checked is not None and checked.is_file():
                    return checked, None

        q_root = self.paths.todo_engine_data_dir / ".quarantine"
        candidates: List[Path] = []
        if q_root.is_dir() and not q_root.is_symlink():
            root_err = q_root / "ERRORS.txt"
            if root_err.is_file() and not root_err.is_symlink():
                candidates.append(root_err)
            for child in q_root.iterdir():
                if not child.is_dir() or child.is_symlink():
                    continue
                sh_err = child / "ERRORS.txt"
                if sh_err.is_file() and not sh_err.is_symlink():
                    candidates.append(sh_err)

        safe_hits: List[Path] = []
        for cand in candidates:
            checked = self._check_contained_no_external_symlink(self.paths.format_rel(cand))
            if checked is not None and checked.is_file():
                safe_hits.append(checked)
        if not safe_hits:
            return None, "No active quarantine ERRORS.txt found under tasks/data/.quarantine."
        safe_hits.sort(key=lambda p: (p.stat().st_mtime_ns, str(p)), reverse=True)
        return safe_hits[0], None

    def resolve_target_path(
        self,
        rel_path: Optional[str] = None,
        scope_id: Optional[str] = None,
    ) -> Tuple[Optional[Path], Optional[int], Optional[str], int]:
        """Validate rel_path (or newest quarantine ERRORS.txt) strictly inside PROJECTS_ROOT."""
        raw = str(rel_path if rel_path is not None else "").strip()
        if not raw:
            q_target, q_err = self._find_latest_quarantine_errors(scope_id=scope_id)
            if q_err is not None or q_target is None:
                return None, None, q_err or "Quarantine ERRORS.txt not found.", 404
            return q_target, None, None, 200

        if raw.startswith("-") or "--eval" in raw:
            return (
                None,
                None,
                f"Unsafe target path {raw!r}: CLI option flags and eval arguments are forbidden.",
                400,
            )

        inferred_line: Optional[int] = None
        direct = self._check_contained_no_external_symlink(raw)
        if (direct is None or not direct.exists()) and ":" in raw:
            m_sfx = self.COLON_LINE_SUFFIX_RE.match(raw)
            if m_sfx is not None:
                alt = self._check_contained_no_external_symlink(m_sfx.group(1))
                if alt is not None:
                    direct = alt
                    inferred_line = max(1, int(m_sfx.group(2)))

        if direct is None:
            return (
                None,
                None,
                f"Unsafe target path {raw!r}: must stay strictly inside PROJECTS_ROOT.",
                400,
            )
        if not direct.is_file():
            return (
                None,
                None,
                f"Target file does not exist inside PROJECTS_ROOT: {self.paths.format_rel(direct)}",
                404,
            )
        return direct, inferred_line, None, 200

    @staticmethod
    def _parse_positive_line(raw_line: Any) -> Tuple[Optional[int], Optional[str]]:
        if raw_line is None or raw_line == "":
            return 1, None
        if isinstance(raw_line, bool):
            return None, "'line' must be a positive integer, not a boolean."
        if isinstance(raw_line, int):
            return (raw_line, None) if raw_line >= 1 else (None, "'line' must be >= 1.")
        s_val = str(raw_line).strip()
        if s_val.isdigit() and int(s_val) >= 1:
            return int(s_val), None
        return None, f"Invalid 'line' value {raw_line!r}; expected positive integer >= 1."

    def open_target(
        self,
        rel_path: Optional[str] = None,
        line: Any = 1,
        scope_id: Optional[str] = None,
    ) -> Tuple[int, Dict[str, Any]]:
        """Validate target containment and invoke non-blocking cross-OS editor."""
        parsed_line, l_err = self._parse_positive_line(line)
        if l_err is not None or parsed_line is None:
            return 400, {"ok": False, "error": l_err or "Invalid line number."}

        target_p, inferred_ln, p_err, status_code = self.resolve_target_path(
            rel_path=rel_path, scope_id=scope_id
        )
        if p_err is not None or target_p is None:
            return status_code, {"ok": False, "error": p_err or "Invalid target path."}

        eff_line = inferred_ln if (inferred_ln is not None and parsed_line == 1) else parsed_line
        argv, ed_err = self.os_adapter.build_editor_argv(target_p, line=eff_line)
        if argv is None:
            if self.popen_fn is None:
                return 503, {"ok": False, "error": ed_err or "emacsclient binary not found on PATH."}
            argv = self.build_command(target_p, line=eff_line, emacsclient_bin="emacsclient")

        norm_rel = self.paths.format_rel(target_p)
        if self.popen_fn is None and (
            "unittest" in sys.modules or os.environ.get("WMC_DISABLE_EMACSCLIENT")
        ):
            return 200, {
                "ok": True,
                "rel_path": norm_rel,
                "abs_path": str(target_p),
                "line": eff_line,
                "argv": argv,
                "dry_run": True,
            }

        launcher_fn = self.popen_fn or subprocess.Popen
        group_kwargs = self.os_adapter.popen_group_kwargs()
        try:
            proc = launcher_fn(
                argv,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                **group_kwargs,
            )
            if self.popen_fn is None and hasattr(proc, "wait"):
                threading.Thread(target=proc.wait, daemon=True).start()
        except OSError as exc:
            return 500, {"ok": False, "error": f"Failed to launch editor: {exc}"}

        return 200, {
            "ok": True,
            "rel_path": norm_rel,
            "abs_path": str(target_p),
            "line": eff_line,
            "argv": argv,
            "pid": getattr(proc, "pid", None),
        }

    @classmethod
    def execute_request(
        cls,
        paths: WorkspacePaths,
        body: Mapping[str, Any],
        popen_fn: Optional[Callable[..., Any]] = None,
        which_fn: Optional[Callable[[str], Optional[str]]] = None,
        os_adapter: Optional[OsPlatformAdapter] = None,
    ) -> Tuple[int, Dict[str, Any]]:
        """Validate and dispatch a POST /open-in-emacs JSON request payload."""
        if not isinstance(body, Mapping):
            return 400, {"ok": False, "error": "Request body must be a JSON object."}
        forbidden = sorted(k for k in body.keys() if str(k).strip().lower() in cls.DISALLOWED_BODY_KEYS)
        if forbidden:
            return (
                400,
                {
                    "ok": False,
                    "error": f"Disallowed key(s) {', '.join(forbidden)} on /open-in-emacs; eval execution is forbidden.",
                },
            )

        raw_rel = body.get("rel_path") if "rel_path" in body else body.get("path")
        if raw_rel is not None and not isinstance(raw_rel, str):
            return 400, {"ok": False, "error": "'rel_path' must be a workspace-relative string."}

        eff_scope = WorkspacePaths.resolve_test_scope_id(
            body.get("chat_scope") or body.get("origin_chat_scope") or body.get("scope_id"),
            body.get("session_id") or body.get("origin_session_id"),
            body.get("tab_id") if body.get("tab_id") is not None else body.get("origin_tab_id"),
        )
        launcher = cls(paths, popen_fn=popen_fn, which_fn=which_fn, os_adapter=os_adapter)
        return launcher.open_target(
            rel_path=raw_rel,
            line=body.get("line", 1),
            scope_id=eff_scope,
        )
