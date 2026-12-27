"""Headless Python unittest and Node --test traceback symbol-slice extractor."""

import ast
import hashlib
import re
import threading
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple
from urllib.parse import unquote, urlparse

from mxy.tasks.SymbolPatchApplier import SymbolPatchApplier, SymbolSpan
from mxy.tasks.WorkspacePaths import WorkspacePaths


class TracebackSliceExtractor:
    """Extracts deduplicated workspace #Symbol slices from Python and Node failure logs."""

    DEFAULT_MAX_SLICES = 8
    DEFAULT_MAX_TOTAL_BYTES = 32768
    DEFAULT_MAX_SINGLE_SLICE_BYTES = 20480
    DEFAULT_MAX_FULL_SPAN_LINES = 180
    FALLBACK_WINDOW_RADIUS = 20

    PY_TRACE_LINE_RE = re.compile(
        r'^\s*File\s+"([^"]+)",\s+line\s+(\d+)(?:,\s+in\s+([A-Za-z0-9_<>$]+))?'
    )
    NODE_STACK_PAREN_RE = re.compile(
        r"^\s*at\s+([^\s(]+)\s+\((.+?):(\d+):(\d+)\)\s*$"
    )
    NODE_STACK_BARE_RE = re.compile(
        r"^\s*at\s+(.+?):(\d+):(\d+)\s*$"
    )
    COLON_FILE_LINE_RE = re.compile(
        r"^\s*((?:file://|/)[^\s:]+|[A-Za-z0-9_.-]+/[A-Za-z0-9_./-]+\.(?:py|js|mjs|cjs)):(\d+)(?::\d+)?\b"
    )

    MEMO_MAX_ENTRIES = 64
    _MEMO_LOCK = threading.Lock()
    _SLICE_MEMO: Dict[Tuple[str, int], Dict[str, Any]] = {}

    @staticmethod
    def compute_log_memo_key(
        raw_log_text: str,
        log_sha12: Optional[str] = None,
        log_bytes: Optional[int] = None,
    ) -> Tuple[str, int]:
        """Compute canonical (log_sha12, log_bytes) key for failure logs."""
        clean_sha = str(log_sha12 or "").strip().lower()[:12]
        valid_bytes = (
            isinstance(log_bytes, int)
            and not isinstance(log_bytes, bool)
            and log_bytes >= 0
        )
        if clean_sha and valid_bytes:
            return clean_sha, int(log_bytes)  # type: ignore[arg-type]
        encoded = str(raw_log_text or "").encode("utf-8", errors="replace")
        sha12 = clean_sha or hashlib.sha256(encoded).hexdigest()[:12]
        byte_count = int(log_bytes) if valid_bytes else len(encoded)  # type: ignore[arg-type]
        return sha12, byte_count

    @classmethod
    def clear_memo_cache(cls) -> None:
        """Clear the process-wide memoized traceback slice cache."""
        with cls._MEMO_LOCK:
            cls._SLICE_MEMO.clear()

    def _memo_config_sig(self) -> Tuple[Any, ...]:
        """Build configuration tuple isolating workspace roots and caps."""
        return (
            str(self.paths.projects_root),
            self.max_slices,
            self.max_total_bytes,
            self.max_single_slice_bytes,
            self.max_full_span_lines,
        )

    def _compute_source_stamp(
        self, slices: Sequence[Mapping[str, Any]]
    ) -> Tuple[Tuple[str, int, int], ...]:
        """Stat referenced slice files so source edits invalidate stale spans."""
        seen: Dict[str, Tuple[int, int]] = {}
        for item in slices:
            rel_p = str(item.get("rel_path") or "")
            if not rel_p or rel_p in seen:
                continue
            cand = self.paths.projects_root / rel_p
            try:
                st = cand.stat()
                seen[rel_p] = (int(st.st_mtime_ns), int(st.st_size))
            except OSError:
                seen[rel_p] = (-1, -1)
        return tuple((rel_p, meta[0], meta[1]) for rel_p, meta in sorted(seen.items()))

    def __init__(
        self,
        paths: WorkspacePaths,
        max_slices: int = DEFAULT_MAX_SLICES,
        max_total_bytes: int = DEFAULT_MAX_TOTAL_BYTES,
        max_single_slice_bytes: int = DEFAULT_MAX_SINGLE_SLICE_BYTES,
        max_full_span_lines: int = DEFAULT_MAX_FULL_SPAN_LINES,
    ) -> None:
        """Bind WorkspacePaths and output slice count, line, and byte ceilings."""
        self.paths = paths
        self.max_slices = max(1, int(max_slices))
        self.max_total_bytes = max(1024, int(max_total_bytes))
        self.max_single_slice_bytes = max(512, int(max_single_slice_bytes))
        self.max_full_span_lines = max(20, int(max_full_span_lines))

    def _resolve_workspace_path(self, raw_path_token: str) -> Optional[Tuple[str, Path]]:
        """Normalize raw_path_token (including file:// URLs) strictly inside projects_root."""
        token = str(raw_path_token or "").strip().strip("'").strip('"')
        if not token or token.startswith(("node:", "<")):
            return None
        if token.startswith("file://"):
            parsed = urlparse(token)
            token = unquote(parsed.path or "")
        if "\x00" in token:
            return None

        cand_abs: Optional[Path] = None
        if token.startswith("/"):
            try:
                resolved = Path(token).resolve()
                rel_to_root = resolved.relative_to(self.paths.projects_root)
                rel_str = str(rel_to_root).replace("\\", "/")
                safe_p, err = self.paths.resolve_safe_file_target(rel_str)
                if err is None and safe_p is not None:
                    cand_abs = safe_p
            except (OSError, ValueError):
                return None
        else:
            safe_p, err = self.paths.resolve_safe_file_target(token)
            if err is None and safe_p is not None:
                cand_abs = safe_p

        if cand_abs is None or not cand_abs.is_file():
            return None
        if not SymbolPatchApplier.supports_path(cand_abs):
            return None
        return self.paths.format_rel(cand_abs), cand_abs

    @classmethod
    def _parse_line_frame(cls, raw_line: str) -> Optional[Tuple[str, int, str]]:
        """Extract (raw_path, line_no, function_hint) from one Python or Node traceback line."""
        stripped = raw_line.lstrip()
        line = stripped[2:] if stripped.startswith("E|") else raw_line

        m_py = cls.PY_TRACE_LINE_RE.match(line)
        if m_py:
            return m_py.group(1), int(m_py.group(2)), (m_py.group(3) or "").strip()

        m_np = cls.NODE_STACK_PAREN_RE.match(line)
        if m_np:
            return m_np.group(2), int(m_np.group(3)), m_np.group(1).strip()

        m_nb = cls.NODE_STACK_BARE_RE.match(line)
        if m_nb:
            return m_nb.group(1).strip(), int(m_nb.group(2)), ""

        m_col = cls.COLON_FILE_LINE_RE.match(line)
        if m_col:
            return m_col.group(1).strip(), int(m_col.group(2)), ""
        return None

    def parse_workspace_frames(self, raw_log_text: str) -> List[Dict[str, Any]]:
        """Parse and prioritize failing workspace frames from Python and Node logs."""
        norm_log = str(raw_log_text or "").replace("\r\n", "\n").replace("\r", "\n")
        raw_frames: List[Dict[str, Any]] = []
        for seq_idx, ln in enumerate(norm_log.split("\n")):
            parsed = self._parse_line_frame(ln)
            if parsed is None:
                continue
            raw_path, line_no, fn_hint = parsed
            if line_no < 1:
                continue
            resolved = self._resolve_workspace_path(raw_path)
            if resolved is None:
                continue
            rel_path, abs_path = resolved
            is_test_file = "/tests/" in f"/{rel_path}" or abs_path.name.startswith("Test")
            raw_frames.append(
                {
                    "seq": seq_idx,
                    "rel_path": rel_path,
                    "abs_path": abs_path,
                    "line_no": line_no,
                    "function_hint": fn_hint,
                    "is_test_file": is_test_file,
                }
            )

        raw_frames.sort(
            key=lambda item: (1 if item["is_test_file"] else 0, -int(item["seq"]))
        )
        return raw_frames

    @staticmethod
    def _select_innermost_span(
        spans: Sequence[SymbolSpan], line_no: int
    ) -> Optional[SymbolSpan]:
        """Return the narrowest callable, JS call/section, or class span around line_no."""
        callable_kinds = ("method", "function", "call_span")
        allowed_kinds = callable_kinds + ("section", "class")
        enclosing = [
            sp
            for sp in spans
            if sp.kind in allowed_kinds and sp.start_line <= line_no <= sp.end_line
        ]
        if not enclosing:
            return None

        def span_rank(sp: SymbolSpan) -> Tuple[int, int, int]:
            tier = 0 if sp.kind in callable_kinds else (1 if sp.kind == "section" else 2)
            return (tier, sp.end_line - sp.start_line, -sp.start_line)

        enclosing.sort(key=span_rank)
        return enclosing[0]

    @staticmethod
    def _resolve_py_ast_symbol(norm_src: str, line_no: int) -> Optional[str]:
        """Resolve enclosing Python AST function or Class.method selector for line_no."""
        try:
            tree = ast.parse(norm_src)
        except SyntaxError:
            return None
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                s_ln = min([node.lineno] + [d.lineno for d in node.decorator_list])
                e_ln = getattr(node, "end_lineno", None) or node.lineno
                if s_ln <= line_no <= e_ln:
                    return node.name
            elif isinstance(node, ast.ClassDef):
                for member in node.body:
                    if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        ms_ln = min([member.lineno] + [d.lineno for d in member.decorator_list])
                        me_ln = getattr(member, "end_lineno", None) or member.lineno
                        if ms_ln <= line_no <= me_ln:
                            return f"{node.name}.{member.name}"
        return None

    def _build_line_window_slice(
        self,
        rel_path: str,
        norm_src: str,
        line_no: int,
        function_hint: str,
        fallback_symbol: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """Build a byte-bounded line-window slice when >180L or no enclosing symbol exists."""
        lines = norm_src.split("\n")
        if lines and lines[-1] == "":
            lines = lines[:-1]
        if not lines:
            return None
        clamped_line = min(max(1, line_no), len(lines))
        patch_sel = f"@@ replace {fallback_symbol}" if fallback_symbol else None
        patch_tgt = f"[PATCH:{rel_path}] {patch_sel}" if patch_sel else f"[FILE:{rel_path}]"
        for radius in range(self.FALLBACK_WINDOW_RADIUS, -1, -1):
            start_ln = max(1, clamped_line - radius)
            end_ln = min(len(lines), clamped_line + radius)
            snippet = "\n".join(lines[start_ln - 1 : end_ln]) + "\n"
            encoded = snippet.encode("utf-8")
            if len(encoded) <= self.max_single_slice_bytes:
                return {
                    "spec": f"{rel_path}:L{start_ln}-L{end_ln}",
                    "rel_path": rel_path,
                    "symbol": None,
                    "patch_selector": patch_sel,
                    "patch_target": patch_tgt,
                    "kind": "line_window",
                    "error_line": line_no,
                    "function_hint": function_hint,
                    "start_line": start_ln,
                    "end_line": end_ln,
                    "bytes": len(encoded),
                    "sha256": hashlib.sha256(encoded).hexdigest(),
                    "content": snippet,
                }
        return None

    def _extract_slice_for_frame(
        self,
        frame: Mapping[str, Any],
        file_cache: Dict[str, Tuple[str, Optional[List[SymbolSpan]]]],
    ) -> Optional[Dict[str, Any]]:
        """Extract complete <=180L enclosing symbol/call span or fall back to line window."""
        rel_path = str(frame["rel_path"])
        abs_path: Path = frame["abs_path"]
        line_no = int(frame["line_no"])
        fn_hint = str(frame.get("function_hint") or "")
        ext = abs_path.suffix.lower()

        if rel_path not in file_cache:
            try:
                raw_src = abs_path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                return None
            norm_src = raw_src.replace("\r\n", "\n").replace("\r", "\n")
            spans, _ = SymbolPatchApplier.index_symbols(norm_src, ext, include_call_spans=True)
            file_cache[rel_path] = (norm_src, spans)

        norm_src, spans = file_cache[rel_path]
        chosen_span = self._select_innermost_span(spans, line_no) if spans else None
        if ext == ".py" and (chosen_span is None or chosen_span.kind == "class") and spans:
            ast_sym = self._resolve_py_ast_symbol(norm_src, line_no)
            if ast_sym is not None:
                ast_hit = [s for s in spans if s.symbol == ast_sym]
                if len(ast_hit) == 1:
                    chosen_span = ast_hit[0]

        fallback_sym: Optional[str] = None
        if chosen_span is not None and spans is not None:
            is_unique = sum(1 for s in spans if s.symbol == chosen_span.symbol) == 1
            if is_unique and chosen_span.kind != "class":
                fallback_sym = chosen_span.symbol
            span_lines = chosen_span.end_line - chosen_span.start_line + 1
            if is_unique and span_lines <= self.max_full_span_lines:
                slice_info, s_err = SymbolPatchApplier.extract_symbol_slice(
                    norm_src, ext, chosen_span.symbol
                )
                if s_err is None and slice_info is not None:
                    content = str(slice_info["content"])
                    encoded = content.encode("utf-8")
                    s_ln = int(slice_info["start_line"])
                    e_ln = int(slice_info["end_line"])
                    if (e_ln - s_ln + 1) <= self.max_full_span_lines and len(encoded) <= self.max_single_slice_bytes:
                        patch_sel = f"@@ replace {chosen_span.symbol}"
                        return {
                            "spec": f"{rel_path}#{chosen_span.symbol}",
                            "rel_path": rel_path,
                            "symbol": chosen_span.symbol,
                            "patch_selector": patch_sel,
                            "patch_target": f"[PATCH:{rel_path}] {patch_sel}",
                            "kind": str(slice_info["kind"]),
                            "error_line": line_no,
                            "function_hint": fn_hint,
                            "start_line": s_ln,
                            "end_line": e_ln,
                            "bytes": len(encoded),
                            "sha256": hashlib.sha256(encoded).hexdigest(),
                            "content": content,
                        }

        return self._build_line_window_slice(
            rel_path, norm_src, line_no, fn_hint, fallback_symbol=fallback_sym
        )

    def extract_from_text(
        self,
        raw_log_text: str,
        log_sha12: Optional[str] = None,
        log_bytes: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """Extract or return memoized workspace code slices from raw_log_text."""
        if not raw_log_text or not raw_log_text.strip():
            return []
        memo_key = self.compute_log_memo_key(
            raw_log_text, log_sha12=log_sha12, log_bytes=log_bytes
        )
        cfg_sig = self._memo_config_sig()
        cached_slices: Optional[List[Dict[str, Any]]] = None
        cached_stamp: Optional[Tuple[Tuple[str, int, int], ...]] = None
        with self._MEMO_LOCK:
            hit = self._SLICE_MEMO.get(memo_key)
            if hit is not None and hit.get("cfg") == cfg_sig:
                self._SLICE_MEMO.pop(memo_key, None)
                self._SLICE_MEMO[memo_key] = hit
                cached_slices = [dict(s) for s in hit["slices"]]
                cached_stamp = hit["src_stamp"]
        if (
            cached_slices is not None
            and cached_stamp is not None
            and self._compute_source_stamp(cached_slices) == cached_stamp
        ):
            return cached_slices

        frames = self.parse_workspace_frames(raw_log_text)
        slices: List[Dict[str, Any]] = []
        if frames:
            file_cache: Dict[str, Tuple[str, Optional[List[SymbolSpan]]]] = {}
            seen_specs: set[str] = set()
            used_bytes = 0
            for frame in frames:
                if len(slices) >= self.max_slices:
                    break
                candidate = self._extract_slice_for_frame(frame, file_cache)
                if candidate is None:
                    continue
                spec = str(candidate["spec"])
                if spec in seen_specs:
                    continue
                cand_bytes = int(candidate["bytes"])
                if used_bytes + cand_bytes > self.max_total_bytes:
                    continue
                seen_specs.add(spec)
                used_bytes += cand_bytes
                slices.append(candidate)

        src_stamp = self._compute_source_stamp(slices)
        stored = [dict(s) for s in slices]
        with self._MEMO_LOCK:
            self._SLICE_MEMO.pop(memo_key, None)
            while len(self._SLICE_MEMO) >= self.MEMO_MAX_ENTRIES:
                oldest_key = next(iter(self._SLICE_MEMO))
                self._SLICE_MEMO.pop(oldest_key, None)
            self._SLICE_MEMO[memo_key] = {
                "cfg": cfg_sig,
                "src_stamp": src_stamp,
                "slices": stored,
            }
        return [dict(s) for s in stored]

    @classmethod
    def format_slices_markdown(cls, slices: Sequence[Mapping[str, Any]]) -> str:
        """Format extracted traceback slices with exact surgical PATCH target selectors."""
        if not slices:
            return ""
        fence = "`" * 4
        blocks: List[str] = []
        for item in slices:
            spec = str(item.get("spec") or item.get("rel_path") or "")
            start_ln = int(item.get("start_line") or 1)
            end_ln = int(item.get("end_line") or start_ln)
            err_ln = int(item.get("error_line") or start_ln)
            rel_p = str(item.get("rel_path") or "")
            sym = item.get("symbol")
            patch_tgt = str(
                item.get("patch_target")
                or (f"[PATCH:{rel_p}] @@ replace {sym}" if sym else f"[FILE:{rel_p}]")
            )
            lang = "python" if rel_p.endswith(".py") else "javascript"
            body = str(item.get("content") or "").rstrip("\n")
            blocks.append(
                f"#### Slice {spec} (L{start_ln}-L{end_ln}, failing line L{err_ln} | PATCH target: {patch_tgt})\n"
                f"{fence}{lang}\n{body}\n{fence}"
            )
        return "\n\n".join(blocks) + "\n"
