"""Lossless WORKSPACE_INTERFACE.md compactor with Legend and relative headers."""

import ast
import datetime
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from mxy.tasks.InterfaceParseCache import InterfaceParseCache


class WorkspaceInterfaceCompactor:
    """Renders compact zero-elision WORKSPACE_INTERFACE.md across projects."""

    HASH_TOKEN_RE = re.compile(r"\b(?:sha256|md5):[0-9a-f]{8,64}\b", re.IGNORECASE)
    CLI_VER_PREFIX_RE = re.compile(
        r"^(?:[A-Za-z0-9_.-]+\s*)?\((v\d+(?:\.\d+)*)\)\s*[-:]\s*(.+)$"
    )
    CLI_BARE_VER_RE = re.compile(r"^(v\d+(?:\.\d+)*)\s*[-:]\s*(.+)$")
    INLINE_VER_RE = re.compile(r"\((v\d+(?:\.\d+)*)\)")
    JS_CLASS_RE = re.compile(r"^(?:export\s+)?class\s+([A-Za-z0-9_$]+)", re.MULTILINE)
    JS_FN_RE = re.compile(
        r"^(?:export\s+)?(?:async\s+)?function\s+([A-Za-z0-9_$]+)\s*\(([^)]*)\)",
        re.MULTILINE,
    )
    JS_EXPORTED_FN_RE = re.compile(
        r"^export\s+(?:default\s+)?(?:async\s+)?function\s+([A-Za-z0-9_$]+)\s*\(([^)]*)\)",
        re.MULTILINE,
    )
    JS_EXPORT_CONST_FN_RE = re.compile(
        r"^export\s+(?:const|let)\s+([A-Za-z0-9_$]+)\s*=\s*(?:async\s*)?"
        r"(?:function\b|\([^)]*\)\s*=>|[A-Za-z_$][A-Za-z0-9_$]*\s*=>)"
    )

    def __init__(self, projects_root: Path) -> None:
        """Bind resolved workspace projects_root directory."""
        self.projects_root: Path = Path(projects_root).expanduser().resolve()

    @classmethod
    def sanitize_text(cls, raw: str) -> str:
        """Strip backticks, hash tokens, leading dashes, and trailing period."""
        cleaned = cls.HASH_TOKEN_RE.sub("", str(raw or "").replace("`", ""))
        compact = " ".join(cleaned.split()).strip()
        if compact.startswith("- "):
            compact = compact[2:].strip()
        if compact.endswith(".") and not compact.endswith(".."):
            compact = compact[:-1].rstrip()
        return compact

    @classmethod
    def build_legend_lines(cls, stamp: str = "") -> List[str]:
        """Build the 4-line top Legend block for WORKSPACE_INTERFACE.md."""
        _ = stamp
        p_tag = "<" + "proj>"
        s_tag = "<" + "script>"
        c_tag = "<" + "Class.ext>"
        return [
            f"Legend (full types in {p_tag}/docs/INTERFACE.md or [READ] {p_tag}/path#Symbol):",
            f"- CLI headers: ### {p_tag}/bin/{s_tag} (NL[, ver]) - summary, followed by public function contracts.",
            f"- Single-class headers: ### {c_tag} (NL[, !test]) - summary relative to section base ({p_tag}/lib/{{python,javascript}}/wmc/{p_tag}/).",
            f"- Contracts & Synced Copies: - fn(a,b=None): summary; Read-Only Synced Copies map {p_tag}/lib/javascript/mxy/core/* -> core/.",
        ]

    @classmethod
    def tighten_signature_defaults(cls, sig: str) -> str:
        """Format params tightly as f(a,b=None) without spaces around '=' or ','."""
        out: List[str] = []
        in_quote: Optional[str] = None
        paren_depth = 0
        i, n = 0, len(sig)
        while i < n:
            ch = sig[i]
            if in_quote is not None:
                out.append(ch)
                if ch == "\\" and i + 1 < n:
                    out.append(sig[i + 1])
                    i += 2
                    continue
                if ch == in_quote:
                    in_quote = None
                i += 1
                continue
            if ch in ("'", '"'):
                in_quote = ch
                out.append(ch)
                i += 1
                continue
            if ch == "(":
                paren_depth += 1
                out.append(ch)
                i += 1
                continue
            if ch == ")":
                paren_depth = max(0, paren_depth - 1)
                out.append(ch)
                i += 1
                continue
            if ch == "," and paren_depth > 0:
                while out and out[-1] in (" ", "\t"):
                    out.pop()
                out.append(",")
                i += 1
                while i < n and sig[i] in (" ", "\t"):
                    i += 1
                continue
            if ch == "=":
                prev_non_ws = ""
                for k in range(len(out) - 1, -1, -1):
                    if out[k] not in (" ", "\t"):
                        prev_non_ws = out[k]
                        break
                next_ch = sig[i + 1] if i + 1 < n else ""
                is_op = prev_non_ws in ("!", "=", "<", ">") or next_ch in ("=", ">")
                if not is_op:
                    while out and out[-1] in (" ", "\t"):
                        out.pop()
                    out.append("=")
                    i += 1
                    while i < n and sig[i] in (" ", "\t"):
                        i += 1
                    continue
            out.append(ch)
            i += 1

        joined = "".join(out)
        joined = re.sub(r"\{\s+", "{", joined)
        joined = re.sub(r",\}", "}", joined)
        joined = re.sub(r"\s+\}", "}", joined)
        joined = re.sub(r",\)", ")", joined)
        return joined

    @classmethod
    def extract_cli_version_and_summary(
        cls, filename: str, raw_summary: str
    ) -> Tuple[str, str]:
        """Extract optional version tag and clean summary for a CLI header."""
        clean = cls.sanitize_text(raw_summary)
        if not clean:
            return "", ""
        m_pre = cls.CLI_VER_PREFIX_RE.match(clean)
        if m_pre:
            return m_pre.group(1), cls.sanitize_text(m_pre.group(2))
        m_bare = cls.CLI_BARE_VER_RE.match(clean)
        if m_bare:
            return m_bare.group(1), cls.sanitize_text(m_bare.group(2))
        for prefix in (f"{filename} - ", f"{filename}: ", f"{Path(filename).stem} - "):
            if clean.startswith(prefix):
                clean = cls.sanitize_text(clean[len(prefix) :])
                break
        m_in = cls.INLINE_VER_RE.search(clean)
        if m_in:
            ver = m_in.group(1)
            stripped = cls.sanitize_text(clean[: m_in.start()] + clean[m_in.end() :])
            return ver, stripped
        return "", clean

    @staticmethod
    def format_relative_lib_header_path(
        rel_path: str, proj_name: str, is_py: bool
    ) -> str:
        """Format a library or extension path relative to its section base."""
        base = (
            f"{proj_name}/lib/python/mxy/{proj_name}/"
            if is_py
            else f"{proj_name}/lib/javascript/mxy/{proj_name}/"
        )
        if rel_path.startswith(base):
            return rel_path[len(base) :]
        alt = f"{proj_name}/lib/python/" if is_py else f"{proj_name}/lib/javascript/"
        if rel_path.startswith(alt):
            return rel_path[len(alt) :]
        if rel_path.startswith(f"{proj_name}/"):
            return rel_path[len(proj_name) + 1 :]
        return rel_path

    @staticmethod
    def render_synced_copies_block(
        proj_name: str, synced_pairs: Sequence[Tuple[str, str]]
    ) -> List[str]:
        """Collapse Read-Only Synced Copies into 1 mapping rule line + module list."""
        if not synced_pairs:
            return []
        prefix = f"{proj_name}/lib/javascript/mxy/core/"
        short_mods: List[str] = []
        for local_rel, _canon_rel in synced_pairs:
            mod = local_rel[len(prefix) :] if local_rel.startswith(prefix) else local_rel
            if mod not in short_mods:
                short_mods.append(mod)
        return [
            f"### Read-Only Synced Copies ({len(short_mods)}) - {proj_name}/lib/javascript/mxy/core/* -> core/ (core/bin/sync_vendor.py)",
            f"- Modules: {', '.join(short_mods)}",
        ]

    def _fast_rel(self, file_path: Path, base_dir: Path) -> str:
        """Compute POSIX relative path without redundant realpath syscalls."""
        try:
            return file_path.relative_to(base_dir).as_posix()
        except ValueError:
            return file_path.resolve().relative_to(base_dir.resolve()).as_posix()

    def _has_missing_test(self, lib_file: Path, proj_root: Path) -> bool:
        """Return True when an owned lib/ module lacks its 1:1 Test* mirror."""
        rel_inside = self._fast_rel(lib_file, proj_root)
        if not rel_inside.startswith("lib/") or lib_file.name == "__init__.py":
            return False
        parts = Path(rel_inside).parts
        test_rel = "tests/" + rel_inside[4 : -len(lib_file.name)] + f"Test{lib_file.name}"
        if (proj_root / test_rel).exists():
            return False
        if len(parts) >= 5 and parts[2] == "mxy" and parts[3] != proj_root.name:
            if (self.projects_root / parts[3] / test_rel).exists():
                return False
        return True

    @classmethod
    def _first_ast_doc(cls, node: ast.AST) -> str:
        """Extract first sanitized docstring line from a Python AST node."""
        for ln in (ast.get_docstring(node) or "").splitlines():
            s = cls.sanitize_text(ln)
            if s:
                return s
        return ""

    @staticmethod
    def _is_py_property(fn: ast.AST) -> bool:
        """Return True when fn carries @property or a setter/deleter decorator."""
        for dec in getattr(fn, "decorator_list", ()):
            if (isinstance(dec, ast.Name) and dec.id == "property") or (
                isinstance(dec, ast.Attribute) and dec.attr in ("setter", "deleter")
            ):
                return True
        return False

    @classmethod
    def _format_py_sig(cls, fn: ast.AST) -> str:
        """Format a compact Python callable signature with tight f(a,b=None)."""
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            return ""
        args_obj = fn.args
        pos_args = list(args_obj.posonlyargs) + list(args_obj.args)
        defs = [None] * (len(pos_args) - len(args_obj.defaults)) + list(args_obj.defaults)
        parts = [
            f"{a.arg}={ast.unparse(d)}" if d is not None else a.arg
            for i, (a, d) in enumerate(zip(pos_args, defs))
            if not (i == 0 and a.arg in ("self", "cls"))
        ]
        if args_obj.vararg:
            parts.append(f"*{args_obj.vararg.arg}")
        elif args_obj.kwonlyargs:
            parts.append("*")
        parts.extend(
            f"{ka.arg}={ast.unparse(kd)}" if kd is not None else ka.arg
            for ka, kd in zip(args_obj.kwonlyargs, args_obj.kw_defaults)
        )
        if args_obj.kwarg:
            parts.append(f"**{args_obj.kwarg.arg}")
        pref = "async " if isinstance(fn, ast.AsyncFunctionDef) else ""
        return cls.tighten_signature_defaults(
            f"{pref}{fn.name}({','.join(parts)})".replace("`", "")
        )

    @staticmethod
    def _fmt_bullet(indent: str, sig: str, doc: str) -> str:
        """Format a compact callable bullet line preserving full summary."""
        return f"{indent}{sig}: {doc}" if doc else f"{indent}{sig}"

    def summarize_py_compact(
        self, py_path: Path, is_lib: bool, proj_root: Path
    ) -> List[str]:
        """Render cached compact Markdown contract lines for one Python file."""
        st = py_path.stat()
        miss = ", !test" if (is_lib and self._has_missing_test(py_path, proj_root)) else ""
        tier_key = ("ws_py_compact_v2", is_lib, miss)
        cached = InterfaceParseCache.get_file_summary(py_path, st.st_mtime_ns, st.st_size, tier_key)
        if cached is not None:
            return cached

        rel = self._fast_rel(py_path, self.projects_root).replace("`", "")
        _raw, n_lines, _b, tree, syn_err = InterfaceParseCache.get_py_ast(
            py_path, st.st_mtime_ns, st.st_size, rel
        )
        hdr_path = (
            self.format_relative_lib_header_path(rel, proj_root.name, is_py=True)
            if is_lib
            else rel
        )
        if syn_err is not None or tree is None:
            lineno, msg = syn_err or (None, "invalid syntax")
            err_lines = [
                f"### {hdr_path} ({n_lines}L{miss})",
                f"- SYNTAX ERROR: line {lineno}: {self.sanitize_text(msg)}",
            ]
            return InterfaceParseCache.put_file_summary(
                py_path, st.st_mtime_ns, st.st_size, tier_key, err_lines
            )

        mod_doc = self._first_ast_doc(tree)
        classes = [n for n in tree.body if isinstance(n, ast.ClassDef) and not n.name.startswith("_")]
        top_funcs = [
            n for n in tree.body
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and not n.name.startswith("_")
        ]

        if not is_lib and not classes:
            ver, clean_sum = self.extract_cli_version_and_summary(py_path.name, mod_doc)
            ver_tag = f", {ver}" if ver else ""
            sum_tag = f" - {clean_sum}" if clean_sum else ""
            out = [f"### {rel} ({n_lines}L{ver_tag}){sum_tag}"]
            for fn in top_funcs:
                out.append(self._fmt_bullet("- ", self._format_py_sig(fn), self._first_ast_doc(fn)))
            return InterfaceParseCache.put_file_summary(
                py_path, st.st_mtime_ns, st.st_size, tier_key, out
            )

        if len(classes) == 1:
            cls_node = classes[0]
            cdoc = self._first_ast_doc(cls_node) or mod_doc
            cls_label = "" if cls_node.name == py_path.stem else f"Class {cls_node.name}: "
            sum_part = f" - {cls_label}{cdoc}" if (cls_label or cdoc) else ""
            out = [f"### {hdr_path} ({n_lines}L{miss}){sum_part}"]
            methods = [
                it for it in cls_node.body
                if isinstance(it, (ast.FunctionDef, ast.AsyncFunctionDef))
                and (not it.name.startswith("_") or it.name == "__init__")
            ]
            props = [it.name for it in methods if self._is_py_property(it)]
            if props:
                out.append(f"- props: {', '.join(props)}")
            for it in methods:
                if not self._is_py_property(it):
                    out.append(self._fmt_bullet("- ", self._format_py_sig(it), self._first_ast_doc(it)))
            return InterfaceParseCache.put_file_summary(
                py_path, st.st_mtime_ns, st.st_size, tier_key, out
            )

        sum_part = f" - {mod_doc}" if mod_doc else ""
        out = [f"### {hdr_path} ({n_lines}L{miss}){sum_part}"]
        for cls_node in classes:
            cdoc = self._first_ast_doc(cls_node)
            out.append(f"- Class {cls_node.name}{f': {cdoc}' if cdoc else ''}")
            methods = [
                it for it in cls_node.body
                if isinstance(it, (ast.FunctionDef, ast.AsyncFunctionDef))
                and (not it.name.startswith("_") or it.name == "__init__")
            ]
            props = [it.name for it in methods if self._is_py_property(it)]
            if props:
                out.append(f"  - props: {', '.join(props)}")
            for it in methods:
                if not self._is_py_property(it):
                    out.append(self._fmt_bullet("  - ", self._format_py_sig(it), self._first_ast_doc(it)))
        if not classes and top_funcs:
            for fn in top_funcs:
                out.append(self._fmt_bullet("- ", self._format_py_sig(fn), self._first_ast_doc(fn)))
        return InterfaceParseCache.put_file_summary(
            py_path, st.st_mtime_ns, st.st_size, tier_key, out
        )

    @classmethod
    def _parse_jsdoc_lines(cls, comment_lines: Sequence[str]) -> str:
        """Extract first non-tag JSDoc summary line from /** ... */ lines."""
        joined = "\n".join(comment_lines).strip()
        if not joined.startswith("/**") or not joined.endswith("*/"):
            return ""
        for raw_ln in joined[3:-2].splitlines():
            clean_ln = raw_ln.strip().lstrip("*").strip()
            if clean_ln and not clean_ln.startswith("@"):
                sanitized = cls.sanitize_text(clean_ln)
                if sanitized:
                    return sanitized
        return ""

    @classmethod
    def _resolve_js_doc_and_body(
        cls, norm_src: str, src_lines: List[str], span: Any, claimed: Set[int]
    ) -> Tuple[str, str]:
        """Resolve embedded or preceding 1-line JSDoc and clean declaration slice."""
        raw_slice = norm_src[span.start_char : span.end_char]
        stripped = raw_slice.lstrip()
        end_idx = stripped.find("*/") if stripped.startswith("/**") else -1
        if end_idx != -1:
            claimed.add(span.start_line)
            doc = cls._parse_jsdoc_lines(stripped[: end_idx + 2].splitlines())
            return doc, stripped[end_idx + 2 :].lstrip()
        idx = span.start_line - 2
        if 0 <= idx < len(src_lines) and src_lines[idx].strip().endswith("*/"):
            for s_idx in range(idx, -1, -1):
                s = src_lines[s_idx].strip()
                if s.startswith("/**"):
                    claimed.add(s_idx + 1)
                    return cls._parse_jsdoc_lines(src_lines[s_idx : idx + 1]), raw_slice
                if "/*" in s:
                    break
        return "", raw_slice

    @classmethod
    def _extract_module_jsdoc(cls, src_lines: List[str], claimed: Set[int]) -> str:
        """Extract top-of-file module JSDoc summary when unclaimed by a symbol."""
        for idx, raw_ln in enumerate(src_lines):
            s = raw_ln.strip()
            if not s or s.startswith("#!"):
                continue
            if not s.startswith("/**") or (idx + 1) in claimed:
                return ""
            for end_idx in range(idx, len(src_lines)):
                if src_lines[end_idx].strip().endswith("*/"):
                    return cls._parse_jsdoc_lines(src_lines[idx : end_idx + 1])
            return ""
        return ""

    @classmethod
    def _extract_js_sig(cls, clean_decl: str, fallback_name: str) -> str:
        """Extract normalized JS callable header with tight f(a,b=null) formatting."""
        depth_paren = 0
        in_str: Optional[str] = None
        escaped = False
        end_pos = len(clean_decl)
        for i, ch in enumerate(clean_decl):
            if in_str is not None:
                escaped = (ch == "\\") if not escaped else False
                if not escaped and ch == in_str:
                    in_str = None
                continue
            if ch in ("'", '"', "`"):
                in_str = ch
            elif ch == "(":
                depth_paren += 1
            elif ch == ")":
                depth_paren = max(0, depth_paren - 1)
            elif ch == "{" and depth_paren == 0:
                end_pos = i
                break
        hdr = " ".join(clean_decl[:end_pos].replace("`", "").split()).strip()
        for pref in ("export default ", "export "):
            if hdr.startswith(pref):
                hdr = hdr[len(pref) :].strip()
        if hdr.startswith("function "):
            hdr = hdr[9:].strip()
        elif hdr.startswith("async function "):
            hdr = "async " + hdr[15:].strip()
        hdr = re.sub(r"\(\s+", "(", re.sub(r"\s+\)", ")", hdr))
        return cls.tighten_signature_defaults(hdr or fallback_name)

    @classmethod
    def _extract_js_const_sig(cls, clean_body: str, fallback_name: str) -> str:
        """Extract arrow or function signature from an exported JS const slice."""
        m_arrow = re.match(
            r"^export\s+(?:const|let)\s+([A-Za-z0-9_$]+)\s*=\s*(async\s+)?"
            r"(?:\(([^)]*)\)|([A-Za-z_$][A-Za-z0-9_$]*))\s*=>",
            " ".join(clean_body.replace("`", "").split()),
        )
        if m_arrow:
            pref = "async " if m_arrow.group(2) else ""
            params = m_arrow.group(3) if m_arrow.group(3) is not None else (m_arrow.group(4) or "")
            return cls.tighten_signature_defaults(f"{pref}{m_arrow.group(1)}({params.strip()})")
        return f"{fallback_name}()"

    def summarize_js_compact(
        self, js_path: Path, is_lib: bool, proj_root: Path, is_ext: bool = False, is_cli: bool = False
    ) -> List[str]:
        """Render cached compact Markdown contract lines for one JS module."""
        st = js_path.stat()
        miss = ", !test" if (is_lib and self._has_missing_test(js_path, proj_root)) else ""
        tier_key = ("ws_js_compact_v2", is_lib, is_ext, is_cli, miss)
        cached = InterfaceParseCache.get_file_summary(js_path, st.st_mtime_ns, st.st_size, tier_key)
        if cached is not None:
            return cached

        rel = self._fast_rel(js_path, self.projects_root).replace("`", "")
        norm, src_lines, n_lines, _b, spans, idx_err = InterfaceParseCache.get_js_spans(
            js_path, st.st_mtime_ns, st.st_size
        )
        hdr_path = (
            rel
            if is_cli
            else self.format_relative_lib_header_path(rel, proj_root.name, is_py=False)
        )
        if spans is None or idx_err is not None:
            classes = [m.group(1) for m in self.JS_CLASS_RE.finditer(norm)]
            fn_re = self.JS_EXPORTED_FN_RE if is_ext else self.JS_FN_RE
            funcs = [
                self.tighten_signature_defaults(f"{m.group(1)}({' '.join(m.group(2).split())})")
                for m in fn_re.finditer(norm)
            ]
            if is_ext and not classes and not funcs:
                return InterfaceParseCache.put_file_summary(js_path, st.st_mtime_ns, st.st_size, tier_key, [])
            fb = [f"### {hdr_path} ({n_lines}L{miss})", *[f"- Class {c}" for c in classes], *[f"- {fn}" for fn in funcs]]
            return InterfaceParseCache.put_file_summary(js_path, st.st_mtime_ns, st.st_size, tier_key, fb)

        claimed: Set[int] = set()
        class_spans = [s for s in spans if s.kind == "class" and not s.name.startswith("_")]
        m_by_cls: Dict[str, List[Tuple[str, str]]] = {c.name: [] for c in class_spans}
        c_docs = {c.name: self._resolve_js_doc_and_body(norm, src_lines, c, claimed)[0] for c in class_spans}
        for ms in spans:
            if ms.parent_class in m_by_cls and ms.kind == "method" and not ms.name.startswith("_"):
                m_doc, m_body = self._resolve_js_doc_and_body(norm, src_lines, ms, claimed)
                m_by_cls[ms.parent_class].append((self._extract_js_sig(m_body, ms.name), m_doc))

        top_funcs: List[Tuple[str, str]] = []
        for fs in spans:
            if fs.parent_class is not None or fs.name.startswith("_"):
                continue
            if fs.kind == "function":
                f_doc, f_body = self._resolve_js_doc_and_body(norm, src_lines, fs, claimed)
                if is_ext and not f_body.lstrip().startswith("export "):
                    continue
                top_funcs.append((self._extract_js_sig(f_body, fs.name), f_doc))
            elif fs.kind == "const":
                c_doc, c_body = self._resolve_js_doc_and_body(norm, src_lines, fs, claimed)
                if self.JS_EXPORT_CONST_FN_RE.match(c_body.lstrip()):
                    top_funcs.append((self._extract_js_const_sig(c_body, fs.name), c_doc))

        if is_ext and not class_spans and not top_funcs:
            return InterfaceParseCache.put_file_summary(js_path, st.st_mtime_ns, st.st_size, tier_key, [])
        mod_doc = self._extract_module_jsdoc(src_lines, claimed)

        if is_cli and not class_spans:
            ver, clean_sum = self.extract_cli_version_and_summary(js_path.name, mod_doc)
            ver_tag = f", {ver}" if ver else ""
            sum_tag = f" - {clean_sum}" if clean_sum else ""
            out = [f"### {rel} ({n_lines}L{ver_tag}){sum_tag}"]
            out.extend(self._fmt_bullet("- ", sig, d) for sig, d in top_funcs)
            return InterfaceParseCache.put_file_summary(js_path, st.st_mtime_ns, st.st_size, tier_key, out)

        if len(class_spans) == 1:
            cls_sp = class_spans[0]
            cdoc = c_docs.get(cls_sp.name) or mod_doc
            cls_label = "" if cls_sp.name == js_path.stem else f"Class {cls_sp.name}: "
            sum_part = f" - {cls_label}{cdoc}" if (cls_label or cdoc) else ""
            out = [f"### {hdr_path} ({n_lines}L{miss}){sum_part}"]
            out.extend(self._fmt_bullet("- ", sig, d) for sig, d in m_by_cls.get(cls_sp.name, ()))
            out.extend(self._fmt_bullet("- ", sig, d) for sig, d in top_funcs)
            return InterfaceParseCache.put_file_summary(js_path, st.st_mtime_ns, st.st_size, tier_key, out)

        sum_part = f" - {mod_doc}" if mod_doc else ""
        out = [f"### {hdr_path} ({n_lines}L{miss}){sum_part}"]
        for cls_sp in class_spans:
            cdoc = c_docs.get(cls_sp.name)
            out.append(f"- Class {cls_sp.name}{f': {cdoc}' if cdoc else ''}")
            out.extend(self._fmt_bullet("  - ", sig, d) for sig, d in m_by_cls.get(cls_sp.name, ()))
        indent = "  - " if class_spans else "- "
        out.extend(self._fmt_bullet(indent, sig, d) for sig, d in top_funcs)
        return InterfaceParseCache.put_file_summary(js_path, st.st_mtime_ns, st.st_size, tier_key, out)

    def render_project_section(self, project_name: str) -> List[str]:
        """Render compact zero-elision interface lines for one formal project."""
        proj_root = self.projects_root / project_name
        bin_dir, lib_dir, ext_dir = proj_root / "bin", proj_root / "lib", proj_root / "ext"
        bin_py = sorted(bin_dir.glob("*.py")) if bin_dir.is_dir() else []
        bin_js = sorted(bin_dir.glob("*.js")) if bin_dir.is_dir() else []
        lib_py = (
            sorted(p for p in lib_dir.rglob("*.py") if "__pycache__" not in p.parts and p.name != "__init__.py")
            if lib_dir.is_dir()
            else []
        )
        ext_js = sorted(ext_dir.glob("*.js")) if ext_dir.is_dir() else []
        lib_js = (
            sorted(p for p in lib_dir.rglob("*.js") if "node_modules" not in p.parts and not p.name.endswith("~"))
            if lib_dir.is_dir()
            else []
        )
        root_js = sorted(proj_root.glob("*.js")) if not (lib_js or ext_js) else []

        clean_proj = project_name.replace("`", "")
        out: List[str] = [f"# {clean_proj} Project Interface Index"]
        if bin_py or bin_js:
            out.append("## 1. CLI (bin/)")
            for p in bin_py:
                out.extend(self.summarize_py_compact(p, is_lib=False, proj_root=proj_root))
            for p in bin_js:
                out.extend(self.summarize_js_compact(p, is_lib=False, proj_root=proj_root, is_cli=True))

        synced_pairs: List[Tuple[str, str]] = []
        owned_py: List[Path] = []
        for p in lib_py:
            rel_in = self._fast_rel(p, proj_root)
            parts = Path(rel_in).parts
            if len(parts) >= 5 and parts[0] == "lib" and parts[2] == "mxy" and parts[3] != project_name:
                synced_pairs.append((self._fast_rel(p, self.projects_root), f"{parts[3]}/{rel_in}"))
            else:
                owned_py.append(p)
        if owned_py:
            out.append(f"## 2. Python ({clean_proj}/lib/python/mxy/{clean_proj}/)")
            for p in owned_py:
                out.extend(self.summarize_py_compact(p, is_lib=True, proj_root=proj_root))

        owned_js: List[Path] = []
        for p in lib_js:
            rel_in = self._fast_rel(p, proj_root)
            parts = Path(rel_in).parts
            if len(parts) >= 5 and parts[0] == "lib" and parts[2] == "mxy" and parts[3] != project_name:
                synced_pairs.append((self._fast_rel(p, self.projects_root), f"{parts[3]}/{rel_in}"))
            else:
                owned_js.append(p)
        if ext_js or owned_js or root_js or synced_pairs:
            out.append(f"## 3. JS ({clean_proj}/lib/javascript/mxy/{clean_proj}/)")
            out.extend(self.render_synced_copies_block(clean_proj, synced_pairs))
            for p in ext_js:
                out.extend(self.summarize_js_compact(p, is_lib=False, proj_root=proj_root, is_ext=True))
            for p in root_js:
                out.extend(self.summarize_js_compact(p, is_lib=False, proj_root=proj_root))
            for p in owned_js:
                out.extend(self.summarize_js_compact(p, is_lib=True, proj_root=proj_root))
        return out

    def render_workspace_interface(self, project_names: Sequence[str]) -> str:
        """Render the complete compacted WORKSPACE_INTERFACE.md router."""
        sections: List[str] = [
            "# METACLAW UNIFIED WORKSPACE INTERFACE INDEX (WORKSPACE_INTERFACE.md)",
            "",
            *self.build_legend_lines(),
            "",
        ]
        for proj in project_names:
            if (self.projects_root / proj).is_dir():
                body = "\n".join(self.render_project_section(proj)).strip()
                sections.extend(["---", body])
        return "\n".join(sections).replace("\x60", "").rstrip() + "\n"
