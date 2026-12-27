"""Scans project.json and Python/JS audit suites for local AST and subpackage caps."""

import ast
import json
import re
import threading
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from .OoGranularityVerifier import OoGranularityVerifier
from .WorkspacePaths import WorkspacePaths

_CLASS_CAP_NAMES = frozenset({
    "max_class_lines", "maxclasslines", "class_line_cap", "class_line_ceiling",
    "max_classdef_lines", "maxclassdeflines",
})
_FILE_CAP_NAMES = frozenset({
    "max_file_lines", "maxfilelines", "file_line_cap", "file_line_ceiling",
    "max_module_lines", "maxmodulelines", "max_lines", "maxlines",
})
_METHOD_LINE_NAMES = frozenset({
    "max_method_lines", "maxmethodlines", "method_line_cap", "method_line_ceiling",
    "max_function_lines", "maxfunctionlines",
})
_PUB_METHOD_NAMES = frozenset({
    "max_public_methods", "maxpublicmethods", "public_method_cap", "publicmethodcap",
})
_SUBPKG_FILE_NAMES = frozenset({
    "max_subpackage_files", "maxsubpackagefiles", "max_files_per_subpackage",
    "maxfilespersubpackage", "max_package_files", "maxpackagefiles",
    "subpackage_file_cap", "subpackagefilecap", "max_modules_per_package",
    "maxmodulesperpackage",
})
_SERIALIZED_FN_NAMES = frozenset({
    "max_serialized_fn_lines", "maxserializedfnlines", "max_stage_lines",
    "maxstagelines", "max_stage_fn_lines", "maxstagefnlines",
    "serialized_fn_line_cap", "serializedfnlinecap", "max_install_stage_lines",
    "maxinstallstagelines",
})
_AUDIT_NESTED_KEYS = ("oo", "granularity", "style", "limits", "caps", "audit")
_JS_CONST_RE = re.compile(
    r"\b(?:const|let|var|static\s+get)\s+([A-Za-z_][A-Za-z0-9_]*)\s*(?:\(\)\s*\{\s*return\s+|=)\s*(\d+)\b"
)
_JS_STAGE_BOUND_RE = re.compile(
    r"(?:_install\w*Stage|getMainWorldBootstraps|serialized)[^\n]{0,80}(?:<=|<=?\s*|at\s+most\s+|max\w*\s*[:=]\s*)(\d{2,3})\b",
    re.IGNORECASE,
)


class ProjectSubpackageCapScanner:
    """Discovers project-local AST/JS caps and audits live subpackage file counts."""

    SUBPACKAGE_WARN_CODE = "SUBPACKAGE_FILE_CAP_WARNING"
    SUBPACKAGE_EXCEED_CODE = "SUBPACKAGE_FILE_CAP_EXCEEDED"
    _CACHE_LOCK = threading.Lock()
    _CAP_CACHE: Dict[Tuple[str, str], Tuple[Tuple[Tuple[str, int], ...], Dict[str, Optional[int]]]] = {}

    def __init__(self, paths: WorkspacePaths) -> None:
        """Bind WorkspacePaths for manifest, audit suite, and subpackage scans."""
        self.paths = paths

    @classmethod
    def clearCache(cls) -> None:
        """Clear cached per-project cap discovery snapshots."""
        with cls._CACHE_LOCK:
            cls._CAP_CACHE.clear()

    @staticmethod
    def _emptyCaps() -> Dict[str, Optional[int]]:
        return {
            "class_line_cap": None,
            "file_line_cap": None,
            "method_line_cap": None,
            "public_method_cap": None,
            "subpackage_file_cap": None,
            "serialized_fn_line_cap": None,
            "binding_line_cap": None,
        }

    @staticmethod
    def _mergeMin(dest: Dict[str, Optional[int]], key: str, raw_val: Any, lo: int, hi: int) -> None:
        if isinstance(raw_val, bool) or not isinstance(raw_val, int):
            return
        if lo <= raw_val <= hi:
            prev = dest.get(key)
            dest[key] = raw_val if prev is None else min(prev, raw_val)

    @classmethod
    def _applyKeyedValue(cls, dest: Dict[str, Optional[int]], raw_key: str, val: Any) -> None:
        norm_k = re.sub(r"[^a-z0-9_]", "", str(raw_key or "").strip().lower())
        plain_k = norm_k.replace("_", "")
        if norm_k in _CLASS_CAP_NAMES or plain_k in _CLASS_CAP_NAMES:
            cls._mergeMin(dest, "class_line_cap", val, 80, OoGranularityVerifier.DEFAULT_MAX_CLASS_LINES)
        elif norm_k in _FILE_CAP_NAMES or plain_k in _FILE_CAP_NAMES:
            cls._mergeMin(dest, "file_line_cap", val, 80, OoGranularityVerifier.DEFAULT_MAX_CLASS_LINES)
        elif norm_k in _METHOD_LINE_NAMES or plain_k in _METHOD_LINE_NAMES:
            cls._mergeMin(dest, "method_line_cap", val, 15, OoGranularityVerifier.MAX_METHOD_LINES)
        elif norm_k in _PUB_METHOD_NAMES or plain_k in _PUB_METHOD_NAMES:
            cls._mergeMin(dest, "public_method_cap", val, 2, OoGranularityVerifier.DEFAULT_MAX_PUBLIC_METHODS)
        elif norm_k in _SUBPKG_FILE_NAMES or plain_k in _SUBPKG_FILE_NAMES:
            cls._mergeMin(dest, "subpackage_file_cap", val, 2, 25)
        elif norm_k in _SERIALIZED_FN_NAMES or plain_k in _SERIALIZED_FN_NAMES:
            cls._mergeMin(dest, "serialized_fn_line_cap", val, 20, OoGranularityVerifier.MAX_METHOD_LINES)

    @classmethod
    def _scanManifestDict(cls, raw_obj: Mapping[str, Any], dest: Dict[str, Optional[int]]) -> None:
        for k, v in raw_obj.items():
            cls._applyKeyedValue(dest, k, v)
        for sub_k in _AUDIT_NESTED_KEYS:
            sub = raw_obj.get(sub_k)
            if isinstance(sub, Mapping):
                for k, v in sub.items():
                    cls._applyKeyedValue(dest, k, v)

    @staticmethod
    def _discoverAuditFiles(proj_root: Path, proj_name: str = "") -> List[Path]:
        candidates: List[Path] = []
        seen: Set[Path] = set()
        patterns = (
            ("tests/python", "*Audit*.py"),
            ("tests/python", "*Granularity*.py"),
            ("tests/python", "*Package*.py"),
            ("lib/python", "*Audit*.py"),
            ("lib/python", "*Verifier*.py"),
            ("bin", "check_*.py"),
            ("tests/javascript", "*Audit*.js"),
            ("tests/javascript", "*Granularity*.js"),
            ("tests/javascript", "*Stage*.js"),
            ("tests/javascript", "*Bootstrap*.js"),
            ("tests/javascript", "*Runtime*.js"),
            ("tests/javascript", "*Kernel*.js"),
            ("bin", "check_*.js"),
        )
        for rel_dir, glob_pat in patterns:
            base = proj_root / rel_dir
            if not base.is_dir():
                continue
            for fp in sorted(base.rglob(glob_pat)):
                if fp.is_file() and "__pycache__" not in fp.parts and fp not in seen:
                    if proj_name == "tasks" and fp.name == "OoGranularityVerifier.py":
                        continue
                    seen.add(fp)
                    candidates.append(fp)
        return candidates[:24]

    @staticmethod
    def _extractIntConst(node: Optional[ast.AST]) -> Optional[int]:
        if isinstance(node, ast.Constant) and isinstance(node.value, int) and not isinstance(node.value, bool):
            return int(node.value)
        return None

    @classmethod
    def _scanPyAuditAst(cls, source_text: str, dest: Dict[str, Optional[int]]) -> None:
        try:
            tree = ast.parse(source_text)
        except SyntaxError:
            return
        scopes: List[Sequence[ast.stmt]] = [tree.body]
        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                scopes.append(node.body)
        for body in scopes:
            for stmt in body:
                if isinstance(stmt, ast.Assign):
                    val = cls._extractIntConst(stmt.value)
                    if val is not None:
                        for tgt in stmt.targets:
                            if isinstance(tgt, ast.Name):
                                cls._applyKeyedValue(dest, tgt.id, val)
                elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                    val = cls._extractIntConst(stmt.value)
                    if val is not None:
                        cls._applyKeyedValue(dest, stmt.target.id, val)
                elif isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    args = stmt.args
                    pos_names = [a.arg for a in args.args]
                    pad = len(pos_names) - len(args.defaults)
                    for a_nm, d_node in zip(pos_names[max(0, pad):], args.defaults):
                        val = cls._extractIntConst(d_node)
                        if val is not None:
                            cls._applyKeyedValue(dest, a_nm, val)
                    for kw_arg, kw_def in zip(args.kwonlyargs, args.kw_defaults):
                        val = cls._extractIntConst(kw_def)
                        if val is not None:
                            cls._applyKeyedValue(dest, kw_arg.arg, val)

    @classmethod
    def _scanJsAuditSource(cls, source_text: str, dest: Dict[str, Optional[int]]) -> None:
        for m in _JS_CONST_RE.finditer(source_text):
            cls._applyKeyedValue(dest, m.group(1), int(m.group(2)))
        for m in _JS_STAGE_BOUND_RE.finditer(source_text):
            cls._mergeMin(
                dest,
                "serialized_fn_line_cap",
                int(m.group(1)),
                20,
                OoGranularityVerifier.MAX_METHOD_LINES,
            )

    def resolveProjectCaps(self, project_name: str) -> Dict[str, Optional[int]]:
        """Discover stricter project-local class, file, method, subpackage, and JS caps."""
        proj = str(project_name or "").strip()
        empty = self._emptyCaps()
        proj_root = self.paths.projects_root / proj if proj else None
        if proj_root is None or not proj_root.is_dir():
            return empty

        manifest_p = proj_root / "project.json"
        audit_files = self._discoverAuditFiles(proj_root, proj_name=proj)
        tracked = ([manifest_p] if manifest_p.is_file() else []) + audit_files
        stamp = tuple((str(p), int(p.stat().st_mtime_ns)) for p in tracked if p.is_file())
        cache_key = (str(self.paths.projects_root), proj)
        with self._CACHE_LOCK:
            cached = self._CAP_CACHE.get(cache_key)
            if cached and cached[0] == stamp:
                return dict(cached[1])

        caps = self._emptyCaps()
        if manifest_p.is_file():
            try:
                parsed = json.loads(manifest_p.read_text(encoding="utf-8"))
                if isinstance(parsed, Mapping):
                    self._scanManifestDict(parsed, caps)
            except (OSError, ValueError):
                pass
        for fp in audit_files:
            try:
                text = fp.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if fp.suffix.lower() == ".py":
                self._scanPyAuditAst(text, caps)
            else:
                self._scanJsAuditSource(text, caps)

        line_cands = [c for c in (caps["class_line_cap"], caps["file_line_cap"]) if c is not None]
        caps["binding_line_cap"] = min(line_cands) if line_cands else None
        with self._CACHE_LOCK:
            self._CAP_CACHE[cache_key] = (stamp, dict(caps))
        return caps

    @staticmethod
    def _isCountedSubpackageModule(path: Path) -> bool:
        return (
            path.is_file()
            and path.suffix.lower() == ".py"
            and path.name != "__init__.py"
            and not path.name.startswith(".")
        )

    def inspectSubpackageCounts(
        self,
        norm_rels: Sequence[str],
        proj_caps_by_proj: Optional[Mapping[str, Mapping[str, Optional[int]]]] = None,
    ) -> Dict[str, Any]:
        """Audit live and projected Python subpackage module counts against local caps."""
        pkg_targets: Dict[str, List[str]] = {}
        for raw_rel in norm_rels:
            rel = str(raw_rel or "").strip().lstrip("./")
            parts = Path(rel).parts
            if (
                len(parts) < 5
                or parts[1] != "lib"
                or parts[2] != "python"
                or parts[3] != "mxy"
                or not rel.endswith(".py")
                or parts[-1] == "__init__.py"
            ):
                continue
            pkg_rel = str(Path(rel).parent.as_posix())
            pkg_targets.setdefault(pkg_rel, []).append(rel)

        entries: List[Dict[str, Any]] = []
        by_file: Dict[str, Dict[str, Any]] = {}
        advisories: List[str] = []
        for pkg_rel in sorted(pkg_targets):
            proj = Path(pkg_rel).parts[0]
            caps = (
                dict(proj_caps_by_proj[proj])
                if (proj_caps_by_proj and proj in proj_caps_by_proj)
                else self.resolveProjectCaps(proj)
            )
            file_cap = caps.get("subpackage_file_cap")
            pkg_abs = self.paths.projects_root / pkg_rel
            existing_names = (
                {p.name for p in pkg_abs.iterdir() if self._isCountedSubpackageModule(p)}
                if pkg_abs.is_dir()
                else set()
            )
            new_names = {
                Path(rel).name
                for rel in pkg_targets[pkg_rel]
                if Path(rel).name not in existing_names
            }
            existing_cnt = len(existing_names)
            new_cnt = len(new_names)
            projected = existing_cnt + new_cnt
            headroom = (file_cap - projected) if isinstance(file_cap, int) else None
            over_cap = bool(isinstance(file_cap, int) and projected > file_cap)
            at_cap = bool(isinstance(file_cap, int) and projected == file_cap)
            rec = {
                "subpackage": pkg_rel,
                "project": proj,
                "existing_files": existing_cnt,
                "new_files": new_cnt,
                "projected_files": projected,
                "file_cap": file_cap,
                "headroom": headroom,
                "over_cap": over_cap,
                "at_cap": at_cap,
            }
            entries.append(rec)
            for rel in pkg_targets[pkg_rel]:
                by_file[rel] = rec
            if over_cap:
                advisories.append(
                    f"{self.SUBPACKAGE_EXCEED_CODE}: {pkg_rel} reaches {projected}/{file_cap} "
                    f"module files (+{new_cnt} new); partition into a cohesive subpackage."
                )
            elif at_cap:
                advisories.append(
                    f"{self.SUBPACKAGE_WARN_CODE}: {pkg_rel} is at {projected}/{file_cap} "
                    "module files; split into a subpackage before adding another module."
                )
        return {
            "subpackages": entries,
            "by_file": by_file,
            "advisories": advisories,
        }
