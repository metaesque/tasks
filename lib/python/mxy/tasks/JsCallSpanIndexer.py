"""JavaScript test/describe call-span, classic-IIFE declaration, and @section indexer."""

import dataclasses
import hashlib
import re
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple


class JsCallSpanIndexer:
    """Indexes JS test/describe calls, 1-level classic-IIFE symbols, and @section blocks."""

    CALLEES = ("test", "describe")
    CALL_SPEC_OUTER_RE = re.compile(r"^(test|describe)\(\s*(['\"`])(.*)\2\s*\)$", re.DOTALL)
    CALL_HUNK_HEADER_RE = re.compile(
        r"^@@\s+([A-Za-z_][A-Za-z0-9_]*)\s+((?:test|describe)\(.+\))\s*$"
    )
    SECTION_SPEC_RE = re.compile(r"^(?://[ \t]*)?@section[ \t]+([^\r\n`]+?)[ \t]*$")
    SECTION_LINE_RE = re.compile(r"^[ \t]*//[ \t]*@section[ \t]+([^\r\n`]+?)[ \t]*$")
    ENDSECTION_LINE_RE = re.compile(r"^[ \t]*//[ \t]*@endsection\b")
    EXT_NS_SPEC_RE = re.compile(
        r"^[A-Za-z_$][A-Za-z0-9_$]*(?:\.[A-Za-z_$][A-Za-z0-9_$]*){1,2}$"
    )
    NON_STATEMENT_PREV_IDENTS = frozenset(
        {"function", "class", "const", "let", "var", "import", "from", "as"}
    )
    EXPR_CONT_AFTER = frozenset(
        {
            "=", "=>", "+", "-", "*", "/", "%", "&", "|", "^", "!", "~",
            "?", ":", ",", ".", "?.", "<", ">", "in", "instanceof",
            "typeof", "void", "delete", "new", "await", "yield", "async",
        }
    )
    EXPR_CONT_BEFORE = frozenset(
        {".", "?.", "?", ":", "=>", ";", ",", "in", "instanceof", "&", "|"}
    )

    @classmethod
    def _decode_js_quoted_title(cls, quote_char: str, raw_inner: str) -> Optional[str]:
        """Unescape a single-, double-, or template-quoted title literal and reject extra args."""
        out: List[str] = []
        i = 0
        n = len(raw_inner)
        while i < n:
            ch = raw_inner[i]
            if ch in ("\n", "\r"):
                return None
            if ch == "\\":
                if i + 1 >= n:
                    return None
                nxt = raw_inner[i + 1]
                esc = {"n": "\n", "r": "\r", "t": "\t", "\\": "\\", "'": "'", '"': '"', "`": "`"}
                out.append(esc.get(nxt, nxt))
                i += 2
                continue
            if ch == quote_char:
                return None
            if quote_char == "`" and ch == "$" and i + 1 < n and raw_inner[i + 1] == "{":
                return None
            out.append(ch)
            i += 1
        decoded = "".join(out)
        return decoded if decoded else None

    @staticmethod
    def _encode_single_quoted_title(title: str) -> str:
        """Encode a decoded title string into canonical single-quoted JavaScript notation."""
        escaped = (
            title.replace("\\", "\\\\")
            .replace("'", "\\'")
            .replace("\n", "\\n")
            .replace("\r", "\\r")
            .replace("\t", "\\t")
        )
        return f"'{escaped}'"

    @classmethod
    def canonicalize_call_spec(cls, raw_spec: str) -> Optional[str]:
        """Validate and canonicalize a top-level JS test(...) or describe(...) selector."""
        cleaned = str(raw_spec or "").strip()
        m = cls.CALL_SPEC_OUTER_RE.match(cleaned)
        if not m:
            return None
        callee, quote_char, raw_inner = m.group(1), m.group(2), m.group(3)
        title = cls._decode_js_quoted_title(quote_char, raw_inner)
        if title is None:
            return None
        return f"{callee}({cls._encode_single_quoted_title(title)})"

    @classmethod
    def is_valid_call_spec(cls, raw_spec: str) -> bool:
        """Return True if raw_spec is a valid JS test(...) or describe(...) call selector."""
        return cls.canonicalize_call_spec(raw_spec) is not None

    @classmethod
    def canonicalize_section_spec(cls, raw_spec: str) -> Optional[str]:
        """Validate and canonicalize '@section name' or '// @section name' to '@section name'."""
        cleaned = str(raw_spec or "").strip()
        m = cls.SECTION_SPEC_RE.match(cleaned)
        if not m:
            return None
        collapsed = " ".join(m.group(1).strip().split())
        return f"@section {collapsed}" if collapsed else None

    @classmethod
    def is_valid_section_spec(cls, raw_spec: str) -> bool:
        """Return True if raw_spec is a valid '@section name' selector."""
        return cls.canonicalize_section_spec(raw_spec) is not None

    @classmethod
    def is_valid_symbol_extension(cls, raw_spec: str) -> bool:
        """Return True for valid JS call spans, '@section name', or dotted Namespace.prop specs."""
        cleaned = str(raw_spec or "").strip()
        return (
            cls.is_valid_call_spec(cleaned)
            or cls.is_valid_section_spec(cleaned)
            or bool(cls.EXT_NS_SPEC_RE.match(cleaned))
        )

    @classmethod
    def canonicalize_symbol_spec(cls, raw_spec: str) -> str:
        """Canonicalize JS call or @section selectors, else return trimmed raw_spec."""
        cleaned = str(raw_spec or "").strip()
        canon_call = cls.canonicalize_call_spec(cleaned)
        if canon_call is not None:
            return canon_call
        canon_sec = cls.canonicalize_section_spec(cleaned)
        if canon_sec is not None:
            return canon_sec
        return cleaned

    @classmethod
    def match_hunk_header(
        cls, stripped_line: str, fallback_re: Any
    ) -> Optional[Tuple[str, str]]:
        """Parse an @@ op target header supporting spaced JS call and @section selectors."""
        m = fallback_re.match(stripped_line)
        if m:
            return m.group(1).strip().lower(), (m.group(2) or "").strip()
        cm = cls.CALL_HUNK_HEADER_RE.match(stripped_line)
        if cm:
            return cm.group(1).strip().lower(), cm.group(2).strip()
        return None

    @classmethod
    def _is_top_level_call_start(cls, tokens: Sequence[Any], idx: int) -> Tuple[bool, Any]:
        """Return (is_valid_start, anchor_token) for a top-level test/describe identifier."""
        tok = tokens[idx]
        if idx == 0:
            return True, tok
        prev = tokens[idx - 1]
        if prev.value in (".", "?."):
            return False, tok
        if prev.kind == "ident" and prev.value in cls.NON_STATEMENT_PREV_IDENTS:
            return False, tok
        if prev.kind == "ident" and prev.value == "await" and prev.depth == 0 and prev.paren_depth == 0:
            before_await = tokens[idx - 2] if idx >= 2 else None
            if before_await is None or before_await.line < prev.line or before_await.value in (";", "}"):
                return True, prev
            return False, tok
        if prev.line < tok.line or prev.value in (";", "}"):
            return True, tok
        return False, tok

    @classmethod
    def index_call_spans(
        cls,
        norm_source: str,
        tokens: Sequence[Any],
        lines: Sequence[str],
        offsets: Sequence[int],
        span_cls: Any,
    ) -> List[Any]:
        """Index top-level Node test('title', ...) and describe('title', ...) spans from tokens."""
        spans: List[Any] = []
        total = len(tokens)
        idx = 0
        while idx + 3 < total:
            tok = tokens[idx]
            if (
                tok.kind == "ident"
                and tok.value in cls.CALLEES
                and tok.depth == 0
                and tok.paren_depth == 0
            ):
                ok_start, lead_tok = cls._is_top_level_call_start(tokens, idx)
                open_p, lit_tok, after_lit = tokens[idx + 1], tokens[idx + 2], tokens[idx + 3]
                if (
                    ok_start
                    and open_p.kind == "punct" and open_p.value == "(" and open_p.depth == 0 and open_p.paren_depth == 0
                    and lit_tok.kind == "lit" and lit_tok.value in ("'", '"', "`") and lit_tok.depth == 0 and lit_tok.paren_depth == 1
                    and after_lit.kind == "punct" and after_lit.value in (",", ")") and after_lit.depth == 0
                ):
                    raw_lit = norm_source[lit_tok.start : lit_tok.end]
                    canon_sym = (
                        cls.canonicalize_call_spec(f"{tok.value}({raw_lit})")
                        if len(raw_lit) >= 2 and raw_lit[0] == raw_lit[-1]
                        else None
                    )
                    close_idx = idx + 3 if after_lit.value == ")" else -1
                    k = idx + 4
                    while close_idx < 0 and k < total:
                        tk = tokens[k]
                        if tk.kind == "punct" and tk.value == ")" and tk.depth == 0 and tk.paren_depth == 0:
                            close_idx = k
                            break
                        k += 1
                    if close_idx > 0:
                        end_idx = close_idx
                        if (
                            close_idx + 1 < total
                            and tokens[close_idx + 1].kind == "punct"
                            and tokens[close_idx + 1].value == ";"
                            and tokens[close_idx + 1].depth == 0
                            and tokens[close_idx + 1].paren_depth == 0
                        ):
                            end_idx = close_idx + 1
                        if canon_sym is not None:
                            s_ln = lead_tok.jsdoc_start_line or lead_tok.line
                            e_ln = tokens[end_idx].line
                            ind = len(lines[lead_tok.line - 1]) - len(lines[lead_tok.line - 1].lstrip(" "))
                            spans.append(
                                span_cls(
                                    canon_sym, canon_sym, "call_span", s_ln, e_ln,
                                    offsets[s_ln - 1], offsets[e_ln - 1] + len(lines[e_ln - 1]),
                                    ind, ind, None,
                                )
                            )
                        idx = end_idx + 1
                        continue
            idx += 1
        return spans

    @staticmethod
    def _match_delim(tokens: Sequence[Any], open_idx: int, close_ch: str) -> Optional[int]:
        """Find matching '}' or ')' token index at the same depth as tokens[open_idx]."""
        open_tok = tokens[open_idx]
        for k in range(open_idx + 1, len(tokens)):
            tk = tokens[k]
            if tk.kind != "punct" or tk.value != close_ch:
                continue
            if close_ch == "}" and tk.depth == open_tok.depth:
                return k
            if close_ch == ")" and tk.depth == open_tok.depth and tk.paren_depth == open_tok.paren_depth:
                return k
        return None

    @classmethod
    def _parse_callable_head(
        cls, tokens: Sequence[Any], pos: int, lim: int, want_d: int, want_p: int
    ) -> Optional[Tuple[int, int]]:
        """Match '[async] function [name](...){...}' or arrow '(...)=>{...}' and return (open_b, close_b)."""
        if pos >= lim:
            return None
        cur = pos + 1 if (tokens[pos].kind == "ident" and tokens[pos].value == "async") else pos
        if cur >= lim:
            return None
        tk = tokens[cur]
        open_b: Optional[int] = None
        if tk.kind == "ident" and tk.value == "function" and tk.depth == want_d and tk.paren_depth == want_p:
            p = cur + 1
            if p < lim and tokens[p].kind == "punct" and tokens[p].value == "*":
                p += 1
            if p < lim and tokens[p].kind == "ident":
                p += 1
            if p < lim and tokens[p].kind == "punct" and tokens[p].value == "(":
                cp = cls._match_delim(tokens, p, ")")
                if cp is not None and cp + 1 < lim and tokens[cp + 1].value == "{":
                    open_b = cp + 1
        elif tk.kind == "punct" and tk.value == "(" and tk.depth == want_d and tk.paren_depth == want_p:
            cp = cls._match_delim(tokens, cur, ")")
            if cp is not None and cp + 2 < lim and tokens[cp + 1].value == "=>" and tokens[cp + 2].value == "{":
                open_b = cp + 2
        elif tk.kind == "ident" and cur + 2 < lim and tokens[cur + 1].value == "=>" and tokens[cur + 2].value == "{":
            open_b = cur + 2
        if open_b is None:
            return None
        close_b = cls._match_delim(tokens, open_b, "}")
        return (open_b, close_b) if close_b is not None else None

    @classmethod
    def _find_outer_iife_bodies(cls, tokens: Sequence[Any]) -> List[Tuple[int, int, int, int]]:
        """Detect 1-level classic-IIFE and UMD factory bodies as (open_b, close_b, depth, paren)."""
        bodies: List[Tuple[int, int, int, int]] = []
        total = len(tokens)
        i = 0
        while i < total:
            tok = tokens[i]
            if tok.depth != 0 or tok.paren_depth != 0 or tok.bracket_depth != 0:
                i += 1
                continue
            prev = tokens[i - 1] if i > 0 else None
            stmt_ok = prev is None or prev.value in (";", "}") or (prev.line < tok.line and prev.kind != "ident")
            if tok.kind == "punct" and tok.value == "(" and stmt_ok:
                fn_pair = cls._parse_callable_head(tokens, i + 1, total, 0, 1)
                outer_close = cls._match_delim(tokens, i, ")")
                if fn_pair is not None and outer_close is not None:
                    open_b, close_b = fn_pair
                    inv_p: Optional[int] = None
                    if close_b + 1 == outer_close and outer_close + 1 < total:
                        nxt = tokens[outer_close + 1]
                        if nxt.value == "(":
                            inv_p = outer_close + 1
                        elif nxt.value == "." and outer_close + 3 < total and tokens[outer_close + 2].value in ("call", "apply") and tokens[outer_close + 3].value == "(":
                            inv_p = outer_close + 3
                    elif close_b + 1 < outer_close and tokens[close_b + 1].value == "(":
                        inv_p = close_b + 1
                    if inv_p is not None:
                        bodies.append((open_b, close_b, 1, 1))
                        inv_close = cls._match_delim(tokens, inv_p, ")") or outer_close
                        k = inv_p + 1
                        while k < inv_close:
                            if tokens[k].depth == 0 and tokens[k].paren_depth == 1:
                                umd = cls._parse_callable_head(tokens, k, inv_close, 0, 1)
                                if umd is not None:
                                    bodies.append((umd[0], umd[1], 1, 1))
                                    k = umd[1] + 1
                                    continue
                            k += 1
                        i = max(outer_close, inv_close) + 1
                        continue
            elif stmt_ok and (
                (tok.kind == "punct" and tok.value in ("!", "+", "-", "~"))
                or (tok.kind == "ident" and tok.value == "void")
            ):
                fn_pair = cls._parse_callable_head(tokens, i + 1, total, 0, 0)
                if fn_pair is not None and fn_pair[1] + 1 < total and tokens[fn_pair[1] + 1].value == "(":
                    inv_close = cls._match_delim(tokens, fn_pair[1] + 1, ")")
                    bodies.append((fn_pair[0], fn_pair[1], 1, 0))
                    i = (inv_close if inv_close is not None else fn_pair[1] + 1) + 1
                    continue
            i += 1
        return bodies

    @classmethod
    def _scan_stmt_end(
        cls, tokens: Sequence[Any], start_i: int, lim_i: int, base_d: int, base_p: int
    ) -> Tuple[int, bool]:
        """Scan to ';' or ASI boundary at (base_d, base_p); return (next_idx, has_top_comma)."""
        has_comma = False
        k = start_i
        while k < lim_i:
            tk = tokens[k]
            at_base = tk.depth == base_d and tk.paren_depth == base_p and tk.bracket_depth == 0
            if at_base and tk.kind == "punct" and tk.value == ";":
                return k + 1, has_comma
            if at_base and tk.kind == "punct" and tk.value == ",":
                has_comma = True
            if at_base and not (tk.kind == "punct" and tk.value in ("{", "(", "[")):
                if k + 1 >= lim_i:
                    return k + 1, has_comma
                nxt = tokens[k + 1]
                if nxt.line > tk.line and tk.value not in cls.EXPR_CONT_AFTER and nxt.value not in cls.EXPR_CONT_BEFORE:
                    return k + 1, has_comma
            k += 1
        return lim_i, has_comma

    @classmethod
    def _rhs_is_callable(
        cls, tokens: Sequence[Any], rhs_i: int, end_i: int, base_d: int, base_p: int
    ) -> bool:
        """Return True if RHS tokens begin a function expression or top-level arrow function."""
        if rhs_i >= end_i:
            return False
        first = tokens[rhs_i]
        if first.kind == "ident" and first.value in ("function", "async"):
            return True
        for k in range(rhs_i, min(end_i, rhs_i + 24)):
            tk = tokens[k]
            if tk.depth == base_d and tk.paren_depth == base_p and tk.kind == "punct" and tk.value == "=>":
                return True
        return False

    @classmethod
    def _index_scope_statements(
        cls,
        tokens: Sequence[Any],
        lines: Sequence[str],
        offsets: Sequence[int],
        span_cls: Any,
        start_i: int,
        lim_i: int,
        base_d: int,
        base_p: int,
        parent_tag: Optional[str],
        skip_classes: Set[str],
        ns_only: bool = False,
    ) -> List[Any]:
        """Index unambiguous const/let/var and Namespace.prop statements at (base_d, base_p)."""
        out: List[Any] = []
        idx = start_i
        while idx < lim_i:
            tok = tokens[idx]
            if tok.depth != base_d or tok.paren_depth != base_p or tok.bracket_depth != 0 or tok.value == ";":
                idx += 1
                continue
            prev = tokens[idx - 1] if idx > start_i else None
            if prev is not None and not (prev.line < tok.line or prev.value in (";", "}")):
                idx += 1
                continue
            s_ln = tok.jsdoc_start_line or tok.line
            ind = len(lines[tok.line - 1]) - len(lines[tok.line - 1].lstrip(" "))

            if not ns_only and tok.kind == "ident" and tok.value in ("const", "let", "var"):
                if idx + 2 < lim_i and tokens[idx + 1].kind == "ident" and tokens[idx + 2].value == "=" and not (idx + 3 < lim_i and tokens[idx + 3].value == "="):
                    v_name = tokens[idx + 1].value
                    ve, has_comma = cls._scan_stmt_end(tokens, idx + 3, lim_i, base_d, base_p)
                    if not has_comma:
                        e_ln = tokens[max(idx + 2, ve - 1)].line
                        v_kind = "function" if cls._rhs_is_callable(tokens, idx + 3, ve, base_d, base_p) else "const"
                        out.append(span_cls(v_name, v_name, v_kind, s_ln, e_ln, offsets[s_ln - 1], offsets[e_ln - 1] + len(lines[e_ln - 1]), ind, ind + 2, parent_tag))
                    idx = max(idx + 1, ve)
                    continue

            if tok.kind == "ident" and tok.value != "this" and idx + 3 < lim_i and tokens[idx + 1].value == "." and tokens[idx + 2].kind == "ident":
                parts = [tok.value, tokens[idx + 2].value]
                eq_i = idx + 3
                if eq_i + 2 < lim_i and tokens[eq_i].value == "." and tokens[eq_i + 1].kind == "ident":
                    parts.append(tokens[eq_i + 1].value)
                    eq_i += 2
                if eq_i < lim_i and tokens[eq_i].value == "=" and not (eq_i + 1 < lim_i and tokens[eq_i + 1].value == "="):
                    fe, _ = cls._scan_stmt_end(tokens, eq_i + 1, lim_i, base_d, base_p)
                    if not (ns_only and len(parts) == 2 and parts[0] in skip_classes):
                        sym = ".".join(parts)
                        e_ln = tokens[max(eq_i, fe - 1)].line
                        a_kind = "function" if cls._rhs_is_callable(tokens, eq_i + 1, fe, base_d, base_p) else "field"
                        out.append(span_cls(sym, parts[-1], a_kind, s_ln, e_ln, offsets[s_ln - 1], offsets[e_ln - 1] + len(lines[e_ln - 1]), ind, ind + 2, parent_tag))
                    idx = max(idx + 1, fe)
                    continue
            idx += 1
        return out

    @staticmethod
    def _collect_non_code_lines(norm_source: str, tokens: Sequence[Any]) -> Set[int]:
        """Collect 1-based line numbers falling inside multiline literals or block comments."""
        masked: Set[int] = set()
        lit_ranges = [(t.start, t.end) for t in tokens if t.kind == "lit"]
        for t in tokens:
            if t.kind == "lit" and "\n" in norm_source[t.start : t.end]:
                end_ln = t.line + norm_source[t.start : t.end].count("\n")
                masked.update(range(t.line + 1, end_ln + 1))
        lit_idx = 0
        i, n, ln = 0, len(norm_source), 1
        while i < n:
            while lit_idx < len(lit_ranges) and lit_ranges[lit_idx][1] <= i:
                lit_idx += 1
            if lit_idx < len(lit_ranges) and lit_ranges[lit_idx][0] <= i < lit_ranges[lit_idx][1]:
                end_pos = lit_ranges[lit_idx][1]
                ln += norm_source[i:end_pos].count("\n")
                i = end_pos
                continue
            if norm_source[i : i + 2] == "//":
                nl = norm_source.find("\n", i + 2)
                if nl < 0:
                    break
                ln += 1
                i = nl + 1
                continue
            if norm_source[i : i + 2] == "/*":
                end_c = norm_source.find("*/", i + 2)
                seg = norm_source[i : (end_c + 2 if end_c >= 0 else n)]
                c_end_ln = ln + seg.count("\n")
                masked.update(range(ln, c_end_ln + 1))
                ln = c_end_ln
                i = (end_c + 2) if end_c >= 0 else n
                continue
            if norm_source[i] == "\n":
                ln += 1
            i += 1
        return masked

    @classmethod
    def _index_section_spans(
        cls,
        norm_source: str,
        tokens: Sequence[Any],
        lines: Sequence[str],
        offsets: Sequence[int],
        iife_bodies: Sequence[Tuple[int, int, int, int]],
        span_cls: Any,
    ) -> List[Any]:
        """Index '// @section name' comment-delimited blocks at top level and 1-level IIFE."""
        masked = cls._collect_non_code_lines(norm_source, tokens)
        tok_ptr = 0
        n_tok = len(tokens)
        grouped: Dict[Tuple[str, int], List[Tuple[int, str, int]]] = {}
        end_markers: Dict[Tuple[str, int], List[int]] = {}
        scope_caps: Dict[Tuple[str, int], int] = {("top", 0): len(lines)}
        iife_ranges = [
            (tokens[ob].line, tokens[cb].line, bd, bp) for ob, cb, bd, bp in iife_bodies
        ]
        for ob_ln, cb_ln, _bd, _bp in iife_ranges:
            scope_caps[("iife", ob_ln)] = max(ob_ln, cb_ln - 1)

        for ln_no, raw_ln in enumerate(lines, 1):
            if ln_no in masked:
                continue
            m_sec = cls.SECTION_LINE_RE.match(raw_ln)
            m_end = cls.ENDSECTION_LINE_RE.match(raw_ln) if m_sec is None else None
            if m_sec is None and m_end is None:
                continue
            char_off = offsets[ln_no - 1]
            while tok_ptr < n_tok and tokens[tok_ptr].start < char_off:
                tok_ptr += 1
            nt = tokens[tok_ptr] if tok_ptr < n_tok else None
            d = (nt.depth + (1 if nt.kind == "punct" and nt.value == "}" else 0)) if nt else 0
            p = (nt.paren_depth + (1 if nt.kind == "punct" and nt.value == ")" else 0)) if nt else 0
            b = (nt.bracket_depth + (1 if nt.kind == "punct" and nt.value == "]" else 0)) if nt else 0
            if b != 0:
                continue
            scope_key: Optional[Tuple[str, int]] = None
            if d == 0 and p == 0:
                scope_key = ("top", 0)
            else:
                for ob_ln, cb_ln, bd, bp in iife_ranges:
                    if ob_ln < ln_no < cb_ln and d == bd and p == bp:
                        scope_key = ("iife", ob_ln)
                        break
            if scope_key is None:
                continue
            if m_end is not None:
                end_markers.setdefault(scope_key, []).append(ln_no)
                continue
            canon = cls.canonicalize_section_spec(f"@section {m_sec.group(1)}")
            if canon is not None:
                ind = len(raw_ln) - len(raw_ln.lstrip(" "))
                grouped.setdefault(scope_key, []).append((ln_no, canon, ind))

        spans: List[Any] = []
        for s_key, items in grouped.items():
            cap_ln = scope_caps.get(s_key, len(lines))
            stops = end_markers.get(s_key, [])
            for i, (s_ln, canon, ind) in enumerate(items):
                lim_ln = (items[i + 1][0] - 1) if i + 1 < len(items) else cap_ln
                for st_ln in stops:
                    if s_ln < st_ln <= lim_ln:
                        lim_ln = st_ln
                        break
                e_ln = max(s_ln, lim_ln)
                while e_ln > s_ln and not lines[e_ln - 1].strip():
                    e_ln -= 1
                spans.append(
                    span_cls(
                        canon, canon, "section", s_ln, e_ln,
                        offsets[s_ln - 1], offsets[e_ln - 1] + len(lines[e_ln - 1]),
                        ind, ind, "__section__",
                    )
                )
        return spans

    @classmethod
    def index_call_spans_from_source(cls, source_text: str, applier_cls: Any) -> List[Any]:
        """Lex JS source via applier_cls and return top-level test/describe SymbolSpan items."""
        from mxy.tasks.SymbolPatchApplier import SymbolSpan

        norm = str(source_text or "").replace("\r\n", "\n").replace("\r", "\n")
        tokens, lex_err = applier_cls._lex_js_tokens(norm)
        if lex_err is not None or not tokens:
            return []
        lines = norm.split("\n")
        offsets = applier_cls._build_line_offsets(lines)
        return cls.index_call_spans(norm, tokens, lines, offsets, SymbolSpan)

    @classmethod
    def index_extended_spans_from_source(
        cls, source_text: str, applier_cls: Any, existing_spans: Sequence[Any] = ()
    ) -> List[Any]:
        """Index JS call spans, 1-level classic-IIFE symbols, Namespace.prop, and @section blocks."""
        from mxy.tasks.SymbolPatchApplier import SymbolSpan

        norm = str(source_text or "").replace("\r\n", "\n").replace("\r", "\n")
        tokens, lex_err = applier_cls._lex_js_tokens(norm)
        if lex_err is not None or not tokens:
            return []
        lines = norm.split("\n")
        offsets = applier_cls._build_line_offsets(lines)
        skip_cls = {sp.name for sp in existing_spans if getattr(sp, "kind", "") == "class" and getattr(sp, "parent_class", None) is None}

        out = cls.index_call_spans(norm, tokens, lines, offsets, SymbolSpan)
        out.extend(
            cls._index_scope_statements(
                tokens, lines, offsets, SymbolSpan, 0, len(tokens), 0, 0, None, skip_cls, ns_only=True
            )
        )
        iife_bodies = cls._find_outer_iife_bodies(tokens)
        for open_b, close_b, base_d, base_p in iife_bodies:
            out.extend(
                cls._index_scope_statements(
                    tokens, lines, offsets, SymbolSpan, open_b + 1, close_b, base_d, base_p, "__iife__", set(), ns_only=False
                )
            )
        out.extend(cls._index_section_spans(norm, tokens, lines, offsets, iife_bodies, SymbolSpan))
        return out

    @classmethod
    def compute_call_span_digests(cls, source_text: str, applier_cls: Any) -> Dict[str, str]:
        """Return {canonical_call_spec: sha256_hex} for unambiguous top-level JS test/describe spans."""
        norm = str(source_text or "").replace("\r\n", "\n").replace("\r", "\n")
        spans = cls.index_call_spans_from_source(norm, applier_cls)
        counts: Dict[str, int] = {}
        for sp in spans:
            counts[sp.symbol] = counts.get(sp.symbol, 0) + 1
        digests: Dict[str, str] = {}
        for sp in spans:
            if counts.get(sp.symbol, 0) != 1:
                continue
            slice_txt = norm[sp.start_char : sp.end_char]
            if not slice_txt.endswith("\n"):
                slice_txt += "\n"
            digests[sp.symbol] = hashlib.sha256(slice_txt.encode("utf-8")).hexdigest()
        return digests

    @classmethod
    def normalize_section_hunks(
        cls, sym_hunks: Sequence[Any], target_span: Any
    ) -> List[Any]:
        """Canonicalize '// @section' header lines inside section hunks."""
        if getattr(target_span, "kind", "") != "section":
            return list(sym_hunks)
        out: List[Any] = []
        for hk in sym_hunks:
            if getattr(hk, "op", "") == "delete" or not getattr(hk, "body", ""):
                out.append(hk)
                continue
            lines = str(hk.body).replace("\r\n", "\n").replace("\r", "\n").split("\n")
            for idx, ln in enumerate(lines):
                m_sec = cls.SECTION_LINE_RE.match(ln)
                if m_sec is not None:
                    ind = ln[: len(ln) - len(ln.lstrip(" \t"))]
                    canon = cls.canonicalize_section_spec(f"@section {m_sec.group(1)}")
                    if canon is not None:
                        lines[idx] = f"{ind}// {canon}"
                    break
                if ln.strip():
                    break
            out.append(dataclasses.replace(hk, body="\n".join(lines)))
        return out

    @classmethod
    def coalesce_same_symbol_hunks(
        cls,
        sym_hunks: Sequence[Any],
        target_span: Any,
        norm_src: str,
        applier: Any,
        ext: str = ".js",
        filename: str = "test.js",
        all_spans: Sequence[Any] = (),
        mutated_ranges: Sequence[Tuple[int, int]] = (),
    ) -> Tuple[Optional[List[Tuple[int, int, str, Any, Any]]], Optional[str]]:
        """Coalesce and deduplicate hunks on a JS call or @section span."""
        normalized = cls.normalize_section_hunks(sym_hunks, target_span)
        return applier.compose_same_symbol_hunks(
            normalized, target_span, norm_src, ext, filename, all_spans, mutated_ranges
        )
