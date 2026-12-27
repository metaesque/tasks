"""Strict 5-backtick capture parser with multi-error collection and quarantine extraction."""

import datetime
import hashlib
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from mxy.tasks.CodeValidator import CodeValidator
from mxy.tasks.JsonPatchApplier import JsonPatchApplier
from mxy.tasks.PatchFormatRegistry import PatchFormatRegistry
from mxy.tasks.SymbolPatchApplier import SymbolPatchApplier
from mxy.tasks.WorkspacePaths import WorkspacePaths


class CaptureParser:
    """Parses [FILE], [FILE PART=k/N], [PATCH], [JSON], [TODO], [REM], [ADD], [PROBE], [READ], [ATTACH], [SPRINT], and [SPRINT_UPDATE]."""

    SIMPLE_TAGS = (
        "TODO", "REM", "ADD", "JSON", "PROBE", "READ", "ATTACH", "SPRINT", "SPRINT_UPDATE",
    )
    ZERO_BYTE_MARKERS = frozenset({".gitkeep", "__init__.py"})
    VALID_EXTS = (".md", ".markdown", ".txt", ".text")
    VALID_ATTACH_TARGETS = ("new", "current")
    VALID_ATTACH_MODES = ("auto", "pack", "individual")
    VALID_ATTACH_GEARS = ("HIGH", "MED", "LOW", "NONE")
    VALID_SPRINT_GEARS = ("HIGH", "MED", "LOW")
    VALID_AUTONOMY_MODES = ("yolo", "manual")
    VALID_SPRINT_UPDATE_OPS = (
        "split_current", "insert_next", "append", "replace_remaining", "append_manual_actions",
    )
    DEFAULT_MAX_DISCOVERY_TURNS = 1
    MIN_DISCOVERY_TURNS = 0
    MAX_DISCOVERY_TURNS = 3
    MAX_READ_FILES = 24
    MAX_INDIVIDUAL_ATTACH_FILES = 9
    MAX_SPRINT_BATCHES = 32
    SPRINT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$")
    BATCH_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,23}$")
    PROJECT_SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,47}$")
    INT_STR_RE = re.compile(r"^-?\d+$")
    READ_BULLET_PREFIX_RE = re.compile(r"^(?:[-*+]\s+|\d+[.)]\s+)")
    INLINE_READ_COLON_RE = re.compile(
        r"^\[READ:([^\]]*)\](?:\s*\[/READ(?::[^\]]*)?\])?$", re.IGNORECASE
    )
    INLINE_READ_SPACE_RE = re.compile(r"^\[READ\]\s+(.+)$", re.IGNORECASE)
    TRAILING_CLOSE_READ_RE = re.compile(r"\s*\[/READ\]$", re.IGNORECASE)
    PART_SPEC_RE = re.compile(
        r"^(.*?)(?:[ ]+|;)(?:PART[ ]*=[ ]*|PART[ ]+)?([0-9]+)/([0-9]+)$",
        re.IGNORECASE,
    )
    LINE_WORD_RE = re.compile(r"\bline\s+(\d+)\b", re.IGNORECASE)
    COLON_LINE_RE = re.compile(
        r"\.(?:js|mjs|cjs|ts|tsx|jsx|py|json):(\d+)\b",
        re.IGNORECASE,
    )

    def __init__(self, paths: WorkspacePaths, validator: Optional[CodeValidator] = None, allow_historical_replay: bool = False) -> None:
        """Bind workspace paths, validator, patch registry, and Mode B reconcilers."""
        from .AppendDirectiveApplier import AppendDirectiveApplier
        from .CaptureFenceCategoryValidator import CaptureFenceCategoryValidator
        from .EmailDirectiveParser import EmailDirectiveParser
        from .FormDirectiveParser import FormDirectiveParser
        from .MemDirectiveApplier import MemDirectiveApplier
        from .RfqCaptureNormalizer import RfqCaptureNormalizer
        self.paths: WorkspacePaths = paths
        self.validator: CodeValidator = validator if validator is not None else CodeValidator()
        self.patch_registry: PatchFormatRegistry = PatchFormatRegistry(validator=self.validator)
        self.allow_historical_replay: bool = bool(allow_historical_replay)
        orig_pwq = self.parse_with_quarantine
        with_zero = lambda txt: self._reconcile_zero_byte_markers(orig_pwq(txt))
        with_append = lambda txt: AppendDirectiveApplier.reconcile_parse_result(txt, with_zero, self)
        with_mem = lambda txt: MemDirectiveApplier.reconcile_parse_result(txt, with_append, self)
        with_rfq = lambda txt: RfqCaptureNormalizer.reconcile_parse_result(txt, with_mem(txt), self)
        with_email = lambda txt: EmailDirectiveParser.reconcileParseResult(txt, FormDirectiveParser.reconcileParseResult(txt, with_rfq(txt)))
        self.parse_with_quarantine = (  # type: ignore[method-assign]
            lambda raw_text, allow_historical_replay=None: CaptureFenceCategoryValidator.reconcileParseResult(
                with_email(raw_text),
                self.allow_historical_replay if allow_historical_replay is None else bool(allow_historical_replay),
            )
        )

    @classmethod
    def extract_error_line(cls, err_msg: str) -> int:
        """Extract 1-indexed file line number from a Python, JSON, or Node syntax error."""
        text = str(err_msg or "")
        m_word = cls.LINE_WORD_RE.search(text)
        if m_word is not None:
            return max(1, int(m_word.group(1)))
        m_col = cls.COLON_LINE_RE.search(text)
        if m_col is not None:
            return max(1, int(m_col.group(1)))
        return 1

    def parse_file_tag_arg(self, raw_arg: str) -> Tuple[str, Optional[int], Optional[int], Optional[str]]:
        """Parse [FILE:rel/path] or [FILE:rel/path PART=k/N]; return (path, idx, total, err)."""
        s = raw_arg.strip()
        m = self.PART_SPEC_RE.match(s)
        if not m:
            return s, None, None, None
        path_part, part_idx, part_total = m.group(1).strip(), int(m.group(2)), int(m.group(3))
        if part_total < 2 or part_total > 32:
            return path_part, None, None, f"Invalid PART total {part_total} in [FILE:{raw_arg}]."
        if part_idx < 1 or part_idx > part_total:
            return path_part, None, None, f"Invalid PART index {part_idx}/{part_total} in [FILE:{raw_arg}]."
        return path_part, part_idx, part_total, None

    def parse_patch_tag_arg(self, raw_arg: str) -> Tuple[str, Optional[str]]:
        """Parse [PATCH:rel/path] and reject PART=k/N chunking on surgical patches."""
        s = raw_arg.strip()
        m = self.PART_SPEC_RE.match(s)
        if m is not None:
            path_part = m.group(1).strip()
            return (
                path_part,
                f"PART=k/N is not supported on [PATCH:{raw_arg}]; emit self-contained hunks or use [FILE:... PART=k/N].",
            )
        return s, None

    def match_tag_line(self, line: str) -> Tuple[Optional[str], Optional[str], Optional[str]]:
        """Classify a potential tag line as ('OPEN'|'CLOSE', tag_name, optional_arg)."""
        from mxy.tasks.RfqCaptureNormalizer import RfqCaptureNormalizer

        s = RfqCaptureNormalizer.strip_tag_decorations(line, self.validator)
        rfq_match = RfqCaptureNormalizer.match_rfq_or_json_tag(s)
        if rfq_match is not None:
            return rfq_match[0], "JSON", rfq_match[2]
        if not (s.startswith("[") and s.endswith("]") and len(s) >= 3):
            return None, None, None

        inner = s[1 : -1].strip()
        is_close = inner.startswith("/")
        if is_close:
            inner = inner[1 :].strip()
        tag_part, sep, arg_part = inner.partition(":")
        tag_up = tag_part.strip().upper()

        if tag_up in ("FILE", "PATCH", "APPEND"):
            if is_close:
                return "CLOSE", tag_up, (arg_part.strip() or None) if sep else None
            return "OPEN", tag_up, arg_part.strip() if sep else ""
        if tag_up == "RFQ":
            return ("CLOSE" if is_close else "OPEN"), "JSON", (arg_part.strip() or None) if sep else None

        simple_tags = (
            "TODO", "REM", "ADD", "JSON", "PROBE", "READ",
            "ATTACH", "SPRINT", "SPRINT_UPDATE", "EXEC", "MEM",
        )
        if not sep and tag_up in simple_tags:
            return ("CLOSE" if is_close else "OPEN"), tag_up, None
        return None, None, None

    @classmethod
    def split_read_spec(
        cls, raw_spec: str
    ) -> Tuple[str, Optional[str], Optional[str]]:
        """Split a [READ] entry into (rel_path, optional_symbol_or_section_or_range, optional_error)."""
        from mxy.tasks.BridgeReadFilesService import BridgeReadFilesService

        return BridgeReadFilesService.split_read_spec(raw_spec)

    def validate_patch_payload(
        self, rel_path: str, target_path: Path, raw_body: str
    ) -> Tuple[Optional[str], Optional[str]]:
        """Pre-validate [PATCH:rel_path] extension and hunk/JSON/Markdown syntax via PatchFormatRegistry."""
        return self.patch_registry.validate_patch(rel_path, target_path, raw_body)

    def validate_append_directive(
        self, raw_arg: str, raw_body: str
    ) -> Tuple[Optional[Tuple[str, Path, str]], Optional[str]]:
        """Pre-validate [APPEND:rel_path] containment, extension, and body payload."""
        from mxy.tasks.CaptureDirectiveValidator import CaptureDirectiveValidator

        return CaptureDirectiveValidator.validate_append_directive(
            self.paths, self.validator, raw_arg, raw_body
        )

    def validate_read_directive(
        self, raw_read_text: str
    ) -> Tuple[Optional[List[str]], Optional[str]]:
        """Parse and validate a [READ] block or single-line spec into 1..24 safe workspace paths or slices."""
        from mxy.tasks.BridgeReadFilesService import BridgeReadFilesService

        trimmed = str(raw_read_text or "").strip()
        if not trimmed:
            return None, "Empty [READ] block."

        unwrapped = "\n".join(self.validator.strip_outer_fence(trimmed.splitlines())).strip()
        inline_spec = self._match_inline_read_line(unwrapped) if "\n" not in unwrapped else None
        if inline_spec is not None:
            unwrapped = inline_spec

        raw_tokens: List[Any] = []
        if unwrapped.startswith(("[", "{")):
            parsed_json, j_err = self.validator.validate_json_block(unwrapped)
            if j_err is not None:
                return None, f"Invalid JSON in [READ] block: {j_err}"
            if isinstance(parsed_json, list):
                raw_tokens = parsed_json
            elif isinstance(parsed_json, dict):
                files_val = parsed_json.get("files")
                if not isinstance(files_val, list):
                    return None, "[READ] JSON object must contain a 'files' list."
                raw_tokens = files_val
            else:
                return None, "[READ] JSON payload must be a list or {'files': [...]} object."
        else:
            for line in unwrapped.splitlines():
                clean = line.strip()
                if not clean or clean.startswith("#"):
                    continue
                clean = self.READ_BULLET_PREFIX_RE.sub("", clean).strip()
                if clean.endswith(","):
                    clean = clean[: -1].strip()
                if len(clean) >= 2 and clean[0] in ("`", "'", '"') and clean[-1] == clean[0]:
                    clean = clean[1 : -1].strip()
                if clean and not clean.startswith("#"):
                    raw_tokens.append(clean)

        if not raw_tokens:
            return None, "[READ] block must specify at least 1 workspace-relative path."

        normalized: List[str] = []
        for idx, item in enumerate(raw_tokens, 1):
            if not isinstance(item, str) or not item.strip():
                return None, f"[READ] entry #{idx} must be a non-empty path string."
            path_part, sym_part, sym_err = self.split_read_spec(item)
            if sym_err is not None:
                return None, sym_err
            target_p, p_err = self.paths.resolve_safe_file_target(path_part)
            if p_err is not None or target_p is None:
                return None, f"Invalid path in [READ] ({item!r}): {p_err}"
            if sym_part is not None and not BridgeReadFilesService.supports_read_slice(
                target_p, sym_part, self.patch_registry
            ):
                return (
                    None,
                    f"Unsupported extension '{target_p.suffix}' for #Symbol slice in [READ] "
                    f"({item!r}); use #Lx-Ly for non-binary text line ranges.",
                )
            norm_rel = self.paths.format_rel(target_p)
            norm_entry = f"{norm_rel}#{sym_part}" if sym_part is not None else norm_rel
            if norm_entry not in normalized:
                normalized.append(norm_entry)

        if len(normalized) > self.MAX_READ_FILES:
            return (
                None,
                f"[READ] supports at most {self.MAX_READ_FILES} files per turn (got {len(normalized)}).",
            )
        return normalized, None

    def validate_attach_directive(
        self, raw_attach_text: str
    ) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        """Parse and validate an [ATTACH] ... [/ATTACH] JSON directive."""
        from mxy.tasks.CaptureDirectiveValidator import CaptureDirectiveValidator

        return CaptureDirectiveValidator.validate_attach_directive(
            self.paths, self.validator, raw_attach_text
        )

    @classmethod
    def normalize_manual_action(cls, raw_item: Any) -> Optional[Dict[str, str]]:
        """Normalize a manual action string or dict into {'title', 'command', 'note'}."""
        from mxy.tasks.CaptureDirectiveValidator import CaptureDirectiveValidator

        return CaptureDirectiveValidator.normalize_manual_action(raw_item)

    @classmethod
    def _validate_manual_actions(
        cls,
        raw_actions: Any,
        context_label: str,
        field_name: str = "manual_actions",
    ) -> Tuple[Optional[List[Dict[str, str]]], Optional[str]]:
        """Validate and deduplicate manual_actions or append_manual_actions lists."""
        from mxy.tasks.CaptureDirectiveValidator import CaptureDirectiveValidator

        return CaptureDirectiveValidator.validate_manual_actions(
            raw_actions, context_label, field_name
        )

    def validate_sprint_seed_manifest(
        self, raw_sprint_text: str
    ) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        """Parse and validate a Stage-0 batchless [SPRINT] discovery seed manifest."""
        from mxy.tasks.CaptureDirectiveValidator import CaptureDirectiveValidator

        return CaptureDirectiveValidator.validate_sprint_seed_manifest(
            self.paths, self.validator, raw_sprint_text
        )

    def validate_sprint_manifest(
        self, raw_sprint_text: str
    ) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        """Parse and validate a Turn-0 [SPRINT] ... [/SPRINT] JSON manifest."""
        from mxy.tasks.CaptureDirectiveValidator import CaptureDirectiveValidator

        return CaptureDirectiveValidator.validate_sprint_manifest(
            self.paths, self.validator, raw_sprint_text
        )

    def validate_sprint_update(
        self, raw_update_text: str
    ) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        """Parse and validate a dynamic [SPRINT_UPDATE] ... [/SPRINT_UPDATE] JSON directive."""
        from mxy.tasks.CaptureDirectiveValidator import CaptureDirectiveValidator

        return CaptureDirectiveValidator.validate_sprint_update(
            self.paths, self.validator, raw_update_text
        )

    @staticmethod
    def _is_batchless_sprint_object(raw_obj: Any) -> bool:
        """Return True if raw_obj is a dict whose 'batches' field is absent, None, or []."""
        from mxy.tasks.CaptureDirectiveValidator import CaptureDirectiveValidator

        return CaptureDirectiveValidator.is_batchless_sprint_object(raw_obj)

    def parse_sprint_launch_text(
        self, raw_text: str
    ) -> Tuple[Optional[str], Optional[Dict[str, Any]], Optional[str]]:
        """Parse a --sprint file payload (tagged [SPRINT] or raw JSON) into ('seed'|'manifest', payload, err)."""
        from mxy.tasks.CaptureDirectiveValidator import CaptureDirectiveValidator

        return CaptureDirectiveValidator.parse_sprint_launch_text(self, raw_text)

    def write_pending_sprint_launch(
        self,
        kind: str,
        payload: Dict[str, Any],
        source_file: str = "cli",
    ) -> Dict[str, Any]:
        """Atomically write tasks/data/pending_sprint_launch.json and return record."""
        from mxy.tasks.CaptureDirectiveValidator import CaptureDirectiveValidator

        return CaptureDirectiveValidator.write_pending_sprint_launch(
            self.paths, kind, payload, source_file
        )

    def _has_named_closer(
        self, lines: List[str], start_idx: int, target_rel: str, tag_name: str = "FILE"
    ) -> bool:
        want = target_rel.strip().upper()
        want_tag = tag_name.strip().upper()
        for ln in lines[start_idx :]:
            kind, tag, arg = self.match_tag_line(ln.strip())
            if kind == "CLOSE" and tag == want_tag and arg and arg.strip().upper() == want:
                return True
        return False

    @staticmethod
    def format_errors_summary(errors: List[Dict[str, Any]]) -> Optional[str]:
        """Format collected error dicts into None, single message, or numbered multi-error list."""
        if not errors:
            return None
        if len(errors) == 1:
            return str(errors[0]["message"])
        lines = [f"{len(errors)} validation errors found:"]
        for idx, item in enumerate(errors, 1):
            lines.append(f"  [{idx}] {item['message']}")
        return "\n".join(lines)

    def _match_inline_read_line(self, stripped: str) -> Optional[str]:
        """Extract path or #Symbol spec from a single-line [READ] or [READ:...] directive."""
        s = self.validator.unescape_brackets(stripped.strip())
        if s.startswith("**") and s.endswith("**") and len(s) > 4:
            s = s[2 : -2].strip()
        if s.startswith("`") and s.endswith("`") and len(s) > 2:
            s = s[1 : -1].strip()
        m_col = self.INLINE_READ_COLON_RE.match(s)
        if m_col is not None:
            return m_col.group(1).strip()
        m_sp = self.INLINE_READ_SPACE_RE.match(s)
        if m_sp is not None:
            return self.TRAILING_CLOSE_READ_RE.sub("", m_sp.group(1).strip()).strip()
        return None

    def _record_read_payload(
        self,
        raw_r: str,
        open_line: int,
        blocks: Dict[str, Any],
        raw_read_blocks: List[Dict[str, Any]],
        errors: List[Dict[str, Any]],
    ) -> None:
        """Validate a [READ] block or inline spec and record onto blocks or errors."""
        parsed_r, r_err = self.validate_read_directive(raw_r)
        r_idx = len(raw_read_blocks) + 1
        if r_err is None and parsed_r is not None:
            combined_r = list(blocks["READ"])
            for p_rel in parsed_r:
                if p_rel not in combined_r:
                    combined_r.append(p_rel)
            if len(combined_r) > self.MAX_READ_FILES:
                r_err = (
                    f"[READ] supports at most {self.MAX_READ_FILES} "
                    f"unique files per turn (got {len(combined_r)})."
                )
            else:
                blocks["READ"] = combined_r

        if r_err is not None or parsed_r is None:
            r_line = self.extract_error_line(r_err or "")
            raw_read_blocks.append(
                {
                    "index": r_idx,
                    "content": (raw_r or "") + "\n",
                    "error": r_err or "Invalid [READ] block.",
                    "line": r_line,
                }
            )
            errors.append(
                {
                    "channel": "READ",
                    "rel_path": f"read_blocks/read_{r_idx:02d}.txt",
                    "line": r_line,
                    "open_line": open_line,
                    "message": f"{r_err} (opened at line {open_line})",
                }
            )
        else:
            raw_read_blocks.append(
                {"index": r_idx, "content": "\n".join(parsed_r) + "\n", "error": None, "line": 1}
            )

    def _record_exec_payload(
        self, raw_exec: str, open_line: int, blocks: Dict[str, Any],
        raw_exec_blocks: List[Dict[str, Any]], errors: List[Dict[str, Any]],
    ) -> None:
        from mxy.tasks.EmacsPromptExtractor import EmacsPromptExtractor

        parsed_e, e_err = EmacsPromptExtractor.parse_exec_payload(raw_exec, paths=self.paths)
        e_idx = len(raw_exec_blocks) + 1
        if e_err is not None or parsed_e is None:
            raw_exec_blocks.append({"index": e_idx, "content": (raw_exec.strip() + "\n") if raw_exec.strip() else "", "error": e_err or "Invalid [EXEC] block.", "line": 1, "open_line": open_line})
            errors.append({"channel": "EXEC", "rel_path": f"exec_blocks/exec_{e_idx:02d}.sh", "line": 1, "open_line": open_line, "message": f"{e_err} (opened at line {open_line})"})
            return
        blocks["EXEC"].append(parsed_e)
        raw_exec_blocks.append({"index": e_idx, "content": parsed_e["raw"] + "\n", "error": None, "line": 1, "open_line": open_line})

    def _reconcile_zero_byte_markers(self, res: Dict[str, Any]) -> Dict[str, Any]:
        """Allow 0-byte [FILE:...] payloads strictly on .gitkeep and __init__.py markers."""
        promoted: Set[str] = set()
        for qf in res.get("quarantine_files") or ():
            rel, err = str(qf.get("rel_path") or ""), str(qf.get("error") or "")
            if Path(rel).name in self.ZERO_BYTE_MARKERS and err.startswith("Empty file payload in [FILE:") and not str(qf.get("content") or "").strip():
                qf["error"], qf["content"] = None, ""
                res["blocks"]["FILE"].append((rel, qf["target_path"], ""))
                promoted.add(rel)
        if not promoted:
            return res
        res["errors"] = [
            e for e in (res.get("errors") or ())
            if not (e.get("channel") == "FILE" and e.get("rel_path") in promoted and "Empty file payload in [FILE:" in str(e.get("message") or ""))
        ]
        res["ok"] = len(res["errors"]) == 0
        res["error_summary"] = self.format_errors_summary(res["errors"])
        return res

    @staticmethod
    def _validate_exec_coexistence(
        blocks: Dict[str, Any],
        raw_exec_blocks: List[Dict[str, Any]],
        raw_read_blocks: List[Dict[str, Any]],
        errors: List[Dict[str, Any]],
    ) -> None:
        if (blocks.get("EXEC") or raw_exec_blocks) and (blocks.get("PROBE") or blocks.get("READ") or raw_read_blocks):
            msg = "Cannot mix human-only [EXEC] blocks with [READ] or [PROBE] discovery blocks in the same capture block."
            errors.append({"channel": "EXEC", "rel_path": None, "line": 1, "open_line": 1, "message": msg})

    def parse_with_quarantine(self, raw_text: str) -> Dict[str, Any]:
        """Parse all blocks while collecting every syntax/schema error and quarantine candidate."""
        no_bom = raw_text[1 :] if raw_text.startswith(CodeValidator.BOM) else raw_text
        raw_lines = self.validator.strip_outer_fence(
            no_bom.replace("\r\n", "\n").replace("\r", "\n").splitlines()
        )

        blocks: Dict[str, Any] = {
            "TODO": [],
            "REM": [],
            "ADD": [],
            "JSON": [],
            "FILE": [],
            "FILE_PART": [],
            "PATCH": [],
            "PROBE": [],
            "READ": [],
            "ATTACH": [],
            "SPRINT": [],
            "SPRINT_SEED": [],
            "SPRINT_UPDATE": [],
            "EXEC": [],
        }
        errors: List[Dict[str, Any]] = []
        quarantine_files: List[Dict[str, Any]] = []
        raw_patch_blocks: List[Dict[str, Any]] = []
        raw_json_blocks: List[Dict[str, Any]] = []
        raw_read_blocks: List[Dict[str, Any]] = []
        raw_attach_blocks: List[Dict[str, Any]] = []
        raw_sprint_blocks: List[Dict[str, Any]] = []
        raw_sprint_seed_blocks: List[Dict[str, Any]] = []
        raw_sprint_update_blocks: List[Dict[str, Any]] = []
        raw_exec_blocks: List[Dict[str, Any]] = []

        cur_tag: Optional[str] = None
        open_line = 0
        open_indent = 0
        open_file_path: Optional[str] = None
        open_part_idx: Optional[int] = None
        open_part_total: Optional[int] = None
        open_file_header_err: Optional[str] = None
        expect_named = False
        buf: List[str] = []
        inner_ticks = 0
        saw_any = False
        saw_non_empty = False
        structural_abort = False

        for idx, raw_line in enumerate(raw_lines):
            line_no = idx + 1
            line_indent = len(raw_line) - len(raw_line.lstrip(" "))

            if cur_tag in ("FILE", "PATCH"):
                kind_f, tag_f, arg_f = self.match_tag_line(raw_line)
                closing = False
                if kind_f == "CLOSE" and tag_f == cur_tag:
                    if expect_named:
                        if (
                            arg_f
                            and open_file_path
                            and arg_f.strip().upper() == open_file_path.strip().upper()
                        ):
                            closing = True
                    elif (
                        arg_f is None
                        or (
                            open_file_path
                            and arg_f.strip().upper() == open_file_path.strip().upper()
                        )
                    ) and line_indent <= open_indent:
                        closing = True

                if closing:
                    rel_p = open_file_path or ""
                    body_str = "\n".join(buf)
                    if body_str.strip():
                        saw_non_empty = True

                    if cur_tag == "FILE":
                        if open_file_header_err is not None:
                            errors.append(
                                {
                                    "channel": "FILE",
                                    "rel_path": rel_p or None,
                                    "line": 1,
                                    "open_line": open_line,
                                    "message": f"{open_file_header_err} (line {open_line})",
                                }
                            )
                        else:
                            target_p, p_err = self.paths.resolve_safe_file_target(rel_p)
                            if p_err is not None or target_p is None:
                                errors.append(
                                    {
                                        "channel": "FILE",
                                        "rel_path": None,
                                        "line": 1,
                                        "open_line": open_line,
                                        "message": f"{p_err} (opened at line {open_line})",
                                    }
                                )
                            elif open_part_idx is not None and open_part_total is not None:
                                chunk = self.validator.normalize_chunk(target_p, body_str)
                                if not chunk.strip():
                                    errors.append(
                                        {
                                            "channel": "FILE_PART",
                                            "rel_path": self.paths.format_rel(target_p),
                                            "line": 1,
                                            "open_line": open_line,
                                            "message": (
                                                f"Empty partial payload in [FILE:{rel_p} "
                                                f"PART={open_part_idx}/{open_part_total}] "
                                                f"(line {open_line})."
                                            ),
                                        }
                                    )
                                else:
                                    blocks["FILE_PART"].append(
                                        (rel_p, target_p, open_part_idx, open_part_total, chunk)
                                    )
                            else:
                                norm_rel = self.paths.format_rel(target_p)
                                valid_body, v_err = self.validator.validate_file_content(
                                    rel_p, target_p, body_str
                                )
                                norm_body = (
                                    valid_body
                                    if valid_body
                                    else self.validator.normalize_chunk(target_p, body_str)
                                )
                                err_line = self.extract_error_line(v_err) if v_err else 1
                                quarantine_files.append(
                                    {
                                        "rel_path": norm_rel,
                                        "target_path": target_p,
                                        "content": norm_body,
                                        "error": v_err,
                                        "line": err_line,
                                        "open_line": open_line,
                                    }
                                )
                                if v_err is not None:
                                    errors.append(
                                        {
                                            "channel": "FILE",
                                            "rel_path": norm_rel,
                                            "line": err_line,
                                            "open_line": open_line,
                                            "message": f"{v_err} (opened at line {open_line})",
                                        }
                                    )
                                else:
                                    blocks["FILE"].append((rel_p, target_p, valid_body))
                    else:
                        if open_file_header_err is not None:
                            errors.append(
                                {
                                    "channel": "PATCH",
                                    "rel_path": None,
                                    "line": 1,
                                    "open_line": open_line,
                                    "message": f"{open_file_header_err} (line {open_line})",
                                }
                            )
                        else:
                            target_p, p_err = self.paths.resolve_safe_file_target(rel_p)
                            if p_err is not None or target_p is None:
                                errors.append(
                                    {
                                        "channel": "PATCH",
                                        "rel_path": None,
                                        "line": 1,
                                        "open_line": open_line,
                                        "message": f"{p_err} (opened at line {open_line})",
                                    }
                                )
                            else:
                                norm_rel = self.paths.format_rel(target_p)
                                valid_patch, v_err = self.validate_patch_payload(
                                    rel_p, target_p, body_str
                                )
                                p_idx = len(raw_patch_blocks) + 1
                                err_line = self.extract_error_line(v_err) if v_err else 1
                                norm_patch_body = (
                                    valid_patch
                                    if valid_patch is not None
                                    else (body_str.rstrip("\n") + "\n" if body_str else "")
                                )
                                raw_patch_blocks.append(
                                    {
                                        "index": p_idx,
                                        "rel_path": norm_rel,
                                        "target_path": target_p,
                                        "content": norm_patch_body,
                                        "error": v_err,
                                        "line": err_line,
                                        "open_line": open_line,
                                    }
                                )
                                if v_err is not None:
                                    errors.append(
                                        {
                                            "channel": "PATCH",
                                            "rel_path": f"patch_blocks/patch_{p_idx:02d}.json",
                                            "target_rel_path": norm_rel,
                                            "line": err_line,
                                            "open_line": open_line,
                                            "message": f"{v_err} (opened at line {open_line})",
                                        }
                                    )
                                else:
                                    blocks["PATCH"].append((norm_rel, target_p, valid_patch))

                    cur_tag = None
                    open_file_path = None
                    open_part_idx = None
                    open_part_total = None
                    open_file_header_err = None
                    expect_named = False
                    buf = []
                    continue

                buf.append(raw_line)
                continue

            cleaned = self.validator.clean_zero_width(raw_line)
            stripped = cleaned.strip()
            n_ticks = self.validator.count_leading_backticks(stripped)

            if n_ticks >= 3:
                if inner_ticks == 0:
                    inner_ticks = n_ticks
                elif n_ticks >= inner_ticks and stripped == ("\x60" * n_ticks):
                    inner_ticks = 0
                if cur_tag is not None:
                    buf.append(cleaned)
                continue

            if inner_ticks == 0:
                if cur_tag is None:
                    inline_read_spec = self._match_inline_read_line(stripped)
                    if inline_read_spec is not None:
                        saw_any = True
                        saw_non_empty = True
                        self._record_read_payload(
                            inline_read_spec, line_no, blocks, raw_read_blocks, errors
                        )
                        continue

                kind, tag, arg = self.match_tag_line(stripped)
                if kind == "OPEN" and tag is not None:
                    if cur_tag is not None:
                        errors.append(
                            {
                                "channel": cur_tag,
                                "rel_path": None,
                                "line": line_no,
                                "open_line": open_line,
                                "message": (
                                    f"Unclosed [{cur_tag}] (opened at line {open_line}) "
                                    f"before [{tag}] at line {line_no}."
                                ),
                            }
                        )
                        structural_abort = True
                        cur_tag = None
                        buf = []
                        break

                    cur_tag = tag
                    open_line = line_no
                    open_indent = line_indent
                    saw_any = True
                    buf = []
                    if tag == "FILE":
                        if not arg:
                            errors.append(
                                {
                                    "channel": "FILE",
                                    "rel_path": None,
                                    "line": line_no,
                                    "open_line": line_no,
                                    "message": f"Missing target path in [FILE:...] at line {line_no}.",
                                }
                            )
                            structural_abort = True
                            cur_tag = None
                            break
                        f_path, p_idx, p_tot, p_err = self.parse_file_tag_arg(arg)
                        open_file_path = f_path
                        open_part_idx = p_idx
                        open_part_total = p_tot
                        open_file_header_err = p_err
                        expect_named = self._has_named_closer(
                            raw_lines, idx + 1, f_path, tag_name="FILE"
                        )
                    elif tag == "PATCH":
                        if not arg:
                            errors.append(
                                {
                                    "channel": "PATCH",
                                    "rel_path": None,
                                    "line": line_no,
                                    "open_line": line_no,
                                    "message": f"Missing target path in [PATCH:...] at line {line_no}.",
                                }
                            )
                            structural_abort = True
                            cur_tag = None
                            break
                        p_path, p_err = self.parse_patch_tag_arg(arg)
                        open_file_path = p_path
                        open_part_idx = None
                        open_part_total = None
                        open_file_header_err = p_err
                        expect_named = self._has_named_closer(
                            raw_lines, idx + 1, p_path, tag_name="PATCH"
                        )
                    continue

                if kind == "CLOSE" and tag is not None:
                    if cur_tag is None:
                        errors.append(
                            {
                                "channel": tag,
                                "rel_path": None,
                                "line": line_no,
                                "open_line": line_no,
                                "message": f"Unexpected closing [/{tag}] at line {line_no}.",
                            }
                        )
                        structural_abort = True
                        break
                    if cur_tag != tag:
                        errors.append(
                            {
                                "channel": cur_tag,
                                "rel_path": None,
                                "line": line_no,
                                "open_line": open_line,
                                "message": (
                                    f"Mismatched closing [/{tag}] at line {line_no}; "
                                    f"expected [/{cur_tag}] (opened at line {open_line})."
                                ),
                            }
                        )
                        structural_abort = True
                        cur_tag = None
                        buf = []
                        break

                    if cur_tag == "JSON":
                        raw_j = "\n".join(buf).strip()
                        if raw_j:
                            saw_non_empty = True
                            parsed_j, j_err = self.validator.validate_json_block(raw_j)
                            j_idx = len(raw_json_blocks) + 1
                            if j_err is not None:
                                j_line = self.extract_error_line(j_err)
                                raw_json_blocks.append(
                                    {"index": j_idx, "content": raw_j + "\n", "error": j_err, "line": j_line}
                                )
                                errors.append(
                                    {
                                        "channel": "JSON",
                                        "rel_path": f"json_blocks/json_{j_idx:02d}.json",
                                        "line": j_line,
                                        "open_line": open_line,
                                        "message": f"{j_err} (opened at line {open_line})",
                                    }
                                )
                            else:
                                formatted_j = json.dumps(parsed_j, indent=2, ensure_ascii=False)
                                blocks["JSON"].append(formatted_j)
                                raw_json_blocks.append(
                                    {"index": j_idx, "content": formatted_j + "\n", "error": None, "line": 1}
                                )
                    elif cur_tag == "READ":
                        saw_non_empty = True
                        self._record_read_payload(
                            "\n".join(buf).strip(), open_line, blocks, raw_read_blocks, errors
                        )
                    elif cur_tag == "ATTACH":
                        raw_a = "\n".join(buf).strip()
                        saw_non_empty = True
                        parsed_a, a_err = self.validate_attach_directive(raw_a)
                        a_idx = len(raw_attach_blocks) + 1
                        if a_err is not None or parsed_a is None:
                            a_line = self.extract_error_line(a_err or "")
                            raw_attach_blocks.append(
                                {"index": a_idx, "content": (raw_a or "{}") + "\n", "error": a_err or "Invalid [ATTACH] directive.", "line": a_line}
                            )
                            errors.append(
                                {
                                    "channel": "ATTACH",
                                    "rel_path": f"attach_blocks/attach_{a_idx:02d}.json",
                                    "line": a_line,
                                    "open_line": open_line,
                                    "message": f"{a_err} (opened at line {open_line})",
                                }
                            )
                        else:
                            blocks["ATTACH"].append(parsed_a)
                            raw_attach_blocks.append(
                                {"index": a_idx, "content": json.dumps(parsed_a, indent=2, ensure_ascii=False) + "\n", "error": None, "line": 1}
                            )
                    elif cur_tag == "SPRINT":
                        raw_s = "\n".join(buf).strip()
                        saw_non_empty = True
                        probe_obj, probe_j_err = self.validator.validate_json_block(raw_s)
                        is_seed_candidate = (
                            probe_j_err is None
                            and isinstance(probe_obj, dict)
                            and self._is_batchless_sprint_object(probe_obj)
                        )
                        total_sprint_blocks = (
                            len(raw_sprint_blocks) + len(raw_sprint_seed_blocks) + 1
                        )

                        if is_seed_candidate:
                            parsed_seed, seed_err = self.validate_sprint_seed_manifest(raw_s)
                            sd_idx = len(raw_sprint_seed_blocks) + 1
                            if total_sprint_blocks > 1 and seed_err is None:
                                seed_err = "At most one [SPRINT] manifest or seed may appear in a capture block."
                            if seed_err is not None or parsed_seed is None:
                                sd_line = self.extract_error_line(seed_err or "")
                                raw_sprint_seed_blocks.append(
                                    {"index": sd_idx, "content": (raw_s or "{}") + "\n", "error": seed_err or "Invalid [SPRINT] seed.", "line": sd_line}
                                )
                                errors.append(
                                    {
                                        "channel": "SPRINT",
                                        "rel_path": f"sprint_blocks/sprint_seed_{sd_idx:02d}.json",
                                        "line": sd_line,
                                        "open_line": open_line,
                                        "message": f"{seed_err} (opened at line {open_line})",
                                    }
                                )
                            else:
                                blocks["SPRINT_SEED"].append(parsed_seed)
                                raw_sprint_seed_blocks.append(
                                    {"index": sd_idx, "content": json.dumps(parsed_seed, indent=2, ensure_ascii=False) + "\n", "error": None, "line": 1}
                                )
                        else:
                            parsed_s, s_err = self.validate_sprint_manifest(raw_s)
                            s_idx = len(raw_sprint_blocks) + 1
                            if total_sprint_blocks > 1 and s_err is None:
                                s_err = "At most one [SPRINT] manifest may appear in a capture block."
                            if s_err is not None or parsed_s is None:
                                s_line = self.extract_error_line(s_err or "")
                                raw_sprint_blocks.append(
                                    {"index": s_idx, "content": (raw_s or "{}") + "\n", "error": s_err or "Invalid [SPRINT] manifest.", "line": s_line}
                                )
                                errors.append(
                                    {
                                        "channel": "SPRINT",
                                        "rel_path": f"sprint_blocks/sprint_{s_idx:02d}.json",
                                        "line": s_line,
                                        "open_line": open_line,
                                        "message": f"{s_err} (opened at line {open_line})",
                                    }
                                )
                            else:
                                blocks["SPRINT"].append(parsed_s)
                                raw_sprint_blocks.append(
                                    {"index": s_idx, "content": json.dumps(parsed_s, indent=2, ensure_ascii=False) + "\n", "error": None, "line": 1}
                                )
                    elif cur_tag == "SPRINT_UPDATE":
                        raw_su = "\n".join(buf).strip()
                        saw_non_empty = True
                        parsed_su, su_err = self.validate_sprint_update(raw_su)
                        su_idx = len(raw_sprint_update_blocks) + 1
                        if su_err is not None or parsed_su is None:
                            su_line = self.extract_error_line(su_err or "")
                            raw_sprint_update_blocks.append(
                                {"index": su_idx, "content": (raw_su or "{}") + "\n", "error": su_err or "Invalid [SPRINT_UPDATE] directive.", "line": su_line}
                            )
                            errors.append(
                                {
                                    "channel": "SPRINT_UPDATE",
                                    "rel_path": f"sprint_update_blocks/sprint_update_{su_idx:02d}.json",
                                    "line": su_line,
                                    "open_line": open_line,
                                    "message": f"{su_err} (opened at line {open_line})",
                                }
                            )
                        else:
                            blocks["SPRINT_UPDATE"].append(parsed_su)
                            raw_sprint_update_blocks.append(
                                {"index": su_idx, "content": json.dumps(parsed_su, indent=2, ensure_ascii=False) + "\n", "error": None, "line": 1}
                            )
                    elif cur_tag == "PROBE":
                        probe_body = "\n".join(buf).strip()
                        if probe_body:
                            saw_non_empty = True
                            blocks["PROBE"].append(probe_body)
                    elif cur_tag == "EXEC":
                        saw_non_empty = True
                        self._record_exec_payload(
                            "\n".join(buf), open_line, blocks, raw_exec_blocks, errors
                        )
                    else:
                        content = self.validator.unescape_brackets("\n".join(buf)).strip()
                        if content:
                            saw_non_empty = True
                            blocks[cur_tag].append(content)
                    cur_tag = None
                    buf = []
                    continue

            if cur_tag is not None:
                buf.append(cleaned)

        if cur_tag is not None and not structural_abort:
            lbl = (
                f"{cur_tag}:{open_file_path}"
                if (cur_tag in ("FILE", "PATCH") and open_file_path)
                else cur_tag
            )
            unclosed_msg = f"Unclosed [{lbl}] block opened at line {open_line}."
            unclosed_rel: Optional[str] = None
            if (
                cur_tag == "FILE"
                and open_file_path
                and open_file_header_err is None
                and open_part_idx is None
            ):
                target_p, p_err = self.paths.resolve_safe_file_target(open_file_path)
                if p_err is None and target_p is not None and "\n".join(buf).strip():
                    saw_non_empty = True
                    unclosed_rel = self.paths.format_rel(target_p)
                    norm_partial = self.validator.normalize_chunk(target_p, "\n".join(buf))
                    quarantine_files.append(
                        {
                            "rel_path": unclosed_rel,
                            "target_path": target_p,
                            "content": norm_partial,
                            "error": unclosed_msg,
                            "line": max(1, norm_partial.count("\n")),
                            "open_line": open_line,
                        }
                    )
            errors.append(
                {
                    "channel": cur_tag,
                    "rel_path": unclosed_rel,
                    "line": max(1, len(buf)),
                    "open_line": open_line,
                    "message": unclosed_msg,
                }
            )

        if not saw_any and not errors:
            errors.append(
                {
                    "channel": "NONE",
                    "rel_path": None,
                    "line": 1,
                    "open_line": 1,
                    "message": (
                        "Zero [FILE:...], [PATCH:...], [JSON], [TODO], [REM], [ADD], [PROBE], "
                        "[READ], [EXEC], [ATTACH], [SPRINT], or [SPRINT_UPDATE] tags found."
                    ),
                }
            )
        elif saw_any and not saw_non_empty and not any(blocks.values()) and not errors:
            errors.append(
                {
                    "channel": "NONE",
                    "rel_path": None,
                    "line": 1,
                    "open_line": 1,
                    "message": "Capture tags were found, but all blocks were empty.",
                }
            )

        file_norm_rels: Set[str] = set()
        for _raw_f, tp_f, _body_f in blocks["FILE"]:
            file_norm_rels.add(self.paths.format_rel(tp_f))
        for _raw_p, tp_p, _pi, _pt, _ch in blocks["FILE_PART"]:
            file_norm_rels.add(self.paths.format_rel(tp_p))
        for qf in quarantine_files:
            if qf.get("rel_path"):
                file_norm_rels.add(str(qf["rel_path"]))

        seen_collisions: Set[str] = set()
        for p_blk in raw_patch_blocks:
            p_rel_norm = str(p_blk.get("rel_path") or "")
            if p_rel_norm and p_rel_norm in file_norm_rels and p_rel_norm not in seen_collisions:
                seen_collisions.add(p_rel_norm)
                errors.append(
                    {
                        "channel": "PATCH",
                        "rel_path": f"patch_blocks/patch_{int(p_blk['index']):02d}.json",
                        "target_rel_path": p_rel_norm,
                        "line": 1,
                        "open_line": int(p_blk.get("open_line") or 1),
                        "message": (
                            f"Cannot emit both [FILE:{p_rel_norm}] and [PATCH:{p_rel_norm}] "
                            "for the same file in one capture block."
                        ),
                    }
                )

        has_mutations = bool(
            blocks["FILE"]
            or blocks["FILE_PART"]
            or blocks["PATCH"]
            or blocks["JSON"]
            or blocks["ATTACH"]
            or blocks["SPRINT"]
            or blocks["SPRINT_SEED"]
            or blocks["SPRINT_UPDATE"]
            or quarantine_files
            or raw_patch_blocks
            or raw_json_blocks
            or raw_attach_blocks
            or raw_sprint_blocks
            or raw_sprint_seed_blocks
            or raw_sprint_update_blocks
        )
        if blocks["PROBE"] and has_mutations:
            errors.append(
                {
                    "channel": "PROBE",
                    "rel_path": None,
                    "line": 1,
                    "open_line": 1,
                    "message": (
                        "Cannot mix [PROBE] diagnostic blocks with [FILE:...], [PATCH:...], "
                        "[JSON], [ATTACH], [SPRINT], or [SPRINT_UPDATE] in the same capture "
                        "block (Zero Blind Patching rule)."
                    ),
                }
            )

        if (blocks["READ"] or raw_read_blocks) and has_mutations:
            errors.append(
                {
                    "channel": "READ",
                    "rel_path": None,
                    "line": 1,
                    "open_line": 1,
                    "message": (
                        "Cannot mix [READ] discovery blocks with [FILE:...], [PATCH:...], "
                        "[JSON], [ATTACH], [SPRINT], or [SPRINT_UPDATE] in the same capture "
                        "block (Zero Blind Patching rule)."
                    ),
                }
            )

        self._validate_exec_coexistence(blocks, raw_exec_blocks, raw_read_blocks, errors)

        has_non_plan_channels = bool(
            blocks["FILE"]
            or blocks["FILE_PART"]
            or blocks["PATCH"]
            or blocks["JSON"]
            or blocks["ATTACH"]
            or blocks["SPRINT_UPDATE"]
            or blocks["PROBE"]
            or blocks["READ"]
            or blocks["EXEC"]
            or quarantine_files
            or raw_patch_blocks
            or raw_json_blocks
            or raw_attach_blocks
            or raw_sprint_update_blocks
            or raw_read_blocks
            or raw_exec_blocks
        )
        if (
            blocks["SPRINT"]
            or blocks["SPRINT_SEED"]
            or raw_sprint_blocks
            or raw_sprint_seed_blocks
        ) and has_non_plan_channels:
            errors.append(
                {
                    "channel": "SPRINT",
                    "rel_path": None,
                    "line": 1,
                    "open_line": 1,
                    "message": (
                        "Cannot mix Turn-0 [SPRINT] manifest with [FILE:...], [PATCH:...], "
                        "[JSON], [READ], [PROBE], [EXEC], [ATTACH], or [SPRINT_UPDATE] in "
                        "the same capture block (Turn-0 Zero-Code Planning rule)."
                    ),
                }
            )

        return {
            "ok": len(errors) == 0,
            "blocks": blocks,
            "errors": errors,
            "error_summary": self.format_errors_summary(errors),
            "quarantine_files": quarantine_files,
            "raw_patch_blocks": raw_patch_blocks,
            "raw_json_blocks": raw_json_blocks,
            "raw_read_blocks": raw_read_blocks,
            "raw_attach_blocks": raw_attach_blocks,
            "raw_sprint_blocks": raw_sprint_blocks,
            "raw_sprint_seed_blocks": raw_sprint_seed_blocks,
            "raw_sprint_update_blocks": raw_sprint_update_blocks,
            "raw_exec_blocks": raw_exec_blocks,
        }

    def parse_strict(
        self, raw_text: str, allow_historical_replay: Optional[bool] = None
    ) -> Tuple[Dict[str, Any], Optional[str]]:
        """Parse and pre-flight validate all capture blocks in raw_text."""
        res = self.parse_with_quarantine(raw_text, allow_historical_replay=allow_historical_replay)
        return res["blocks"], res["error_summary"]

    def is_candidate_download(self, filename: str) -> bool:
        """Return True if filename matches Gemini's one-click code download naming."""
        from mxy.tasks.CaptureDirectiveValidator import CaptureDirectiveValidator

        return CaptureDirectiveValidator.is_candidate_download(filename)

    def find_newest_download(
        self, downloads_dir: Path, watermark_mtime: float = 0.0, max_age_hours: float = 168.0
    ) -> Optional[Path]:
        """Locate newest unprocessed Gemini download file newer than watermark_mtime."""
        from mxy.tasks.CaptureDirectiveValidator import CaptureDirectiveValidator

        return CaptureDirectiveValidator.find_newest_download(
            downloads_dir, watermark_mtime=watermark_mtime, max_age_hours=max_age_hours
        )
