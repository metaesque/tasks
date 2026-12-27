import hashlib
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from mxy.tasks.CodeValidator import CodeValidator


class MarkdownSectionPatchApplier:
    """Applies fence-safe ATX section and preamble hunks and extracts slices for Markdown files."""

    SUPPORTED_SUFFIXES: Tuple[str, ...] = (".md", ".markdown")
    PATH_DELIMITER: str = " >> "
    PREAMBLE_SELECTOR: str = "#preamble"
    ALLOWED_OPS: Tuple[str, ...] = ("replace", "insert_after", "insert_before", "delete")

    _FENCE_OPEN_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})([^\r\n]*)$")
    _ATX_HEADING_RE = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*?))?[ \t]*$")
    _CLOSING_HASH_RE = re.compile(r"[ \t]+#+[ \t]*$")
    _LEADING_ATX_RE = re.compile(r"^#{1,6}[ \t]+")
    _HUNK_HEADER_RE = re.compile(r"^@@[ \t]+([A-Za-z_]+)[ \t]+(.+?)[ \t]*$")

    def __init__(self, validator: Optional[CodeValidator] = None) -> None:
        """Bind optional CodeValidator for zero-width, pipe-escape, and stream-link hygiene."""
        self.validator = validator or CodeValidator()

    @classmethod
    def supports_path(cls, target_path: Path | str) -> bool:
        """Return True if target_path has a supported Markdown suffix (.md or .markdown)."""
        suffix = Path(target_path).suffix.lower()
        return suffix in cls.SUPPORTED_SUFFIXES

    @classmethod
    def normalize_heading_title(cls, raw_title: str) -> str:
        """Strip leading ATX hash markers, optional closing hashes, and excess whitespace."""
        cleaned = cls._LEADING_ATX_RE.sub("", str(raw_title or "").strip())
        cleaned = cls._CLOSING_HASH_RE.sub("", cleaned).strip()
        return re.sub(r"[ \t]+", " ", cleaned)

    @classmethod
    def canonicalize_section_spec(cls, raw_spec: str) -> Tuple[Optional[str], Optional[str]]:
        """Validate and normalize a 'H1 >> H2' or 'H1 >> #preamble' section path."""
        text = str(raw_spec or "").strip()
        if not text or "\n" in text or "\r" in text:
            return None, "Empty or multi-line Markdown section path."
        raw_parts = [part.strip() for part in text.split(">>")]
        if any(not part for part in raw_parts):
            return None, f"Malformed Markdown section path '{text}' (empty ' >> ' segment)."
        norm_parts: List[str] = []
        for idx, part in enumerate(raw_parts):
            if part == cls.PREAMBLE_SELECTOR:
                if idx == 0 or idx != len(raw_parts) - 1:
                    return (
                        None,
                        f"Selector '{cls.PREAMBLE_SELECTOR}' in '{text}' must follow a parent heading at the end of the path.",
                    )
                norm_parts.append(cls.PREAMBLE_SELECTOR)
                continue
            if part.startswith("#") and not cls._LEADING_ATX_RE.match(part):
                return None, f"Invalid selector '{part}' in Markdown section path '{text}'."
            norm_title = cls.normalize_heading_title(part)
            if not norm_title:
                return None, f"Empty heading title segment in Markdown section path '{text}'."
            norm_parts.append(norm_title)
        return cls.PATH_DELIMITER.join(norm_parts), None

    @classmethod
    def is_valid_section_spec(cls, section_spec: str) -> bool:
        """Return True if section_spec is a valid canonicalizable ATX section or preamble path."""
        canon, err = cls.canonicalize_section_spec(section_spec)
        return canon is not None and err is None

    @classmethod
    def parse_hunks(cls, raw_patch_text: str) -> Tuple[Optional[List[Dict[str, Any]]], Optional[str]]:
        """Parse fence-aware @@ op SectionPath hunks and fail closed on syntax or overlap errors."""
        norm_text = str(raw_patch_text or "").replace("\r\n", "\n").replace("\r", "\n")
        lines = norm_text.split("\n")
        hunks: List[Dict[str, Any]] = []
        current: Optional[Dict[str, Any]] = None
        fence_state: Optional[Tuple[str, int]] = None

        for line_no, line in enumerate(lines, 1):
            fence_state = cls._step_fence_state(line, fence_state)
            is_outside_fence = fence_state is None
            if is_outside_fence and line.startswith("@@"):
                if current is not None:
                    fin_err = cls._finalize_parsed_hunk(current)
                    if fin_err is not None:
                        return None, fin_err
                    hunks.append(current)
                m = cls._HUNK_HEADER_RE.match(line)
                if m is None:
                    return None, f"Line {line_no}: malformed Markdown patch hunk header '{line.strip()}'."
                op, raw_spec = m.group(1), m.group(2)
                if op not in cls.ALLOWED_OPS:
                    return None, f"Line {line_no}: unsupported patch op '{op}' (allowed: {', '.join(cls.ALLOWED_OPS)})."
                canon_spec, spec_err = cls.canonicalize_section_spec(raw_spec)
                if spec_err is not None or canon_spec is None:
                    return None, f"Line {line_no}: {spec_err}"
                current = {
                    "op": op,
                    "target": canon_spec,
                    "header_line": line_no,
                    "body_lines": [],
                }
                continue

            if current is None:
                if line.strip():
                    return None, f"Line {line_no}: unexpected content before first '@@' hunk header."
            else:
                current["body_lines"].append(line)

        if fence_state is not None:
            return None, f"Unclosed Markdown code fence ('{fence_state[0] * fence_state[1]}') inside patch payload."
        if current is not None:
            fin_err = cls._finalize_parsed_hunk(current)
            if fin_err is not None:
                return None, fin_err
            hunks.append(current)
        if not hunks:
            return None, "Markdown patch payload contains zero '@@' hunks."

        conflict_err = cls._validate_hunk_target_combinations(hunks)
        if conflict_err is not None:
            return None, conflict_err
        return hunks, None

    @classmethod
    def index_sections(cls, source_text: str) -> Tuple[Optional[List[Dict[str, Any]]], Optional[str]]:
        """Index contiguous ATX sections and preamble spans while ignoring fenced code blocks."""
        norm_src = str(source_text or "").replace("\r\n", "\n").replace("\r", "\n")
        lines = norm_src.split("\n")
        if lines and lines[-1] == "":
            lines = lines[:-1]

        sections: List[Dict[str, Any]] = []
        stack: List[Dict[str, Any]] = []
        root_seen: set[str] = set()
        fence_state: Optional[Tuple[str, int]] = None
        fence_open_line, prev_level = 0, 0

        for idx, line in enumerate(lines):
            line_no, was_fenced = idx + 1, fence_state is not None
            fence_state = cls._step_fence_state(line, fence_state)
            if not was_fenced and fence_state is not None:
                fence_open_line = line_no
            if was_fenced or fence_state is not None:
                continue
            heading = cls._match_atx_heading(line)
            if heading is None:
                continue
            level, raw_title = heading
            norm_title = cls.normalize_heading_title(raw_title)
            if not norm_title:
                return None, f"Line {line_no}: empty ATX Markdown heading title."
            if prev_level == 0 and level != 1:
                return None, f"Line {line_no}: first Markdown heading must be level 1 ('#'), got level {level}."
            if prev_level > 0 and level > prev_level + 1:
                return None, f"Line {line_no}: skipped Markdown heading level {prev_level} -> {level} on '{norm_title}'."
            prev_level = level

            while stack and stack[-1]["level"] >= level:
                sections[stack.pop()["sec_index"]]["line_end_idx"] = idx

            parent_seen = stack[-1]["children_seen"] if stack else root_seen
            fold_title = norm_title.casefold()
            if fold_title in parent_seen:
                return None, f"Line {line_no}: duplicate sibling Markdown heading '{norm_title}'."
            parent_seen.add(fold_title)

            if stack and sections[stack[-1]["sec_index"]]["first_child_idx"] is None:
                sections[stack[-1]["sec_index"]]["first_child_idx"] = idx

            path_parts = [entry["title"] for entry in stack] + [norm_title]
            sec_index = len(sections)
            sections.append({
                "path": cls.PATH_DELIMITER.join(path_parts), "title": norm_title, "level": level,
                "line_start_idx": idx, "line_end_idx": len(lines), "first_child_idx": None,
            })
            stack.append({"level": level, "title": norm_title, "sec_index": sec_index, "children_seen": set()})

        if fence_state is not None:
            return None, f"Line {fence_open_line}: unclosed Markdown code fence in source document."

        total_lines = len(lines)
        for sec in sections:
            sec["line_end_idx"] = min(sec["line_end_idx"], total_lines)
            sec["preamble_start_idx"] = sec["line_start_idx"] + 1
            sec["preamble_end_idx"] = (
                sec["first_child_idx"] if sec["first_child_idx"] is not None else sec["line_end_idx"]
            )
        return sections, None

    @classmethod
    def _segment_matches_paren_prefix(cls, query_seg: str, doc_seg: str) -> bool:
        q_cf, d_str = query_seg.strip().casefold(), doc_seg.strip()
        if not q_cf or q_cf == d_str.casefold():
            return bool(q_cf)
        depth, n = 0, len(d_str)
        for idx, ch in enumerate(d_str):
            if ch in "([":
                if depth == 0 and ch == "(" and d_str[: idx].strip().casefold() == q_cf:
                    return True
                depth += 1
                continue
            if ch in ")]":
                depth = max(0, depth - 1)
                continue
            if depth > 0:
                continue
            is_dash = ch in ("\u2013", "\u2014") or (
                ch == "-"
                and (
                    (idx > 0 and d_str[idx - 1].isspace() and idx + 1 < n and d_str[idx + 1].isspace())
                    or (idx + 1 < n and d_str[idx + 1] == "-")
                )
            )
            if (ch in (":", ",") or is_dash) and d_str[: idx].strip().casefold() == q_cf:
                return True
        return False

    @classmethod
    def _format_not_found_candidates(
        cls, sections: Sequence[Dict[str, Any]], lookup_path: str, is_preamble: bool
    ) -> str:
        leaf_q = lookup_path.split(cls.PATH_DELIMITER)[-1].casefold()
        words = [w for w in re.split(r"\W+", leaf_q) if len(w) >= 2]
        scored = sorted(
            (-score, idx, sec["path"])
            for idx, sec in enumerate(sections)
            if (
                score := (2 if (leaf_q and (leaf_q in sec["title"].casefold() or sec["title"].casefold() in leaf_q)) else 0)
                + sum(1 for w in words if w in sec["title"].casefold() or w in sec["path"].casefold())
            )
            > 0
        )
        sfx = f"{cls.PATH_DELIMITER}{cls.PREAMBLE_SELECTOR}" if is_preamble else ""
        ordered = [p for _, _, p in scored] or [sec["path"] for sec in sections]
        shown = ", ".join(f"'{p}{sfx}'" for p in ordered[:8])
        more = f" (+{len(ordered) - 8} more)" if len(ordered) > 8 else ""
        return f"Markdown section '{lookup_path}' not found. Candidate section paths: {shown}{more}."

    @classmethod
    def resolve_section_target(
        cls, sections: Sequence[Dict[str, Any]], section_spec: str
    ) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        """Resolve exact, unique suffix, or unique paren/colon/comma/dash prefix section path."""
        canon_spec, spec_err = cls.canonicalize_section_spec(section_spec)
        if spec_err is not None or canon_spec is None:
            return None, spec_err or "Invalid Markdown section selector."
        if not sections:
            return None, "Markdown document contains no ATX headings."

        is_preamble = canon_spec.endswith(cls.PATH_DELIMITER + cls.PREAMBLE_SELECTOR)
        lookup_path = (
            canon_spec[: -(len(cls.PATH_DELIMITER) + len(cls.PREAMBLE_SELECTOR))]
            if is_preamble
            else canon_spec
        )
        q_parts = lookup_path.split(cls.PATH_DELIMITER)
        q_fold, k = [p.casefold() for p in q_parts], len(q_parts)
        sfx = f"{cls.PATH_DELIMITER}{cls.PREAMBLE_SELECTOR}" if is_preamble else ""

        def wrap(hit: Dict[str, Any]) -> Tuple[Dict[str, Any], None]:
            return {
                "section": hit, "section_path": hit["path"], "is_preamble": is_preamble,
                "canonical_target": f"{hit['path']}{sfx}",
            }, None

        def fail_ambiguous(hits: Sequence[Dict[str, Any]]) -> Tuple[None, str]:
            cands = ", ".join(f"'{m['path']}{sfx}'" for m in hits[: 8])
            more = f" (+{len(hits) - 8} more)" if len(hits) > 8 else ""
            return None, (
                f"Ambiguous Markdown section '{canon_spec}' matched {len(hits)} headings: "
                f"{cands}{more}. Disambiguate with a longer 'Parent >> Heading' suffix."
            )

        for sec in sections:
            if sec["path"] == lookup_path:
                return wrap(sec)
        sec_parts = [(sec, sec["path"].split(cls.PATH_DELIMITER)) for sec in sections]
        for sec, parts in sec_parts:
            if len(parts) == k and [p.casefold() for p in parts] == q_fold:
                return wrap(sec)

        exact_sfx = [sec for sec, parts in sec_parts if len(parts) >= k and parts[-k :] == q_parts]
        if len(exact_sfx) == 1:
            return wrap(exact_sfx[0])
        fold_sfx = [sec for sec, parts in sec_parts if len(parts) >= k and [p.casefold() for p in parts[-k :]] == q_fold]
        if len(fold_sfx) == 1:
            return wrap(fold_sfx[0])
        if len(fold_sfx) >= 2:
            return fail_ambiguous(fold_sfx)

        for full_only in (True, False):
            matches = [
                sec for sec, parts in sec_parts
                if (len(parts) == k if full_only else len(parts) >= k)
                and all(cls._segment_matches_paren_prefix(q, d) for q, d in zip(q_parts, parts[-k :]))
            ]
            if len(matches) == 1:
                return wrap(matches[0])
            if len(matches) >= 2:
                return fail_ambiguous(matches)

        return None, cls._format_not_found_candidates(sections, lookup_path, is_preamble)

    @classmethod
    def extract_section_slice(
        cls, source_text: str, section_spec: str
    ) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        """Extract 1-based start/end lines and verbatim text slice for section_spec or #preamble."""
        norm_src = str(source_text or "").replace("\r\n", "\n").replace("\r", "\n")
        lines = norm_src.split("\n")
        if lines and lines[-1] == "":
            lines = lines[:-1]
        sections, idx_err = cls.index_sections(norm_src)
        if idx_err is not None or sections is None:
            return None, idx_err or "Failed to index Markdown headings."
        resolved, res_err = cls.resolve_section_target(sections, section_spec)
        if res_err is not None or resolved is None:
            return None, res_err or "Markdown section not found."

        sec, canon_target = resolved["section"], resolved["canonical_target"]
        if resolved["is_preamble"]:
            s_idx, e_idx = cls._trim_blank_bounds(lines, sec["preamble_start_idx"], sec["preamble_end_idx"])
            if s_idx >= e_idx:
                anchor = min(len(lines), sec["line_start_idx"] + 1)
                return {"symbol": canon_target, "kind": "markdown_preamble", "start_line": anchor, "end_line": anchor, "slice": ""}, None
            return {
                "symbol": canon_target, "kind": "markdown_preamble",
                "start_line": s_idx + 1, "end_line": e_idx, "slice": "\n".join(lines[s_idx:e_idx]) + "\n",
            }, None

        s_idx, e_idx = sec["line_start_idx"], sec["line_end_idx"]
        while e_idx > s_idx + 1 and not lines[e_idx - 1].strip():
            e_idx -= 1
        return {
            "symbol": canon_target, "kind": "markdown_section",
            "start_line": s_idx + 1, "end_line": e_idx, "slice": "\n".join(lines[s_idx:e_idx]) + "\n",
        }, None

    @classmethod
    def compute_section_digests(cls, source_text: str) -> Dict[str, str]:
        """Return {section_or_preamble_path: sha256_hex} over LF-normalized slices."""
        norm_src = str(source_text or "").replace("\r\n", "\n").replace("\r", "\n")
        sections, idx_err = cls.index_sections(norm_src)
        if idx_err is not None or not sections:
            return {}
        digests: Dict[str, str] = {}
        for sec in sections:
            for spec in (sec["path"], sec["path"] + cls.PATH_DELIMITER + cls.PREAMBLE_SELECTOR):
                info, err = cls.extract_section_slice(norm_src, spec)
                if err is None and info is not None:
                    digests[spec] = hashlib.sha256(info["slice"].encode("utf-8")).hexdigest()
        return digests

    def apply_patch(
        self,
        source_text: str,
        raw_patch_text: str,
        target_path: Optional[Path | str] = None,
    ) -> Tuple[Optional[str], Optional[str]]:
        """Apply Markdown subsection and preamble hunks in reverse span order and verify hierarchy."""
        clean_patch = self.validator.unwrap_inline_code_stream_links(
            self.validator.clean_zero_width(str(raw_patch_text or ""))
        )
        hunks, h_err = self.parse_hunks(clean_patch)
        if h_err is not None or hunks is None:
            return None, h_err

        norm_src = str(source_text or "").replace("\r\n", "\n").replace("\r", "\n")
        working_lines = norm_src.split("\n")
        if working_lines and working_lines[-1] == "":
            working_lines = working_lines[:-1]

        sections, idx_err = self.index_sections(norm_src)
        if idx_err is not None or sections is None:
            return None, idx_err
        if not sections:
            return None, "Cannot apply Markdown section patch to a document with zero ATX headings."

        sec_by_path = {sec["path"]: sec for sec in sections}
        resolved_ops: List[Dict[str, Any]] = []
        resolved_views: List[Dict[str, Any]] = []
        for order_idx, hunk in enumerate(hunks):
            plan_item, r_err = self._resolve_hunk_plan(
                hunk, sections, sec_by_path, order_idx, working_lines=working_lines
            )
            if r_err is not None or plan_item is None:
                return None, r_err
            resolved_views.append({
                "op": hunk["op"], "target": plan_item["canonical_target"], "header_line": hunk["header_line"],
            })
            if not plan_item.get("noop"):
                resolved_ops.append(plan_item)

        post_conflict = self._validate_hunk_target_combinations(resolved_views)
        if post_conflict is not None:
            return None, post_conflict

        resolved_ops.sort(
            key=lambda it: (it["start_idx"], it["end_idx"], it["op_rank"], it["order_idx"]),
            reverse=True,
        )
        for item in resolved_ops:
            self._splice_resolved_hunk(working_lines, item)

        while working_lines and not working_lines[0].strip():
            working_lines.pop(0)
        while working_lines and not working_lines[-1].strip():
            working_lines.pop()

        result_text = ("\n".join(working_lines) + "\n") if working_lines else ""
        if result_text:
            post_sections, post_err = self.index_sections(result_text)
            if post_err is not None or post_sections is None:
                label = f" in {target_path}" if target_path else ""
                return None, f"Post-patch Markdown hierarchy invalid{label}: {post_err}"
        return result_text, None

    @classmethod
    def _step_fence_state(
        cls, line: str, fence_state: Optional[Tuple[str, int]]
    ) -> Optional[Tuple[str, int]]:
        m = cls._FENCE_OPEN_RE.match(line)
        if m is None:
            return fence_state
        marker, rest = m.group(1), m.group(2)
        ch, count = marker[0], len(marker)
        if fence_state is None:
            if ch == "`" and "`" in rest:
                return None
            return (ch, count)
        open_ch, open_len = fence_state
        if ch == open_ch and count >= open_len and not rest.strip():
            return None
        return fence_state

    @classmethod
    def _match_atx_heading(cls, line: str) -> Optional[Tuple[int, str]]:
        m = cls._ATX_HEADING_RE.match(line)
        if m is None:
            return None
        hashes = m.group(1)
        raw_rest = m.group(2)
        if raw_rest is None:
            stripped = line.lstrip(" ")
            if len(stripped) > len(hashes) and not stripped[len(hashes)].isspace():
                return None
            return len(hashes), ""
        return len(hashes), raw_rest

    @classmethod
    def _finalize_parsed_hunk(cls, hunk: Dict[str, Any]) -> Optional[str]:
        op = hunk["op"]
        body_lines = list(hunk["body_lines"])
        while body_lines and not body_lines[0].strip():
            body_lines.pop(0)
        while body_lines and not body_lines[-1].strip():
            body_lines.pop()
        if op == "delete":
            if body_lines:
                return f"Line {hunk['header_line']}: '@@ delete {hunk['target']}' must have an empty body."
        elif not body_lines:
            return f"Line {hunk['header_line']}: '@@ {op} {hunk['target']}' requires a non-empty body."
        hunk["clean_lines"] = body_lines
        return None

    @classmethod
    def _validate_hunk_target_combinations(cls, hunks: Sequence[Dict[str, Any]]) -> Optional[str]:
        seen_op_target: set[Tuple[str, str]] = set()
        mutating_sections: List[Tuple[str, str, int]] = []
        for h in hunks:
            pair = (h["op"], h["target"])
            if pair in seen_op_target:
                return f"Line {h['header_line']}: duplicate '@@ {h['op']} {h['target']}' hunk."
            seen_op_target.add(pair)
            if h["op"] in ("replace", "delete"):
                mutating_sections.append((h["op"], h["target"], h["header_line"]))

        for op_a, target_a, line_a in mutating_sections:
            if target_a.endswith(cls.PATH_DELIMITER + cls.PREAMBLE_SELECTOR):
                continue
            prefix = target_a + cls.PATH_DELIMITER
            for h in hunks:
                if h["header_line"] == line_a and h["op"] == op_a and h["target"] == target_a:
                    continue
                if h["target"] == target_a and h["op"] in ("replace", "delete"):
                    return f"Line {h['header_line']}: conflicting '{h['op']}' and '{op_a}' on '{target_a}'."
                if h["target"].startswith(prefix):
                    return (
                        f"Line {h['header_line']}: overlapping Markdown targets '{target_a}' "
                        f"and '{h['target']}' in same PATCH block."
                    )
        return None

    @staticmethod
    def _trim_blank_bounds(lines: Sequence[str], start_idx: int, end_idx: int) -> Tuple[int, int]:
        s_idx, e_idx = max(0, start_idx), max(0, end_idx)
        while s_idx < e_idx and not lines[s_idx].strip():
            s_idx += 1
        while e_idx > s_idx and not lines[e_idx - 1].strip():
            e_idx -= 1
        return s_idx, e_idx

    @classmethod
    def _normalize_compare_lines(cls, lines: Sequence[str]) -> Tuple[str, ...]:
        s_idx, e_idx = cls._trim_blank_bounds(lines, 0, len(lines))
        trimmed = lines[s_idx:e_idx]
        out: List[str] = []
        fence_state: Optional[Tuple[str, int]] = None
        for raw_ln in trimmed:
            was_fenced = fence_state is not None
            fence_state = cls._step_fence_state(raw_ln, fence_state)
            if was_fenced or fence_state is not None:
                out.append(raw_ln.rstrip())
                continue
            if not raw_ln.strip():
                if out and out[-1] != "":
                    out.append("")
                continue
            h_match = cls._match_atx_heading(raw_ln)
            if h_match is not None:
                lvl, raw_title = h_match
                out.append(f"{'#' * lvl} {cls.normalize_heading_title(raw_title)}")
            else:
                out.append(raw_ln.rstrip())
        return tuple(out)

    @classmethod
    def _split_hunk_top_sections(
        cls, clean_lines: Sequence[str]
    ) -> Optional[List[Tuple[int, str, List[str]]]]:
        if not clean_lines:
            return None
        first_h = cls._match_atx_heading(clean_lines[0])
        if first_h is None:
            return None
        top_level, first_raw = first_h
        first_title = cls.normalize_heading_title(first_raw)
        if not first_title:
            return None

        blocks: List[Tuple[int, str, List[str]]] = []
        cur_title = first_title
        cur_lines: List[str] = [clean_lines[0]]
        fence_state: Optional[Tuple[str, int]] = None

        for line in clean_lines[1 : ]:
            was_fenced = fence_state is not None
            fence_state = cls._step_fence_state(line, fence_state)
            if not was_fenced and fence_state is None:
                h_match = cls._match_atx_heading(line)
                if h_match is not None:
                    lvl, raw_t = h_match
                    if lvl < top_level:
                        return None
                    if lvl == top_level:
                        norm_t = cls.normalize_heading_title(raw_t)
                        if not norm_t:
                            return None
                        blocks.append((top_level, cur_title, cur_lines))
                        cur_title = norm_t
                        cur_lines = [line]
                        continue
            cur_lines.append(line)

        blocks.append((top_level, cur_title, cur_lines))
        return blocks

    @classmethod
    def _are_top_blocks_present(
        cls,
        clean_lines: Sequence[str],
        sec_by_path: Dict[str, Dict[str, Any]],
        working_lines: Sequence[str],
        parent_for_level_fn: Any,
    ) -> bool:
        top_blocks = cls._split_hunk_top_sections(clean_lines)
        if not top_blocks:
            return False
        for blk_lvl, blk_title, blk_lines in top_blocks:
            anc_info = parent_for_level_fn(blk_lvl)
            if anc_info is None:
                return False
            anc_path, ok_lvl = anc_info
            if not ok_lvl or (anc_path and anc_path not in sec_by_path):
                return False
            cand_path = f"{anc_path}{cls.PATH_DELIMITER}{blk_title}" if anc_path else blk_title
            cand_sec = sec_by_path.get(cand_path)
            if cand_sec is None or cand_sec["level"] != blk_lvl:
                return False
            disk_slice = working_lines[cand_sec["line_start_idx"] : cand_sec["line_end_idx"]]
            if cls._normalize_compare_lines(disk_slice) != cls._normalize_compare_lines(blk_lines):
                return False
        return True

    @classmethod
    def _is_hunk_already_applied(
        cls,
        hunk: Dict[str, Any],
        sec: Optional[Dict[str, Any]],
        sec_path: str,
        is_preamble: bool,
        sections: Sequence[Dict[str, Any]],
        sec_by_path: Dict[str, Dict[str, Any]],
        working_lines: Optional[Sequence[str]],
    ) -> bool:
        if working_lines is None:
            return False
        op, clean_lines = hunk["op"], hunk["clean_lines"]
        raw_parent = sec_path.rsplit(cls.PATH_DELIMITER, 1)[0] if cls.PATH_DELIMITER in sec_path else ""
        parent_res, _ = cls.resolve_section_target(sections, raw_parent) if raw_parent else (None, None)
        parent_path = parent_res["section_path"] if parent_res is not None else raw_parent
        root_title = sec_path.split(cls.PATH_DELIMITER, 1)[0]

        if op == "delete":
            if is_preamble:
                if sec is None:
                    return False
                s_i, e_i = cls._trim_blank_bounds(working_lines, sec["preamble_start_idx"], sec["preamble_end_idx"])
                return s_i >= e_i
            return sec is None and bool((parent_path and parent_path in sec_by_path) or (raw_parent and root_title in sec_by_path))

        if op == "replace":
            if sec is not None:
                s_i = sec["preamble_start_idx"] if is_preamble else sec["line_start_idx"]
                e_i = sec["preamble_end_idx"] if is_preamble else sec["line_end_idx"]
                return cls._normalize_compare_lines(working_lines[s_i:e_i]) == cls._normalize_compare_lines(clean_lines)
            if is_preamble or (parent_path and parent_path not in sec_by_path):
                return False
            exp_lvl = sec_by_path[parent_path]["level"] + 1 if parent_path else 1
            return cls._are_top_blocks_present(clean_lines, sec_by_path, working_lines, lambda lvl: (parent_path, lvl == exp_lvl))

        if is_preamble:
            if sec is None:
                return False
            norm_h = cls._normalize_compare_lines(clean_lines)
            norm_p = cls._normalize_compare_lines(working_lines[sec["preamble_start_idx"] : sec["preamble_end_idx"]])
            if not norm_h or len(norm_p) < len(norm_h):
                return False
            return norm_p[: len(norm_h)] == norm_h if op == "insert_before" else norm_p[-len(norm_h) :] == norm_h

        base_str = (
            f"{parent_path}{cls.PATH_DELIMITER}{sec_path.rsplit(cls.PATH_DELIMITER, 1)[-1]}"
            if parent_path and cls.PATH_DELIMITER in sec_path
            else (sec["path"] if sec is not None else sec_path)
        )
        parts = base_str.split(cls.PATH_DELIMITER)
        return cls._are_top_blocks_present(
            clean_lines, sec_by_path, working_lines,
            lambda lvl: (cls.PATH_DELIMITER.join(parts[: lvl - 1]), True) if 1 <= lvl <= len(parts) + 1 else None,
        )

    @classmethod
    def _resolve_hunk_plan(
        cls,
        hunk: Dict[str, Any],
        sections: Sequence[Dict[str, Any]],
        sec_by_path: Dict[str, Dict[str, Any]],
        order_idx: int,
        working_lines: Optional[Sequence[str]] = None,
    ) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        target, op = hunk["target"], hunk["op"]
        is_preamble = target.endswith(cls.PATH_DELIMITER + cls.PREAMBLE_SELECTOR)
        raw_sec_path = target[: -(len(cls.PATH_DELIMITER) + len(cls.PREAMBLE_SELECTOR))] if is_preamble else target
        resolved, res_err = cls.resolve_section_target(sections, target)
        if resolved is None and res_err and res_err.startswith("Ambiguous Markdown section"):
            return None, f"Line {hunk['header_line']}: {res_err}"

        sec = resolved["section"] if resolved is not None else None
        sec_path = resolved["section_path"] if resolved is not None else raw_sec_path
        canon_target = resolved["canonical_target"] if resolved is not None else target

        if cls._is_hunk_already_applied(hunk, sec, sec_path, is_preamble, sections, sec_by_path, working_lines):
            return {
                "op": op, "noop": True, "canonical_target": canon_target, "is_preamble": is_preamble,
                "start_idx": 0, "end_idx": 0, "op_rank": 0, "order_idx": order_idx, "clean_lines": hunk["clean_lines"],
            }, None
        if sec is None:
            return None, f"Line {hunk['header_line']}: {res_err or f'Markdown section {sec_path!r} not found.'}"

        s_idx, e_idx = (sec["preamble_start_idx"], sec["preamble_end_idx"]) if is_preamble else (sec["line_start_idx"], sec["line_end_idx"])
        start_idx, end_idx, op_rank = (
            (s_idx, s_idx, 1) if op == "insert_before" else ((e_idx, e_idx, 3) if op == "insert_after" else (s_idx, e_idx, 2))
        )
        return {
            "op": op, "noop": False, "canonical_target": canon_target, "is_preamble": is_preamble,
            "start_idx": start_idx, "end_idx": end_idx, "op_rank": op_rank, "order_idx": order_idx,
            "clean_lines": hunk["clean_lines"],
        }, None

    @classmethod
    def _splice_resolved_hunk(cls, working_lines: List[str], item: Dict[str, Any]) -> None:
        s_idx, e_idx = item["start_idx"], item["end_idx"]
        op, body = item["op"], item["clean_lines"]
        if op == "delete":
            repl = [""] if item["is_preamble"] and e_idx < len(working_lines) else []
        elif item["is_preamble"]:
            repl = ["", *body, ""] if e_idx < len(working_lines) else ["", *body]
        else:
            lead = [""] if s_idx > 0 else []
            tail = [""] if e_idx < len(working_lines) else []
            repl = [*lead, *body, *tail]

        working_lines[s_idx:e_idx] = repl
        cls._normalize_splice_boundaries(working_lines, s_idx, s_idx + len(repl))

    @classmethod
    def _normalize_splice_boundaries(cls, lines: List[str], left_idx: int, right_idx: int) -> None:
        for boundary in (right_idx, left_idx):
            while 0 < boundary < len(lines) and not lines[boundary - 1].strip() and not lines[boundary].strip():
                lines.pop(boundary)
                if boundary < right_idx:
                    right_idx -= 1
            if 0 < boundary < len(lines):
                prev_is_h = cls._match_atx_heading(lines[boundary - 1]) is not None
                next_is_h = cls._match_atx_heading(lines[boundary]) is not None
                if (prev_is_h and lines[boundary].strip()) or (next_is_h and lines[boundary - 1].strip()):
                    lines.insert(boundary, "")
                    if boundary <= right_idx:
                        right_idx += 1
