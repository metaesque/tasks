"""In-memory text normalizer, 80-col formatter, and syntax validator for Mode B."""

import ast
import hashlib
import json
import math
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple


class CodeValidator:
    """Validates and optionally formats Python, JSON, JS, and Markdown payloads."""

    BOM = "\ufeff"
    ZWSP = "\u200b"
    NBSP = "\u00a0"
    PIPE_ESCAPE_SEQ = "\\" + "vert{}"
    MAX_BOLD_LEAD_IN_CHARS = 100
    DEFAULT_FORMAT_LINE_WIDTH = 80
    CLASS_CLIFF_MIN = 751
    CLASS_CLIFF_MAX = 775
    METHOD_CLIFF_MIN = 111
    METHOD_CLIFF_MAX = 122
    COMPACT_CALL_WIDTH = 100
    CALL_OPEN_RE = re.compile(r"[A-Za-z0-9_$]\($")
    LITERAL_OPEN_RE = re.compile(r"(?:[=:,(\[]|\breturn)\s*[(\[{]$")
    CLIFF_OVERFLOW_RATIO = 1.15
    STAGE_FN_RE = re.compile(r"(?:^|\.)_install\w*Stage$")
    CODE_PIPE_ESCAPE_EXTS = (
        ".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".json", ".sh", ".css", ".html",
    )
    STREAM_URL_LINK_RE = re.compile(
        r"\[(https?://[^\s\[\]()]+)\]\(https?://[^\s\[\]()]+(?:\*\))?\)"
    )
    INLINE_BACKTICK_SPAN_RE = re.compile(r"(?<!`)(`[^`\n]+`)(?!`)")
    MD_FENCE_RE = re.compile(r"^[ \t]*(`{3,}|~{3,})")
    MD_BOLD_LEAD_IN_RE = re.compile(
        r"^[ \t]*(?:[-*+]|\d+[.)])[ \t]+(?:\x5b[ xX]\x5d[ \t]+)?\*\*(?!\*)((?:(?!\*\*)[^\n])+?)\*\*"
    )
    MAIN_WORLD_MARKERS = ("getMainWorldBootstrap", "Function.prototype.toString", "_NATIVE_FN_TO_STRING")
    _JS_SYNTAX_CACHE: Dict[Tuple[str, str], Optional[str]] = {}
    _MAX_JS_CACHE_ENTRIES: int = 2048

    def __init__(
        self,
        which_fn: Optional[Callable[[str], Optional[str]]] = None,
        run_cmd: Optional[Callable[..., subprocess.CompletedProcess[str]]] = None,
        auto_format: bool = False,
    ) -> None:
        """Bind optional binary lookup, subprocess runner, and ingest auto_format flag."""
        self.which_fn: Callable[[str], Optional[str]] = which_fn or shutil.which
        self.run_cmd: Callable[..., subprocess.CompletedProcess[str]] = run_cmd or subprocess.run
        self.auto_format: bool = bool(auto_format)

    @classmethod
    def clear_js_syntax_cache(cls) -> None:
        """Clear the in-memory JavaScript syntax validation cache."""
        cls._JS_SYNTAX_CACHE.clear()

    def clean_zero_width(self, text: str) -> str:
        """Strip BOM and zero-width spaces and normalize non-breaking spaces."""
        return text.replace(self.BOM, "").replace(self.ZWSP, "").replace(self.NBSP, " ")

    def unescape_brackets(self, text: str) -> str:
        """Unescape markdown-escaped square brackets (\\[and\\])."""
        return text.replace("\\[", "[").replace("\\]", "]")

    def normalize_pipe_escapes(self, text: str) -> str:
        """Normalize LaTeX pipe-escape corruption back to ASCII |."""
        return text.replace(self.PIPE_ESCAPE_SEQ, "|") if self.PIPE_ESCAPE_SEQ in text else text

    def unwrap_stream_links(self, text: str) -> str:
        """Strip chat-stream https://... auto-links inside non-prose files."""
        return self.STREAM_URL_LINK_RE.sub(r"\1", text)

    def unwrap_inline_code_stream_links(self, text: str) -> str:
        """Strip chat-stream https://... auto-links inside Markdown code spans."""
        return self.INLINE_BACKTICK_SPAN_RE.sub(
            lambda m: self.STREAM_URL_LINK_RE.sub(r"\1", m.group(1)), text
        )

    def count_leading_backticks(self, line: str) -> int:
        """Count consecutive leading backtick characters on a line."""
        cnt = 0
        for ch in line:
            if ch == "`":
                cnt += 1
            else:
                break
        return cnt

    def strip_outer_fence(self, lines: List[str]) -> List[str]:
        """Strip a wrapping 3+, 4+, or 5+ backtick fence around a line list."""
        if len(lines) < 2:
            return lines
        first, last = lines[0].strip(), lines[-1].strip()
        n_open, n_close = self.count_leading_backticks(first), self.count_leading_backticks(last)
        if n_open >= 3 and n_close >= n_open and last == ("`" * n_close):
            return lines[1:-1]
        return lines

    def normalize_chunk(self, target_path: Path, raw_content: str) -> str:
        """Normalize line endings, BOM, outer fences, pipe escapes, and MD lead-ins."""
        norm = raw_content.replace("\r\n", "\n").replace("\r", "\n")
        if norm.startswith(self.BOM):
            norm = norm[1:]
        ext = target_path.suffix.lower()
        if ext in (".md", ".markdown"):
            norm = self.unwrap_inline_code_stream_links(norm)
            norm = self._unbold_markdown_parentheticals(norm)
        elif ext not in (".txt", ".text"):
            norm = "\n".join(self.strip_outer_fence(norm.splitlines()))
            norm = self.unwrap_stream_links(norm)
            if ext in self.CODE_PIPE_ESCAPE_EXTS:
                norm = self.normalize_pipe_escapes(norm)
        if norm and not norm.endswith("\n"):
            norm += "\n"
        return norm

    @classmethod
    def _unbold_bullet_line(cls, raw_ln: str, max_chars: int) -> str:
        """Losslessly move trailing parenthetical qualifiers outside bold above cap."""
        m_bold = cls.MD_BOLD_LEAD_IN_RE.match(raw_ln)
        if not m_bold:
            return raw_ln
        prefix = raw_ln[: m_bold.start(1) - 2]
        inner = m_bold.group(1)
        suffix = raw_ln[m_bold.end() :]
        trimmed = inner.strip()
        has_colon = trimmed.endswith(":")
        core = trimmed[:-1].rstrip() if has_colon else trimmed
        if len(core) <= max_chars or not core.endswith(")"):
            return raw_ln
        head = core
        while len(head) > max_chars and head.endswith(")"):
            depth = 0
            open_idx = -1
            for idx in range(len(head) - 1, -1, -1):
                ch = head[idx]
                if ch == ")":
                    depth += 1
                elif ch == "(":
                    depth -= 1
                    if depth == 0:
                        open_idx = idx
                        break
            if open_idx <= 0:
                break
            cand_head = head[:open_idx].rstrip()
            if not cand_head:
                break
            head = cand_head
        if head == core:
            return raw_ln
        tail_part = core[len(head) :]
        ws = tail_part[: len(tail_part) - len(tail_part.lstrip())] or " "
        colon_str = ":" if has_colon else ""
        return f"{prefix}**{head}**{ws}{tail_part.lstrip()}{colon_str}{suffix}"

    @classmethod
    def _unbold_markdown_parentheticals(
        cls, text: str, max_chars: int = MAX_BOLD_LEAD_IN_CHARS
    ) -> str:
        """Auto-unbold parenthetical bullet qualifiers outside fenced code blocks."""
        if "**" not in text or "(" not in text:
            return text
        in_fence, fence_ch, fence_len = False, "", 0
        out_lines: List[str] = []
        changed = False
        for raw_ln in text.split("\n"):
            m_fence = cls.MD_FENCE_RE.match(raw_ln)
            if m_fence:
                tok = m_fence.group(1)
                if not in_fence:
                    in_fence, fence_ch, fence_len = True, tok[0], len(tok)
                elif (
                    tok[0] == fence_ch
                    and len(tok) >= fence_len
                    and not raw_ln.strip()[len(tok) :].strip()
                ):
                    in_fence = False
                out_lines.append(raw_ln)
                continue
            if in_fence:
                out_lines.append(raw_ln)
                continue
            rewritten = cls._unbold_bullet_line(raw_ln, max_chars)
            changed = changed or (rewritten != raw_ln)
            out_lines.append(rewritten)
        return "\n".join(out_lines) if changed else text

    @classmethod
    def check_markdown_bold_lead_ins(
        cls, rel_path: str, norm_text: str, max_chars: int = MAX_BOLD_LEAD_IN_CHARS
    ) -> Optional[str]:
        """Report all Markdown typography and bold-lead-in violations in one pass."""
        clean_rel = str(rel_path or "").strip().replace("\\", "/").lstrip("./")
        ban_inline_ticks = clean_rel == "AGENTS.md" or clean_rel.endswith("/docs/AGENTS.md")
        in_fence, fence_ch, fence_len = False, "", 0
        violations: List[str] = []
        for idx, raw_ln in enumerate(norm_text.splitlines(), 1):
            m_fence = cls.MD_FENCE_RE.match(raw_ln)
            if m_fence:
                tok = m_fence.group(1)
                if not in_fence:
                    in_fence, fence_ch, fence_len = True, tok[0], len(tok)
                elif (
                    tok[0] == fence_ch
                    and len(tok) >= fence_len
                    and not raw_ln.strip()[len(tok) :].strip()
                ):
                    in_fence = False
                continue
            if in_fence:
                continue
            if ban_inline_ticks and "`" in raw_ln:
                m_tick = cls.INLINE_BACKTICK_SPAN_RE.search(raw_ln)
                snippet = m_tick.group(1)[:32] if m_tick else "`"
                violations.append(
                    f"Markdown inline backtick forbidden in [FILE:{rel_path}] "
                    f"line {idx}: remove inline backticks around {snippet!r}."
                )
            m_bold = cls.MD_BOLD_LEAD_IN_RE.match(raw_ln)
            if m_bold:
                label = m_bold.group(1).strip().rstrip(":").strip()
                if len(label) > max_chars:
                    violations.append(
                        f"Markdown bold lead-in exceeds {max_chars} chars ({len(label)} chars) "
                        f"in [FILE:{rel_path}] line {idx}: shorten '**{label[:40]}...**' to <= {max_chars} chars."
                    )
        return "\n".join(violations) if violations else None

    @staticmethod
    def _compilePySource(rel_path: str, source_text: str) -> ast.Module:
        """Parse AST and compile Python bytecode to catch PEP 236 and symtable errors."""
        tree = ast.parse(source_text, filename=rel_path)
        compile(source_text, rel_path, "exec")
        return tree

    @staticmethod
    def _exceeds_py_method_cap(source_text: str, max_method_lines: int) -> bool:
        try:
            tree = ast.parse(source_text)
        except SyntaxError:
            return True
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                decos = getattr(node, "decorator_list", None) or []
                s_ln = min([node.lineno] + [d.lineno for d in decos])
                e_ln = getattr(node, "end_lineno", node.lineno) or node.lineno
                if e_ln - s_ln + 1 > max_method_lines:
                    return True
        return False

    @staticmethod
    def _scan_call_line_delims(line: str) -> Optional[Tuple[int, int, int, bool]]:
        """Scan one line for (paren, bracket, brace deltas, has_semi) or None if unsafe."""
        if '"""' in line or "'''" in line or "`" in line:
            return None
        p_delta, brk_delta, brc_delta, has_semi = 0, 0, 0, False
        in_q: Optional[str] = None
        i, n = 0, len(line)
        while i < n:
            ch = line[i]
            if in_q is not None:
                if ch == "\\":
                    i += 2
                    continue
                if ch == in_q:
                    in_q = None
                i += 1
                continue
            if ch in ("'", '"'):
                in_q = ch
            elif ch == "#" or (ch == "/" and i + 1 < n and line[i + 1] in ("/", "*")):
                return None
            elif ch == "*" and i + 1 < n and line[i + 1] == "/":
                return None
            elif ch == "(":
                p_delta += 1
            elif ch == ")":
                p_delta -= 1
            elif ch == "[":
                brk_delta += 1
            elif ch == "]":
                brk_delta -= 1
            elif ch == "{":
                brc_delta += 1
            elif ch == "}":
                brc_delta -= 1
            elif ch == ";" and p_delta == 0 and brk_delta == 0 and brc_delta == 0:
                has_semi = True
            i += 1
        return None if in_q is not None else (p_delta, brk_delta, brc_delta, has_semi)

    @classmethod
    def _try_collapse_call_at(
        cls, lines: Sequence[str], idx: int, limit_end: int, width: int
    ) -> Optional[Tuple[int, List[str]]]:
        """Try collapsing a multi-line call, signature, or literal opening at idx."""
        head = lines[idx].rstrip()
        is_call = bool(cls.CALL_OPEN_RE.search(head))
        is_lit = (not is_call) and bool(cls.LITERAL_OPEN_RE.search(head))
        if not is_call and not is_lit:
            return None
        opener = head[-1]
        closer = { "(": ")", "[": "]", "{": "}" }[opener]
        target_vec = (int(opener == "("), int(opener == "["), int(opener == "{"))
        head_scan = cls._scan_call_line_delims(head)
        if head_scan is None or head_scan[:3] != target_vec or head_scan[3]:
            return None

        depths = list(target_vec)
        open_slot = 0 if opener == "(" else (1 if opener == "[" else 2)
        close_idx = -1
        for k in range(idx + 1, min(len(lines), limit_end, idx + 18)):
            stripped_k = lines[k].strip()
            scan_k = cls._scan_call_line_delims(lines[k])
            if scan_k is None:
                return None
            if (
                stripped_k.startswith(closer)
                and depths[open_slot] == 1
                and all(depths[j] == 0 for j in range(3) if j != open_slot)
            ):
                if depths[open_slot] + scan_k[open_slot] == 0 and all(
                    depths[j] + scan_k[j] >= 0 for j in range(3) if j != open_slot
                ):
                    close_idx = k
                    break
                return None
            for j in range(3):
                depths[j] += scan_k[j]
            if depths[open_slot] < 1 or any(depths[j] < 0 for j in range(3) if j != open_slot) or scan_k[3]:
                return None

        if close_idx <= idx:
            return None
        inner = [ln.strip() for ln in lines[idx + 1 : close_idx] if ln.strip()]
        tail = lines[close_idx].strip()
        strip_comma = is_call or opener in ("[", "{") or len(inner) > 1
        if strip_comma and inner and inner[-1].endswith(",") and not inner[-1].endswith("*,"):
            inner[-1] = inner[-1][:-1].rstrip()
        one_line = f"{head}{' '.join(inner)}{tail}"
        if len(one_line) <= width:
            return close_idx, [one_line]
        if close_idx - idx < 3 or len(inner) < 2:
            return None

        base_indent = lines[idx][: len(lines[idx]) - len(lines[idx].lstrip())]
        arg_indent = f"{base_indent}    "
        packed_args: List[str] = []
        cur = ""
        for tok in inner:
            cand = f"{cur} {tok}" if cur else f"{arg_indent}{tok}"
            if cur and len(cand) > width:
                packed_args.append(cur)
                cur = f"{arg_indent}{tok}"
            else:
                cur = cand
        if cur:
            packed_args.append(cur)
        rebuilt = [head, *packed_args, f"{base_indent}{tail}"]
        return (close_idx, rebuilt) if len(rebuilt) < (close_idx - idx + 1) else None

    @classmethod
    def _compact_span_lines(
        cls, lines: List[str], start_1b: int, end_1b: int, target_max: int
    ) -> List[str]:
        """Collapse multi-line calls within [start_1b, end_1b] until <= target_max lines."""
        s_idx = max(0, start_1b - 1)
        e_idx = min(len(lines), end_1b)
        needed = (e_idx - s_idx) - target_max
        if needed <= 0:
            return lines
        saved = 0
        out: List[str] = list(lines[:s_idx])
        i = s_idx
        while i < e_idx:
            if saved < needed:
                collapsed = cls._try_collapse_call_at(lines, i, e_idx, cls.COMPACT_CALL_WIDTH)
                if collapsed is not None:
                    c_end, new_chunk = collapsed
                    saved += (c_end - i + 1) - len(new_chunk)
                    out.extend(new_chunk)
                    i = c_end + 1
                    continue
            out.append(lines[i])
            i += 1
        out.extend(lines[e_idx:])
        return out

    @staticmethod
    def _resolve_local_caps(rel_path: str, target_path: Path) -> Dict[str, Optional[int]]:
        """Resolve binding project-local AST ceilings when target_path sits in a workspace."""
        clean_rel = str(rel_path or "").strip().replace("\\", "/").lstrip("./")
        rel_parts = Path(clean_rel).parts
        if len(rel_parts) < 3 or rel_parts[1] not in ("lib", "ext") or Path(clean_rel).name == "__init__.py":
            return {}
        ws_root: Optional[Path] = None
        if target_path.is_absolute():
            t_parts = target_path.parts
            if ".quarantine" in t_parts:
                q_idx = t_parts.index(".quarantine")
                if q_idx >= 2:
                    ws_root = Path(*t_parts[:q_idx]).parents[1]
            elif len(t_parts) >= len(rel_parts) and t_parts[-len(rel_parts):] == rel_parts:
                ws_root = target_path.parents[len(rel_parts) - 1]
        if ws_root is None or not (ws_root / rel_parts[0]).is_dir():
            return {}
        try:
            from mxy.tasks.ProjectLocalCapResolver import ProjectLocalCapResolver
            from mxy.tasks.WorkspacePaths import WorkspacePaths

            bounds = ProjectLocalCapResolver(WorkspacePaths(projects_root=ws_root)).resolveFileBounds(
                clean_rel, "deep_module", True, 750, 16
            )
            return dict(bounds)
        except Exception:
            return {}

    @classmethod
    def _collect_cliff_spans(
        cls,
        ext: str,
        text: str,
        line_cap: int = 750,
        method_cap: int = 110,
        stage_cap: Optional[int] = None,
        stage_only: bool = False,
    ) -> Tuple[List[Tuple[int, int, int]], List[Tuple[int, int, int]]]:
        """Collect (method_cliffs, class_or_file_cliffs) within +15% of binding caps."""
        m_spans: List[Tuple[int, int, int]] = []
        c_spans: List[Tuple[int, int, int]] = []
        m_max = math.ceil(method_cap * cls.CLIFF_OVERFLOW_RATIO)
        c_max = math.ceil(line_cap * cls.CLIFF_OVERFLOW_RATIO)
        s_cap = stage_cap if isinstance(stage_cap, int) else None
        s_max = math.ceil(s_cap * cls.CLIFF_OVERFLOW_RATIO) if s_cap is not None else 0
        n_lines = text.count("\n") if text.endswith("\n") else (text.count("\n") + 1 if text else 0)
        if ext == ".py":
            try:
                tree = ast.parse(text)
            except SyntaxError:
                return [], []
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    decos = getattr(node, "decorator_list", None) or []
                    s_ln = min([int(node.lineno)] + [int(d.lineno) for d in decos])
                    e_ln = int(getattr(node, "end_lineno", node.lineno) or node.lineno)
                    raw_len, deco_len = e_ln - int(node.lineno) + 1, e_ln - s_ln + 1
                    if method_cap < raw_len <= m_max or method_cap < deco_len <= m_max:
                        m_spans.append((s_ln, e_ln, method_cap))
                elif isinstance(node, ast.ClassDef):
                    e_ln = int(getattr(node, "end_lineno", node.lineno) or node.lineno)
                    c_len = e_ln - int(node.lineno) + 1
                    if line_cap < c_len <= c_max:
                        c_spans.append((int(node.lineno), e_ln, line_cap))
        else:
            from mxy.tasks.SymbolPatchApplier import SymbolPatchApplier

            spans, err = SymbolPatchApplier.index_symbols(text, ext)
            for sp in (spans or ()) if err is None else ():
                sp_len = sp.end_line - sp.start_line + 1
                is_stage = bool(cls.STAGE_FN_RE.search(sp.symbol))
                if sp.kind in ("method", "function"):
                    if is_stage and s_cap is not None and s_cap < sp_len <= s_max:
                        m_spans.append((sp.start_line, sp.end_line, s_cap))
                    elif not stage_only and method_cap < sp_len <= m_max:
                        m_spans.append((sp.start_line, sp.end_line, method_cap))
                elif not stage_only and sp.kind == "class" and line_cap < sp_len <= c_max:
                    c_spans.append((sp.start_line, sp.end_line, line_cap))

        if not stage_only and line_cap < n_lines <= c_max:
            c_spans.append((1, n_lines, line_cap))
        m_spans.sort(key=lambda item: item[0], reverse=True)
        c_spans.sort(key=lambda item: (item[1] - item[0], item[0]))
        return m_spans, c_spans

    def compact_line_cliffs(
        self,
        rel_path: str,
        target_path: Path,
        norm_text: str,
        local_caps: Optional[Dict[str, Optional[int]]] = None,
    ) -> str:
        """Auto-compact multi-line calls, signatures, and literals within +15% of caps."""
        ext = target_path.suffix.lower()
        if not norm_text.strip() or ext not in (".py", ".js", ".mjs", ".cjs"):
            return norm_text
        caps = local_caps if local_caps is not None else self._resolve_local_caps(rel_path, target_path)
        line_cap = int(caps["line_ceiling"]) if isinstance(caps.get("line_ceiling"), int) else 750
        method_cap = int(caps["method_line_ceiling"]) if isinstance(caps.get("method_line_ceiling"), int) else 110
        stage_cap = int(caps["serialized_fn_line_cap"]) if isinstance(caps.get("serialized_fn_line_cap"), int) else None
        is_main_world = ext in (".js", ".mjs", ".cjs") and any(m in norm_text for m in self.MAIN_WORLD_MARKERS)
        if is_main_world and stage_cap is None:
            return norm_text

        m_cliffs, c_cliffs = self._collect_cliff_spans(
            ext, norm_text, line_cap=line_cap, method_cap=method_cap,
            stage_cap=stage_cap, stage_only=is_main_world,
        )
        if not m_cliffs and not c_cliffs:
            return norm_text

        cur_lines = norm_text.splitlines()
        for s_ln, e_ln, cap in m_cliffs:
            cur_lines = self._compact_span_lines(cur_lines, s_ln, e_ln, cap)
        cand = "\n".join(cur_lines) + "\n"
        _m2, c_cliffs_after = self._collect_cliff_spans(
            ext, cand, line_cap=line_cap, method_cap=method_cap,
            stage_cap=stage_cap, stage_only=is_main_world,
        )
        if c_cliffs_after:
            cur_lines = cand.splitlines()
            for s_ln, e_ln, cap in sorted(c_cliffs_after, key=lambda x: x[0], reverse=True):
                cur_lines = self._compact_span_lines(cur_lines, s_ln, e_ln, cap)
            cand = "\n".join(cur_lines) + "\n"

        if cand == norm_text:
            return norm_text
        if ext == ".py":
            try:
                cand_tree = self._compilePySource(rel_path, cand)
                orig_tree = self._compilePySource(rel_path, norm_text)
                if ast.dump(cand_tree) != ast.dump(orig_tree):
                    return norm_text
            except (SyntaxError, ValueError):
                return norm_text
        elif self._check_js_syntax(rel_path, ext, cand) is not None:
            return norm_text
        return cand

    def validate_test_anchors(
        self,
        rel_path: str,
        candidate_source: str,
        baseline_source: Optional[str] = None,
    ) -> Optional[str]:
        """Reject zero-assertion no-op bodies on newly added or modified test methods."""
        from mxy.tasks.TestMethodAnchorVerifier import TestMethodAnchorVerifier

        violations = TestMethodAnchorVerifier.inspect_candidate_deltas(
            rel_path, candidate_source, baseline_source=baseline_source
        )
        return TestMethodAnchorVerifier.format_error_message(violations)

    @staticmethod
    def _resolve_baseline_test_source(rel_path: str, target_path: Path) -> Optional[str]:
        """Load live on-disk baseline for target_path while skipping quarantine copies."""
        parts = target_path.parts
        if ".quarantine" in parts:
            q_idx = parts.index(".quarantine")
            if q_idx >= 2:
                ws_root = Path(*parts[:q_idx]).parents[1]
                live_p = ws_root / str(rel_path or "").lstrip("./")
                if live_p.is_file():
                    return live_p.read_text(encoding="utf-8", errors="replace")
            return None
        if target_path.is_file():
            return target_path.read_text(encoding="utf-8", errors="replace")
        return None

    def maybe_format_code(
        self,
        rel_path: str,
        target_path: Path,
        norm_text: str,
        line_width: int = DEFAULT_FORMAT_LINE_WIDTH,
        max_lines: Optional[int] = None,
        max_method_lines: int = 110,
    ) -> str:
        """Run optional idempotent 80-col ruff/prettier formatting with Seatbelt fallback."""
        ext = target_path.suffix.lower()
        if not norm_text.strip() or ext not in (".py", ".js", ".mjs", ".cjs"):
            return norm_text
        if ext in (".js", ".mjs", ".cjs") and any(m in norm_text for m in self.MAIN_WORLD_MARKERS):
            return norm_text

        cmd: Optional[List[str]] = None
        if ext == ".py":
            ruff_bin = self.which_fn("ruff")
            if ruff_bin:
                cmd = [ruff_bin, "format", "--line-length", str(line_width), "--stdin-filename", rel_path, "-"]
        else:
            prettier_bin = self.which_fn("prettier")
            if prettier_bin:
                cmd = [prettier_bin, "--print-width", str(line_width), "--stdin-filepath", rel_path]
        if not cmd:
            return norm_text

        try:
            proc = self.run_cmd(
                cmd, input=norm_text, capture_output=True, text=True, timeout=8, check=False
            )
        except (OSError, subprocess.SubprocessError):
            return norm_text
        if proc.returncode != 0 or not proc.stdout or not proc.stdout.strip():
            return norm_text

        cand = proc.stdout.replace("\r\n", "\n").replace("\r", "\n")
        if not cand.endswith("\n"):
            cand += "\n"
        cand_lines = cand.count("\n")
        orig_lines = norm_text.count("\n")
        if max_lines is not None and cand_lines > max_lines >= orig_lines:
            return norm_text
        if ext == ".py":
            if self._exceeds_py_method_cap(cand, max_method_lines) and not self._exceeds_py_method_cap(norm_text, max_method_lines):
                return norm_text
            try:
                self._compilePySource(rel_path, cand)
            except (SyntaxError, ValueError):
                return norm_text
        elif self._check_js_syntax(rel_path, ext, cand) is not None:
            return norm_text
        return cand

    def format_ingest_entries(
        self,
        entries: Sequence[Tuple[str, Path, str]],
        line_caps: Optional[Dict[str, int]] = None,
    ) -> List[Tuple[str, Path, str]]:
        """Format a sequence of (rel_path, target_path, body) entries idempotently."""
        out: List[Tuple[str, Path, str]] = []
        for rel_p, target_p, body in entries:
            cap = line_caps.get(rel_p) if line_caps else None
            formatted = self.maybe_format_code(rel_p, target_p, body, max_lines=cap)
            compacted = self.compact_line_cliffs(rel_p, target_p, formatted)
            out.append((rel_p, target_p, compacted))
        return out

    def _check_js_syntax(self, rel_path: str, ext: str, norm: str) -> Optional[str]:
        """Validate JavaScript syntax via node --check with SHA-256 + suffix memoization."""
        cache_key = (hashlib.sha256(norm.encode("utf-8")).hexdigest(), ext)
        if cache_key in self._JS_SYNTAX_CACHE:
            cached_err = self._JS_SYNTAX_CACHE[cache_key]
            return None if cached_err is None else f"Node --check syntax error in [FILE:{rel_path}]: {cached_err}"
        node_bin = self.which_fn("node")
        if not node_bin:
            return None

        tmp_js: Optional[Path] = None
        try:
            with tempfile.NamedTemporaryFile("w", suffix=ext, encoding="utf-8", delete=False) as tf:
                tf.write(norm)
                tmp_js = Path(tf.name)
            res = self.run_cmd(
                [node_bin, "--check", str(tmp_js)], capture_output=True, text=True, timeout=10, check=False
            )
            err_detail: Optional[str] = None
            if res.returncode != 0:
                err_lines = (res.stderr or res.stdout or "").strip().splitlines()
                err_detail = " | ".join(err_lines[:2])[:200]
            if len(self._JS_SYNTAX_CACHE) >= self._MAX_JS_CACHE_ENTRIES:
                self._JS_SYNTAX_CACHE.pop(next(iter(self._JS_SYNTAX_CACHE)), None)
            self._JS_SYNTAX_CACHE[cache_key] = err_detail
            return None if err_detail is None else f"Node --check syntax error in [FILE:{rel_path}]: {err_detail}"
        except (OSError, subprocess.SubprocessError):
            return None
        finally:
            if tmp_js is not None and tmp_js.exists():
                tmp_js.unlink(missing_ok=True)

    def validate_file_content(
        self,
        rel_path: str,
        target_path: Path,
        raw_content: str,
        baseline_source: Optional[str] = None,
    ) -> Tuple[str, Optional[str]]:
        """Normalize, check AST + bytecode/JSON/JS/MD rules, and optionally format."""
        norm = self.normalize_chunk(target_path, raw_content)
        if not norm.strip():
            return norm, f"Empty file payload in [FILE:{rel_path}]."

        ext = target_path.suffix.lower()
        if ext == ".py":
            try:
                self._compilePySource(rel_path, norm)
            except SyntaxError as exc:
                if self.NBSP in norm:
                    fixed = norm.replace(self.NBSP, " ")
                    try:
                        self._compilePySource(rel_path, fixed)
                        norm = fixed
                    except (SyntaxError, ValueError) as fix_exc:
                        ln = getattr(fix_exc, "lineno", exc.lineno)
                        msg = getattr(fix_exc, "msg", str(fix_exc))
                        return norm, f"Python SyntaxError in [FILE:{rel_path}] line {ln}: {msg}"
                else:
                    return norm, f"Python SyntaxError in [FILE:{rel_path}] line {exc.lineno}: {exc.msg}"
            except ValueError as exc:
                return norm, f"Python SyntaxError in [FILE:{rel_path}] line 1: {exc}"
        elif ext == ".json":
            try:
                json.loads(norm)
            except json.JSONDecodeError as exc:
                return norm, f"JSON syntax error in [FILE:{rel_path}] line {exc.lineno}: {exc.msg}"
        elif ext in (".js", ".mjs", ".cjs"):
            js_err = self._check_js_syntax(rel_path, ext, norm)
            if js_err is not None:
                return norm, js_err
        elif ext in (".md", ".markdown"):
            md_err = self.check_markdown_bold_lead_ins(rel_path, norm)
            if md_err is not None:
                return norm, md_err

        if ext in (".py", ".js", ".mjs", ".cjs"):
            from mxy.tasks.TestMethodAnchorVerifier import TestMethodAnchorVerifier

            if TestMethodAnchorVerifier.is_test_file_path(rel_path):
                eff_base = (
                    baseline_source
                    if baseline_source is not None
                    else self._resolve_baseline_test_source(rel_path, target_path)
                )
                anchor_err = self.validate_test_anchors(rel_path, norm, eff_base)
                if anchor_err is not None:
                    return norm, anchor_err
            if self.auto_format:
                norm = self.maybe_format_code(rel_path, target_path, norm)
            norm = self.compact_line_cliffs(rel_path, target_path, norm)
        return norm, None

    def validate_json_block(self, raw_json_text: str) -> Tuple[Optional[Any], Optional[str]]:
        """Parse and validate a [JSON] capture block into a dict or list."""
        cleaned = self.clean_zero_width(raw_json_text).strip()
        cleaned = "\n".join(self.strip_outer_fence(cleaned.splitlines())).strip()
        if not cleaned:
            return None, "Empty [JSON] block."
        last_err: Optional[Exception] = None
        for cand in (cleaned, self.unescape_brackets(cleaned)):
            try:
                parsed = json.loads(cand)
                if not isinstance(parsed, (dict, list)):
                    return None, "Top-level [JSON] payload must be a JSON object or array."
                return parsed, None
            except json.JSONDecodeError as exc:
                last_err = exc
        return None, f"Malformed JSON inside [JSON] block ({last_err})."
