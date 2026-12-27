"""Plans >=750L monolith #Symbol slices (<=24 KB) and read-only prompt paths (<=40 KB)."""

import re
from pathlib import Path
from typing import Any, Dict, List, Mapping, Sequence, Set, Tuple

from .SymbolPatchApplier import SymbolPatchApplier
from .WorkspacePaths import WorkspacePaths

_QUALIFIED_IDENT_RE = re.compile(r"\b([A-Za-z_$][\w$]*\.[A-Za-z_$][\w$]*)\b")
_BARE_IDENT_RE = re.compile(r"\b([A-Za-z_$][\w$]{2,})\b")
_JS_CALL_LITERAL_RE = re.compile(r"\b(test|describe)\s*\(\s*(['\"])([^'\"\n]{1,160})\2")
_PROMPT_PATH_RE = re.compile(
    r"(?<![A-Za-z0-9_./:-])(?:\./)?([A-Za-z0-9_][A-Za-z0-9_.-]*(?:/[A-Za-z0-9_.-]+)*/[A-Za-z0-9_.-]*\.[A-Za-z0-9_]{1,16})(?![A-Za-z0-9_/-]|\.[A-Za-z0-9_])"
)


class BatchPromptSlicePlanner:
    """Matches prompt/title symbols on >=750L monoliths and read-only workspace paths."""

    MONOLITH_MIN_LINES = 750
    DEFAULT_SLICE_MAX_BYTES = 24 * 1024
    DEFAULT_READONLY_MAX_BYTES = 40 * 1024
    MAX_SLICE_SPECS = 24
    CODE_SUFFIXES = (".py", ".js", ".mjs", ".cjs")
    GENERIC_TOKENS = frozenset({
        "add", "all", "and", "any", "are", "batch", "call", "class", "code",
        "data", "def", "default", "dict", "else", "ensure", "file", "files",
        "for", "from", "func", "function", "get", "has", "import", "init",
        "into", "json", "keep", "key", "keys", "len", "let", "line", "lines",
        "list", "map", "match", "max", "med", "method", "min", "mode", "model",
        "new", "none", "not", "null", "obj", "one", "only", "opt", "opts",
        "out", "path", "paths", "plan", "prompt", "raw", "read", "rel", "res",
        "return", "run", "scan", "self", "set", "size", "slice", "slices",
        "spec", "specs", "src", "str", "test", "tests", "text", "that", "the",
        "this", "tier", "title", "true", "type", "update", "use", "val", "var",
        "when", "with", "write",
    })

    @classmethod
    def extract_prompt_tokens(cls, prompt_text: str = "", title: str = "") -> Dict[str, Any]:
        """Extract qualified symbols, bare identifiers, and JS call titles from text."""
        combined = f"{title or ''}\n{prompt_text or ''}"
        qualified: Set[str] = set()
        qualified_low: Set[str] = set()
        bare: Set[str] = set()
        bare_low: Set[str] = set()
        call_specs: Set[str] = set()
        for m in _JS_CALL_LITERAL_RE.finditer(combined):
            fn_name, title_txt = m.group(1), m.group(3).strip()
            if title_txt:
                call_specs.add(f"{fn_name}('{title_txt}')")
                call_specs.add(f'{fn_name}("{title_txt}")')
        for m in _QUALIFIED_IDENT_RE.finditer(combined):
            tok = m.group(1)
            qualified.add(tok)
            qualified_low.add(tok.lower())
        for m in _BARE_IDENT_RE.finditer(combined):
            tok = m.group(1)
            if tok.lower() not in cls.GENERIC_TOKENS:
                bare.add(tok)
                bare_low.add(tok.lower())
        return {
            "qualified": qualified,
            "qualified_low": qualified_low,
            "bare": bare,
            "bare_low": bare_low,
            "call_specs": call_specs,
            "combined": combined,
        }

    @classmethod
    def _rank_span_match(cls, span: Any, tokens: Mapping[str, Any], has_members: Set[str]) -> int:
        """Return match priority (1 highest, 3 lowest, 0 unmatched) for an indexed span."""
        sym = str(getattr(span, "symbol", "") or "").strip()
        kind = str(getattr(span, "kind", "") or "")
        name = str(getattr(span, "name", "") or "").strip()
        if not sym or sym == "__imports__":
            return 0
        if kind == "class" and sym in has_members:
            return 0
        if sym in tokens["call_specs"] or sym in tokens["qualified"]:
            return 1
        if sym.lower() in tokens["qualified_low"]:
            return 1
        if kind in ("function", "const", "variable", "section") and sym in tokens["bare"]:
            return 2
        if kind == "call" and sym.lower() in {c.lower() for c in tokens["call_specs"]}:
            return 1
        if "." in sym and name and len(name) >= 4 and name in tokens["bare"]:
            return 3
        if kind in ("function", "const", "variable") and len(sym) >= 4 and sym.lower() in tokens["bare_low"]:
            return 3
        return 0

    @classmethod
    def select_monolith_slices(
        cls,
        paths: WorkspacePaths,
        file_entries: Sequence[Mapping[str, Any]],
        prompt_text: str = "",
        title: str = "",
        max_bytes: int = DEFAULT_SLICE_MAX_BYTES,
    ) -> Dict[str, Any]:
        """Select #__imports__ plus up to max_bytes of prompt-matched #Symbol slices."""
        cap_bytes = max(0, int(max_bytes))
        tokens = cls.extract_prompt_tokens(prompt_text=prompt_text, title=title)
        slice_specs: List[str] = []
        matched_slices: List[Dict[str, Any]] = []
        monolith_files: List[str] = []
        seen_specs: Set[str] = set()
        used_bytes = 0

        for entry in file_entries:
            if not entry.get("exists"):
                continue
            rel = str(entry.get("rel_path") or "").strip().lstrip("./")
            lines = int(entry.get("lines") or 0)
            if not rel or lines < cls.MONOLITH_MIN_LINES:
                continue
            target_p, err = paths.resolve_safe_file_target(rel)
            if err is not None or target_p is None or not target_p.is_file():
                continue
            suffix = target_p.suffix.lower()
            if suffix not in cls.CODE_SUFFIXES:
                continue
            monolith_files.append(rel)
            norm = target_p.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
            spans, idx_err = SymbolPatchApplier.index_symbols(norm, suffix, include_call_spans=True)
            imp_spec = f"{rel}#__imports__"
            if imp_spec.lower() not in seen_specs and len(slice_specs) < cls.MAX_SLICE_SPECS:
                seen_specs.add(imp_spec.lower())
                slice_specs.append(imp_spec)
            if idx_err is not None or not spans:
                continue
            counts: Dict[str, int] = {}
            has_members: Set[str] = set()
            for sp in spans:
                counts[sp.symbol] = counts.get(sp.symbol, 0) + 1
                if sp.parent_class:
                    has_members.add(sp.parent_class)
            ranked: List[Tuple[int, int, Any, int]] = []
            for order_idx, sp in enumerate(spans):
                if counts.get(sp.symbol, 0) != 1:
                    continue
                rank = cls._rank_span_match(sp, tokens, has_members)
                if rank <= 0:
                    continue
                span_bytes = len(norm[sp.start_char : sp.end_char].encode("utf-8"))
                ranked.append((rank, order_idx, sp, span_bytes))
            ranked.sort(key=lambda item: (item[0], item[1]))
            for _rank, _idx, sp, span_bytes in ranked:
                if len(slice_specs) >= cls.MAX_SLICE_SPECS:
                    break
                spec = f"{rel}#{sp.symbol}"
                if spec.lower() in seen_specs:
                    continue
                if used_bytes + span_bytes > cap_bytes:
                    continue
                seen_specs.add(spec.lower())
                slice_specs.append(spec)
                used_bytes += span_bytes
                matched_slices.append({
                    "rel_path": rel,
                    "symbol": sp.symbol,
                    "spec": spec,
                    "bytes": span_bytes,
                    "start_line": sp.start_line,
                    "end_line": sp.end_line,
                })
        return {
            "monolith_files": monolith_files,
            "monolith_slice_specs": slice_specs,
            "monolith_slices": matched_slices,
            "monolith_slice_bytes": used_bytes,
        }

    @staticmethod
    def _is_utf8_text_file(file_path: Path) -> bool:
        """Return True when file_path contains readable non-binary UTF-8 text."""
        try:
            sample = file_path.read_bytes()[:4096]
        except OSError:
            return False
        if b"\x00" in sample:
            return False
        try:
            sample.decode("utf-8")
            return True
        except UnicodeDecodeError:
            return False

    @classmethod
    def extract_readonly_paths(
        cls,
        paths: WorkspacePaths,
        prompt_text: str = "",
        expected_files: Sequence[str] = (),
        active_kv_files: Sequence[str] = (),
        max_bytes: int = DEFAULT_READONLY_MAX_BYTES,
    ) -> Dict[str, Any]:
        """Extract existing workspace-relative paths from prompt_text up to max_bytes."""
        cap_bytes = max(0, int(max_bytes))
        excluded: Set[str] = set()
        for raw in expected_files:
            clean = str(raw or "").strip().lstrip("./").split("#", 1)[0].lower()
            if clean:
                excluded.add(clean)
        for raw in active_kv_files:
            item = str(raw or "").strip().lstrip("./")
            if item and "#" not in item:
                excluded.add(item.lower())

        readonly_files: List[str] = []
        readonly_entries: List[Dict[str, Any]] = []
        seen: Set[str] = set()
        used_bytes = 0
        for m in _PROMPT_PATH_RE.finditer(str(prompt_text or "")):
            cand = m.group(1).strip().lstrip("./")
            if not cand:
                continue
            target_p, err = paths.resolve_safe_file_target(cand)
            if err is not None or target_p is None or not target_p.is_file():
                continue
            norm_rel = paths.format_rel(target_p)
            low = norm_rel.lower()
            if low in excluded or low in seen:
                continue
            if not cls._is_utf8_text_file(target_p):
                continue
            try:
                sz = int(target_p.stat().st_size)
            except OSError:
                continue
            if sz <= 0 or used_bytes + sz > cap_bytes:
                continue
            text = target_p.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
            ln_cnt = len(text.splitlines()) if text else 0
            seen.add(low)
            used_bytes += sz
            readonly_files.append(norm_rel)
            readonly_entries.append({"rel_path": norm_rel, "bytes": sz, "lines": ln_cnt})
        return {
            "readonly_input_files": readonly_files,
            "readonly_input_entries": readonly_entries,
            "readonly_input_bytes": used_bytes,
        }

    @classmethod
    def plan_batch_hydration(
        cls,
        paths: WorkspacePaths,
        file_entries: Sequence[Mapping[str, Any]],
        prompt_text: str = "",
        title: str = "",
        expected_files: Sequence[str] = (),
        active_kv_files: Sequence[str] = (),
        slice_max_bytes: int = DEFAULT_SLICE_MAX_BYTES,
        readonly_max_bytes: int = DEFAULT_READONLY_MAX_BYTES,
    ) -> Dict[str, Any]:
        """Combine >=750L monolith slice specs and <=40 KB read-only prompt inputs."""
        sl = cls.select_monolith_slices(
            paths, file_entries, prompt_text=prompt_text, title=title, max_bytes=slice_max_bytes
        )
        ro = cls.extract_readonly_paths(
            paths,
            prompt_text=prompt_text,
            expected_files=expected_files or [str(f.get("rel_path") or "") for f in file_entries],
            active_kv_files=active_kv_files,
            max_bytes=readonly_max_bytes,
        )
        return {**sl, **ro}
