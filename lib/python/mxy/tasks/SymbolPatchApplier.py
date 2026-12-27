"""AST and ES6-lexer symbol-span resolver, surgical patch splicer, and #Symbol reader."""

import ast
import re
import textwrap
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from mxy.tasks.CodeValidator import CodeValidator

try:
    from mxy.tasks.ClassConstantAndImportIndexer import ClassConstantAndImportIndexer
except ImportError:
    ClassConstantAndImportIndexer = None  # type: ignore[assignment]

try:
    from mxy.tasks.JsCallSpanIndexer import JsCallSpanIndexer
except ImportError:
    JsCallSpanIndexer = None  # type: ignore[assignment]


@dataclass(frozen=True)
class SymbolSpan:
    """Exact 1-based line and 0-based character offsets for an indexed code symbol."""

    symbol: str
    name: str
    kind: str
    start_line: int
    end_line: int
    start_char: int
    end_char: int
    indent_col: int
    body_col_offset: int
    parent_class: Optional[str] = None
    split_bootstrap: bool = False


@dataclass(frozen=True)
class PatchHunk:
    """Single parsed @@ <op> <Symbol> directive inside a [PATCH:...] payload."""

    op: str
    symbol: str
    body: str
    header_line: int


@dataclass(frozen=True)
class _JsToken:
    """Structural token produced by the deterministic ES6 character lexer."""

    kind: str
    value: str
    line: int
    start: int
    end: int
    depth: int
    paren_depth: int
    jsdoc_start_line: Optional[int] = None
    bracket_depth: int = 0


class SymbolPatchApplier:
    """Applies symbol-targeted hunks and extracts #Symbol slices for .py and .js files."""

    PYTHON_EXTS = (".py",)
    JS_EXTS = (".js", ".mjs", ".cjs")
    SUPPORTED_EXTS = PYTHON_EXTS + JS_EXTS
    VALID_OPS = ("replace", "insert_after", "insert_before", "delete")
    SYMBOL_SPEC_RE = re.compile(
        r"^[A-Za-z_$][A-Za-z0-9_$]*(?:\.[A-Za-z_$][A-Za-z0-9_$]*)?$"
    )
    HUNK_HEADER_RE = re.compile(r"^@@\s+(\S+)(?:\s+(\S.*))?$")
    JS_REGEX_PREV_KEYWORDS = frozenset(
        {
            "return",
            "throw",
            "case",
            "in",
            "of",
            "typeof",
            "instanceof",
            "void",
            "delete",
            "new",
            "await",
            "yield",
            "else",
            "do",
        }
    )
    JS_REGEX_PREV_PUNCT = frozenset(
        {"(", "[", "{", ",", ";", ":", "=", "!", "&", "|", "?", "+", "-", "*", "%", "~", "^", "<", ">"}
    )

    def __init__(self, validator: Optional[CodeValidator] = None) -> None:
        """Bind CodeValidator for pipe-escape normalization."""
        self.validator = validator or CodeValidator()

    @classmethod
    def supports_path(cls, target_path: Path) -> bool:
        """Return True if target_path has a supported Python or JavaScript suffix."""
        return target_path.suffix.lower() in cls.SUPPORTED_EXTS

    @classmethod
    def is_valid_symbol_spec(cls, symbol_spec: str) -> bool:
        """Return True if symbol_spec matches Class.member, topLevelName, @section, or JS call."""
        spec = str(symbol_spec or "").strip()
        return bool(cls.SYMBOL_SPEC_RE.match(spec)) or bool(
            JsCallSpanIndexer is not None and JsCallSpanIndexer.is_valid_symbol_extension(spec)
        )

    @staticmethod
    def _build_line_offsets(lines: Sequence[str]) -> List[int]:
        """Compute 0-based starting character offsets for '\n'-joined lines."""
        offsets: List[int] = []
        pos = 0
        for ln in lines:
            offsets.append(pos)
            pos += len(ln) + 1
        return offsets

    @classmethod
    def parse_hunks(
        cls, raw_patch_text: str
    ) -> Tuple[Optional[List[PatchHunk]], Optional[str]]:
        """Parse @@ <op> <Symbol> hunks, ignoring benign '@@ end' lines and failing closed on errors."""
        norm = str(raw_patch_text or "").replace("\r\n", "\n").replace("\r", "\n")
        if norm.startswith(CodeValidator.BOM):
            norm = norm[1:]
        lines = norm.split("\n")

        non_empty_indices = [i for i, ln in enumerate(lines) if ln.strip()]
        if len(non_empty_indices) >= 2:
            first_i, last_i = non_empty_indices[0], non_empty_indices[-1]
            first_s, last_s = lines[first_i].strip(), lines[last_i].strip()
            if first_s.startswith("```") and last_s.startswith("```") and last_s == "`" * len(last_s):
                lines = lines[first_i + 1 : last_i]

        hunks: List[PatchHunk] = []
        cur_op: Optional[str] = None
        cur_sym: Optional[str] = None
        cur_line = 1
        buf: List[str] = []

        def flush_current() -> Optional[str]:
            if cur_op is None or cur_sym is None:
                return None
            raw_body = "\n".join(buf)
            if cur_op == "delete":
                if raw_body.strip():
                    return f"Hunk '@@ delete {cur_sym}' at line {cur_line} must not contain a replacement body."
                hunks.append(PatchHunk(op=cur_op, symbol=cur_sym, body="", header_line=cur_line))
                return None
            trimmed_edges = raw_body.strip("\n")
            if not trimmed_edges.strip():
                return f"Hunk '@@ {cur_op} {cur_sym}' at line {cur_line} requires a non-empty symbol declaration body."
            hunks.append(PatchHunk(op=cur_op, symbol=cur_sym, body=trimmed_edges, header_line=cur_line))
            return None

        for idx, raw_ln in enumerate(lines, 1):
            stripped = raw_ln.strip()
            if stripped.startswith("@@"):
                err = flush_current()
                if err is not None:
                    return None, err
                if JsCallSpanIndexer is not None:
                    parsed_hdr = JsCallSpanIndexer.match_hunk_header(stripped, cls.HUNK_HEADER_RE)
                else:
                    m_hdr = cls.HUNK_HEADER_RE.match(stripped)
                    parsed_hdr = (m_hdr.group(1).strip().lower(), (m_hdr.group(2) or "").strip()) if m_hdr else None
                if parsed_hdr is None:
                    return None, f"Malformed patch hunk header at line {idx}: {stripped!r}"
                op_tok, sym_rest = parsed_hdr
                if op_tok == "end" and not sym_rest:
                    cur_op, cur_sym, buf = None, None, []
                    continue
                if op_tok not in cls.VALID_OPS:
                    return None, f"Unsupported hunk op {op_tok!r} at line {idx}; expected replace, insert_after, insert_before, or delete."
                if not sym_rest or not cls.is_valid_symbol_spec(sym_rest):
                    return None, f"Invalid target symbol {sym_rest!r} in hunk header at line {idx}."
                cur_op = op_tok
                cur_sym = JsCallSpanIndexer.canonicalize_symbol_spec(sym_rest) if JsCallSpanIndexer is not None else sym_rest
                cur_line = idx
                buf = []
                continue

            if cur_op is None:
                if stripped:
                    return None, f"Unexpected text before first '@@ <op> <Symbol>' header at line {idx}."
                continue

            buf.append(raw_ln)

        err = flush_current()
        if err is not None:
            return None, err
        if not hunks:
            return None, "Empty [PATCH] payload: expected at least one '@@ <op> <Symbol>' hunk."
        return hunks, None

    @classmethod
    def _index_python_symbols(
        cls, norm_source: str
    ) -> Tuple[Optional[List[SymbolSpan]], Optional[str]]:
        """Index Python __imports__, classes/functions, methods, and class attributes via ast."""
        try:
            tree = ast.parse(norm_source)
        except SyntaxError as exc:
            return None, f"Target Python file has existing SyntaxError at line {exc.lineno}: {exc.msg}"

        lines = norm_source.split("\n")
        offsets = cls._build_line_offsets(lines)
        spans: List[SymbolSpan] = []

        def span_bounds(node: ast.AST) -> Tuple[int, int, int, int]:
            decos = getattr(node, "decorator_list", None) or []
            start_ln = min([node.lineno] + [d.lineno for d in decos])
            end_ln = getattr(node, "end_lineno", None) or node.lineno
            return start_ln, end_ln, offsets[start_ln - 1], offsets[end_ln - 1] + len(lines[end_ln - 1])

        if ClassConstantAndImportIndexer is not None:
            pre_imp, boot_stmts, post_imp, is_split = ClassConstantAndImportIndexer.scan_python_import_header(tree)
        else:
            pre_imp, boot_stmts, post_imp, is_split = [], [], [], False
            for idx_s, st in enumerate(tree.body):
                if idx_s == 0 and isinstance(st, ast.Expr):
                    continue
                if isinstance(st, (ast.Import, ast.ImportFrom)):
                    pre_imp.append(st)
                else:
                    break
        if pre_imp:
            last_imp = (post_imp[-1] if post_imp else boot_stmts[-1]) if is_split else pre_imp[-1]
            is_ln, _, is_ch, _ = span_bounds(pre_imp[0])
            _, ie_ln, _, ie_ch = span_bounds(last_imp)
            spans.append(
                SymbolSpan("__imports__", "__imports__", "imports", is_ln, ie_ln, is_ch, ie_ch, 0, 0, None, is_split)
            )

        declared_classes = {st.name for st in tree.body if isinstance(st, ast.ClassDef)}
        for stmt in tree.body:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                s_ln, e_ln, s_ch, e_ch = span_bounds(stmt)
                spans.append(
                    SymbolSpan(stmt.name, stmt.name, "function", s_ln, e_ln, s_ch, e_ch, stmt.col_offset, stmt.col_offset + 4, None)
                )
            elif isinstance(stmt, ast.ClassDef):
                s_ln, e_ln, s_ch, e_ch = span_bounds(stmt)
                body_cols = [c.col_offset for c in stmt.body if hasattr(c, "col_offset")]
                cls_body_col = min(body_cols) if body_cols else (stmt.col_offset + 4)
                spans.append(
                    SymbolSpan(stmt.name, stmt.name, "class", s_ln, e_ln, s_ch, e_ch, stmt.col_offset, cls_body_col, None)
                )
                for member in stmt.body:
                    if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        ms_ln, me_ln, ms_ch, me_ch = span_bounds(member)
                        spans.append(
                            SymbolSpan(
                                f"{stmt.name}.{member.name}", member.name, "method",
                                ms_ln, me_ln, ms_ch, me_ch, cls_body_col, cls_body_col + 4, stmt.name,
                            )
                        )
                if ClassConstantAndImportIndexer is not None:
                    spans.extend(
                        ClassConstantAndImportIndexer.index_python_class_attributes(
                            stmt, cls_body_col, span_bounds, SymbolSpan
                        )
                    )
            elif ClassConstantAndImportIndexer is not None:
                top_attr = ClassConstantAndImportIndexer.index_python_top_class_assign(
                    stmt, declared_classes, span_bounds, SymbolSpan
                )
                if top_attr is not None:
                    spans.append(top_attr)

        return spans, None

    @classmethod
    def _can_start_js_regex(cls, prev_tok: Optional[_JsToken]) -> bool:
        """Return True if '/' in the current token position begins an ES6 regex literal."""
        if prev_tok is None:
            return True
        if prev_tok.kind == "punct":
            if prev_tok.value == "=>":
                return True
            return prev_tok.value in cls.JS_REGEX_PREV_PUNCT
        if prev_tok.kind == "ident":
            return prev_tok.value in cls.JS_REGEX_PREV_KEYWORDS
        return False

    @classmethod
    def _lex_js_tokens(cls, src: str) -> Tuple[List[_JsToken], Optional[str]]:
        """Tokenize ES6 source while tracking strings, nested templates, regexes, & JSDoc."""
        n = len(src)
        i = 0
        line = 1
        brace_depth = 0
        paren_depth = 0
        bracket_depth = 0
        tpl_brace_stack: List[int] = []
        pending_jsdoc_line: Optional[int] = None
        pending_jsdoc_depth: Optional[int] = None
        tokens: List[_JsToken] = []
        prev_sig: Optional[_JsToken] = None

        def add_tok(kind: str, val: str, ln: int, s: int, e: int, bd: int, pd: int, jd: Optional[int], brd: int) -> None:
            nonlocal prev_sig
            tok = _JsToken(kind, val, ln, s, e, bd, pd, jd, brd)
            tokens.append(tok)
            prev_sig = tok

        def consume_template_tail(start_idx: int) -> Tuple[int, int, bool, Optional[str]]:
            nonlocal line
            j = start_idx
            while j < n:
                ch = src[j]
                if ch == "\\":
                    if j + 1 < n and src[j + 1] == "\n":
                        line += 1
                    j += 2
                    continue
                if ch == "`":
                    return j + 1, line, False, None
                if ch == "$" and j + 1 < n and src[j + 1] == "{":
                    return j + 2, line, True, None
                if ch == "\n":
                    line += 1
                j += 1
            return n, line, False, "Unterminated JavaScript template literal."

        while i < n:
            ch = src[i]
            if ch in (" ", "\t", "\f", "\v"):
                i += 1
                continue
            if ch == "\n":
                line += 1
                i += 1
                continue

            if ch == "/" and i + 1 < n and src[i + 1] == "/":
                i += 2
                while i < n and src[i] != "\n":
                    i += 1
                pending_jsdoc_line = None
                continue

            if ch == "/" and i + 1 < n and src[i + 1] == "*":
                is_jsdoc = i + 2 < n and src[i + 2] == "*" and not (i + 3 < n and src[i + 3] == "/")
                c_start_line = line
                i += 2
                closed = False
                while i + 1 < n:
                    if src[i] == "\n":
                        line += 1
                    if src[i] == "*" and src[i + 1] == "/":
                        i += 2
                        closed = True
                        break
                    i += 1
                if not closed:
                    return [], f"Unterminated block comment opened at line {c_start_line}."
                pending_jsdoc_line = c_start_line if is_jsdoc else None
                pending_jsdoc_depth = brace_depth if is_jsdoc else None
                continue

            jsdoc_ln = pending_jsdoc_line if (pending_jsdoc_line is not None and pending_jsdoc_depth == brace_depth) else None
            pending_jsdoc_line = None
            pending_jsdoc_depth = None

            if ch in ("'", '"'):
                quote, s_start, s_line = ch, i, line
                i += 1
                closed = False
                while i < n:
                    c = src[i]
                    if c == "\\":
                        if i + 1 < n and src[i + 1] == "\n":
                            line += 1
                        i += 2
                        continue
                    if c == quote:
                        i += 1
                        closed = True
                        break
                    if c == "\n":
                        break
                    i += 1
                if not closed:
                    return [], f"Unterminated string literal at line {s_line}."
                add_tok("lit", quote, s_line, s_start, i, brace_depth, paren_depth, jsdoc_ln, bracket_depth)
                continue

            if ch == "`":
                t_start, t_line = i, line
                end_j, _, opened_expr, t_err = consume_template_tail(i + 1)
                if t_err is not None:
                    return [], t_err
                add_tok("lit", "`", t_line, t_start, end_j, brace_depth, paren_depth, jsdoc_ln, bracket_depth)
                if opened_expr:
                    tpl_brace_stack.append(brace_depth)
                    brace_depth += 1
                i = end_j
                continue

            if ch == "}":
                if tpl_brace_stack and brace_depth == tpl_brace_stack[-1] + 1:
                    brace_depth -= 1
                    tpl_brace_stack.pop()
                    end_j, _, opened_expr, t_err = consume_template_tail(i + 1)
                    if t_err is not None:
                        return [], t_err
                    if opened_expr:
                        tpl_brace_stack.append(brace_depth)
                        brace_depth += 1
                    i = end_j
                    continue
                brace_depth = max(0, brace_depth - 1)
                add_tok("punct", "}", line, i, i + 1, brace_depth, paren_depth, jsdoc_ln, bracket_depth)
                i += 1
                continue

            if ch == "{":
                add_tok("punct", "{", line, i, i + 1, brace_depth, paren_depth, jsdoc_ln, bracket_depth)
                brace_depth += 1
                i += 1
                continue

            if ch in ("(", ")", "[", "]"):
                if ch == ")":
                    paren_depth = max(0, paren_depth - 1)
                elif ch == "]":
                    bracket_depth = max(0, bracket_depth - 1)
                add_tok("punct", ch, line, i, i + 1, brace_depth, paren_depth, jsdoc_ln, bracket_depth)
                if ch == "(":
                    paren_depth += 1
                elif ch == "[":
                    bracket_depth += 1
                i += 1
                continue

            if ch == "/" and cls._can_start_js_regex(prev_sig):
                r_start, r_line = i, line
                i += 1
                in_char_class = False
                closed = False
                while i < n:
                    rc = src[i]
                    if rc == "\\":
                        if i + 1 < n and src[i + 1] != "\n":
                            i += 2
                            continue
                    if rc == "[":
                        in_char_class = True
                    elif rc == "]" and in_char_class:
                        in_char_class = False
                    elif rc == "/" and not in_char_class:
                        i += 1
                        while i < n and (src[i].isalpha() or src[i] == "$"):
                            i += 1
                        closed = True
                        break
                    elif rc == "\n":
                        break
                    i += 1
                if not closed:
                    return [], f"Unterminated regular expression literal at line {r_line}."
                add_tok("lit", "/re/", r_line, r_start, i, brace_depth, paren_depth, jsdoc_ln, bracket_depth)
                continue

            if ch.isalpha() or ch in ("_", "$") or (
                ch == "#" and i + 1 < n and (src[i + 1].isalpha() or src[i + 1] in ("_", "$"))
            ):
                id_start = i
                i += 1
                while i < n and (src[i].isalnum() or src[i] in ("_", "$")):
                    i += 1
                add_tok("ident", src[id_start:i], line, id_start, i, brace_depth, paren_depth, jsdoc_ln, bracket_depth)
                continue

            if ch.isdigit():
                num_start = i
                i += 1
                while i < n and (src[i].isalnum() or src[i] in (".", "_")):
                    i += 1
                add_tok("lit", src[num_start:i], line, num_start, i, brace_depth, paren_depth, jsdoc_ln, bracket_depth)
                continue

            if ch == "=" and i + 1 < n and src[i + 1] == ">":
                add_tok("punct", "=>", line, i, i + 2, brace_depth, paren_depth, jsdoc_ln, bracket_depth)
                i += 2
                continue

            add_tok("punct", ch, line, i, i + 1, brace_depth, paren_depth, jsdoc_ln, bracket_depth)
            i += 1

        if brace_depth != 0:
            return [], f"Unbalanced braces in JavaScript source (residual depth={brace_depth})."
        return tokens, None

    @classmethod
    def _index_js_symbols(
        cls, norm_source: str
    ) -> Tuple[Optional[List[SymbolSpan]], Optional[str]]:
        """Index ES6 __imports__, classes, class methods/fields, functions, and top-level constants."""
        tokens, lex_err = cls._lex_js_tokens(norm_source)
        if lex_err is not None:
            return None, lex_err

        lines = norm_source.split("\n")
        offsets = cls._build_line_offsets(lines)
        spans: List[SymbolSpan] = []
        total = len(tokens)

        def line_indent(line_no: int) -> int:
            ln = lines[line_no - 1]
            return len(ln) - len(ln.lstrip(" "))

        def make_span(
            symbol: str, name: str, kind: str, first_tok: _JsToken,
            end_line: int, indent_col: int, body_col: int, parent_cls: Optional[str] = None,
        ) -> SymbolSpan:
            s_line = first_tok.jsdoc_start_line or first_tok.line
            return SymbolSpan(
                symbol, name, kind, s_line, end_line, offsets[s_line - 1],
                offsets[end_line - 1] + len(lines[end_line - 1]), indent_col, body_col, parent_cls,
            )

        def find_matching_close_brace(open_tok_idx: int) -> Optional[int]:
            want_depth = tokens[open_tok_idx].depth
            for k in range(open_tok_idx + 1, total):
                if tokens[k].kind == "punct" and tokens[k].value == "}" and tokens[k].depth == want_depth:
                    return k
            return None

        def scan_expr(start_i: int, lim_i: int, target_d: int) -> int:
            if ClassConstantAndImportIndexer is not None:
                return ClassConstantAndImportIndexer.scan_js_expr_end(tokens, start_i, lim_i, target_d)
            fe_i = start_i
            while fe_i < lim_i and not (
                tokens[fe_i].depth == target_d and tokens[fe_i].paren_depth == 0 and tokens[fe_i].value == ";"
            ):
                fe_i += 1
            return fe_i + 1 if fe_i < lim_i else fe_i

        imp_s_ln: Optional[int] = None
        imp_e_ln: Optional[int] = None
        imp_i = 0
        while imp_i < total:
            itok = tokens[imp_i]
            if itok.depth != 0 or itok.paren_depth != 0 or itok.bracket_depth != 0:
                break
            if (
                itok.kind != "ident"
                or itok.value != "import"
                or (imp_i + 1 < total and tokens[imp_i + 1].kind == "punct" and tokens[imp_i + 1].value in ("(", "."))
            ):
                break
            end_i: Optional[int] = None
            if imp_i + 1 < total and tokens[imp_i + 1].kind == "lit":
                end_i = imp_i + 1
            else:
                k = imp_i + 1
                while k + 1 < total:
                    tk = tokens[k]
                    if tk.depth == 0 and tk.paren_depth == 0 and tk.kind == "ident" and tk.value == "from" and tokens[k + 1].kind == "lit":
                        end_i = k + 1
                        break
                    k += 1
            if end_i is None:
                break
            if end_i + 1 < total and tokens[end_i + 1].depth == 0 and tokens[end_i + 1].kind == "punct" and tokens[end_i + 1].value == ";":
                end_i += 1
            if imp_s_ln is None:
                imp_s_ln = itok.line
            imp_e_ln = tokens[end_i].line
            imp_i = end_i + 1

        if imp_s_ln is not None and imp_e_ln is not None:
            spans.append(
                SymbolSpan(
                    "__imports__", "__imports__", "imports", imp_s_ln, imp_e_ln,
                    offsets[imp_s_ln - 1], offsets[imp_e_ln - 1] + len(lines[imp_e_ln - 1]), 0, 0, None,
                )
            )

        seen_classes: set[str] = set()
        idx = 0
        while idx < total:
            tok = tokens[idx]
            if tok.depth != 0 or tok.paren_depth != 0 or tok.bracket_depth != 0:
                idx += 1
                continue

            stmt_first = tok
            cur = idx
            if cur < total and tokens[cur].kind == "ident" and tokens[cur].value == "export":
                cur += 1
                if cur < total and tokens[cur].kind == "ident" and tokens[cur].value == "default":
                    cur += 1

            is_async_top = False
            if cur < total and tokens[cur].kind == "ident" and tokens[cur].value == "async":
                is_async_top = True
                cur += 1
            if cur >= total:
                break

            kw = tokens[cur]
            if not is_async_top and kw.kind == "ident" and kw.value == "class":
                if cur + 1 < total and tokens[cur + 1].kind == "ident":
                    cls_name = tokens[cur + 1].value
                    seen_classes.add(cls_name)
                    b_idx = cur + 2
                    while b_idx < total and not (tokens[b_idx].kind == "punct" and tokens[b_idx].value == "{" and tokens[b_idx].depth == 0):
                        b_idx += 1
                    if b_idx < total:
                        close_idx = find_matching_close_brace(b_idx)
                        if close_idx is not None:
                            cls_end_ln = tokens[close_idx].line
                            cls_indent = line_indent(kw.line)
                            m_idx = b_idx + 1
                            member_indents: List[int] = []
                            raw_members: List[Tuple[str, str, _JsToken, int, int]] = []
                            while m_idx < close_idx:
                                mt = tokens[m_idx]
                                if mt.depth != 1 or mt.paren_depth != 0 or mt.bracket_depth != 0 or (mt.kind == "punct" and mt.value == ";"):
                                    m_idx += 1
                                    continue
                                m_first = mt
                                p = m_idx
                                while p < close_idx and tokens[p].kind == "ident" and tokens[p].value in ("static", "async"):
                                    p += 1
                                if p < close_idx and tokens[p].kind == "punct" and tokens[p].value == "*":
                                    p += 1
                                if (
                                    p + 1 < close_idx
                                    and tokens[p].kind == "ident"
                                    and tokens[p].value in ("get", "set")
                                    and not (tokens[p + 1].kind == "punct" and tokens[p + 1].value == "(")
                                ):
                                    p += 1
                                if p < close_idx and tokens[p].kind == "ident":
                                    mem_name = tokens[p].value
                                    mem_indent = line_indent(m_first.line)
                                    if p + 1 < close_idx and tokens[p + 1].kind == "punct" and tokens[p + 1].value == "(":
                                        mb = p + 2
                                        while mb < close_idx and not (
                                            tokens[mb].kind == "punct" and tokens[mb].value == "{" and tokens[mb].depth == 1 and tokens[mb].paren_depth == 0
                                        ):
                                            mb += 1
                                        if mb < close_idx:
                                            m_close = find_matching_close_brace(mb)
                                            if m_close is not None:
                                                member_indents.append(mem_indent)
                                                raw_members.append((mem_name, "method", m_first, tokens[m_close].line, mem_indent))
                                                m_idx = m_close + 1
                                                continue
                                    elif (
                                        p + 1 < close_idx
                                        and tokens[p + 1].kind == "punct"
                                        and tokens[p + 1].value == "="
                                        and not (p + 2 < close_idx and tokens[p + 2].kind == "punct" and tokens[p + 2].value == "=")
                                    ):
                                        fe = scan_expr(p + 2, close_idx, 1)
                                        member_indents.append(mem_indent)
                                        raw_members.append((mem_name, "field", m_first, tokens[max(p + 1, fe - 1)].line, mem_indent))
                                        m_idx = fe
                                        continue
                                m_idx += 1

                            cls_body_col = min(member_indents) if member_indents else (cls_indent + 2)
                            spans.append(make_span(cls_name, cls_name, "class", stmt_first, cls_end_ln, cls_indent, cls_body_col, None))
                            for m_name, m_kind, m_first_tok, m_end_ln, _m_ind in raw_members:
                                spans.append(
                                    make_span(f"{cls_name}.{m_name}", m_name, m_kind, m_first_tok, m_end_ln, cls_body_col, cls_body_col + 2, cls_name)
                                )
                            idx = close_idx + 1
                            continue

            if kw.kind == "ident" and kw.value == "function":
                f_pos = cur + 1
                if f_pos < total and tokens[f_pos].kind == "punct" and tokens[f_pos].value == "*":
                    f_pos += 1
                if f_pos < total and tokens[f_pos].kind == "ident":
                    fn_name = tokens[f_pos].value
                    fb = f_pos + 1
                    while fb < total and not (tokens[fb].kind == "punct" and tokens[fb].value == "{" and tokens[fb].depth == 0 and tokens[fb].paren_depth == 0):
                        fb += 1
                    if fb < total:
                        f_close = find_matching_close_brace(fb)
                        if f_close is not None:
                            fn_indent = line_indent(stmt_first.line)
                            spans.append(make_span(fn_name, fn_name, "function", stmt_first, tokens[f_close].line, fn_indent, fn_indent + 2, None))
                            idx = f_close + 1
                            continue

            if not is_async_top and kw.kind == "ident" and kw.value in ("const", "let", "var"):
                if cur + 2 < total and tokens[cur + 1].kind == "ident" and tokens[cur + 2].kind == "punct" and tokens[cur + 2].value == "=":
                    var_name = tokens[cur + 1].value
                    ve = scan_expr(cur + 3, total, 0)
                    v_indent = line_indent(stmt_first.line)
                    spans.append(make_span(var_name, var_name, "const", stmt_first, tokens[max(cur + 2, ve - 1)].line, v_indent, v_indent + 2, None))
                    idx = ve
                    continue

            if (
                not is_async_top
                and cur == idx
                and kw.kind == "ident"
                and kw.value in seen_classes
                and cur + 3 < total
                and tokens[cur + 1].kind == "punct"
                and tokens[cur + 1].value == "."
                and tokens[cur + 2].kind == "ident"
                and tokens[cur + 3].kind == "punct"
                and tokens[cur + 3].value == "="
                and not (cur + 4 < total and tokens[cur + 4].kind == "punct" and tokens[cur + 4].value == "=")
            ):
                fe = scan_expr(cur + 4, total, 0)
                f_indent = line_indent(stmt_first.line)
                spans.append(
                    make_span(
                        f"{kw.value}.{tokens[cur + 2].value}", tokens[cur + 2].value, "field",
                        stmt_first, tokens[max(cur + 3, fe - 1)].line, f_indent, f_indent + 2, None,
                    )
                )
                idx = fe
                continue

            idx += 1

        return spans, None

    @classmethod
    def index_symbols(
        cls, source_text: str, suffix: str, include_call_spans: bool = False
    ) -> Tuple[Optional[List[SymbolSpan]], Optional[str]]:
        """Index top-level, class-member, and optional JS call/IIFE/@section spans."""
        norm = str(source_text or "").replace("\r\n", "\n").replace("\r", "\n")
        ext = str(suffix or "").lower()
        if ext in cls.PYTHON_EXTS:
            return cls._index_python_symbols(norm)
        if ext in cls.JS_EXTS:
            spans, err = cls._index_js_symbols(norm)
            if err is not None or spans is None or not include_call_spans or JsCallSpanIndexer is None:
                return spans, err
            return spans + JsCallSpanIndexer.index_extended_spans_from_source(norm, cls, spans), None
        return None, f"Unsupported extension {ext!r} for symbol resolution."

    @staticmethod
    def _empty_imports_span() -> SymbolSpan:
        """Return zero-width synthetic __imports__ span anchored at line 1 col 0."""
        return SymbolSpan("__imports__", "__imports__", "imports", 1, 1, 0, 0, 0, 0, None)

    @classmethod
    def extract_symbol_slice(
        cls, source_text: str, suffix: str, symbol_spec: str
    ) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        """Return 1-based line bounds and declaration slice for symbol_spec."""
        spec = str(symbol_spec or "").strip()
        if not spec or not cls.is_valid_symbol_spec(spec):
            return None, f"Invalid symbol selector {symbol_spec!r}."
        spec = JsCallSpanIndexer.canonicalize_symbol_spec(spec) if JsCallSpanIndexer is not None else spec
        norm = str(source_text or "").replace("\r\n", "\n").replace("\r", "\n")
        spans, err = cls.index_symbols(norm, suffix, include_call_spans=True)
        if err is not None or spans is None:
            return None, err or "Failed to index symbols."
        matches = [s for s in spans if s.symbol == spec]
        if not matches and spec == "__imports__":
            return {"symbol": "__imports__", "kind": "imports", "start_line": 1, "end_line": 1, "content": ""}, None
        if not matches:
            return None, f"Symbol '{spec}' not found."
        if len(matches) > 1:
            locs = ", ".join(f"L{m.start_line}-L{m.end_line}" for m in matches)
            return None, f"Ambiguous symbol '{spec}' matched {len(matches)} definitions ({locs})."
        hit = matches[0]
        slice_txt = norm[hit.start_char : hit.end_char]
        return {"symbol": hit.symbol, "kind": hit.kind, "start_line": hit.start_line, "end_line": hit.end_line, "content": (slice_txt + "\n") if (slice_txt and not slice_txt.endswith("\n")) else slice_txt}, None

    @classmethod
    def compute_symbol_digests(cls, source_text: str, suffix: str) -> Dict[str, str]:
        """Return {symbol_spec: sha256_hex} for unambiguous indexed symbols."""
        import hashlib

        norm = str(source_text or "").replace("\r\n", "\n").replace("\r", "\n")
        spans, err = cls.index_symbols(norm, suffix, include_call_spans=True)
        if err is not None or not spans:
            return {}
        counts: Dict[str, int] = {}
        for sp in spans:
            counts[sp.symbol] = counts.get(sp.symbol, 0) + 1
        digests: Dict[str, str] = {}
        for sp in spans:
            if counts.get(sp.symbol, 0) == 1:
                slice_txt = norm[sp.start_char : sp.end_char]
                txt = slice_txt if slice_txt.endswith("\n") else (slice_txt + "\n")
                digests[sp.symbol] = hashlib.sha256(txt.encode("utf-8")).hexdigest()
        return digests

    @classmethod
    def _normalize_code_signature(cls, text: str, ext: str) -> str:
        """Canonicalize Python AST or JS token stream for idempotent hunk comparison."""
        dedented = textwrap.dedent(text.replace("\r\n", "\n").replace("\r", "\n")).strip()
        if not dedented:
            return ""
        if ext in cls.PYTHON_EXTS:
            try:
                tree = ast.parse(dedented)
                if tree.body:
                    return "py:" + "|".join(ast.dump(n, include_attributes=False) for n in tree.body)
            except SyntaxError:
                pass
        elif ext in cls.JS_EXTS:
            toks, err = cls._lex_js_tokens(dedented)
            if err is None and toks:
                end_i = len(toks) - (1 if toks[-1].kind == "punct" and toks[-1].value == ";" else 0)
                parts: List[str] = []
                for idx in range(end_i):
                    tok = toks[idx]
                    nxt = toks[idx + 1] if idx + 1 < end_i else None
                    if tok.kind == "punct" and tok.value == ";" and (
                        nxt is None or (nxt.kind == "punct" and nxt.value == "}") or (tok.paren_depth == 0 and nxt.line > tok.line)
                    ):
                        continue
                    if tok.kind == "punct" and tok.value == "," and nxt is not None and nxt.kind == "punct" and nxt.value in ("}", ")"):
                        continue
                    raw = dedented[tok.start : tok.end]
                    if tok.kind == "lit" and tok.value in ("'", '"') and len(raw) >= 2 and "\\" not in raw and "'" not in raw[1:-1] and '"' not in raw[1:-1]:
                        raw = f"'{raw[1:-1]}'"
                    parts.append(raw)
                return "js:" + " ".join(parts)
        return "raw:" + "\n".join(ln.strip() for ln in dedented.split("\n") if ln.strip())

    @classmethod
    def _dedupe_imports_hunk(cls, aligned_txt: str, imp_src: str, ext: str) -> Optional[str]:
        """Drop already-present import statements when inserting into __imports__."""
        if not imp_src.strip():
            return aligned_txt
        if ext in cls.PYTHON_EXTS:
            try:
                imp_tree = ast.parse(imp_src)
                h_tree = ast.parse(aligned_txt)
            except SyntaxError:
                return aligned_txt
            existing = {ast.dump(st, include_attributes=False) for st in imp_tree.body}
            h_lines = aligned_txt.split("\n")
            kept: List[str] = []
            for st in h_tree.body:
                if ast.dump(st, include_attributes=False) in existing:
                    continue
                s_ln = min([st.lineno] + [d.lineno for d in getattr(st, "decorator_list", ())])
                e_ln = getattr(st, "end_lineno", st.lineno) or st.lineno
                kept.append("\n".join(h_lines[s_ln - 1 : e_ln]))
            return "\n".join(kept) if kept else None
        if ext in cls.JS_EXTS:
            imp_chunks = re.split(r"\n(?=[ \t]*import\b)", imp_src.strip())
            existing_js = {cls._normalize_code_signature(c, ext) for c in imp_chunks if c.strip()}
            h_chunks = re.split(r"\n(?=[ \t]*import\b)", aligned_txt.strip())
            if all(c.lstrip().startswith("import") for c in h_chunks if c.strip()):
                kept_js = [c for c in h_chunks if cls._normalize_code_signature(c, ext) not in existing_js]
                return "\n".join(kept_js) if kept_js else None
        return aligned_txt

    @classmethod
    def _filter_idempotent_insert(
        cls,
        op: str,
        aligned_txt: str,
        target_span: SymbolSpan,
        norm_src: str,
        ext: str,
        all_spans: Sequence[SymbolSpan],
        mutated_ranges: Sequence[Tuple[int, int]],
    ) -> Optional[str]:
        """Return None when insert_before/insert_after duplicates an adjacent declaration."""
        if target_span.symbol == "__imports__" and target_span.start_char < target_span.end_char:
            deduped = cls._dedupe_imports_hunk(
                aligned_txt, norm_src[target_span.start_char : target_span.end_char], ext
            )
            if deduped is None:
                return None
            aligned_txt = deduped
        hunk_sig = cls._normalize_code_signature(aligned_txt, ext)
        if not hunk_sig:
            return None

        def overlaps_mutated(rng_s: int, rng_e: int) -> bool:
            return any(max(rng_s, ms) < min(rng_e, me) for ms, me in mutated_ranges)

        def gap_clean(g_s: int, g_e: int) -> bool:
            return all(not ln.strip() or ln.lstrip().startswith(("#", "//")) for ln in norm_src[g_s:g_e].split("\n"))

        if target_span.symbol != "__imports__" and not overlaps_mutated(target_span.start_char, target_span.end_char):
            if cls._normalize_code_signature(norm_src[target_span.start_char : target_span.end_char], ext) == hunk_sig:
                return None

        sibs = sorted(
            [
                s for s in all_spans
                if s.parent_class == target_span.parent_class
                and s.symbol != "__imports__"
                and not (s.symbol != target_span.symbol and s.start_char <= target_span.start_char and target_span.end_char <= s.end_char)
            ],
            key=lambda s: (s.start_char, s.end_char),
        )
        t_idx = next((i for i, s in enumerate(sibs) if s.symbol == target_span.symbol and s.start_char == target_span.start_char), -1)
        if t_idx >= 0:
            for width in range(1, 5):
                win = (
                    sibs[t_idx - width : t_idx]
                    if (op == "insert_before" and t_idx >= width)
                    else (sibs[t_idx + 1 : t_idx + 1 + width] if (op == "insert_after" and t_idx + width < len(sibs)) else [])
                )
                if not win or overlaps_mutated(win[0].start_char, win[-1].end_char):
                    break
                b_ok = gap_clean(win[-1].end_char, target_span.start_char) if op == "insert_before" else gap_clean(target_span.end_char, win[0].start_char)
                if not b_ok or any(not gap_clean(win[k].end_char, win[k + 1].start_char) for k in range(len(win) - 1)):
                    break
                if cls._normalize_code_signature(norm_src[win[0].start_char : win[-1].end_char], ext) == hunk_sig:
                    return None

        n_ln = len(aligned_txt.split("\n"))
        if op == "insert_before":
            trimmed_pre = norm_src[: target_span.start_char].rstrip(" \t\n")
            pre_lines = trimmed_pre.split("\n") if trimmed_pre else []
            if len(pre_lines) >= n_ln:
                cand_pre = "\n".join(pre_lines[-n_ln:])
                c_s = len(trimmed_pre) - len(cand_pre)
                if not overlaps_mutated(c_s, len(trimmed_pre)) and cls._normalize_code_signature(cand_pre, ext) == hunk_sig:
                    return None
        else:
            raw_post = norm_src[target_span.end_char :]
            lead_len = len(raw_post) - len(raw_post.lstrip("\n"))
            post_lines = raw_post[lead_len:].split("\n") if raw_post[lead_len:] else []
            if len(post_lines) >= n_ln:
                cand_post = "\n".join(post_lines[:n_ln])
                c_s = target_span.end_char + lead_len
                if not overlaps_mutated(c_s, c_s + len(cand_post)) and cls._normalize_code_signature(cand_post, ext) == hunk_sig:
                    return None
        return aligned_txt

    def compose_same_symbol_hunks(
        self, sym_hunks: Sequence[PatchHunk], target_span: SymbolSpan, norm_src: str,
        ext: str, filename: str, all_spans: Sequence[SymbolSpan] = (), mutated_ranges: Sequence[Tuple[int, int]] = (),
    ) -> Tuple[Optional[List[Tuple[int, int, str, PatchHunk, SymbolSpan]]], Optional[str]]:
        """Compose and deduplicate hunks targeting a single symbol span."""
        eff_hunks = JsCallSpanIndexer.normalize_section_hunks(sym_hunks, target_span) if JsCallSpanIndexer is not None else list(sym_hunks)
        if ClassConstantAndImportIndexer is not None:
            seen_ops, d_err = ClassConstantAndImportIndexer.dedupe_same_symbol_hunks(
                eff_hunks, target_span, ext, filename, align_fn=self._align_hunk_indentation, sig_fn=self._normalize_code_signature,
            )
            if d_err is not None or seen_ops is None:
                return None, d_err
        else:
            seen_ops = {}
            for hk in eff_hunks:
                if hk.op in seen_ops and hk.op != "delete" and hk.body.strip() != seen_ops[hk.op].body.strip():
                    return None, f"Overlapping or conflicting patch hunks between '{seen_ops[hk.op].symbol}' ({hk.op}) and '{hk.symbol}' ({hk.op}) in {filename}."
                seen_ops.setdefault(hk.op, hk)
            if "delete" in seen_ops and len(seen_ops) > 1:
                other = next(op for op in seen_ops if op != "delete")
                return None, f"Overlapping or conflicting patch hunks between '{seen_ops['delete'].symbol}' (delete) and '{seen_ops[other].symbol}' ({other}) in {filename}."
        if "delete" in seen_ops:
            rep_s, rep_e = self._compute_delete_char_range(norm_src, target_span)
            return [(rep_s, rep_e, "", seen_ops["delete"], target_span)], None
        before_txt = self._filter_idempotent_insert("insert_before", self._align_hunk_indentation(seen_ops["insert_before"].body, target_span, ext), target_span, norm_src, ext, all_spans, mutated_ranges) if "insert_before" in seen_ops else None
        after_txt = self._filter_idempotent_insert("insert_after", self._align_hunk_indentation(seen_ops["insert_after"].body, target_span, ext), target_span, norm_src, ext, all_spans, mutated_ranges) if "insert_after" in seen_ops else None
        is_empty_imp = target_span.symbol == "__imports__" and target_span.start_char == target_span.end_char
        empty_sep = "\n\n" if (is_empty_imp and norm_src and not norm_src.startswith("\n")) else ("\n" if (is_empty_imp and norm_src.startswith("\n")) else "")
        join_sep = ClassConstantAndImportIndexer.hunk_join_sep if ClassConstantAndImportIndexer is not None else (lambda _sp, _b=None: "\n\n")
        if "replace" in seen_ops:
            mid_txt = self._align_hunk_indentation(seen_ops["replace"].body, target_span, ext)
            if target_span.symbol == "__imports__" and target_span.split_bootstrap and ClassConstantAndImportIndexer is not None:
                mid_txt, split_err = ClassConstantAndImportIndexer.canonicalize_split_imports_replace(norm_src[target_span.start_char : target_span.end_char], mid_txt, filename)
                if split_err is not None or mid_txt is None:
                    return None, split_err
            composed = (before_txt + join_sep(target_span, before_txt) + mid_txt) if before_txt is not None else mid_txt
            if after_txt is not None:
                composed = composed + join_sep(target_span, after_txt) + after_txt
            return [(target_span.start_char, target_span.end_char, composed + empty_sep, seen_ops["replace"], target_span)], None
        ops_out: List[Tuple[int, int, str, PatchHunk, SymbolSpan]] = []
        if before_txt is not None:
            ops_out.append((target_span.start_char, target_span.start_char, before_txt + (empty_sep if is_empty_imp else join_sep(target_span, before_txt)), seen_ops["insert_before"], target_span))
        if after_txt is not None:
            ops_out.append((target_span.end_char, target_span.end_char, (after_txt + empty_sep) if is_empty_imp else (join_sep(target_span, after_txt) + after_txt), seen_ops["insert_after"], target_span))
        return ops_out, None

    _compose_same_symbol_hunks = compose_same_symbol_hunks

    def _align_hunk_indentation(self, raw_body: str, target_span: SymbolSpan, ext: str) -> str:
        """Align outer hunk indentation while preserving internal indentation."""
        norm_body = self.validator.normalize_pipe_escapes(raw_body.replace("\r\n", "\n").replace("\r", "\n")).strip("\n")
        if ext in self.PYTHON_EXTS:
            dedented = textwrap.dedent(norm_body)
            prefix = " " * (target_span.indent_col if target_span.parent_class is not None else 0)
            return "\n".join((f"{prefix}{ln}" if ln.strip() else "") for ln in dedented.split("\n")) if prefix else dedented
        body_lines = norm_body.split("\n")
        first_non_empty = next((ln for ln in body_lines if ln.strip()), "")
        first_lead = len(first_non_empty) - len(first_non_empty.lstrip(" "))
        if first_lead == target_span.indent_col:
            return norm_body
        js_prefix = " " * target_span.indent_col
        if "`" not in norm_body:
            return "\n".join((f"{js_prefix}{ln}" if ln.strip() else "") for ln in textwrap.dedent(norm_body).split("\n"))
        if first_lead == 0 and target_span.indent_col > 0:
            return "\n".join((f"{js_prefix}{ln}" if ln.strip() else "") for ln in body_lines)
        return norm_body

    @staticmethod
    def _compute_delete_char_range(norm_src: str, span: SymbolSpan) -> Tuple[int, int]:
        """Delegate constant-aware deletion range calculation to ClassConstantAndImportIndexer."""
        if ClassConstantAndImportIndexer is not None:
            return ClassConstantAndImportIndexer.compute_delete_char_range(norm_src, span)
        n, s, e = len(norm_src), span.start_char, span.end_char
        if e < n and norm_src[e] == "\n":
            e += 1
        if e < n and norm_src[e] == "\n":
            e += 1
        elif s >= 2 and norm_src[s - 1] == "\n" and norm_src[s - 2] == "\n":
            s -= 1
        return s, e

    def apply_patch(self, source_text: str, raw_patch_text: str, target_path: Path) -> Tuple[Optional[str], Optional[str]]:
        """Apply symbol hunks in reverse order while preserving other bytes."""
        ext = target_path.suffix.lower()
        if ext not in self.SUPPORTED_EXTS:
            return None, f"SymbolPatchApplier does not support {target_path.name} ({ext})."
        hunks, h_err = self.parse_hunks(raw_patch_text)
        if h_err is not None or hunks is None:
            return None, h_err or "Invalid [PATCH] payload."
        norm_src = str(source_text or "").replace("\r\n", "\n").replace("\r", "\n")
        spans, s_err = self.index_symbols(norm_src, ext, include_call_spans=True)
        if s_err is not None or spans is None:
            return None, s_err or f"Failed to index symbols in {target_path.name}."
        grouped_hunks: Dict[str, List[PatchHunk]] = {}
        span_by_sym: Dict[str, SymbolSpan] = {}
        for hunk in hunks:
            if hunk.symbol not in span_by_sym:
                matches = [s for s in spans if s.symbol == hunk.symbol] or ([self._empty_imports_span()] if hunk.symbol == "__imports__" else [])
                if not matches:
                    return None, f"Symbol '{hunk.symbol}' not found in {target_path.name} (hunk at line {hunk.header_line})."
                if len(matches) > 1:
                    return None, f"Ambiguous symbol '{hunk.symbol}' in {target_path.name} matched {len(matches)} definitions ({', '.join(f'L{m.start_line}-L{m.end_line}' for m in matches)})."
                span_by_sym[hunk.symbol] = matches[0]
            grouped_hunks.setdefault(hunk.symbol, []).append(hunk)
        mutated_ranges = [(span_by_sym[sym].start_char, span_by_sym[sym].end_char) for sym, h_list in grouped_hunks.items() if any(h.op in ("replace", "delete") for h in h_list)]
        resolved_ops: List[Tuple[int, int, str, PatchHunk, SymbolSpan]] = []
        for sym, sym_hunks in grouped_hunks.items():
            composed_list, c_err = self.compose_same_symbol_hunks(sym_hunks, span_by_sym[sym], norm_src, ext, target_path.name, spans, mutated_ranges)
            if c_err is not None or composed_list is None:
                return None, c_err or f"Failed to compose hunks for '{sym}'."
            resolved_ops.extend(composed_list)
        for i, (_s1, _e1, _t1, h1, sp1) in enumerate(resolved_ops):
            for _s2, _e2, _t2, h2, sp2 in resolved_ops[i + 1 :]:
                encl1 = sp1.symbol != sp2.symbol and sp1.start_char <= sp2.start_char and sp2.end_char <= sp1.end_char and h1.op in ("replace", "delete")
                encl2 = sp1.symbol != sp2.symbol and sp2.start_char <= sp1.start_char and sp1.end_char <= sp2.end_char and h2.op in ("replace", "delete")
                if encl1 or encl2:
                    return None, f"Overlapping or conflicting patch hunks between '{h1.symbol}' ({h1.op}) and '{h2.symbol}' ({h2.op}) in {target_path.name}."
        if ClassConstantAndImportIndexer is not None:
            resolved_ops = ClassConstantAndImportIndexer.coalesce_adjacent_delete_ops(norm_src, resolved_ops)
            resolved_ops = ClassConstantAndImportIndexer.coalesce_adjacent_write_ops(norm_src, resolved_ops, ext, sig_fn=self._normalize_code_signature, index_fn=self.index_symbols)
        for i, (s1, e1, _t1, h1, _sp1) in enumerate(resolved_ops):
            for s2, e2, _t2, h2, _sp2 in resolved_ops[i + 1 :]:
                if max(s1, s2) < min(e1, e2):
                    return None, f"Overlapping or conflicting patch hunks between '{h1.symbol}' ({h1.op}) and '{h2.symbol}' ({h2.op}) in {target_path.name}."
        def boundary_rank(item: Tuple[int, Tuple[int, int, str, PatchHunk, SymbolSpan]]) -> Tuple[int, int, int, int]:
            orig_i, (rs, re_pos, _txt, hk, sp) = item
            rank = 0 if sp.symbol == "__imports__" else (1 if (hk.op == "insert_after" and sp.parent_class is not None) else (2 if hk.op == "insert_after" else (4 if (hk.op == "insert_before" and sp.parent_class is None) else (5 if hk.op == "insert_before" else 3))))
            return (rs, re_pos, rank, orig_i)
        out = norm_src
        for _orig_idx, (rep_s, rep_e, rep_text, _hunk, _span) in sorted(enumerate(resolved_ops), key=boundary_rank, reverse=True):
            out = out[:rep_s] + rep_text + out[rep_e:]
        return (out + "\n") if (out and not out.endswith("\n")) else out, None
