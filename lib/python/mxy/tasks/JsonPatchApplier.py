"""Keyed-predicate JSON mutator for surgical [PATCH:<proj>/path.json] operations."""

import copy
import json
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

from mxy.tasks.CodeValidator import CodeValidator


@dataclass(frozen=True)
class _PathStep:
    """Single parsed JSON navigation step (dict key or object-array [key=val] predicate)."""

    kind: str
    key: str
    pred_val: Any = None


@dataclass(frozen=True)
class JsonPatchOp:
    """Validated JSON patch operation."""

    op: str
    raw_path: str
    steps: Tuple[_PathStep, ...]
    has_value: bool
    value: Any = None


class JsonPatchApplier:
    """Applies fail-closed set, upsert, append, and delete operations to JSON documents."""

    VALID_OPS = ("set", "upsert", "append", "delete")
    ROOT_PATHS = frozenset({".", "/", "$"})
    INT_RE = re.compile(r"^-?\d+$")
    FLOAT_RE = re.compile(r"^-?\d+\.\d+$")

    def __init__(self, validator: Optional[CodeValidator] = None) -> None:
        """Bind CodeValidator for pipe-escape and JSON block hygiene."""
        self.validator = validator or CodeValidator()

    @classmethod
    def _parse_scalar_literal(cls, raw_val: str) -> Any:
        """Parse a [key=val] predicate literal into str, int, float, bool, or None."""
        s = raw_val.strip()
        if len(s) >= 2 and s[0] in ('"', "'") and s[-1] == s[0]:
            if s[0] == '"':
                try:
                    return json.loads(s)
                except json.JSONDecodeError:
                    return s[1:-1]
            return s[1:-1]
        low = s.lower()
        if low == "true":
            return True
        if low == "false":
            return False
        if low == "null":
            return None
        if cls.INT_RE.match(s):
            return int(s)
        if cls.FLOAT_RE.match(s):
            return float(s)
        return s

    @classmethod
    def _parse_predicate_expr(
        cls, raw_inside: str, full_path: str
    ) -> Tuple[Optional[_PathStep], Optional[str]]:
        """Parse key=val inside [...] while rejecting fragile bare numeric indices."""
        expr = raw_inside.strip()
        if not expr:
            return None, f"Empty bracket selector in JSON path {full_path!r}."
        if cls.INT_RE.match(expr):
            return (
                None,
                f"Numeric array index [{expr}] is forbidden in JSON path {full_path!r}; "
                "use a keyed [key=val] predicate.",
            )

        eq_pos = -1
        in_quote: Optional[str] = None
        for idx, ch in enumerate(expr):
            if in_quote is not None:
                if ch == "\\":
                    continue
                if ch == in_quote and (idx == 0 or expr[idx - 1] != "\\"):
                    in_quote = None
                continue
            if ch in ('"', "'"):
                in_quote = ch
                continue
            if ch == "=":
                eq_pos = idx
                break

        if eq_pos <= 0:
            return (
                None,
                f"Malformed predicate [{raw_inside}] in JSON path {full_path!r}; "
                "expected [key=val].",
            )

        raw_k = expr[:eq_pos].strip()
        if len(raw_k) >= 2 and raw_k[0] in ('"', "'") and raw_k[-1] == raw_k[0]:
            raw_k = raw_k[1:-1]
        if not raw_k:
            return None, f"Empty predicate key in JSON path {full_path!r}."

        val = cls._parse_scalar_literal(expr[eq_pos + 1 :])
        return _PathStep(kind="predicate", key=raw_k, pred_val=val), None

    @classmethod
    def parse_path(
        cls, raw_path: str
    ) -> Tuple[Optional[Tuple[_PathStep, ...]], Optional[str]]:
        """Parse a dot/slash JSON selector path with optional [key=val] predicates."""
        s = str(raw_path or "").strip()
        if not s:
            return None, "JSON patch 'path' must be a non-empty string."
        if s in cls.ROOT_PATHS:
            return (), None
        if s.startswith(("$.", "$/")) and len(s) > 2:
            s = s[2:]

        steps: List[_PathStep] = []
        n = len(s)
        i = 0

        while i < n and s[i] == "/":
            i += 1
        if i >= n:
            return (), None

        buf: List[str] = []
        in_quote: Optional[str] = None

        def flush_key_buf() -> None:
            if not buf:
                return
            tok = "".join(buf).strip()
            buf.clear()
            if len(tok) >= 2 and tok[0] in ('"', "'") and tok[-1] == tok[0]:
                tok = tok[1:-1]
            if tok:
                steps.append(_PathStep(kind="key", key=tok))

        while i < n:
            ch = s[i]
            if in_quote is not None:
                buf.append(ch)
                if ch == in_quote and (i == 0 or s[i - 1] != "\\"):
                    in_quote = None
                i += 1
                continue

            if ch in ('"', "'"):
                in_quote = ch
                buf.append(ch)
                i += 1
                continue

            if ch in (".", "/"):
                if not buf and (not steps or steps[-1].kind != "predicate"):
                    return None, f"Empty path segment in JSON path {raw_path!r}."
                flush_key_buf()
                i += 1
                if i >= n:
                    return None, f"Trailing path separator in JSON path {raw_path!r}."
                continue

            if ch == "[":
                flush_key_buf()
                i += 1
                p_start = i
                p_quote: Optional[str] = None
                closed = False
                while i < n:
                    pc = s[i]
                    if p_quote is not None:
                        if pc == p_quote and s[i - 1] != "\\":
                            p_quote = None
                        i += 1
                        continue
                    if pc in ('"', "'"):
                        p_quote = pc
                        i += 1
                        continue
                    if pc == "]":
                        closed = True
                        break
                    i += 1
                if not closed:
                    return None, f"Unclosed '[' in JSON path {raw_path!r}."
                pred_step, p_err = cls._parse_predicate_expr(s[p_start:i], raw_path)
                if p_err is not None or pred_step is None:
                    return None, p_err or f"Invalid predicate in {raw_path!r}."
                steps.append(pred_step)
                i += 1
                continue

            buf.append(ch)
            i += 1

        if in_quote is not None:
            return None, f"Unclosed quote in JSON path {raw_path!r}."
        flush_key_buf()
        if not steps:
            return None, f"JSON path {raw_path!r} resolved to zero segments."
        for st in steps:
            if st.kind == "key" and cls.INT_RE.match(st.key):
                return (
                    None,
                    f"Numeric path segment {st.key!r} in {raw_path!r} is ambiguous; "
                    "use [key=val] predicates for arrays.",
                )
        return tuple(steps), None

    @classmethod
    def parse_operations(
        cls, raw_patch_text: str, validator: Optional[CodeValidator] = None
    ) -> Tuple[Optional[List[JsonPatchOp]], Optional[str]]:
        """Parse and validate a JSON patch operations payload."""
        v = validator or CodeValidator()
        norm = v.normalize_pipe_escapes(str(raw_patch_text or ""))
        parsed, j_err = v.validate_json_block(norm)
        if j_err is not None or parsed is None:
            return None, f"Invalid JSON in [PATCH] block: {j_err}"

        if isinstance(parsed, dict):
            if "operations" not in parsed or not isinstance(parsed["operations"], list):
                return None, "JSON [PATCH] object must contain an 'operations' list."
            raw_ops: Any = parsed["operations"]
        elif isinstance(parsed, list):
            raw_ops = parsed
        else:
            return None, "JSON [PATCH] payload must be an {'operations': [...]} object or list."

        if not raw_ops:
            return None, "JSON [PATCH] 'operations' list must not be empty."

        ops: List[JsonPatchOp] = []
        for idx, item in enumerate(raw_ops, 1):
            if not isinstance(item, dict):
                return None, f"operations[{idx}] in JSON [PATCH] must be an object."
            op_name = str(item.get("op") or "").strip().lower()
            if op_name not in cls.VALID_OPS:
                return (
                    None,
                    f"Invalid operations[{idx}] op {item.get('op')!r}; expected "
                    "set, upsert, append, or delete.",
                )
            raw_p = item.get("path")
            if not isinstance(raw_p, str) or not raw_p.strip():
                return None, f"operations[{idx}] ({op_name}) requires a non-empty 'path' string."
            steps, p_err = cls.parse_path(raw_p)
            if p_err is not None or steps is None:
                return None, f"operations[{idx}] ({op_name}): {p_err or 'invalid path.'}"

            has_val = "value" in item
            if len(steps) == 0:
                if op_name != "set":
                    return None, f"operations[{idx}] ({op_name} {raw_p!r}): root path only supports 'set'."
                if not has_val or not isinstance(item.get("value"), dict):
                    return (
                        None,
                        f"operations[{idx}] (set {raw_p!r}) requires a JSON object 'value' for root dict set.",
                    )
            elif op_name in ("set", "upsert", "append") and not has_val:
                return None, f"operations[{idx}] ({op_name} {raw_p!r}) is missing 'value'."

            ops.append(
                JsonPatchOp(
                    op=op_name,
                    raw_path=raw_p.strip(),
                    steps=steps,
                    has_value=has_val,
                    value=item.get("value"),
                )
            )
        return ops, None

    @staticmethod
    def _predicate_matches(elem: Any, key: str, expected: Any) -> bool:
        """Return True when elem is a dict whose key strictly equals expected."""
        if not isinstance(elem, dict) or key not in elem:
            return False
        actual = elem[key]
        if isinstance(actual, bool) or isinstance(expected, bool):
            return type(actual) is type(expected) and actual == expected
        return actual == expected

    @classmethod
    def _resolve_nodes(cls, root: Any, steps: Sequence[_PathStep]) -> List[Any]:
        """Return all nodes matched by steps starting from root."""
        current: List[Any] = [root]
        for step in steps:
            next_nodes: List[Any] = []
            if step.kind == "key":
                for node in current:
                    if isinstance(node, dict) and step.key in node:
                        next_nodes.append(node[step.key])
            else:
                for node in current:
                    if isinstance(node, list):
                        for elem in node:
                            if cls._predicate_matches(elem, step.key, step.pred_val):
                                next_nodes.append(elem)
            current = next_nodes
            if not current:
                break
        return current

    @staticmethod
    def _apply_key_leaf_op(
        parents: List[Any], leaf: _PathStep, op_spec: JsonPatchOp, idx: int
    ) -> Optional[str]:
        """Mutate a dict leaf key (auto-upserting missing leaf keys on set)."""
        dict_parents = [p for p in parents if isinstance(p, dict)]
        if op_spec.op == "delete":
            matched_existing = [p for p in dict_parents if leaf.key in p]
            if len(matched_existing) != 1:
                return (
                    f"operations[{idx}] (delete {op_spec.raw_path!r}) matched "
                    f"{len(matched_existing)} existing target keys (expected 1)."
                )
            del matched_existing[0][leaf.key]
            return None

        if len(dict_parents) != 1:
            return (
                f"operations[{idx}] ({op_spec.op} {op_spec.raw_path!r}) matched "
                f"{len(dict_parents)} parent objects (expected 1)."
            )
        dict_parents[0][leaf.key] = copy.deepcopy(op_spec.value)
        return None

    def _apply_predicate_leaf_op(
        self, parents: List[Any], leaf: _PathStep, op_spec: JsonPatchOp, idx: int
    ) -> Optional[str]:
        """Mutate a [key=val] predicated array element for set, upsert, or delete."""
        list_parents = [p for p in parents if isinstance(p, list)]
        hits: List[Tuple[List[Any], int]] = []
        for lst in list_parents:
            for elem_i, elem in enumerate(lst):
                if self._predicate_matches(elem, leaf.key, leaf.pred_val):
                    hits.append((lst, elem_i))

        if op_spec.op in ("set", "delete"):
            if len(hits) != 1:
                return (
                    f"operations[{idx}] ({op_spec.op} {op_spec.raw_path!r}) matched "
                    f"{len(hits)} array elements (expected 1)."
                )
            lst_ref, hit_i = hits[0]
            if op_spec.op == "delete":
                del lst_ref[hit_i]
            else:
                lst_ref[hit_i] = copy.deepcopy(op_spec.value)
            return None

        if len(list_parents) != 1:
            return (
                f"operations[{idx}] (upsert {op_spec.raw_path!r}) matched "
                f"{len(list_parents)} parent arrays (expected 1)."
            )
        if len(hits) > 1:
            return (
                f"operations[{idx}] (upsert {op_spec.raw_path!r}) matched "
                f"{len(hits)} ambiguous array elements (expected 0 or 1)."
            )
        new_val = copy.deepcopy(op_spec.value)
        if isinstance(new_val, dict) and leaf.key not in new_val:
            new_val = {leaf.key: leaf.pred_val, **new_val}
        if len(hits) == 1:
            hits[0][0][hits[0][1]] = new_val
        else:
            list_parents[0].append(new_val)
        return None

    def _apply_single_op(self, doc: Any, op_spec: JsonPatchOp, idx: int) -> Optional[str]:
        """Mutate doc in place for op_spec or return a fail-closed error."""
        if len(op_spec.steps) == 0:
            if not isinstance(doc, dict):
                return (
                    f"operations[{idx}] (set {op_spec.raw_path!r}) target root is "
                    f"{type(doc).__name__}, expected dict."
                )
            doc.clear()
            doc.update(copy.deepcopy(op_spec.value))
            return None

        prefix_steps = op_spec.steps[: -1]
        leaf = op_spec.steps[-1]
        parents = self._resolve_nodes(doc, prefix_steps) if prefix_steps else [doc]

        if op_spec.op == "append":
            targets = self._resolve_nodes(doc, op_spec.steps)
            if len(targets) != 1:
                return (
                    f"operations[{idx}] (append {op_spec.raw_path!r}) matched "
                    f"{len(targets)} target nodes (expected 1)."
                )
            if not isinstance(targets[0], list):
                return (
                    f"operations[{idx}] (append {op_spec.raw_path!r}) target is "
                    f"{type(targets[0]).__name__}, expected list."
                )
            targets[0].append(copy.deepcopy(op_spec.value))
            return None

        if leaf.kind == "key":
            return self._apply_key_leaf_op(parents, leaf, op_spec, idx)
        return self._apply_predicate_leaf_op(parents, leaf, op_spec, idx)

    def apply_patch(
        self, source_text: str, raw_patch_text: str
    ) -> Tuple[Optional[str], Optional[str]]:
        """Apply all keyed JSON operations atomically and serialize canonical 2-space JSON."""
        try:
            doc = json.loads(str(source_text or ""))
        except json.JSONDecodeError as exc:
            return None, f"Target JSON file has invalid baseline syntax at line {exc.lineno}: {exc.msg}"

        ops, p_err = self.parse_operations(raw_patch_text, validator=self.validator)
        if p_err is not None or ops is None:
            return None, p_err or "Invalid JSON [PATCH] operations."

        working = copy.deepcopy(doc)
        for idx, op_spec in enumerate(ops, 1):
            err = self._apply_single_op(working, op_spec, idx)
            if err is not None:
                return None, err

        return json.dumps(working, indent=2, ensure_ascii=False) + "\n", None
