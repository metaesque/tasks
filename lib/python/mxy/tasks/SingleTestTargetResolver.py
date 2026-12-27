"""Zero-CWD resolver for single-file/class test targets, -k regex, & PYTHONPATH."""

import ast
import os
import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Pattern, Sequence, Set, Tuple

from .WorkspacePaths import WorkspacePaths


class SingleTestTargetResolver:
    """Resolves CLI project, Test*.py/Test*.js, and bare TestClass test targets."""

    PRIORITY_SIBLINGS: Tuple[str, ...] = ("core", "tasks", "qs", "mail", "audio")
    PY_EXTS: Tuple[str, ...] = (".py",)
    JS_EXTS: Tuple[str, ...] = (".js", ".mjs", ".cjs")
    SKIP_DIRS: Set[str] = {".git", "__pycache__", "node_modules", ".venv", "venv"}

    def __init__(self, projects_root: Path) -> None:
        """Anchor resolver to canonical projects_root without Path.cwd()."""
        self.projects_root: Path = Path(projects_root).expanduser().resolve()
        self._formal_projects: Optional[List[str]] = None
        self._test_index: Optional[List[Dict[str, Any]]] = None

    def discoverProjects(self) -> List[str]:
        """Return cached sorted formal sibling projects under projects_root."""
        if self._formal_projects is None:
            self._formal_projects = WorkspacePaths.discover_formal_projects(
                self.projects_root
            )
        return list(self._formal_projects)

    @classmethod
    def validateKeywordRegex(
        cls, raw_keyword: Optional[str]
    ) -> Optional[Pattern[str]]:
        """Compile optional -k / --keyword REGEX or raise ValueError on bad syntax."""
        text = str(raw_keyword or "").strip()
        if not text:
            return None
        try:
            return re.compile(text)
        except re.error as exc:
            raise ValueError(f"Invalid -k/--keyword regex {text!r}: {exc}") from exc

    @classmethod
    def filterTestCaseNames(
        cls,
        names: Iterable[str],
        keyword_pattern: Optional[str | Pattern[str]],
        class_qualname: str = "",
    ) -> List[str]:
        """Filter unittest method names matching keyword_pattern on name or qualname."""
        if keyword_pattern is None or keyword_pattern == "":
            return list(names)
        compiled = (
            cls.validateKeywordRegex(keyword_pattern)
            if isinstance(keyword_pattern, str)
            else keyword_pattern
        )
        if compiled is None:
            return list(names)
        matched: List[str] = []
        prefix = f"{class_qualname}." if class_qualname else ""
        for name in names:
            full_name = f"{prefix}{name}" if prefix else name
            if compiled.search(name) or compiled.search(full_name):
                matched.append(name)
        return matched

    def buildSiblingPythonpaths(
        self,
        proj: Optional[str] = None,
        extra_paths: Optional[Sequence[str]] = None,
    ) -> List[str]:
        """Build ordered PYTHONPATH entries across target and sibling projects."""
        ordered_projs: List[str] = []
        if proj and proj.strip():
            ordered_projs.append(proj.strip())
        ordered_projs.extend(self.PRIORITY_SIBLINGS)
        ordered_projs.extend(self.discoverProjects())

        resolved_dirs: List[str] = []
        seen: Set[str] = set()
        for slug in ordered_projs:
            lib_py = self.projects_root / slug / "lib" / "python"
            if lib_py.is_symlink() or not lib_py.is_dir():
                continue
            resolved = lib_py.resolve()
            if not resolved.is_relative_to(self.projects_root):
                continue
            key = str(resolved)
            if key not in seen:
                seen.add(key)
                resolved_dirs.append(key)

        for raw_extra in extra_paths or ():
            clean = str(raw_extra or "").strip()
            if clean and clean not in seen:
                seen.add(clean)
                resolved_dirs.append(clean)
        return resolved_dirs

    def buildPythonpathEnv(
        self,
        proj: str,
        base_env: Optional[Mapping[str, str]] = None,
    ) -> Dict[str, str]:
        """Return environment copy with sibling PYTHONPATH configured for proj."""
        env = dict(base_env) if base_env is not None else dict(os.environ)
        existing = [
            p for p in str(env.get("PYTHONPATH") or "").split(os.pathsep) if p.strip()
        ]
        paths = self.buildSiblingPythonpaths(proj=proj, extra_paths=existing)
        if paths:
            env["PYTHONPATH"] = os.pathsep.join(paths)
        return env

    @staticmethod
    def _extractPyTestClassNames(file_path: Path) -> Tuple[str, ...]:
        """Parse top-level Python Test* class names inside file_path via AST."""
        try:
            tree = ast.parse(file_path.read_text(encoding="utf-8", errors="replace"))
        except (OSError, SyntaxError):
            return ()
        names: List[str] = []
        for node in tree.body:
            if isinstance(node, ast.ClassDef) and not node.name.startswith("_"):
                has_test_m = any(
                    isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and m.name.startswith("test")
                    for m in node.body
                )
                if node.name.startswith("Test") or has_test_m:
                    names.append(node.name)
        return tuple(names)

    def _ensureTestIndex(self) -> List[Dict[str, Any]]:
        """Lazily index Test*.py and Test*.js files across formal sibling projects."""
        if self._test_index is not None:
            return self._test_index
        records: List[Dict[str, Any]] = []
        for proj in self.discoverProjects():
            tests_dir = self.projects_root / proj / "tests"
            if tests_dir.is_symlink() or not tests_dir.is_dir():
                continue
            for dirpath, dirnames, filenames in os.walk(
                tests_dir, topdown=True, followlinks=False
            ):
                base = Path(dirpath)
                dirnames[:] = sorted(
                    d
                    for d in dirnames
                    if d not in self.SKIP_DIRS
                    and not d.startswith(".")
                    and not (base / d).is_symlink()
                )
                for fname in sorted(filenames):
                    cand = base / fname
                    if cand.is_symlink() or not fname.startswith("Test"):
                        continue
                    ext = cand.suffix.lower()
                    if ext not in self.PY_EXTS and ext not in self.JS_EXTS:
                        continue
                    resolved = cand.resolve()
                    if not resolved.is_relative_to(self.projects_root):
                        continue
                    records.append(
                        {
                            "project": proj,
                            "path": resolved,
                            "lang": "py" if ext in self.PY_EXTS else "js",
                            "stem": resolved.stem,
                            "name": resolved.name,
                            "rel": resolved.relative_to(self.projects_root).as_posix(),
                            "classes": None,
                        }
                    )
        self._test_index = records
        return records

    def _resolveExplicitPathToken(
        self, path_part: str, cls_selector: Optional[str]
    ) -> List[Tuple[str, str, str]]:
        """Resolve an explicit relative or absolute Test*.py/Test*.js file path."""
        clean = path_part.strip().replace("\\", "/")
        while clean.startswith("./"):
            clean = clean[2:]
        if not clean:
            return []

        raw_p = Path(clean).expanduser()
        candidates: List[Path] = []
        if raw_p.is_absolute():
            candidates.append(raw_p)
        else:
            candidates.append(self.projects_root / clean)
            for proj in self.discoverProjects():
                candidates.append(self.projects_root / proj / clean)

        matches: List[Tuple[str, str, str]] = []
        seen: Set[str] = set()
        for cand in candidates:
            if not cand.is_file():
                continue
            resolved = cand.resolve()
            if not resolved.is_relative_to(self.projects_root):
                continue
            rel_parts = resolved.relative_to(self.projects_root).parts
            if len(rel_parts) < 3 or rel_parts[1] != "tests":
                continue
            ext = resolved.suffix.lower()
            if ext not in self.PY_EXTS and ext not in self.JS_EXTS:
                continue
            proj = rel_parts[0]
            lang = "py" if ext in self.PY_EXTS else "js"
            spec = (
                f"{resolved}::{cls_selector}"
                if (cls_selector and lang == "py")
                else str(resolved)
            )
            if spec not in seen:
                seen.add(spec)
                matches.append((proj, lang, spec))
        return matches

    def _resolveBareClassOrNameToken(
        self, bare_token: str, cls_selector: Optional[str]
    ) -> List[Tuple[str, str, str]]:
        """Resolve a bare TestClass name, filename, or dotted module suffix."""
        token = bare_token.strip().strip("/")
        if not token:
            return []
        records = self._ensureTestIndex()
        hits: List[Tuple[str, str, str]] = []
        seen: Set[str] = set()

        dotted_rel = token.replace(".", "/") if ("." in token and not token.endswith(self.PY_EXTS + self.JS_EXTS)) else ""
        for rec in records:
            matched_cls = cls_selector
            if token in (rec["stem"], rec["name"]):
                pass
            elif dotted_rel and rec["rel"].rsplit(".", 1)[0].endswith(dotted_rel):
                pass
            else:
                continue
            spec = (
                f"{rec['path']}::{matched_cls}"
                if (matched_cls and rec["lang"] == "py")
                else str(rec["path"])
            )
            if spec not in seen:
                seen.add(spec)
                hits.append((rec["project"], rec["lang"], spec))
        if hits:
            return hits

        target_cls = cls_selector or token
        if not target_cls.startswith("Test"):
            return []
        for rec in records:
            if rec["lang"] != "py":
                continue
            if rec["classes"] is None:
                rec["classes"] = self._extractPyTestClassNames(rec["path"])
            if target_cls in rec["classes"]:
                spec = f"{rec['path']}::{target_cls}"
                if spec not in seen:
                    seen.add(spec)
                    hits.append((rec["project"], "py", spec))
        return hits

    @staticmethod
    def _recordProjectHit(
        buckets: Dict[str, Dict[str, Any]],
        order: List[str],
        proj: str,
        proj_root: Path,
        lang: Optional[str] = None,
        target_spec: Optional[str] = None,
    ) -> None:
        """Accumulate full-project or per-language target specs in FIFO project order."""
        if proj not in buckets:
            order.append(proj)
            buckets[proj] = {
                "project": proj,
                "project_root": proj_root,
                "full_project": False,
                "py_targets": [],
                "js_targets": [],
            }
        entry = buckets[proj]
        if lang is None:
            entry["full_project"] = True
            return
        key = "py_targets" if lang == "py" else "js_targets"
        if target_spec and target_spec not in entry[key]:
            entry[key].append(target_spec)

    def resolveTargets(
        self,
        raw_tokens: Optional[Sequence[str]] = None,
        all_projects: bool = False,
    ) -> Dict[str, Any]:
        """Resolve CLI tokens into ordered per-project full or single-test specs."""
        buckets: Dict[str, Dict[str, Any]] = {}
        order: List[str] = []
        unmatched: List[str] = []

        if all_projects:
            for proj in self.discoverProjects():
                self._recordProjectHit(
                    buckets, order, proj, (self.projects_root / proj).resolve()
                )
        else:
            tokens = list(raw_tokens) if raw_tokens else ["tasks"]
            for raw_tok in tokens:
                tok = str(raw_tok or "").strip()
                if not tok:
                    continue
                head, cls_sel = tok.split("::", 1) if "::" in tok else (tok, None)
                clean_head = head.strip().rstrip("/")
                proj_cand = self.projects_root / clean_head
                if (
                    cls_sel is None
                    and "/" not in clean_head
                    and "\\" not in clean_head
                    and not clean_head.startswith(".")
                    and not proj_cand.is_symlink()
                    and proj_cand.is_dir()
                ):
                    self._recordProjectHit(
                        buckets, order, clean_head, proj_cand.resolve()
                    )
                    continue

                resolved_hits = self._resolveExplicitPathToken(clean_head, cls_sel)
                if not resolved_hits:
                    resolved_hits = self._resolveBareClassOrNameToken(clean_head, cls_sel)
                if not resolved_hits:
                    unmatched.append(tok)
                    continue
                for hit_proj, hit_lang, hit_spec in resolved_hits:
                    self._recordProjectHit(
                        buckets,
                        order,
                        hit_proj,
                        (self.projects_root / hit_proj).resolve(),
                        lang=hit_lang,
                        target_spec=hit_spec,
                    )

        specs: List[Dict[str, Any]] = []
        for proj in order:
            b_item = buckets[proj]
            is_full = bool(b_item["full_project"])
            specs.append(
                {
                    "project": proj,
                    "project_root": b_item["project_root"],
                    "full_project": is_full,
                    "only_py_targets": None if is_full else list(b_item["py_targets"]),
                    "only_js_targets": None if is_full else list(b_item["js_targets"]),
                }
            )
        return {
            "ok": bool(specs) and not unmatched,
            "projects": list(order),
            "project_specs": specs,
            "unmatched": unmatched,
        }

    # Snake_case compatibility wrappers for existing todo runner callers.
    discover_projects = discoverProjects
    validate_keyword_regex = validateKeywordRegex
    filter_test_case_names = filterTestCaseNames
    build_sibling_pythonpaths = buildSiblingPythonpaths
    build_pythonpath_env = buildPythonpathEnv
    resolve_targets = resolveTargets
