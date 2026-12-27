"""Normalizer and validator for canonical [RFQ] / [RFQ:<project>] and legacy [JSON] blocks."""

import json
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple


class RfqCaptureNormalizer:
    """Validates [RFQ] / [RFQ:<project>] tag parity, stamps project_slug, and syncs blocks['RFQ']."""

    SAFE_SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")

    @classmethod
    def is_valid_project_slug(cls, raw_slug: str) -> bool:
        """Return True if raw_slug is a safe non-empty project identifier."""
        return bool(cls.SAFE_SLUG_RE.match(str(raw_slug or "").strip()))

    @classmethod
    def strip_tag_decorations(cls, raw_line: str, validator: Any) -> str:
        """Strip outer Markdown list/heading/bold/backtick wrappers matching CaptureParser."""
        s = validator.unescape_brackets(raw_line.strip())
        while s.startswith("#") or s.startswith("="):
            s = s[1 :].strip()
        if s.endswith("==="):
            s = s[: -3].strip()
        if s.startswith("**") and s.endswith("**") and len(s) > 4:
            s = s[2 : -2].strip()
        if s.startswith("`") and s.endswith("`") and len(s) > 2:
            s = s[1 : -1].strip()
        return s

    @classmethod
    def match_rfq_or_json_tag(
        cls, cleaned_line: str
    ) -> Optional[Tuple[str, str, Optional[str]]]:
        """Classify cleaned_line as ('OPEN'|'CLOSE', 'RFQ'|'JSON', optional_slug) or None."""
        up = cleaned_line.upper()
        if up == "[RFQ]":
            return "OPEN", "RFQ", None
        if up.startswith("[RFQ:") and cleaned_line.endswith("]"):
            return "OPEN", "RFQ", cleaned_line[5 : -1].strip()
        if up == "[/RFQ]":
            return "CLOSE", "RFQ", None
        if up.startswith("[/RFQ:") and cleaned_line.endswith("]"):
            return "CLOSE", "RFQ", cleaned_line[6 : -1].strip()
        if up == "[JSON]":
            return "OPEN", "JSON", None
        if up == "[/JSON]":
            return "CLOSE", "JSON", None
        return None

    @classmethod
    def scan_top_level_envelopes(
        cls, clean_lines: Sequence[str], parser: Any
    ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        """Scan outer-fence-stripped lines for top-level [RFQ] and [JSON] block envelopes."""
        envelopes: List[Dict[str, Any]] = []
        extra_errors: List[Dict[str, Any]] = []
        inner_ticks = 0
        other_open_tag: Optional[str] = None
        active_env: Optional[Dict[str, Any]] = None

        for line_no, raw_ln in enumerate(clean_lines, 1):
            stripped = raw_ln.strip()
            tick_cnt = parser.validator.count_leading_backticks(stripped)
            if tick_cnt >= 3:
                if inner_ticks == 0:
                    inner_ticks = tick_cnt
                elif tick_cnt >= inner_ticks and stripped == ("`" * tick_cnt):
                    inner_ticks = 0
                if active_env is not None:
                    active_env["buf"].append(raw_ln)
                continue
            if inner_ticks > 0:
                if active_env is not None:
                    active_env["buf"].append(raw_ln)
                continue

            cleaned = cls.strip_tag_decorations(raw_ln, parser.validator)
            rfq_tok = cls.match_rfq_or_json_tag(cleaned)

            if other_open_tag is not None:
                act, t_name, _t_arg = parser.match_tag_line(raw_ln)
                if act == "CLOSE" and t_name == other_open_tag and rfq_tok is None:
                    other_open_tag = None
                continue

            if active_env is None:
                if rfq_tok is not None and rfq_tok[0] == "OPEN":
                    active_env = {
                        "open_kind": rfq_tok[1],
                        "open_slug": rfq_tok[2],
                        "open_line": line_no,
                        "close_kind": None,
                        "close_slug": None,
                        "buf": [],
                    }
                    continue
                act, t_name, _t_arg = parser.match_tag_line(raw_ln)
                if act == "OPEN" and t_name is not None:
                    other_open_tag = t_name
                continue

            if rfq_tok is not None and rfq_tok[0] == "CLOSE":
                active_env["close_kind"] = rfq_tok[1]
                active_env["close_slug"] = rfq_tok[2]
                active_env["has_body"] = bool("\n".join(active_env["buf"]).strip())
                del active_env["buf"]
                cls._validate_envelope_headers(active_env, extra_errors)
                envelopes.append(active_env)
                active_env = None
            else:
                active_env["buf"].append(raw_ln)

        return envelopes, extra_errors

    @classmethod
    def _validate_envelope_headers(
        cls, env: Dict[str, Any], errors_out: List[Dict[str, Any]]
    ) -> None:
        """Record tag-family mismatch or invalid [RFQ:<slug>] header errors on env."""
        open_k = env["open_kind"]
        close_k = env["close_kind"]
        open_s = env["open_slug"]
        close_s = env["close_slug"]
        open_ln = int(env["open_line"])
        header_err: Optional[str] = None

        if open_k != close_k:
            header_err = (
                f"Mismatched closing tag [/{close_k}] for [{open_k}] opened at line {open_ln}."
            )
        elif open_k == "RFQ":
            if open_s is not None and not cls.is_valid_project_slug(open_s):
                header_err = (
                    f"Invalid or empty project slug in [RFQ:{open_s}] at line {open_ln}; "
                    "expected [RFQ] or [RFQ:<project>]."
                )
            elif close_s is not None:
                if not cls.is_valid_project_slug(close_s):
                    header_err = f"Invalid project slug in [/RFQ:{close_s}] (opened at line {open_ln})."
                elif open_s is None or close_s.lower() != open_s.lower():
                    shown_open = f"RFQ:{open_s}" if open_s else "RFQ"
                    header_err = (
                        f"Mismatched closing tag [/RFQ:{close_s}] for [{shown_open}] "
                        f"opened at line {open_ln}."
                    )

        env["header_error"] = header_err
        if header_err is not None:
            errors_out.append(
                {
                    "channel": "RFQ" if open_k == "RFQ" else "JSON",
                    "rel_path": None,
                    "line": 1,
                    "open_line": open_ln,
                    "message": header_err,
                }
            )

    @classmethod
    def _apply_envelope_stamping(
        cls,
        envelopes: Sequence[Dict[str, Any]],
        blocks_json: List[str],
        raw_json_blocks: List[Dict[str, Any]],
        errors: List[Dict[str, Any]],
    ) -> List[str]:
        """Stamp project_slug on valid [RFQ:<project>] dicts and filter invalid blocks."""
        non_empty = [e for e in envelopes if e.get("has_body")]
        kept_json: List[str] = []
        valid_cursor = 0

        for raw_idx, raw_entry in enumerate(raw_json_blocks):
            env = non_empty[raw_idx] if raw_idx < len(non_empty) else None
            if raw_entry.get("error") is not None:
                continue
            if valid_cursor >= len(blocks_json):
                break
            cur_formatted = blocks_json[valid_cursor]
            valid_cursor += 1

            if env is None:
                kept_json.append(cur_formatted)
                continue
            if env.get("header_error") is not None:
                raw_entry["error"] = env["header_error"]
                continue

            open_slug = env.get("open_slug")
            if env.get("open_kind") == "RFQ" and open_slug:
                norm_slug = str(open_slug).strip().lower()
                parsed_obj = json.loads(cur_formatted)
                if not isinstance(parsed_obj, dict):
                    msg = (
                        f"[RFQ:{norm_slug}] payload must be a JSON object so project_slug "
                        f"can be stamped (opened at line {env['open_line']})."
                    )
                    raw_entry["error"] = msg
                    errors.append(
                        {
                            "channel": "RFQ",
                            "rel_path": f"json_blocks/json_{int(raw_entry['index']):02d}.json",
                            "line": 1,
                            "open_line": int(env["open_line"]),
                            "message": msg,
                        }
                    )
                    continue
                existing = str(parsed_obj.get("project_slug") or "").strip()
                if existing and existing.lower() != norm_slug:
                    msg = (
                        f"Conflicting project_slug {existing!r} inside [RFQ:{norm_slug}] "
                        f"block (opened at line {env['open_line']})."
                    )
                    raw_entry["error"] = msg
                    errors.append(
                        {
                            "channel": "RFQ",
                            "rel_path": f"json_blocks/json_{int(raw_entry['index']):02d}.json",
                            "line": 1,
                            "open_line": int(env["open_line"]),
                            "message": msg,
                        }
                    )
                    continue
                if not existing:
                    parsed_obj = {"project_slug": norm_slug, **parsed_obj}
                    cur_formatted = json.dumps(parsed_obj, indent=2, ensure_ascii=False)
                    raw_entry["content"] = cur_formatted + "\n"

            kept_json.append(cur_formatted)

        return kept_json

    @classmethod
    def reconcile_parse_result(
        cls, raw_text: str, parse_res: Dict[str, Any], parser: Any
    ) -> Dict[str, Any]:
        """Reconcile [RFQ] / [RFQ:<project>] blocks and mirror blocks['RFQ'] == blocks['JSON']."""
        bom = getattr(parser.validator, "BOM", "\ufeff")
        no_bom = raw_text[1 :] if raw_text.startswith(bom) else raw_text
        clean_lines = parser.validator.strip_outer_fence(
            no_bom.replace("\r\n", "\n").replace("\r", "\n").splitlines()
        )
        envelopes, header_errors = cls.scan_top_level_envelopes(clean_lines, parser)
        errors: List[Dict[str, Any]] = list(parse_res.get("errors") or [])
        errors.extend(header_errors)

        blocks = parse_res.get("blocks") or {}
        raw_json_blocks: List[Dict[str, Any]] = list(parse_res.get("raw_json_blocks") or [])
        updated_json = cls._apply_envelope_stamping(
            envelopes, list(blocks.get("JSON") or []), raw_json_blocks, errors
        )
        blocks["JSON"] = updated_json
        blocks["RFQ"] = list(updated_json)
        parse_res["raw_rfq_blocks"] = list(raw_json_blocks)
        parse_res["errors"] = errors
        parse_res["ok"] = len(errors) == 0
        parse_res["error_summary"] = parser.format_errors_summary(errors)
        return parse_res
