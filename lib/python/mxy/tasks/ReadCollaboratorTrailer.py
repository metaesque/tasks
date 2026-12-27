"""Local-import and 1:1 TestClass trailer and <=20 KB test auto-includer."""

import ast
import re
import threading
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

from .WorkspacePaths import WorkspacePaths


class ReadCollaboratorTrailer:
    """Renders 3-line /read-files collaborator trailers and <=20 KB test includes."""

    MAX_AUTO_TEST_BYTES = 20 * 1024
    MAX_TRAILER_IMPORTS = 8
    LIB_MODULE_RE = re.compile(
        r"^([^/]+)/lib/(?:(.+)/)?([A-Za-z0-9_$]+)\.(py|js|mjs|cjs)$"
    )
    JS_LOCAL_IMPORT_RE = re.compile(
        r"""(?:^|\n)[ \t]*(?:import|export)\s+(?:[^;\n]*?\s+from\s+)?['"](\.\.?/[^'"]+)['"]"""
    )
    _CACHE_LOCK = threading.Lock()
    _IMPORT_CACHE: Dict[Tuple[str, str, int, int, str], Tuple[Tuple[str, int], ...]] = {}

    @classmethod
    def clear_cache(cls) -> None:
        """Clear cached mtime-keyed local and top-level import entries."""
        with cls._CACHE_LOCK:
            cls._IMPORT_CACHE.clear()

    @staticmethod
    def count_file_lines(file_path: Path) -> int:
        """Count LF-normalized lines in file_path, returning 0 on missing/empty."""
        if not file_path.is_file():
            return 0
        try:
            raw = file_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return 0
        norm = raw.replace("\r\n", "\n").replace("\r", "\n")
        if not norm:
            return 0
        return norm.count("\n") if norm.endswith("\n") else norm.count("\n") + 1

    @classmethod
    def derive_test_mirror_rel(cls, rel_path: str) -> Optional[str]:
        """Derive 1:1 s/lib/tests/ TestClass path for an owned lib/ module, or None."""
        clean = str(rel_path or "").strip().replace("\\", "/").lstrip("./")
        m = cls.LIB_MODULE_RE.match(clean)
        if m is None:
            return None
        proj, mid, stem, ext = m.group(1), m.group(2) or "", m.group(3), m.group(4)
        if stem == "__init__" or stem.startswith(("_", "Test")):
            return None
        if proj != "core" and mid.lower().startswith("javascript/mxy/core"):
            return None
        mid_prefix = f"{mid}/" if mid else ""
        return f"{proj}/tests/{mid_prefix}Test{stem}.{ext}"

    @classmethod
    def _record_local_target(
        cls,
        paths: WorkspacePaths,
        source_path: Path,
        cand_path: Path,
        seen: Set[str],
        out: List[Tuple[str, int]],
    ) -> None:
        """Append (rel_path, line_count) if cand_path is an in-workspace peer file."""
        try:
            resolved = cand_path.resolve()
            resolved.relative_to(paths.projects_root.resolve())
        except (OSError, ValueError):
            return
        if not resolved.is_file() or resolved.is_symlink():
            return
        if resolved == source_path.resolve():
            return
        rel = paths.format_rel(resolved)
        if rel not in seen:
            seen.add(rel)
            out.append((rel, cls.count_file_lines(resolved)))

    @staticmethod
    def _is_type_checking_guard(test_node: ast.AST) -> bool:
        """Return True when an if-test checks TYPE_CHECKING."""
        if isinstance(test_node, ast.Name) and test_node.id == "TYPE_CHECKING":
            return True
        return isinstance(test_node, ast.Attribute) and test_node.attr == "TYPE_CHECKING"

    @classmethod
    def _collect_top_level_import_nodes(cls, stmts: Sequence[ast.stmt]) -> List[ast.AST]:
        """Collect module-level Import/ImportFrom nodes skipping TYPE_CHECKING and defs."""
        nodes: List[ast.AST] = []
        for stmt in stmts:
            if isinstance(stmt, (ast.Import, ast.ImportFrom)):
                nodes.append(stmt)
            elif isinstance(stmt, ast.If):
                if not cls._is_type_checking_guard(stmt.test):
                    nodes.extend(cls._collect_top_level_import_nodes(stmt.body))
                nodes.extend(cls._collect_top_level_import_nodes(stmt.orelse))
            elif isinstance(stmt, ast.Try):
                nodes.extend(cls._collect_top_level_import_nodes(stmt.body))
                for handler in stmt.handlers:
                    nodes.extend(cls._collect_top_level_import_nodes(handler.body))
                nodes.extend(cls._collect_top_level_import_nodes(stmt.orelse))
                nodes.extend(cls._collect_top_level_import_nodes(stmt.finalbody))
            elif isinstance(stmt, ast.With):
                nodes.extend(cls._collect_top_level_import_nodes(stmt.body))
        return nodes

    @classmethod
    def _resolve_py_import_nodes(
        cls,
        paths: WorkspacePaths,
        target_path: Path,
        nodes: Sequence[ast.AST],
    ) -> List[Tuple[str, int]]:
        """Resolve Python Import/ImportFrom AST nodes into local (rel_path, lines)."""
        seen: Set[str] = set()
        out: List[Tuple[str, int]] = []
        root = paths.projects_root
        for node in nodes:
            if isinstance(node, ast.ImportFrom):
                if node.level and node.level >= 1:
                    base_dir = target_path.parent
                    for _ in range(node.level - 1):
                        base_dir = base_dir.parent
                    if node.module:
                        mod_rel = node.module.replace(".", "/")
                        cls._record_local_target(
                            paths, target_path, base_dir / f"{mod_rel}.py", seen, out
                        )
                        for alias in node.names:
                            cls._record_local_target(
                                paths, target_path, base_dir / mod_rel / f"{alias.name}.py", seen, out
                            )
                    else:
                        for alias in node.names:
                            cls._record_local_target(
                                paths, target_path, base_dir / f"{alias.name}.py", seen, out
                            )
                elif node.module and node.module.startswith("mxy."):
                    parts = node.module.split(".")
                    if len(parts) >= 2:
                        py_base = root / parts[1] / "lib" / "python"
                        mod_sub = "/".join(parts)
                        cls._record_local_target(
                            paths, target_path, py_base / f"{mod_sub}.py", seen, out
                        )
                        for alias in node.names:
                            cls._record_local_target(
                                paths, target_path, py_base / mod_sub / f"{alias.name}.py", seen, out
                            )
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.startswith("mxy."):
                        parts = alias.name.split(".")
                        if len(parts) >= 3:
                            mod_sub = "/".join(parts)
                            cls._record_local_target(
                                paths,
                                target_path,
                                root / parts[1] / "lib" / "python" / f"{mod_sub}.py",
                                seen,
                                out,
                            )
        return out

    @classmethod
    def _extract_py_imports(
        cls,
        paths: WorkspacePaths,
        target_path: Path,
        source_text: str,
        top_level_only: bool = False,
    ) -> List[Tuple[str, int]]:
        """Resolve local mxy.* and relative Python imports to (rel_path, lines)."""
        try:
            tree = ast.parse(source_text)
        except SyntaxError:
            return []
        nodes = (
            cls._collect_top_level_import_nodes(tree.body)
            if top_level_only
            else list(ast.walk(tree))
        )
        return cls._resolve_py_import_nodes(paths, target_path, nodes)

    @classmethod
    def _extract_js_imports(
        cls,
        paths: WorkspacePaths,
        target_path: Path,
        source_text: str,
    ) -> List[Tuple[str, int]]:
        """Resolve relative ES6 module specifiers to (rel_path, lines)."""
        seen: Set[str] = set()
        out: List[Tuple[str, int]] = []
        for match in cls.JS_LOCAL_IMPORT_RE.finditer(source_text):
            spec = match.group(1).split("?", 1)[0].split("#", 1)[0].strip()
            if not spec:
                continue
            raw_cand = target_path.parent / spec
            candidates = (
                [raw_cand]
                if raw_cand.suffix
                else [raw_cand, raw_cand.with_suffix(".js"), raw_cand.with_suffix(".mjs")]
            )
            for cand in candidates:
                if cand.is_file():
                    cls._record_local_target(paths, target_path, cand, seen, out)
                    break
        return out

    @classmethod
    def _read_cached_imports(
        cls, paths: WorkspacePaths, target_path: Path, mode: str
    ) -> List[Tuple[str, int]]:
        """Return mtime-cached local imports for mode ('all' or 'top')."""
        if not target_path.is_file():
            return []
        sfx = target_path.suffix.lower()
        if mode == "top" and sfx != ".py":
            return []
        if sfx not in (".py", ".js", ".mjs", ".cjs"):
            return []
        try:
            resolved = target_path.resolve()
            st = resolved.stat()
            root_key = str(paths.projects_root.resolve())
        except OSError:
            return []
        c_key = (root_key, str(resolved), int(st.st_mtime_ns), int(st.st_size), mode)
        with cls._CACHE_LOCK:
            hit = cls._IMPORT_CACHE.get(c_key)
        if hit is not None:
            return list(hit)
        try:
            source_text = resolved.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return []
        if sfx == ".py":
            res = cls._extract_py_imports(
                paths, resolved, source_text, top_level_only=(mode == "top")
            )
        else:
            res = cls._extract_js_imports(paths, resolved, source_text)
        with cls._CACHE_LOCK:
            cls._IMPORT_CACHE[c_key] = tuple(res)
        return res

    @classmethod
    def extract_local_imports(
        cls, paths: WorkspacePaths, rel_path: str, target_path: Path
    ) -> List[Tuple[str, int]]:
        """Extract mtime-cached deduplicated local imports as (rel_path, lines)."""
        _ = rel_path
        return cls._read_cached_imports(paths, target_path, "all")

    @classmethod
    def extract_top_level_py_imports(
        cls, paths: WorkspacePaths, target_path: Path
    ) -> List[Tuple[str, int]]:
        """Extract mtime-cached module top-level Python imports skipping TYPE_CHECKING."""
        return cls._read_cached_imports(paths, target_path, "top")

    @classmethod
    def resolve_auto_test_includes(
        cls,
        paths: WorkspacePaths,
        parsed_specs: Sequence[Tuple[str, Path, Optional[str], str]],
        max_test_bytes: int = MAX_AUTO_TEST_BYTES,
    ) -> List[Tuple[str, Path]]:
        """Resolve existing <=20 KB 1:1 TestClass files for read lib/ modules."""
        requested_rels = {norm_rel for norm_rel, _p, _sym, _req in parsed_specs}
        seen_mirrors: Set[str] = set()
        auto_includes: List[Tuple[str, Path]] = []
        for norm_rel, target_p, _sym, _req in parsed_specs:
            if not target_p.is_file():
                continue
            mirror_rel = cls.derive_test_mirror_rel(norm_rel)
            if not mirror_rel or mirror_rel in requested_rels or mirror_rel in seen_mirrors:
                continue
            mirror_p = paths.projects_root / mirror_rel
            if not mirror_p.is_file() or mirror_p.is_symlink():
                continue
            try:
                sz = mirror_p.stat().st_size
            except OSError:
                continue
            if 0 < sz <= max_test_bytes:
                seen_mirrors.add(mirror_rel)
                auto_includes.append((mirror_rel, mirror_p))
        return auto_includes

    @classmethod
    def render_trailer(
        cls,
        paths: WorkspacePaths,
        parsed_specs: Sequence[Tuple[str, Path, Optional[str], str]],
        auto_included_tests: Sequence[str] = (),
    ) -> str:
        """Render a 3-line local-import and 1:1 TestClass path/line-count trailer."""
        auto_set = set(auto_included_tests)
        seen_files: Set[str] = set()
        seen_imports: Set[str] = set()
        import_labels: List[str] = []
        seen_mirrors: Set[str] = set()
        mirror_labels: List[str] = []

        for norm_rel, target_p, _sym, _req in parsed_specs:
            if norm_rel in seen_files:
                continue
            seen_files.add(norm_rel)
            for imp_rel, imp_lines in cls.extract_local_imports(paths, norm_rel, target_p):
                if imp_rel not in seen_imports:
                    seen_imports.add(imp_rel)
                    import_labels.append(f"{imp_rel} ({imp_lines}L)")

            mirror_rel = cls.derive_test_mirror_rel(norm_rel)
            if mirror_rel and mirror_rel not in seen_mirrors:
                seen_mirrors.add(mirror_rel)
                mirror_p = paths.projects_root / mirror_rel
                if mirror_p.is_file():
                    m_lines = cls.count_file_lines(mirror_p)
                    tag = f"{m_lines}L, auto-included" if mirror_rel in auto_set else f"{m_lines}L"
                    mirror_labels.append(f"{mirror_rel} ({tag})")
                else:
                    mirror_labels.append(f"{mirror_rel} (MISSING)")

        if len(import_labels) > cls.MAX_TRAILER_IMPORTS:
            overflow = len(import_labels) - cls.MAX_TRAILER_IMPORTS
            shown_imports = ", ".join(import_labels[: cls.MAX_TRAILER_IMPORTS]) + f", +{overflow} more"
        else:
            shown_imports = ", ".join(import_labels) if import_labels else "none"
        shown_mirrors = ", ".join(mirror_labels) if mirror_labels else "none"

        lines = (
            "### Collaborator & 1:1 Test Trailer",
            f"- Local Imports: {shown_imports}".replace("`", ""),
            f"- 1:1 TestClass: {shown_mirrors}".replace("`", ""),
        )
        return "\n".join(lines)

    @classmethod
    def augment_read_results(
        cls,
        paths: WorkspacePaths,
        parsed_specs: Sequence[Tuple[str, Path, Optional[str], str]],
        file_entries: List[Dict[str, Any]],
        reply_sections: List[str],
        total_bytes: int,
        max_single: int,
        max_batch: int,
        is_text_file_fn: Optional[Callable[[Path], bool]],
        read_spec_fn: Callable[..., Tuple[Optional[Dict[str, Any]], str, int, bool, bool, Optional[Tuple[int, Dict[str, Any]]]]],
        max_test_bytes: int = MAX_AUTO_TEST_BYTES,
    ) -> Tuple[List[str], str, int]:
        """Auto-include <=20 KB 1:1 TestClass files and append the 3-line trailer."""
        auto_included: List[str] = []
        for mirror_rel, mirror_p in cls.resolve_auto_test_includes(
            paths, parsed_specs, max_test_bytes=max_test_bytes
        ):
            try:
                est_sz = mirror_p.stat().st_size
            except OSError:
                continue
            if est_sz > max_single or total_bytes + est_sz > max_batch:
                continue
            entry, sec_txt, add_b, _mf, _ms, step_err = read_spec_fn(
                mirror_rel,
                mirror_p,
                None,
                mirror_rel,
                total_bytes,
                max_single,
                max_batch,
                is_text_file_fn,
            )
            if step_err is not None or entry is None:
                continue
            entry["auto_included"] = True
            file_entries.append(entry)
            reply_sections.append(sec_txt)
            total_bytes += add_b
            auto_included.append(mirror_rel)

        trailer_txt = cls.render_trailer(
            paths, parsed_specs, auto_included_tests=auto_included
        )
        reply_sections.append(f"\n{trailer_txt}")
        return auto_included, trailer_txt, total_bytes
