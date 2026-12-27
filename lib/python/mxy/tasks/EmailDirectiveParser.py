"""Fence-safe RFC 8259 JSON parser for Mode B EMAIL_READ and EMAIL_DRAFT."""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple


class EmailDirectiveParser:
    """Parses and validates Mode B EMAIL_READ and human-gated EMAIL_DRAFT."""

    MAX_MESSAGES = 25
    MAX_THREADS = 10
    DEFAULT_MAX_MESSAGES = 10
    DEFAULT_MAX_THREADS = 5
    DEFAULT_MAILBOX = "[Gmail]/All Mail"
    DEFAULT_READ_MODE = "threads"
    DEFAULT_STAGE_MODE = "imap_or_eml"

    VALID_READ_MODES: Tuple[str, ...] = ("threads", "messages", "headers")
    VALID_STAGE_MODES: Tuple[str, ...] = ("imap_or_eml", "imap", "eml")
    ALLOWED_READ_KEYS = frozenset(
        {
            "account",
            "query",
            "mailbox",
            "max_messages",
            "max_threads",
            "redact_tokens",
            "mode",
        }
    )
    ALLOWED_DRAFT_KEYS = frozenset(
        {
            "account",
            "to",
            "cc",
            "subject",
            "body_md",
            "in_reply_to",
            "references",
            "slug",
            "forbidden_terms",
            "stage_mode",
        }
    )
    FORBIDDEN_DRAFT_KEYS = frozenset(
        {
            "send",
            "auto_send",
            "autosend",
            "smtp",
            "smtp_host",
            "smtp_port",
            "smtp_user",
            "smtp_password",
            "expunge",
            "auto_yolo",
        }
    )

    _OUTER_FENCE_RE = re.compile(r"^(`{3,6}|~{3,6})[A-Za-z0-9_+-]*\s*$")
    _COLON_OPEN_RE = re.compile(
        r"^\[(FILE|PATCH|APPEND)(?::([^\]]*))?\]$",
        re.IGNORECASE,
    )
    _COLON_CLOSE_RE = re.compile(
        r"^\[/(FILE|PATCH|APPEND)(?::([^\]]*))?\]$",
        re.IGNORECASE,
    )
    _EMAIL_OPEN_RE = re.compile(r"^\[(EMAIL_READ|EMAIL_DRAFT)\]$", re.IGNORECASE)
    _EMAIL_CLOSE_RE = re.compile(
        r"^\[/(EMAIL_READ|EMAIL_DRAFT)\]$",
        re.IGNORECASE,
    )
    _SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")

    @classmethod
    def _stripOuterFence(cls, lines: List[str]) -> List[str]:
        """Strip one outer 3..6-backtick or tilde wrapper from lines."""
        first, last = 0, len(lines) - 1
        while first < last and not lines[first].strip():
            first += 1
        while last > first and not lines[last].strip():
            last -= 1
        if last <= first:
            return lines
        m_open = cls._OUTER_FENCE_RE.match(lines[first].strip())
        if m_open is None:
            return lines
        tok = m_open.group(1)
        close_s = lines[last].strip()
        if len(close_s) >= len(tok) and close_s == tok[0] * len(close_s):
            return lines[first + 1 : last]
        return lines

    @classmethod
    def _normalizeEmailList(
        cls,
        raw_val: Any,
        field: str,
        required: bool = False,
    ) -> Tuple[Optional[List[str]], Optional[str]]:
        """Normalize a recipient string or list into trimmed email addresses."""
        if raw_val is None:
            if required:
                return None, f"[EMAIL_DRAFT] field '{field}' is required."
            return [], None
        if isinstance(raw_val, str):
            parts = [p.strip() for p in raw_val.split(",") if p.strip()]
        elif isinstance(raw_val, list):
            parts = []
            for item in raw_val:
                if not isinstance(item, str) or not item.strip():
                    return (
                        None,
                        f"[EMAIL_DRAFT] '{field}' entries must be strings.",
                    )
                parts.append(item.strip())
        else:
            return (
                None,
                f"[EMAIL_DRAFT] '{field}' must be a string or string list.",
            )
        if required and not parts:
            return None, f"[EMAIL_DRAFT] field '{field}' must be non-empty."
        for addr in parts:
            if "@" not in addr or any(ch in addr for ch in ("\r", "\n")):
                return (
                    None,
                    f"[EMAIL_DRAFT] invalid email address in '{field}': {addr!r}.",
                )
        return parts, None

    @classmethod
    def _parseStrictInt(
        cls,
        raw_val: Any,
        field: str,
        default: int,
        min_val: int,
        max_val: int,
    ) -> Tuple[Optional[int], Optional[str]]:
        """Validate a bounded non-boolean integer field for EMAIL_READ."""
        if raw_val is None:
            return default, None
        if isinstance(raw_val, bool) or not isinstance(raw_val, int):
            return None, f"[EMAIL_READ] '{field}' must be an integer."
        if raw_val < min_val or raw_val > max_val:
            return (
                None,
                f"[EMAIL_READ] '{field}' must be between {min_val} and "
                f"{max_val} (got {raw_val}).",
            )
        return raw_val, None

    @classmethod
    def scanRawBlocks(
        cls,
        raw_text: str,
    ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        """Extract top-level EMAIL_READ and EMAIL_DRAFT blocks fence-safely."""
        norm = str(raw_text or "").replace("\r\n", "\n").replace("\r", "\n")
        lines = cls._stripOuterFence(norm.splitlines())
        found: List[Dict[str, Any]] = []
        errors: List[Dict[str, Any]] = []
        skip_tag: Optional[str] = None
        skip_arg = ""
        open_kind: Optional[str] = None
        open_line = 0
        inner_ticks = 0
        buf: List[str] = []

        for idx, raw_ln in enumerate(lines, 1):
            s = raw_ln.strip()
            if skip_tag is not None:
                m_sc = cls._COLON_CLOSE_RE.match(s)
                if m_sc and m_sc.group(1).upper() == skip_tag:
                    c_arg = (m_sc.group(2) or "").strip()
                    if not c_arg or not skip_arg or c_arg.lower() == skip_arg.lower():
                        skip_tag, skip_arg = None, ""
                continue
            if open_kind is None and s.startswith("```"):
                n_t = len(s) - len(s.lstrip("`"))
                if inner_ticks == 0:
                    inner_ticks = n_t
                elif n_t >= inner_ticks and s == "`" * n_t:
                    inner_ticks = 0
                continue
            if open_kind is None and inner_ticks > 0:
                continue
            if open_kind is None:
                m_co = cls._COLON_OPEN_RE.match(s)
                if m_co and (m_co.group(2) or "").strip():
                    skip_tag = m_co.group(1).upper()
                    skip_arg = (m_co.group(2) or "").strip()
                    continue
                m_eo = cls._EMAIL_OPEN_RE.match(s)
                if m_eo is not None:
                    open_kind = m_eo.group(1).upper()
                    open_line = idx
                    buf = []
                continue
            m_ec = cls._EMAIL_CLOSE_RE.match(s)
            if m_ec is not None and m_ec.group(1).upper() == open_kind:
                found.append(
                    {
                        "channel": open_kind,
                        "open_line": open_line,
                        "body": "\n".join(buf).strip(),
                    }
                )
                open_kind = None
                buf = []
                continue
            buf.append(raw_ln)

        if open_kind is not None:
            errors.append(
                {
                    "channel": open_kind,
                    "rel_path": None,
                    "line": open_line,
                    "open_line": open_line,
                    "message": (
                        f"Unclosed [{open_kind}] block opened at line {open_line}."
                    ),
                }
            )
        return found, errors

    @classmethod
    def parseReadJson(
        cls,
        raw_body: str,
    ) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        """Parse and validate one RFC 8259 JSON EMAIL_READ directive payload."""
        text = str(raw_body or "").strip()
        if not text:
            return None, "Empty [EMAIL_READ] block."
        try:
            obj = json.loads(text)
        except json.JSONDecodeError as exc:
            return None, f"Invalid JSON in [EMAIL_READ] block: {exc}"
        if not isinstance(obj, dict):
            return None, "[EMAIL_READ] payload must be a JSON object."
        unknown = sorted(set(obj.keys()) - cls.ALLOWED_READ_KEYS)
        if unknown:
            return (
                None,
                f"[EMAIL_READ] unknown field(s): {', '.join(unknown)}.",
            )
        query = str(obj.get("query") or "").strip()
        if not query:
            return None, "[EMAIL_READ] requires a non-empty 'query' string."
        account = str(obj.get("account") or "").strip()
        mailbox_raw = obj.get("mailbox")
        mailbox = (
            cls.DEFAULT_MAILBOX
            if mailbox_raw is None
            else str(mailbox_raw).strip()
        )
        if not mailbox:
            return None, "[EMAIL_READ] 'mailbox' must be non-empty."
        max_msgs, m_err = cls._parseStrictInt(
            obj.get("max_messages"),
            "max_messages",
            cls.DEFAULT_MAX_MESSAGES,
            1,
            cls.MAX_MESSAGES,
        )
        if m_err is not None or max_msgs is None:
            return None, m_err
        max_threads, t_err = cls._parseStrictInt(
            obj.get("max_threads"),
            "max_threads",
            cls.DEFAULT_MAX_THREADS,
            1,
            cls.MAX_THREADS,
        )
        if t_err is not None or max_threads is None:
            return None, t_err
        redact_raw = obj.get("redact_tokens", True)
        if not isinstance(redact_raw, bool):
            return None, "[EMAIL_READ] 'redact_tokens' must be a boolean."
        mode = str(obj.get("mode") or cls.DEFAULT_READ_MODE).strip().lower()
        if mode not in cls.VALID_READ_MODES:
            allowed = ", ".join(cls.VALID_READ_MODES)
            return None, f"[EMAIL_READ] 'mode' must be one of: {allowed}."
        return {
            "account": account,
            "query": query,
            "mailbox": mailbox,
            "max_messages": max_msgs,
            "max_threads": max_threads,
            "redact_tokens": redact_raw,
            "mode": mode,
        }, None

    @classmethod
    def parseDraftJson(
        cls,
        raw_body: str,
    ) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        """Parse and validate one human-gated RFC 8259 JSON EMAIL_DRAFT."""
        text = str(raw_body or "").strip()
        if not text:
            return None, "Empty [EMAIL_DRAFT] block."
        try:
            obj = json.loads(text)
        except json.JSONDecodeError as exc:
            return None, f"Invalid JSON in [EMAIL_DRAFT] block: {exc}"
        if not isinstance(obj, dict):
            return None, "[EMAIL_DRAFT] payload must be a JSON object."
        for key in sorted(obj.keys()):
            low = str(key).strip().lower()
            if low in cls.FORBIDDEN_DRAFT_KEYS or "smtp" in low:
                return (
                    None,
                    f"Forbidden key {key!r} in [EMAIL_DRAFT]: [EMAIL_DRAFT] "
                    "stages human-gated IMAP Drafts or local .eml files only "
                    "and never permits send, auto_send, smtp, or expunge. "
                    "Remove this key and use stage_mode in "
                    "'imap_or_eml', 'imap', or 'eml'.",
                )
        unknown = sorted(set(obj.keys()) - cls.ALLOWED_DRAFT_KEYS)
        if unknown:
            return (
                None,
                f"[EMAIL_DRAFT] unknown field(s): {', '.join(unknown)}.",
            )
        to_list, to_err = cls._normalizeEmailList(
            obj.get("to"), "to", required=True
        )
        if to_err is not None or to_list is None:
            return None, to_err
        cc_list, cc_err = cls._normalizeEmailList(
            obj.get("cc"), "cc", required=False
        )
        if cc_err is not None or cc_list is None:
            return None, cc_err
        subject = str(obj.get("subject") or "").strip()
        if not subject or "\r" in subject or "\n" in subject:
            return None, "[EMAIL_DRAFT] requires a single-line 'subject'."
        body_md = str(obj.get("body_md") or "").strip()
        if not body_md:
            return None, "[EMAIL_DRAFT] requires a non-empty 'body_md'."
        stage_mode = str(
            obj.get("stage_mode") or cls.DEFAULT_STAGE_MODE
        ).strip().lower()
        if stage_mode not in cls.VALID_STAGE_MODES:
            allowed = ", ".join(cls.VALID_STAGE_MODES)
            return None, f"[EMAIL_DRAFT] 'stage_mode' must be one of: {allowed}."
        slug = str(obj.get("slug") or "").strip()
        if slug and not cls._SLUG_RE.match(slug):
            return None, f"[EMAIL_DRAFT] invalid 'slug': {slug!r}."
        refs_raw = obj.get("references")
        if refs_raw is None:
            refs: List[str] = []
        elif isinstance(refs_raw, str):
            refs = [r.strip() for r in refs_raw.split() if r.strip()]
        elif isinstance(refs_raw, list) and all(
            isinstance(x, str) and x.strip() for x in refs_raw
        ):
            refs = [x.strip() for x in refs_raw]
        else:
            return None, "[EMAIL_DRAFT] 'references' must be string or list."
        forb_raw = obj.get("forbidden_terms")
        if forb_raw is None:
            forb: List[str] = []
        elif isinstance(forb_raw, list) and all(
            isinstance(x, str) and x.strip() for x in forb_raw
        ):
            forb = [x.strip() for x in forb_raw]
        else:
            return (
                None,
                "[EMAIL_DRAFT] 'forbidden_terms' must be a list of strings.",
            )
        return {
            "account": str(obj.get("account") or "").strip(),
            "to": to_list,
            "cc": cc_list,
            "subject": subject,
            "body_md": body_md,
            "in_reply_to": str(obj.get("in_reply_to") or "").strip(),
            "references": refs,
            "slug": slug,
            "forbidden_terms": forb,
            "stage_mode": stage_mode,
        }, None

    @classmethod
    def _formatErrors(cls, errors: Sequence[Mapping[str, Any]]) -> Optional[str]:
        """Format error list into None, one line, or a numbered summary."""
        if not errors:
            return None
        if len(errors) == 1:
            return str(errors[0]["message"])
        lines = [f"{len(errors)} validation errors found:"]
        for idx, item in enumerate(errors, 1):
            lines.append(f"  [{idx}] {item['message']}")
        return "\n".join(lines)

    @classmethod
    def reconcileParseResult(
        cls,
        raw_text: str,
        parse_res: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Parse EMAIL_READ and EMAIL_DRAFT blocks into parse_res non-destructively."""
        blocks = parse_res.setdefault("blocks", {})
        blocks.setdefault("EMAIL_READ", [])
        blocks.setdefault("EMAIL_DRAFT", [])
        raw_read = parse_res.setdefault("raw_email_read_blocks", [])
        raw_draft = parse_res.setdefault("raw_email_draft_blocks", [])
        found, scan_errs = cls.scanRawBlocks(raw_text)
        if not found and not scan_errs:
            return parse_res

        errors = [
            e
            for e in (parse_res.get("errors") or [])
            if e.get("channel") != "NONE"
        ]
        errors.extend(scan_errs)

        for item in found:
            ch = item["channel"]
            open_ln = int(item["open_line"])
            body = item["body"]
            if ch == "EMAIL_READ":
                parsed, err = cls.parseReadJson(body)
                idx = len(raw_read) + 1
                raw_read.append(
                    {
                        "index": idx,
                        "content": (body or "{}") + "\n",
                        "error": err,
                        "line": 1,
                        "open_line": open_ln,
                    }
                )
                if err is not None or parsed is None:
                    errors.append(
                        {
                            "channel": "EMAIL_READ",
                            "rel_path": f"email_blocks/email_read_{idx:02d}.json",
                            "line": 1,
                            "open_line": open_ln,
                            "message": f"{err} (opened at line {open_ln})",
                        }
                    )
                else:
                    blocks["EMAIL_READ"].append(parsed)
            else:
                parsed, err = cls.parseDraftJson(body)
                idx = len(raw_draft) + 1
                raw_draft.append(
                    {
                        "index": idx,
                        "content": (body or "{}") + "\n",
                        "error": err,
                        "line": 1,
                        "open_line": open_ln,
                    }
                )
                if err is not None or parsed is None:
                    errors.append(
                        {
                            "channel": "EMAIL_DRAFT",
                            "rel_path": f"email_blocks/email_draft_{idx:02d}.json",
                            "line": 1,
                            "open_line": open_ln,
                            "message": f"{err} (opened at line {open_ln})",
                        }
                    )
                else:
                    blocks["EMAIL_DRAFT"].append(parsed)

        parse_res["errors"] = errors
        parse_res["ok"] = len(errors) == 0
        parse_res["error_summary"] = cls._formatErrors(errors)
        return parse_res
