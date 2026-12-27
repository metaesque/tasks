"""Non-disk parser and validator for Mode B [FORM] JSON directives."""

import json
import re
from typing import Any, Dict, List, Optional, Tuple


class FormDirectiveParser:
    """Parses and validates non-disk [FORM] JSON blocks with security checks."""

    VALID_KINDS = frozenset({
        "text",
        "textarea",
        "select",
        "checkbox",
        "radio",
        "date",
        "number",
        "email",
        "tel",
        "url",
        "copy_only",
    })
    SENSITIVE_KEY_RE = re.compile(
        r"(?:^|[^a-z0-9])("
        r"password|passwd|pwd|passcode|secret|"
        r"cvv|cvc|card[_-]?num(?:ber)?|credit[_-]?card|cc[_-]?num|"
        r"payment|iban|routing[_-]?num(?:ber)?|bank[_-]?account|"
        r"ssn|sin|tax[_-]?id|"
        r"otp|mfa|totp|2fa|two[_-]?factor|auth[_-]?code|"
        r"csrf|xsrf|viewstate|__viewstate|requestverificationtoken|"
        r"verification[_-]?token|captcha|bearer|api[_-]?key"
        r")(?:$|[^a-z0-9])",
        re.IGNORECASE,
    )
    _OUTER_FENCE_RE = re.compile(r"^(`{3,6}|~{3,6})[A-Za-z0-9_+-]*\s*$")
    _FORM_OPEN_RE = re.compile("^" + re.escape("[FORM]") + "$", re.IGNORECASE)
    _FORM_CLOSE_RE = re.compile("^" + re.escape("[/FORM]") + "$", re.IGNORECASE)
    _OPAQUE_OPEN_RE = re.compile(r"^\[(FILE|PATCH|APPEND):[^\]]+\]$", re.IGNORECASE)
    _OPAQUE_CLOSE_RE = re.compile(r"^\[/(FILE|PATCH|APPEND)(?::[^\]]*)?\]$", re.IGNORECASE)

    @classmethod
    def isSensitiveFieldKey(cls, raw_key: Any) -> bool:
        """Return True when raw_key matches password, payment, MFA, or CSRF."""
        text = str(raw_key or "").strip()
        return bool(text and cls.SENSITIVE_KEY_RE.search(text))

    @classmethod
    def _stripOuterWrapper(cls, lines: List[str]) -> Tuple[List[str], int]:
        """Strip one outer 3..6-backtick/tilde fence and return (lines, offset)."""
        first, last = 0, len(lines) - 1
        while first < last and not lines[first].strip():
            first += 1
        while last > first and not lines[last].strip():
            last -= 1
        if last <= first:
            return lines, 1
        m_open = cls._OUTER_FENCE_RE.match(lines[first].strip())
        if m_open is None:
            return lines, 1
        tok = m_open.group(1)
        close_str = lines[last].strip()
        if len(close_str) >= len(tok) and close_str == tok[0] * len(close_str):
            return lines[first + 1 : last], first + 2
        return lines, 1

    @classmethod
    def scanRawFormBlocks(
        cls, raw_text: str
    ) -> Tuple[List[Tuple[int, str]], List[Dict[str, Any]]]:
        """Extract top-level [FORM] blocks ignoring code fences and FILE bodies."""
        norm = str(raw_text or "").replace("\r\n", "\n").replace("\r", "\n")
        lines, base_line = cls._stripOuterWrapper(norm.splitlines())
        found: List[Tuple[int, str]] = []
        errors: List[Dict[str, Any]] = []
        opaque_tag: Optional[str] = None
        inner_ticks = 0
        in_form = False
        open_line = 0
        buf: List[str] = []

        for idx, raw_ln in enumerate(lines):
            ln_no = base_line + idx
            s = raw_ln.strip()
            if opaque_tag is not None:
                m_oc = cls._OPAQUE_CLOSE_RE.match(s)
                if m_oc and m_oc.group(1).upper() == opaque_tag:
                    opaque_tag = None
                continue
            if not in_form and s.startswith("```"):
                n_t = len(s) - len(s.lstrip("`"))
                if inner_ticks == 0:
                    inner_ticks = n_t
                elif n_t >= inner_ticks and s == "`" * n_t:
                    inner_ticks = 0
                continue
            if inner_ticks > 0:
                continue
            if not in_form:
                m_oo = cls._OPAQUE_OPEN_RE.match(s)
                if m_oo:
                    opaque_tag = m_oo.group(1).upper()
                    continue
                if cls._FORM_OPEN_RE.match(s):
                    in_form = True
                    open_line = ln_no
                    buf = []
                continue
            if cls._FORM_CLOSE_RE.match(s):
                found.append((open_line, "\n".join(buf).strip()))
                in_form = False
                buf = []
                continue
            buf.append(raw_ln)

        if in_form:
            errors.append({
                "channel": "FORM",
                "rel_path": None,
                "line": open_line,
                "open_line": open_line,
                "message": f"Unclosed [FORM] block opened at line {open_line}.",
            })
        return found, errors

    @classmethod
    def validateFieldEntry(
        cls, entry: Any, idx: int = 0
    ) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        """Validate and normalize one [FORM] field directive entry."""
        if not isinstance(entry, dict):
            return None, f"[FORM] fields[{idx}] must be a JSON object."
        field_id = str(entry.get("field_id") or entry.get("key") or "").strip()
        selector = str(entry.get("selector") or "").strip()
        label = str(entry.get("label") or "").strip()
        name = str(entry.get("name") or "").strip()
        if not field_id and not selector:
            return None, f"[FORM] fields[{idx}] requires field_id or selector."
        for cand_label, cand_val in (
            ("field_id", field_id),
            ("selector", selector),
            ("name", name),
            ("label", label),
        ):
            if cls.isSensitiveFieldKey(cand_val):
                return (
                    None,
                    f"[FORM] fields[{idx}] rejected sensitive {cand_label} '{cand_val}'.",
                )
        kind = str(entry.get("kind") or "text").strip().lower()
        if kind not in cls.VALID_KINDS:
            return None, f"[FORM] fields[{idx}] has unsupported kind '{kind}'."
        copy_only = bool(entry.get("copy_only")) or kind == "copy_only"
        raw_val = entry.get("value")
        if raw_val is None and not copy_only and not bool(entry.get("skip")):
            return None, f"[FORM] fields[{idx}] requires a scalar value."
        if raw_val is not None and not isinstance(raw_val, (str, bool, int, float)):
            return None, f"[FORM] fields[{idx}] value must be string, number, or boolean."
        out: Dict[str, Any] = {
            "field_id": field_id or selector,
            "selector": selector,
            "kind": kind,
            "value": raw_val,
            "copy_only": copy_only,
        }
        if label:
            out["label"] = label
        if entry.get("note") is not None:
            out["note"] = str(entry.get("note"))
        for cap_key in ("max_chars", "max_words"):
            if entry.get(cap_key) is not None:
                cap_val = entry.get(cap_key)
                if isinstance(cap_val, bool) or not isinstance(cap_val, int) or cap_val <= 0:
                    return None, f"[FORM] fields[{idx}] {cap_key} must be a positive int."
                out[cap_key] = cap_val
        return out, None

    @classmethod
    def parseFormJson(cls, raw_body: str) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        """Parse and validate one [FORM] JSON object payload."""
        text = str(raw_body or "").strip()
        if not text:
            return None, "[FORM] block body is empty; expected a JSON object."
        try:
            obj = json.loads(text)
        except json.JSONDecodeError as exc:
            return None, f"[FORM] invalid JSON at line {exc.lineno}: {exc.msg}"
        if not isinstance(obj, dict):
            return None, "[FORM] payload must be a JSON object."
        raw_fields = obj.get("fields")
        if not isinstance(raw_fields, list) or len(raw_fields) == 0:
            return None, "[FORM] payload requires a non-empty 'fields' array."
        norm_fields: List[Dict[str, Any]] = []
        for idx, item in enumerate(raw_fields):
            norm_item, err = cls.validateFieldEntry(item, idx=idx)
            if err is not None:
                return None, err
            assert norm_item is not None
            norm_fields.append(norm_item)
        return {
            "schema_version": int(obj.get("schema_version") or 1),
            "target_url": str(obj.get("target_url") or obj.get("url") or "").strip(),
            "form_title": str(obj.get("form_title") or obj.get("title") or "").strip(),
            "non_disk": True,
            "fields": norm_fields,
        }, None

    @classmethod
    def reconcileParseResult(
        cls, raw_text: str, parse_res: Dict[str, Any]
    ) -> Dict[str, Any]:
        """Parse [FORM] blocks into parse_res without touching disk write channels."""
        blocks = parse_res.setdefault("blocks", {})
        blocks.setdefault("FORM", [])
        raw_forms, scan_errors = cls.scanRawFormBlocks(raw_text)
        if not raw_forms and not scan_errors:
            return parse_res
        errors = list(parse_res.get("errors") or [])
        errors.extend(scan_errors)
        raw_bodies = list(parse_res.get("raw_form_blocks") or [])
        for open_line, body in raw_forms:
            raw_bodies.append(body)
            parsed, err = cls.parseFormJson(body)
            if err is not None:
                errors.append({
                    "channel": "FORM",
                    "rel_path": None,
                    "line": open_line,
                    "open_line": open_line,
                    "message": err,
                })
            elif parsed is not None:
                blocks["FORM"].append(parsed)
        parse_res["raw_form_blocks"] = raw_bodies
        parse_res["errors"] = errors
        parse_res["ok"] = len(errors) == 0
        if not errors:
            parse_res["error_summary"] = None
        elif len(errors) == 1:
            parse_res["error_summary"] = str(errors[0]["message"])
        else:
            lines = [f"{len(errors)} validation errors found:"]
            for i, item in enumerate(errors, 1):
                lines.append(f"  [{i}] {item['message']}")
            parse_res["error_summary"] = "\n".join(lines)
        return parse_res
