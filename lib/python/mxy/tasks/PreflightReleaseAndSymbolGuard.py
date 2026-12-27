"""Lockstep semver assertion surfacer and cross-batch symbol deletion guard."""

from __future__ import annotations

import ast
import re
import threading
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from .SprintStateLedger import SprintStateLedger
from .WorkspacePaths import WorkspacePaths

_LOCKSTEP_BASENAMES = frozenset({
    "changelog.md",
    "manifest.json",
    "project.json",
    "bump_version.py",
})
_PRIORITY_LOCKSTEP_TESTS = (
    "chatx/tests/javascript/mxy/chatx/TestGemxConfig.js",
    "chatx/tests/python/mxy/chatx/TestGemxConfig.py",
    "tasks/tests/python/mxy/tasks/TestHodoBridgeHandler.py",
    "tasks/tests/python/mxy/tasks/TestRuntimeVersionInspector.py",
    "tasks/tests/python/mxy/tasks/TestMxyReleaseCli.py",
)
_ASSERT_LINE_RE = re.compile(
    r"\b(?:self\.assert\w+|assert\.\w+|assert\b|expect\s*\()"
)
_VERSION_HINT_RE = re.compile(
    r"(?:BRIDGE_VERSION|manifest\.json|project\.json|bump_version|lockstep|semver|version)",
    re.IGNORECASE,
)
_JS_CLASS_RE = re.compile(r"\bclass\s+([A-Z][A-Za-z0-9_$]*)\b")
_JS_FN_RE = re.compile(r"\b(?:export\s+)?(?:async\s+)?function\s+([A-Za-z_$][\w$]*)\s*\(")
_JS_METHOD_RE = re.compile(
    r"^[ \t]{2,4}(?:static[ \t]+)?(?:async[ \t]+)?([A-Za-z_$][\w$]*)[ \t]*\(",
    re.MULTILINE,
)
_GENERIC_SYMBOLS = frozenset({
    "apply", "build", "cache", "check", "clear", "close", "count", "create",
    "delete", "entry", "error", "fetch", "files", "format", "guard", "handle",
    "index", "init", "items", "label", "level", "list", "load", "main", "match",
    "merge", "model", "parse", "paths", "print", "query", "queue", "read",
    "render", "reset", "result", "run", "save", "scope", "split", "start",
    "state", "status", "stop", "store", "sync", "test", "title", "token",
    "update", "value", "write",
})
_CODE_EXTS = frozenset({".py", ".js", ".mjs", ".cjs"})


class PreflightReleaseAndSymbolGuard:
    """Surfaces lockstep version test assertions and cross-batch symbol retention guards."""

    LOCKSTEP_WARNING_CODE = "LOCKSTEP_SEMVER_VERSION_GUARD"
    SYMBOL_WARNING_CODE = "CROSS_BATCH_SYMBOL_RETENTION"
    MAX_ASSERTION_PREVIEWS = 10
    MAX_PER_FILE_ASSERTIONS = 4
    MAX_PREVIEW_CHARS = 140
    MAX_SYMBOL_WARNINGS = 12
    _CACHE_LOCK = threading.Lock()
    _LOCKSTEP_CACHE: Dict[Tuple[str, int, int], Tuple[str, ...]] = {}
    _SYMBOL_CACHE: Dict[Tuple[str, int, int], Tuple[str, ...]] = {}

    def __init__(self, paths: WorkspacePaths) -> None:
        """Bind WorkspacePaths for lockstep version and sprint-ledger inspections."""
        self.paths = paths

    @classmethod
    def clear_cache(cls) -> None:
        """Clear all mtime-keyed lockstep assertion and defined-symbol caches."""
        with cls._CACHE_LOCK:
            cls._LOCKSTEP_CACHE.clear()
            cls._SYMBOL_CACHE.clear()

    @staticmethod
    def _clean_text(text: str) -> str:
        """Strip backticks and collapse whitespace into single spaces."""
        return re.sub(r"\s+", " ", str(text or "").replace("`", "")).strip()

    @classmethod
    def find_lockstep_trigger_files(cls, expected_files: Sequence[str]) -> List[str]:
        """Return expected_files matching CHANGELOG.md, manifest.json, project.json, or bump_version.py."""
        hits: List[str] = []
        seen: Set[str] = set()
        for raw in expected_files:
            norm = str(raw or "").strip().replace("\\", "/").lstrip("./")
            if not norm:
                continue
            base = Path(norm).name.lower()
            if base in _LOCKSTEP_BASENAMES and norm.lower() not in seen:
                seen.add(norm.lower())
                hits.append(norm)
        return hits

    @classmethod
    def _extract_version_assertions(cls, rel_path: str, abs_path: Path) -> List[str]:
        """Return mtime-cached lockstep version assertion preview lines from one test file."""
        try:
            st = abs_path.stat()
        except OSError:
            return []
        c_key = (str(abs_path.resolve()), int(st.st_mtime_ns), int(st.st_size))
        with cls._CACHE_LOCK:
            hit = cls._LOCKSTEP_CACHE.get(c_key)
        if hit is not None:
            return list(hit)
        try:
            lines = abs_path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return []
        previews: List[str] = []
        recent_ver_line = -10
        for idx, raw_ln in enumerate(lines, 1):
            clean = cls._clean_text(raw_ln)
            if not clean or clean.startswith(("#", "//", "/*", "*")):
                continue
            has_ver = bool(_VERSION_HINT_RE.search(clean))
            if has_ver:
                recent_ver_line = idx
            if _ASSERT_LINE_RE.search(clean) and (has_ver or idx - recent_ver_line <= 4):
                if len(clean) > cls.MAX_PREVIEW_CHARS:
                    clean = clean[: cls.MAX_PREVIEW_CHARS - 3].rstrip() + "..."
                previews.append(f"{rel_path}:L{idx}: {clean}")
                if len(previews) >= cls.MAX_PER_FILE_ASSERTIONS:
                    break
        with cls._CACHE_LOCK:
            cls._LOCKSTEP_CACHE[c_key] = tuple(previews)
        return previews

    def _discover_lockstep_test_files(self, triggered_files: Sequence[str]) -> List[Tuple[str, Path]]:
        """Locate per-project version test suites scoped strictly to touched projects."""
        root = self.paths.projects_root
        out: List[Tuple[str, Path]] = []
        seen: Set[str] = set()

        def _add(rel: str) -> None:
            norm = rel.replace("\\", "/").lstrip("./")
            low = norm.lower()
            if low in seen:
                return
            abs_p = (root / norm).resolve()
            try:
                abs_p.relative_to(root.resolve())
            except ValueError:
                return
            if abs_p.is_file() and not abs_p.is_symlink():
                seen.add(low)
                out.append((norm, abs_p))

        projs = {
            norm.split("/", 1)[0]
            for norm in triggered_files
            if "/" in norm
        }
        for rel in _PRIORITY_LOCKSTEP_TESTS:
            rel_proj = rel.split("/", 1)[0] if "/" in rel else ""
            if not projs or rel_proj in projs:
                _add(rel)
        for proj in sorted(projs):
            t_root = root / proj / "tests"
            if not t_root.is_dir():
                continue
            for pat in (
                "Test*Config*.py",
                "Test*Config*.js",
                "Test*Version*.py",
                "Test*Semver*.py",
                "Test*Release*.py",
            ):
                for fp in sorted(t_root.rglob(pat)):
                    if fp.is_file() and "__pycache__" not in fp.parts:
                        _add(self.paths.format_rel(fp))
        return out

    def inspect_lockstep_semver(self, expected_files: Sequence[str]) -> Optional[Dict[str, Any]]:
        """Surface per-project version test assertions for touched version files."""
        triggered = self.find_lockstep_trigger_files(expected_files)
        if not triggered:
            return None
        projs = sorted({norm.split("/", 1)[0] for norm in triggered if "/" in norm})
        suites: List[str] = []
        assertions: List[str] = []
        for rel, abs_p in self._discover_lockstep_test_files(triggered):
            found = self._extract_version_assertions(rel, abs_p)
            if found:
                suites.append(rel)
                for line in found:
                    if len(assertions) < self.MAX_ASSERTION_PREVIEWS:
                        assertions.append(line)
        default_suites = [
            Path(rel).stem
            for rel in _PRIORITY_LOCKSTEP_TESTS
            if not projs or rel.split("/", 1)[0] in projs
        ]
        suite_names = [Path(s).stem for s in suites] or default_suites or ["TestProjectSemverBumper"]
        scope_label = ", ".join(projs) if projs else "workspace"
        msg = (
            f"Versioned files for {scope_label} ({', '.join(triggered)}) modified; "
            f"keep intra-project version constants aligned with {', '.join(suite_names)}."
        )
        return {
            "code": self.LOCKSTEP_WARNING_CODE,
            "projects": projs,
            "triggered_files": triggered,
            "test_suites": suites,
            "assertions": assertions,
            "message": msg,
        }

    @classmethod
    def _extract_defined_symbols(cls, abs_path: Path) -> List[str]:
        """Extract mtime-cached public class, method, constant, and function names."""
        sfx = abs_path.suffix.lower()
        if sfx not in _CODE_EXTS or not abs_path.is_file() or abs_path.is_symlink():
            return []
        try:
            st = abs_path.stat()
        except OSError:
            return []
        c_key = (str(abs_path.resolve()), int(st.st_mtime_ns), int(st.st_size))
        with cls._CACHE_LOCK:
            hit = cls._SYMBOL_CACHE.get(c_key)
        if hit is not None:
            return list(hit)
        try:
            src = abs_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return []
        syms: List[str] = []
        seen: Set[str] = set()

        def _push(name: str) -> None:
            if not name or name.startswith("_") or name in seen:
                return
            low = name.lower()
            is_pascal = name[0].isupper() and any(c.islower() for c in name)
            if not is_pascal and (len(name) < 5 or low in _GENERIC_SYMBOLS):
                return
            seen.add(name)
            syms.append(name)

        if sfx == ".py":
            try:
                tree = ast.parse(src)
            except SyntaxError:
                tree = None
            if tree is not None:
                for node in tree.body:
                    if isinstance(node, ast.ClassDef):
                        _push(node.name)
                        for item in node.body:
                            if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                                _push(item.name)
                            elif isinstance(item, ast.Assign):
                                for tgt in item.targets:
                                    if isinstance(tgt, ast.Name) and tgt.id.isupper():
                                        _push(tgt.id)
                            elif isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
                                if item.target.id.isupper():
                                    _push(item.target.id)
                    elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        _push(node.name)
        else:
            for m in _JS_CLASS_RE.finditer(src):
                _push(m.group(1))
            for m in _JS_FN_RE.finditer(src):
                _push(m.group(1))
            for m in _JS_METHOD_RE.finditer(src):
                if m.group(1) != "constructor":
                    _push(m.group(1))

        with cls._CACHE_LOCK:
            cls._SYMBOL_CACHE[c_key] = tuple(syms)
        return syms

    def _resolve_remaining_batches(
        self,
        sprint_id: str = "",
        batch_id: str = "",
        remaining_batches: Optional[Sequence[Mapping[str, Any]]] = None,
        session_id: Optional[str] = None,
        tab_id: Optional[Any] = None,
        chat_scope: Optional[str] = None,
    ) -> List[Mapping[str, Any]]:
        """Resolve remaining non-terminal sprint batches from explicit input or ledger."""
        terminal = {"DONE", "SKIPPED"}
        if remaining_batches is not None:
            return [
                b for b in remaining_batches
                if isinstance(b, Mapping)
                and str(b.get("status") or "PENDING").strip().upper() not in terminal
            ]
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
            (i for i, b in enumerate(batches) if bid_low and str(b.get("id") or "").strip().lower() == bid_low),
            None,
        )
        if match_idx is not None:
            tail = batches[match_idx + 1 :]
        else:
            cur_idx = int(ledger.get("current_batch_index") or 0)
            tail = batches[cur_idx + 1 :]
        return [
            b for b in tail
            if str(b.get("status") or "PENDING").strip().upper() not in terminal
        ]

    def inspect_symbol_retention(
        self,
        expected_files: Sequence[str],
        sprint_id: str = "",
        batch_id: str = "",
        remaining_batches: Optional[Sequence[Mapping[str, Any]]] = None,
        session_id: Optional[str] = None,
        tab_id: Optional[Any] = None,
        chat_scope: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Warn when intra-project symbols in expected_files are referenced by remaining batches."""
        rem_batches = self._resolve_remaining_batches(
            sprint_id=sprint_id,
            batch_id=batch_id,
            remaining_batches=remaining_batches,
            session_id=session_id,
            tab_id=tab_id,
            chat_scope=chat_scope,
        )
        if not rem_batches:
            return []
        batch_blobs: List[Tuple[str, str]] = []
        for idx, b in enumerate(rem_batches, 1):
            b_id = str(b.get("id") or f"R{idx}").strip()
            exp_txt = " ".join(str(x) for x in (b.get("expected_files") or []))
            blob = f"{b.get('title') or ''} {b.get('prompt') or ''} {exp_txt}"
            if blob.strip():
                batch_blobs.append((b_id, blob))
        if not batch_blobs:
            return []

        warnings: List[Dict[str, Any]] = []
        seen_keys: Set[Tuple[str, str]] = set()
        for raw_rel in expected_files:
            norm_rel = str(raw_rel or "").strip().replace("\\", "/").lstrip("./")
            if not norm_rel or "/tests/" in f"/{norm_rel}":
                continue
            abs_p = (self.paths.projects_root / norm_rel).resolve()
            try:
                abs_p.relative_to(self.paths.projects_root.resolve())
            except ValueError:
                continue
            for sym in self._extract_defined_symbols(abs_p):
                if (norm_rel, sym) in seen_keys:
                    continue
                sym_re = re.compile(rf"\b{re.escape(sym)}\b")
                hit_ids = [b_id for b_id, blob in batch_blobs if sym_re.search(blob)]
                if not hit_ids:
                    continue
                seen_keys.add((norm_rel, sym))
                ids_s = ", ".join(hit_ids)
                warnings.append({
                    "code": self.SYMBOL_WARNING_CODE,
                    "source_file": norm_rel,
                    "symbol": sym,
                    "remaining_batch_ids": hit_ids,
                    "message": (
                        f"Retain {sym} in {norm_rel}: still referenced by remaining "
                        f"batch(es) {ids_s}; do not delete or rename prematurely."
                    ),
                })
                if len(warnings) >= self.MAX_SYMBOL_WARNINGS:
                    return warnings
        return warnings

    @classmethod
    def format_markdown(
        cls,
        semver_advisory: Optional[Mapping[str, Any]] = None,
        symbol_warnings: Sequence[Mapping[str, Any]] = (),
    ) -> str:
        """Render zero-backtick Markdown sections for lockstep semver and symbol retention."""
        sections: List[str] = []
        if semver_advisory:
            lines = ["### Lockstep Semver Version Guard"]
            msg = cls._clean_text(str(semver_advisory.get("message") or ""))
            if msg:
                lines.append(f"- [{semver_advisory.get('code', cls.LOCKSTEP_WARNING_CODE)}] {msg}")
            for preview in list(semver_advisory.get("assertions") or [])[: cls.MAX_ASSERTION_PREVIEWS]:
                clean_p = cls._clean_text(str(preview))
                if clean_p:
                    lines.append(f"  - {clean_p}")
            if len(lines) > 1:
                sections.append("\n".join(lines))
        if symbol_warnings:
            lines = ["### Cross-Batch Symbol Deletion Guard"]
            for warn in list(symbol_warnings)[: cls.MAX_SYMBOL_WARNINGS]:
                msg = cls._clean_text(str(warn.get("message") or ""))
                if msg:
                    lines.append(f"- [{warn.get('code', cls.SYMBOL_WARNING_CODE)}] {msg}")
            if len(lines) > 1:
                sections.append("\n".join(lines))
        return "\n\n".join(sections)

    def inspect_batch_guards(
        self,
        expected_files: Sequence[str],
        sprint_id: str = "",
        batch_id: str = "",
        remaining_batches: Optional[Sequence[Mapping[str, Any]]] = None,
        session_id: Optional[str] = None,
        tab_id: Optional[Any] = None,
        chat_scope: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Run lockstep semver and cross-batch symbol retention guards in one pass."""
        semver = self.inspect_lockstep_semver(expected_files)
        sym_warns = self.inspect_symbol_retention(
            expected_files,
            sprint_id=sprint_id,
            batch_id=batch_id,
            remaining_batches=remaining_batches,
            session_id=session_id,
            tab_id=tab_id,
            chat_scope=chat_scope,
        )
        return {
            "lockstep_semver_advisory": semver,
            "cross_batch_symbol_warnings": sym_warns,
            "markdown": self.format_markdown(semver, sym_warns),
        }
