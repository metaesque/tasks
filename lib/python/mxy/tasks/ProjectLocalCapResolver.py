"""Discovers project-local OO caps, caller assertions, and import shadowing."""

import ast
import re
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from .CollaboratorAstCardBuilder import CollaboratorAstCardBuilder
from .GitThreeWayMerger import GitThreeWayMerger
from .OoGranularityVerifier import OoGranularityVerifier
from .PackHeadroomGuard import PackHeadroomGuard
from .ProjectSubpackageCapScanner import ProjectSubpackageCapScanner
from .SprintStateLedger import SprintStateLedger
from .SymbolPatchApplier import SymbolPatchApplier
from .WorkspacePaths import WorkspacePaths

_CLASS_CAP_NAMES = frozenset({
    "max_class_lines", "maxclasslines", "class_line_cap", "class_line_ceiling",
})
_FILE_CAP_NAMES = frozenset({
    "max_file_lines", "maxfilelines", "file_line_cap", "file_line_ceiling",
    "max_module_lines", "max_lines",
})
_METHOD_LINE_NAMES = frozenset({
    "max_method_lines", "maxmethodlines", "method_line_cap", "method_line_ceiling",
})
_PUB_METHOD_NAMES = frozenset({
    "max_public_methods", "maxpublicmethods", "public_method_cap",
})
_AUDIT_NESTED_KEYS = ("oo", "granularity", "style", "limits", "caps", "audit")
_CLASS_IDENT_RE = re.compile(r"^[A-Z][A-Za-z0-9]*$")
_ASSERT_LINE_RE = re.compile(r"\b(?:self\.assert\w+|assert\.\w+|assert\b|expect\s*\()")


class ProjectLocalCapResolver:
    """Resolves stricter project-local AST ceilings and preflight advisories."""

    SHADOWING_WARNING = "PACKAGE_EXPORTS_ALIAS_SHADOWING"
    MAX_CALLER_ASSERTION_PREVIEWS = 6
    MAX_CALLER_SNIPPETS = 8
    MAX_PREVIEW_CHARS = 140
    MAX_PRIOR_DELTA_FILES = 12
    MAX_PRIOR_DELTA_SYMS = 10
    _CODE_SIG_EXTS = (".py", ".js", ".mjs", ".cjs")

    def __init__(self, paths: WorkspacePaths) -> None:
        """Bind WorkspacePaths and ProjectSubpackageCapScanner for cap scans."""
        self.paths = paths
        self.cap_scanner = ProjectSubpackageCapScanner(paths)

    @classmethod
    def clearCache(cls) -> None:
        """Clear cached per-project cap discovery entries."""
        ProjectSubpackageCapScanner.clearCache()

    @staticmethod
    def _isClassToken(token: str) -> bool:
        return bool(token and _CLASS_IDENT_RE.match(token) and any(c.islower() for c in token))

    def resolveProjectCaps(self, project_name: str) -> Dict[str, Optional[int]]:
        """Discover stricter project-local class, file, method, subpackage, and JS caps."""
        return self.cap_scanner.resolveProjectCaps(project_name)

    def resolveFileBounds(
        self, norm_rel: str, oo_tier: str, is_prod: bool, default_line_cap: Optional[int],
        default_method_cap: Optional[int]
    ) -> Dict[str, Optional[int]]:
        """Combine global OO bounds with stricter project-local ceilings."""
        parts = Path(norm_rel).parts
        proj = parts[0] if parts else ""
        if not is_prod or oo_tier in ("non_oo", "legacy_monolith"):
            return {
                "line_ceiling": default_line_cap, "class_line_ceiling": None,
                "file_line_ceiling": None, "method_ceiling": default_method_cap,
                "method_line_ceiling": None, "subpackage_file_cap": None,
                "serialized_fn_line_cap": None,
            }
        local = self.resolveProjectCaps(proj)
        b_line, p_m_cap = local.get("binding_line_cap"), local.get("public_method_cap")
        eff_line = (
            min(default_line_cap, b_line)
            if (default_line_cap is not None and b_line is not None)
            else (default_line_cap if default_line_cap is not None else b_line)
        )
        eff_pub_m = (
            min(default_method_cap, p_m_cap)
            if (default_method_cap is not None and p_m_cap is not None)
            else default_method_cap
        )
        return {
            "line_ceiling": eff_line, "class_line_ceiling": local.get("class_line_cap"),
            "file_line_ceiling": local.get("file_line_cap"), "method_ceiling": eff_pub_m,
            "method_line_ceiling": local.get("method_line_cap"),
            "subpackage_file_cap": local.get("subpackage_file_cap"),
            "serialized_fn_line_cap": local.get("serialized_fn_line_cap"),
        }

    def inspectSubpackageCounts(
        self, norm_rels: Sequence[str]
    ) -> Dict[str, Any]:
        """Delegate live Python subpackage module-count audits to ProjectSubpackageCapScanner."""
        return self.cap_scanner.inspectSubpackageCounts(norm_rels)

    @staticmethod
    def formatHeadroomTag(
        norm_rel: str, lines: int, oo_tier: str, line_ceiling: Optional[int],
        default_max_lines: int = OoGranularityVerifier.DEFAULT_MAX_CLASS_LINES
    ) -> Optional[str]:
        """Format [OO-HEADROOM] using stricter project-local ceiling when active."""
        if (
            oo_tier != "legacy_monolith"
            and line_ceiling is not None
            and line_ceiling < default_max_lines
            and PackHeadroomGuard.supports_headroom_header(norm_rel)
        ):
            rem = line_ceiling - int(lines)
            if rem <= 0:
                return (
                    f"[OO-HEADROOM: {lines} / {line_ceiling}L "
                    "(+0 max net lines -- FROZEN MONOLITH)]"
                )
            return f"[OO-HEADROOM: {lines} / {line_ceiling}L (+{rem} max net lines)]"
        return PackHeadroomGuard.format_path_headroom_tag(norm_rel, lines)

    @classmethod
    def findShadowingImports(cls, norm_rel: str, source_text: str) -> List[str]:
        """Flag 'import mxy.pkg.Class as mod' statements that shadow PackageExports."""
        if not norm_rel.endswith(".py"):
            return []
        try:
            tree = ast.parse(source_text, filename=norm_rel)
        except SyntaxError:
            return []
        advs: List[str] = []
        for node in ast.walk(tree):
            if not isinstance(node, ast.Import):
                continue
            for alias in node.names:
                segs = [s for s in str(alias.name or "").split(".") if s]
                if len(segs) < 3 or segs[0] != "mxy":
                    continue
                leaf = segs[-1]
                if not cls._isClassToken(leaf) or not alias.asname:
                    continue
                pkg_parent = ".".join(segs[:-1])
                pkg_leaf = segs[-2]
                encl = ".".join(segs[:-2]) if len(segs) > 3 else "mxy"
                stmt_s = f"import {alias.name} as {alias.asname}"
                advs.append(
                    f"{cls.SHADOWING_WARNING}: {norm_rel}:L{node.lineno} uses "
                    f"'{stmt_s}', binding submodule '{leaf}' over PackageExports "
                    f"class attribute '{pkg_parent}.{leaf}'; use "
                    f"'from {encl} import {pkg_leaf}' instead."
                )
        return advs

    def extractCallerPreviews(
        self,
        file_entries: Sequence[Mapping[str, Any]],
        reverse_caller_tests: Sequence[str],
        tokens: Set[str],
    ) -> Tuple[List[str], List[str]]:
        """Return (reverse_caller_snippets, <=6 matching assertion previews)."""
        if not reverse_caller_tests:
            return [], []
        pat = r"\b(?:" + "|".join(re.escape(t) for t in sorted(tokens)) + r")\b"
        tok_re = re.compile(pat) if tokens else None
        direct: List[str] = []
        fallback: List[str] = []
        matched_assertions: List[str] = []
        fallback_assertions: List[str] = []
        seen_snips: Set[str] = set()
        seen_asserts: Set[str] = set()

        for rel_t in reverse_caller_tests[:12]:
            abs_t = self.paths.projects_root / rel_t
            if not abs_t.is_file():
                continue
            try:
                src_lines = abs_t.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            per_file, recent_hit = 0, -10
            for idx, raw_ln in enumerate(src_lines, 1):
                clean = " ".join(raw_ln.replace("`", "'").strip().split())
                if not clean or clean.startswith(("#", "//", "/*", "*", "import ", "from ")):
                    continue
                if len(clean) > self.MAX_PREVIEW_CHARS:
                    clean = clean[: self.MAX_PREVIEW_CHARS - 3].rstrip() + "..."
                fmt = f"{rel_t}:L{idx}: {clean}"
                has_tok = bool(tok_re and tok_re.search(clean))
                is_assert = bool(_ASSERT_LINE_RE.search(clean))
                if is_assert and fmt not in seen_asserts:
                    if has_tok or (idx - recent_hit <= 4):
                        if len(matched_assertions) < self.MAX_CALLER_ASSERTION_PREVIEWS:
                            seen_asserts.add(fmt)
                            matched_assertions.append(fmt)
                    elif len(fallback_assertions) < self.MAX_CALLER_ASSERTION_PREVIEWS:
                        seen_asserts.add(fmt)
                        fallback_assertions.append(fmt)
                if fmt in seen_snips:
                    continue
                if has_tok or (is_assert and idx - recent_hit <= 3):
                    recent_hit = idx if has_tok else recent_hit
                    seen_snips.add(fmt)
                    direct.append(fmt)
                    per_file += 1
                elif is_assert and len(fallback) < self.MAX_CALLER_SNIPPETS and per_file == 0:
                    seen_snips.add(fmt)
                    fallback.append(fmt)
                else:
                    if has_tok:
                        recent_hit = idx
                if per_file >= 3 and len(matched_assertions) >= self.MAX_CALLER_ASSERTION_PREVIEWS:
                    break
            if (
                len(direct) >= self.MAX_CALLER_SNIPPETS
                and len(matched_assertions) >= self.MAX_CALLER_ASSERTION_PREVIEWS
            ):
                break

        snippets = (direct + [s for s in fallback if s not in direct])[: self.MAX_CALLER_SNIPPETS]
        assertions = (
            matched_assertions
            + [a for a in fallback_assertions if a not in matched_assertions]
        )[: self.MAX_CALLER_ASSERTION_PREVIEWS]
        return snippets, assertions

    @classmethod
    def formatCallerAdvisory(
        cls, reverse_caller_tests: Sequence[str], assertion_previews: Sequence[str] = ()
    ) -> str:
        """Format Reverse-Caller Test Advisory with <=6 assertion preview lines."""
        extra = (
            f" (+{len(reverse_caller_tests) - 6} more)"
            if len(reverse_caller_tests) > 6
            else ""
        )
        head = (
            f"Turn-2 Reverse-Caller Test Advisory: {', '.join(reverse_caller_tests[:6])}"
            f"{extra} depend on modified modules outside 1:1 mirror tests; preserve "
            "public contracts or include caller updates."
        )
        capped = [
            str(a).replace("`", "'").strip()
            for a in list(assertion_previews)[: cls.MAX_CALLER_ASSERTION_PREVIEWS]
            if str(a).strip()
        ]
        if not capped:
            return head
        tail = "\n".join(f"  * {line}" for line in capped)
        return f"{head}\n{tail}"

    @staticmethod
    def _cleanSigDefault(node: Optional[ast.AST]) -> str:
        if node is None:
            return ""
        if isinstance(node, ast.Constant):
            if node.value is None or isinstance(node.value, (bool, int, float)):
                return repr(node.value)
            if isinstance(node.value, str) and len(node.value) <= 10:
                clean = node.value.replace("`", "").replace("\n", " ")
                return f"'{clean}'"
        try:
            raw = ast.unparse(node).replace("`", "").strip()
        except Exception:
            raw = "..."
        return raw if (raw and len(raw) <= 14) else "..."

    @classmethod
    def _formatPyArgList(
        cls, args_node: ast.arguments, drop_first: bool = False
    ) -> str:
        pos_all = [*getattr(args_node, "posonlyargs", []), *args_node.args]
        pad = len(pos_all) - len(args_node.defaults)
        paired = [
            (a.arg, args_node.defaults[i - pad] if i >= pad else None)
            for i, a in enumerate(pos_all)
        ]
        if drop_first and paired and paired[0][0] in ("self", "cls"):
            paired = paired[1:]
        items = [
            f"{nm}={cls._cleanSigDefault(d)}" if d is not None else nm
            for nm, d in paired
        ]
        if args_node.vararg is not None:
            items.append(f"*{args_node.vararg.arg}")
        for kw_a, kw_d in zip(args_node.kwonlyargs, args_node.kw_defaults):
            items.append(
                f"{kw_a.arg}={cls._cleanSigDefault(kw_d)}"
                if kw_d is not None
                else kw_a.arg
            )
        if args_node.kwarg is not None:
            items.append(f"**{args_node.kwarg.arg}")
        return ", ".join(items)

    @classmethod
    def _extractPySignatures(cls, source_text: str) -> Dict[str, str]:
        try:
            tree = ast.parse(source_text)
        except SyntaxError:
            return {}
        sigs: Dict[str, str] = {}
        for node in tree.body:
            if isinstance(node, ast.ClassDef) and not node.name.startswith("_"):
                bases = [
                    ast.unparse(b).replace("`", "").strip()
                    for b in node.bases[:2]
                ]
                sigs[node.name] = (
                    f"class {node.name}({', '.join(bases)})"
                    if bases
                    else f"class {node.name}"
                )
                for item in node.body:
                    if not isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        continue
                    if item.name.startswith("_") and item.name != "__init__":
                        continue
                    key = f"{node.name}.{item.name}"
                    if OoGranularityVerifier._is_property_method(item):
                        sigs[key] = f"{key} [prop]"
                        continue
                    decs = {
                        getattr(d, "id", "")
                        for d in item.decorator_list
                        if isinstance(d, ast.Name)
                    }
                    params = cls._formatPyArgList(
                        item.args, drop_first=("staticmethod" not in decs)
                    )
                    sigs[key] = f"{key}({params})"
            elif (
                isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and not node.name.startswith("_")
            ):
                sigs[node.name] = f"{node.name}({cls._formatPyArgList(node.args)})"
        return sigs

    @classmethod
    def _extractJsSignatures(cls, source_text: str, suffix: str) -> Dict[str, str]:
        spans, err = SymbolPatchApplier.index_symbols(
            source_text, suffix, include_call_spans=False
        )
        if err is not None or not spans:
            return {}
        sigs: Dict[str, str] = {}
        for sp in spans:
            if not sp.name or sp.name == "__imports__" or sp.name.startswith("_"):
                continue
            if sp.parent_class and sp.parent_class.startswith("_"):
                continue
            head = source_text[sp.start_char : min(len(source_text), sp.start_char + 240)]
            if sp.kind == "class":
                m_ext = re.search(
                    r"\bclass\s+[A-Za-z_$][\w$]*\s+extends\s+([A-Za-z0-9_.$]+)", head
                )
                sigs[sp.symbol] = (
                    f"class {sp.name}({m_ext.group(1)})" if m_ext else f"class {sp.name}"
                )
            elif sp.kind in ("method", "function"):
                stripped = head.lstrip()
                if stripped.startswith(("get ", "static get ")):
                    sigs[sp.symbol] = f"{sp.symbol} [prop]"
                    continue
                p_start = head.find("(")
                if p_start < 0:
                    sigs[sp.symbol] = f"{sp.symbol}()"
                    continue
                depth, p_end = 0, -1
                for idx in range(p_start, len(head)):
                    ch = head[idx]
                    if ch == "(":
                        depth += 1
                    elif ch == ")":
                        depth -= 1
                        if depth == 0:
                            p_end = idx
                            break
                raw_p = head[p_start + 1 : p_end] if p_end > p_start else ""
                clean_p = " ".join(raw_p.replace("`", "'").split())
                if len(clean_p) > 64:
                    clean_p = clean_p[:61].rstrip() + "..."
                sigs[sp.symbol] = f"{sp.symbol}({clean_p})"
        return sigs

    @classmethod
    def extractPublicSignatures(
        cls, norm_rel: str, source_text: str
    ) -> Dict[str, str]:
        """Extract public class, method, and function signatures from code."""
        low = str(norm_rel or "").strip().lower()
        if low.endswith(".py"):
            return cls._extractPySignatures(source_text)
        if low.endswith((".js", ".mjs", ".cjs")):
            return cls._extractJsSignatures(source_text, Path(low).suffix)
        return {}

    @classmethod
    def _diffSignatureMaps(
        cls,
        cur_sigs: Mapping[str, str],
        base_sigs: Optional[Mapping[str, str]],
        is_new: bool = False,
    ) -> Tuple[str, List[str]]:
        if is_new:
            return "NEW", [f"+ {sig}" for sig in cur_sigs.values()]
        if base_sigs is None:
            return "UPDATED", list(cur_sigs.values())
        added = [f"+ {sig}" for sym, sig in cur_sigs.items() if sym not in base_sigs]
        changed = [
            f"~ {sig}"
            for sym, sig in cur_sigs.items()
            if sym in base_sigs and base_sigs[sym] != sig
        ]
        removed = [f"- {sym}" for sym in base_sigs if sym not in cur_sigs]
        deltas = [*added, *changed, *removed]
        if deltas:
            return "DELTA", deltas
        return "MODIFIED", list(cur_sigs.values())[:6]

    def _resolveLedgerPriorSpecs(
        self,
        sprint_id: str,
        batch_id: str,
        session_id: Optional[str],
        tab_id: Optional[Any],
        chat_scope: Optional[str],
    ) -> List[Dict[str, Any]]:
        if not (sprint_id or session_id or tab_id is not None or chat_scope):
            return []
        store = SprintStateLedger(self.paths)
        ledger = (
            store.load_ledger(sprint_id) if sprint_id else None
        ) or store.resolve_active_ledger(
            sprint_id=sprint_id or None,
            session_id=session_id,
            tab_id=tab_id,
            chat_scope=chat_scope,
        )
        if not isinstance(ledger, Mapping):
            return []
        batches = [b for b in (ledger.get("batches") or []) if isinstance(b, Mapping)]
        bid_low = str(batch_id or "").strip().lower()
        match_idx = next(
            (
                i
                for i, b in enumerate(batches)
                if bid_low and str(b.get("id") or "").strip().lower() == bid_low
            ),
            None,
        )
        if match_idx is not None:
            prior_batches = batches[:match_idx]
        else:
            prior_batches = [
                b
                for b in batches
                if str(b.get("status") or "").strip().upper() == "DONE"
            ]
        by_rel: Dict[str, Dict[str, Any]] = {}
        for b in prior_batches:
            b_id = str(b.get("id") or "").strip()
            if not b_id or b_id == "0" or b.get("synthetic"):
                continue
            st_up = str(b.get("status") or "").strip().upper()
            base_map = b.get("baseline_digests") if isinstance(b.get("baseline_digests"), Mapping) else {}
            cur_map = b.get("current_digests") if isinstance(b.get("current_digests"), Mapping) else {}
            ext_rels = {
                str(w.get("rel_path") or "").strip()
                for w in (b.get("external_writes") or [])
                if isinstance(w, Mapping) and str(w.get("rel_path") or "").strip()
            }
            cands = [*(b.get("expected_files") or []), *sorted(ext_rels)]
            for raw_p in cands:
                target_p, err = self.paths.resolve_safe_file_target(str(raw_p or "").strip())
                if err is not None or target_p is None or not target_p.is_file():
                    continue
                norm_rel = self.paths.format_rel(target_p)
                if "/tests/" in f"/{norm_rel}" or target_p.name == "__init__.py":
                    continue
                if target_p.suffix.lower() not in self._CODE_SIG_EXTS:
                    continue
                disk_sha = store.compute_file_sha256(norm_rel)
                if norm_rel in base_map:
                    b_sha = base_map.get(norm_rel)
                    changed = (
                        b_sha is None
                        or (disk_sha and str(b_sha) != disk_sha)
                        or norm_rel in ext_rels
                        or (cur_map.get(norm_rel) and cur_map.get(norm_rel) != b_sha)
                    )
                    if not changed:
                        continue
                    is_new, base_hex = (b_sha is None), (str(b_sha) if b_sha else "")
                elif st_up in ("DONE", "READY_FOR_TESTS") or norm_rel in ext_rels:
                    is_new, base_hex = False, ""
                else:
                    continue
                rec = by_rel.get(norm_rel)
                if rec is None:
                    by_rel[norm_rel] = {
                        "rel_path": norm_rel,
                        "batch_ids": [b_id],
                        "is_new": is_new,
                        "base_sha": base_hex,
                    }
                elif b_id not in rec["batch_ids"]:
                    rec["batch_ids"].append(b_id)
        return list(by_rel.values())

    def collectPriorBatchDeltas(
        self,
        sprint_id: str = "",
        batch_id: str = "",
        prior_batch_files: Optional[Sequence[str]] = None,
        session_id: Optional[str] = None,
        tab_id: Optional[Any] = None,
        chat_scope: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Collect public AST signature deltas from prior completed batches."""
        specs = self._resolveLedgerPriorSpecs(
            sprint_id, batch_id, session_id, tab_id, chat_scope
        )
        by_rel = {s["rel_path"]: s for s in specs}
        for raw_p in prior_batch_files or ():
            clean_raw = str(raw_p or "").strip()
            if not clean_raw:
                continue
            target_p, err = self.paths.resolve_safe_file_target(clean_raw)
            if err is not None or target_p is None:
                raise ValueError(err or f"Invalid prior_batch_files path: {clean_raw}")
            if not target_p.is_file():
                continue
            norm_rel = self.paths.format_rel(target_p)
            if "/tests/" in f"/{norm_rel}" or target_p.name == "__init__.py":
                continue
            if target_p.suffix.lower() not in self._CODE_SIG_EXTS:
                continue
            if norm_rel not in by_rel:
                by_rel[norm_rel] = {
                    "rel_path": norm_rel,
                    "batch_ids": ["prior"],
                    "is_new": False,
                    "base_sha": "",
                }

        if not by_rel:
            return []
        merger = GitThreeWayMerger(self.paths)
        deltas_out: List[Dict[str, Any]] = []
        for norm_rel, spec in list(by_rel.items())[: self.MAX_PRIOR_DELTA_FILES]:
            abs_p = self.paths.projects_root / norm_rel
            try:
                cur_txt = abs_p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            cur_sigs = self.extractPublicSignatures(norm_rel, cur_txt)
            base_sha = str(spec.get("base_sha") or "").strip().lower()
            base_sigs: Optional[Dict[str, str]] = None
            if not spec.get("is_new") and len(base_sha) >= 12 and merger.has_cached_sha(base_sha):
                hit_sha, base_txt = merger.lookup_base_text(base_sha, rel_path=norm_rel)
                if base_txt is not None and hit_sha and hit_sha.startswith(base_sha[:12]):
                    base_sigs = self.extractPublicSignatures(norm_rel, base_txt)
            status, items = self._diffSignatureMaps(
                cur_sigs, base_sigs, is_new=bool(spec.get("is_new"))
            )
            if not items:
                continue
            deltas_out.append({
                "rel_path": norm_rel,
                "batch_ids": list(spec["batch_ids"]),
                "change_kind": status,
                "signatures": items[: self.MAX_PRIOR_DELTA_SYMS],
                "total_signatures": len(items),
            })
        return deltas_out

    @classmethod
    def formatPriorBatchDeltas(
        cls, deltas: Sequence[Mapping[str, Any]]
    ) -> str:
        """Render zero-backtick Prior-Batch Signature Deltas Markdown block."""
        rows: List[str] = []
        for item in list(deltas)[: cls.MAX_PRIOR_DELTA_FILES]:
            rel = str(item.get("rel_path") or "").replace("`", "").strip()
            sigs = [
                str(s).replace("`", "").replace("\u2014", "-").strip()
                for s in (item.get("signatures") or [])
                if str(s).strip()
            ]
            if not rel or not sigs:
                continue
            bids = ",".join(
                str(b).replace("`", "").strip()
                for b in (item.get("batch_ids") or ["prior"])
                if str(b).strip()
            ) or "prior"
            kind = str(item.get("change_kind") or "UPDATED").replace("`", "").strip()
            total = max(len(sigs), int(item.get("total_signatures") or len(sigs)))
            extra = f" (+{total - len(sigs)} more)" if total > len(sigs) else ""
            rows.append(f"- [{bids}] {rel} ({kind}): {'; '.join(sigs)}{extra}")
        if not rows:
            return ""
        return "### Prior-Batch Signature Deltas\n" + "\n".join(rows)

    def inspectCollaborators(
        self, target_files: Sequence[str], batch_prompt: str = "", active_kv_files: Optional[Sequence[str]] = None
    ) -> Dict[str, Any]:
        """Delegate unhydrated collaborator AST cards and import-cycle checks."""
        return CollaboratorAstCardBuilder(self.paths).inspect_collaborators(
            target_files, batch_prompt=batch_prompt, active_kv_files=active_kv_files
        )

    @classmethod
    def formatCollaboratorCards(
        cls, cards: Sequence[Mapping[str, Any]], cycle_warnings: Sequence[Mapping[str, Any]] = ()
    ) -> str:
        """Delegate zero-backtick collaborator AST card and cycle Markdown formatting."""
        return CollaboratorAstCardBuilder.format_markdown(cards, cycle_warnings)
