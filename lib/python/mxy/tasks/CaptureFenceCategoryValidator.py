"""Single-category Mode B fence validator with historical replay compatibility."""

import re
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from .CaptureFilenameGate import CaptureFilenameGate


class CaptureFenceCategoryValidator:
    """Validates single-category Mode B fences with historical replay support."""

    CATEGORY_ORDER: Tuple[str, ...] = (
        "write",
        "discovery",
        "exec",
        "attach",
        "sprint",
        "form",
        "email_draft",
    )
    CHANNEL_TO_CATEGORY: Dict[str, str] = {
        "FILE": "write",
        "FILE_PART": "write",
        "PATCH": "write",
        "APPEND": "write",
        "SPRINT_UPDATE": "write",
        "MEM": "write",
        "RFQ": "write",
        "JSON": "write",
        "TODO": "write",
        "REM": "write",
        "ADD": "write",
        "READ": "discovery",
        "PROBE": "discovery",
        "EMAIL_READ": "discovery",
        "EXEC": "exec",
        "ATTACH": "attach",
        "SPRINT": "sprint",
        "SPRINT_SEED": "sprint",
        "FORM": "form",
        "EMAIL_DRAFT": "email_draft",
    }
    HISTORICAL_COMPANION_CATEGORIES = frozenset({"write", "attach", "exec"})

    _OUTER_FENCE_OPEN_RE = re.compile(r"^(`{3,6}|~{3,6})[A-Za-z0-9_+-]*\s*$")
    _INLINE_READ_RE = re.compile(
        r"^(?:\[READ\]\s+.+|\[READ:[^\]]+\](?:\s*\[/READ(?::[^\]]*)?\])?)$",
        re.IGNORECASE,
    )
    _COLON_OPEN_RE = re.compile(r"^\[(FILE|PATCH|APPEND|RFQ)(?::([^\]]*))?\]$", re.IGNORECASE)
    _COLON_CLOSE_RE = re.compile(r"^\[/(FILE|PATCH|APPEND|RFQ)(?::([^\]]*))?\]$", re.IGNORECASE)
    _SIMPLE_OPEN_RE = re.compile(
        r"^\[(TODO|REM|ADD|MEM|JSON|PROBE|READ|EMAIL_READ|EMAIL_DRAFT|EXEC|ATTACH|SPRINT|SPRINT_UPDATE|FORM)\]$",
        re.IGNORECASE,
    )
    _SIMPLE_CLOSE_RE = re.compile(
        r"^\[/(TODO|REM|ADD|MEM|JSON|PROBE|READ|EMAIL_READ|EMAIL_DRAFT|EXEC|ATTACH|SPRINT|SPRINT_UPDATE|FORM)\]$",
        re.IGNORECASE,
    )
    _PART_SPEC_RE = re.compile(
        r"^(.*?)(?:[ ]+|;)(?:PART[ ]*=[ ]*|PART[ ]+)?([0-9]+)/([0-9]+)$",
        re.IGNORECASE,
    )

    @classmethod
    def classifyChannel(cls, channel: str) -> Optional[str]:
        """Map a Mode B channel token onto its canonical fence category, or None."""
        key = str(channel or "").strip().upper()
        return cls.CHANNEL_TO_CATEGORY.get(key)

    @classmethod
    def collectCategories(cls, parse_or_blocks: Mapping[str, Any]) -> Dict[str, List[str]]:
        """Extract ordered category-to-channels mapping from parsed Mode B data."""
        has_nested = isinstance(parse_or_blocks.get("blocks"), Mapping)
        blocks: Mapping[str, Any] = (
            parse_or_blocks["blocks"] if has_nested else parse_or_blocks
        )
        meta: Mapping[str, Any] = parse_or_blocks if has_nested else {}

        has_rfq = bool(blocks.get("RFQ") or meta.get("raw_rfq_blocks"))
        channel_flags: Tuple[Tuple[str, bool], ...] = (
            ("FILE", bool(blocks.get("FILE") or meta.get("quarantine_files"))),
            ("FILE_PART", bool(blocks.get("FILE_PART"))),
            ("PATCH", bool(blocks.get("PATCH") or meta.get("raw_patch_blocks"))),
            ("APPEND", bool(blocks.get("APPEND") or meta.get("raw_append_blocks"))),
            (
                "SPRINT_UPDATE",
                bool(blocks.get("SPRINT_UPDATE") or meta.get("raw_sprint_update_blocks")),
            ),
            ("MEM", bool(blocks.get("MEM") or meta.get("raw_mem_blocks"))),
            ("RFQ", has_rfq),
            (
                "JSON",
                bool((blocks.get("JSON") or meta.get("raw_json_blocks")) and not has_rfq),
            ),
            ("TODO", bool(blocks.get("TODO"))),
            ("REM", bool(blocks.get("REM"))),
            ("ADD", bool(blocks.get("ADD"))),
            ("READ", bool(blocks.get("READ") or meta.get("raw_read_blocks"))),
            ("PROBE", bool(blocks.get("PROBE") or meta.get("raw_probe_blocks"))),
            (
                "EMAIL_READ",
                bool(blocks.get("EMAIL_READ") or meta.get("raw_email_read_blocks")),
            ),
            ("EXEC", bool(blocks.get("EXEC") or meta.get("raw_exec_blocks"))),
            ("ATTACH", bool(blocks.get("ATTACH") or meta.get("raw_attach_blocks"))),
            ("SPRINT", bool(blocks.get("SPRINT") or meta.get("raw_sprint_blocks"))),
            (
                "SPRINT_SEED",
                bool(blocks.get("SPRINT_SEED") or meta.get("raw_sprint_seed_blocks")),
            ),
            ("FORM", bool(blocks.get("FORM") or meta.get("raw_form_blocks"))),
            (
                "EMAIL_DRAFT",
                bool(blocks.get("EMAIL_DRAFT") or meta.get("raw_email_draft_blocks")),
            ),
        )
        grouped: Dict[str, List[str]] = {}
        for ch_name, is_present in channel_flags:
            if not is_present:
                continue
            cat = cls.CHANNEL_TO_CATEGORY[ch_name]
            grouped.setdefault(cat, []).append(ch_name)
        return {c: grouped[c] for c in cls.CATEGORY_ORDER if c in grouped}

    @classmethod
    def _strip_outer_wrapper(cls, lines: List[str]) -> List[str]:
        """Strip a single outer 3..6-backtick or tilde fence wrapper around lines."""
        first, last = 0, len(lines) - 1
        while first < last and not lines[first].strip():
            first += 1
        while last > first and not lines[last].strip():
            last -= 1
        if last <= first:
            return lines
        m_open = cls._OUTER_FENCE_OPEN_RE.match(lines[first].strip())
        if m_open is None:
            return lines
        tok = m_open.group(1)
        close_str = lines[last].strip()
        if len(close_str) >= len(tok) and close_str == tok[0] * len(close_str):
            return lines[first + 1 : last]
        return lines

    @classmethod
    def _normalize_colon_arg(cls, kind: str, raw_arg: Optional[str]) -> Tuple[str, str]:
        """Extract clean path/slug argument and resolve FILE vs FILE_PART channel."""
        arg = str(raw_arg or "").strip()
        if kind == "FILE":
            m_part = cls._PART_SPEC_RE.match(arg)
            if m_part is not None:
                return "FILE_PART", m_part.group(1).strip()
        return kind, arg

    @classmethod
    def scanRawFenceChannels(cls, raw_text: str) -> List[str]:
        """Scan top-level Mode B channels in raw fence text ignoring code bodies."""
        norm = str(raw_text or "").replace("\r\n", "\n").replace("\r", "\n")
        lines = cls._strip_outer_wrapper(norm.splitlines())
        channels: List[str] = []
        open_tag: Optional[str] = None
        open_arg = ""
        inner_ticks = 0

        def _add(ch: str) -> None:
            if ch not in channels:
                channels.append(ch)

        for raw_ln in lines:
            s = raw_ln.strip()
            if open_tag in ("FILE", "PATCH", "APPEND"):
                m_c = cls._COLON_CLOSE_RE.match(s)
                if m_c and m_c.group(1).upper() == open_tag:
                    _, c_arg = cls._normalize_colon_arg(open_tag, m_c.group(2))
                    if not c_arg or not open_arg or c_arg.lower() == open_arg.lower():
                        open_tag, open_arg = None, ""
                continue
            if s.startswith("```"):
                n_t = len(s) - len(s.lstrip("`"))
                if inner_ticks == 0:
                    inner_ticks = n_t
                elif n_t >= inner_ticks and s == "`" * n_t:
                    inner_ticks = 0
                continue
            if inner_ticks > 0:
                continue
            if open_tag is None:
                if cls._INLINE_READ_RE.match(s):
                    _add("READ")
                    continue
                m_co = cls._COLON_OPEN_RE.match(s)
                if m_co:
                    base_k = m_co.group(1).upper()
                    if base_k != "RFQ" and not (m_co.group(2) or "").strip():
                        continue
                    eff_ch, clean_arg = cls._normalize_colon_arg(base_k, m_co.group(2))
                    _add(eff_ch)
                    open_tag, open_arg = base_k, clean_arg
                    continue
                m_so = cls._SIMPLE_OPEN_RE.match(s)
                if m_so:
                    open_tag = m_so.group(1).upper()
                    _add(open_tag)
            elif open_tag == "RFQ":
                m_rc = cls._COLON_CLOSE_RE.match(s)
                if m_rc and m_rc.group(1).upper() == "RFQ":
                    c_slug = (m_rc.group(2) or "").strip()
                    if not c_slug or not open_arg or c_slug.lower() == open_arg.lower():
                        open_tag, open_arg = None, ""
            else:
                m_sc = cls._SIMPLE_CLOSE_RE.match(s)
                if m_sc and m_sc.group(1).upper() == open_tag:
                    open_tag = None
        return channels

    @classmethod
    def validateCategories(
        cls,
        category_channels: Mapping[str, Sequence[str]],
        allow_historical_replay: bool = False,
    ) -> Tuple[Optional[str], Optional[Dict[str, Any]]]:
        """Enforce single-category purity unless historical replay permits mix."""
        cats = [c for c in cls.CATEGORY_ORDER if category_channels.get(c)]
        if len(cats) <= 1:
            return (cats[0] if cats else None), None
        if allow_historical_replay and set(cats).issubset(cls.HISTORICAL_COMPANION_CATEGORIES):
            return ("write" if "write" in cats else cats[0]), None

        if "sprint" in cats:
            err_channel = "SPRINT"
            rule_suffix = " (Turn-0 Zero-Code Planning rule)"
        elif "discovery" in cats:
            err_channel = str(category_channels["discovery"][0])
            rule_suffix = " (Zero Blind Patching rule)"
        elif "email_draft" in cats:
            err_channel = "EMAIL_DRAFT"
            rule_suffix = " (Human-gated email staging rule)"
        elif "form" in cats:
            err_channel, rule_suffix = "FORM", ""
        elif "exec" in cats:
            err_channel, rule_suffix = "EXEC", ""
        elif "attach" in cats:
            err_channel, rule_suffix = "ATTACH", ""
        else:
            err_channel, rule_suffix = str(category_channels[cats[-1]][0]), ""

        parts = [
            f"{cat} ({', '.join('[' + ch + ']' for ch in category_channels[cat])})"
            for cat in cats
        ]
        msg = (
            "Cannot mix multiple Mode B fence categories in one capture block: "
            f"{' + '.join(parts)}{rule_suffix}. Single-category Mode B fence rule: "
            "emit separate 5-backtick fences (one category per fence)."
        )
        return None, {
            "channel": err_channel,
            "rel_path": None,
            "line": 1,
            "open_line": 1,
            "categories": cats,
            "message": msg,
        }

    @classmethod
    def validateParseResult(
        cls,
        parse_or_blocks: Mapping[str, Any],
        allow_historical_replay: bool = False,
    ) -> Tuple[Optional[str], Optional[str]]:
        """Validate a parsed blocks or quarantine dict for single-category purity."""
        cat_map = cls.collectCategories(parse_or_blocks)
        cat, err = cls.validateCategories(
            cat_map, allow_historical_replay=allow_historical_replay
        )
        return cat, (str(err["message"]) if err is not None else None)

    @classmethod
    def validateRawFence(
        cls, raw_text: str, allow_historical_replay: bool = False
    ) -> Tuple[Optional[str], Optional[str]]:
        """Validate raw Mode B fence text for single-category purity."""
        channels = cls.scanRawFenceChannels(raw_text)
        grouped: Dict[str, List[str]] = {}
        for ch in channels:
            cat = cls.classifyChannel(ch)
            if cat is not None:
                grouped.setdefault(cat, []).append(ch)
        ordered = {c: grouped[c] for c in cls.CATEGORY_ORDER if c in grouped}
        cat, err = cls.validateCategories(
            ordered, allow_historical_replay=allow_historical_replay
        )
        return cat, (str(err["message"]) if err is not None else None)

    @classmethod
    def reconcileParseResult(
        cls,
        parse_res: Dict[str, Any],
        allow_historical_replay: bool = False,
    ) -> Dict[str, Any]:
        """Stamp fence category metadata, category errors, and new-file '_and_' gate."""
        cat_map = cls.collectCategories(parse_res)
        parse_res["fence_categories"] = list(cat_map.keys())
        cat, err = cls.validateCategories(
            cat_map, allow_historical_replay=allow_historical_replay
        )
        parse_res["fence_category"] = cat
        if err is not None:
            errors = list(parse_res.get("errors") or [])
            already_flagged = any(
                "Cannot mix " in str(item.get("message") or "") for item in errors
            )
            if not already_flagged:
                errors.append(err)
                parse_res["errors"] = errors
            parse_res["ok"] = len(errors) == 0
            if not errors:
                parse_res["error_summary"] = None
            elif len(errors) == 1:
                parse_res["error_summary"] = str(errors[0]["message"])
            else:
                summary_lines = [f"{len(errors)} validation errors found:"]
                for idx, item in enumerate(errors, 1):
                    summary_lines.append(f"  [{idx}] {item['message']}")
                parse_res["error_summary"] = "\n".join(summary_lines)
        return CaptureFilenameGate.reconcileParseResult(parse_res)
