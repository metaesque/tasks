"""Sub-40ms pre-batch OO headroom, PATCH/FILE mode, and impacted-test inspector."""

"""Sub-40ms pre-batch OO headroom, PATCH/FILE mode, and impacted-test inspector."""

import ast
import re
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

_TODO_LIB = Path(__file__).resolve().parents[2]
_COMMON_LIB = Path(__file__).resolve().parents[5] / "core" / "lib" / "python"
for _p in (_TODO_LIB, _COMMON_LIB):
    if _p.is_dir() and str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from .AtomicFileStager import AtomicFileStager  # noqa: E402
from .BatchEntropyCalibrator import BatchEntropyCalibrator  # noqa: E402
from .BatchPromptSlicePlanner import BatchPromptSlicePlanner  # noqa: E402
from .BridgeConcurrencyCoordinator import BridgeConcurrencyCoordinator  # noqa: E402
from .ClassConstantAndImportIndexer import ClassConstantAndImportIndexer  # noqa: E402
from .CollaboratorAstCardBuilder import CollaboratorAstCardBuilder  # noqa: E402
from .IncrementalTestImpactResolver import IncrementalTestImpactResolver  # noqa: E402
from .OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from .PackHeadroomGuard import PackHeadroomGuard  # noqa: E402
from .PatchFormatRegistry import PatchFormatRegistry  # noqa: E402
from .PreflightContractFormatter import PreflightContractFormatter  # noqa: E402
from .PreflightReleaseAndSymbolGuard import PreflightReleaseAndSymbolGuard  # noqa: E402
from .ProjectLocalCapResolver import ProjectLocalCapResolver  # noqa: E402
from .SymbolPatchApplier import SymbolPatchApplier  # noqa: E402
from .WorkspacePaths import WorkspacePaths  # noqa: E402

_JS_FAST_METHOD_RE = re.compile(
    r"^[ \t]{2,4}(?:static[ \t]+)?(?:async[ \t]+)?([A-Za-z_$][\w$]*)[ \t]*\(", re.MULTILINE
)
_JS_SKIP_KEYWORDS = frozenset({"constructor", "if", "for", "while", "switch", "catch", "return"})


class BridgeBatchPreflightInspector:
    """Computes <40ms per-file OO headroom, >=12 KB PATCH mode, and reverse-import test impact."""

    PATCH_THRESHOLD_BYTES = 12 * 1024
    MAX_BATCH_FILES = 64
    _CACHE_LOCK = threading.Lock()
    _FILE_CACHE: Dict[str, Tuple[int, int, Dict[str, Any]]] = {}
    _IMPACT_CACHE: Dict[Tuple[Any, ...], Dict[str, Any]] = {}
    _CONTRACT_CACHE: Dict[str, Tuple[int, str]] = {}

    NEAR_CEILING_HEADROOM_LINES = 50
    NEAR_CEILING_WARNING = "NEAR_750L_CEILING_DELEGATE_ONLY"
    COLLABORATOR_EXTRACTION_MIN_LINES = 580
    COLLABORATOR_EXTRACTION_WARNING = "EXTRACT_COLLABORATOR_AT_580L"
    GENERIC_CALLER_SYMBOLS = frozenset({
        "apply", "build", "check", "clear", "close", "compute", "count", "create",
        "delete", "destroy", "dispose", "execute", "extract", "fetch", "filter",
        "format", "from_dict", "fromjson", "get", "handle", "has", "index", "init",
        "inspect", "install", "is_valid", "list", "load", "main", "match", "mount",
        "normalize", "open", "parse", "ping", "poll", "process", "read", "record",
        "refresh", "register", "release", "remove", "render", "reset", "resolve",
        "run", "save", "scan", "send", "set", "start", "status", "stop", "stream",
        "sync", "to_dict", "tojson", "toggle", "update", "upsert", "validate",
        "verify", "wait", "write",
    })
    MAX_REVERSE_CALLER_SNIPPETS = 8
    MAX_SNIPPET_CHARS = 140
    IIFE_ZERO_SYMBOLS_WARNING = "IIFE_ZERO_PATCH_SYMBOLS"
    DUPLICATE_ATTR_WARNING = "DUPLICATE_CLASS_ATTRIBUTE"
    STREAM_DROP_SPLIT_THRESHOLD = 2
    STREAM_DROP_MAX_KB = 15
    STREAM_DROP_ADVISORY_CODE = "CONSECUTIVE_STREAM_DROP_MICRO_BATCH_SPLIT"

    def __init__(self, paths: WorkspacePaths) -> None:
        """Bind WorkspacePaths, OO verifier, cap resolver, cards, and guards."""
        self.paths = paths
        self.oo_verifier = OoGranularityVerifier(paths.projects_root)
        self.patch_registry = PatchFormatRegistry()
        self.impact_resolver = IncrementalTestImpactResolver(paths.projects_root)
        self.cap_resolver = ProjectLocalCapResolver(paths)
        self.collab_builder = CollaboratorAstCardBuilder(paths)
        self.release_guard = PreflightReleaseAndSymbolGuard(paths)

    def infer_target_projects(
        self, rel_paths: Sequence[str], explicit_projects: Optional[Sequence[str]] = None
    ) -> List[str]:
        """Infer ordered formal testable project slugs from rel_paths."""
        root = self.paths.projects_root
        r_mtime = int(root.stat().st_mtime_ns) if root.is_dir() else 0
        c_key = ("formal", str(root))
        with self._CACHE_LOCK:
            hit = self._IMPACT_CACHE.get(c_key)
        if hit and hit.get("mt") == r_mtime:
            formal = hit["set"]
        else:
            formal = set(WorkspacePaths.discover_formal_projects(root))
            with self._CACHE_LOCK:
                self._IMPACT_CACHE[c_key] = {"mt": r_mtime, "set": formal}
        ordered: List[str] = []
        for item in list(rel_paths) + list(explicit_projects or ()):
            clean = str(item or "").strip().lstrip("./")
            if not clean:
                continue
            head = clean.split("/", 1)[0] if "/" in clean else ("tasks" if "." in clean else clean)
            mapped = "tasks" if head == "config" else head
            if mapped in formal and mapped not in ordered:
                ordered.append(mapped)
        return ordered

    @staticmethod
    def _count_py_method_breakdown(source_text: str) -> Tuple[int, int, int]:
        """Return (public, private, property) counts on largest Python class."""
        try:
            tree = ast.parse(source_text)
        except SyntaxError:
            return 0, 0, 0
        best = (0, 0, 0)
        for node in (n for n in tree.body if isinstance(n, ast.ClassDef)):
            pub = priv = prop = 0
            for item in (i for i in node.body if isinstance(i, (ast.FunctionDef, ast.AsyncFunctionDef))):
                if OoGranularityVerifier._is_property_method(item):
                    prop += 1
                elif item.name.startswith("_"):
                    priv += int(item.name != "__init__")
                else:
                    pub += 1
            if (pub, priv + prop) > (best[0], best[1] + best[2]):
                best = (pub, priv, prop)
        return best

    @classmethod
    def _count_py_public_methods(cls, source_text: str) -> int:
        """Return maximum public method count across top-level Python classes in source_text."""
        return cls._count_py_method_breakdown(source_text)[0]

    @staticmethod
    def _count_js_method_breakdown(norm_text: str, suffix: str, size_bytes: int) -> Tuple[int, int, int]:
        """Return (public_methods, private_methods, property_methods) across JS classes."""
        if size_bytes > 65536:
            pub = priv = 0
            for m in _JS_FAST_METHOD_RE.finditer(norm_text):
                nm = m.group(1)
                if nm in _JS_SKIP_KEYWORDS:
                    continue
                if nm.startswith("_"):
                    priv += 1
                else:
                    pub += 1
            prop = len(re.findall(r"^[ \t]{2,4}(?:static[ \t]+)?(?:get|set)[ \t]+[A-Za-z_$]", norm_text, re.MULTILINE))
            return pub, priv, prop
        spans, err = SymbolPatchApplier.index_symbols(norm_text, suffix)
        if spans is None or err is not None:
            return 0, 0, 0
        by_cls: Dict[str, List[int]] = {}
        for sp in spans:
            if sp.kind == "method" and sp.parent_class and sp.name != "constructor":
                stats = by_cls.setdefault(sp.parent_class, [0, 0, 0])
                head = norm_text[sp.start_char : min(len(norm_text), sp.start_char + 120)].lstrip()
                if head.startswith(("get ", "set ", "static get ", "static set ")):
                    stats[2] += 1
                elif sp.name.startswith("_"):
                    stats[1] += 1
                else:
                    stats[0] += 1
        if not by_cls:
            return 0, 0, 0
        top = max(by_cls.values(), key=lambda c: (c[0], c[1] + c[2]))
        return top[0], top[1], top[2]

    @classmethod
    def _count_js_public_methods(cls, norm_text: str, suffix: str, size_bytes: int) -> int:
        """Return maximum public method count across JS classes using exact or fast scan."""
        return cls._count_js_method_breakdown(norm_text, suffix, size_bytes)[0]

    def _classify_oo_bounds(
        self, norm_rel: str, target_p: Path
    ) -> Tuple[str, bool, Optional[int], Optional[int], Optional[int]]:
        """Classify norm_rel into (oo_tier, is_prod_code, baseline_lines, line_cap, method_cap)."""
        parts, suffix = Path(norm_rel).parts, target_p.suffix.lower()
        is_prod = (
            len(parts) >= 2 and parts[1] in ("lib", "ext") and suffix in (".py", ".js", ".mjs", ".cjs")
            and target_p.name != "__init__.py" and not self.oo_verifier.is_synced_common_copy(norm_rel)
        )
        if norm_rel in self.oo_verifier.monolith_baselines:
            base = self.oo_verifier.monolith_baselines[norm_rel]
            return "legacy_monolith", is_prod, base, base + self.oo_verifier.monolith_growth_allowance, None
        if norm_rel in self.oo_verifier.legacy_sub750_files:
            return "legacy_sub750", is_prod, None, self.oo_verifier.max_class_lines, None
        if is_prod:
            return "deep_module", True, None, self.oo_verifier.max_class_lines, self.oo_verifier.max_public_methods
        return "non_oo", False, None, None, None

    @staticmethod
    def _extract_imported_symbols(norm_text: str, suffix: str) -> List[str]:
        """Extract top-level imported symbol names for Python or JS."""
        ordered: List[str] = []
        seen: Set[str] = set()

        def add_name(raw_name: str) -> None:
            nm = raw_name.strip()
            if nm and nm != "*" and nm not in seen and re.match(r"^[A-Za-z_$][\w$]*$", nm):
                seen.add(nm)
                ordered.append(nm)

        if suffix == ".py":
            try:
                tree = ast.parse(norm_text)
            except SyntaxError:
                return []
            for stmt in tree.body:
                nodes = [stmt] if isinstance(stmt, (ast.Import, ast.ImportFrom)) else (
                    [s for s in ([*stmt.body, *(x for h in stmt.handlers for x in h.body)]) if isinstance(s, (ast.Import, ast.ImportFrom))]
                    if isinstance(stmt, ast.Try) else []
                )
                for st in nodes:
                    for bound in sorted(ClassConstantAndImportIndexer.collect_import_bound_names([st])):
                        add_name(bound)
            return ordered
        for m_imp in re.finditer(r"^[ \t]*import[ \t]+([\s\S]*?)[ \t]+from[ \t]+['\"][^'\"]+['\"]", norm_text, re.MULTILINE):
            clause = m_imp.group(1).strip()
            for m_ns in re.finditer(r"\*[ \t]+as[ \t]+([A-Za-z_$][\w$]*)", clause):
                add_name(m_ns.group(1))
            for m_br in re.finditer(r"\{([^}]*)\}", clause):
                for tok in (re.sub(r"^type[ \t]+", "", p.strip()) for p in m_br.group(1).split(",")):
                    if tok:
                        add_name(re.split(r"[ \t]+as[ \t]+", tok)[-1])
            for part in re.sub(r"\{[^}]*\}|\*[ \t]+as[ \t]+[A-Za-z_$][\w$]*", "", clause).split(","):
                add_name(part)
        for m_req in re.finditer(r"^[ \t]*(?:const|let|var)[ \t]+(\{[^}]+\}|[A-Za-z_$][\w$]*)[ \t]*=[ \t]*require\(", norm_text, re.MULTILINE):
            lhs = m_req.group(1).strip()
            for part in (lhs[1:-1].split(",") if (lhs.startswith("{") and lhs.endswith("}")) else [lhs]):
                segs = [s.strip() for s in part.split(":") if s.strip()]
                if segs:
                    add_name(segs[-1].split("=", 1)[0].strip())
        return ordered

    @classmethod
    def _inspect_patch_symbols(
        cls, norm_rel: str, norm_text: str, suffix: str
    ) -> Tuple[List[str], List[str], bool, List[str]]:
        """Index >=12 KB patchable symbols (including IIFE/@section), dup attrs, and 0-symbol JS."""
        spans, err = SymbolPatchApplier.index_symbols(norm_text, suffix, include_call_spans=True)
        if err is not None or spans is None:
            return [], [], False, []
        sym_counts, attr_counts, ordered_syms = {}, {}, []
        for sp in spans:
            if sp.symbol not in sym_counts:
                ordered_syms.append(sp.symbol)
            sym_counts[sp.symbol] = sym_counts.get(sp.symbol, 0) + 1
            if sp.kind in ("attribute", "field"):
                attr_counts[sp.symbol] = attr_counts.get(sp.symbol, 0) + 1
        dup_attrs = [sym for sym, cnt in attr_counts.items() if cnt > 1]
        patchable = [sym for sym in ordered_syms if sym_counts.get(sym, 0) == 1]
        is_iife_zero = suffix in (".js", ".mjs", ".cjs") and not [s for s in patchable if s != "__imports__"]
        advs: List[str] = []
        if is_iife_zero:
            advs.append(f"{cls.IIFE_ZERO_SYMBOLS_WARNING}: {norm_rel} has 0 AST-patchable symbols (classic IIFE JS); requires full FILE or synthetic __imports__ PATCH.")
        if dup_attrs:
            advs.append(f"{cls.DUPLICATE_ATTR_WARNING}: {norm_rel} defines duplicate class attribute(s) {', '.join(dup_attrs)}; avoid patching ambiguous attribute symbols directly.")
        return patchable, dup_attrs, is_iife_zero, advs

    @staticmethod
    def _extract_public_symbols(
        norm_text: str, suffix: str, pre_indexed: Sequence[str] = ()
    ) -> List[str]:
        """Collect unambiguous non-private symbol specs for reverse-caller test grep."""
        raw_syms = list(pre_indexed)
        if not raw_syms and suffix in (".py", ".js", ".mjs", ".cjs"):
            spans, err = SymbolPatchApplier.index_symbols(norm_text, suffix, include_call_spans=False)
            if err is None and spans:
                raw_syms = [sp.symbol for sp in spans]
        out: List[str] = []
        seen: Set[str] = set()
        for sym in raw_syms:
            s_str = str(sym or "").strip()
            if not s_str or s_str == "__imports__" or s_str in seen:
                continue
            if s_str.startswith(("test[", "describe[", "test(", "describe(", "@section ")):
                continue
            parts = s_str.split(".")
            if any(not p or p.startswith("_") or p == "constructor" for p in parts):
                continue
            seen.add(s_str)
            out.append(s_str)
        return out

    def inspect_file(self, rel_path: str) -> Dict[str, Any]:
        """Inspect rel_path for OO headroom, local caps, symbols, & PATCH mode."""
        target_p, err = self.paths.resolve_safe_file_target(rel_path)
        if err is not None or target_p is None:
            raise ValueError(err or f"Invalid workspace path: {rel_path}")
        norm_rel = self.paths.format_rel(target_p)
        oo_tier, is_prod, base_ln, raw_ln_cap, raw_m_cap = self._classify_oo_bounds(norm_rel, target_p)
        local_b = self.cap_resolver.resolveFileBounds(norm_rel, oo_tier, is_prod, raw_ln_cap, raw_m_cap)
        ln_cap, m_cap, m_ln_cap = local_b["line_ceiling"], local_b["method_ceiling"], local_b["method_line_ceiling"]
        sub_cap, stage_cap = local_b.get("subpackage_file_cap"), local_b.get("serialized_fn_line_cap")
        if not target_p.is_file():
            z = 0 if is_prod else None
            return {
                "rel_path": norm_rel, "exists": False, "bytes": 0, "lines": 0,
                "public_methods": z, "private_methods": z, "property_methods": z, "oo_tier": oo_tier,
                "baseline_lines": base_ln, "line_ceiling": ln_cap, "line_headroom": ln_cap,
                "class_line_ceiling": local_b["class_line_ceiling"], "file_line_ceiling": local_b["file_line_ceiling"],
                "method_line_ceiling": m_ln_cap, "subpackage_file_cap": sub_cap, "subpackage_file_count": None,
                "serialized_fn_line_cap": stage_cap, "oo_headroom": None, "oo_danger_banner": None,
                "near_ceiling": False, "collaborator_warning": False, "advisories": [], "shadowing_imports": [],
                "method_ceiling": m_cap, "method_headroom": m_cap, "patchable_symbols": [], "public_symbols": [],
                "imported_symbols": [], "duplicate_attributes": [], "iife_zero_symbols": False,
                "mode": "FILE", "mandatory_patch": False,
            }
        st = target_p.stat()
        key = f"{self.paths.projects_root}::{norm_rel}::{ln_cap}::{m_cap}::{m_ln_cap}::{sub_cap}::{stage_cap}"
        mtime_ns, sz = int(st.st_mtime_ns), int(st.st_size)
        with self._CACHE_LOCK:
            hit = self._FILE_CACHE.get(key)
            if hit and hit[0] == mtime_ns and hit[1] == sz and "oo_danger_banner" in hit[2]:
                return dict(hit[2])
        norm = target_p.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
        lines, suffix = OoGranularityVerifier._count_lines(norm), target_p.suffix.lower()
        pub_m, priv_m, prop_m = (
            self._count_py_method_breakdown(norm) if (is_prod and suffix == ".py")
            else (self._count_js_method_breakdown(norm, suffix, sz) if (is_prod and suffix in (".js", ".mjs", ".cjs")) else (None, None, None))
        )
        is_big = sz >= self.PATCH_THRESHOLD_BYTES
        patch_syms, imp_syms, dup_attrs, iife_zero, sym_advs = [], [], [], False, []
        if is_big and suffix in (".py", ".js", ".mjs", ".cjs"):
            patch_syms, dup_attrs, iife_zero, sym_advs = self._inspect_patch_symbols(norm_rel, norm, suffix)
            imp_syms = self._extract_imported_symbols(norm, suffix)
        shadow_advs = ProjectLocalCapResolver.findShadowingImports(norm_rel, norm) if suffix == ".py" else []
        pub_syms = self._extract_public_symbols(norm, suffix, patch_syms) if is_prod else []
        must_patch = bool(is_big and self.patch_registry.supports_path(target_p) and not iife_zero)
        ln_hr = (ln_cap - lines) if ln_cap is not None else None
        near_cap = bool(oo_tier != "legacy_monolith" and ln_cap is not None and ln_hr is not None and ln_hr <= self.NEAR_CEILING_HEADROOM_LINES)
        collab_580 = bool(is_prod and lines >= self.COLLABORATOR_EXTRACTION_MIN_LINES)
        danger_b = PackHeadroomGuard.format_danger_zone_banner(norm_rel, norm, lines, ln_cap or PackHeadroomGuard.MAX_OO_LINES)
        file_advs = [*([self.NEAR_CEILING_WARNING] if near_cap else []), *([self.COLLABORATOR_EXTRACTION_WARNING] if collab_580 else []), *([danger_b] if danger_b else []), *sym_advs, *shadow_advs]
        hr_tag = ProjectLocalCapResolver.formatHeadroomTag(norm_rel, lines, oo_tier, ln_cap, self.oo_verifier.max_class_lines)
        rec = {
            "rel_path": norm_rel, "exists": True, "bytes": sz, "lines": lines,
            "public_methods": pub_m, "private_methods": priv_m, "property_methods": prop_m,
            "oo_tier": oo_tier, "baseline_lines": base_ln, "line_ceiling": ln_cap,
            "class_line_ceiling": local_b["class_line_ceiling"], "file_line_ceiling": local_b["file_line_ceiling"],
            "method_line_ceiling": m_ln_cap, "subpackage_file_cap": sub_cap, "subpackage_file_count": None,
            "serialized_fn_line_cap": stage_cap, "line_headroom": ln_hr, "oo_headroom": hr_tag,
            "oo_danger_banner": danger_b, "near_ceiling": near_cap, "collaborator_warning": collab_580,
            "advisories": file_advs, "shadowing_imports": shadow_advs, "method_ceiling": m_cap,
            "method_headroom": (m_cap - pub_m) if (m_cap is not None and pub_m is not None) else None,
            "patchable_symbols": patch_syms, "public_symbols": pub_syms, "imported_symbols": imp_syms,
            "duplicate_attributes": dup_attrs, "iife_zero_symbols": iife_zero,
            "mode": "PATCH" if must_patch else "FILE", "mandatory_patch": must_patch,
        }
        with self._CACHE_LOCK:
            self._FILE_CACHE[key] = (mtime_ns, sz, rec)
        return dict(rec)

    @classmethod
    def _format_file_contract_row(cls, f: Mapping[str, Any]) -> str:
        """Render one zero-backtick file row for the Pre-Batch Contract."""
        return PreflightContractFormatter.formatFileRow(f)

    @classmethod
    def _build_stream_drop_advisory(
        cls, consecutive_drops: Any, chat_scope: Optional[str] = None, batch_id: str = ""
    ) -> Optional[Dict[str, Any]]:
        """Delegate >=2 consecutive ERROR_STREAM step-down advisory to PreflightContractFormatter."""
        return PreflightContractFormatter.buildStreamDropAdvisory(
            consecutive_drops, chat_scope=chat_scope, batch_id=batch_id
        )

    @classmethod
    def _load_contract_template(cls, paths: Optional[WorkspacePaths] = None) -> str:
        """Load and cache Pre-Batch Mechanical Contract section via PreflightContractFormatter."""
        return PreflightContractFormatter.loadTemplate(
            paths=paths, cache=cls._CONTRACT_CACHE, cache_lock=cls._CACHE_LOCK
        )

    @classmethod
    def format_contract_markdown(
        cls, preflight: Mapping[str, Any], paths: Optional[WorkspacePaths] = None
    ) -> str:
        """Hydrate zero-backtick Pre-Batch Contract with top steering banner."""
        return PreflightContractFormatter.formatContract(
            preflight, paths=paths, template_text=cls._load_contract_template(paths)
        )

    def _collect_impact_tests(self, proj: str, node: Any, out: Set[str]) -> None:
        """Recursively normalize impacted test file paths from IncrementalTestImpactResolver output."""
        if isinstance(node, (str, Path)):
            cand = str(node).split("::", 1)[0].strip()
            if not cand.endswith((".py", ".js", ".mjs", ".cjs")) or "/tests/" not in f"/{cand}":
                return
            p_obj = Path(cand)
            if p_obj.is_absolute() and p_obj.is_file():
                out.add(self.paths.format_rel(p_obj))
            elif (self.paths.projects_root / cand).is_file():
                out.add(cand.lstrip("./"))
            elif proj and (self.paths.projects_root / proj / cand).is_file():
                out.add(f"{proj}/{cand.lstrip('./')}")
            return
        if isinstance(node, Mapping):
            for val in node.values():
                self._collect_impact_tests(proj, val, out)
        elif isinstance(node, (list, tuple, set)):
            for item in node:
                self._collect_impact_tests(proj, item, out)

    @classmethod
    def _collect_caller_tokens(cls, file_entries: Sequence[Mapping[str, Any]]) -> Set[str]:
        """Collect module stems and public symbol names from inspected batch target files."""
        tokens: Set[str] = set()
        for entry in file_entries:
            rel = str(entry.get("rel_path") or "")
            if not rel or "/tests/" in f"/{rel}":
                continue
            stem = Path(rel).stem
            if len(stem) >= 3 and re.match(r"^[A-Za-z_]\w*$", stem):
                tokens.add(stem)
            for sym in list(entry.get("public_symbols") or []) + list(entry.get("patchable_symbols") or []):
                s_str = str(sym)
                if s_str != "__imports__" and not s_str.startswith(("test[", "describe[", "test(", "describe(", "@section ")):
                    tokens.update(p for p in s_str.split(".") if len(p) >= 3 and not p.startswith("_") and re.match(r"^[A-Za-z_$]\w*$", p))
        return tokens

    def _grep_symbol_caller_tests(
        self, file_entries: Sequence[Mapping[str, Any]], touched_projs: Sequence[str], excluded_rels: Set[str],
    ) -> List[str]:
        """Grep cached Test* files in memory for qualified or distinctive symbol call sites."""
        patterns: List[str] = []
        for entry in file_entries:
            rel = str(entry.get("rel_path") or "")
            if not rel or "/tests/" in f"/{rel}" or not entry.get("exists") or IncrementalTestImpactResolver.is_foundation_file(rel):
                continue
            raw_syms = list(entry.get("public_symbols") or []) + list(entry.get("patchable_symbols") or [])
            for sym in dict.fromkeys(str(s) for s in raw_syms):
                if not sym or sym == "__imports__" or sym.startswith(("test(", "describe(", "@section ")):
                    continue
                if "." in sym:
                    owner, member = sym.split(".", 1)
                    if owner and member and not member.startswith("_") and member != "constructor":
                        patterns.append(rf"\b{re.escape(owner)}\s*\.\s*{re.escape(member)}\b")
                        if len(member) >= 5 and member.lower() not in self.GENERIC_CALLER_SYMBOLS:
                            patterns.append(rf"\.\s*{re.escape(member)}\s*\(")
                elif len(sym) >= 5 and sym.lower() not in self.GENERIC_CALLER_SYMBOLS:
                    patterns.append(rf"\b{re.escape(sym)}\s*\(" if sym[0].islower() else rf"\b{re.escape(sym)}\b")
        if not patterns:
            return []
        grep_re = re.compile("|".join(dict.fromkeys(patterns)))
        return sorted({
            str(t_info["rel"])
            for proj in touched_projs
            for t_info in self.impact_resolver.get_project_tests(proj)
            if t_info.get("rel") and str(t_info["rel"]) not in excluded_rels and grep_re.search(str(t_info.get("src") or ""))
        })

    @classmethod
    def _collect_global_verifiers(cls, norm_rels: Sequence[str]) -> List[str]:
        """Resolve global prompt, AGENTS.md hygiene, and style verifiers for norm_rels."""
        return PreflightContractFormatter.collectGlobalVerifiers(norm_rels)

    def _build_batch_advisories(
        self, file_entries: Sequence[Mapping[str, Any]], near_ceiling_files: Sequence[str],
        collab_files: Sequence[str], reverse_caller_tests: Sequence[str],
        global_verifiers: Sequence[str] = (), caller_assertions: Sequence[str] = (),
    ) -> List[str]:
        """Assemble deduplicated headroom, symbol, shadowing, and caller advisories."""
        return PreflightContractFormatter.buildBatchAdvisories(
            file_entries, near_ceiling_files, collab_files, reverse_caller_tests,
            global_verifiers, caller_assertions,
        )

    def _extract_reverse_caller_snippets(
        self, file_entries: Sequence[Mapping[str, Any]], reverse_caller_tests: Sequence[str]
    ) -> List[str]:
        """Delegate reverse-caller snippet extraction to ProjectLocalCapResolver."""
        tokens = self._collect_caller_tokens(file_entries)
        return self.cap_resolver.extractCallerPreviews(file_entries, reverse_caller_tests, tokens)[0]

    def _stage_batch_steering(
        self, sprint_id: str, batch_id: str
    ) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]]]:
        """Drain .dynamic.md and stage pending steering entries for sprint_id/batch_id."""
        eff_sid = str(sprint_id or "").strip()
        if not eff_sid:
            return None, []
        from .SprintStateLedger import SprintStateLedger
        from .SprintSteerQueue import SprintSteerQueue

        try:
            sq = SprintSteerQueue(self.paths)
            led = SprintStateLedger(self.paths).load_ledger(eff_sid)
            info = sq.stageForBatch(eff_sid, batch_id, drain_dynamic=True, ledger=led) if batch_id else sq.getStatusSummary(eff_sid, drain_dynamic=True, ledger=led)
            entries = list(info.get("staged_entries") if batch_id else (info.get("active_entries") or []))
            return info, entries
        except ValueError:
            return None, []

    def inspect_batch(
        self, raw_files: Sequence[str], batch_id: str = "", gear: str = "",
        target_projects: Optional[Sequence[str]] = None, sprint_id: str = "",
        session_id: Optional[str] = None, tab_id: Optional[Any] = None,
        chat_scope: Optional[str] = None, consecutive_stream_drops: int = 0,
        prior_batch_files: Optional[Sequence[str]] = None, batch_prompt: str = "",
        batch_title: str = "", active_kv_files: Optional[Sequence[str]] = None,
        remaining_batches: Optional[Sequence[Mapping[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """Inspect batch files, steering notes, entropy, cards, release guards, & contract."""
        t0, clean_bid = time.perf_counter(), str(batch_id or "").strip()
        try:
            drops = 0 if isinstance(consecutive_stream_drops, bool) else max(0, int(consecutive_stream_drops or 0))
        except (TypeError, ValueError):
            drops = 0
        if clean_bid:
            AtomicFileStager.for_ingest_context(self.paths, session_id=session_id, tab_id=tab_id, chat_scope=chat_scope, sprint_id=sprint_id or None, batch_id=clean_bid, prune_on_batch=True)
        steer_info, steer_entries = self._stage_batch_steering(sprint_id, clean_bid)
        file_entries = [self.inspect_file(p) for p in raw_files]
        norm_rels = [f["rel_path"] for f in file_entries]
        subpkg = self.cap_resolver.inspectSubpackageCounts(norm_rels)
        for f in file_entries:
            s_rec = subpkg["by_file"].get(f["rel_path"])
            if s_rec:
                f["subpackage_file_count"], f["subpackage_file_cap"] = s_rec["projected_files"], s_rec["file_cap"]
        touched_projs = self.infer_target_projects(norm_rels) or self.infer_target_projects((), target_projects)
        imp_key = (str(self.paths.projects_root), int(getattr(BridgeConcurrencyCoordinator, "_WORKSPACE_GEN", 0)), tuple(norm_rels), tuple(touched_projs))
        with self._CACHE_LOCK:
            impact = self._IMPACT_CACHE.get(imp_key)
        if impact is None:
            impact = self.impact_resolver.resolve(norm_rels, touched_projs) if touched_projs else {"projects": {}}
            with self._CACHE_LOCK:
                self._IMPACT_CACHE[imp_key] = impact
        tests_found, direct_mirrors, escalated = set(), set(), []
        for rel in norm_rels:
            mirror = self.impact_resolver.resolve_mirror_test(rel)
            if mirror:
                tests_found.add(mirror)
                direct_mirrors.add(mirror)
            elif "/tests/" in f"/{rel}" and rel.endswith((".py", ".js")):
                tests_found.add(rel)
        for proj, p_info in (impact.get("projects") or {}).items():
            if isinstance(p_info, Mapping):
                if p_info.get("mode") == "full" or p_info.get("full_suite") or p_info.get("escalated"):
                    escalated.append(str(proj))
                self._collect_impact_tests(str(proj), p_info, tests_found)
        self._collect_impact_tests("", impact, tests_found)
        excluded = set(norm_rels) | direct_mirrors
        symbol_caller_tests = self._grep_symbol_caller_tests(file_entries, touched_projs, excluded)
        tests_found.update(symbol_caller_tests)
        reverse_caller_tests = sorted(t for t in tests_found if t not in excluded)
        caller_snippets, caller_assertions = self.cap_resolver.extractCallerPreviews(file_entries, reverse_caller_tests, self._collect_caller_tokens(file_entries))
        near_ceiling_files = [f["rel_path"] for f in file_entries if f.get("near_ceiling")]
        collab_files = [f["rel_path"] for f in file_entries if f.get("collaborator_warning")]
        global_verifiers = self._collect_global_verifiers(norm_rels)
        advisories = self._build_batch_advisories(file_entries, near_ceiling_files, collab_files, reverse_caller_tests, global_verifiers, caller_assertions)
        advisories.extend(a for a in subpkg["advisories"] if a not in advisories)
        entropy_profile = BatchEntropyCalibrator.calibrate_batch(file_entries, gear=gear or "MED", consecutive_stream_drops=drops)
        k_leaf_plan = BatchEntropyCalibrator.partition_k_leaf_batches(file_entries, batch_id=clean_bid or "B1", gear=gear or "MED", consecutive_stream_drops=drops)
        if k_leaf_plan.get("advisory"):
            advisories = [str(k_leaf_plan["advisory"]), *advisories]
        drop_advisory = self._build_stream_drop_advisory(drops, chat_scope=chat_scope, batch_id=clean_bid)
        if drop_advisory:
            advisories = [drop_advisory["message"], *advisories]
        prior_deltas = self.cap_resolver.collectPriorBatchDeltas(sprint_id=sprint_id, batch_id=clean_bid, prior_batch_files=prior_batch_files, session_id=session_id, tab_id=tab_id, chat_scope=chat_scope)
        hydrate_plan = BatchPromptSlicePlanner.plan_batch_hydration(self.paths, file_entries, prompt_text=batch_prompt, title=batch_title, expected_files=norm_rels, active_kv_files=active_kv_files or ())
        collab = self.collab_builder.inspect_collaborators(norm_rels, batch_prompt=batch_prompt, active_kv_files=active_kv_files)
        guards = self.release_guard.inspect_batch_guards(norm_rels, sprint_id=sprint_id, batch_id=clean_bid, remaining_batches=remaining_batches, session_id=session_id, tab_id=tab_id, chat_scope=chat_scope)
        out: Dict[str, Any] = {
            "ok": True, "sprint_id": str(sprint_id or "").strip(), "batch_id": clean_bid,
            "gear": str(gear or ""), "chat_scope": chat_scope, "target_projects": touched_projs,
            "steering": steer_info, "steering_entries": steer_entries, "files": file_entries,
            "subpackage_counts": subpkg["subpackages"], **hydrate_plan, "entropy_profile": entropy_profile,
            "k_leaf_split_plan": k_leaf_plan, "prior_batch_files": [d["rel_path"] for d in prior_deltas],
            "prior_batch_deltas": prior_deltas, "collaborator_cards": collab["collaborator_cards"],
            "import_cycle_warnings": collab["import_cycle_warnings"], "lockstep_semver_advisory": guards["lockstep_semver_advisory"],
            "cross_batch_symbol_warnings": guards["cross_batch_symbol_warnings"], "impacted_tests": sorted(tests_found),
            "reverse_caller_tests": reverse_caller_tests, "symbol_caller_tests": symbol_caller_tests,
            "reverse_caller_snippets": caller_snippets, "reverse_caller_assertions": caller_assertions,
            "near_ceiling_files": near_ceiling_files, "collaborator_warning_files": collab_files,
            "global_verifiers": global_verifiers, "advisories": advisories, "consecutive_stream_drops": drops,
            "stream_drop_advisory": drop_advisory, "escalated_projects": sorted(set(escalated)), "test_impact": impact,
        }
        out["contract_markdown"] = self.format_contract_markdown(out, paths=self.paths)
        out["elapsed_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)
        return out

    @classmethod
    def execute_request(cls, paths: WorkspacePaths, body: Mapping[str, Any]) -> Tuple[int, Dict[str, Any]]:
        """Validate and execute a POST /batch-preflight request body."""
        raw_list = body.get("files") if "files" in body else body.get("expected_files")
        if not isinstance(raw_list, list) or len(raw_list) > cls.MAX_BATCH_FILES:
            return 400, {"ok": False, "error": f"'files' must be a list of 0..{cls.MAX_BATCH_FILES} workspace-relative paths."}
        deduped, seen = [], set()
        for item in raw_list:
            if not isinstance(item, str) or not item.strip():
                return 400, {"ok": False, "error": "Every entry in 'files' must be a non-empty path string."}
            if item.strip().lower() not in seen:
                seen.add(item.strip().lower())
                deduped.append(item.strip())
        parsed_lists: Dict[str, Optional[List[str]]] = {}
        for snake_k, camel_k in (("prior_batch_files", "priorBatchFiles"), ("active_kv_files", "activeKvFiles")):
            raw_v = body.get(snake_k) if snake_k in body else body.get(camel_k)
            if raw_v is not None and (not isinstance(raw_v, list) or any(not isinstance(p, str) or not p.strip() for p in raw_v)):
                return 400, {"ok": False, "error": f"'{snake_k}' must be a list of non-empty path strings."}
            parsed_lists[snake_k] = [p.strip() for p in raw_v] if raw_v is not None else None
        raw_rem = body.get("remaining_batches") if "remaining_batches" in body else body.get("remainingBatches")
        if raw_rem is not None and (not isinstance(raw_rem, list) or any(not isinstance(b, Mapping) for b in raw_rem)):
            return 400, {"ok": False, "error": "'remaining_batches' must be a list of batch objects."}
        raw_drops = body.get("consecutive_stream_drops", body.get("consecutiveStreamDrops", 0))
        if isinstance(raw_drops, bool):
            return 400, {"ok": False, "error": "'consecutive_stream_drops' must be a non-negative integer."}
        try:
            drops = 0 if raw_drops in (None, "") else max(0, int(raw_drops))
        except (TypeError, ValueError):
            return 400, {"ok": False, "error": "'consecutive_stream_drops' must be a non-negative integer."}
        raw_projs = body.get("target_projects") if "target_projects" in body else body.get("targetProjects")
        projs = [str(p).strip() for p in raw_projs if str(p).strip()] if isinstance(raw_projs, list) else None
        try:
            res = cls(paths).inspect_batch(
                deduped, batch_id=str(body.get("batch_id") or body.get("batchId") or ""),
                gear=str(body.get("gear") or ""), target_projects=projs,
                sprint_id=str(body.get("sprint_id") or body.get("sprintId") or ""),
                session_id=str(body.get("session_id") or body.get("sessionId") or "").strip() or None,
                tab_id=body.get("tab_id") if "tab_id" in body else body.get("tabId"),
                chat_scope=str(body.get("chat_scope") or body.get("chatScope") or "").strip() or None,
                consecutive_stream_drops=drops, prior_batch_files=parsed_lists["prior_batch_files"],
                batch_prompt=str(body.get("batch_prompt") or body.get("batchPrompt") or body.get("prompt") or ""),
                batch_title=str(body.get("batch_title") or body.get("batchTitle") or body.get("title") or ""),
                active_kv_files=parsed_lists["active_kv_files"], remaining_batches=raw_rem,
            )
            return 200, res
        except ValueError as exc:
            return 400, {"ok": False, "error": str(exc)}
