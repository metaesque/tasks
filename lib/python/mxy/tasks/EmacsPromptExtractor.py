"""Fence-safe <= 76-col @@PROMPT / @@EXEC span and Mode B [EXEC] envelope parser."""

import re
import shlex
import sys
import textwrap
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_TODO_LIB = Path(__file__).resolve().parents[2]
_COMMON_LIB = Path(__file__).resolve().parents[5] / "core" / "lib" / "python"
for _p in (_TODO_LIB, _COMMON_LIB):
    if _p.is_dir() and str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from mxy.core.workspace.BaseWorkspacePaths import BaseWorkspacePaths  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class EmacsPromptExtractor:
    """Extracts <= 76-col @@PROMPT / @@EXEC spans and Mode B [EXEC] envelopes safely."""

    MAX_SPAN_COLUMNS = 76
    VALID_GEARS = ("XHIGH", "HIGH", "MED", "LOW", "NONE")
    VALID_TARGETS = ("current", "new", "window")
    SYMBOLIC_TARGET_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]{0,63}$")
    OPEN_SPAN_RE = re.compile(r"^@@(PROMPT|EXEC)(?:\s+(.*))?$")
    CLOSE_SPAN_RE = re.compile(
        r"^@@(?:END(?:_(?:PROMPT|EXEC))?|/(?:PROMPT|EXEC))(?:\s+[-=]+)?\s*$"
    )
    FENCE_LINE_RE = re.compile(r"^\s*(`{3,6}|~{3,6})(.*)$")
    EXEC_OPEN_RE = re.compile(r"^[EXEC]$", re.IGNORECASE)
    EXEC_CLOSE_RE = re.compile(r"^\[/EXEC\]$", re.IGNORECASE)
    RULE_TAIL_RE = re.compile(r"(?:\s+[-=]{2,})\s*$")
    SLASH_PROVIDER_MODELS: Dict[str, Dict[str, Dict[str, Any]]] = {
        "gemini": {
            "carbon": {"provider": "gemini", "model_key": "carbon", "model": "4 Carbon", "model_slug": "4-carbon", "default_gear": "HIGH", "supports_thinking": True},
            "neon": {"provider": "gemini", "model_key": "neon", "model": "4 Neon", "model_slug": "4-neon", "default_gear": "HIGH", "supports_thinking": True},
            "hydrogen": {"provider": "gemini", "model_key": "hydrogen", "model": "4 Hydrogen", "model_slug": "4-hydrogen", "default_gear": "LOW", "supports_thinking": True},
            "argon": {"provider": "gemini", "model_key": "argon", "model": "4 Argon", "model_slug": "4-argon", "default_gear": "HIGH", "supports_thinking": True},
            "auto": {"provider": "gemini", "model_key": "auto", "model": "Auto", "model_slug": "auto", "default_gear": "MED", "supports_thinking": True},
        },
        "gemma": {
            "e4b": {"provider": "gemma", "model_key": "e4b", "model": "Gemma E4B", "model_slug": "gemma-e4b", "default_gear": "MED", "supports_thinking": True},
            "31b": {"provider": "gemma", "model_key": "31b", "model": "Gemma 31B", "model_slug": "gemma-31b", "default_gear": "HIGH", "supports_thinking": True},
        },
        "llama": {
            "scout": {"provider": "llama", "model_key": "scout", "model": "Llama Scout", "model_slug": "llama-scout", "default_gear": "NONE", "supports_thinking": False},
            "maverick": {"provider": "llama", "model_key": "maverick", "model": "Llama Maverick", "model_slug": "llama-maverick", "default_gear": "NONE", "supports_thinking": False},
        },
        "qwen": {
            "32b": {"provider": "qwen", "model_key": "32b", "model": "Qwen 32B", "model_slug": "qwen-32b", "default_gear": "NONE", "supports_thinking": False},
        },
        "claude": {
            "sonnet": {"provider": "claude", "model_key": "sonnet", "model": "Claude Sonnet", "model_slug": "claude-sonnet", "default_gear": "HIGH", "supports_thinking": True},
            "opus": {"provider": "claude", "model_key": "opus", "model": "Claude Opus", "model_slug": "claude-opus", "default_gear": "HIGH", "supports_thinking": True},
            "haiku": {"provider": "claude", "model_key": "haiku", "model": "Claude Haiku", "model_slug": "claude-haiku", "default_gear": "LOW", "supports_thinking": True},
        },
    }
    HOME_ROW_MODELS: Dict[str, Dict[str, Any]] = SLASH_PROVIDER_MODELS["gemini"]
    HOME_ROW_LEVELS: Dict[str, str] = {
        "xhigh": "XHIGH",
        "high": "HIGH",
        "medium": "MED",
        "med": "MED",
        "low": "LOW",
        "none": "NONE",
    }
    HOME_ROW_HEADER_RE = re.compile(
        r"^/(carbon|neon|hydrogen|argon|auto)"
        r"(?:[ \t]+(xhigh|high|medium|med|low|none)(?=[ \t]*(?:\r?\n|$)|[ \t]+\S)"
        r"|(?=[ \t]*(?:\r?\n|$)))",
        re.IGNORECASE,
    )
    HOME_ROW_STRIP_RE = re.compile(
        r"^/(?:carbon|neon|hydrogen|argon|auto)"
        r"(?:[ \t]+(?:xhigh|high|medium|med|low|none)(?:[ \t]*\r?\n|[ \t]+|$)"
        r"|[ \t]*(?:\r?\n|$))",
        re.IGNORECASE,
    )
    SLASH_PROVIDER_HEADER_RE = re.compile(
        r"^/(gemini|gemma|llama|qwen|claude)[ \t]+([a-z0-9][a-z0-9._-]{0,23})"
        r"(?:[ \t]+(xhigh|high|medium|med|low|none)(?=[ \t]*(?:\r?\n|$)|[ \t]+\S)"
        r"|(?=[ \t]*(?:\r?\n|$)))",
        re.IGNORECASE,
    )

    @classmethod
    def resolve_home_row_model(
        cls, raw_model: Optional[Any]
    ) -> Optional[Dict[str, Any]]:
        """Resolve a closed model token, slug, or label to canonical metadata."""
        clean = str(raw_model or "").strip()
        if not clean:
            return None
        probe = clean[1:].strip() if clean.startswith("/") and "/" not in clean[1:] else clean
        low = probe.lower()
        if low in cls.HOME_ROW_MODELS:
            return dict(cls.HOME_ROW_MODELS[low])
        slug = re.sub(r"[^a-z0-9]+", "-", low).strip("-")
        for models in cls.SLASH_PROVIDER_MODELS.values():
            for spec in models.values():
                if slug in (spec["model_slug"], spec["model_key"]) or low == spec["model"].lower():
                    return dict(spec)
        return {
            "provider": "gemini",
            "model_key": slug or low,
            "model": clean,
            "model_slug": slug or low,
            "default_gear": "HIGH",
            "supports_thinking": True,
        }

    @classmethod
    def parse_home_row_header(cls, raw_text: str) -> Optional[Dict[str, Any]]:
        """Parse a line-1 column-0 /[provider] <model> [level] header safely."""
        text = "" if raw_text is None else str(raw_text)
        m = cls.HOME_ROW_HEADER_RE.match(text)
        if m is not None:
            provider, m_key, raw_lvl = "gemini", m.group(1).lower(), (m.group(2) or "").lower()
        else:
            m = cls.SLASH_PROVIDER_HEADER_RE.match(text)
            if m is None:
                return None
            provider, m_key, raw_lvl = m.group(1).lower(), m.group(2).lower(), (m.group(3) or "").lower()
        spec = cls.SLASH_PROVIDER_MODELS.get(provider, {}).get(m_key)
        if spec is None:
            return None
        supports_th = bool(spec.get("supports_thinking", True))
        gear = cls.HOME_ROW_LEVELS.get(raw_lvl, "") if supports_th else ""
        eff_gear = (gear if gear else spec["default_gear"]) if supports_th else "NONE"
        stripped = re.sub(r"^(?:[ \t]*\r?\n|[ \t]+)", "", text[m.end() :], count=1).lstrip("\r\n")
        return {
            "provider": spec["provider"],
            "model_key": spec["model_key"],
            "model": spec["model"],
            "model_slug": spec["model_slug"],
            "supports_thinking": supports_th,
            "gear": gear,
            "default_gear": spec["default_gear"],
            "effective_gear": eff_gear,
            "has_explicit_gear": bool(gear),
            "allow_family_switch": True,
            "prompt_body": stripped,
        }

    @classmethod
    def parse_span_header_attrs(cls, raw_tail: str, kind: str) -> Dict[str, Any]:
        """Parse gear tags, /[provider] <model> headers, status, and span attrs."""
        cleaned = cls.RULE_TAIL_RE.sub("", (raw_tail or "").strip()).strip()
        attrs: Dict[str, Any] = {
            "gear": "NONE" if kind == "EXEC" else "MED",
            "provider": None, "model": None, "model_slug": None,
            "allow_family_switch": False, "target": "current", "cwd": ".",
            "chat_scope": None, "tab_id": None, "files": [], "pack_name": None,
            "mode": "stage", "focus_browser": False, "title": "", "status": "PENDING",
        }
        if not cleaned:
            return attrs
        try:
            tokens = shlex.split(cleaned)
        except ValueError:
            tokens = cleaned.split()
        saw_explicit_gear, idx = False, 0
        while idx < len(tokens):
            tok = tokens[idx]
            up_br = tok.strip().upper()
            if up_br in ("[XHIGH]", "[HIGH]", "[MED]", "[MEDIUM]", "[LOW]", "[NONE]"):
                g_val = up_br[1:-1]
                attrs["gear"] = "MED" if g_val == "MEDIUM" else g_val
                saw_explicit_gear, idx = True, idx + 1
                continue
            if kind == "PROMPT" and tok.startswith("/") and "/" not in tok[1:]:
                head = tok[1:].lower()
                spec, step = (cls.HOME_ROW_MODELS[head], 1) if head in cls.HOME_ROW_MODELS else (None, 0)
                if spec is None and head in cls.SLASH_PROVIDER_MODELS and idx + 1 < len(tokens):
                    nxt_m = tokens[idx + 1].lower()
                    if "=" not in nxt_m and nxt_m in cls.SLASH_PROVIDER_MODELS[head]:
                        spec, step = cls.SLASH_PROVIDER_MODELS[head][nxt_m], 2
                if spec is not None:
                    attrs["provider"], attrs["model"] = spec["provider"], spec["model"]
                    attrs["model_slug"], attrs["allow_family_switch"] = spec["model_slug"], True
                    nxt = tokens[idx + step] if idx + step < len(tokens) else ""
                    if nxt and "=" not in nxt and nxt.lower() in cls.HOME_ROW_LEVELS:
                        attrs["gear"] = cls.HOME_ROW_LEVELS[nxt.lower()] if spec["supports_thinking"] else "NONE"
                        saw_explicit_gear, idx = bool(spec["supports_thinking"]), idx + step + 1
                        continue
                    if not spec["supports_thinking"]:
                        attrs["gear"] = "NONE"
                    elif not saw_explicit_gear:
                        attrs["gear"] = spec["default_gear"]
                    idx += step
                    continue
            if "=" in tok:
                cls._apply_span_kv_attr(attrs, tok, saw_explicit_gear)
                if tok.partition("=")[0].strip().lower() == "gear":
                    saw_explicit_gear = True
            idx += 1
        return attrs

    @classmethod
    def _apply_span_kv_attr(
        cls, attrs: Dict[str, Any], tok: str, saw_explicit_gear: bool
    ) -> None:
        k_raw, _, v_raw = tok.partition("=")
        key, val = k_raw.strip().lower(), v_raw.strip()
        if key == "gear":
            g_up = "MED" if val.upper().strip("[]") == "MEDIUM" else val.upper().strip("[]")
            if g_up in cls.VALID_GEARS:
                attrs["gear"] = g_up
        elif key == "model" and val:
            m_spec = cls.resolve_home_row_model(val)
            if m_spec is not None:
                attrs["provider"] = m_spec.get("provider", "gemini")
                attrs["model"] = m_spec["model"]
                attrs["model_slug"] = m_spec["model_slug"]
                attrs["allow_family_switch"] = True
                if not saw_explicit_gear and val.lower() in cls.HOME_ROW_MODELS:
                    attrs["gear"] = m_spec["default_gear"]
        elif key == "allow_family_switch":
            attrs["allow_family_switch"] = val.lower() in ("1", "true", "yes", "on")
        elif key == "target" and val:
            low_t = val.lower()
            if low_t in cls.VALID_TARGETS or (
                cls.SYMBOLIC_TARGET_RE.match(val) and ".." not in val
            ):
                attrs["target"] = low_t
        elif key == "cwd" and val:
            attrs["cwd"] = val
        elif key in ("chat_scope", "scope") and val:
            attrs["chat_scope"] = val
        elif key == "tab_id" and val:
            attrs["tab_id"] = int(val) if val.isdigit() else val
        elif key == "files" and val:
            attrs["files"] = [f.strip() for f in val.split(",") if f.strip()]
        elif key == "pack_name" and val:
            attrs["pack_name"] = val
        elif key == "mode" and val.lower() in ("stage", "send"):
            attrs["mode"] = val.lower()
        elif key == "focus_browser":
            attrs["focus_browser"] = val.lower() in ("1", "true", "yes", "on")
        elif key == "title":
            attrs["title"] = val
        elif key == "status" and val:
            attrs["status"] = val

    @classmethod
    def _advance_fence_state(
        cls, raw_line: str, active_fence: Optional[Tuple[str, int]]
    ) -> Tuple[Optional[Tuple[str, int]], bool]:
        m = cls.FENCE_LINE_RE.match(raw_line)
        if m is None:
            return active_fence, False
        marker = m.group(1)
        rest = m.group(2).strip()
        ch = marker[0]
        count = len(marker)
        if active_fence is None:
            return (ch, count), True
        f_ch, f_len = active_fence
        if ch == f_ch and count >= f_len and rest == "":
            return None, True
        return active_fence, False

    @classmethod
    def _extract_leading_body_files(
        cls, raw_lines: List[str], existing_files: List[str]
    ) -> Tuple[List[str], str]:
        merged: List[str] = list(existing_files)
        idx = 0
        total = len(raw_lines)
        saw_file_header = False
        while idx < total:
            stripped = raw_lines[idx].strip()
            if not stripped:
                if not saw_file_header:
                    idx += 1
                    continue
                idx += 1
                break
            m_file = re.match(r"^files?\s*:\s*(.+)$", stripped, re.IGNORECASE)
            if m_file is None:
                break
            saw_file_header = True
            for item in m_file.group(1).split(","):
                tok = item.strip()
                if tok and tok not in merged:
                    merged.append(tok)
            idx += 1
        if not saw_file_header:
            return merged, "\n".join(raw_lines).strip("\n")
        return merged, "\n".join(raw_lines[idx :]).strip("\n")

    @classmethod
    def _finalize_closed_span(
        cls,
        cur_span: Dict[str, Any],
        buf: List[str],
        line_no: int,
        paths: Optional[WorkspacePaths],
    ) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        attrs = dict(cur_span["attrs"])
        if cur_span["kind"] == "PROMPT":
            raw_joined = "\n".join(buf)
            body_hr = cls.parse_home_row_header(raw_joined)
            scan_lines = (
                body_hr["prompt_body"].split("\n")
                if body_hr is not None and body_hr["prompt_body"]
                else ([] if body_hr is not None else buf)
            )
            merged_files, body = cls._extract_leading_body_files(
                scan_lines, list(attrs.get("files") or [])
            )
            if body_hr is None and body:
                body_hr = cls.parse_home_row_header(body)
                if body_hr is not None:
                    body = body_hr["prompt_body"]
            if body_hr is not None:
                attrs["provider"] = body_hr["provider"]
                attrs["model"] = body_hr["model"]
                attrs["model_slug"] = body_hr["model_slug"]
                attrs["allow_family_switch"] = True
                attrs["gear"] = body_hr["effective_gear"]
            attrs["files"] = merged_files
        else:
            body = "\n".join(buf).strip("\n")
        entry: Dict[str, Any] = {
            "kind": cur_span["kind"],
            "start_line": cur_span["start_line"],
            "end_line": line_no,
            "attrs": attrs,
            "body": body,
        }
        if cur_span["kind"] == "EXEC":
            merged_raw = body
            cwd_attr = str(attrs.get("cwd") or ".")
            if cwd_attr != "." and not re.search(r"(?m)^\s*cwd\s*:", merged_raw):
                merged_raw = f"cwd: {cwd_attr}\n{merged_raw}"
            parsed_exec, exec_err = cls.parse_exec_payload(merged_raw, paths=paths)
            if exec_err is not None or parsed_exec is None:
                return None, f"{exec_err} (span at line {cur_span['start_line']})"
            entry["exec_spec"] = parsed_exec
            return entry, None
        if not body.strip() and not attrs.get("files"):
            return None, f"Empty @@PROMPT span opened at line {cur_span['start_line']}."
        return entry, None

    @classmethod
    def extract_spans(
        cls,
        raw_text: str,
        paths: Optional[WorkspacePaths] = None,
        strict_columns: bool = True,
    ) -> Tuple[List[Dict[str, Any]], Optional[str]]:
        """Extract all top-level fence-safe @@PROMPT and @@EXEC spans from raw_text."""
        norm = (raw_text or "").replace("\r\n", "\n").replace("\r", "\n")
        lines = norm.split("\n")
        spans: List[Dict[str, Any]] = []
        active_fence: Optional[Tuple[str, int]] = None
        cur_span: Optional[Dict[str, Any]] = None
        buf: List[str] = []

        for idx, line in enumerate(lines):
            line_no = idx + 1
            active_fence, is_fence_delim = cls._advance_fence_state(line, active_fence)
            if is_fence_delim or active_fence is not None:
                if cur_span is not None:
                    buf.append(line)
                continue

            m_open = cls.OPEN_SPAN_RE.match(line)
            if m_open is not None:
                if cur_span is not None:
                    return (
                        [],
                        f"Unclosed @@{cur_span['kind']} at line {cur_span['start_line']} "
                        f"before line {line_no}.",
                    )
                if strict_columns and len(line) > cls.MAX_SPAN_COLUMNS:
                    return (
                        [],
                        f"Span header at line {line_no} is {len(line)} cols "
                        f"(exceeds {cls.MAX_SPAN_COLUMNS}-col cap).",
                    )
                kind = m_open.group(1).upper()
                cur_span = {
                    "kind": kind,
                    "start_line": line_no,
                    "attrs": cls.parse_span_header_attrs(m_open.group(2) or "", kind),
                }
                buf = []
                continue

            if cur_span is not None and cls.CLOSE_SPAN_RE.match(line):
                if strict_columns and len(line) > cls.MAX_SPAN_COLUMNS:
                    return (
                        [],
                        f"Span closer at line {line_no} is {len(line)} cols "
                        f"(exceeds {cls.MAX_SPAN_COLUMNS}-col cap).",
                    )
                entry, fin_err = cls._finalize_closed_span(cur_span, buf, line_no, paths)
                if fin_err is not None or entry is None:
                    return [], fin_err
                spans.append(entry)
                cur_span = None
                buf = []
                continue

            if cur_span is not None:
                buf.append(line)

        if cur_span is not None:
            return (
                [],
                f"Unclosed @@{cur_span['kind']} span opened at line {cur_span['start_line']}.",
            )
        return spans, None

    @classmethod
    def extract_span_at_line(
        cls,
        raw_text: str,
        line_no: int = 1,
        kind: Optional[str] = None,
        paths: Optional[WorkspacePaths] = None,
    ) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        """Select the span enclosing 1-based line_no or nearest preceding matching span."""
        spans, err = cls.extract_spans(raw_text, paths=paths)
        if err is not None:
            return None, err
        want = kind.upper() if kind else None
        candidates = [s for s in spans if want is None or s["kind"] == want]
        if not candidates:
            label = f"@@{want}" if want else "@@PROMPT / @@EXEC"
            return None, f"No {label} span found in buffer."
        target_ln = max(1, int(line_no or 1))
        for sp in candidates:
            if int(sp["start_line"]) <= target_ln <= int(sp["end_line"]):
                return sp, None
        preceding = [sp for sp in candidates if int(sp["end_line"]) <= target_ln]
        if preceding:
            return preceding[-1], None
        return candidates[0], None

    @classmethod
    def _resolve_safe_exec_cwd(
        cls, cwd_rel: str, paths: Optional[WorkspacePaths]
    ) -> Tuple[Optional[str], Optional[str]]:
        clean_c = cwd_rel.strip()
        if (
            clean_c.startswith(("/", "~"))
            or "\\" in clean_c
            or ".." in Path(clean_c).parts
        ):
            return (
                None,
                f"Unsafe [EXEC] cwd '{cwd_rel}': traversal or absolute path forbidden.",
            )
        norm_cwd = re.sub(r"^(?:\./)+", "", clean_c).rstrip("/") or "."
        if paths is None or norm_cwd == ".":
            return norm_cwd, None
        resolved = BaseWorkspacePaths.resolve_contained_path(
            paths.projects_root, norm_cwd
        )
        if resolved is None:
            return (
                None,
                f"Unsafe [EXEC] cwd '{cwd_rel}': must stay inside PROJECTS_ROOT.",
            )
        return paths.format_rel(resolved), None

    @classmethod
    def _extract_exec_command(
        cls, rem_lines: List[str], comments: List[str]
    ) -> Tuple[Optional[str], Optional[str]]:
        non_empty_rem = [
            ln.strip()
            for ln in rem_lines
            if ln.strip() and not ln.strip().startswith("#")
        ]
        if not non_empty_rem:
            return None, "Empty [EXEC] command body: found only comments or headers."
        if all(ln.lower().startswith("cmd:") for ln in non_empty_rem):
            cmd_parts: List[str] = []
            for ln in rem_lines:
                st = ln.strip()
                if not st:
                    continue
                if st.startswith("#"):
                    comments.append(st.lstrip("#").strip())
                elif st.lower().startswith("cmd:"):
                    sub = st.split(":", 1)[1].strip()
                    if sub:
                        cmd_parts.append(sub)
            command = "\n".join(cmd_parts).strip()
        else:
            command = "\n".join(rem_lines).strip()
        if not command:
            return None, "Empty [EXEC] command after stripping cmd: prefix."
        return command, None

    @classmethod
    def parse_exec_payload(
        cls,
        raw_body: str,
        paths: Optional[WorkspacePaths] = None,
    ) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        """Parse and validate an [EXEC] or @@EXEC body into cwd, command, and comment."""
        norm = (raw_body or "").replace("\r\n", "\n").replace("\r", "\n").strip()
        if not norm:
            return None, "Empty [EXEC] block: at least one shell command is required."

        lines = norm.split("\n")
        cwd_rel = "."
        title = ""
        comments: List[str] = []
        body_start = 0

        for idx, raw_ln in enumerate(lines):
            s = raw_ln.strip()
            if not s:
                body_start = idx + 1
                continue
            if s.startswith("#"):
                comments.append(s.lstrip("#").strip())
                body_start = idx + 1
                continue
            low = s.lower()
            if low.startswith("cwd:"):
                cwd_val = s.split(":", 1)[1].strip()
                if not cwd_val:
                    return None, "Empty cwd: header inside [EXEC] block."
                cwd_rel = cwd_val
                body_start = idx + 1
                continue
            if low.startswith("title:"):
                title = s.split(":", 1)[1].strip()
                body_start = idx + 1
                continue
            break

        safe_cwd, cwd_err = cls._resolve_safe_exec_cwd(cwd_rel, paths)
        if cwd_err is not None or safe_cwd is None:
            return None, cwd_err
        command, cmd_err = cls._extract_exec_command(lines[body_start :], comments)
        if cmd_err is not None or command is None:
            return None, cmd_err

        return {
            "cwd": safe_cwd,
            "command": command,
            "comment": " | ".join(c for c in comments if c),
            "title": title or (comments[0] if comments else ""),
            "raw": norm,
        }, None

    @classmethod
    def _strip_outer_capture_fence(cls, lines: List[str]) -> List[str]:
        start = 0
        end = len(lines)
        while start < end and not lines[start].strip():
            start += 1
        while end > start and not lines[end - 1].strip():
            end -= 1
        if end - start >= 2:
            m_first = cls.FENCE_LINE_RE.match(lines[start].strip())
            m_last = cls.FENCE_LINE_RE.match(lines[end - 1].strip())
            if (
                m_first is not None
                and m_last is not None
                and m_first.group(1)[0] == m_last.group(1)[0]
                and len(m_first.group(1)) >= 5
                and len(m_last.group(1)) >= len(m_first.group(1))
                and m_last.group(2).strip() == ""
            ):
                return lines[start + 1 : end - 1]
        return lines

    @classmethod
    def extract_exec_envelopes(
        cls,
        raw_text: str,
        paths: Optional[WorkspacePaths] = None,
    ) -> Tuple[List[Dict[str, Any]], Optional[str]]:
        """Extract fence-safe Mode B [EXEC] ... [/EXEC] envelopes from raw_text."""
        norm = (raw_text or "").replace("\r\n", "\n").replace("\r", "\n")
        lines = cls._strip_outer_capture_fence(norm.split("\n"))
        envelopes: List[Dict[str, Any]] = []
        active_fence: Optional[Tuple[str, int]] = None
        in_exec = False
        open_line = 0
        buf: List[str] = []

        for idx, line in enumerate(lines):
            line_no = idx + 1
            active_fence, is_fence_delim = cls._advance_fence_state(line, active_fence)
            if is_fence_delim or active_fence is not None:
                if in_exec:
                    buf.append(line)
                continue
            stripped_up = line.strip().upper()
            if not in_exec and stripped_up == "[EXEC]":
                in_exec = True
                open_line = line_no
                buf = []
                continue
            if in_exec and stripped_up == "[/EXEC]":
                parsed, err = cls.parse_exec_payload("\n".join(buf), paths=paths)
                if err is not None or parsed is None:
                    return [], f"{err} (opened at line {open_line})"
                parsed["start_line"] = open_line
                parsed["end_line"] = line_no
                envelopes.append(parsed)
                in_exec = False
                buf = []
                continue
            if in_exec:
                buf.append(line)

        if in_exec:
            return [], f"Unclosed [EXEC] block opened at line {open_line}."
        return envelopes, None

    @classmethod
    def wrap_prose_76(cls, text: str, width: int = MAX_SPAN_COLUMNS) -> str:
        """Wrap plain prose paragraphs at <= 76 columns while preserving code fences."""
        eff_w = max(20, min(int(width), cls.MAX_SPAN_COLUMNS))
        lines = (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
        out: List[str] = []
        para: List[str] = []
        active_fence: Optional[Tuple[str, int]] = None

        def flush_para() -> None:
            if not para:
                return
            joined = " ".join(p.strip() for p in para if p.strip())
            if joined:
                out.extend(
                    textwrap.wrap(
                        joined,
                        width=eff_w,
                        break_long_words=False,
                        break_on_hyphens=False,
                    )
                )
            para.clear()

        for ln in lines:
            active_fence, is_delim = cls._advance_fence_state(ln, active_fence)
            if is_delim or active_fence is not None:
                flush_para()
                out.append(ln)
                continue
            st = ln.strip()
            if not st:
                flush_para()
                out.append("")
                continue
            if ln.startswith(("  ", "\t", "- ", "* ", "#", ">", "|")) or re.match(
                r"^\d+\.\s", st
            ):
                flush_para()
                out.append(ln)
                continue
            para.append(ln)
        flush_para()
        return "\n".join(out)

    @classmethod
    def format_prompt_span(
        cls,
        body: str = "",
        gear: str = "HIGH",
        target: str = "current",
        width: int = MAX_SPAN_COLUMNS,
    ) -> str:
        """Format a <= 76-column @@PROMPT ... @@END block ready for Emacs insertion."""
        eff_w = max(32, min(int(width), cls.MAX_SPAN_COLUMNS))
        gear_up = gear.upper().strip("[]") if gear else "HIGH"
        if gear_up not in cls.VALID_GEARS:
            gear_up = "HIGH"
        tgt = target.lower() if target and target.lower() in cls.VALID_TARGETS else "current"
        head_prefix = f"@@PROMPT [{gear_up}] target={tgt} "
        pad_h = max(0, eff_w - len(head_prefix))
        header = (head_prefix + ("-" * pad_h))[: eff_w].rstrip()
        close_prefix = "@@END "
        closer = close_prefix + ("-" * max(2, eff_w - len(close_prefix)))
        wrapped_body = cls.wrap_prose_76(body, width=eff_w) if body else ""
        return f"{header}\n{wrapped_body}\n{closer}\n"

    @classmethod
    def format_exec_span(
        cls,
        command: str = "",
        cwd: str = ".",
        width: int = MAX_SPAN_COLUMNS,
    ) -> str:
        """Format a <= 76-column @@EXEC ... @@END block ready for Emacs insertion."""
        eff_w = max(32, min(int(width), cls.MAX_SPAN_COLUMNS))
        clean_cwd = cwd.strip() or "."
        head_prefix = f"@@EXEC cwd={clean_cwd} "
        pad_h = max(0, eff_w - len(head_prefix))
        header = (head_prefix + ("-" * pad_h))[: eff_w].rstrip()
        close_prefix = "@@END "
        closer = close_prefix + ("-" * max(2, eff_w - len(close_prefix)))
        cmd_body = (command or "").strip("\n")
        return f"{header}\n{cmd_body}\n{closer}\n"

    @classmethod
    def stamp_span_header_status(
        cls,
        header_line: str,
        status_value: str,
        width: int = MAX_SPAN_COLUMNS,
    ) -> str:
        """Stamp status=VALUE onto an @@PROMPT or @@EXEC header line within <= 76 columns."""
        eff_w = max(32, min(int(width), cls.MAX_SPAN_COLUMNS))
        clean_line = (header_line or "").splitlines()[0].rstrip()
        m_open = cls.OPEN_SPAN_RE.match(clean_line)
        if m_open is None:
            raise ValueError("Target line is not an @@PROMPT or @@EXEC span header.")
        kind = m_open.group(1).upper()
        tail = cls.RULE_TAIL_RE.sub("", (m_open.group(2) or "").strip()).strip()
        tail_no_status = re.sub(r"(?:^|\s+)status=\S+", "", tail).strip()
        clean_status = re.sub(r"\s+", "", str(status_value or "PENDING").strip()) or "PENDING"
        status_tok = f"status={clean_status}"

        core = (
            f"@@{kind} {tail_no_status} {status_tok}"
            if tail_no_status
            else f"@@{kind} {status_tok}"
        )
        if len(core) > eff_w and tail_no_status:
            pruned_tail = re.sub(r'(?:^|\s+)title=(?:"[^"]*"|\'[^\']*\'|\S+)', "", tail_no_status).strip()
            core = f"@@{kind} {pruned_tail} {status_tok}" if pruned_tail else f"@@{kind} {status_tok}"
        if len(core) > eff_w:
            attrs = cls.parse_span_header_attrs(tail_no_status, kind)
            gear_part = f" [{attrs['gear']}]" if kind == "PROMPT" else ""
            loc_part = f" cwd={attrs['cwd']}" if kind == "EXEC" else f" target={attrs['target']}"
            core = f"@@{kind}{gear_part}{loc_part} {status_tok}"
        if len(core) > eff_w:
            return f"@@{kind} {status_tok}"[: eff_w].rstrip()
        rem = eff_w - len(core)
        if rem >= 3:
            return f"{core} {'-' * (rem - 1)}"
        return core
