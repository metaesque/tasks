"""Python class-constant, split-bootstrap __imports__, and JS field-span collaborator."""

import ast
import dataclasses
import sys
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple


class ClassConstantAndImportIndexer:
    """Indexes Python class attributes, guards split sys.path imports, and scans JS fields."""

    JS_CONT_END_PUNCT = frozenset(
        {"=", "+", "-", "*", "/", "%", "&", "|", "^", "?", ":", ",", ".", "!", "~", "<", ">", "=>"}
    )
    JS_CONT_END_IDENT = frozenset(
        {"new", "await", "typeof", "void", "delete", "in", "instanceof", "return", "throw", "yield"}
    )
    JS_CONT_START_PUNCT = frozenset(
        {".", "?", ":", "+", "-", "/", "%", "&", "|", "^", "=", "<", ">", "(", ","}
    )

    @staticmethod
    def _ast_touches_sys_path(node: ast.AST) -> bool:
        """Return True if AST node references sys.path."""
        for sub in ast.walk(node):
            if (
                isinstance(sub, ast.Attribute)
                and sub.attr == "path"
                and isinstance(sub.value, ast.Name)
                and sub.value.id == "sys"
            ):
                return True
        return False

    @classmethod
    def scan_python_import_header(
        cls, tree: ast.Module
    ) -> Tuple[List[ast.AST], List[ast.AST], List[ast.AST], bool]:
        """Partition leading Python imports and detect mid-header sys.path bootstraps."""
        body = list(tree.body)
        pos = 0
        if (
            body
            and isinstance(body[0], ast.Expr)
            and isinstance(getattr(body[0], "value", None), ast.Constant)
            and isinstance(body[0].value.value, str)
        ):
            pos = 1

        pre_imp: List[ast.AST] = []
        while pos < len(body) and isinstance(body[pos], (ast.Import, ast.ImportFrom)):
            pre_imp.append(body[pos])
            pos += 1
        if not pre_imp:
            return [], [], [], False

        boot: List[ast.AST] = []
        while (
            pos < len(body)
            and len(boot) < 8
            and not isinstance(
                body[pos],
                (ast.Import, ast.ImportFrom, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef),
            )
        ):
            boot.append(body[pos])
            pos += 1

        post_imp: List[ast.AST] = []
        while pos < len(body) and isinstance(body[pos], (ast.Import, ast.ImportFrom)):
            post_imp.append(body[pos])
            pos += 1

        has_sys_path = any(cls._ast_touches_sys_path(s) for s in boot)
        mutates_sys_path = any(
            isinstance(sub, ast.Call)
            and isinstance(sub.func, ast.Attribute)
            and sub.func.attr in ("insert", "append", "extend")
            and cls._ast_touches_sys_path(sub.func.value)
            for s in boot
            for sub in ast.walk(s)
        )
        if has_sys_path and (post_imp or mutates_sys_path):
            return pre_imp, boot, post_imp, True
        return pre_imp, [], [], False

    @staticmethod
    def collect_import_bound_names(stmts: Sequence[ast.AST]) -> Set[str]:
        """Collect local bound identifier names introduced by Import and ImportFrom nodes."""
        bound: Set[str] = set()
        for st in stmts:
            if isinstance(st, ast.Import):
                for alias in st.names:
                    bound.add(alias.asname or alias.name.split(".", 1)[0])
            elif isinstance(st, ast.ImportFrom):
                for alias in st.names:
                    bound.add(alias.asname or alias.name)
        return bound

    @classmethod
    def validate_split_imports_replace(
        cls, orig_slice: str, new_body: str, filename: str
    ) -> Optional[str]:
        """Guard split-bootstrap __imports__ replacements so stdlib imports above sys.path survive."""
        try:
            orig_tree = ast.parse(orig_slice)
            new_tree = ast.parse(new_body)
        except SyntaxError as exc:
            return f"Invalid Python syntax in '__imports__' replacement for {filename}: {exc.msg}"
        orig_pre, _, _, _ = cls.scan_python_import_header(orig_tree)
        new_pre, _, _, new_is_split = cls.scan_python_import_header(new_tree)
        orig_names = cls.collect_import_bound_names(orig_pre)
        new_names = cls.collect_import_bound_names(new_pre)
        missing = sorted(orig_names - new_names)
        if not new_is_split or missing:
            detail = f" (missing above sys.path: {', '.join(missing)})" if missing else ""
            return (
                f"Refusing '@@ replace __imports__' in {filename}: module has a mid-header "
                f"sys.path bootstrap and stdlib imports above sys.path must not be wiped{detail}. "
                "Use '@@ insert_before __imports__' or '@@ insert_after __imports__', or "
                "preserve the complete stdlib + sys.path bootstrap + local import block."
            )
        return None

    @staticmethod
    def _slice_ast_stmts(src_lines: Sequence[str], stmts: Sequence[ast.AST]) -> str:
        """Slice verbatim source lines spanned by stmts."""
        if not stmts:
            return ""
        s_ln = int(stmts[0].lineno)
        e_ln = int(getattr(stmts[-1], "end_lineno", stmts[-1].lineno) or stmts[-1].lineno)
        return "\n".join(src_lines[s_ln - 1 : e_ln])

    @staticmethod
    def _is_stdlib_import_stmt(stmt: ast.AST) -> bool:
        """Return True when stmt imports only Python stdlib or __future__ modules."""
        stdlib = getattr(sys, "stdlib_module_names", frozenset())
        if isinstance(stmt, ast.Import):
            return bool(stmt.names) and all(a.name.split(".", 1)[0] in stdlib for a in stmt.names)
        if isinstance(stmt, ast.ImportFrom):
            if stmt.level and stmt.level > 0:
                return False
            root = (stmt.module or "").split(".", 1)[0]
            return root == "__future__" or root in stdlib
        return False

    @classmethod
    def canonicalize_split_imports_replace(
        cls, orig_slice: str, new_body: str, filename: str
    ) -> Tuple[Optional[str], Optional[str]]:
        """Auto-preserve leading stdlib and sys.path bootstrap lines on split __imports__."""
        try:
            orig_tree = ast.parse(orig_slice)
            new_tree = ast.parse(new_body)
        except SyntaxError as exc:
            return None, f"Invalid Python syntax in '__imports__' replacement for {filename}: {exc.msg}"
        orig_pre, orig_boot, orig_post, orig_is_split = cls.scan_python_import_header(orig_tree)
        if not orig_is_split:
            return new_body, None
        orig_lines, new_lines = orig_slice.split("\n"), new_body.split("\n")
        new_pre, _nb, _np, new_is_split = cls.scan_python_import_header(new_tree)
        orig_names = cls.collect_import_bound_names(orig_pre)
        if new_is_split:
            missing = orig_names - cls.collect_import_bound_names(new_pre)
            if not missing:
                return new_body, None
            preserved = [
                cls._slice_ast_stmts(orig_lines, [st])
                for st in orig_pre
                if cls.collect_import_bound_names([st]) & missing
            ]
            return "\n".join(preserved) + "\n" + new_body.lstrip("\n"), None

        orig_pre_dumps = {ast.dump(st, include_attributes=False) for st in orig_pre}
        future_lines: List[str] = []
        extra_pre: List[str] = []
        post_lines: List[str] = []
        for st in new_tree.body:
            if ast.dump(st, include_attributes=False) in orig_pre_dumps:
                continue
            st_txt = cls._slice_ast_stmts(new_lines, [st])
            if isinstance(st, ast.ImportFrom) and st.module == "__future__":
                future_lines.append(st_txt)
            elif cls._is_stdlib_import_stmt(st):
                extra_pre.append(st_txt)
            else:
                post_lines.append(st_txt)

        pre_block = cls._slice_ast_stmts(orig_lines, orig_pre)
        if future_lines:
            pre_block = "\n".join(future_lines) + "\n" + pre_block
        if extra_pre:
            pre_block = pre_block + "\n" + "\n".join(extra_pre)
        boot_block = cls._slice_ast_stmts(orig_lines, orig_boot)
        post_block = "\n".join(post_lines) if post_lines else cls._slice_ast_stmts(orig_lines, orig_post)
        return "\n\n".join(p for p in (pre_block, boot_block, post_block) if p.strip()), None

    @classmethod
    def index_python_class_attributes(
        cls, cls_node: ast.ClassDef, cls_body_col: int, span_bounds_fn: Any, span_cls: Any
    ) -> List[Any]:
        """Index class-body Assign, PEP 526 AnnAssign, and store attribute spans."""
        out: List[Any] = []
        for member in cls_node.body:
            if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            if (
                isinstance(member, ast.Assign)
                and len(member.targets) == 1
                and isinstance(member.targets[0], ast.Name)
            ):
                attr_id = member.targets[0].id
                ms_ln, me_ln, ms_ch, me_ch = span_bounds_fn(member)
                out.append(
                    span_cls(
                        f"{cls_node.name}.{attr_id}", attr_id, "attribute",
                        ms_ln, me_ln, ms_ch, me_ch, member.col_offset, member.col_offset + 4, cls_node.name,
                    )
                )
            elif isinstance(member, ast.AnnAssign):
                if isinstance(member.target, ast.Name):
                    attr_id = member.target.id
                    ms_ln, me_ln, ms_ch, me_ch = span_bounds_fn(member)
                    out.append(
                        span_cls(
                            f"{cls_node.name}.{attr_id}", attr_id, "attribute",
                            ms_ln, me_ln, ms_ch, me_ch, member.col_offset, member.col_offset + 4, cls_node.name,
                        )
                    )
            else:
                for sub in ast.walk(member):
                    if isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Store):
                        ms_ln, me_ln, ms_ch, me_ch = span_bounds_fn(member)
                        out.append(
                            span_cls(
                                f"{cls_node.name}.{sub.id}", sub.id, "attribute",
                                ms_ln, me_ln, ms_ch, me_ch, cls_body_col, cls_body_col + 4, cls_node.name,
                            )
                        )
        return out

    @staticmethod
    def index_python_top_class_assign(
        stmt: ast.AST, declared_classes: Set[str], span_bounds_fn: Any, span_cls: Any
    ) -> Optional[Any]:
        """Index top-level ClassName.ATTR Assign or PEP 526 AnnAssign spans."""
        target: Optional[ast.AST] = None
        if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1:
            target = stmt.targets[0]
        elif isinstance(stmt, ast.AnnAssign):
            target = stmt.target
        if (
            isinstance(target, ast.Attribute)
            and isinstance(target.value, ast.Name)
            and target.value.id in declared_classes
        ):
            c_id, a_id = target.value.id, target.attr
            s_ln, e_ln, s_ch, e_ch = span_bounds_fn(stmt)
            return span_cls(
                f"{c_id}.{a_id}", a_id, "attribute",
                s_ln, e_ln, s_ch, e_ch, stmt.col_offset, stmt.col_offset + 4, None,
            )
        return None

    @classmethod
    def scan_js_expr_end(
        cls, tokens: Sequence[Any], start_idx: int, limit_idx: int, target_depth: int
    ) -> int:
        """Scan an ES6 initializer expression to its closing semicolon or ASI boundary."""
        fe = start_idx
        while fe < limit_idx:
            ft = tokens[fe]
            if ft.depth == target_depth and ft.paren_depth == 0 and ft.bracket_depth == 0:
                if ft.kind == "punct" and ft.value == ";":
                    return fe + 1
                if fe > start_idx:
                    pv = tokens[fe - 1]
                    if pv.depth == target_depth and pv.paren_depth == 0 and pv.bracket_depth == 0 and ft.line > pv.line:
                        prev_cont = (pv.kind == "punct" and pv.value in cls.JS_CONT_END_PUNCT) or (
                            pv.kind == "ident" and pv.value in cls.JS_CONT_END_IDENT
                        )
                        next_cont = ft.jsdoc_start_line is None and (
                            (ft.kind == "punct" and ft.value in cls.JS_CONT_START_PUNCT)
                            or (ft.kind == "ident" and ft.value in ("in", "instanceof"))
                        )
                        if not prev_cont and not next_cont:
                            return fe
            fe += 1
        return fe

    @staticmethod
    def hunk_join_sep(target_span: Any, sibling_body: Optional[str] = None) -> str:
        """Select single-newline adjacency for imports and constants vs blank-line method spacing."""
        if target_span.symbol == "__imports__":
            return "\n"
        if target_span.kind in ("attribute", "field"):
            first_ln = next((ln.strip() for ln in (sibling_body or "").split("\n") if ln.strip()), "")
            if not first_ln.startswith(("def ", "async def ", "@", "/**", "function ", "async function ")):
                return "\n"
        return "\n\n"

    @staticmethod
    def compute_delete_char_range(norm_src: str, span: Any) -> Tuple[int, int]:
        """Compute deletion range preserving blank separators around members."""
        n = len(norm_src)
        s = span.start_char
        e = span.end_char
        if e < n and norm_src[e] == "\n":
            e += 1
        if s == 0:
            while e < n and norm_src[e] == "\n":
                e += 1
            return s, e
        has_blank_above = s >= 2 and norm_src[s - 1] == "\n" and norm_src[s - 2] == "\n"
        prev_ln = norm_src[: s - 1].rsplit("\n", 1)[-1].strip() if s >= 1 else ""
        opens_block_above = prev_ln.endswith((":", "{"))
        at_tail_cap = e >= n or norm_src[e:].lstrip(" ").startswith("}")
        if span.kind in ("attribute", "field"):
            if e < n and norm_src[e] == "\n":
                tail_s = norm_src[e + 1 :].lstrip(" ")
                if has_blank_above or opens_block_above or not tail_s or tail_s.startswith("}"):
                    e += 1
                if e >= n:
                    while s >= 2 and norm_src[s - 1] == "\n" and norm_src[s - 2] == "\n":
                        s -= 1
            elif has_blank_above and at_tail_cap:
                while s >= 2 and norm_src[s - 1] == "\n" and norm_src[s - 2] == "\n":
                    s -= 1
            return s, e

        if e < n and norm_src[e] == "\n":
            e += 1
            if e >= n:
                while s >= 2 and norm_src[s - 1] == "\n" and norm_src[s - 2] == "\n":
                    s -= 1
        elif has_blank_above:
            if at_tail_cap:
                while s >= 2 and norm_src[s - 1] == "\n" and norm_src[s - 2] == "\n":
                    s -= 1
            else:
                s -= 1
        return s, e

    @classmethod
    def dedupe_same_symbol_hunks(
        cls,
        sym_hunks: Sequence[Any],
        target_span: Any,
        ext: str,
        filename: str,
        align_fn: Any = None,
        sig_fn: Any = None,
    ) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        """Deduplicate identical same-symbol hunks and reject conflicts."""
        seen_ops: Dict[str, Any] = {}
        seen_sigs: Dict[str, str] = {}
        seen_aligned: Dict[str, str] = {}
        for hk in sym_hunks:
            aligned = (
                ""
                if hk.op == "delete"
                else (align_fn(hk.body, target_span, ext) if callable(align_fn) else hk.body.strip())
            )
            sig = (
                ""
                if hk.op == "delete"
                else ((sig_fn(aligned, ext) if callable(sig_fn) else aligned.strip()) or aligned.strip())
            )
            if hk.op not in seen_ops:
                seen_ops[hk.op] = hk
                seen_sigs[hk.op] = sig
                seen_aligned[hk.op] = aligned.strip()
                continue
            if hk.op == "delete":
                continue
            prev_hk = seen_ops[hk.op]
            is_sec = getattr(target_span, "kind", "") == "section"
            same = (aligned.strip() == seen_aligned[hk.op]) if is_sec else (sig == seen_sigs[hk.op])
            if not same:
                return (
                    None,
                    f"Overlapping or conflicting patch hunks between '{prev_hk.symbol}' ({prev_hk.op}) "
                    f"and '{hk.symbol}' ({hk.op}) in {filename}.",
                )

        if "delete" in seen_ops:
            if target_span.symbol == "__imports__" and getattr(target_span, "split_bootstrap", False):
                return (
                    None,
                    f"Refusing '@@ delete __imports__' in {filename}: module contains a mid-header sys.path bootstrap.",
                )
            if len(seen_ops) > 1:
                other_op = next(op for op in seen_ops if op != "delete")
                return (
                    None,
                    f"Overlapping or conflicting patch hunks between '{seen_ops['delete'].symbol}' (delete) "
                    f"and '{seen_ops[other_op].symbol}' ({other_op}) in {filename}.",
                )
        return seen_ops, None

    @classmethod
    def coalesce_adjacent_delete_ops(
        cls,
        norm_src: str,
        resolved_ops: Sequence[Tuple[int, int, str, Any, Any]],
    ) -> List[Tuple[int, int, str, Any, Any]]:
        """Coalesce adjacent or touching delete ops sharing blank separators."""
        del_items = [(i, op) for i, op in enumerate(resolved_ops) if op[3].op == "delete"]
        if len(del_items) <= 1:
            return list(resolved_ops)
        for i in range(len(del_items)):
            sp1 = del_items[i][1][4]
            for j in range(i + 1, len(del_items)):
                sp2 = del_items[j][1][4]
                if sp1.symbol != sp2.symbol and (
                    (sp1.start_char <= sp2.start_char and sp2.end_char <= sp1.end_char)
                    or (sp2.start_char <= sp1.start_char and sp1.end_char <= sp2.end_char)
                ):
                    return list(resolved_ops)

        other_items = [(i, op) for i, op in enumerate(resolved_ops) if op[3].op != "delete"]
        ordered = sorted(del_items, key=lambda it: (it[1][4].start_char, it[1][4].end_char, it[0]))
        runs: List[List[Tuple[int, Tuple[int, int, str, Any, Any]]]] = [[ordered[0]]]
        for nxt in ordered[1:]:
            psp = runs[-1][-1][1][4]
            nsp = nxt[1][4]
            has_other = any(
                psp.end_char <= o_op[0] <= nsp.start_char and psp.end_char <= o_op[1] <= nsp.start_char
                for _, o_op in other_items
            )
            if psp.end_char <= nsp.start_char and not norm_src[psp.end_char : nsp.start_char].strip() and not has_other:
                runs[-1].append(nxt)
            else:
                runs.append([nxt])

        merged_dels: List[Tuple[int, Tuple[int, int, str, Any, Any]]] = []
        for run in runs:
            if len(run) == 1:
                merged_dels.append(run[0])
                continue
            first_idx, (_s0, _e0, _t0, first_hk, first_sp) = run[0]
            last_sp = run[-1][1][4]
            eff_kind = (
                last_sp.kind
                if first_sp.kind in ("attribute", "field") and last_sp.kind not in ("attribute", "field")
                else first_sp.kind
            )
            merged_sp = dataclasses.replace(
                first_sp, kind=eff_kind, end_line=last_sp.end_line, end_char=last_sp.end_char
            )
            ms, me = cls.compute_delete_char_range(norm_src, merged_sp)
            merged_dels.append((first_idx, (ms, me, "", first_hk, merged_sp)))

        for idx in range(len(merged_dels) - 1):
            i1, (s1, e1, t1, h1, sp1) = merged_dels[idx]
            _i2, (s2, e2, _t2, _h2, _sp2) = merged_dels[idx + 1]
            if s1 <= s2 < e1 <= e2 and not norm_src[s2:e1].strip():
                merged_dels[idx] = (i1, (s1, s2, t1, h1, sp1))

        return [op for _i, op in sorted(other_items + merged_dels, key=lambda it: it[0])]

    @classmethod
    def _split_code_statements(
        cls, core_text: str, ext: str, index_fn: Any = None
    ) -> List[Tuple[int, int, str]]:
        """Split a hunk body into (start_line, end_line, text) declaration units."""
        import textwrap

        lines = core_text.split("\n")
        dedented = textwrap.dedent(core_text)
        if not dedented.strip():
            return []
        units: List[Tuple[int, int, str]] = []
        if ext == ".py":
            try:
                tree = ast.parse(dedented)
            except SyntaxError:
                return [(1, len(lines), core_text)]
            for st in tree.body:
                decos = getattr(st, "decorator_list", None) or ()
                s_ln = min([st.lineno] + [d.lineno for d in decos])
                e_ln = int(getattr(st, "end_lineno", st.lineno) or st.lineno)
                units.append((s_ln, e_ln, "\n".join(lines[s_ln - 1 : e_ln])))
            return units or [(1, len(lines), core_text)]
        if callable(index_fn):
            spans, err = index_fn(dedented, ext, True)
            top = [
                sp
                for sp in (spans or ())
                if err is None and sp.parent_class is None and sp.symbol != "__imports__"
            ]
            if top:
                for sp in sorted(top, key=lambda s: (s.start_line, s.end_line)):
                    units.append(
                        (sp.start_line, sp.end_line, "\n".join(lines[sp.start_line - 1 : sp.end_line]))
                    )
                return units
            w_spans, w_err = index_fn("class _C {\n" + dedented + "\n}", ext, False)
            members = [sp for sp in (w_spans or ()) if w_err is None and sp.parent_class == "_C"]
            if members:
                for sp in sorted(members, key=lambda s: (s.start_line, s.end_line)):
                    s_ln, e_ln = max(1, sp.start_line - 1), min(len(lines), sp.end_line - 1)
                    units.append((s_ln, e_ln, "\n".join(lines[s_ln - 1 : e_ln])))
                return units
        return [(1, len(lines), core_text)]

    @classmethod
    def _trim_duplicate_boundary(
        cls, core1: str, core2: str, ext: str, sig_fn: Any = None, index_fn: Any = None
    ) -> str:
        """Drop leading declarations in core2 that duplicate trailing core1 units."""
        sig_of = (lambda txt: sig_fn(txt, ext)) if callable(sig_fn) else (lambda txt: txt.strip())
        if sig_of(core1) == sig_of(core2):
            return ""
        u1 = cls._split_code_statements(core1, ext, index_fn=index_fn)
        u2 = cls._split_code_statements(core2, ext, index_fn=index_fn)
        s1 = [sig_of(u[2]) for u in u1]
        s2 = [sig_of(u[2]) for u in u2]
        for k in range(min(len(s1), len(s2)), 0, -1):
            if s1[-k:] == s2[:k] and all(s1[-k:]):
                if k == len(u2):
                    return ""
                lines2 = core2.split("\n")
                return "\n".join(lines2[u2[k][0] - 1 :]).strip("\n")
        return core2

    @classmethod
    def coalesce_adjacent_write_ops(
        cls,
        norm_src: str,
        resolved_ops: Sequence[Tuple[int, int, str, Any, Any]],
        ext: str,
        sig_fn: Any = None,
        index_fn: Any = None,
    ) -> List[Tuple[int, int, str, Any, Any]]:
        """Coalesce adjacent or touching same-parent replace and insert hunks."""
        if len(resolved_ops) < 2:
            return list(resolved_ops)
        ordered = sorted(
            enumerate(resolved_ops), key=lambda it: (it[1][0], it[1][1], it[1][4].start_char, it[0])
        )
        out: List[Tuple[int, int, str, Any, Any]] = []
        for _idx, nxt in ordered:
            if not out:
                out.append(nxt)
                continue
            s1, e1, t1, h1, sp1 = out[-1]
            s2, e2, t2, h2, sp2 = nxt
            same_scope = sp1.parent_class == sp2.parent_class and "__imports__" not in (
                sp1.symbol,
                sp2.symbol,
            )
            can_join = (
                same_scope
                and h1.op != "delete"
                and h2.op != "delete"
                and (
                    (e1 <= s2 and not norm_src[e1:s2].strip())
                    or (
                        sp1.symbol != sp2.symbol
                        and s1 <= s2 <= e1 <= e2
                        and h1.op != "replace"
                        and h2.op != "replace"
                    )
                )
            )
            if not can_join:
                out.append(nxt)
                continue
            lead_nl = t1[: len(t1) - len(t1.lstrip("\n"))]
            tail_nl = t2[len(t2.rstrip("\n")) :]
            core1, core2 = t1.strip("\n"), t2.strip("\n")
            rem2 = cls._trim_duplicate_boundary(
                core1, core2, ext, sig_fn=sig_fn, index_fn=index_fn
            )
            if not rem2:
                merged_core = core1
            else:
                keep_gap = (
                    e1 < s2
                    and "\n" in norm_src[e1:s2]
                    and not lead_nl
                    and not tail_nl
                    and s1 < e1
                    and s2 < e2
                )
                use_sp2 = sp1.kind in ("attribute", "field") and sp2.kind not in (
                    "attribute",
                    "field",
                )
                mid_sep = (
                    norm_src[e1:s2]
                    if keep_gap
                    else cls.hunk_join_sep(sp2 if use_sp2 else sp1, rem2 if use_sp2 else core1)
                )
                merged_core = f"{core1}{mid_sep}{rem2}"
            eff_kind = (
                sp2.kind
                if sp1.kind in ("attribute", "field") and sp2.kind not in ("attribute", "field")
                else sp1.kind
            )
            merged_sp = dataclasses.replace(
                sp1, kind=eff_kind, start_char=s1, end_char=e2
            )
            merged_hk = dataclasses.replace(h1, op="replace", body=merged_core)
            out[-1] = (s1, e2, f"{lead_nl}{merged_core}{tail_nl}", merged_hk, merged_sp)
        return out
