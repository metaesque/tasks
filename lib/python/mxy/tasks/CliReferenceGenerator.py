"""Auto-generates backtick-free docs/CLI.md and root WORKSPACE_CLI.md indexes."""

from __future__ import annotations

import argparse
import ast
import importlib.util
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple
from unittest.mock import patch

from mxy.core import workspace  # WorkspaceEnvInstaller


class CliReferenceGenerator:
    """Introspects Python/JS bin entrypoints and Makefiles into CLI.md indexes."""

    PROJECT_CLI_REL = Path("docs") / "CLI.md"
    WORKSPACE_CLI_FILENAME = "WORKSPACE_CLI.md"
    MAX_WORKSPACE_CLI_BYTES = 35000
    FORMAL_PROJECT_DIRS = ("bin", "data", "docs", "lib", "tests")
    PARSER_BUILDERS = (
        "buildParser",
        "build_parser",
        "createParser",
        "create_parser",
        "makeParser",
        "make_parser",
        "getParser",
        "get_parser",
    )
    PARSER_CONFIGURERS = ("configureParser", "configure_parser")
    _HASH_RE = re.compile(r"\b(?:sha256|md5):[0-9a-f]{8,64}\b", re.IGNORECASE)
    _ANGLE_RE = re.compile(r"<([A-Za-z0-9_./:-]+)>")
    _MK_RULE_RE = re.compile(r"^([A-Za-z0-9_./%-]+)\s*:([^=].*)?$")
    _JS_PARSE_OPT_RE = re.compile(
        r"(['\"]?)([A-Za-z0-9_-]+)\1\s*:\s*\{\s*([^}]*)\}", re.MULTILINE
    )
    _JS_FLAG_HELP_RE = re.compile(
        r"^\s*(?:[*#/]+\s*)?(-[A-Za-z],\s*--[A-Za-z0-9-]+|--[A-Za-z0-9-]+)"
        r"(?:[=\s]+([A-Z_]{2,16}))?\s{2,}(.+)$"
    )
    _JS_FLAG_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9_])(--[a-zA-Z0-9][a-zA-Z0-9-]*)")

    def __init__(self, projects_root: Path) -> None:
        """Anchor CLI reference generator at resolved PROJECTS_ROOT."""
        self.projects_root: Path = Path(projects_root).expanduser().resolve()
        self._home_str: str = str(Path.home().resolve())

    def discoverFormalProjects(self) -> List[str]:
        """Return sorted formal sibling project names under PROJECTS_ROOT."""
        if not self.projects_root.is_dir():
            return []
        return [
            child.name
            for child in sorted(self.projects_root.iterdir(), key=lambda p: p.name)
            if child.is_dir()
            and not child.name.startswith((".", "_"))
            and all((child / req).is_dir() for req in self.FORMAL_PROJECT_DIRS)
        ]

    @classmethod
    def sanitizeText(cls, raw: Any, max_chars: int = 140) -> str:
        """Strip inline backticks, hashes, and raw angle tags into 1-line text."""
        text = str(raw or "").replace("\x60", "")
        text = cls._HASH_RE.sub("", text)
        text = cls._ANGLE_RE.sub(lambda m: m.group(1).upper(), text)
        text = text.replace("<", "").replace(">", "")
        clean = " ".join(text.split()).strip()
        if max_chars <= 0 or len(clean) <= max_chars:
            return clean
        cut = clean[: max(8, max_chars - 3)].rsplit(" ", 1)[0].rstrip(".,;:-")
        return f"{cut or clean[: max_chars - 3]}..."

    def _normalizeDefault(self, value: Any, action: argparse.Action) -> str:
        """Format portable non-trivial argparse default values or empty string."""
        if value is None or value is argparse.SUPPRESS or value == "==SUPPRESS==":
            return ""
        cls_name = type(action).__name__
        if cls_name in ("_StoreTrueAction", "_CountAction") and value in (False, 0):
            return ""
        if cls_name == "_StoreFalseAction" and value is True:
            return ""
        if isinstance(value, (list, tuple, set)) and not value:
            return ""
        raw = str(value).strip()
        if not raw:
            return ""
        root_s = str(self.projects_root)
        if root_s and root_s in raw:
            raw = raw.replace(root_s, "PROJECTS_ROOT")
        if self._home_str and self._home_str in raw:
            raw = raw.replace(self._home_str, "~")
        return self.sanitizeText(raw, max_chars=48)

    def _formatActionSpec(self, action: argparse.Action) -> Dict[str, str]:
        """Extract option label, metadata suffix, and 1-line help for an Action."""
        opts = [
            self.sanitizeText(o, 40) for o in getattr(action, "option_strings", ())
        ]
        dest = self.sanitizeText(getattr(action, "dest", ""), 32)
        raw_meta = getattr(action, "metavar", None)
        if isinstance(raw_meta, tuple):
            meta = " ".join(self.sanitizeText(m, 20) for m in raw_meta if m)
        elif raw_meta:
            meta = self.sanitizeText(raw_meta, 24)
        elif getattr(action, "nargs", None) != 0 and type(action).__name__ not in (
            "_StoreTrueAction",
            "_StoreFalseAction",
            "_StoreConstAction",
            "_CountAction",
            "_VersionAction",
        ):
            meta = dest.upper() if opts else ""
        else:
            meta = ""

        label = ", ".join(opts) if opts else (meta or dest)
        if opts and meta:
            label = f"{label} {meta}"
        notes: List[str] = []
        choices = getattr(action, "choices", None)
        if choices and not isinstance(choices, dict):
            c_list = list(choices)
            c_vals = [self.sanitizeText(c, 20) for c in c_list[:8]]
            suffix = ", ..." if len(c_list) > 8 else ""
            notes.append(f"choices: {'|'.join(c_vals)}{suffix}")
        d_val = self._normalizeDefault(getattr(action, "default", None), action)
        if d_val:
            notes.append(f"default: {d_val}")
        raw_help = getattr(action, "help", "") or ""
        help_s = (
            "" if raw_help == argparse.SUPPRESS else self.sanitizeText(raw_help, 110)
        )
        return {"label": label.strip(), "meta": "; ".join(notes), "help": help_s}

    def _walkArgumentParser(
        self,
        parser: argparse.ArgumentParser,
        parent_opts: Optional[Set[str]] = None,
        depth: int = 0,
    ) -> Tuple[List[Dict[str, str]], List[Dict[str, Any]]]:
        """Extract deduplicated options and subcommands from ArgumentParser."""
        inherited = set(parent_opts or ())
        own_opts: Set[str] = set(inherited)
        options: List[Dict[str, str]] = []
        subcommands: List[Dict[str, Any]] = []
        seen_labels: Set[str] = set()

        for act in getattr(parser, "_actions", ()):
            if type(act).__name__ == "_HelpAction":
                continue
            if isinstance(act, argparse._SubParsersAction):
                help_by_name = {
                    self.sanitizeText(getattr(ca, "dest", ""), 32): self.sanitizeText(
                        getattr(ca, "help", ""), 110
                    )
                    for ca in getattr(act, "_choices_actions", ())
                }
                by_id: Dict[int, Tuple[List[str], argparse.ArgumentParser]] = {}
                for name, sub_p in (act.choices or {}).items():
                    clean_nm = self.sanitizeText(name, 32)
                    pid = id(sub_p)
                    if pid not in by_id:
                        by_id[pid] = ([clean_nm], sub_p)
                    elif clean_nm not in by_id[pid][0]:
                        by_id[pid][0].append(clean_nm)
                if depth < 3:
                    for names, sub_p in by_id.values():
                        primary = names[0]
                        sub_help = help_by_name.get(primary) or self.sanitizeText(
                            getattr(sub_p, "description", ""), 110
                        )
                        s_opts, s_subs = self._walkArgumentParser(
                            sub_p, parent_opts=own_opts, depth=depth + 1
                        )
                        subcommands.append({
                            "name": "|".join(names),
                            "help": sub_help,
                            "options": s_opts,
                            "subcommands": s_subs,
                        })
                continue

            opt_tuple = tuple(getattr(act, "option_strings", ()))
            if opt_tuple and all(o in inherited for o in opt_tuple):
                continue
            spec = self._formatActionSpec(act)
            if not spec["label"] or spec["label"] in seen_labels:
                continue
            seen_labels.add(spec["label"])
            own_opts.update(opt_tuple)
            options.append(spec)
        return options, subcommands

    @staticmethod
    def _isSafeModuleTopLevel(tree: ast.Module) -> bool:
        """Return True when module top-level avoids side-effecting calls."""
        safe_calls = {
            "Path", "resolve", "expanduser", "compile", "insert", "append", "getenv", "get",
        }
        safe_prefixes = ("frozenset", "tuple", "set", "dict", "list")
        for stmt in tree.body:
            if isinstance(
                stmt,
                (ast.Import, ast.ImportFrom, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef),
            ):
                continue
            if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant):
                continue
            if isinstance(stmt, ast.If) and "__main__" in ast.unparse(stmt.test):
                continue
            for sub in ast.walk(stmt):
                if isinstance(sub, ast.Call):
                    fn_name = (
                        sub.func.id
                        if isinstance(sub.func, ast.Name)
                        else (sub.func.attr if isinstance(sub.func, ast.Attribute) else "")
                    )
                    if fn_name not in safe_calls and not fn_name.startswith(safe_prefixes):
                        return False
        return True

    @staticmethod
    def _mainHasSafePreParsePrologue(tree: ast.Module) -> Tuple[bool, bool]:
        """Return (is_safe_to_intercept, accepts_argv) for a top-level main()."""
        unsafe_calls = {
            "run", "Popen", "check_call", "check_output", "system",
            "unlink", "rmtree", "mkdir", "makedirs", "write_text", "write_bytes",
            "serve_forever", "urlopen",
        }
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and node.name == "main":
                src = ast.unparse(node)
                if "parse_args(" not in src and "parse_known_args(" not in src:
                    return False, False
                for stmt in node.body:
                    s_txt = ast.unparse(stmt)
                    for sub in ast.walk(stmt):
                        if isinstance(sub, ast.Call):
                            fn = (
                                sub.func.id
                                if isinstance(sub.func, ast.Name)
                                else (sub.func.attr if isinstance(sub.func, ast.Attribute) else "")
                            )
                            if fn in unsafe_calls:
                                return False, False
                    if "parse_args(" in s_txt or "parse_known_args(" in s_txt:
                        return True, bool(node.args.args or node.args.vararg)
        return False, False

    def _captureLivePythonParser(
        self, script_path: Path, tree: ast.Module
    ) -> Optional[argparse.ArgumentParser]:
        """Load script safely and capture ArgumentParser without running main."""
        if not self._isSafeModuleTopLevel(tree):
            return None
        proj_lib = script_path.parents[1] / "lib" / "python"
        common_lib = self.projects_root / "core" / "lib" / "python"
        added_paths: List[str] = []
        for cand in (proj_lib, common_lib):
            c_str = str(cand)
            if cand.is_dir() and c_str not in sys.path:
                sys.path.insert(0, c_str)
                added_paths.append(c_str)

        mod_name = f"_wmc_cli_inspect_{script_path.parents[1].name}_{script_path.stem}"
        spec = importlib.util.spec_from_file_location(mod_name, script_path)
        if spec is None or spec.loader is None:
            return None
        module = importlib.util.module_from_spec(spec)
        try:
            sys.modules[mod_name] = module
            spec.loader.exec_module(module)
            for b_name in self.PARSER_BUILDERS:
                fn = getattr(module, b_name, None)
                if callable(fn):
                    cand_p = fn()
                    if isinstance(cand_p, argparse.ArgumentParser):
                        return cand_p
            for c_name in self.PARSER_CONFIGURERS:
                cfg_fn = getattr(module, c_name, None)
                if callable(cfg_fn):
                    seeded = argparse.ArgumentParser(prog=script_path.name)
                    cfg_fn(seeded)
                    return seeded

            can_call_main, takes_argv = self._mainHasSafePreParsePrologue(tree)
            main_fn = getattr(module, "main", None)
            if can_call_main and callable(main_fn):
                captured: List[argparse.ArgumentParser] = []

                def _trap(self_p: argparse.ArgumentParser, *_a: Any, **_kw: Any) -> Any:
                    captured.append(self_p)
                    raise SystemExit(0)

                with (
                    patch.object(argparse.ArgumentParser, "parse_args", _trap),
                    patch.object(argparse.ArgumentParser, "parse_known_args", _trap),
                    patch.object(sys, "argv", [script_path.name]),
                ):
                    try:
                        main_fn([]) if takes_argv else main_fn()
                    except SystemExit:
                        if captured:
                            return captured[0]
        except BaseException:
            return None
        finally:
            sys.modules.pop(mod_name, None)
            for p_str in added_paths:
                if p_str in sys.path:
                    sys.path.remove(p_str)
        return None

    def _extractAstFallback(
        self, tree: ast.Module
    ) -> Tuple[List[Dict[str, str]], List[Dict[str, Any]]]:
        """Extract add_argument and add_parser calls statically from Python AST."""
        options: List[Dict[str, str]] = []
        subcommands: List[Dict[str, Any]] = []
        seen_opts: Set[str] = set()
        seen_subs: Set[str] = set()
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                continue
            attr = node.func.attr
            kw_map = {kw.arg: kw.value for kw in node.keywords if kw.arg}
            if attr == "add_parser" and node.args and isinstance(node.args[0], ast.Constant):
                s_name = self.sanitizeText(node.args[0].value, 32)
                h_node = kw_map.get("help") or kw_map.get("description")
                h_txt = (
                    self.sanitizeText(h_node.value, 110)
                    if isinstance(h_node, ast.Constant)
                    else ""
                )
                if s_name and s_name not in seen_subs:
                    seen_subs.add(s_name)
                    subcommands.append({
                        "name": s_name, "help": h_txt, "options": [], "subcommands": [],
                    })
            elif attr == "add_argument":
                flags = [
                    self.sanitizeText(a.value, 36)
                    for a in node.args
                    if isinstance(a, ast.Constant) and isinstance(a.value, str)
                ]
                if not flags or "-h" in flags or "--help" in flags:
                    continue
                m_node = kw_map.get("metavar")
                meta = (
                    self.sanitizeText(m_node.value, 20)
                    if isinstance(m_node, ast.Constant)
                    else ""
                )
                label = ", ".join(flags) + (
                    f" {meta}" if meta and flags[0].startswith("-") else ""
                )
                if label in seen_opts:
                    continue
                seen_opts.add(label)
                h_node = kw_map.get("help")
                h_txt = (
                    self.sanitizeText(h_node.value, 110)
                    if isinstance(h_node, ast.Constant)
                    else ""
                )
                options.append({"label": label, "meta": "", "help": h_txt})
        return options, subcommands

    def introspectPythonCli(self, script_path: Path) -> Dict[str, Any]:
        """Introspect a Python CLI script without executing its command body."""
        rel = script_path.resolve().relative_to(self.projects_root).as_posix()
        raw = script_path.read_text(encoding="utf-8", errors="replace")
        try:
            tree = ast.parse(raw, filename=rel)
        except SyntaxError as exc:
            return {
                "rel": rel,
                "kind": "py",
                "summary": f"Syntax error line {exc.lineno}",
                "options": [],
                "subcommands": [],
            }
        doc_first = next(
            (ln for ln in (ast.get_docstring(tree) or "").splitlines() if ln.strip()), ""
        )
        summary = self.sanitizeText(doc_first, 130)
        parser = self._captureLivePythonParser(script_path, tree)
        if parser is not None:
            p_desc = self.sanitizeText(getattr(parser, "description", ""), 130)
            opts, subs = self._walkArgumentParser(parser)
            return {
                "rel": rel,
                "kind": "py",
                "summary": summary or p_desc,
                "options": opts,
                "subcommands": subs,
            }
        opts, subs = self._extractAstFallback(tree)
        return {
            "rel": rel, "kind": "py", "summary": summary, "options": opts, "subcommands": subs,
        }

    def introspectJsCli(self, script_path: Path) -> Dict[str, Any]:
        """Introspect a Node.js CLI script statically for summary, flags, & help."""
        rel = script_path.resolve().relative_to(self.projects_root).as_posix()
        raw = script_path.read_text(encoding="utf-8", errors="replace")
        summary = ""
        m_jsdoc = re.search(r"/\*\*(.*?)\*/", raw, re.DOTALL)
        if m_jsdoc:
            for ln in m_jsdoc.group(1).splitlines():
                clean = ln.strip().lstrip("*").strip()
                if clean and not clean.startswith("@"):
                    summary = self.sanitizeText(clean, 130)
                    break
        if not summary:
            for ln in raw.splitlines()[:12]:
                s = ln.strip()
                if s.startswith("//") and len(s) > 3:
                    summary = self.sanitizeText(s.lstrip("/").strip(), 130)
                    break

        opts_by_flag: Dict[str, Dict[str, str]] = {}
        for ln in raw.splitlines():
            m_help = self._JS_FLAG_HELP_RE.match(ln)
            if m_help:
                fl = self.sanitizeText(m_help.group(1), 40)
                mv = self.sanitizeText(m_help.group(2) or "", 18)
                opts_by_flag.setdefault(fl.split(",")[-1].strip(), {
                    "label": f"{fl} {mv}".strip(),
                    "meta": "",
                    "help": self.sanitizeText(m_help.group(3), 110),
                })

        skip_keys = {"type", "short", "default", "multiple", "strict", "options"}
        for m_opt in self._JS_PARSE_OPT_RE.finditer(raw):
            name, body = m_opt.group(2), m_opt.group(3)
            if name in skip_keys or "type" not in body:
                continue
            m_short = re.search(r"short\s*:\s*['\"]([A-Za-z])['\"]", body)
            m_type = re.search(r"type\s*:\s*['\"](string|boolean)['\"]", body)
            long_f = f"--{name}"
            if long_f == "--help":
                continue
            lbl = f"-{m_short.group(1)}, {long_f}" if m_short else long_f
            if m_type and m_type.group(1) == "string":
                lbl = f"{lbl} VALUE"
            opts_by_flag.setdefault(long_f, {"label": lbl, "meta": "", "help": ""})

        for m_tok in self._JS_FLAG_TOKEN_RE.finditer(raw):
            tok = m_tok.group(1)
            if tok not in ("--help", "--") and len(tok) >= 4:
                opts_by_flag.setdefault(tok, {"label": tok, "meta": "", "help": ""})

        return {
            "rel": rel,
            "kind": "js",
            "summary": summary,
            "options": list(opts_by_flag.values()),
            "subcommands": [],
        }

    def parseMakefileTargets(self, makefile_path: Path) -> List[Dict[str, str]]:
        """Extract .PHONY and %-pattern targets with ## help from a Makefile."""
        if not makefile_path.is_file():
            return []
        raw_lines = makefile_path.read_text(encoding="utf-8", errors="replace").splitlines()
        joined: List[str] = []
        buf = ""
        for ln in raw_lines:
            buf = f"{buf} {ln.strip()}" if buf else ln
            if buf.rstrip().endswith("\\") and "##" not in buf:
                buf = buf.rstrip()[:-1].rstrip()
                continue
            joined.append(buf)
            buf = ""
        if buf:
            joined.append(buf)

        phony_set: Set[str] = set()
        targets: Dict[str, Dict[str, str]] = {}
        for ln in joined:
            stripped = ln.strip()
            if not stripped or stripped.startswith("#") or ln.startswith("\t"):
                continue
            if stripped.startswith(".PHONY:"):
                for tok in stripped[7:].split("#", 1)[0].split():
                    if tok:
                        phony_set.add(tok.strip())
                continue
            m_rule = self._MK_RULE_RE.match(ln)
            if not m_rule:
                continue
            t_name = m_rule.group(1).strip()
            if t_name.startswith(".") or "$" in t_name:
                continue
            rest = m_rule.group(2) or ""
            help_txt = self.sanitizeText(rest.split("##", 1)[1], 120) if "##" in rest else ""
            is_pat = "%" in t_name
            if is_pat or "##" in rest or t_name in phony_set:
                prev = targets.get(t_name)
                targets[t_name] = {
                    "target": t_name,
                    "kind": "pattern" if is_pat else "phony",
                    "help": help_txt or (prev["help"] if prev else ""),
                }
        for p_tok in phony_set:
            if p_tok not in targets and not p_tok.startswith("."):
                targets[p_tok] = {"target": p_tok, "kind": "phony", "help": ""}
        return list(targets.values())

    def _renderScriptBlock(self, spec: Dict[str, Any], detail_level: int = 0) -> List[str]:
        """Format Markdown lines for one CLI script at detail_level 0..2."""
        runner = "python3" if spec["kind"] == "py" else "node"
        lines = [f"### {spec['rel']}", ""]
        if spec["summary"]:
            lines.append(f"- **Summary:** {spec['summary']}")
        lines.append(f"- **Invoke:** {runner} {spec['rel']}")

        opts = spec.get("options") or []
        subs = spec.get("subcommands") or []
        if detail_level >= 2:
            if subs:
                lines.append(f"- **Subcommands:** {', '.join(s['name'] for s in subs[:12])}")
            if opts:
                lines.append(f"- **Flags:** {', '.join(o['label'] for o in opts[:12])}")
            lines.append("")
            return lines

        if opts:
            lines.append("- **Options:**")
            for opt in opts:
                meta_s = f" ({opt['meta']})" if opt["meta"] else ""
                h_s = f" - {opt['help']}" if (detail_level == 0 and opt["help"]) else ""
                lines.append(f"  - {opt['label']}{meta_s}{h_s}")
        if subs:
            lines.append("- **Subcommands:**")
            for sub in subs:
                sh = f" - {sub['help']}" if sub["help"] else ""
                lines.append(f"  - **{sub['name']}**{sh}")
                s_opts = sub.get("options") or []
                if detail_level == 0:
                    for s_opt in s_opts:
                        ms = f" ({s_opt['meta']})" if s_opt["meta"] else ""
                        hs = f" - {s_opt['help']}" if s_opt["help"] else ""
                        lines.append(f"    - {s_opt['label']}{ms}{hs}")
                elif s_opts:
                    compact_flags = ", ".join(o["label"] for o in s_opts[:10])
                    lines.append(f"    - flags: {compact_flags}")
        lines.append("")
        return lines

    def _collectProjectModel(self, project_name: str) -> Dict[str, Any]:
        """Collect Makefile targets and introspected bin scripts for project."""
        proj_root = (self.projects_root / project_name).resolve()
        bin_dir = proj_root / "bin"
        py_files = sorted(bin_dir.glob("*.py")) if bin_dir.is_dir() else []
        js_files = sorted(bin_dir.glob("*.js")) if bin_dir.is_dir() else []
        scripts = [self.introspectPythonCli(p) for p in py_files] + [
            self.introspectJsCli(p) for p in js_files
        ]
        mk_path = proj_root / "Makefile"
        own_targets = self.parseMakefileTargets(mk_path)
        mk_txt = mk_path.read_text(encoding="utf-8", errors="replace") if mk_path.is_file() else ""
        return {
            "project": project_name,
            "scripts": scripts,
            "make_targets": own_targets,
            "inherits_shared": ".Makefile.inherit" in mk_txt,
        }

    def renderProjectCli(self, project_name: str) -> str:
        """Render backtick-free Markdown for PROJECT/docs/CLI.md."""
        proj_root = (self.projects_root / project_name).resolve()
        if not proj_root.is_dir():
            raise FileNotFoundError(f"Project directory not found: {proj_root}")
        model = self._collectProjectModel(project_name)
        inherit_targets = (
            self.parseMakefileTargets(self.projects_root / ".Makefile.inherit")
            if model["inherits_shared"]
            else []
        )
        clean_proj = self.sanitizeText(project_name, 40)
        lines: List[str] = [
            f"# {clean_proj} CLI & Make Target Reference",
            "",
            f"Auto-generated Zero-CWD CLI and Make target index for {clean_proj}.",
            "",
            "## 1. Make Targets",
            "",
        ]
        own_names = {t["target"] for t in model["make_targets"]}
        if not model["make_targets"] and not inherit_targets:
            lines.extend(["- **None:** No Makefile targets defined.", ""])
        else:
            for item in model["make_targets"]:
                kind_note = " (pattern)" if item["kind"] == "pattern" else ""
                desc = f" - {item['help']}" if item["help"] else ""
                lines.append(f"- **make -C {clean_proj} {item['target']}**{kind_note}{desc}")
            shared_only = [t["target"] for t in inherit_targets if t["target"] not in own_names]
            if shared_only:
                lines.append(f"- **Inherited (.Makefile.inherit):** {', '.join(shared_only)}")
            lines.append("")

        lines.extend(["## 2. CLI Entrypoints (bin/)", ""])
        if not model["scripts"]:
            lines.extend(["- **None:** No CLI scripts in bin/.", ""])
        else:
            for spec in model["scripts"]:
                lines.extend(self._renderScriptBlock(spec, detail_level=0))
        return "\n".join(lines).replace("\x60", "").rstrip() + "\n"

    def generateProjectCli(self, project_name: str) -> Path:
        """Generate and atomically persist PROJECT/docs/CLI.md when changed."""
        rendered = self.renderProjectCli(project_name)
        return self._writeIfChanged(
            (self.projects_root / project_name).resolve() / self.PROJECT_CLI_REL, rendered
        )

    def renderWrapperSummary(self) -> List[str]:
        """Render zero-backtick top summary of env/bin/metaxy CLI wrappers."""
        inst = workspace.CliWrapperCatalog
        subdir = self.sanitizeText('metaxy', 32)
        lines = [f"## 1. Installed CLI Wrappers (env/bin/{subdir} & bin/)", ""]
        for name in inst.NAMED_BINARIES:
            primary = inst.PRIMARY_TARGETS.get(name)
            subs = inst.SUBCOMMAND_TARGETS.get(name) or {}
            prepends = inst.SUBCOMMAND_PREPEND_ARGS.get(name) or {}
            parts: List[str] = []
            if primary:
                parts.append(f"default: {primary}")
            if subs:
                routes = [
                    f"{sub}={rel}"
                    + (f" (prepends: {' '.join(prepends[sub])})" if sub in prepends else "")
                    for sub, rel in sorted(subs.items())
                ]
                parts.append("subcommands: " + ", ".join(routes))
            detail = self.sanitizeText(" | ".join(parts) or "none", 0)
            lines.append(f"- **{name}:** {detail}")
        lines.append("")
        return lines

    def _renderWorkspaceAtLevel(
        self,
        root_targets: List[Dict[str, str]],
        inherit_targets: List[Dict[str, str]],
        proj_models: List[Dict[str, Any]],
        detail_level: int,
    ) -> str:
        """Render WORKSPACE_CLI.md at detail_level (0=full, 1=compact, 2=slim)."""
        lines: List[str] = [
            "# MetaClaw Workspace CLI & Make Reference (WORKSPACE_CLI.md)",
            "",
            "Consolidated Zero-CWD CLI and Make target router. See PROJECT/docs/CLI.md for full option text.",
            "",
            *self.renderWrapperSummary(),
            "## 2. Workspace Root & Shared Make Targets",
            "",
        ]
        for item in root_targets:
            k_s = " (pattern)" if item["kind"] == "pattern" else ""
            h_s = f" - {item['help']}" if (detail_level < 2 and item["help"]) else ""
            lines.append(f"- **make {item['target']}**{k_s}{h_s}")
        if inherit_targets:
            shared = ", ".join(t["target"] for t in inherit_targets)
            lines.append(
                f"- **Per-Project Shared (.Makefile.inherit):** make -C PROJECT {{{shared}}}"
            )
        lines.append("")

        for model in proj_models:
            proj = self.sanitizeText(model["project"], 40)
            lines.extend([f"## Project: {proj} ({proj}/docs/CLI.md)", ""])
            if model["make_targets"]:
                t_parts = [
                    f"{t['target']}{'*' if t['kind'] == 'pattern' else ''}"
                    for t in model["make_targets"]
                ]
                lines.extend([f"- **Project Make Targets:** {', '.join(t_parts)}", ""])
            if not model["scripts"]:
                lines.extend(["- **CLI Entrypoints:** None.", ""])
                continue
            for spec in model["scripts"]:
                lines.extend(self._renderScriptBlock(spec, detail_level=detail_level))
        return "\n".join(lines).replace("\x60", "").rstrip() + "\n"

    def renderWorkspaceCli(self, project_names: Optional[Sequence[str]] = None) -> str:
        """Render root WORKSPACE_CLI.md bounded strictly under 35 KB."""
        names = (
            list(project_names)
            if project_names is not None
            else self.discoverFormalProjects()
        )
        root_targets = self.parseMakefileTargets(self.projects_root / "Makefile")
        inherit_targets = self.parseMakefileTargets(self.projects_root / ".Makefile.inherit")
        models = [
            self._collectProjectModel(p)
            for p in names
            if (self.projects_root / p).is_dir()
        ]
        rendered = ""
        for level in (0, 1, 2):
            rendered = self._renderWorkspaceAtLevel(root_targets, inherit_targets, models, level)
            if len(rendered.encode("utf-8")) <= self.MAX_WORKSPACE_CLI_BYTES:
                return rendered
        encoded = rendered.encode("utf-8")[: self.MAX_WORKSPACE_CLI_BYTES - 80]
        clipped = encoded.decode("utf-8", errors="ignore").rsplit("\n", 1)[0]
        return f"{clipped}\n\n- **Truncated:** Inspect PROJECT/docs/CLI.md for remaining details.\n"

    def generateWorkspaceCli(
        self,
        project_names: Optional[Sequence[str]] = None,
        refresh_project_clis: bool = True,
    ) -> Path:
        """Generate per-project docs/CLI.md sheets and root WORKSPACE_CLI.md."""
        names = (
            list(project_names)
            if project_names is not None
            else self.discoverFormalProjects()
        )
        if refresh_project_clis:
            for proj in names:
                if (self.projects_root / proj).is_dir():
                    self.generateProjectCli(proj)
        rendered = self.renderWorkspaceCli(names)
        return self._writeIfChanged(self.projects_root / self.WORKSPACE_CLI_FILENAME, rendered)

    @staticmethod
    def _writeIfChanged(out_path: Path, content: str) -> Path:
        """Atomically write UTF-8 content only when absent or changed on disk."""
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
