"""In-memory file contract, AST/span, and inventory cache for InterfaceGenerator."""

import ast
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from mxy.tasks.SymbolPatchApplier import SymbolPatchApplier


class InterfaceParseCache:
    """Memoizes parsed Python/JS interface summaries and per-project INVENTORY.md sections."""

    _SUMMARY_CACHE: Dict[Tuple[Any, ...], Tuple[str, ...]] = {}
    _PY_AST_CACHE: Dict[
        Tuple[str, int, int],
        Tuple[str, int, int, Optional[ast.Module], Optional[Tuple[Optional[int], str]]],
    ] = {}
    _JS_SPAN_CACHE: Dict[
        Tuple[str, int, int],
        Tuple[str, Tuple[str, ...], int, int, Optional[List[Any]], Optional[str]],
    ] = {}
    _INVENTORY_CACHE: Dict[Tuple[str, str, Tuple[Tuple[str, int, int], ...]], str] = {}

    MAX_SUMMARY_ENTRIES = 8192
    MAX_PARSE_ENTRIES = 2048
    MAX_INVENTORY_ENTRIES = 128
    SKIP_INVENTORY_DIRS = frozenset(
        {".git", "__pycache__", "node_modules", "_legacy_archive", ".quarantine"}
    )

    JS_CLASS_RE = re.compile(r"^(?:export\s+)?class\s+([A-Za-z0-9_$]+)", re.MULTILINE)
    JS_FN_RE = re.compile(
        r"^(?:export\s+)?(?:async\s+)?function\s+([A-Za-z0-9_$]+)\s*\(([^)]*)\)", re.MULTILINE
    )
    JS_EXPORTED_FN_RE = re.compile(
        r"^export\s+(?:default\s+)?(?:async\s+)?function\s+([A-Za-z0-9_$]+)\s*\(([^)]*)\)",
        re.MULTILINE,
    )

    @classmethod
    def clear(cls) -> None:
        """Clear all in-memory summary, AST/span, and inventory caches."""
        cls._SUMMARY_CACHE.clear()
        cls._PY_AST_CACHE.clear()
        cls._JS_SPAN_CACHE.clear()
        cls._INVENTORY_CACHE.clear()

    @staticmethod
    def _evict_if_full(store: Dict[Any, Any], limit: int) -> None:
        if len(store) >= limit:
            store.pop(next(iter(store)), None)

    @classmethod
    def get_file_summary(
        cls, file_path: Path, mtime_ns: int, size_bytes: int, tier_params: Tuple[Any, ...]
    ) -> Optional[List[str]]:
        """Return a fresh copy of cached contract summary lines on hit, else None."""
        key = (str(file_path.resolve()), mtime_ns, size_bytes, tier_params)
        hit = cls._SUMMARY_CACHE.get(key)
        return list(hit) if hit is not None else None

    @classmethod
    def put_file_summary(
        cls,
        file_path: Path,
        mtime_ns: int,
        size_bytes: int,
        tier_params: Tuple[Any, ...],
        lines: List[str],
    ) -> List[str]:
        """Store rendered contract summary lines keyed by (abs_path, st_mtime_ns, st_size, tier_params)."""
        cls._evict_if_full(cls._SUMMARY_CACHE, cls.MAX_SUMMARY_ENTRIES)
        key = (str(file_path.resolve()), mtime_ns, size_bytes, tier_params)
        cls._SUMMARY_CACHE[key] = tuple(lines)
        return lines

    @classmethod
    def get_py_ast(
        cls, py_path: Path, mtime_ns: int, size_bytes: int, rel_label: str
    ) -> Tuple[str, int, int, Optional[ast.Module], Optional[Tuple[Optional[int], str]]]:
        """Read and AST-parse a Python file at most once per (abs_path, st_mtime_ns, st_size)."""
        key = (str(py_path.resolve()), mtime_ns, size_bytes)
        hit = cls._PY_AST_CACHE.get(key)
        if hit is not None:
            return hit
        raw = py_path.read_text(encoding="utf-8", errors="replace")
        n_lines = raw.count("\n")
        byte_len = len(raw.encode("utf-8"))
        try:
            tree = ast.parse(raw, filename=rel_label)
            entry = (raw, n_lines, byte_len, tree, None)
        except SyntaxError as exc:
            entry = (raw, n_lines, byte_len, None, (exc.lineno, str(exc.msg)))
        cls._evict_if_full(cls._PY_AST_CACHE, cls.MAX_PARSE_ENTRIES)
        cls._PY_AST_CACHE[key] = entry
        return entry

    @classmethod
    def get_js_spans(
        cls, js_path: Path, mtime_ns: int, size_bytes: int
    ) -> Tuple[str, List[str], int, int, Optional[List[Any]], Optional[str]]:
        """Read and index JavaScript symbol spans at most once per (abs_path, st_mtime_ns, st_size)."""
        key = (str(js_path.resolve()), mtime_ns, size_bytes)
        hit = cls._JS_SPAN_CACHE.get(key)
        if hit is not None:
            norm, tup_lines, n_lines, byte_len, spans, idx_err = hit
            return norm, list(tup_lines), n_lines, byte_len, spans, idx_err
        raw = js_path.read_text(encoding="utf-8", errors="replace")
        norm = raw.replace("\r\n", "\n").replace("\r", "\n")
        src_lines = norm.split("\n")
        n_lines = raw.count("\n")
        byte_len = len(raw.encode("utf-8"))
        spans, idx_err = SymbolPatchApplier.index_symbols(norm, js_path.suffix.lower())
        cls._evict_if_full(cls._JS_SPAN_CACHE, cls.MAX_PARSE_ENTRIES)
        cls._JS_SPAN_CACHE[key] = (norm, tuple(src_lines), n_lines, byte_len, spans, idx_err)
        return norm, src_lines, n_lines, byte_len, spans, idx_err

    @classmethod
    def render_js_regex_fallback(
        cls,
        norm: str,
        hdr_ln: str,
        slim: bool,
        dense: bool,
        req_exp: bool,
        max_params: int,
        compact_fn: Any,
    ) -> List[str]:
        """Render regex-based JS fallback contract lines when brace span indexing fails."""
        cls_fb = [c for c in cls.JS_CLASS_RE.findall(norm) if not (slim and c.startswith("_"))]
        fn_re = cls.JS_EXPORTED_FN_RE if req_exp else cls.JS_FN_RE
        fns_fb = [(fn, p) for fn, p in fn_re.findall(norm) if not fn.startswith("_")]
        if req_exp and not cls_fb and not fns_fb:
            return []
        lines = [hdr_ln] + ([] if (slim and dense) else [""])
        if cls_fb:
            lines.append("- Classes: " + ", ".join(cls_fb))
        if fns_fb:
            if not (slim and dense):
                lines.append("- Functions:")
            for fn_name, params in fns_fb:
                cp = compact_fn(params, max_params) if slim else " ".join(params.replace("\x60", "").split())
                lines.append(f"  - {fn_name}({cp})".replace("\x60", ""))
        return lines if (slim and dense) else [*lines, ""]

    @staticmethod
    def format_js_contract_lines(
        hdr_ln: str,
        mod_doc: str,
        class_spans: List[Any],
        c_docs: Dict[str, str],
        m_by_cls: Dict[str, List[Tuple[str, str, bool]]],
        top_funcs: List[Tuple[str, str]],
        proj_name: str,
        slim: bool,
        dense: bool,
        doc_cap: int,
        max_methods: Optional[int],
        clip_fn: Any,
        select_fn: Any,
    ) -> List[str]:
        """Assemble detailed or slim Markdown contract lines from indexed JS spans."""
        lines = [hdr_ln] + ([] if (slim and dense) else [""])
        if not slim and mod_doc:
            lines.append(f"- Summary: {mod_doc}")
        elif slim and mod_doc and not class_spans and not dense:
            lines.append(f"- Summary: {clip_fn(mod_doc, doc_cap)}")

        for cs in class_spans:
            raw_cd = c_docs.get(cs.name, "") or (mod_doc if slim else "")
            cd = clip_fn(raw_cd, doc_cap) if slim else raw_cd
            lines.append(f"- Class {cs.name}{f' - {cd}' if cd else ''}")
            entries = m_by_cls.get(cs.name, [])
            if not slim:
                lines.extend(f"  - {sig}{f' - {md}' if md else ''}" for sig, md, _g in entries)
                continue
            reg = [(s, d) for s, d, g in entries if not g]
            shown = select_fn(reg, lambda item: item[0].startswith("constructor("), max_methods)
            lines.extend(f"  - {sig}" for sig, _d in shown)
            if max_methods and len(reg) > max_methods:
                lines.append(f"  - ... (+{len(reg) - max_methods} in {proj_name}/docs/INTERFACE.md)")

        if top_funcs:
            if not (slim and dense):
                lines.append("- Functions:")
            lines.extend(f"  - {sig}{f' - {fd}' if fd else ''}" for sig, fd in top_funcs)
        return lines if (slim and dense) else [*lines, ""]

    @classmethod
    def compute_project_fingerprint(
        cls, projects_root: Path, proj_root: Path
    ) -> Tuple[Tuple[str, int, int], ...]:
        """Compute lexical workspace-relative stat fingerprint without dereferencing external symlinks."""
        records: List[Tuple[str, int, int]] = []
        lex_projects_root = Path(os.path.abspath(projects_root))
        lex_proj_root = Path(os.path.abspath(proj_root))
        roots_to_walk = [lex_proj_root]
        common_tests = lex_projects_root / "core" / "tests"
        if lex_proj_root.name != "core" and (lex_proj_root / "lib" / "javascript" / "mxy" / "core").is_dir():
            if common_tests.is_dir():
                roots_to_walk.append(common_tests)

        inv_self = lex_proj_root / "docs" / "INVENTORY.md"
        for base in roots_to_walk:
            for cur_root, dirnames, filenames in os.walk(base):
                dirnames[:] = sorted(
                    d for d in dirnames if d not in cls.SKIP_INVENTORY_DIRS and not d.startswith(".")
                )
                cur_p = Path(cur_root)
                for fname in sorted(filenames):
                    if fname.endswith((".bak", ".tmp", ".pyc")):
                        continue
                    fp = Path(os.path.abspath(cur_p / fname))
                    if fp == inv_self:
                        continue
                    try:
                        rel_s = fp.relative_to(lex_projects_root).as_posix()
                    except ValueError:
                        continue
                    try:
                        st = fp.stat()
                    except FileNotFoundError:
                        try:
                            st = fp.stat(follow_symlinks=False)
                        except OSError:
                            continue
                    except OSError:
                        continue
                    records.append((rel_s, st.st_mtime_ns, st.st_size))
        return tuple(records)

    @classmethod
    def get_project_inventory(
        cls, projects_root: Path, project_name: str, fingerprint: Tuple[Tuple[str, int, int], ...]
    ) -> Optional[str]:
        """Return cached per-project INVENTORY.md markdown when fingerprint is unchanged."""
        return cls._INVENTORY_CACHE.get((str(projects_root.resolve()), project_name, fingerprint))

    @classmethod
    def put_project_inventory(
        cls,
        projects_root: Path,
        project_name: str,
        fingerprint: Tuple[Tuple[str, int, int], ...],
        inv_md: str,
    ) -> str:
        """Cache rendered per-project INVENTORY.md markdown keyed by directory stat fingerprint."""
        cls._evict_if_full(cls._INVENTORY_CACHE, cls.MAX_INVENTORY_ENTRIES)
        cls._INVENTORY_CACHE[(str(projects_root.resolve()), project_name, fingerprint)] = inv_md
        return inv_md
