"""Candidate-delta AST verifier rejecting zero-assertion no-op test methods."""

import ast
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from mxy.tasks.SymbolPatchApplier import SymbolPatchApplier


class TestMethodAnchorVerifier:
    """Inspects added or modified test methods and rejects zero-assertion stubs."""

    VIOLATION_CODE = "NOOP_TEST_METHOD"
    MULTI_METHOD_CODE = "MULTI_METHOD_TEST_NAME"
    BAD_SUFFIX_CODE = "SINGLE_SUT_SUFFIX_INVALID"
    MAX_SUFFIX_CHARS = 12
    _CAMEL_BOUNDARY_RE = re.compile(r"([a-z0-9])([A-Z])")
    _ACRONYM_BOUNDARY_RE = re.compile(r"([A-Z]+)([A-Z][a-z])")
    ZERO_ARG_MOCK_ASSERTS = frozenset(
        {
            "assert_called",
            "assert_called_once",
            "assert_not_called",
            "assert_awaited",
            "assert_awaited_once",
            "assert_not_awaited",
        }
    )
    CONTEXT_ASSERT_NAMES = frozenset(
        {
            "assertRaises",
            "assertRaisesRegex",
            "assertWarns",
            "assertWarnsRegex",
            "assertLogs",
            "assertNoLogs",
            "raises",
        }
    )
    _JS_EMPTY_BODY_RE = re.compile(
        r"=>\s*\{\s*(?://[^\n]*\s*|/\*[\s\S]*?\*/\s*)*\}\s*\)?\s*;?\s*$"
        r"|function\s*[A-Za-z0-9_$]*\s*\([^)]*\)\s*\{\s*(?://[^\n]*\s*|/\*[\s\S]*?\*/\s*)*\}\s*\)?\s*;?\s*$"
    )

    @classmethod
    def is_test_file_path(cls, rel_path: str) -> bool:
        """Return True when rel_path points inside a test tree rather than lib/ext."""
        clean = str(rel_path or "").strip().replace("\\", "/").lstrip("./")
        if not clean:
            return False
        wrapped = f"/{clean}"
        if "/lib/" in wrapped or "/ext/" in wrapped or "/bin/" in wrapped:
            return False
        if "/tests/" in wrapped or clean.startswith("tests/"):
            return True
        leaf = Path(clean).name
        return leaf.startswith("Test") or leaf.endswith(("_test.py", ".test.js"))

    @classmethod
    def _resolve_projects_root(cls, projects_root: Optional[Path] = None) -> Path:
        """Return explicit projects_root or inferred workspace root path."""
        if projects_root is not None:
            return Path(projects_root).resolve()
        return Path(__file__).resolve().parents[5]

    @classmethod
    def _camel_to_snake(cls, name: str) -> str:
        """Convert camelCase or PascalCase identifier to lowercase snake_case."""
        step1 = cls._ACRONYM_BOUNDARY_RE.sub(r"\1_\2", name)
        return cls._CAMEL_BOUNDARY_RE.sub(r"\1_\2", step1).lower()

    @classmethod
    def is_single_sut_enabled(
        cls,
        rel_path: str,
        projects_root: Optional[Path] = None,
        single_sut_tests: Optional[bool] = None,
    ) -> bool:
        """Return True when single-SUT mode is forced or enabled in project.json."""
        if single_sut_tests is not None:
            return bool(single_sut_tests)
        clean = str(rel_path or "").strip().replace("\\", "/").lstrip("./")
        if "/" not in clean:
            return False
        proj = clean.split("/", 1)[0]
        manifest = cls._resolve_projects_root(projects_root) / proj / "project.json"
        if not manifest.is_file():
            return False
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return False
        if not isinstance(data, Mapping):
            return False
        if data.get("single_sut_tests") is True:
            return True
        style = data.get("style")
        return isinstance(style, Mapping) and style.get("single_sut_tests") is True

    @classmethod
    def resolve_sut_mirror_path(
        cls,
        rel_path: str,
        projects_root: Optional[Path] = None,
    ) -> Optional[Path]:
        """Resolve existing 1:1 lib/ SUT mirror .py path for a Test*.py file."""
        clean = str(rel_path or "").strip().replace("\\", "/").lstrip("./")
        if not clean.endswith(".py"):
            return None
        if "/tests/" in f"/{clean}":
            swapped = clean.replace("/tests/", "/lib/", 1)
            if clean.startswith("tests/"):
                swapped = "lib/" + clean[len("tests/") :]
        else:
            return None
        mirror_rel = Path(swapped)
        leaf = mirror_rel.name
        if not (leaf.startswith("Test") and len(leaf) > 7):
            return None
        sut_path = cls._resolve_projects_root(projects_root) / mirror_rel.with_name(
            leaf[4:]
        )
        return sut_path if sut_path.is_file() else None

    @classmethod
    def extract_sut_method_names(cls, sut_source: str) -> Set[str]:
        """Extract public method and function names (exact and snake_case)."""
        try:
            tree = ast.parse(sut_source)
        except SyntaxError:
            return set()
        names: Set[str] = set()
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if not node.name.startswith("_"):
                    names.add(node.name)
                    names.add(cls._camel_to_snake(node.name))
            elif isinstance(node, ast.ClassDef) and not node.name.startswith("_"):
                for item in node.body:
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        if not item.name.startswith("_"):
                            names.add(item.name)
                            names.add(cls._camel_to_snake(item.name))
        return names

    @classmethod
    def _resolve_sut_anchors(
        cls,
        rel_path: str,
        projects_root: Optional[Path] = None,
        sut_methods: Optional[Sequence[str]] = None,
    ) -> List[str]:
        """Build descending-length anchor list from explicit names or 1:1 SUT."""
        raw_names: Set[str] = set()
        if sut_methods is not None:
            for raw in sut_methods:
                tok = str(raw or "").strip()
                if tok and not tok.startswith("_"):
                    raw_names.add(tok)
                    raw_names.add(cls._camel_to_snake(tok))
        else:
            mirror = cls.resolve_sut_mirror_path(rel_path, projects_root=projects_root)
            if mirror is not None:
                try:
                    raw_names = cls.extract_sut_method_names(
                        mirror.read_text(encoding="utf-8", errors="replace")
                    )
                except OSError:
                    raw_names = set()
        return sorted(raw_names, key=len, reverse=True)

    @classmethod
    def _inspect_single_sut_name(
        cls,
        rel_path: str,
        line: int,
        symbol: str,
        method_name: str,
        anchors: Sequence[str],
    ) -> Optional[Dict[str, Any]]:
        """Validate single-SUT naming (_and_ ban and <= 12-char 1-word suffix)."""
        if method_name.startswith("test_flow_"):
            return None
        if "_and_" in method_name.lower():
            return cls._build_violation(
                rel_path,
                line,
                symbol,
                code=cls.MULTI_METHOD_CODE,
                message=(
                    f"Test {symbol} in {rel_path}:{line} combines methods via '_and_'; "
                    "split into single-method 'test_<method>' / 'test_<method>_<1word>' "
                    "tests or route multi-step call-graph tests to 'test_flow_<scenario>'."
                ),
            )
        if not method_name.startswith("test_") or not anchors:
            return None
        stem = method_name[5:]
        stem_low = stem.lower()
        for anchor in anchors:
            anc_low = anchor.lower()
            if stem_low == anc_low:
                return None
            prefix = f"{anc_low}_"
            if stem_low.startswith(prefix):
                suffix = stem[len(anchor) + 1 :]
                if (
                    suffix
                    and "_" not in suffix
                    and suffix.isalnum()
                    and len(suffix) <= cls.MAX_SUFFIX_CHARS
                ):
                    return None
                return cls._build_violation(
                    rel_path,
                    line,
                    symbol,
                    code=cls.BAD_SUFFIX_CODE,
                    message=(
                        f"Test {symbol} in {rel_path}:{line} has invalid suffix "
                        f"{suffix!r} after 'test_{anchor}_'; use 'test_{anchor}' "
                        f"when unique or a single <= {cls.MAX_SUFFIX_CHARS}-char word "
                        f"('test_{anchor}_<1word>')."
                    ),
                )
        return None

    @staticmethod
    def _collect_py_test_items(
        tree: ast.Module,
    ) -> List[Tuple[str, str, ast.AST, Dict[str, ast.AST]]]:
        """Collect (qual_name, method_name, ast_node, helpers) for Python tests."""
        mod_helpers: Dict[str, ast.AST] = {
            n.name: n
            for n in tree.body
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
            and not (n.name == "test" or n.name.startswith("test_"))
        }
        items: List[Tuple[str, str, ast.AST, Dict[str, ast.AST]]] = []
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if node.name == "test" or node.name.startswith("test_"):
                    items.append((node.name, node.name, node, mod_helpers))
            elif isinstance(node, ast.ClassDef):
                cls_helpers = dict(mod_helpers)
                for item in node.body:
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        if not (item.name == "test" or item.name.startswith("test_")):
                            cls_helpers[f"self.{item.name}"] = item
                for item in node.body:
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        if item.name == "test" or item.name.startswith("test_"):
                            items.append(
                                (f"{node.name}.{item.name}", item.name, item, cls_helpers)
                            )
        return items

    @classmethod
    def _is_constant_expr(cls, node: ast.AST) -> bool:
        """Return True when node is a compile-time constant or container of constants."""
        if isinstance(node, ast.Constant):
            return True
        if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
            return all(cls._is_constant_expr(el) for el in node.elts)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub, ast.Not)):
            return cls._is_constant_expr(node.operand)
        return False

    @classmethod
    def _is_meaningful_assert_stmt(cls, node: ast.Assert) -> bool:
        """Return False for constant tautologies like assert True or assert 1 == 1."""
        test_expr = node.test
        if cls._is_constant_expr(test_expr):
            if isinstance(test_expr, ast.Constant) and not bool(test_expr.value):
                return True
            return False
        if isinstance(test_expr, ast.Compare):
            operands = [test_expr.left, *test_expr.comparators]
            if all(cls._is_constant_expr(op) for op in operands):
                return False
        return True

    @classmethod
    def _classify_call_assertion(
        cls,
        call_node: ast.Call,
        helper_nodes: Mapping[str, ast.AST],
        visited: Set[str],
    ) -> bool:
        """Return True when call_node invokes a real assertion or verified helper."""
        func = call_node.func
        attr = ""
        recv = ""
        if isinstance(func, ast.Attribute):
            attr = func.attr
            if isinstance(func.value, ast.Name):
                recv = func.value.id
        elif isinstance(func, ast.Name):
            attr = func.id

        if not attr:
            return False
        if attr in ("fail", "failIf", "failUnless") or attr in cls.CONTEXT_ASSERT_NAMES:
            return True
        if attr in cls.ZERO_ARG_MOCK_ASSERTS:
            return True
        if attr.startswith("assert"):
            value_args = [
                *call_node.args,
                *(kw.value for kw in call_node.keywords if kw.arg not in ("msg", None)),
            ]
            if not value_args:
                return False
            return not all(cls._is_constant_expr(arg) for arg in value_args)

        helper_targets: List[str] = []
        if recv in ("self", "cls"):
            helper_targets.append(f"self.{attr}")
        if not recv:
            helper_targets.append(attr)
        for target_key in helper_targets:
            helper_fn = helper_nodes.get(target_key)
            if helper_fn is not None and target_key not in visited:
                if cls._scan_ast_assertions(helper_fn, helper_nodes, visited | {target_key}):
                    return True
        return False

    @classmethod
    def _scan_ast_assertions(
        cls,
        fn_node: ast.AST,
        helper_nodes: Mapping[str, ast.AST],
        visited: Set[str],
    ) -> bool:
        """Walk fn_node statements and expressions for at least one real assertion."""
        for sub in ast.walk(fn_node):
            if isinstance(sub, ast.Assert) and cls._is_meaningful_assert_stmt(sub):
                return True
            if isinstance(sub, ast.Call) and cls._classify_call_assertion(
                sub, helper_nodes, visited
            ):
                return True
        return False

    @classmethod
    def has_meaningful_assertion(
        cls,
        fn_node: ast.AST,
        helper_nodes: Optional[Mapping[str, ast.AST]] = None,
    ) -> bool:
        """Return True when fn_node executes at least one non-tautological assertion."""
        return cls._scan_ast_assertions(fn_node, helper_nodes or {}, set())

    @staticmethod
    def _index_py_test_methods(tree: ast.Module) -> Dict[str, str]:
        """Map qualified Python test_* names to canonical ast.unparse strings."""
        indexed: Dict[str, str] = {}
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if node.name == "test" or node.name.startswith("test_"):
                    indexed[node.name] = ast.unparse(node)
            elif isinstance(node, ast.ClassDef):
                for item in node.body:
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        if item.name == "test" or item.name.startswith("test_"):
                            indexed[f"{node.name}.{item.name}"] = ast.unparse(item)
        return indexed

    @classmethod
    def inspect_python_source(
        cls,
        rel_path: str,
        candidate_source: str,
        baseline_source: Optional[str] = None,
        *,
        projects_root: Optional[Path] = None,
        single_sut_tests: Optional[bool] = None,
        sut_methods: Optional[Sequence[str]] = None,
    ) -> List[Dict[str, Any]]:
        """Inspect added or modified Python test_* methods for assertions and SUT."""
        clean_rel = str(rel_path or "").strip().replace("\\", "/").lstrip("./")
        if not cls.is_test_file_path(clean_rel):
            return []
        try:
            cand_tree = ast.parse(candidate_source, filename=clean_rel)
        except SyntaxError:
            return []

        base_map: Dict[str, str] = {}
        if baseline_source is not None:
            try:
                base_map = cls._index_py_test_methods(
                    ast.parse(baseline_source, filename=clean_rel)
                )
            except SyntaxError:
                base_map = {}

        strict_sut = cls.is_single_sut_enabled(
            clean_rel, projects_root=projects_root, single_sut_tests=single_sut_tests
        )
        anchors = (
            cls._resolve_sut_anchors(
                clean_rel, projects_root=projects_root, sut_methods=sut_methods
            )
            if strict_sut
            else []
        )
        violations: List[Dict[str, Any]] = []
        for qual, method_name, fn_node, helpers in cls._collect_py_test_items(cand_tree):
            if baseline_source is not None and base_map.get(qual) == ast.unparse(fn_node):
                continue
            lineno = int(getattr(fn_node, "lineno", 1))
            if not cls.has_meaningful_assertion(fn_node, helpers):
                violations.append(cls._build_violation(clean_rel, lineno, qual))
            if strict_sut:
                sut_err = cls._inspect_single_sut_name(
                    clean_rel, lineno, qual, method_name, anchors
                )
                if sut_err is not None:
                    violations.append(sut_err)
        return violations

    @classmethod
    def inspect_js_source(
        cls,
        rel_path: str,
        candidate_source: str,
        baseline_source: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Inspect newly added or modified JS test(...) spans for empty no-op bodies."""
        clean_rel = str(rel_path or "").strip().replace("\\", "/").lstrip("./")
        if not cls.is_test_file_path(clean_rel):
            return []
        sfx = Path(clean_rel).suffix.lower()
        cand_norm = candidate_source.replace("\r\n", "\n").replace("\r", "\n")
        spans, err = SymbolPatchApplier.index_symbols(cand_norm, sfx, include_call_spans=True)
        if spans is None or err is not None:
            return []

        base_map: Dict[str, str] = {}
        if baseline_source is not None:
            base_norm = baseline_source.replace("\r\n", "\n").replace("\r", "\n")
            b_spans, b_err = SymbolPatchApplier.index_symbols(
                base_norm, sfx, include_call_spans=True
            )
            if b_spans is not None and b_err is None:
                for b_sp in b_spans:
                    if b_sp.name.startswith("test("):
                        base_map[b_sp.name] = " ".join(
                            base_norm[b_sp.start_char : b_sp.end_char].split()
                        )

        violations: List[Dict[str, Any]] = []
        for sp in spans:
            if not sp.name.startswith("test("):
                continue
            raw_slice = cand_norm[sp.start_char : sp.end_char]
            norm_ws = " ".join(raw_slice.split())
            if baseline_source is not None and base_map.get(sp.name) == norm_ws:
                continue
            if cls._JS_EMPTY_BODY_RE.search(raw_slice):
                violations.append(cls._build_violation(clean_rel, int(sp.start_line), sp.name))
        return violations

    @classmethod
    def _build_violation(
        cls,
        rel_path: str,
        line: int,
        symbol: str,
        code: Optional[str] = None,
        message: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Construct a standardized TestMethodAnchorVerifier violation dictionary."""
        err_code = code or cls.VIOLATION_CODE
        err_msg = message or (
            f"Test {symbol} in {rel_path}:{line} has zero meaningful assertions; "
            "assert concrete behavior with self.assert* or assert."
        )
        return {
            "code": err_code,
            "rel_path": rel_path,
            "line": line,
            "symbol": symbol,
            "message": err_msg,
        }

    @classmethod
    def inspect_candidate_deltas(
        cls,
        rel_path: str,
        candidate_source: str,
        baseline_source: Optional[str] = None,
        *,
        projects_root: Optional[Path] = None,
        single_sut_tests: Optional[bool] = None,
        sut_methods: Optional[Sequence[str]] = None,
    ) -> List[Dict[str, Any]]:
        """Return AST test-anchor violations on new or modified test definitions."""
        clean_rel = str(rel_path or "").strip().replace("\\", "/").lstrip("./")
        if not cls.is_test_file_path(clean_rel):
            return []
        sfx = Path(clean_rel).suffix.lower()
        if sfx == ".py":
            return cls.inspect_python_source(
                clean_rel,
                candidate_source,
                baseline_source,
                projects_root=projects_root,
                single_sut_tests=single_sut_tests,
                sut_methods=sut_methods,
            )
        if sfx in (".js", ".mjs", ".cjs"):
            return cls.inspect_js_source(clean_rel, candidate_source, baseline_source)
        return []

    @classmethod
    def format_error_message(
        cls, violations: Sequence[Mapping[str, Any]]
    ) -> Optional[str]:
        """Format a concise self-teaching error string when no-op tests exist."""
        if not violations:
            return None
        first = violations[0]
        extra = f" (+{len(violations) - 1} more)" if len(violations) > 1 else ""
        return f"[{first['code']}] {first['message']}{extra}"
