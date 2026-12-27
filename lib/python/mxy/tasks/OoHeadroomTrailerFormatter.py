"""Formats 1-line live OO headroom READ trailers and monolith INTERFACE tags."""

import ast
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from .OoGranularityVerifier import OoGranularityVerifier
from .SymbolPatchApplier import SymbolPatchApplier
from .TestMethodAnchorVerifier import TestMethodAnchorVerifier
from .WorkspacePaths import WorkspacePaths


class OoHeadroomTrailerFormatter:
    """Computes live OoGranularityVerifier READ trailers and monolith ceilings."""

    CODE_EXTS = (".py", ".js", ".mjs", ".cjs")

    @classmethod
    def supportsCodePath(cls, path_or_rel: Path | str) -> bool:
        """Return True when path_or_rel targets a Python or JavaScript file."""
        clean = str(path_or_rel or "").split("#", 1)[0].strip().lower()
        return clean.endswith(cls.CODE_EXTS)

    @staticmethod
    def resolvePathsFromTarget(
        norm_rel: str,
        target_path: Optional[Path] = None,
        paths: Optional[WorkspacePaths] = None,
    ) -> Optional[WorkspacePaths]:
        """Resolve WorkspacePaths from explicit paths or target_path parents."""
        if paths is not None:
            return paths
        if target_path is None:
            return None
        clean_rel = str(norm_rel or "").strip().strip("/")
        depth = len([seg for seg in clean_rel.split("/") if seg])
        if depth <= 0:
            return None
        resolved = target_path.resolve()
        parents = resolved.parents
        if depth - 1 >= len(parents):
            return None
        return WorkspacePaths(projects_root=parents[depth - 1])

    @staticmethod
    def _make_cap_resolver(paths: WorkspacePaths) -> Any:
        """Instantiate ProjectLocalCapResolver lazily to prevent import cycles."""
        from .ProjectLocalCapResolver import ProjectLocalCapResolver

        return ProjectLocalCapResolver(paths)

    @staticmethod
    def _scan_python_symbols(
        norm_source: str,
    ) -> Tuple[int, int, str, int]:
        """Return (max_class_lines, max_pub_methods, max_fn_label, max_fn_lines)."""
        try:
            tree = ast.parse(norm_source)
        except SyntaxError:
            return 0, 0, "none", 0
        max_cls_ln = 0
        max_pub = 0
        best_fn_lbl = "none"
        best_fn_ln = 0
        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                end_c = int(getattr(node, "end_lineno", node.lineno) or node.lineno)
                max_cls_ln = max(max_cls_ln, end_c - int(node.lineno) + 1)
                pub_cnt = 0
                for item in node.body:
                    if not isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        continue
                    end_m = int(getattr(item, "end_lineno", item.lineno) or item.lineno)
                    m_ln = end_m - int(item.lineno) + 1
                    if m_ln > best_fn_ln:
                        best_fn_ln = m_ln
                        best_fn_lbl = f"{node.name}.{item.name}"
                    if not item.name.startswith("_") and not OoGranularityVerifier._is_property_method(item):
                        pub_cnt += 1
                max_pub = max(max_pub, pub_cnt)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                end_f = int(getattr(node, "end_lineno", node.lineno) or node.lineno)
                f_ln = end_f - int(node.lineno) + 1
                if f_ln > best_fn_ln:
                    best_fn_ln = f_ln
                    best_fn_lbl = node.name
        return max_cls_ln, max_pub, best_fn_lbl, best_fn_ln

    @staticmethod
    def _scan_js_symbols(
        norm_source: str, suffix: str
    ) -> Tuple[int, int, str, int]:
        """Return (max_class_lines, max_pub_methods, max_fn_label, max_fn_lines)."""
        spans, err = SymbolPatchApplier.index_symbols(norm_source, suffix)
        if spans is None or err is not None:
            return 0, 0, "none", 0
        max_cls_ln = 0
        pub_by_cls: Dict[str, int] = {}
        best_fn_lbl = "none"
        best_fn_ln = 0
        for sp in spans:
            sp_ln = int(sp.end_line) - int(sp.start_line) + 1
            if sp.kind == "class":
                max_cls_ln = max(max_cls_ln, sp_ln)
                pub_by_cls.setdefault(sp.name, 0)
            elif sp.kind in ("method", "function"):
                lbl = f"{sp.parent_class}.{sp.name}" if sp.parent_class else sp.name
                if sp_ln > best_fn_ln:
                    best_fn_ln = sp_ln
                    best_fn_lbl = lbl
                if sp.kind == "method" and sp.parent_class and sp.name != "constructor" and not sp.name.startswith("_"):
                    head = norm_source[sp.start_char : min(len(norm_source), sp.start_char + 120)].lstrip()
                    if not head.startswith(("get ", "set ", "static get ", "static set ")):
                        pub_by_cls[sp.parent_class] = pub_by_cls.get(sp.parent_class, 0) + 1
        max_pub = max(pub_by_cls.values(), default=0)
        return max_cls_ln, max_pub, best_fn_lbl, best_fn_ln

    @classmethod
    def inspectMetrics(
        cls,
        norm_rel: str,
        source_text: str,
        paths: Optional[WorkspacePaths] = None,
    ) -> Optional[Dict[str, Any]]:
        """Inspect live OO line, monolith, method-count, and method-span bounds."""
        clean_rel = str(norm_rel or "").strip().replace("\\", "/").lstrip("./")
        if not cls.supportsCodePath(clean_rel):
            return None
        norm = str(source_text or "").replace("\r\n", "\n").replace("\r", "\n")
        n_lines = OoGranularityVerifier._count_lines(norm)
        base_lines = OoGranularityVerifier.LEGACY_MONOLITH_BASELINES.get(clean_rel)
        allow = OoGranularityVerifier.DEFAULT_MONOLITH_GROWTH_ALLOWANCE
        def_line_cap = OoGranularityVerifier.DEFAULT_MAX_CLASS_LINES
        def_meth_cap = OoGranularityVerifier.MAX_METHOD_LINES
        pub_cap = OoGranularityVerifier.DEFAULT_MAX_PUBLIC_METHODS

        is_frozen = bool(
            (base_lines is not None and (base_lines > def_line_cap or n_lines >= def_line_cap))
            or n_lines >= def_line_cap
        )
        oo_tier = "frozen_monolith" if is_frozen else "deep_module"
        line_cap = (base_lines + allow) if base_lines is not None else def_line_cap
        meth_cap = def_meth_cap
        is_prod = not TestMethodAnchorVerifier.is_test_file_path(clean_rel)

        if paths is not None and is_prod:
            resolver = cls._make_cap_resolver(paths)
            proj = clean_rel.split("/", 1)[0] if "/" in clean_rel else ""
            proj_caps = resolver.resolveProjectCaps(proj) if proj else {}
            bounds = resolver.resolveFileBounds(
                clean_rel, oo_tier, is_prod, line_cap, meth_cap
            )
            if isinstance(bounds.get("line_ceiling"), int):
                line_cap = int(bounds["line_ceiling"])
            if isinstance(bounds.get("method_line_ceiling"), int):
                meth_cap = int(bounds["method_line_ceiling"])
            if isinstance(proj_caps.get("public_method_cap"), int):
                pub_cap = min(pub_cap, int(proj_caps["public_method_cap"]))
            if not is_frozen and n_lines >= line_cap:
                is_frozen = True
                oo_tier = "frozen_monolith"

        sfx = Path(clean_rel).suffix.lower()
        if sfx == ".py":
            cls_ln, pub_cnt, fn_lbl, fn_ln = cls._scan_python_symbols(norm)
        else:
            cls_ln, pub_cnt, fn_lbl, fn_ln = cls._scan_js_symbols(norm, sfx)

        headroom = 0 if is_frozen else max(0, line_cap - n_lines)
        ratchet_cap = (base_lines + allow) if base_lines is not None else line_cap
        return {
            "rel_path": clean_rel,
            "lines": n_lines,
            "oo_tier": oo_tier,
            "is_frozen_monolith": is_frozen,
            "line_ceiling": line_cap,
            "monolith_baseline": base_lines,
            "monolith_ratchet_ceiling": ratchet_cap,
            "headroom_lines": headroom,
            "max_class_lines": cls_ln,
            "public_methods": pub_cnt,
            "public_method_ceiling": pub_cap,
            "longest_method": fn_lbl,
            "longest_method_lines": fn_ln,
            "method_line_ceiling": meth_cap,
        }

    @classmethod
    def formatReadTrailer(
        cls,
        norm_rel: str,
        source_text: str,
        paths: Optional[WorkspacePaths] = None,
    ) -> Optional[str]:
        """Format a 1-line live OoGranularityVerifier headroom trailer."""
        meta = cls.inspectMetrics(norm_rel, source_text, paths=paths)
        if meta is None:
            return None
        lines = meta["lines"]
        cap = meta["line_ceiling"]
        if meta["is_frozen_monolith"]:
            r_cap = meta["monolith_ratchet_ceiling"]
            line_seg = f"FROZEN MONOLITH {lines}L (0 net growth; ratchet <= {r_cap}L)"
        else:
            rem = meta["headroom_lines"]
            line_seg = f"{lines}/{cap}L (+{rem}L headroom)"
        pub_seg = f"pub {meta['public_methods']}/{meta['public_method_ceiling']}m"
        fn_ln = meta["longest_method_lines"]
        fn_cap = meta["method_line_ceiling"]
        fn_seg = (
            f"max fn {fn_ln}/{fn_cap}L ({meta['longest_method']})"
            if fn_ln > 0
            else f"max fn 0/{fn_cap}L"
        )
        return f"[OO-TRAILER: {meta['rel_path']} | {line_seg} | {pub_seg} | {fn_seg}]"

    @classmethod
    def augmentReadEntry(
        cls,
        norm_rel: str,
        target_path: Path,
        source_text: str,
        entry: Dict[str, Any],
        section_text: str,
        paths: Optional[WorkspacePaths] = None,
    ) -> str:
        """Stamp oo_headroom_trailer onto entry and append 1-line trailer."""
        eff_paths = cls.resolvePathsFromTarget(norm_rel, target_path, paths)
        trailer = cls.formatReadTrailer(norm_rel, source_text, paths=eff_paths)
        if not trailer:
            return section_text
        entry["oo_headroom_trailer"] = trailer
        if "[OO-TRAILER:" in section_text:
            return section_text
        return f"{section_text.rstrip()}\n{trailer}"

    @classmethod
    def formatInterfaceMonolithSuffix(
        cls,
        norm_rel: str,
        n_lines: int,
        projects_root: Optional[Path] = None,
        slim: bool = False,
    ) -> str:
        """Return zero-backtick frozen monolith ceiling suffix for INTERFACE.md."""
        if slim:
            return ""
        clean_rel = str(norm_rel or "").strip().replace("\\", "/").lstrip("./")
        if not cls.supportsCodePath(clean_rel):
            return ""
        parts = Path(clean_rel).parts
        if len(parts) >= 6 and parts[1] == "lib" and parts[3] == "mxy" and parts[4] != parts[0]:
            return ""
        def_cap = OoGranularityVerifier.DEFAULT_MAX_CLASS_LINES
        allow = OoGranularityVerifier.DEFAULT_MONOLITH_GROWTH_ALLOWANCE
        base = OoGranularityVerifier.LEGACY_MONOLITH_BASELINES.get(clean_rel)
        if base is not None and (base > def_cap or n_lines > def_cap):
            r_cap = base + allow
            return f" | Frozen Monolith: 0 net growth (ratchet <= {r_cap}L)"
        eff_cap = def_cap
        if n_lines >= 80 and projects_root is not None and "/" in clean_rel:
            proj = clean_rel.split("/", 1)[0]
            resolver = cls._make_cap_resolver(WorkspacePaths(projects_root=projects_root))
            p_caps = resolver.resolveProjectCaps(proj)
            for key in ("file_line_cap", "class_line_cap"):
                val = p_caps.get(key)
                if isinstance(val, int) and val < eff_cap:
                    eff_cap = val
        if n_lines > eff_cap:
            return f" | Frozen Monolith: 0 net growth (ceiling {eff_cap}L)"
        return ""
