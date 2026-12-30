"""AST/ES6 project interface and persisted inventory generator (INTERFACE.md & INVENTORY.md)."""

"""AST/ES6 project interface and persisted inventory generator (INTERFACE.md & INVENTORY.md)."""

import ast
import datetime
import json
import re
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from .CliReferenceGenerator import CliReferenceGenerator
from .IncrementalIndexCache import IncrementalIndexCache
from .InterfaceParseCache import InterfaceParseCache
from .SymbolPatchApplier import SymbolPatchApplier
from .WorkspaceInterfaceCompactor import WorkspaceInterfaceCompactor


class InterfaceGenerator:
    """Extracts Python/JS contracts, generates persisted inventories, and stamps project_state.json."""

    MANIFEST_FILENAME = "project_state.json"
    WORKSPACE_INTERFACE_FILENAME = "WORKSPACE_INTERFACE.md"
    WORKSPACE_INVENTORY_FILENAME = "WORKSPACE_INVENTORY.md"
    WORKSPACE_CLI_FILENAME = "WORKSPACE_CLI.md"
    FORMAL_PROJECT_DIRS = ("bin", "data", "docs", "lib", "tests")
    ROOT_GOVERNANCE_FILES = (
        "AGENTS.md", "Makefile", ".Makefile.inherit", ".gitignore",
        "Dockerfile", "project_state.json", "WORKSPACE_INTERFACE.md",
        "WORKSPACE_CLI.md",
    )
    DEFAULT_PROJECTS = (
        "audio", "core", "chatx", "hays", "hcip", "mail", "tasks",
    )
    JS_CLASS_RE = re.compile(r"^(?:export\s+)?class\s+([A-Za-z0-9_$]+)", re.MULTILINE)
    JS_FN_RE = re.compile(r"^(?:export\s+)?(?:async\s+)?function\s+([A-Za-z0-9_$]+)\s*\(([^)]*)\)", re.MULTILINE)
    JS_EXPORTED_FN_RE = re.compile(
        r"^export\s+(?:default\s+)?(?:async\s+)?function\s+([A-Za-z0-9_$]+)\s*\(([^)]*)\)", re.MULTILINE
    )
    JS_EXPORT_CONST_FN_RE = re.compile(
        r"^export\s+(?:const|let)\s+([A-Za-z0-9_$]+)\s*=\s*(?:async\s*)?(?:function\b|\([^)]*\)\s*=>|[A-Za-z_$][A-Za-z0-9_$]*\s*=>)"
    )
    _HASH_TOKEN_RE = re.compile(r"\b(?:sha256|md5):[0-9a-f]{8,64}\b", re.IGNORECASE)

    def __init__(self, projects_root: Path) -> None:
        """Anchor generator at PROJECTS_ROOT."""
        self.projects_root: Path = Path(projects_root).expanduser().resolve()

    @staticmethod
    def _create_scanner() -> Any:
        """Instantiate WorkspaceTreeScanner lazily to avoid ProjectBundler circular imports."""
        from mxy.tasks.WorkspaceTreeScanner import WorkspaceTreeScanner

        return WorkspaceTreeScanner()

    @staticmethod
    def _format_monolith_suffix(
        rel: str, n_lines: int, projects_root: Path, slim: bool = False
    ) -> str:
        """Format frozen monolith ceiling suffix lazily without circular imports."""
        from .OoHeadroomTrailerFormatter import OoHeadroomTrailerFormatter

        return OoHeadroomTrailerFormatter.formatInterfaceMonolithSuffix(
            rel, n_lines, projects_root, slim=slim
        )

    @classmethod
    def _sanitize_index_text(cls, raw: str) -> str:
        """Strip inline backticks and hash tokens from prose/doc lines in generated Markdown indexes."""
        cleaned = cls._HASH_TOKEN_RE.sub("", str(raw or "").replace("`", ""))
        return " ".join(cleaned.split()).strip()

    @classmethod
    def _clip_doc_text(cls, text: str, max_chars: int) -> str:
        """Clip sanitized summary text cleanly on a word boundary within max_chars."""
        if max_chars <= 0:
            return ""
        clean = cls._sanitize_index_text(text)
        if len(clean) <= max_chars:
            return clean
        limit = max(8, max_chars - 3)
        cut = clean[: limit].rsplit(" ", 1)[0].rstrip(".,;:-") or clean[: limit]
        return f"{cut}..."

    @staticmethod
    def _write_if_changed(out_path: Path, content: str) -> Path:
        """Write UTF-8 content atomically only when absent or changed on disk."""
        out_path.parent.mkdir(parents=True, exist_ok=True)
        if out_path.is_file():
            try:
                if out_path.read_text(encoding="utf-8", errors="replace") == content:
                    return out_path
            except OSError:
                pass
        tmp_p = out_path.with_suffix(out_path.suffix + ".tmp")
        tmp_p.write_text(content, encoding="utf-8")
        tmp_p.replace(out_path)
        return out_path

    def discover_formal_projects(self) -> List[str]:
        """Discover immediate child projects containing {bin, data, docs, lib, tests}."""
        if not self.projects_root.is_dir():
            return list(self.DEFAULT_PROJECTS)
        found = [
            c.name for c in sorted(self.projects_root.iterdir(), key=lambda p: p.name)
            if c.is_dir() and not c.is_symlink() and not c.name.startswith((".", "_"))
            and all((c / req).is_dir() for req in self.FORMAL_PROJECT_DIRS)
        ]
        return found if found else list(self.DEFAULT_PROJECTS)

    def _resolve_synced_canonical_rel(self, lib_file: Path, proj_root: Path) -> Optional[str]:
        """Return upstream canonical relative path if lib_file is a synced wmc/<owner> copy."""
        rel_inside = lib_file.resolve().relative_to(proj_root.resolve()).as_posix()
        parts = Path(rel_inside).parts
        if len(parts) >= 5 and parts[0] == "lib" and parts[2] == "mxy" and parts[3] != proj_root.name:
            return f"{parts[3]}/{rel_inside}"
        return None

    def _resolve_test_parity_note(self, lib_file: Path, proj_root: Path) -> str:
        """Build detailed test parity suffix for per-project INTERFACE.md headers."""
        rel_inside = str(lib_file.resolve().relative_to(proj_root.resolve()))
        if not rel_inside.startswith("lib/"):
            return ""
        parts = Path(rel_inside).parts
        test_rel = "tests/" + rel_inside[4 : -len(lib_file.name)] + f"Test{lib_file.name}"
        if (proj_root / test_rel).exists():
            return f" | Test: OK ({proj_root.name}/{test_rel})"
        if len(parts) >= 5 and parts[2] == "mxy" and parts[3] != proj_root.name:
            owner = parts[3]
            if (self.projects_root / owner / test_rel).exists():
                return f" | Synced ({owner}) | Test: OK ({owner}/{test_rel})"
        return f" | Test: MISSING ({proj_root.name}/{test_rel})"

    def _first_doc_line(self, node: ast.AST) -> str:
        """Extract first non-empty sanitized docstring line from an AST node."""
        for ln in (ast.get_docstring(node) or "").splitlines():
            s = self._sanitize_index_text(ln)
            if s:
                return s
        return ""

    @staticmethod
    def _is_py_property(fn: ast.AST) -> bool:
        """Return True if fn carries @property or a property setter/deleter decorator."""
        for dec in getattr(fn, "decorator_list", ()):
            if (isinstance(dec, ast.Name) and dec.id == "property") or (
                isinstance(dec, ast.Attribute) and dec.attr in ("setter", "deleter")
            ):
                return True
        return False

    def _format_arg(self, arg: ast.arg, default_node: Optional[ast.expr]) -> str:
        """Format a detailed Python parameter with annotation and default expression."""
        ann = f": {ast.unparse(arg.annotation)}" if arg.annotation else ""
        return f"{arg.arg}{ann} = {ast.unparse(default_node)}" if default_node is not None else f"{arg.arg}{ann}"

    def _format_slim_arg(self, arg: ast.arg, default_node: Optional[ast.expr]) -> str:
        """Format a Python parameter name and default without type annotations."""
        return f"{arg.arg} = {ast.unparse(default_node)}" if default_node is not None else arg.arg

    def _format_func_sig(self, fn: ast.AST, slim: bool = False) -> str:
        """Format Python callable signature in full-type or zero-elision mode."""
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            return ""
        args_obj = fn.args
        pos_args = list(args_obj.posonlyargs) + list(args_obj.args)
        defs = [None] * (len(pos_args) - len(args_obj.defaults)) + list(args_obj.defaults)
        prefix = "async " if isinstance(fn, ast.AsyncFunctionDef) else ""
        if not slim:
            parts = [self._format_arg(a, d) for a, d in zip(pos_args, defs)]
            if args_obj.vararg:
                parts.append("*" + self._format_arg(args_obj.vararg, None))
            elif args_obj.kwonlyargs:
                parts.append("*")
            parts.extend(self._format_arg(ka, kd) for ka, kd in zip(args_obj.kwonlyargs, args_obj.kw_defaults))
            if args_obj.kwarg:
                parts.append("**" + self._format_arg(args_obj.kwarg, None))
            ret = f" -> {ast.unparse(fn.returns)}" if fn.returns else ""
            return f"{prefix}{fn.name}({', '.join(parts)}){ret}".replace("\x60", "")

        slim_parts = [
            self._format_slim_arg(a, d)
            for i, (a, d) in enumerate(zip(pos_args, defs))
            if not (i == 0 and a.arg in ("self", "cls"))
        ]
        if args_obj.vararg:
            slim_parts.append(f"*{args_obj.vararg.arg}")
        elif args_obj.kwonlyargs:
            slim_parts.append("*")
        slim_parts.extend(
            self._format_slim_arg(ka, kd) for ka, kd in zip(args_obj.kwonlyargs, args_obj.kw_defaults)
        )
        if args_obj.kwarg:
            slim_parts.append(f"**{args_obj.kwarg.arg}")
        return f"{prefix}{fn.name}({', '.join(slim_parts)})".replace("\x60", "")

    def _extract_wmc_imports(self, tree: ast.Module) -> List[str]:
        """Collect deduplicated mxy.* imports referenced inside a Python AST module."""
        deps: List[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("mxy."):
                entry = f"{node.module} ({', '.join(a.name for a in node.names)})"
                if entry not in deps:
                    deps.append(entry)
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.startswith("mxy.") and alias.name not in deps:
                        deps.append(alias.name)
        return deps

    @staticmethod
    def _select_slim_items(
        items: List[Any], is_ctor_fn: Any, max_methods: Optional[int]
    ) -> List[Any]:
        """Preserve constructor entries when optional max_methods is set."""
        if not max_methods or len(items) <= max_methods:
            return items
        head = items[:max_methods]
        if any(is_ctor_fn(it) for it in head):
            return head
        ctors = [it for it in items if is_ctor_fn(it)]
        return [ctors[0], *items[: max(0, max_methods - 1)]] if ctors else head

    def _summarize_py_file(
        self, py_path: Path, is_lib: bool, proj_root: Path, slim: bool = False
    ) -> List[str]:
        """Render detailed or zero-elision Markdown lines for one Python file."""
        st = py_path.stat()
        parity = self._resolve_test_parity_note(py_path, proj_root) if (is_lib and py_path.name != "__init__.py") else ""
        tier_params = ("py_v3", is_lib, slim, parity)
        cached = InterfaceParseCache.get_file_summary(py_path, st.st_mtime_ns, st.st_size, tier_params)
        if cached is not None:
            return cached

        rel = str(py_path.resolve().relative_to(self.projects_root)).replace("\x60", "")
        _raw, n_lines, byte_len, tree, syn_err = InterfaceParseCache.get_py_ast(py_path, st.st_mtime_ns, st.st_size, rel)
        miss = " | Test: MISSING" if (slim and "Test: MISSING" in parity) else ""
        mono = self._format_monolith_suffix(rel, n_lines, self.projects_root, slim=slim)
        lines = [f"### {rel} ({n_lines}L{miss})", ""] if slim else [f"### {rel} ({n_lines} lines, {byte_len:,} bytes{parity}{mono})", ""]
        if syn_err is not None or tree is None:
            lineno, msg = syn_err or (None, "invalid syntax")
            return InterfaceParseCache.put_file_summary(
                py_path, st.st_mtime_ns, st.st_size, tier_params,
                [*lines, f"- SYNTAX ERROR: line {lineno}: {self._sanitize_index_text(msg)}", ""],
            )

        mod_doc = self._first_doc_line(tree)
        classes = [n for n in tree.body if isinstance(n, ast.ClassDef) and not (slim and n.name.startswith("_"))]
        top_funcs = [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and not n.name.startswith("_")]
        if not slim:
            if mod_doc:
                lines.append(f"- Summary: {mod_doc}")
            wmc_deps = self._extract_wmc_imports(tree)
            if wmc_deps:
                lines.append(f"- WMC Imports: {', '.join(wmc_deps)}")
        elif mod_doc and not classes:
            lines.append(f"- Summary: {mod_doc}")

        for cls_node in classes:
            bases = [ast.unparse(b).replace("\x60", "") for b in cls_node.bases]
            base_s = f"({', '.join(bases)})" if (bases and not slim) else ""
            cdoc = self._first_doc_line(cls_node) or (mod_doc if slim else "")
            lines.append(f"- Class {cls_node.name}{base_s}{f' - {cdoc}' if cdoc else ''}")
            methods = [
                it for it in cls_node.body
                if isinstance(it, (ast.FunctionDef, ast.AsyncFunctionDef))
                and (not it.name.startswith("_") or it.name == "__init__")
            ]
            if not slim:
                lines.extend(f"  - {self._format_func_sig(it)}{f' - {d}' if (d := self._first_doc_line(it)) else ''}" for it in methods)
                continue
            props = [it.name for it in methods if self._is_py_property(it)]
            reg = [it for it in methods if not self._is_py_property(it)]
            if props:
                lines.append(f"  - props: {', '.join(props)}")
            for it in reg:
                m_doc = self._first_doc_line(it)
                lines.append(f"  - {self._format_func_sig(it, slim=True)}{f' - {m_doc}' if m_doc else ''}")

        if top_funcs and not classes:
            lines.append("- Public Functions:")
            for fn in top_funcs:
                f_doc = self._first_doc_line(fn)
                lines.append(f"  - {self._format_func_sig(fn, slim=slim)}{f' - {f_doc}' if f_doc else ''}")
        return InterfaceParseCache.put_file_summary(py_path, st.st_mtime_ns, st.st_size, tier_params, [*lines, ""])

    @classmethod
    def _parse_jsdoc_comment_lines(cls, comment_lines: List[str]) -> str:
        """Extract the first non-empty summary sentence/line from a /** ... */ block."""
        joined = "\n".join(comment_lines).strip()
        if not joined.startswith("/**") or not joined.endswith("*/"):
            return ""
        for raw_ln in joined[3 : -2].splitlines():
            clean_ln = raw_ln.strip().lstrip("*").strip()
            if clean_ln and not clean_ln.startswith("@"):
                sanitized = cls._sanitize_index_text(clean_ln)
                if sanitized:
                    return sanitized
        return ""

    @classmethod
    def _split_leading_jsdoc_from_slice(cls, raw_slice: str) -> Tuple[str, str, bool]:
        """Split an embedded leading /** ... */ block from a symbol slice into (doc, rest, had_jsdoc)."""
        stripped = raw_slice.lstrip()
        end_idx = stripped.find("*/") if stripped.startswith("/**") else -1
        if end_idx == -1:
            return "", raw_slice, False
        return cls._parse_jsdoc_comment_lines(stripped[: end_idx + 2].splitlines()), stripped[end_idx + 2 :].lstrip(), True

    @classmethod
    def _extract_jsdoc_above_line(cls, src_lines: List[str], decl_line_1based: int) -> Tuple[str, int]:
        """Extract 1-line JSDoc immediately preceding decl_line_1based; return (doc, start_line)."""
        idx = decl_line_1based - 2
        if idx < 0 or idx >= len(src_lines) or not src_lines[idx].strip().endswith("*/"):
            return "", -1
        for start_idx in range(idx, -1, -1):
            s = src_lines[start_idx].strip()
            if s.startswith("/**"):
                return cls._parse_jsdoc_comment_lines(src_lines[start_idx : idx + 1]), start_idx + 1
            if "/*" in s:
                break
        return "", -1

    @classmethod
    def _extract_module_jsdoc(cls, src_lines: List[str], claimed_starts: Set[int]) -> str:
        """Extract top-of-file module /** ... */ summary if not attached to a symbol."""
        for idx, raw_ln in enumerate(src_lines):
            s = raw_ln.strip()
            if not s or s.startswith("#!"):
                continue
            if not s.startswith("/**") or (idx + 1) in claimed_starts:
                return ""
            for end_idx in range(idx, len(src_lines)):
                if src_lines[end_idx].strip().endswith("*/"):
                    return cls._parse_jsdoc_comment_lines(src_lines[idx : end_idx + 1])
            return ""
        return ""

    @classmethod
    def _extract_js_signature_header(cls, decl_slice: str, fallback_name: str, slim: bool = False) -> str:
        """Extract normalized JS callable header preserving parameter defaults."""
        _d, clean_decl, _h = cls._split_leading_jsdoc_from_slice(decl_slice)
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
            if ch in ("'", '"', "\x60"):
                in_str = ch
            elif ch == "(":
                depth_paren += 1
            elif ch == ")":
                depth_paren = max(0, depth_paren - 1)
            elif ch == "{" and depth_paren == 0:
                end_pos = i
                break

        hdr = " ".join(clean_decl[: end_pos].replace("\x60", "").split()).strip()
        for pref in ("export default ", "export "):
            if hdr.startswith(pref):
                hdr = hdr[len(pref) :].strip()
        if hdr.startswith("function "):
            hdr = hdr[9 :].strip()
        elif hdr.startswith("async function "):
            hdr = "async " + hdr[15 :].strip()
        hdr = re.sub(r"\(\s+", "(", re.sub(r"\s+\)", ")", hdr))
        _ = slim
        return hdr or fallback_name

    @classmethod
    def _extract_js_const_fn_sig(cls, clean_body: str, fallback_name: str) -> str:
        """Extract arrow or function signature from an exported JS const slice."""
        m_arrow = re.match(
            r"^export\s+(?:const|let)\s+([A-Za-z0-9_$]+)\s*=\s*(async\s+)?(?:\(([^)]*)\)|([A-Za-z_$][A-Za-z0-9_$]*))\s*=>",
            " ".join(clean_body.replace("\x60", "").split()),
        )
        if m_arrow:
            pref = "async " if m_arrow.group(2) else ""
            params = m_arrow.group(3) if m_arrow.group(3) is not None else (m_arrow.group(4) or "")
            return f"{pref}{m_arrow.group(1)}({params.strip()})"
        return f"{fallback_name}()"

    def _render_js_fallback_lines(self, norm: str, hdr_ln: str, req_exp: bool) -> List[str]:
        """Render regex-based JS class and function lines when span lexing fails."""
        classes = [m.group(1) for m in self.JS_CLASS_RE.finditer(norm)]
        fn_re = self.JS_EXPORTED_FN_RE if req_exp else self.JS_FN_RE
        funcs = [f"{m.group(1)}({' '.join(m.group(2).split())})" for m in fn_re.finditer(norm)]
        if req_exp and not classes and not funcs:
            return []
        out = [hdr_ln, ""]
        out.extend(f"- Class {c}" for c in classes)
        if funcs:
            if not classes:
                out.append("- Public Functions:")
            out.extend(f"  - {fn}" for fn in funcs)
        out.append("")
        return out

    @staticmethod
    def _format_js_summary_lines(
        hdr_ln: str, mod_doc: str, class_spans: List[Any], c_docs: Dict[str, str],
        m_by_cls: Dict[str, List[Tuple[str, str]]], top_funcs: List[Tuple[str, str]], slim: bool
    ) -> List[str]:
        """Format JS module, class, method, and function summary lines."""
        out: List[str] = [hdr_ln, ""]
        if mod_doc and (not slim or not class_spans):
            out.append(f"- Summary: {mod_doc}")
        for cls_sp in class_spans:
            cdoc = c_docs.get(cls_sp.name) or (mod_doc if slim else "")
            out.append(f"- Class {cls_sp.name}{f' - {cdoc}' if cdoc else ''}")
            for sig, m_doc in m_by_cls.get(cls_sp.name, ()):
                out.append(f"  - {sig}{f' - {m_doc}' if m_doc else ''}")
        if top_funcs:
            if not class_spans or not slim:
                out.append("- Public Functions:")
            for sig, f_doc in top_funcs:
                out.append(f"  - {sig}{f' - {f_doc}' if f_doc else ''}")
        out.append("")
        return out

    def _resolve_span_jsdoc_and_body(
        self, norm_source: str, src_lines: List[str], span: Any, claimed_starts: Set[int]
    ) -> Tuple[str, str]:
        """Resolve JSDoc (embedded in SymbolSpan or on line above) and return (doc, clean_body)."""
        raw_slice = norm_source[span.start_char : span.end_char]
        doc, clean_body, had_emb = self._split_leading_jsdoc_from_slice(raw_slice)
        if had_emb:
            claimed_starts.add(span.start_line)
            return doc, clean_body
        above_doc, above_line = self._extract_jsdoc_above_line(src_lines, span.start_line)
        if above_line > 0:
            claimed_starts.add(above_line)
        return above_doc, raw_slice

    def _summarize_js_file(
        self, js_path: Path, is_lib: bool, proj_root: Path, slim: bool = False, is_ext: bool = False
    ) -> List[str]:
        """Render detailed or zero-elision Markdown lines for a JS module."""
        st = js_path.stat()
        parity = self._resolve_test_parity_note(js_path, proj_root) if is_lib else ""
        tier_params = ("js_v3", is_lib, is_ext, slim, parity)
        cached = InterfaceParseCache.get_file_summary(js_path, st.st_mtime_ns, st.st_size, tier_params)
        if cached is not None:
            return cached

        rel = str(js_path.resolve().relative_to(self.projects_root)).replace("\x60", "")
        norm, src_lines, n_lines, byte_len, spans, idx_err = InterfaceParseCache.get_js_spans(
            js_path, st.st_mtime_ns, st.st_size
        )
        miss = " | Test: MISSING" if (slim and "Test: MISSING" in parity) else ""
        mono = self._format_monolith_suffix(rel, n_lines, self.projects_root, slim=slim)
        hdr_ln = f"### {rel} ({n_lines}L{miss})" if slim else f"### {rel} ({n_lines} lines, {byte_len:,} bytes{parity}{mono})"
        req_exp = slim and is_ext
        if spans is None or idx_err is not None:
            fb_lines = self._render_js_fallback_lines(norm, hdr_ln, req_exp)
            return InterfaceParseCache.put_file_summary(js_path, st.st_mtime_ns, st.st_size, tier_params, fb_lines)

        claimed: Set[int] = set()
        class_spans = [s for s in spans if s.kind == "class" and not (slim and s.name.startswith("_"))]
        m_by_cls: Dict[str, List[Tuple[str, str]]] = {c.name: [] for c in class_spans}
        c_docs = {c.name: self._resolve_span_jsdoc_and_body(norm, src_lines, c, claimed)[0] for c in class_spans}

        for ms in spans:
            if ms.parent_class not in m_by_cls or ms.kind != "method" or ms.name.startswith("_"):
                continue
            m_doc, m_body = self._resolve_span_jsdoc_and_body(norm, src_lines, ms, claimed)
            sig = self._extract_js_signature_header(m_body, ms.name, slim=slim)
            m_by_cls[ms.parent_class].append((sig, m_doc))

        top_funcs: List[Tuple[str, str]] = []
        for fs in spans:
            if fs.parent_class is not None or fs.name.startswith("_"):
                continue
            if fs.kind == "function":
                f_doc, f_body = self._resolve_span_jsdoc_and_body(norm, src_lines, fs, claimed)
                if req_exp and not f_body.lstrip().startswith("export "):
                    continue
                sig = self._extract_js_signature_header(f_body, fs.name, slim=slim)
                top_funcs.append((sig, f_doc))
            elif fs.kind == "const":
                c_doc, c_body, had_j = self._split_leading_jsdoc_from_slice(norm[fs.start_char : fs.end_char])
                if self.JS_EXPORT_CONST_FN_RE.match(c_body.lstrip()):
                    if had_j:
                        claimed.add(fs.start_line)
                    else:
                        c_doc, aln = self._extract_jsdoc_above_line(src_lines, fs.start_line)
                        if aln > 0:
                            claimed.add(aln)
                    top_funcs.append((self._extract_js_const_fn_sig(c_body, fs.name), c_doc))

        if req_exp and not class_spans and not top_funcs:
            return InterfaceParseCache.put_file_summary(js_path, st.st_mtime_ns, st.st_size, tier_params, [])
        final_lines = self._format_js_summary_lines(
            hdr_ln, self._extract_module_jsdoc(src_lines, claimed), class_spans, c_docs, m_by_cls, top_funcs, slim
        )
        return InterfaceParseCache.put_file_summary(js_path, st.st_mtime_ns, st.st_size, tier_params, final_lines)

    def _render_project_section(
        self, project_name: str, stamp: str = "", slim: bool = False
    ) -> List[str]:
        """Build Markdown interface lines for one project (full or slim)."""
        _ = stamp
        if slim:
            return WorkspaceInterfaceCompactor(self.projects_root).render_project_section(project_name)
        proj_root = (self.projects_root / project_name).resolve()
        bin_dir, lib_dir, ext_dir = proj_root / "bin", proj_root / "lib", proj_root / "ext"
        bin_py = sorted(bin_dir.glob("*.py")) if bin_dir.is_dir() else []
        bin_js = sorted(bin_dir.glob("*.js")) if bin_dir.is_dir() else []
        lib_py = sorted(
            p for p in lib_dir.rglob("*.py") if "__pycache__" not in p.parts and p.name != "__init__.py"
        ) if lib_dir.is_dir() else []
        ext_js = sorted(ext_dir.glob("*.js")) if ext_dir.is_dir() else []
        lib_js = sorted(
            p for p in lib_dir.rglob("*.js") if "node_modules" not in p.parts and not p.name.endswith("~")
        ) if lib_dir.is_dir() else []
        root_js = sorted(proj_root.glob("*.js")) if not (lib_js or ext_js) else []

        clean_proj = project_name.replace(chr(96), "")
        out: List[str] = [
            f"# {clean_proj} Project Interface Index",
            "",
            "Auto-generated interface index. Attach alongside CLI scripts or WORKSPACE_INTERFACE.md",
            "so AI collaborators can pinpoint exact class files before requesting source.",
            "",
        ]
        if bin_py or bin_js:
            cli_names = ", ".join(p.name.replace(chr(96), "") for p in (*bin_py, *bin_js))
            out.extend([
                "## 1. CLI Entrypoints (bin/)",
                "",
                f"- See {clean_proj}/docs/CLI.md and WORKSPACE_CLI.md for CLI flags, subcommands, and Make targets.",
                f"- Entrypoints ({len(bin_py) + len(bin_js)}): {cli_names}",
                "",
            ])
        if lib_py:
            out.extend(["## 2. Python Library Classes (lib/python/mxy/)", ""])
            for p in lib_py:
                out.extend(self._summarize_py_file(p, is_lib=True, proj_root=proj_root, slim=False))
        if ext_js or lib_js or root_js:
            out.extend(["## 3. JavaScript Extension & Library Modules", ""])
            for p in ext_js:
                out.extend(self._summarize_js_file(p, is_lib=False, proj_root=proj_root, slim=False, is_ext=True))
            for p in root_js:
                out.extend(self._summarize_js_file(p, is_lib=False, proj_root=proj_root, slim=False))
            for p in lib_js:
                out.extend(self._summarize_js_file(p, is_lib=True, proj_root=proj_root, slim=False))
        return out

    def generate_project_interface(self, project_name: str) -> Path:
        """Scan project_name source files and write detailed backtick-free, hash-free INTERFACE.md."""
        proj_root = (self.projects_root / project_name).resolve()
        if not proj_root.is_dir():
            raise FileNotFoundError(f"Project directory not found: {proj_root}")
        rendered = "\n".join(self._render_project_section(project_name, slim=False))
        return self._write_if_changed(proj_root / "docs" / "INTERFACE.md", rendered.replace("\x60", "").rstrip() + "\n")

    def render_workspace_interface(self, project_names: Optional[List[str]] = None) -> str:
        """Render the compacted zero-elision WORKSPACE_INTERFACE.md router."""
        names = list(project_names) if project_names is not None else self.discover_formal_projects()
        return WorkspaceInterfaceCompactor(self.projects_root).render_workspace_interface(names)

    def generate_workspace_interface(
        self, project_names: Optional[List[str]] = None, refresh_project_interfaces: bool = True,
    ) -> Path:
        """Refresh detailed project INTERFACE.md files and write slim WORKSPACE_INTERFACE.md."""
        names = list(project_names) if project_names is not None else self.discover_formal_projects()
        if refresh_project_interfaces:
            for proj in names:
                if (self.projects_root / proj).is_dir():
                    self.generate_project_interface(proj)
        return self._write_if_changed(
            self.projects_root / self.WORKSPACE_INTERFACE_FILENAME, self.render_workspace_interface(names)
        )

    def generateProjectCli(self, project_name: str) -> Path:
        """Generate zero-backtick docs/CLI.md via CliReferenceGenerator."""
        return CliReferenceGenerator(self.projects_root).generateProjectCli(project_name)

    def generate_project_cli(self, project_name: str) -> Path:
        """Snake-case compatibility alias for generateProjectCli."""
        return self.generateProjectCli(project_name)

    def generateWorkspaceCli(
        self,
        project_names: Optional[List[str]] = None,
        refresh_project_clis: bool = True,
    ) -> Path:
        """Generate project docs/CLI.md files and root WORKSPACE_CLI.md."""
        names = (
            list(project_names)
            if project_names is not None
            else self.discover_formal_projects()
        )
        return CliReferenceGenerator(self.projects_root).generateWorkspaceCli(
            names, refresh_project_clis=refresh_project_clis
        )

    def generate_workspace_cli(
        self,
        project_names: Optional[List[str]] = None,
        refresh_project_clis: bool = True,
    ) -> Path:
        """Snake-case compatibility alias for generateWorkspaceCli."""
        return self.generateWorkspaceCli(
            project_names, refresh_project_clis=refresh_project_clis
        )

    def _enrich_inventory_markdown(self, inv_md: str, max_methods: int = 8) -> str:
        """Strip volatile mtime tokens and annotate non-test INVENTORY.md cls: entries."""
        mtime_re = re.compile(r"^(- [^|\n]+ \| [0-9.]+[BKM] (?:[0-9]+L|bin|large|\?)) (?:\d{2}-\d{2}|\d{4}-\d{2})(?=$| \|)")
        cur_dir, enriched = "", []
        for ln in inv_md.splitlines():
            if ln.startswith("## ") and " (" in ln:
                cur_dir = ln[3 : ln.rfind(" (")].strip()
            elif ln.startswith("- "):
                ln = mtime_re.sub(r"\1", ln)
                if max_methods > 0 and "cls:" in ln and "/tests/" not in f"/{cur_dir}/":
                    fname = ln[2:].split(" | ", 1)[0].strip()
                    fp = (self.projects_root / fname) if cur_dir in ("", "/") else (self.projects_root / cur_dir / fname)
                    is_synced = "/lib/" in f"/{cur_dir}/" and "/mxy/" in f"/{cur_dir}/" and bool(self._resolve_synced_canonical_rel(fp, self.projects_root / cur_dir.split("/", 1)[0]))
                    if fname.endswith((".py", ".js", ".mjs", ".cjs")) and not is_synced and fp.is_file():
                        st, sfx, cmap = fp.stat(), fp.suffix.lower(), {}
                        if sfx == ".py":
                            tree, err = InterfaceParseCache.get_py_ast(fp, st.st_mtime_ns, st.st_size, fname)[3:]
                            for n in (tree.body if tree and err is None else ()):
                                if isinstance(n, ast.ClassDef) and not n.name.startswith("_"):
                                    ms = [m.name for m in n.body if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef)) and not m.name.startswith("_")]
                                    if ms:
                                        cmap[n.name] = f"{n.name}({len(ms)}m:{','.join(ms[:max_methods])}{f',+{len(ms) - max_methods}' if len(ms) > max_methods else ''})"
                        else:
                            spans, err = InterfaceParseCache.get_js_spans(fp, st.st_mtime_ns, st.st_size)[4:]
                            by_c = {s.name: [] for s in (spans or ()) if err is None and s.kind == "class" and not s.name.startswith("_")}
                            for s in (spans or ()):
                                if s.kind == "method" and s.parent_class in by_c and s.name != "constructor" and not s.name.startswith("_") and s.name not in by_c[s.parent_class]:
                                    by_c[s.parent_class].append(s.name)
                            cmap = {c: f"{c}({len(ms)}m:{','.join(ms[:max_methods])}{f',+{len(ms) - max_methods}' if len(ms) > max_methods else ''})" for c, ms in by_c.items() if ms}
                        if cmap:
                            ln = re.sub(r"(cls:)([^\n;]+)", lambda m: m.group(1) + ",".join(cmap.get(t.split("(", 1)[0].strip(), t) for t in m.group(2).split(",")), ln, count=1)
            enriched.append(ln.replace("\x60", ""))
        return "\n".join(enriched).rstrip() + "\n"

    def generate_project_inventory(self, project_name: str) -> Path:
        """Scan project_name via WorkspaceTreeScanner with method names to docs/INVENTORY.md."""
        proj_root = (self.projects_root / project_name).resolve()
        if not proj_root.is_dir():
            raise FileNotFoundError(f"Project directory not found: {proj_root}")
        fp = InterfaceParseCache.compute_project_fingerprint(self.projects_root, proj_root)
        inv_md = InterfaceParseCache.get_project_inventory(self.projects_root, project_name, fp)
        if inv_md is None:
            raw_md = self._create_scanner().scan(self.projects_root, focus_subdirs=[project_name])
            inv_md = self._enrich_inventory_markdown(raw_md, max_methods=8)
            InterfaceParseCache.put_project_inventory(self.projects_root, project_name, fp, inv_md)
        return self._write_if_changed(proj_root / "docs" / "INVENTORY.md", inv_md)

    def generate_workspace_inventory(self, project_names: Optional[List[str]] = None) -> Path:
        """Refresh method-aware project INVENTORY.md files and formal WORKSPACE_INVENTORY.md."""
        names = list(project_names) if project_names is not None else self.discover_formal_projects()
        for proj in names:
            if (self.projects_root / proj).is_dir():
                self.generate_project_inventory(proj)
        focus = [
            g for g in self.ROOT_GOVERNANCE_FILES
            if (self.projects_root / g).is_file() and not (self.projects_root / g).is_symlink()
        ]
        if (self.projects_root / "config").is_dir() and not (self.projects_root / "config").is_symlink():
            focus.append("config")
        for proj in names:
            p = self.projects_root / proj
            if proj != "config" and proj not in focus and p.exists() and not p.is_symlink():
                focus.append(proj)
        raw_ws = self._create_scanner().scan(self.projects_root, focus_subdirs=focus, scope_label="ALL")
        inv_md = self._enrich_inventory_markdown(raw_ws, max_methods=4)
        if len(inv_md.encode("utf-8")) > 49 * 1024:
            inv_md = self._enrich_inventory_markdown(raw_ws, max_methods=0)
        return self._write_if_changed(self.projects_root / self.WORKSPACE_INVENTORY_FILENAME, inv_md)

    def syncWorkspaceIndexes(
        self, project_names: Optional[List[str]] = None, on_project_done: Optional[Callable[[Dict[str, Any]], Any]] = None
    ) -> Dict[str, Any]:
        """Incrementally sync unchanged projects and stitch workspace indexes."""
        return IncrementalIndexCache(self.projects_root).syncWorkspaceIndexes(
            self, project_names=project_names, on_project_done=on_project_done
        )

    def sync_workspace_indexes(
        self, project_names: Optional[List[str]] = None, on_project_done: Optional[Callable[[Dict[str, Any]], Any]] = None
    ) -> Dict[str, Any]:
        """Snake-case compatibility alias for syncWorkspaceIndexes."""
        return self.syncWorkspaceIndexes(project_names=project_names, on_project_done=on_project_done)

    def refresh_workspace_telemetry(
        self, active_ver: int = 10, written_rel_paths: Optional[List[str]] = None
    ) -> Optional[Path]:
        """Stamp live exists/bytes/lines/mtime metrics into project_state.json."""
        manifest_path = self.projects_root / self.MANIFEST_FILENAME
        if not manifest_path.exists():
            return None
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception:
            return None
        if not isinstance(manifest, dict):
            return None

        manifest["active_version"] = active_ver
        manifest["last_refreshed"] = datetime.datetime.now().isoformat(timespec="seconds")
        bin_exts = (".png", ".jpg", ".jpeg", ".pdf", ".xlsx", ".m4a")
        registered: Set[str] = set()
        projects_map = manifest.get("projects") if isinstance(manifest.get("projects"), dict) else {}
        for proj_obj in projects_map.values():
            files_map = proj_obj.get("files") if isinstance(proj_obj, dict) else None
            if not isinstance(files_map, dict):
                continue
            for tmpl_rel, meta in files_map.items():
                if not isinstance(meta, dict):
                    continue
                resolved = tmpl_rel.replace("{V}", str(active_ver))
                registered.add(resolved)
                meta["resolved_path"] = resolved
                abs_p = self.projects_root / resolved
                if abs_p.is_file():
                    st = abs_p.stat()
                    mtime_s = datetime.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S")
                    if meta.get("exists") and meta.get("bytes") == st.st_size and meta.get("mtime") == mtime_s:
                        continue
                    lines = (
                        abs_p.read_text(encoding="utf-8", errors="ignore").count("\n")
                        if st.st_size <= 2 * 1024 * 1024 and abs_p.suffix.lower() not in bin_exts
                        else None
                    )
                    meta.update({"exists": True, "bytes": st.st_size, "mtime": mtime_s, "lines": lines})
                else:
                    meta.update({"exists": False, "bytes": 0, "lines": 0, "mtime": None})

        if written_rel_paths:
            unreg = list(manifest.get("recent_unregistered_writes", []) or [])
            now_iso = datetime.datetime.now().isoformat(timespec="seconds")
            for rel_w in written_rel_paths:
                if rel_w not in registered and rel_w != self.MANIFEST_FILENAME:
                    unreg = [e for e in unreg if isinstance(e, dict) and e.get("path") != rel_w]
                    unreg.append({"path": rel_w, "written_at": now_iso})
            manifest["recent_unregistered_writes"] = unreg[-25:]

        self._write_if_changed(manifest_path, json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")
        return manifest_path
