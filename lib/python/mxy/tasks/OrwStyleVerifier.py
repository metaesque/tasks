"""AST verifier for Python module-only imports, isolation, and Option 1B style."""

import argparse
import ast
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

_TODO_LIB = Path(__file__).resolve().parents[2]
_COMMON_LIB = Path(__file__).resolve().parents[5] / "core" / "lib" / "python"
for _p in (_TODO_LIB, _COMMON_LIB):
    if _p.is_dir() and str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from mxy.core import workspace  # noqa: E402


class OrwStyleVerifier:
    """Verifies wmc module-only imports, project isolation, and Option 1B names."""

    DEFAULT_MAX_CLASS_CHARS = 20
    DEFAULT_MAX_METHOD_CHARS = 18
    PASCAL_RE = re.compile(r"^[A-Z][A-Za-z0-9]*$")
    CAMEL_RE = re.compile(r"^[a-z][A-Za-z0-9]*$")
    ACRONYM_RUN_RE = re.compile(r"[A-Z]{3,}")
    CLASS_TOKEN_RE = re.compile(r"^_?[A-Z][A-Za-z0-9]*$")
    HTTP_HANDLER_RE = re.compile(r"^do_[A-Z][A-Z0-9_]*$")
    STDLIB_EXEMPT_METHODS = frozenset({
        "generic_visit",
        "log_message",
        "log_error",
        "log_request",
        "log_date_time_string",
        "version_string",
        "date_time_string",
        "address_string",
        "handle_one_request",
        "parse_request",
        "handle_starttag",
        "handle_endtag",
        "handle_startendtag",
        "handle_data",
        "handle_entityref",
        "handle_charref",
        "handle_comment",
        "handle_decl",
        "handle_pi",
        "unknown_decl",
    })
    STDLIB_EXEMPT_PREFIXES = ("visit_", "setUp", "tearDown")
    PACKAGE_EXPORTS_MOD = "mxy.core.workspace.PackageExports"
    PRUNED_DIRS = frozenset({
        "__pycache__", "venv", "site-packages",
        "dist-packages", "node_modules", "_legacy_archive",
    })

    def __init__(
        self, projects_root: Path, max_class_chars: int = DEFAULT_MAX_CLASS_CHARS,
        max_method_chars: int = DEFAULT_MAX_METHOD_CHARS,
        option_1b_projects: Optional[Iterable[str]] = None,
        allowed_cross_imports: Optional[Mapping[str, Sequence[str]]] = None,
        strict_lengths: bool = False
    ) -> None:
        """Bind workspace root, Option 1B rules, and opt-in length caps."""
        self.projects_root: Path = Path(projects_root).expanduser().resolve()
        self.max_class_chars: int = int(max_class_chars)
        self.max_method_chars: int = int(max_method_chars)
        self.strict_lengths: bool = bool(strict_lengths)
        self._explicit_1b: Set[str] = {
            str(p).strip() for p in (option_1b_projects or ()) if str(p).strip()
        }
        self._allowed_cross: Dict[str, Set[str]] = {
            str(k).strip(): {str(v).strip() for v in vals if str(v).strip()}
            for k, vals in (allowed_cross_imports or {}).items()
        }
        self._formal_projects: Set[str] = set(
            workspace.BaseWorkspacePaths.discover_formal_projects( self.projects_root )
        )
        self._manifest_cache: Optional[Dict[str, Dict[str, Any]]] = None

    @classmethod
    def is_class_identifier(cls, token: str) -> bool:
        """Return True when token looks like a PascalCase class or module stem."""
        if not token or not cls.CLASS_TOKEN_RE.match(token):
            return False
        return any(ch.islower() for ch in token)

    @classmethod
    def is_pascal_case(cls, name: str) -> bool:
        """Return True when name is strict PascalCase without underscores."""
        if not name or not cls.PASCAL_RE.match(name):
            return False
        return any(ch.islower() for ch in name) or len(name) == 1

    @classmethod
    def is_camel_case(cls, name: str) -> bool:
        """Return True when name is strict camelCase without underscores."""
        return bool(name and cls.CAMEL_RE.match(name))

    @classmethod
    def has_title_case_acronyms(cls, name: str) -> bool:
        """Return True when name avoids 3+ uppercase acronym runs (PDF/JSON)."""
        return not bool(cls.ACRONYM_RUN_RE.search(name or ""))

    @staticmethod
    def _violation(
        code: str, rel_path: str, line: int, symbol: str, message: str
    ) -> Dict[str, Any]:
        """Build a standardized violation record dictionary."""
        return {
            "code": code,
            "rel_path": rel_path,
            "line": line,
            "symbol": symbol,
            "message": message,
        }

    def _is_same_pkg_sibling_import(self, node: ast.ImportFrom, is_test: bool) -> bool:
        """Return True for 'from .Sibling import Sibling' in a lib package."""
        if is_test or node.level != 1 or not node.module or "." in node.module:
            return False
        if not self.is_class_identifier(node.module) or not node.names:
            return False
        return all(alias.name == node.module for alias in node.names)

    def _load_project_manifests(self) -> Dict[str, Dict[str, Any]]:
        """Read and cache per-project project.json dictionaries when present."""
        if self._manifest_cache is not None:
            return self._manifest_cache
        manifests: Dict[str, Dict[str, Any]] = {}
        for proj in sorted(self._formal_projects):
            manifest_path = self.projects_root / proj / "project.json"
            if not manifest_path.is_file():
                continue
            try:
                parsed = json.loads(manifest_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(parsed, dict):
                manifests[proj] = parsed
        self._manifest_cache = manifests
        return manifests

    def load_opted_in_projects(self) -> Set[str]:
        """Return project slugs opted into Option 1B via CLI or project.json."""
        opted = set(self._explicit_1b)
        for proj, data in self._load_project_manifests().items():
            style = data.get("style")
            if bool(data.get("option_1b")) or (
                isinstance(style, dict) and bool(style.get("option_1b"))
            ):
                opted.add(proj)
        return opted

    def is_option_1b_enabled(self, project_name: Optional[str]) -> bool:
        """Return True when Option 1B class and method rules apply to project."""
        if not project_name:
            return False
        return project_name in self.load_opted_in_projects()

    def _infer_owner_and_package(
        self, norm_rel: str
    ) -> Tuple[Optional[str], List[str], bool]:
        """Extract (owner_project, enclosing_wmc_pkg_parts, is_test_file)."""
        parts = [p for p in norm_rel.split("/") if p]
        owner = parts[0] if parts else None
        is_test = (
            "tests" in parts
            or ("lib" not in parts and bool(parts) and parts[-1].startswith("Test") and parts[-1].endswith(".py"))
        )
        pkg_parts: List[str] = []
        for idx in range(len(parts) - 1):
            if parts[idx] in ("lib", "tests") and idx + 2 < len(parts) and parts[idx + 1] == "python":
                raw_pkg = parts[idx + 2 : -1]
                if parts[-1] == "__init__.py":
                    raw_pkg = parts[idx + 2 : -1]
                pkg_parts = list(raw_pkg)
                break
        return owner, pkg_parts, is_test

    def _allowed_targets_for(self, owner_proj: Optional[str]) -> Set[str]:
        """Return allowed wmc.<project> import targets for owner_proj."""
        allowed = {"core"}
        if owner_proj:
            allowed.add(owner_proj)
            allowed.update(self._allowed_cross.get(owner_proj, set()))
            manifest = self._load_project_manifests().get(owner_proj) or {}
            style = manifest.get("style")
            if isinstance(style, dict):
                extra = style.get("allowed_cross_imports") or ()
                if isinstance(extra, list):
                    allowed.update(str(x).strip() for x in extra if str(x).strip())
        return allowed

    @staticmethod
    def _resolve_from_module(
        node: ast.ImportFrom, enclosing_pkg: Sequence[str]
    ) -> Optional[str]:
        """Resolve an ImportFrom target into a dotted module path when possible."""
        if node.level == 0:
            return node.module
        if not enclosing_pkg:
            return node.module
        keep = len(enclosing_pkg) - (node.level - 1)
        if keep <= 0:
            return None
        base = list(enclosing_pkg[:keep])
        if node.module:
            base.extend(seg for seg in node.module.split(".") if seg)
        return ".".join(base)

    def _check_import_nodes(
        self,
        tree: ast.AST,
        norm_rel: str,
        owner_proj: Optional[str],
        enclosing_pkg: Sequence[str],
        is_test: bool = False,
    ) -> List[Dict[str, Any]]:
        """Inspect AST Import and ImportFrom nodes for import and isolation."""
        violations: List[Dict[str, Any]] = []
        is_init = norm_rel.endswith("/__init__.py") or norm_rel == "__init__.py"
        allowed_targets = self._allowed_targets_for(owner_proj)

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    self._inspect_dotted_import(
                        alias.name,
                        node.lineno,
                        norm_rel,
                        owner_proj,
                        allowed_targets,
                        violations,
                    )
            elif isinstance(node, ast.ImportFrom):
                if not is_init and self._is_same_pkg_sibling_import(
                    node, is_test
                ):
                    continue
                full_mod = self._resolve_from_module(node, enclosing_pkg)
                if not full_mod:
                    continue
                self._inspect_from_import(
                    full_mod,
                    node.names,
                    node.lineno,
                    norm_rel,
                    is_init,
                    owner_proj,
                    allowed_targets,
                    violations,
                    enclosing_pkg=enclosing_pkg,
                    is_test=is_test,
                )
        return violations

    def _inspect_dotted_import(
        self,
        dotted: str,
        lineno: int,
        rel_path: str,
        owner_proj: Optional[str],
        allowed_targets: Set[str],
        violations: List[Dict[str, Any]],
    ) -> None:
        """Check 'import wmc...' statements for isolation and class-module bans."""
        segs = [s for s in dotted.split(".") if s]
        if len(segs) < 2 or segs[0] != "mxy":
            return
        target_proj = segs[1]
        if owner_proj and target_proj not in allowed_targets:
            msg = f"{rel_path}:{lineno} imports sibling 'mxy.{target_proj}' from '{owner_proj}'; only mxy.core is shared."
            violations.append(self._violation("CROSS_PROJECT_IMPORT", rel_path, lineno, dotted, msg))
        if any(self.is_class_identifier(s) for s in segs[2:]):
            pkg_parent = ".".join(segs[:-1])
            msg = f"{rel_path}:{lineno} imports class module '{dotted}' directly; import enclosing package '{pkg_parent}' instead."
            violations.append(self._violation("DIRECT_CLASS_IMPORT", rel_path, lineno, dotted, msg))

    def _inspect_from_import(
        self,
        full_mod: str,
        aliases: Sequence[ast.alias],
        lineno: int,
        rel_path: str,
        is_init: bool,
        owner_proj: Optional[str],
        allowed_targets: Set[str],
        violations: List[Dict[str, Any]],
        enclosing_pkg: Sequence[str] = (),
        is_test: bool = False,
    ) -> None:
        """Check 'from wmc... import ...' nodes for isolation and classes."""
        segs = [s for s in full_mod.split(".") if s]
        if not segs or segs[0] != "mxy":
            return
        if len(segs) == 1:
            for alias in aliases:
                tp = alias.name
                if (
                    owner_proj
                    and not tp.startswith("_")
                    and tp != "*"
                    and tp not in allowed_targets
                ):
                    msg = (
                        f"{rel_path}:{lineno} imports sibling 'mxy.{tp}' "
                        f"from '{owner_proj}'; only mxy.core is shared."
                    )
                    violations.append(
                        self._violation(
                            "CROSS_PROJECT_IMPORT",
                            rel_path,
                            lineno,
                            f"mxy.{tp}",
                            msg,
                        )
                    )
            return

        target_proj = segs[1]
        if owner_proj and target_proj not in allowed_targets:
            msg = (
                f"{rel_path}:{lineno} imports sibling 'mxy.{target_proj}' "
                f"from '{owner_proj}'; only mxy.core is shared."
            )
            violations.append(
                self._violation(
                    "CROSS_PROJECT_IMPORT", rel_path, lineno, full_mod, msg
                )
            )

        if (
            is_init
            and full_mod == self.PACKAGE_EXPORTS_MOD
            and all(a.name == "PackageExports" for a in aliases)
        ):
            return
        self._check_from_class_targets(
            full_mod,
            segs,
            aliases,
            lineno,
            rel_path,
            is_init,
            enclosing_pkg,
            is_test,
            violations,
        )

    def _check_from_class_targets(
        self,
        full_mod: str,
        segs: Sequence[str],
        aliases: Sequence[ast.alias],
        lineno: int,
        rel_path: str,
        is_init: bool,
        enclosing_pkg: Sequence[str],
        is_test: bool,
        violations: List[Dict[str, Any]],
    ) -> None:
        """Flag non-local class imports and suggest module or sibling syntax."""
        cls_segs = [s for s in segs[2:] if self.is_class_identifier(s)]
        if cls_segs:
            pkg_segs = [s for s in segs if not self.is_class_identifier(s)]
            same_pkg = (
                not is_test
                and not is_init
                and bool(enclosing_pkg)
                and pkg_segs == list(enclosing_pkg)
            )
            enc = ".".join(pkg_segs[:-1]) if len(pkg_segs) >= 2 else "mxy"
            leaf = pkg_segs[-1] if len(pkg_segs) >= 2 else segs[1]
            hint = (
                f"use 'from .{cls_segs[-1]} import {cls_segs[-1]}' "
                "for same-package siblings"
                if same_pkg
                else f"use 'from {enc} import {leaf}' instead"
            )
            msg = f"{rel_path}:{lineno} imports from class module '{full_mod}'; {hint}."
            violations.append(
                self._violation(
                    "DIRECT_CLASS_IMPORT", rel_path, lineno, full_mod, msg
                )
            )
            return

        same_mod = (
            not is_test
            and not is_init
            and bool(enclosing_pkg)
            and list(segs) == list(enclosing_pkg)
        )
        for alias in aliases:
            if alias.name == "*" or (
                is_init
                and full_mod == "mxy.core.workspace"
                and alias.name == "PackageExports"
            ):
                continue
            if self.is_class_identifier(alias.name):
                enc, leaf = ".".join(segs[:-1]), segs[-1]
                hint = (
                    f"use 'from .{alias.name} import {alias.name}' "
                    "for same-package siblings"
                    if same_mod
                    else f"use 'from {enc} import {leaf}'"
                )
                msg = (
                    f"{rel_path}:{lineno} imports class '{alias.name}' "
                    f"directly from '{full_mod}'; {hint}."
                )
                violations.append(
                    self._violation(
                        "DIRECT_CLASS_IMPORT",
                        rel_path,
                        lineno,
                        f"{full_mod}.{alias.name}",
                        msg,
                    )
                )

    @staticmethod
    def _extract_base_names(cls_node: ast.ClassDef) -> Set[str]:
        """Extract trailing base-class identifiers from a ClassDef header."""
        names: Set[str] = set()
        for base in cls_node.bases:
            if isinstance(base, ast.Name):
                names.add(base.id)
            elif isinstance(base, ast.Attribute):
                names.add(base.attr)
        return names

    def _is_exempt_method_name(
        self, name: str, base_names: Sequence[str] = ()
    ) -> bool:
        """Return True for dunders and Python stdlib protocol method overrides."""
        if name.startswith("__") and name.endswith("__"):
            return True
        if name in self.STDLIB_EXEMPT_METHODS or name.startswith(self.STDLIB_EXEMPT_PREFIXES):
            return True
        if self.HTTP_HANDLER_RE.match(name):
            return True
        if name.startswith("handle_") and any(
            b.endswith(("HTMLParser", "HtmlParser", "ParserBase")) for b in base_names
        ):
            return True
        if name.startswith(("do_", "log_")) and any(
            b.endswith("RequestHandler") for b in base_names
        ):
            return True
        return False

    def _check_option_1b_nodes(
        self, tree: ast.Module, rel_path: str
    ) -> List[Dict[str, Any]]:
        """Check library AST ClassDef and method names against Option 1B."""
        violations: List[Dict[str, Any]] = []
        cls_nodes = [n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)]
        for cls_node in cls_nodes:
            raw_c = cls_node.name
            core_c = (
                raw_c[1:]
                if raw_c.startswith("_") and not raw_c.startswith("__")
                else raw_c
            )
            if not (
                self.is_pascal_case(core_c)
                and self.has_title_case_acronyms(core_c)
            ):
                msg = (
                    f"{rel_path}:{cls_node.lineno} class '{raw_c}' must use "
                    "PascalCase with TitleCase acronyms."
                )
                violations.append(
                    self._violation(
                        "CLASS_NAME_STYLE", rel_path, cls_node.lineno, raw_c, msg
                    )
                )
            if self.strict_lengths and len(core_c) > self.max_class_chars:
                msg = (
                    f"{rel_path}:{cls_node.lineno} class '{raw_c}' is "
                    f"{len(core_c)} chars (max {self.max_class_chars})."
                )
                violations.append(
                    self._violation(
                        "CLASS_NAME_LENGTH", rel_path, cls_node.lineno, raw_c, msg
                    )
                )
            self._check_class_methods(cls_node, raw_c, rel_path, violations)
        return violations

    def _check_class_methods(
        self,
        cls_node: ast.ClassDef,
        raw_cls: str,
        rel_path: str,
        violations: List[Dict[str, Any]],
    ) -> None:
        """Check method identifiers on cls_node for camelCase and TitleCase."""
        base_names = tuple(self._extract_base_names(cls_node))
        for item in cls_node.body:
            if not isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            m_name = item.name
            if self._is_exempt_method_name(m_name, base_names):
                continue
            core_m = m_name[1:] if m_name.startswith("_") else m_name
            sym = f"{raw_cls}.{m_name}"
            if not (self.is_camel_case(core_m) and self.has_title_case_acronyms(core_m)):
                msg = f"{rel_path}:{item.lineno} method '{sym}' must use camelCase with TitleCase acronyms."
                violations.append(self._violation("METHOD_NAME_STYLE", rel_path, item.lineno, sym, msg))
            if self.strict_lengths and len(core_m) > self.max_method_chars:
                msg = f"{rel_path}:{item.lineno} method '{sym}' is {len(core_m)} chars (max {self.max_method_chars})."
                violations.append(self._violation("METHOD_NAME_LENGTH", rel_path, item.lineno, sym, msg))

    def inspect_python_source(
        self,
        rel_path: str,
        source_text: str,
        check_option_1b: Optional[bool] = None,
    ) -> List[Dict[str, Any]]:
        """Inspect Python source_text for import, isolation, and Option 1B."""
        norm_rel = re.sub(
            r"^(?:\./)+", "", str(rel_path).strip().replace("\\", "/")
        )
        try:
            tree = ast.parse(source_text, filename=norm_rel)
        except SyntaxError as exc:
            ln = int(exc.lineno or 1)
            msg = f"{norm_rel}:{ln} SyntaxError: {exc.msg}"
            return [
                self._violation(
                    "PYTHON_SYNTAX_ERROR", norm_rel, ln, norm_rel, msg
                )
            ]

        owner_proj, enclosing_pkg, is_test = self._infer_owner_and_package(
            norm_rel
        )
        violations = self._check_import_nodes(
            tree, norm_rel, owner_proj, enclosing_pkg, is_test=is_test
        )
        eff_1b = (
            self.is_option_1b_enabled(owner_proj)
            if check_option_1b is None
            else bool(check_option_1b)
        )
        parts = [p for p in norm_rel.split("/") if p]
        if eff_1b and not is_test and len(parts) > 1 and parts[1] == "lib":
            violations.extend(self._check_option_1b_nodes(tree, norm_rel))
        return violations

    def verify_file(
        self, file_path: Path, check_option_1b: Optional[bool] = None
    ) -> List[Dict[str, Any]]:
        """Verify one on-disk .py file against OrwStyleVerifier rules."""
        resolved = Path(file_path).expanduser().resolve()
        if resolved.suffix.lower() != ".py" or not resolved.is_file():
            return []
        try:
            rel_path = resolved.relative_to(self.projects_root).as_posix()
        except ValueError:
            rel_path = resolved.name
        source = resolved.read_text(encoding="utf-8", errors="replace")
        return self.inspect_python_source(
            rel_path, source, check_option_1b=check_option_1b
        )

    def _collect_project_py_files(
        self,
        candidates: Sequence[str],
        only_files: Optional[Sequence[Any]] = None,
    ) -> List[Tuple[str, Path]]:
        """Collect sorted non-cache .py files across bin, lib, and tests."""
        cand_set = set(candidates)
        collected: List[Tuple[str, Path]] = []
        if only_files is not None:
            seen: Set[Path] = set()
            for raw_item in only_files:
                raw_str = str(raw_item).strip().replace("\\", "/")
                if not raw_str:
                    continue
                cand_p = Path(raw_str)
                abs_p = (
                    cand_p.resolve()
                    if cand_p.is_absolute()
                    else (self.projects_root / raw_str).resolve()
                )
                if not abs_p.is_file() or abs_p.suffix.lower() != ".py" or abs_p in seen:
                    continue
                try:
                    rel_parts = abs_p.relative_to(self.projects_root).parts
                except ValueError:
                    continue
                pruned = any(
                    p.startswith(".") or p in self.PRUNED_DIRS
                    for p in rel_parts[1 : -1]
                )
                if rel_parts and rel_parts[0] in cand_set and not pruned:
                    seen.add(abs_p)
                    collected.append((rel_parts[0], abs_p))
            return collected

        for proj in candidates:
            proj_root = self.projects_root / proj
            if not proj_root.is_dir():
                continue
            for sub in ("bin", "lib", "tests"):
                sub_dir = proj_root / sub
                if not sub_dir.is_dir() or sub_dir.is_symlink():
                    continue
                stack: List[Path] = [sub_dir]
                found: List[Path] = []
                while stack:
                    for entry in stack.pop().iterdir():
                        if entry.is_symlink():
                            continue
                        if entry.is_dir():
                            if (
                                not entry.name.startswith(".")
                                and entry.name not in self.PRUNED_DIRS
                            ):
                                stack.append(entry)
                        elif entry.suffix.lower() == ".py" and entry.is_file():
                            found.append(entry)
                collected.extend((proj, py_p) for py_p in sorted(found))
        return collected

    def verify_projects(
        self,
        project_names: Optional[Sequence[str]] = None,
        all_projects: bool = False,
        only_files: Optional[Sequence[Any]] = None,
        opted_in_only: bool = False,
    ) -> Dict[str, Any]:
        """Scan Python trees across projects or files for import and style rules."""
        discovered = sorted(self._formal_projects)
        candidates = (
            discovered
            if all_projects or not project_names
            else [str(p).strip() for p in project_names if str(p).strip()]
        )
        if opted_in_only:
            opted = self.load_opted_in_projects()
            for proj, data in self._load_project_manifests().items():
                style = data.get("style")
                if isinstance(style, dict) and bool(style.get("module_imports")):
                    opted.add(proj)
            candidates = [p for p in candidates if p in opted]

        checked_files = 0
        violations: List[Dict[str, Any]] = []
        failed_projects: List[str] = []
        active_files = self._collect_project_py_files(
            candidates, only_files=None if all_projects else only_files
        )
        for proj, py_path in active_files:
            checked_files += 1
            file_violations = self.verify_file(py_path)
            if file_violations:
                violations.extend(file_violations)
                if proj not in failed_projects:
                    failed_projects.append(proj)

        return {
            "ok": not violations,
            "checked_files": checked_files,
            "projects": list(candidates),
            "opted_in_option_1b": sorted(self.load_opted_in_projects()),
            "failed_projects": failed_projects,
            "violations": violations,
        }

    @classmethod
    def format_report(cls, result: Mapping[str, Any]) -> str:
        """Render a concise human- and CI-readable verification report."""
        checked = int(result.get("checked_files") or 0)
        projs = ", ".join(result.get("projects") or ()) or "none"
        if result.get("ok"):
            return f"[OK] OrwStyleVerifier passed across {checked} file(s) ({projs})."
        violations = list(result.get("violations") or ())
        lines = [
            f"[FAIL] OrwStyleVerifier found {len(violations)} violation(s) "
            f"across {checked} file(s):"
        ]
        for item in violations:
            lines.append(f"  - [{item.get('code')}] {item.get('message')}")
        return "\n".join(lines)

    @classmethod
    def run_cli(cls, argv: Optional[Sequence[str]] = None) -> int:
        """Execute OrwStyleVerifier CLI arguments and return POSIX exit code."""
        return main(argv)


def build_parser() -> argparse.ArgumentParser:
    """Build zero-CWD CLI parser for OrwStyleVerifier."""
    parser = argparse.ArgumentParser(
        description="Verify Python module-qualified vs sibling imports, isolation, and Option 1B style."
    )
    parser.add_argument("projects", nargs="*", help="Target project slugs to verify (or pass --all).")
    parser.add_argument("--projects-root", default=None, help="Explicit PROJECTS_ROOT directory.")
    parser.add_argument("--all", action="store_true", dest="all_projects", help="Scan all formal sibling projects.")
    parser.add_argument("--files", default="", help="Comma-separated workspace-relative .py files.")
    parser.add_argument("--option-1b", default="", help="Comma-separated project slugs enforcing Option 1B.")
    parser.add_argument("--opted-in-only", action="store_true", help="Restrict scan to opted-in projects.")
    parser.add_argument("--strict-lengths", action="store_true", help="Enforce <=20c class and <=18c method caps.")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Execute OrwStyleVerifier CLI and return POSIX exit status."""
    args = build_parser().parse_args(argv)
    default_root = Path(__file__).resolve().parents[5]
    root = (
        Path(args.projects_root).expanduser().resolve()
        if args.projects_root
        else default_root
    )
    opt_1b = [
        p.strip() for p in str(args.option_1b or "").split(",") if p.strip()
    ]
    only_files = (
        [f.strip() for f in str(args.files).split(",") if f.strip()]
        if str(args.files or "").strip()
        else None
    )
    verifier = OrwStyleVerifier(
        root,
        option_1b_projects=opt_1b,
        strict_lengths=bool(args.strict_lengths),
    )
    res = verifier.verify_projects(
        project_names=args.projects,
        all_projects=bool(args.all_projects),
        only_files=only_files,
        opted_in_only=bool(args.opted_in_only),
    )
    stream = sys.stdout if res["ok"] else sys.stderr
    print(OrwStyleVerifier.format_report(res), file=stream)
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
