"""Token-concise workspace directory scanner with AST/ES6 symbol and test-parity hints."""

import hashlib
import ast
import datetime
import json
import os
import re
import sys
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

_COMMON_LIB = Path(__file__).resolve().parents[5] / "core" / "lib" / "python"
if _COMMON_LIB.is_dir() and str(_COMMON_LIB) not in sys.path:
    sys.path.insert(0, str(_COMMON_LIB))

from .AttachmentMime import AttachmentMime  # noqa: E402
from .PackCodec import PackCodec  # noqa: E402
from .ProjectBundler import ProjectBundler  # noqa: E402


class WorkspaceTreeScanner:
    """Renders compact, high-signal project file inventories for LLM refactoring turns."""

    ALWAYS_SKIP_DIRS: Set[str] = {
        ".git", "__pycache__", "node_modules", ".venv", "venv",
        ".mypy_cache", ".pytest_cache", ".ruff_cache", ".idea",
        ".vscode", ".packs", ".partial_files",
    }

    COLLAPSED_CACHE_DIRS: Set[str] = {
        "_legacy_archive", "archive", "_uid_attachments", "account",
        "intermediary", "stream_cas", "bundles", "meetings", "out_rfqs",
        "vendor_threads", "ui_snapshots", "issues", "sprints",
    }

    _DATA_RUNTIME_COLLAPSE_DIRS: Set[str] = {
        "analysis", "hcip_chats", "gemini", "memory", "episodes",
        "raw", "state", "logs", "exports", "charts", "portal_bundle",
        "handoffs", "cloud_build", "cloud_run_stage", "bundle_stage",
        "role_bundles", "stream",
    }

    TEXT_EXTENSIONS: Set[str] = AttachmentMime.TEXT_EXTENSIONS

    TEXT_FILENAMES: Set[str] = AttachmentMime.TEXT_FILENAMES

    TRACKED_DOTFILES: Set[str] = {
        ".Makefile.inherit",
        ".gitignore",
    }

    SELF_EXCLUDED_INVENTORY_FILENAMES_LOWER: Set[str] = {
        "inventory.md",
        "workspace_inventory.md",
    }

    TRANSIENT_SKIP_FILENAMES_LOWER: Set[str] = {
        "last_test_run.json",
        "rfq_dispatch_state.json",
        "pending_sprint_launch.json",
        "last_sprint_actions.md",
        "active_sprint.json",
        ".sync_todos_state.json",
    }

    MAX_TEXT_INSPECT_BYTES: int = 2 * 1024 * 1024
    MAX_JSON_INSPECT_BYTES: int = 512 * 1024
    DATA_SUBDIR_MAX_DIRECT_FILES: int = 25
    DEFAULT_PACK_SEP_LEN: int = 88

    _HEX2_SHARD_DIR_RE = re.compile(r"^[0-9a-f]{2}$", re.IGNORECASE)
    _VER_FILE_RE = re.compile(
        r"^(?P<stem>.+)_v(?P<ver>\d+)(?P<suffix>(?:_[a-zA-Z0-9_]+)?\.[a-zA-Z0-9]+)$"
    )
    _JS_CLASS_RE = re.compile(r"^\s*(?:export\s+)?class\s+([A-Za-z_]\w*)", re.MULTILINE)
    _JS_FUNC_RE = re.compile(r"^\s*export\s+(?:async\s+)?function\s+([A-Za-z_]\w*)", re.MULTILINE)
    _JS_IIFE_NS_RE = re.compile(r"\b(HCIP\.[A-Za-z_]\w*)\s*=")
    _FIRST_BUNDLE_DIVIDER_RE = re.compile(
        r"^(?P<sep>={88,})\nFILE:[ ]+(?P<rel>[^\n(]+?)(?:[ ]+\([^\n]*\))?\n(?P=sep)\n", re.MULTILINE
    )

    def __init__(
        self,
        expand_caches: bool = False,
        include_backups: bool = False,
    ) -> None:
        """Configure cache-directory collapsing and backup/dotfile filtering."""
        self.expand_caches: bool = expand_caches
        self.include_backups: bool = include_backups

    @staticmethod
    def format_compact_bytes(num_bytes: int) -> str:
        """Format byte count concisely as 512B, 14.6K, or 2.3M."""
        if num_bytes < 1024:
            return f"{num_bytes}B"
        if num_bytes < 1024 * 1024:
            return f"{num_bytes / 1024.0:.1f}K"
        return f"{num_bytes / (1024.0 * 1024.0):.2f}M"

    @staticmethod
    def format_compact_mtime(mtime: float, ref_year: Optional[int] = None) -> str:
        """Format mtime as MM-DD for current-year files or YYYY-MM for older files."""
        dt = datetime.datetime.fromtimestamp(mtime)
        cur_year = ref_year or datetime.date.today().year
        if dt.year == cur_year:
            return dt.strftime("%m-%d")
        return dt.strftime("%Y-%m")

    @classmethod
    def is_always_skipped_dir_name(cls, dir_name: str) -> bool:
        """Return True if dir_name is VCS/build/transient state never included in inventories."""
        if dir_name in cls.ALWAYS_SKIP_DIRS:
            return True
        if dir_name.lower().startswith(".quarantine"):
            return True
        return False

    def should_skip_file(self, path: Path) -> bool:
        """Return True if path is OS/editor/transient/inventory/backup/bundle noise."""
        name = path.name
        lower = name.lower()
        if name == ".DS_Store" or lower.endswith((".pyc", ".pyo", ".swp")):
            return True
        if lower in self.SELF_EXCLUDED_INVENTORY_FILENAMES_LOWER:
            return True
        if (
            lower in self.TRANSIENT_SKIP_FILENAMES_LOWER
            or lower.startswith("last_test_output.")
            or lower.startswith(".quarantine")
            or lower.endswith(".quarantined")
        ):
            return True
        if not self.include_backups:
            if name.startswith(".") and name not in self.TRACKED_DOTFILES:
                return True
            if lower.endswith(
                (
                    ".bak",
                    ".tmp",
                    ".done",
                    ".prev.json",
                    ProjectBundler.BUNDLE_SUFFIX,
                    ProjectBundler.BUNDLE_ALL_SUFFIX,
                    ProjectBundler.DATA_BUNDLE_SUFFIX,
                    ProjectBundler.PACK_SUFFIX,
                )
            ):
                return True
        return False

    @staticmethod
    def _escapes_root(candidate: Path, resolved_root: Path) -> bool:
        """Return True when candidate resolves outside resolved_root."""
        try:
            return not candidate.resolve().is_relative_to(resolved_root)
        except (OSError, RuntimeError):
            return True

    def should_auto_collapse_data_subdir(
        self, dir_path: Path, resolved_root: Path
    ) -> bool:
        """Return True if dir_path is inside <proj>/data/ and has >25 files or 2-hex shard dirs."""
        if dir_path.is_symlink() or self._escapes_root(dir_path, resolved_root):
            return False
        try:
            rel_parts = dir_path.relative_to(resolved_root).parts
        except ValueError:
            return False
        in_proj_data = (len(rel_parts) >= 3 and rel_parts[1] == "data") or (
            len(rel_parts) >= 2 and rel_parts[0] == "data"
        )
        if not in_proj_data:
            return False
        if dir_path.name in self._DATA_RUNTIME_COLLAPSE_DIRS:
            return True
        try:
            entries = list(dir_path.iterdir())
        except OSError:
            return False
        direct_file_count = 0
        for item in entries:
            if item.is_symlink() or self._escapes_root(item, resolved_root):
                continue
            if item.is_dir():
                if self.is_always_skipped_dir_name(item.name) or (
                    not self.include_backups and item.name.startswith(".")
                ):
                    continue
                if self._HEX2_SHARD_DIR_RE.match(item.name):
                    return True
            elif item.is_file() and not self.should_skip_file(item):
                direct_file_count += 1
                if direct_file_count > self.DATA_SUBDIR_MAX_DIRECT_FILES:
                    return True
        return False

    @classmethod
    def detect_superseded_hints(cls, files_in_dir: Sequence[Path]) -> Dict[str, str]:
        """Identify files superseded by a higher _v<N> sibling in the same directory."""
        families: Dict[Tuple[str, str], List[Tuple[int, float, str]]] = {}
        by_name: Dict[str, Tuple[float, Path]] = {}

        for fpath in files_in_dir:
            try:
                mtime = fpath.stat().st_mtime
            except OSError:
                mtime = 0.0
            by_name[fpath.name] = (mtime, fpath)
            match = cls._VER_FILE_RE.match(fpath.name)
            if match:
                key = (match.group("stem"), match.group("suffix"))
                ver = int(match.group("ver"))
                families.setdefault(key, []).append((ver, mtime, fpath.name))

        hints: Dict[str, str] = {}
        for (stem, suffix), entries in families.items():
            max_ver, max_mtime, _ = max(entries, key=lambda item: item[0])
            for ver, _mt, fname in entries:
                if ver < max_ver:
                    hints[fname] = f"superseded<v{max_ver}"
            unversioned_name = f"{stem}{suffix}"
            if unversioned_name in by_name:
                unv_mtime, _ = by_name[unversioned_name]
                if unv_mtime < max_mtime - 60.0:
                    hints[unversioned_name] = f"older<v{max_ver}"
        return hints

    @staticmethod
    def check_wmc_test_parity(file_path: Path, root_dir: Path) -> Optional[str]:
        """Return test parity marker if file_path is inside lib/*/wmc/<proj>/."""
        if file_path.name.startswith("_"):
            return None
        abs_parts = list(file_path.resolve().parts)
        for idx, seg in enumerate(abs_parts):
            if (
                seg == "lib"
                and idx >= 1
                and idx + 3 < len(abs_parts)
                and abs_parts[idx + 1] in ("python", "javascript")
                and abs_parts[idx + 2] == "mxy"
            ):
                proj_dir = Path(*abs_parts[: idx])
                lang = abs_parts[idx + 1]
                owner_pkg = abs_parts[idx + 3]
                sub_parts = abs_parts[idx + 3 : -1]
                test_name = f"Test{file_path.name}"

                local_test = proj_dir.joinpath("tests", lang, "mxy", *sub_parts, test_name)
                if local_test.is_file():
                    return "✓test"

                if owner_pkg != proj_dir.name:
                    upstream_test = (proj_dir.parent / owner_pkg).joinpath(
                        "tests", lang, "mxy", *sub_parts, test_name
                    )
                    if upstream_test.is_file():
                        return "✓vendored-test"

                return "!no-test"
        return None

    @staticmethod
    def summarize_python_ast(text: str) -> str:
        """Extract compact cli/class/function signature summary from Python source."""
        try:
            tree = ast.parse(text)
        except SyntaxError:
            return "py:syntax-err"

        is_cli = False
        classes: List[str] = []
        funcs: List[str] = []

        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                methods = [
                    n.name
                    for n in node.body
                    if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and not n.name.startswith("_")
                ]
                classes.append(f"{node.name}({len(methods)}m)")
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if not node.name.startswith("_"):
                    funcs.append(node.name)
            elif isinstance(node, ast.If):
                try:
                    cond_src = ast.unparse(node.test)
                    if "__name__" in cond_src and "__main__" in cond_src:
                        is_cli = True
                except Exception:
                    pass

        parts: List[str] = []
        if is_cli:
            parts.append("cli")
        if classes:
            shown = classes[: 2]
            extra = f",+{len(classes) - 2}" if len(classes) > 2 else ""
            parts.append("cls:" + ",".join(shown) + extra)
        if funcs:
            shown_fn = funcs[: 3]
            extra_fn = f",+{len(funcs) - 3}" if len(funcs) > 3 else ""
            parts.append("fn:" + ",".join(shown_fn) + extra_fn)
        return "; ".join(parts)

    @classmethod
    def summarize_javascript(cls, text: str) -> str:
        """Extract compact ES6 class, exported function, or IIFE namespace hints from JS."""
        classes = cls._JS_CLASS_RE.findall(text)
        funcs = cls._JS_FUNC_RE.findall(text)
        iife_ns = list(dict.fromkeys(cls._JS_IIFE_NS_RE.findall(text)))

        parts: List[str] = []
        if classes:
            shown = classes[: 2]
            extra = f",+{len(classes) - 2}" if len(classes) > 2 else ""
            parts.append("cls:" + ",".join(shown) + extra)
        if iife_ns:
            parts.append("ns:" + ",".join(iife_ns[: 2]))
        if funcs:
            shown_fn = funcs[: 3]
            extra_fn = f",+{len(funcs) - 3}" if len(funcs) > 3 else ""
            parts.append("fn:" + ",".join(shown_fn) + extra_fn)
        return "; ".join(parts)

    @classmethod
    def summarize_json(cls, text: str) -> str:
        """Extract top-level list count or dict key preview from JSON text."""
        try:
            parsed = json.loads(text)
        except Exception:
            return "json:invalid"
        if isinstance(parsed, list):
            return f"json:list[{len(parsed)}]"
        if isinstance(parsed, dict):
            keys = [str(k).replace("`", "") for k in parsed.keys()]
            shown = keys[: 3]
            extra = f",+{len(keys) - 3}" if len(keys) > 3 else ""
            return f"json:dict({','.join(shown)}{extra})"
        return "json:scalar"

    def is_text_file(self, file_path: Path) -> bool:
        """Return True if file_path has a text extension or tracked text filename."""
        ext = file_path.suffix.lower()
        return ext in self.TEXT_EXTENSIONS or file_path.name in self.TEXT_FILENAMES

    def inspect_file(
        self,
        file_path: Path,
        root_dir: Path,
        superseded_hint: Optional[str] = None,
    ) -> Tuple[str, int]:
        """Inspect a single file and return (formatted_bullet_line, size_bytes)."""
        st = file_path.stat()
        size_b = st.st_size
        size_lbl = self.format_compact_bytes(size_b)
        mtime_lbl = self.format_compact_mtime(st.st_mtime)
        ext = file_path.suffix.lower()
        is_text = self.is_text_file(file_path)

        line_lbl = "bin"
        hints: List[str] = []
        if superseded_hint:
            hints.append(superseded_hint)

        parity = self.check_wmc_test_parity(file_path, root_dir)
        if parity:
            hints.append(parity)

        if is_text and size_b <= self.MAX_TEXT_INSPECT_BYTES:
            try:
                text = file_path.read_text(encoding="utf-8", errors="replace")
                line_count = text.count("\n") + (1 if text and not text.endswith("\n") else 0)
                line_lbl = f"{line_count}L"
                if ext == ".py":
                    py_hint = self.summarize_python_ast(text)
                    if py_hint:
                        hints.append(py_hint)
                elif ext in (".js", ".mjs", ".cjs"):
                    js_hint = self.summarize_javascript(text)
                    if js_hint:
                        hints.append(js_hint)
                elif ext == ".json" and size_b <= self.MAX_JSON_INSPECT_BYTES:
                    hints.append(self.summarize_json(text))
            except OSError:
                line_lbl = "?"
        elif is_text:
            # Cap byte-stream newline counting strictly at <= 2 MB; never read multi-100 MB files.
            line_lbl = "large"

        clean_name = file_path.name.replace("`", "")
        clean_hints = [h.replace("`", "") for h in hints if h]
        hint_suffix = f" | {'; '.join(clean_hints)}" if clean_hints else ""
        return f"- {clean_name} | {size_lbl} {line_lbl} {mtime_lbl}{hint_suffix}", size_b

    def summarize_collapsed_dir(
        self, dir_path: Path, root_dir: Optional[Path] = None
    ) -> Tuple[int, int]:
        """Count (file_count, total_bytes) inside a collapsed cache directory."""
        bound = Path(root_dir).expanduser().resolve() if root_dir is not None else None
        if dir_path.is_symlink() or (bound is not None and self._escapes_root(dir_path, bound)):
            return 0, 0
        eff_bound = bound or dir_path.resolve()
        count, total_b = 0, 0
        for dirpath, dirnames, filenames in os.walk(dir_path, topdown=True, followlinks=False):
            base = Path(dirpath)
            dirnames[:] = [
                d for d in dirnames
                if not self.is_always_skipped_dir_name(d)
                and not (base / d).is_symlink()
                and not self._escapes_root(base / d, eff_bound)
            ]
            for fname in filenames:
                sub = base / fname
                if sub.is_symlink() or self._escapes_root(sub, eff_bound) or self.should_skip_file(sub):
                    continue
                try:
                    if sub.is_file():
                        total_b += sub.stat().st_size
                        count += 1
                except OSError:
                    pass
        return count, total_b

    def _append_dir_section(
        self,
        cur_dir: Path,
        files: Sequence[Path],
        collapsed_lines: Sequence[str],
        resolved_root: Path,
        sections: List[Tuple[str, int, int, List[str]]],
    ) -> Tuple[int, int]:
        """Inspect files in cur_dir, append section tuple, and return (count, bytes)."""
        superseded_map = self.detect_superseded_hints(files)
        dir_lines: List[str] = []
        dir_bytes = 0
        for fpath in files:
            line_str, f_bytes = self.inspect_file(fpath, resolved_root, superseded_map.get(fpath.name))
            dir_lines.append(line_str)
            dir_bytes += f_bytes
        dir_lines.extend(collapsed_lines)
        try:
            rel_label = str(cur_dir.relative_to(resolved_root))
        except ValueError:
            rel_label = str(cur_dir)
        sections.append(((rel_label if rel_label not in ("", ".") else "/").replace("`", ""), len(files), dir_bytes, dir_lines))
        return len(files), dir_bytes

    def _walk_scan_dir(
        self,
        cur_dir: Path,
        resolved_root: Path,
        explicit_target_set: Set[Path],
        visited_dirs: Set[Path],
        sections: List[Tuple[str, int, int, List[str]]],
        totals: List[int],
    ) -> None:
        """Recursively scan cur_dir while skipping symlinks and external targets."""
        if cur_dir in visited_dirs or cur_dir.is_symlink() or self._escapes_root(cur_dir, resolved_root):
            return
        visited_dirs.add(cur_dir)
        try:
            children = sorted(cur_dir.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            return
        direct_files: List[Path] = []
        child_dirs: List[Path] = []
        collapsed_lines: List[str] = []
        for child in children:
            if child.is_symlink() or self._escapes_root(child, resolved_root):
                continue
            if child.is_dir():
                is_local = child.name == "local" and cur_dir.name in ("data", "config")
                if self.is_always_skipped_dir_name(child.name) or (
                    not self.include_backups and (child.name.startswith(".") or is_local)
                ):
                    continue
                should_collapse = (
                    not self.expand_caches
                    and child not in explicit_target_set
                    and (child.name in self.COLLAPSED_CACHE_DIRS or self.should_auto_collapse_data_subdir(child, resolved_root))
                )
                if should_collapse:
                    c_files, c_bytes = self.summarize_collapsed_dir(child, resolved_root)
                    if c_files > 0:
                        totals[2] += 1
                        totals[3] += c_files
                        clean_name = child.name.replace("`", "")
                        collapsed_lines.append(f"- [cache/archive] {clean_name}/ | {c_files} files, {self.format_compact_bytes(c_bytes)} (collapsed)")
                    continue
                child_dirs.append(child)
            elif child.is_file() and not self.should_skip_file(child):
                direct_files.append(child)
        if direct_files or collapsed_lines:
            add_f, add_b = self._append_dir_section(cur_dir, direct_files, collapsed_lines, resolved_root, sections)
            totals[0] += add_f
            totals[1] += add_b
        for cdir in child_dirs:
            self._walk_scan_dir(cdir, resolved_root, explicit_target_set, visited_dirs, sections, totals)

    def scan(
        self,
        root_dir: Path,
        focus_subdirs: Optional[Sequence[str]] = None,
        scope_label: Optional[str] = None,
    ) -> str:
        """Scan root_dir (or focus_subdirs beneath it) and return backtick-free, hash-free Markdown."""
        resolved_root = Path(root_dir).expanduser().resolve()
        if not resolved_root.exists():
            raise FileNotFoundError(f"Base directory does not exist: {resolved_root}")

        targets: List[Path] = []
        explicit_target_set: Set[Path] = set()
        if focus_subdirs is not None:
            for raw in focus_subdirs:
                cand = Path(raw).expanduser()
                lex_cand = cand if cand.is_absolute() else (resolved_root / cand)
                if lex_cand.is_symlink() or self._escapes_root(lex_cand, resolved_root):
                    continue
                resolved_cand = lex_cand.resolve()
                if not resolved_cand.exists():
                    raise FileNotFoundError(f"Focus path not found: {raw} (under {resolved_root})")
                if resolved_cand not in explicit_target_set:
                    targets.append(resolved_cand)
                    explicit_target_set.add(resolved_cand)
        else:
            targets.append(resolved_root)

        sections: List[Tuple[str, int, int, List[str]]] = []
        totals = [0, 0, 0, 0]
        visited_dirs: Set[Path] = set()
        grouped_file_targets: Dict[Path, List[Path]] = {}
        dir_targets: List[Path] = []
        for tgt in targets:
            if tgt.is_file():
                if not self.should_skip_file(tgt):
                    grouped_file_targets.setdefault(tgt.parent, []).append(tgt)
            else:
                dir_targets.append(tgt)

        for parent_dir, f_list in grouped_file_targets.items():
            ordered_files = sorted(f_list, key=lambda p: p.name.lower())
            add_f, add_b = self._append_dir_section(parent_dir, ordered_files, (), resolved_root, sections)
            totals[0] += add_f
            totals[1] += add_b
        for d_tgt in dir_targets:
            self._walk_scan_dir(d_tgt, resolved_root, explicit_target_set, visited_dirs, sections, totals)

        scope_lbl = (
            scope_label
            if scope_label is not None
            else (", ".join(focus_subdirs) if focus_subdirs else "NONE")
            if focus_subdirs is not None
            else "ALL"
        ).replace("`", "")
        collapsed_note = f" | Collapsed Cache Dirs: {totals[2]} ({totals[3]} files)" if totals[2] else ""
        clean_root = (resolved_root.name or "workspace").replace("`", "")
        out: List[str] = [
            f"# WORKSPACE INVENTORY: {clean_root}",
            f"Scope: {scope_lbl} | Listed Files: {totals[0]} ({self.format_compact_bytes(totals[1])}){collapsed_note}",
            "",
        ]
        for rel_label, f_count, d_bytes, dir_lines in sections:
            out.append(f"## {rel_label} ({f_count} files, {self.format_compact_bytes(d_bytes)})")
            out.extend(dir_lines)
            out.append("")
        return "\n".join(out).rstrip() + "\n"

    @staticmethod
    def read_listfile(listfile_path: Path) -> List[str]:
        """Parse newline-delimited file paths from listfile_path, ignoring '#' comments."""
        entries: List[str] = []
        raw = Path(listfile_path).expanduser().resolve().read_text(
            encoding="utf-8", errors="replace"
        )
        for line in raw.splitlines():
            clean = line.strip()
            if not clean or clean.startswith("#"):
                continue
            entries.append(clean)
        return entries

    @classmethod
    def unwrap_metaclaw_bundle(cls, raw_text: str) -> Optional[List[Tuple[str, str]]]:
        """If raw_text is a METACLAW bundle/pack, return flattened (rel_path, body) pairs."""
        return PackCodec.unwrapBundle(raw_text)

    @classmethod
    def _build_pack_header(
        cls,
        resolved_base: Path,
        collected: Sequence[Tuple[str, str, int, int, str]],
        total_lines: int,
        total_bytes: int,
    ) -> List[str]:
        """Render multi-file pack banner, extraction guide, and manifest via PackCodec."""
        return PackCodec.buildPackHeader(resolved_base, collected, total_lines, total_bytes)

    @classmethod
    def pack_files(
        cls,
        base_dir: Path,
        rel_paths: Iterable[str],
        output_path: Path,
        ignore_missing: bool = False,
    ) -> Tuple[int, int, Path]:
        """Flatten nested METACLAW bundles and pack files verbatim with SHA-256 digests."""
        return PackCodec.packFiles(
            base_dir, rel_paths, output_path, ignore_missing=ignore_missing
        )
