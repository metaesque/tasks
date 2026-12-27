"""Incremental 1:1 mirror and depth-2 reverse-import test impact resolver across Python and JS."""

import ast
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple


class IncrementalTestImpactResolver:
    """Resolves impacted Python and JS unit tests from changed_files with safe full-suite escalation."""

    MAX_REVERSE_IMPORT_DEPTH = 2
    FOUNDATION_FILENAMES = frozenset({
        "__init__.py", "Makefile", ".Makefile.inherit", "manifest.json", "package.json", "vendor_targets.json",
    })
    RUNNER_FILENAMES = frozenset({
        "run_tests.py", "SeatbeltTestRunner.py", "ProjectTestShardRunner.py", "IncrementalTestImpactResolver.py",
    })
    GENERIC_JSON_STEMS = frozenset({
        "catalog", "config", "data", "default", "defaults", "fixture", "index",
        "info", "input", "main", "manifest", "output", "package", "sample",
        "schema", "settings", "state", "status", "summary", "test",
    })
    PY_DEF_OR_ASSIGN_RE = re.compile(
        r"^[ \t]*(?:async[ \t]+)?def[ \t]+([A-Za-z_]\w*)[ \t]*\(|^[ \t]*([A-Z][A-Z0-9_]{3,})[ \t]*=",
        re.MULTILINE,
    )
    JS_HELPER_DEF_RE = re.compile(
        r"^[ \t]*(?:static[ \t]+)?(?:get[ \t]+|async[ \t]+)?([A-Za-z_$][\w$]{3,})[ \t]*(?:\(|=)",
        re.MULTILINE,
    )
    JS_IMPORT_RE = re.compile(
        r"""(?:import\s+(?:[^'"]*?\s+from\s+)?|export\s+[^'"]*?\s+from\s+|import\s*\()\s*['"]([^'"]+)['"]""",
        re.MULTILINE,
    )
    PY_FALLBACK_IMPORT_RE = re.compile(
        r"^\s*(?:from\s+([A-Za-z0-9_.]+)\s+import\s+([A-Za-z0-9_.,\s*]+)|import\s+([A-Za-z0-9_.,\s]+))",
        re.MULTILINE,
    )

    def __init__(self, projects_root: Path) -> None:
        """Bind resolved workspace projects_root without Path.cwd()."""
        self.projects_root: Path = Path(projects_root).expanduser().resolve()
        self._graph_cache: Dict[str, Dict[str, Any]] = {}

    @classmethod
    def is_foundation_file(cls, rel_path: str) -> bool:
        """Return True when rel_path requires full-suite escalation."""
        clean = str(rel_path or "").strip().replace("\\", "/").lstrip("./")
        if not clean or "/" not in clean:
            return True
        p_obj = Path(clean)
        leaf, stem, sfx = p_obj.name, p_obj.stem, p_obj.suffix.lower()
        if leaf in cls.FOUNDATION_FILENAMES or leaf in cls.RUNNER_FILENAMES:
            return True
        if clean.startswith("config/"):
            return sfx != ".json"
        if sfx == ".json":
            return False
        return not stem.startswith("Test") and ("WorkspacePaths" in stem or "Config" in stem)

    def resolve_mirror_test(self, rel_path: str) -> Optional[str]:
        """Return existing 1:1 s/lib/tests/ TestClass mirror path for rel_path, or None."""
        norm = self._normalize_rel(rel_path)
        parts = norm.split("/") if norm else []
        if len(parts) < 4 or parts[1] != "lib" or parts[2] not in ("python", "javascript"):
            return None
        leaf = parts[-1]
        if leaf.startswith(("_", "Test")):
            return None
        mirror_rel = "/".join([parts[0], "tests", *parts[2 : -1], f"Test{leaf}"])
        return mirror_rel if (self.projects_root / mirror_rel).is_file() else None

    def resolve(
        self, changed_files: Optional[Sequence[str | Path]], target_projects: Sequence[str],
    ) -> Dict[str, Any]:
        """Resolve per-project incremental test lists or full-suite escalations for target_projects."""
        projs = [str(p).strip() for p in (target_projects or ()) if str(p).strip()]
        norm_changed = list(
            dict.fromkeys(p for p in (self._normalize_rel(r) for r in (changed_files or ())) if p)
        )
        per_project: Dict[str, Dict[str, Any]] = {}
        only_by_proj: Dict[str, List[str]] = {}
        if not norm_changed:
            for proj in projs:
                per_project[proj] = self._full_entry("no_changed_files")
            return {"mode": "full", "projects": per_project, "only_test_files_by_project": only_by_proj}

        global_foundation = any(
            self.is_foundation_file(c) and ("/" not in c or c.startswith(("config/", "core/")))
            for c in norm_changed
        )
        for proj in projs:
            if global_foundation or any(
                c.startswith(f"{proj}/") and self.is_foundation_file(c) for c in norm_changed
            ):
                per_project[proj] = self._full_entry("foundation_file_changed")
                continue
            impact = self._resolve_project_impact(proj, norm_changed)
            per_project[proj] = impact
            if impact["mode"] == "incremental":
                only_by_proj[proj] = list(impact["only_test_files"])

        overall_mode = "incremental" if only_by_proj else "full"
        return {"mode": overall_mode, "projects": per_project, "only_test_files_by_project": only_by_proj}

    def stage_env_filter(
        self, changed_files: Optional[Sequence[str | Path]], target_projects: Sequence[str],
        tmp_dir: Path, env: Dict[str, str],
    ) -> str:
        """Resolve test impact and write tmp_dir/wmc_only_tests.json into env when incremental."""
        plan = self.resolve(changed_files, target_projects)
        only_map = plan.get("only_test_files_by_project") or {}
        if plan["mode"] == "incremental" and only_map:
            manifest_path = Path(tmp_dir).resolve() / "wmc_only_tests.json"
            manifest_path.write_text(json.dumps(only_map, indent=2) + "\n", encoding="utf-8")
            env["WMC_ONLY_TESTS_JSON"] = str(manifest_path)
            return "incremental"
        env.pop("WMC_ONLY_TESTS_JSON", None)
        return "full"

    def get_project_tests(self, proj: str) -> List[Dict[str, Any]]:
        """Return cached Test*.py and Test*.js descriptors for proj."""
        return list(self._get_project_graph(proj).get("tests") or [])

    def _normalize_rel(self, raw_path: str | Path) -> Optional[str]:
        raw_s = str(raw_path or "").strip().replace("\\", "/")
        if not raw_s:
            return None
        cand = Path(raw_s)
        if cand.is_absolute():
            try:
                return cand.resolve().relative_to(self.projects_root).as_posix()
            except ValueError:
                return None
        parts = [seg for seg in raw_s.lstrip("./").split("/") if seg and seg != "."]
        return "/".join(parts) if parts and ".." not in parts else None

    @staticmethod
    def _full_entry(reason: str) -> Dict[str, Any]:
        return {"mode": "full", "reason": reason, "py_tests": [], "js_tests": [], "only_test_files": []}

    @classmethod
    def _extract_py_imports(cls, source_text: str, current_dotted: str = "") -> Set[str]:
        imports: Set[str] = set()
        pkg_parts = current_dotted.split(".")[ : -1] if current_dotted else []
        try:
            tree = ast.parse(source_text)
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    imports.update(a.name for a in node.names if a.name)
                elif isinstance(node, ast.ImportFrom):
                    base_parts = pkg_parts[ : max(0, len(pkg_parts) - (node.level - 1))] if node.level > 0 else []
                    mod_str = ".".join([*base_parts, *([node.module] if node.module else [])])
                    if mod_str:
                        imports.add(mod_str)
                    imports.update(
                        f"{mod_str}.{a.name}" if mod_str else a.name
                        for a in node.names if a.name and a.name != "*"
                    )
            return imports
        except SyntaxError:
            for m in cls.PY_FALLBACK_IMPORT_RE.finditer(source_text):
                if m.group(1):
                    imports.add(m.group(1).strip())
                elif m.group(3):
                    imports.update(p.strip().split()[0] for p in m.group(3).split(",") if p.strip())
            return imports

    @classmethod
    def _extract_js_imports(cls, file_path: Path, source_text: str, projects_root: Path) -> Set[str]:
        resolved: Set[str] = set()
        for m in cls.JS_IMPORT_RE.finditer(source_text):
            spec = m.group(1).strip()
            if not spec.startswith("."):
                continue
            raw_cand = (file_path.parent / spec).resolve()
            for cand in (raw_cand, Path(f"{raw_cand}.js"), Path(f"{raw_cand}.mjs")):
                try:
                    rel = cand.relative_to(projects_root).as_posix()
                except ValueError:
                    continue
                resolved.add(rel)
                if "/lib/javascript/mxy/core/" in rel and not rel.startswith("core/"):
                    sub = rel.split("/lib/javascript/mxy/core/", 1)[1]
                    resolved.add(f"core/lib/javascript/mxy/core/{sub}")
                break
        return resolved

    def _get_project_graph(self, proj: str) -> Dict[str, Any]:
        if proj in self._graph_cache:
            return self._graph_cache[proj]
        proj_root = self.projects_root / proj
        lib_py_dir, lib_js_dir = proj_root / "lib" / "python", proj_root / "lib" / "javascript"
        py_mod_to_rel: Dict[str, str] = {}
        py_imports_by_mod: Dict[str, Set[str]] = {}
        py_src_by_mod: Dict[str, str] = {}
        if lib_py_dir.is_dir():
            for p in sorted(lib_py_dir.rglob("*.py")):
                if p.name == "__init__.py":
                    continue
                rp = p.resolve()
                rel = rp.relative_to(self.projects_root).as_posix()
                dotted = ".".join(rp.relative_to(lib_py_dir.resolve()).with_suffix("").parts)
                src = rp.read_text(encoding="utf-8", errors="replace")
                py_mod_to_rel[dotted] = rel
                py_src_by_mod[dotted] = src
                py_imports_by_mod[dotted] = self._extract_py_imports(src, dotted)

        js_imports_by_rel: Dict[str, Set[str]] = {}
        js_src_by_rel: Dict[str, str] = {}
        if lib_js_dir.is_dir():
            for p in sorted(lib_js_dir.rglob("*.js")):
                rp = p.resolve()
                rel = rp.relative_to(self.projects_root).as_posix()
                src = rp.read_text(encoding="utf-8", errors="replace")
                js_src_by_rel[rel] = src
                js_imports_by_rel[rel] = self._extract_js_imports(rp, src, self.projects_root)

        tests: List[Dict[str, Any]] = []
        for kind, sub_dir, pat in (("py", proj_root / "tests" / "python", "Test*.py"), ("js", proj_root / "tests" / "javascript", "Test*.js")):
            if not sub_dir.is_dir():
                continue
            for tp in sorted(sub_dir.rglob(pat)):
                rtp = tp.resolve()
                src = rtp.read_text(encoding="utf-8", errors="replace")
                tests.append({
                    "kind": kind, "rel": rtp.relative_to(self.projects_root).as_posix(), "src": src,
                    "norm_stem": re.sub(r"[^a-z0-9]", "", rtp.stem[4:].lower()),
                    "py_imports": self._extract_py_imports(src) if kind == "py" else set(),
                    "js_imports": self._extract_js_imports(rtp, src, self.projects_root) if kind == "js" else set(),
                })

        graph = {
            "py_mod_to_rel": py_mod_to_rel, "py_imports": py_imports_by_mod, "py_src": py_src_by_mod,
            "js_imports": js_imports_by_rel, "js_src": js_src_by_rel, "tests": tests,
        }
        self._graph_cache[proj] = graph
        return graph

    @classmethod
    def _extract_source_json_helpers(cls, src: str, leaf: str, is_py: bool) -> Set[str]:
        helpers: Set[str] = set()
        if leaf not in src:
            return helpers
        if is_py:
            try:
                tree = ast.parse(src)
                lines = src.splitlines()
                for node in ast.walk(tree):
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not node.name.startswith("__"):
                        end_ln = getattr(node, "end_lineno", node.lineno) or node.lineno
                        if leaf in "\n".join(lines[node.lineno - 1 : end_ln]):
                            helpers.add(node.name)
                return helpers
            except SyntaxError:
                pass
        hdr_re = cls.PY_DEF_OR_ASSIGN_RE if is_py else cls.JS_HELPER_DEF_RE
        cur_name = ""
        for ln in src.splitlines():
            m = hdr_re.match(ln)
            if m:
                cur_name = m.group(1) or (m.group(2) if is_py else "") or ""
            if cur_name and leaf in ln:
                helpers.add(cur_name)
        return helpers

    def _build_json_matcher(self, proj: str, graph: Dict[str, Any], rel: str) -> Tuple[List[str], Optional[re.Pattern[str]]]:
        p_obj = Path(rel)
        leaf, stem = p_obj.name, p_obj.stem
        sub_rel = rel.split("/", 1)[1] if "/" in rel else rel
        parts = p_obj.parts
        tail_two = "/".join(parts[-2:]) if len(parts) >= 3 else sub_rel
        literals = list(dict.fromkeys(s for s in (rel, sub_rel, tail_two, leaf) if len(s) >= 4))

        snake = re.sub(r"[^A-Za-z0-9]+", "_", stem).strip("_").lower()
        word_tokens: Set[str] = set()
        if len(stem) >= 4 and stem.lower() not in self.GENERIC_JSON_STEMS:
            word_tokens.add(stem)
        if len(snake) >= 4:
            for suf in ("_path", "_file", "_json"):
                cand = f"{snake}{suf}"
                word_tokens.add(cand)
                segs = cand.split("_")
                word_tokens.add(segs[0] + "".join(w.capitalize() for w in segs[1:]))
            if len(parts) >= 3:
                parent_s = re.sub(r"[^A-Za-z0-9]+", "_", parts[-2]).strip("_").lower()
                if len(parent_s) >= 3 and parent_s not in ("data", "config", "lib", "ext", proj.lower()):
                    p_cand = f"{parent_s}_{snake}_path"
                    word_tokens.add(p_cand)
                    p_segs = p_cand.split("_")
                    word_tokens.add(p_segs[0] + "".join(w.capitalize() for w in p_segs[1:]))

        for src in graph["py_src"].values():
            word_tokens.update(self._extract_source_json_helpers(src, leaf, True))
        for src in graph["js_src"].values():
            word_tokens.update(self._extract_source_json_helpers(src, leaf, False))
        bin_dir = self.projects_root / proj / "bin"
        if bin_dir.is_dir():
            for bp in sorted(bin_dir.glob("*.py")):
                txt = bp.read_text(encoding="utf-8", errors="replace")
                if leaf in txt:
                    word_tokens.add(bp.name)
        tok_re = re.compile(r"\b(?:" + "|".join(re.escape(t) for t in sorted(word_tokens)) + r")\b") if word_tokens else None
        return literals, tok_re

    @staticmethod
    def _buildBinScriptRef(proj: str, rel: str) -> Tuple[str, str, str, str]:
        """Build (sub_rel, leaf, full_stem, stripped_stem) for a bin/ or ext/ script."""
        sub_rel = rel.split("/", 1)[1] if "/" in rel else rel
        p_obj = Path(rel)
        full_st = re.sub(r"[^a-z0-9]", "", p_obj.stem.lower())
        proj_st = re.sub(r"[^a-z0-9]", "", proj.lower())
        stripped = full_st
        if proj_st and stripped.startswith(proj_st) and len(stripped) > len(proj_st) + 2:
            stripped = stripped[len(proj_st) :]
        elif proj_st and stripped.endswith(proj_st) and len(stripped) > len(proj_st) + 2:
            stripped = stripped[: -len(proj_st)]
        if stripped.endswith("cli") and len(stripped) > 6:
            stripped = stripped[:-3]
        return sub_rel, p_obj.name, full_st, stripped

    @staticmethod
    def _matchesScriptRef(
        t_info: Dict[str, Any],
        script_refs: Sequence[Tuple[str, str, str, str]],
        include_cli_smoke: bool,
    ) -> bool:
        """Return True if t_info matches an edited bin/ext script or CLI smoke suite."""
        t_leaf = Path(t_info["rel"]).name
        if include_cli_smoke and t_leaf == "TestCliEntrypointsSmoke.py":
            return True
        if not script_refs:
            return False
        t_src, t_stem = t_info["src"], t_info["norm_stem"]
        is_cli_suite = t_leaf.startswith("Test") and t_stem.endswith("cli")
        for sub_r, leaf_n, full_st, strip_st in script_refs:
            if sub_r in t_src or leaf_n in t_src:
                return True
            if len(full_st) >= 4 and full_st in t_stem:
                return True
            if is_cli_suite and (
                t_stem == "cli"
                or (len(strip_st) >= 4 and strip_st in t_stem)
            ):
                return True
        return False

    def _resolve_project_impact(self, proj: str, norm_changed: Sequence[str]) -> Dict[str, Any]:
        graph = self._get_project_graph(proj)
        matched_py, matched_js, py_seeds, js_seeds = set(), set(), set(), set()
        script_refs: List[Tuple[str, str, str, str]] = []
        json_matchers: List[Tuple[List[str], Optional[re.Pattern[str]], str]] = []
        any_formal_bin_edit = any(
            len(r.split("/")) == 3
            and r.split("/")[1] == "bin"
            and r.endswith((".py", ".js", ".mjs"))
            for r in norm_changed
        )

        for rel in norm_changed:
            if rel.startswith(f"{proj}/tests/") and Path(rel).name.startswith("Test") and (self.projects_root / rel).is_file():
                (matched_py if rel.endswith(".py") else matched_js).add(rel)
            if (rel.startswith(f"{proj}/lib/python/") or rel.startswith("core/lib/python/")) and rel.endswith(".py"):
                py_seeds.add(rel.split("/lib/python/", 1)[1][:-3].replace("/", "."))
            if (rel.startswith(f"{proj}/lib/javascript/") or rel.startswith("core/lib/javascript/")) and rel.endswith((".js", ".mjs")):
                js_seeds.add(rel)
                if rel.startswith("core/lib/javascript/mxy/core/"):
                    js_seeds.add(f"{proj}/lib/javascript/mxy/core/{rel.split('core/lib/javascript/mxy/core/', 1)[1]}")
            if rel.startswith((f"{proj}/bin/", f"{proj}/ext/", "core/bin/")):
                script_refs.append(self._buildBinScriptRef(proj, rel))
            if rel.endswith(".json") and rel.startswith((f"{proj}/", "config/", "core/")):
                lits, tok_re = self._build_json_matcher(proj, graph, rel)
                json_matchers.append((lits, tok_re, re.sub(r"[^a-z0-9]", "", Path(rel).stem.lower())))

        for mod_name, src in (graph["py_src"].items() if json_matchers else ()):
            if not self.is_foundation_file(graph["py_mod_to_rel"].get(mod_name, "")) and any(
                any(lit in src for lit in lits) or bool(t_re and t_re.search(src)) for lits, t_re, _st in json_matchers
            ):
                py_seeds.add(mod_name)
        for js_rel, src in (graph["js_src"].items() if json_matchers else ()):
            if not self.is_foundation_file(js_rel) and any(
                any(lit in src for lit in lits) or bool(t_re and t_re.search(src)) for lits, t_re, _st in json_matchers
            ):
                js_seeds.add(js_rel)

        impacted_py, impacted_js = set(py_seeds), set(js_seeds)
        for _ in range(self.MAX_REVERSE_IMPORT_DEPTH):
            next_py = {m for m, imps in graph["py_imports"].items() if imps & impacted_py}
            next_js = {r for r, imps in graph["js_imports"].items() if imps & impacted_js}
            impacted_py.update(next_py)
            impacted_js.update(next_js)

        for mod_name in impacted_py:
            mirror = self.resolve_mirror_test(graph["py_mod_to_rel"].get(mod_name, ""))
            if mirror:
                matched_py.add(mirror)
        for js_rel in impacted_js:
            mirror = self.resolve_mirror_test(js_rel) if js_rel.startswith(f"{proj}/") else None
            if mirror:
                matched_js.add(mirror)

        for t_info in graph["tests"]:
            t_src, t_stem = t_info["src"], t_info["norm_stem"]
            hit = (
                bool((t_info["py_imports"] & impacted_py) or (t_info["js_imports"] & impacted_js))
                or self._matchesScriptRef(t_info, script_refs, any_formal_bin_edit)
                or any(
                    any(lit in t_src for lit in lits)
                    or bool(t_re and t_re.search(t_src))
                    or (len(jst) >= 5 and jst not in self.GENERIC_JSON_STEMS and jst in t_stem)
                    for lits, t_re, jst in json_matchers
                )
            )
            if hit:
                (matched_py if t_info["kind"] == "py" else matched_js).add(t_info["rel"])

        py_sorted, js_sorted = sorted(matched_py), sorted(matched_js)
        combined = [*py_sorted, *js_sorted]
        if not combined:
            return self._full_entry("zero_matching_tests")
        return {
            "mode": "incremental", "reason": "resolved_dependents",
            "py_tests": py_sorted, "js_tests": js_sorted, "only_test_files": combined,
        }
