"""Mtime-cached 1-line AST collaborator contract cards and import-cycle detector."""

from __future__ import annotations

import ast
import re
import threading
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from .ReadCollaboratorTrailer import ReadCollaboratorTrailer
from .WorkspacePaths import WorkspacePaths

_WMC_DOTTED_RE = re.compile(r"\bwmc\.([a-z][a-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+)\b")
_PY_PATH_RE = re.compile(r"\b([a-z][a-z0-9_]*/lib/python/mxy/[A-Za-z0-9_./-]+\.py)\b")
_PASCAL_RE = re.compile(r"\b([A-Z][a-zA-Z0-9]{2,})\b")
_INIT_PKG_EXPORTS = "PackageExports"


class CollaboratorAstCardBuilder:
    """Builds mtime-cached 1-line AST cards and intra-package cycle warnings."""

    CYCLE_WARNING_CODE = "INTRA_PACKAGE_IMPORT_CYCLE_RISK"
    MAX_CARDS = 12
    MAX_CONSTS = 6
    MAX_METHODS = 10
    MAX_CARD_CHARS = 320
    _CACHE_LOCK = threading.Lock()
    _CARD_CACHE: Dict[Tuple[str, int, int], Dict[str, Any]] = {}
    _PKG_EXPORTS_CACHE: Dict[Tuple[str, int, int], bool] = {}
    _STEM_INDEX_CACHE: Dict[Tuple[str, str], Tuple[int, Dict[str, List[str]]]] = {}

    def __init__(self, paths: WorkspacePaths) -> None:
        """Bind WorkspacePaths for intra-project collaborator AST inspection."""
        self.paths = paths

    @classmethod
    def clear_cache(cls) -> None:
        """Clear all mtime-keyed AST card, PackageExports, and stem index caches."""
        with cls._CACHE_LOCK:
            cls._CARD_CACHE.clear()
            cls._PKG_EXPORTS_CACHE.clear()
            cls._STEM_INDEX_CACHE.clear()

    @staticmethod
    def _clean_text(text: str) -> str:
        """Strip backticks and collapse whitespace into single spaces."""
        return re.sub(r"\s+", " ", str(text or "").replace("`", "")).strip()

    @staticmethod
    def _format_default(node: Optional[ast.AST]) -> str:
        """Format simple AST default constants concisely without backticks."""
        if node is None:
            return ""
        if isinstance(node, ast.Constant):
            val = node.value
            if isinstance(val, str):
                if len(val) > 16 or "`" in val:
                    return "=..."
                return f"={val!r}"
            if isinstance(val, (int, float, bool)) or val is None:
                return f"={val!r}"
        if isinstance(node, (ast.Tuple, ast.List)) and not node.elts:
            return "=()" if isinstance(node, ast.Tuple) else "=[]"
        return "=..."

    @classmethod
    def _format_fn_sig(cls, fn_node: ast.AST, is_method: bool) -> str:
        """Format a function or method signature tagging self, cls, or staticmethod."""
        assert isinstance(fn_node, (ast.FunctionDef, ast.AsyncFunctionDef))
        decs = {
            d.id if isinstance(d, ast.Name) else (d.attr if isinstance(d, ast.Attribute) else "")
            for d in fn_node.decorator_list
        }
        prefix = ""
        if is_method:
            if "classmethod" in decs:
                prefix = "@classmethod "
            elif "staticmethod" in decs:
                prefix = "@staticmethod "
            elif "property" in decs:
                prefix = "@property "
        args = fn_node.args
        pos_all = list(args.posonlyargs) + list(args.args)
        pad = len(pos_all) - len(args.defaults)
        parts: List[str] = []
        for idx, arg in enumerate(pos_all):
            d_idx = idx - pad
            d_txt = cls._format_default(args.defaults[d_idx]) if d_idx >= 0 else ""
            parts.append(f"{arg.arg}{d_txt}")
        if args.vararg:
            parts.append(f"*{args.vararg.arg}")
        elif args.kwonlyargs:
            parts.append("*")
        for kw_a, kw_d in zip(args.kwonlyargs, args.kw_defaults):
            parts.append(f"{kw_a.arg}{cls._format_default(kw_d)}")
        if args.kwarg:
            parts.append(f"**{args.kwarg.arg}")
        return f"{prefix}{fn_node.name}({', '.join(parts)})"

    @classmethod
    def _extract_class_constants(cls, cls_node: ast.ClassDef) -> List[str]:
        """Extract non-private class-body constants with concise scalar values."""
        consts: List[str] = []
        seen: Set[str] = set()
        for stmt in cls_node.body:
            names_val: List[Tuple[str, Optional[ast.AST]]] = []
            if isinstance(stmt, ast.Assign):
                for tgt in stmt.targets:
                    if isinstance(tgt, ast.Name):
                        names_val.append((tgt.id, stmt.value))
            elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                names_val.append((stmt.target.id, stmt.value))
            for name, val_node in names_val:
                if name.startswith("_") or name in seen:
                    continue
                seen.add(name)
                val_suffix = cls._format_default(val_node)
                consts.append(f"{name}{val_suffix}" if val_suffix and val_suffix != "=..." else name)
        return consts

    @classmethod
    def _build_card_from_source(cls, rel_path: str, source_text: str) -> Optional[Dict[str, Any]]:
        """Parse Python source into a compact 1-line AST collaborator contract card."""
        try:
            tree = ast.parse(source_text)
        except SyntaxError:
            return None
        norm = source_text.replace("\r\n", "\n").replace("\r", "\n")
        n_lines = norm.count("\n") if norm.endswith("\n") else (norm.count("\n") + 1 if norm else 0)
        classes: List[str] = []
        consts: List[str] = []
        sigs: List[str] = []
        for node in tree.body:
            if isinstance(node, ast.ClassDef) and not node.name.startswith("_"):
                classes.append(node.name)
                consts.extend(cls._extract_class_constants(node))
                for item in node.body:
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        if item.name == "__init__" or not item.name.startswith("_"):
                            sigs.append(cls._format_fn_sig(item, is_method=True))
        if not classes:
            for node in tree.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not node.name.startswith("_"):
                    sigs.append(cls._format_fn_sig(node, is_method=False))
        if not classes and not sigs:
            return None
        shown_c = consts[: cls.MAX_CONSTS]
        c_extra = f", +{len(consts) - len(shown_c)}" if len(consts) > len(shown_c) else ""
        shown_s = sigs[: cls.MAX_METHODS]
        s_extra = f"; +{len(sigs) - len(shown_s)} more" if len(sigs) > len(shown_s) else ""
        label = ", ".join(classes[:2]) if classes else Path(rel_path).stem
        body_parts: List[str] = []
        if shown_c:
            body_parts.append(f"consts=[{', '.join(shown_c)}{c_extra}]")
        if shown_s:
            body_parts.append("; ".join(shown_s) + s_extra)
        detail = "; ".join(body_parts) if body_parts else "class only"
        raw_line = cls._clean_text(f"{rel_path} ({label}, {n_lines}L): {detail}")
        if len(raw_line) > cls.MAX_CARD_CHARS:
            raw_line = raw_line[: cls.MAX_CARD_CHARS - 3].rstrip() + "..."
        return {
            "rel_path": rel_path,
            "line_count": n_lines,
            "classes": classes,
            "constants": consts,
            "signatures": sigs,
            "card_line": raw_line,
        }

    @classmethod
    def summarize_file_card(cls, paths: WorkspacePaths, rel_path: str) -> Optional[Dict[str, Any]]:
        """Return mtime-cached 1-line AST contract card dict for a workspace .py file."""
        clean_rel = str(rel_path or "").strip().replace("\\", "/").lstrip("./")
        if not clean_rel.endswith(".py"):
            return None
        abs_p = (paths.projects_root / clean_rel).resolve()
        try:
            abs_p.relative_to(paths.projects_root.resolve())
            st = abs_p.stat()
        except (OSError, ValueError):
            return None
        if not abs_p.is_file() or abs_p.is_symlink():
            return None
        c_key = (str(abs_p), int(st.st_mtime_ns), int(st.st_size))
        with cls._CACHE_LOCK:
            hit = cls._CARD_CACHE.get(c_key)
        if hit is not None:
            return dict(hit)
        try:
            src = abs_p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None
        card = cls._build_card_from_source(clean_rel, src)
        if card is not None:
            with cls._CACHE_LOCK:
                cls._CARD_CACHE[c_key] = dict(card)
        return card

    def _project_stem_index(self, proj: str) -> Dict[str, List[str]]:
        """Return mtime-cached {ClassStem: [rel_path, ...]} index under proj/lib/python/mxy/proj."""
        pkg_root = self.paths.projects_root / proj / "lib" / "python" / "mxy" / proj
        if not pkg_root.is_dir():
            return {}
        try:
            dir_mtime = int(pkg_root.stat().st_mtime_ns)
        except OSError:
            return {}
        c_key = (str(self.paths.projects_root.resolve()), proj)
        with self._CACHE_LOCK:
            hit = self._STEM_INDEX_CACHE.get(c_key)
        if hit is not None and hit[0] == dir_mtime:
            return hit[1]
        index: Dict[str, List[str]] = {}
        for py_p in sorted(pkg_root.rglob("*.py")):
            if py_p.name == "__init__.py" or "__pycache__" in py_p.parts or py_p.is_symlink():
                continue
            rel = self.paths.format_rel(py_p)
            index.setdefault(py_p.stem, []).append(rel)
        with self._CACHE_LOCK:
            self._STEM_INDEX_CACHE[c_key] = (dir_mtime, index)
        return index

    @staticmethod
    def _is_intra_project_wmc_py(rel_path: str, allowed_projects: Set[str]) -> bool:
        """Return True when rel_path is a non-init wmc Python module in allowed_projects."""
        norm = str(rel_path or "").strip().replace("\\", "/").lstrip("./")
        if not norm.endswith(".py") or norm.endswith("/__init__.py") or "/tests/" in f"/{norm}":
            return False
        parts = norm.split("/")
        return len(parts) >= 5 and parts[0] in allowed_projects and parts[1:4] == ["lib", "python", "mxy"]

    def discover_unhydrated_collaborators(
        self,
        target_files: Sequence[str],
        batch_prompt: str = "",
        active_kv_files: Optional[Sequence[str]] = None,
    ) -> List[str]:
        """Discover unhydrated direct sibling and intra-project wmc modules."""
        hydrated = {
            str(p or "").strip().replace("\\", "/").lstrip("./").lower()
            for p in list(target_files) + list(active_kv_files or ())
            if str(p or "").strip()
        }
        target_projs: Set[str] = set()
        target_dirs: List[Path] = []
        candidates: List[str] = []
        seen: Set[str] = set()

        def _add(rel_cand: str) -> None:
            norm = str(rel_cand or "").strip().replace("\\", "/").lstrip("./")
            low = norm.lower()
            if not norm or low in hydrated or low in seen:
                return
            if not self._is_intra_project_wmc_py(norm, target_projs):
                return
            abs_p = self.paths.projects_root / norm
            if abs_p.is_file() and not abs_p.is_symlink():
                seen.add(low)
                candidates.append(norm)

        for raw_rel in target_files:
            norm_t = str(raw_rel or "").strip().replace("\\", "/").lstrip("./")
            if "/" in norm_t:
                target_projs.add(norm_t.split("/", 1)[0])
        for raw_rel in target_files:
            norm_t = str(raw_rel or "").strip().replace("\\", "/").lstrip("./")
            abs_t = self.paths.projects_root / norm_t
            if not abs_t.is_file() or abs_t.suffix.lower() != ".py":
                continue
            if abs_t.parent not in target_dirs:
                target_dirs.append(abs_t.parent)
            for imp_rel, _lines in ReadCollaboratorTrailer.extract_local_imports(
                self.paths, norm_t, abs_t
            ):
                _add(imp_rel)

        prompt_txt = str(batch_prompt or "")
        if prompt_txt:
            for m in _PY_PATH_RE.finditer(prompt_txt):
                _add(m.group(1))
            for m in _WMC_DOTTED_RE.finditer(prompt_txt):
                parts = m.group(1).split(".")
                proj = parts[0]
                if proj in target_projs and len(parts) >= 2:
                    sub = "/".join(parts)
                    _add(f"{proj}/lib/python/mxy/{sub}.py")
            stems_found = list(dict.fromkeys(_PASCAL_RE.findall(prompt_txt)))
            for stem in stems_found:
                for t_dir in target_dirs:
                    sib = t_dir / f"{stem}.py"
                    if sib.is_file():
                        _add(self.paths.format_rel(sib))
                for proj in sorted(target_projs):
                    for rel_match in self._project_stem_index(proj).get(stem, ()):
                        _add(rel_match)
        return candidates

    def collect_cards(
        self,
        target_files: Sequence[str],
        batch_prompt: str = "",
        active_kv_files: Optional[Sequence[str]] = None,
        max_cards: int = MAX_CARDS,
    ) -> List[Dict[str, Any]]:
        """Collect up to max_cards mtime-cached 1-line AST collaborator cards."""
        cards: List[Dict[str, Any]] = []
        for rel in self.discover_unhydrated_collaborators(
            target_files, batch_prompt=batch_prompt, active_kv_files=active_kv_files
        ):
            if len(cards) >= max_cards:
                break
            card = self.summarize_file_card(self.paths, rel)
            if card is not None:
                cards.append(card)
        return cards

    @classmethod
    def _has_lazy_package_exports(cls, pkg_dir: Path) -> bool:
        """Return True when pkg_dir/__init__.py binds lazy PackageExports."""
        init_p = pkg_dir / "__init__.py"
        if not init_p.is_file() or init_p.is_symlink():
            return False
        try:
            st = init_p.stat()
        except OSError:
            return False
        c_key = (str(init_p.resolve()), int(st.st_mtime_ns), int(st.st_size))
        with cls._CACHE_LOCK:
            hit = cls._PKG_EXPORTS_CACHE.get(c_key)
        if hit is not None:
            return hit
        try:
            uses_lazy = _INIT_PKG_EXPORTS in init_p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            uses_lazy = False
        with cls._CACHE_LOCK:
            cls._PKG_EXPORTS_CACHE[c_key] = uses_lazy
        return uses_lazy

    def detect_import_cycles(
        self,
        target_files: Sequence[str],
        batch_prompt: str = "",
        active_kv_files: Optional[Sequence[str]] = None,
    ) -> List[Dict[str, Any]]:
        """Warn when a same-package sibling already imports an active target at top level."""
        _ = (batch_prompt, active_kv_files)
        warnings: List[Dict[str, Any]] = []
        seen_pairs: Set[Tuple[str, str]] = set()
        for raw_rel in target_files:
            norm_t = str(raw_rel or "").strip().replace("\\", "/").lstrip("./")
            if not norm_t.endswith(".py") or norm_t.endswith("/__init__.py") or "/tests/" in f"/{norm_t}":
                continue
            abs_t = (self.paths.projects_root / norm_t).resolve()
            if not abs_t.is_file() or abs_t.is_symlink():
                continue
            pkg_dir = abs_t.parent
            lazy_pkg = self._has_lazy_package_exports(pkg_dir)
            stem_bytes = abs_t.stem.encode("utf-8")
            for sib_p in sorted(pkg_dir.glob("*.py")):
                if sib_p.name == "__init__.py" or sib_p.resolve() == abs_t or sib_p.is_symlink():
                    continue
                try:
                    raw_bytes = sib_p.read_bytes()
                except OSError:
                    continue
                if stem_bytes not in raw_bytes:
                    continue
                top_imps = {
                    rel for rel, _ln in ReadCollaboratorTrailer.extract_top_level_py_imports(
                        self.paths, sib_p
                    )
                }
                if norm_t not in top_imps:
                    continue
                sib_rel = self.paths.format_rel(sib_p)
                pair = (norm_t, sib_rel)
                if pair in seen_pairs:
                    continue
                seen_pairs.add(pair)
                pkg_note = " under lazy PackageExports" if lazy_pkg else ""
                msg = (
                    f"{sib_rel} already imports {norm_t} at module top level{pkg_note}; "
                    f"do not add a top-level import of {sib_p.stem} in {abs_t.name} "
                    f"(use a method-local import or shared collaborator to avoid a circular import)."
                )
                warnings.append({
                    "code": self.CYCLE_WARNING_CODE,
                    "target_file": norm_t,
                    "sibling_file": sib_rel,
                    "lazy_package_exports": lazy_pkg,
                    "message": msg,
                })
        return warnings

    @classmethod
    def format_markdown(
        cls,
        cards: Sequence[Mapping[str, Any]],
        cycle_warnings: Sequence[Mapping[str, Any]] = (),
    ) -> str:
        """Render zero-backtick Markdown for collaborator AST cards and cycle warnings."""
        sections: List[str] = []
        if cards:
            lines = ["### Unhydrated Collaborator AST Cards"]
            for card in cards:
                line = cls._clean_text(str(card.get("card_line") or ""))
                if line:
                    lines.append(f"- {line}")
            if len(lines) > 1:
                sections.append("\n".join(lines))
        if cycle_warnings:
            lines = ["### Intra-Package Import Cycle Warnings"]
            for warn in cycle_warnings:
                msg = cls._clean_text(str(warn.get("message") or ""))
                if msg:
                    lines.append(f"- [{warn.get('code', cls.CYCLE_WARNING_CODE)}] {msg}")
            if len(lines) > 1:
                sections.append("\n".join(lines))
        return "\n\n".join(sections)

    def inspect_collaborators(
        self,
        target_files: Sequence[str],
        batch_prompt: str = "",
        active_kv_files: Optional[Sequence[str]] = None,
    ) -> Dict[str, Any]:
        """Collect unhydrated collaborator AST cards, cycle warnings, and Markdown."""
        cards = self.collect_cards(
            target_files, batch_prompt=batch_prompt, active_kv_files=active_kv_files
        )
        cycles = self.detect_import_cycles(
            target_files, batch_prompt=batch_prompt, active_kv_files=active_kv_files
        )
        return {
            "collaborator_cards": cards,
            "import_cycle_warnings": cycles,
            "markdown": self.format_markdown(cards, cycles),
        }
