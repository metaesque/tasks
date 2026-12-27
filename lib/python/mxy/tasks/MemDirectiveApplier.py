"""Decoupled Mode B [MEM] parser, validator, quarantine helper, and JSONL/Markdown applier."""

import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from mxy.tasks.CodeValidator import CodeValidator
from mxy.tasks.WorkspacePaths import WorkspacePaths


class MemDirectiveApplier:
    """Validates and applies Mode B [MEM] blocks into qs/data/memory/ with zero mxy.qs imports."""

    VALID_KINDS = ("MEM", "STORY")
    VALID_SCOPES = ("user", "workspace", "project")
    VALID_CATEGORIES = (
        "notation",
        "preference",
        "mental_model",
        "biography",
        "relationship",
        "architecture",
    )
    SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,95}$")
    DO_NOT_INGEST_RE = re.compile(r"do[-_\s]*not[-_\s]*ingest", re.IGNORECASE)
    LINE_NUM_RE = re.compile(r"\bline\s+(\d+)\b", re.IGNORECASE)

    @staticmethod
    def _default_utc_iso() -> str:
        """Return current UTC timestamp formatted as YYYY-MM-DDTHH:MM:SSZ."""
        return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    @staticmethod
    def _write_atomic(target_path: Path, content: str) -> None:
        """Atomically write UTF-8 content to target_path via same-directory temp replacement."""
        target_path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            prefix=f".{target_path.name}.",
            suffix=".tmp",
            dir=str(target_path.parent),
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(content)
            os.replace(tmp_name, target_path)
        except Exception:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
            raise

    @classmethod
    def normalize_clean_text(cls, raw_text: Any) -> str:
        """Strip backticks, replace em/en-dashes, and normalize founder full names."""
        text = str(raw_text or "").replace("\x60", "")
        text = text.replace("\u2014", " - ").replace("\u2013", "-")
        text = re.sub(r"\bWade\s+Martin\s+Holst\b", "Wade Holst", text)
        text = re.sub(r"\bPaige\s+Fletcher\b", "Paige Holst", text)
        return " ".join(text.split()).strip()

    @classmethod
    def _normalize_slug(cls, raw_slug: Any) -> str:
        """Normalize a raw slug or story_slug into lowercase [a-z0-9_.-] and validate."""
        cleaned = str(raw_slug or "").strip().lower()
        cleaned = re.sub(r"[\s/]+", "_", cleaned)
        cleaned = re.sub(r"[^a-z0-9_.-]+", "", cleaned).strip("._-")
        if not cleaned or not cls.SLUG_RE.match(cleaned):
            raise ValueError(
                f"Invalid [MEM] slug {raw_slug!r}; expected lowercase [a-z0-9_.-] identifier."
            )
        return cleaned

    @classmethod
    def validate_record(
        cls,
        raw: Mapping[str, Any],
        default_recorded_at: str = "",
        default_source_ref: str = "",
    ) -> Dict[str, Any]:
        """Validate and canonicalize one MEM or STORY dict while rejecting DO-NOT-INGEST."""
        if not isinstance(raw, Mapping):
            raise ValueError("[MEM] entry must be a JSON object.")
        probe_json = json.dumps(dict(raw), ensure_ascii=False)
        if cls.DO_NOT_INGEST_RE.search(probe_json):
            raise ValueError(
                "[MEM] rejects DO-NOT-INGEST content; exclude private rumors and secrets."
            )

        raw_kind = str(raw.get("kind") or ("STORY" if raw.get("story_slug") else "MEM")).strip().upper()
        if raw_kind not in cls.VALID_KINDS:
            raise ValueError(
                f"Invalid [MEM] kind {raw_kind!r}; expected 'MEM' or 'STORY'."
            )
        raw_scope = str(raw.get("scope") or "user").strip().lower()
        if raw_scope not in cls.VALID_SCOPES:
            raise ValueError(
                f"Invalid [MEM] scope {raw_scope!r}; expected user, workspace, or project."
            )
        default_cat = "biography" if raw_kind == "STORY" else "preference"
        raw_cat = str(raw.get("category") or default_cat).strip().lower()
        if raw_cat not in cls.VALID_CATEGORIES:
            raise ValueError(
                f"Invalid [MEM] category {raw_cat!r}; expected one of {cls.VALID_CATEGORIES}."
            )

        slug = cls._normalize_slug(raw.get("slug") or raw.get("story_slug") or raw.get("mem_id"))
        summary = cls.normalize_clean_text(raw.get("summary") or raw.get("fact") or "")
        if not summary:
            raise ValueError(f"[MEM] record '{slug}' requires a non-empty 'summary'.")
        details = cls.normalize_clean_text(raw.get("details") or raw.get("detail") or "")
        source_ref = cls.normalize_clean_text(
            raw.get("source_ref") or raw.get("source") or default_source_ref
        )
        recorded_at = cls.normalize_clean_text(
            raw.get("recorded_at") or raw.get("date") or default_recorded_at
        )
        raw_sup = str(raw.get("supersedes") or "").strip()
        supersedes = cls._normalize_slug(raw_sup) if raw_sup else ""

        rec: Dict[str, Any] = {
            "kind": raw_kind,
            "scope": raw_scope,
            "category": raw_cat,
            "slug": slug,
            "summary": summary,
            "details": details,
            "source_ref": source_ref,
            "recorded_at": recorded_at,
            "supersedes": supersedes,
        }
        if raw_kind == "STORY":
            rec["story_slug"] = slug
        return rec

    @classmethod
    def validate_mem_directive(
        cls, validator: CodeValidator, raw_mem_text: str
    ) -> Tuple[Optional[List[Dict[str, Any]]], Optional[str]]:
        """Parse and validate a [MEM] payload (JSON object, JSON array, or JSONL lines)."""
        trimmed = str(raw_mem_text or "").strip()
        if not trimmed:
            return None, "Empty [MEM] block; emit a JSON object, JSON array, or JSONL lines."
        unwrapped = "\n".join(validator.strip_outer_fence(trimmed.splitlines())).strip()
        if not unwrapped:
            return None, "Empty [MEM] block after unwrapping inner fence."
        if cls.DO_NOT_INGEST_RE.search(unwrapped):
            return None, "[MEM] rejects DO-NOT-INGEST content; exclude third-party rumors/secrets."

        raw_items: List[Any] = []
        try:
            parsed = json.loads(unwrapped)
            if isinstance(parsed, dict):
                raw_items = [parsed]
            elif isinstance(parsed, list):
                if not parsed:
                    return None, "[MEM] JSON array must contain at least 1 record object."
                raw_items = parsed
            else:
                return None, "[MEM] payload must be a JSON object, JSON array, or JSONL lines."
        except json.JSONDecodeError as whole_exc:
            non_empty = [
                (ln_no, ln.strip())
                for ln_no, ln in enumerate(unwrapped.splitlines(), 1)
                if ln.strip() and not ln.strip().startswith("#")
            ]
            if not non_empty:
                return None, "Empty [MEM] block; zero JSON records found."
            if unwrapped.lstrip().startswith("["):
                return (
                    None,
                    f"Invalid JSON array in [MEM] at line {whole_exc.lineno}: {whole_exc.msg}",
                )
            for ln_no, clean_ln in non_empty:
                try:
                    item = json.loads(clean_ln)
                except json.JSONDecodeError as ln_exc:
                    return (
                        None,
                        f"Invalid JSON in [MEM] at line {ln_no}: {ln_exc.msg}",
                    )
                if not isinstance(item, dict):
                    return None, f"[MEM] JSONL entry at line {ln_no} must be a JSON object."
                raw_items.append(item)

        validated: List[Dict[str, Any]] = []
        for idx, item in enumerate(raw_items, 1):
            try:
                validated.append(cls.validate_record(item))
            except ValueError as exc:
                return None, f"[MEM] record #{idx}: {exc}"
        return validated, None

    @staticmethod
    def _closes_named_block(
        kind_f: Optional[str],
        tag_f: Optional[str],
        arg_f: Optional[str],
        want_tag: str,
        open_arg: Optional[str],
        expect_named: bool,
        line_indent: int,
        open_indent: int,
    ) -> bool:
        """Return True when a tag line closes an active FILE, PATCH, or APPEND block."""
        if kind_f != "CLOSE" or tag_f != want_tag:
            return False
        if expect_named:
            return bool(arg_f and open_arg and arg_f.strip().upper() == open_arg.strip().upper())
        arg_ok = arg_f is None or bool(
            open_arg and arg_f.strip().upper() == open_arg.strip().upper()
        )
        return arg_ok and line_indent <= open_indent

    @staticmethod
    def _consume_open_mem_tag(
        kind: Optional[str],
        tag: Optional[str],
        cleaned: str,
        line_no: int,
        mem_open: int,
        mem_buf: List[str],
        extracted: List[Tuple[int, str, Optional[str], int]],
        masked: List[str],
    ) -> Tuple[Optional[int], bool]:
        """Process a line inside an open [MEM] block; return (next_mem_open, consumed_line)."""
        if kind == "CLOSE" and tag == "MEM":
            extracted.append((mem_open, "\n".join(mem_buf), None, mem_open))
            mem_buf.clear()
            masked.append("")
            return None, True
        if kind == "CLOSE" and tag is not None:
            msg = (
                f"Mismatched closing [/{tag}] at line {line_no}; "
                f"expected [/MEM] (opened at line {mem_open})."
            )
            extracted.append((mem_open, "\n".join(mem_buf), msg, line_no))
            mem_buf.clear()
            masked.append("")
            return None, True
        if kind == "OPEN" and tag is not None:
            msg = f"Unclosed [MEM] (opened at line {mem_open}) before [{tag}] at line {line_no}."
            extracted.append((mem_open, "\n".join(mem_buf), msg, line_no))
            mem_buf.clear()
            return None, False
        mem_buf.append(cleaned)
        masked.append("")
        return mem_open, True

    @classmethod
    def _scan_top_level_mem_blocks(
        cls, raw_lines: List[str], parser: Any
    ) -> Tuple[bool, List[str], List[Tuple[int, str, Optional[str], int]]]:
        """Extract top-level [MEM] blocks while leaving FILE/PATCH/APPEND bodies untouched."""
        masked: List[str] = []
        extracted: List[Tuple[int, str, Optional[str], int]] = []
        other_tag: Optional[str] = None
        other_indent = 0
        other_arg: Optional[str] = None
        other_named = False
        mem_open: Optional[int] = None
        mem_buf: List[str] = []
        inner_ticks = 0
        saw_mem = False

        for idx, raw_line in enumerate(raw_lines):
            line_no = idx + 1
            line_indent = len(raw_line) - len(raw_line.lstrip(" "))
            if other_tag in ("FILE", "PATCH", "APPEND"):
                kf, tf, af = parser.match_tag_line(raw_line)
                if cls._closes_named_block(
                    kf, tf, af, other_tag, other_arg, other_named, line_indent, other_indent
                ):
                    other_tag, other_arg, other_named = None, None, False
                masked.append(raw_line)
                continue

            cleaned = parser.validator.clean_zero_width(raw_line)
            stripped = cleaned.strip()
            n_ticks = parser.validator.count_leading_backticks(stripped)
            if n_ticks >= 3:
                if inner_ticks == 0:
                    inner_ticks = n_ticks
                elif n_ticks >= inner_ticks and stripped == ("\x60" * n_ticks):
                    inner_ticks = 0
                if mem_open is not None:
                    mem_buf.append(cleaned)
                    masked.append("")
                else:
                    masked.append(raw_line)
                continue

            if inner_ticks == 0:
                kind, tag, arg = parser.match_tag_line(stripped)
                if mem_open is not None:
                    mem_open, consumed = cls._consume_open_mem_tag(
                        kind, tag, cleaned, line_no, mem_open, mem_buf, extracted, masked
                    )
                    if consumed:
                        continue

                if other_tag is None:
                    if kind == "OPEN" and tag == "MEM":
                        saw_mem, mem_open, mem_buf = True, line_no, []
                        masked.append("")
                        continue
                    if kind == "CLOSE" and tag == "MEM":
                        saw_mem = True
                        extracted.append(
                            (line_no, "", f"Unexpected closing [/MEM] at line {line_no}.", line_no)
                        )
                        masked.append("")
                        continue
                    if kind == "OPEN" and tag is not None:
                        other_tag, other_indent = tag, line_indent
                        if tag in ("FILE", "PATCH", "APPEND") and arg:
                            fp = parser.parse_file_tag_arg(arg)[0] if tag == "FILE" else arg.strip()
                            other_arg = fp
                            other_named = parser._has_named_closer(
                                raw_lines, idx + 1, fp, tag_name=tag
                            )
                        masked.append(raw_line)
                        continue
                elif kind == "CLOSE" and tag == other_tag:
                    other_tag = None
                    masked.append(raw_line)
                    continue

            if mem_open is not None:
                mem_buf.append(cleaned)
                masked.append("")
            else:
                masked.append(raw_line)

        if mem_open is not None:
            extracted.append(
                (
                    mem_open,
                    "\n".join(mem_buf),
                    f"Unclosed [MEM] block opened at line {mem_open}.",
                    max(1, len(mem_buf)),
                )
            )
        return saw_mem, masked, extracted

    @classmethod
    def _check_coexistence_errors(
        cls, blocks: Mapping[str, Any], res: Mapping[str, Any], errors: List[Dict[str, Any]]
    ) -> None:
        """Enforce non-coexistence of [MEM] with [PROBE], [READ], and Turn-0 [SPRINT]."""
        if blocks.get("PROBE"):
            errors.append(
                {
                    "channel": "PROBE",
                    "rel_path": None,
                    "line": 1,
                    "open_line": 1,
                    "message": (
                        "Cannot mix [PROBE] diagnostic blocks with [MEM] in the same "
                        "capture block (Zero Blind Patching rule)."
                    ),
                }
            )
        if blocks.get("READ") or res.get("raw_read_blocks"):
            errors.append(
                {
                    "channel": "READ",
                    "rel_path": None,
                    "line": 1,
                    "open_line": 1,
                    "message": (
                        "Cannot mix [READ] discovery blocks with [MEM] in the same "
                        "capture block (Zero Blind Patching rule)."
                    ),
                }
            )
        if (
            blocks.get("SPRINT")
            or blocks.get("SPRINT_SEED")
            or res.get("raw_sprint_blocks")
            or res.get("raw_sprint_seed_blocks")
        ):
            errors.append(
                {
                    "channel": "SPRINT",
                    "rel_path": None,
                    "line": 1,
                    "open_line": 1,
                    "message": (
                        "Cannot mix Turn-0 [SPRINT] manifest with [MEM] in the same "
                        "capture block (Turn-0 Zero-Code Planning rule)."
                    ),
                }
            )

    @classmethod
    def reconcile_parse_result(
        cls,
        raw_text: str,
        parse_fn: Callable[[str], Dict[str, Any]],
        parser: Any,
    ) -> Dict[str, Any]:
        """Extract and validate [MEM] blocks while preserving sibling line numbers."""
        no_bom = raw_text[1:] if raw_text.startswith(CodeValidator.BOM) else raw_text
        norm_lines = parser.validator.strip_outer_fence(
            no_bom.replace("\r\n", "\n").replace("\r", "\n").splitlines()
        )
        if not any("MEM" in ln.upper() for ln in norm_lines):
            res = parse_fn(raw_text)
            res["blocks"].setdefault("MEM", [])
            res.setdefault("raw_mem_blocks", [])
            return res

        saw_mem, masked_lines, extracted = cls._scan_top_level_mem_blocks(norm_lines, parser)
        if not saw_mem:
            res = parse_fn(raw_text)
            res["blocks"].setdefault("MEM", [])
            res.setdefault("raw_mem_blocks", [])
            return res

        res = parse_fn("\n".join(masked_lines))
        blocks = res["blocks"]
        blocks["MEM"] = []
        raw_mem_blocks: List[Dict[str, Any]] = []
        errors: List[Dict[str, Any]] = [
            err for err in res["errors"] if err.get("channel") != "NONE"
        ]

        for m_idx, (open_ln, body_str, struct_err, err_ln) in enumerate(extracted, 1):
            rel_q = f"mem_blocks/mem_{m_idx:02d}.jsonl"
            if struct_err is not None:
                raw_mem_blocks.append(
                    {
                        "index": m_idx,
                        "content": (body_str.strip() + "\n") if body_str.strip() else "",
                        "error": struct_err,
                        "line": err_ln,
                        "open_line": open_ln,
                    }
                )
                errors.append(
                    {
                        "channel": "MEM",
                        "rel_path": rel_q,
                        "line": err_ln,
                        "open_line": open_ln,
                        "message": struct_err,
                    }
                )
                continue

            recs, v_err = cls.validate_mem_directive(parser.validator, body_str)
            if v_err is not None or recs is None:
                m_match = cls.LINE_NUM_RE.search(v_err or "")
                line_in_blk = max(1, int(m_match.group(1))) if m_match else 1
                raw_mem_blocks.append(
                    {
                        "index": m_idx,
                        "content": (body_str.strip() + "\n") if body_str.strip() else "",
                        "error": v_err or "Invalid [MEM] directive.",
                        "line": line_in_blk,
                        "open_line": open_ln,
                    }
                )
                errors.append(
                    {
                        "channel": "MEM",
                        "rel_path": rel_q,
                        "line": line_in_blk,
                        "open_line": open_ln,
                        "message": f"{v_err} (opened at line {open_ln})",
                    }
                )
                continue

            blocks["MEM"].append(recs)
            norm_jsonl = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in recs)
            raw_mem_blocks.append(
                {
                    "index": m_idx,
                    "content": norm_jsonl,
                    "error": None,
                    "line": 1,
                    "open_line": open_ln,
                }
            )

        cls._check_coexistence_errors(blocks, res, errors)
        res["raw_mem_blocks"] = raw_mem_blocks
        res["errors"] = errors
        res["ok"] = len(errors) == 0
        res["error_summary"] = parser.format_errors_summary(errors)
        return res

    @staticmethod
    def _record_identity_key(rec: Mapping[str, Any]) -> Tuple[str, ...]:
        """Compute idempotent record identity key for MEM and STORY entries."""
        kind = str(rec.get("kind") or "MEM")
        slug = str(rec.get("slug") or "")
        if kind == "STORY":
            anchor = str(rec.get("source_ref") or rec.get("summary") or "")
            return ("STORY", slug, anchor)
        return ("MEM", str(rec.get("scope") or "user"), slug)

    @classmethod
    def render_memory_markdown(cls, records: Sequence[Mapping[str, Any]]) -> str:
        """Render zero-backtick, zero-em-dash MEMORY.md grouped by scope and category."""
        mem_items = [r for r in records if str(r.get("kind")) == "MEM"]
        superseded_slugs = {
            str(r.get("supersedes")).strip()
            for r in mem_items
            if str(r.get("supersedes") or "").strip()
        }
        active = [r for r in mem_items if str(r.get("slug")) not in superseded_slugs]
        superseded = [r for r in mem_items if str(r.get("slug")) in superseded_slugs]

        lines: List[str] = [
            "# MetaClaw Durable Memory Index",
            "",
            (
                f"Active MEM records: {len(active)} | "
                f"Superseded MEM records: {len(superseded)} | "
                "Zero inline backticks enforced."
            ),
            "",
        ]
        for scope in cls.VALID_SCOPES:
            scoped = [r for r in active if r.get("scope") == scope]
            if not scoped:
                continue
            lines.append(f"## Scope: {scope}")
            lines.append("")
            for cat in cls.VALID_CATEGORIES:
                cat_items = sorted(
                    (r for r in scoped if r.get("category") == cat),
                    key=lambda item: str(item.get("slug") or ""),
                )
                if not cat_items:
                    continue
                lines.append(f"### Category: {cat}")
                lines.append("")
                for item in cat_items:
                    slug = cls.normalize_clean_text(item.get("slug"))
                    summary = cls.normalize_clean_text(item.get("summary"))
                    details = cls.normalize_clean_text(item.get("details"))
                    src = cls.normalize_clean_text(item.get("source_ref"))
                    rec_at = cls.normalize_clean_text(item.get("recorded_at"))
                    sup = cls.normalize_clean_text(item.get("supersedes"))
                    meta_parts = [p for p in (rec_at, src, f"supersedes {sup}" if sup else "") if p]
                    meta_sfx = f" ({'; '.join(meta_parts)})" if meta_parts else ""
                    detail_sfx = f" Details: {details}" if details else ""
                    lines.append(f"- **{slug}:** {summary}{detail_sfx}{meta_sfx}")
                lines.append("")

        if superseded:
            lines.append("## Superseded Memories")
            lines.append("")
            for item in sorted(superseded, key=lambda r: str(r.get("slug") or "")):
                slug = cls.normalize_clean_text(item.get("slug"))
                summary = cls.normalize_clean_text(item.get("summary"))
                src = cls.normalize_clean_text(item.get("source_ref"))
                src_sfx = f" ({src})" if src else ""
                lines.append(f"- **{slug}:** {summary}{src_sfx}")
            lines.append("")
        return "\n".join(lines).rstrip() + "\n"

    @classmethod
    def render_stories_markdown(cls, records: Sequence[Mapping[str, Any]]) -> str:
        """Render chronological Story Weaver STORIES_INDEX.md grouped by story_slug."""
        stories = [r for r in records if str(r.get("kind")) == "STORY"]
        by_slug: Dict[str, List[Mapping[str, Any]]] = {}
        for item in stories:
            slug = str(item.get("slug") or item.get("story_slug") or "")
            by_slug.setdefault(slug, []).append(item)

        ordered_groups: List[Tuple[str, List[Mapping[str, Any]]]] = []
        for slug, items in by_slug.items():
            sorted_items = sorted(
                items,
                key=lambda r: (str(r.get("recorded_at") or "9999"), str(r.get("source_ref") or "")),
            )
            ordered_groups.append((slug, sorted_items))
        ordered_groups.sort(
            key=lambda pair: (str(pair[1][0].get("recorded_at") or "9999"), pair[0])
        )

        lines: List[str] = [
            "# MetaClaw Story Weaver Index",
            "",
            (
                f"Unique recurring stories: {len(ordered_groups)} | "
                f"Total tellings indexed: {len(stories)}"
            ),
            "",
        ]
        for slug, items in ordered_groups:
            lead = items[0]
            cat = cls.normalize_clean_text(lead.get("category") or "biography")
            scope = cls.normalize_clean_text(lead.get("scope") or "user")
            lines.append(f"## {cls.normalize_clean_text(slug)} ({len(items)} telling(s), {scope}/{cat})")
            lines.append("")
            for entry in items:
                rec_at = cls.normalize_clean_text(entry.get("recorded_at") or "undated")
                src = cls.normalize_clean_text(entry.get("source_ref") or "unspecified")
                summary = cls.normalize_clean_text(entry.get("summary"))
                details = cls.normalize_clean_text(entry.get("details"))
                detail_sfx = f" Details: {details}" if details else ""
                lines.append(f"- **[{rec_at} | {src}]:** {summary}{detail_sfx}")
            lines.append("")
        return "\n".join(lines).rstrip() + "\n"

    @classmethod
    def upsert_and_compile(
        cls,
        projects_root: Path,
        records_batches: Sequence[Sequence[Mapping[str, Any]]],
        source_label: str = "",
        clock_fn: Optional[Callable[[], str]] = None,
    ) -> Dict[str, Any]:
        """Upsert MEM/STORY records into qs/data/memory/memories.jsonl and compile Markdown."""
        mem_dir = Path(projects_root).resolve() / "qs" / "data" / "memory"
        jsonl_path = mem_dir / "memories.jsonl"
        mem_md_path = mem_dir / "MEMORY.md"
        stories_md_path = mem_dir / "STORIES_INDEX.md"
        now_iso = (clock_fn or cls._default_utc_iso)()

        existing: List[Dict[str, Any]] = []
        if jsonl_path.is_file():
            for raw_ln in jsonl_path.read_text(encoding="utf-8").splitlines():
                if raw_ln.strip():
                    existing.append(cls.validate_record(json.loads(raw_ln)))

        idx_by_key: Dict[Tuple[str, ...], int] = {
            cls._record_identity_key(r): i for i, r in enumerate(existing)
        }
        added = 0
        updated = 0
        for batch in records_batches:
            for raw_rec in batch:
                had_explicit_ts = bool(
                    str(raw_rec.get("recorded_at") or raw_rec.get("date") or "").strip()
                )
                rec = cls.validate_record(
                    raw_rec,
                    default_recorded_at=now_iso,
                    default_source_ref=source_label,
                )
                key = cls._record_identity_key(rec)
                if key not in idx_by_key:
                    idx_by_key[key] = len(existing)
                    existing.append(rec)
                    added += 1
                    continue
                pos = idx_by_key[key]
                prev = existing[pos]
                merged = dict(rec)
                if not had_explicit_ts and prev.get("recorded_at"):
                    merged["recorded_at"] = prev["recorded_at"]
                if merged != prev:
                    existing[pos] = merged
                    updated += 1

        cls._write_atomic(
            jsonl_path,
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in existing),
        )
        cls._write_atomic(mem_md_path, cls.render_memory_markdown(existing))
        cls._write_atomic(stories_md_path, cls.render_stories_markdown(existing))
        return {
            "added": added,
            "updated": updated,
            "total": len(existing),
            "written_paths": [jsonl_path, mem_md_path, stories_md_path],
        }

    @classmethod
    def apply_mem_channel(
        cls,
        paths: WorkspacePaths,
        mem_blocks: Sequence[Any],
        counts: Dict[str, int],
        written_rels: List[str],
        seen_hashes: Set[str],
        source_label: str,
    ) -> Optional[str]:
        """Validate, deduplicate, and apply parsed [MEM] blocks via LedgerApplier."""
        if not mem_blocks:
            return None
        validator = CodeValidator()
        parsed_batches: List[List[Dict[str, Any]]] = []
        for entry in mem_blocks:
            if isinstance(entry, str):
                recs, err = cls.validate_mem_directive(validator, entry)
                if err is not None or recs is None:
                    return err or "Invalid [MEM] directive."
            elif isinstance(entry, dict):
                try:
                    recs = [cls.validate_record(entry)]
                except ValueError as exc:
                    return str(exc)
            elif isinstance(entry, list):
                try:
                    recs = [cls.validate_record(item) for item in entry]
                except ValueError as exc:
                    return str(exc)
            else:
                return "Invalid [MEM] block payload."

            sig = json.dumps(recs, sort_keys=True, ensure_ascii=False)
            b_hash = hashlib.sha256(f"MEM::{sig}".encode("utf-8")).hexdigest()
            seen_hashes.add(b_hash)
            parsed_batches.append(recs)

        try:
            res = cls.upsert_and_compile(
                paths.projects_root,
                parsed_batches,
                source_label=source_label,
            )
        except (ValueError, OSError) as exc:
            return f"Failed applying [MEM] directive: {exc}"

        counts["MEM"] = counts.get("MEM", 0) + sum(len(b) for b in parsed_batches)
        for out_p in res["written_paths"]:
            rel_p = paths.format_rel(out_p)
            if rel_p not in written_rels:
                written_rels.append(rel_p)
        return None
