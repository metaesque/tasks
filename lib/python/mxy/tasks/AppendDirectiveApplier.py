"""Validator, parser reconciler, and tail-deduplicated writer for Mode B [APPEND:rel/path]."""

import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

_TODO_LIB = Path(__file__).resolve().parents[2]
_COMMON_LIB = Path(__file__).resolve().parents[5] / "core" / "lib" / "python"
for _p in (_TODO_LIB, _COMMON_LIB):
    if _p.is_dir() and str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from mxy.core.workspace.AtomicFileWriter import AtomicFileWriter  # noqa: E402
from mxy.tasks.CodeValidator import CodeValidator  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class AppendDirectiveApplier:
    """Validates and applies lock-safe [APPEND:rel/path] blocks with tail-hash deduplication."""

    ALLOWED_SUFFIXES: Tuple[str, ...] = (".md", ".markdown", ".jsonl", ".txt", ".csv")
    PATCH_REDIRECT_SUFFIXES: Tuple[str, ...] = (
        ".py",
        ".js",
        ".mjs",
        ".cjs",
        ".ts",
        ".tsx",
        ".jsx",
        ".json",
    )
    PART_SPEC_RE = re.compile(
        r"^(.*?)(?:[ ]+|;)(?:PART[ ]*=[ ]*|PART[ ]+)?([0-9]+)/([0-9]+)$",
        re.IGNORECASE,
    )

    @classmethod
    def supports_path(cls, target_path: Path | str) -> bool:
        """Return True when target_path has an allowed [APPEND:...] file extension."""
        return Path(target_path).suffix.lower() in cls.ALLOWED_SUFFIXES

    @classmethod
    def parse_append_tag_arg(cls, raw_arg: str) -> Tuple[str, Optional[str]]:
        """Parse [APPEND:rel/path] header argument and reject PART=k/N chunking."""
        s = str(raw_arg or "").strip()
        m = cls.PART_SPEC_RE.match(s)
        if m is not None:
            path_part = m.group(1).strip()
            return (
                path_part,
                f"PART=k/N is not supported on [APPEND:{raw_arg}]; emit self-contained append entries.",
            )
        return s, None

    @classmethod
    def validate_append_directive(
        cls,
        paths: WorkspacePaths,
        validator: CodeValidator,
        raw_arg: str,
        raw_body: str,
    ) -> Tuple[Optional[Tuple[str, Path, str]], Optional[str]]:
        """Validate [APPEND:rel/path] containment, extension rules, and body syntax."""
        rel_part, part_err = cls.parse_append_tag_arg(raw_arg)
        if part_err is not None:
            return None, part_err
        if not rel_part:
            return None, "Missing target path in [APPEND:...]."

        target_p, p_err = paths.resolve_safe_file_target(rel_part)
        if p_err is not None or target_p is None:
            return None, p_err or f"Unsafe path in [APPEND:{rel_part}]."

        norm_rel = paths.format_rel(target_p)
        ext = target_p.suffix.lower()
        if ext in cls.PATCH_REDIRECT_SUFFIXES:
            return (
                None,
                f"[APPEND:{norm_rel}] is not permitted on {ext} files; use surgical "
                f"[PATCH:{norm_rel}] instead ([APPEND:...] supports only .md, .markdown, "
                ".jsonl, .txt, and .csv).",
            )
        if ext not in cls.ALLOWED_SUFFIXES:
            return (
                None,
                f"Unsupported extension '{ext}' in [APPEND:{norm_rel}]; [APPEND:...] "
                "supports only .md, .markdown, .jsonl, .txt, and .csv (use [PATCH:...] or [FILE:...]).",
            )

        cleaned = validator.clean_zero_width(str(raw_body or "")).replace("\r\n", "\n").replace("\r", "\n")
        if ext in (".md", ".markdown"):
            cleaned = validator.unwrap_inline_code_stream_links(cleaned)
            stripped_body = cleaned.strip("\n")
            if not stripped_body.strip():
                return None, f"Empty [APPEND:{norm_rel}] payload."
            return (norm_rel, target_p, stripped_body + "\n"), None

        if ext == ".jsonl":
            non_empty = [ln.strip() for ln in cleaned.split("\n") if ln.strip()]
            if not non_empty:
                return None, f"Empty [APPEND:{norm_rel}] payload."
            for idx, ln in enumerate(non_empty, 1):
                try:
                    json.loads(ln)
                except json.JSONDecodeError as exc:
                    return (
                        None,
                        f"Invalid JSON at line {idx} in [APPEND:{norm_rel}]: {exc.msg}. "
                        "Each .jsonl line must be a single valid JSON value.",
                    )
            return (norm_rel, target_p, "\n".join(non_empty) + "\n"), None

        stripped_txt = cleaned.strip("\n")
        if not stripped_txt.strip():
            return None, f"Empty [APPEND:{norm_rel}] payload."
        return (norm_rel, target_p, stripped_txt + "\n"), None

    @classmethod
    def normalize_for_dedup(cls, suffix: str, text: str) -> str:
        """Normalize text by suffix for deterministic tail-hash deduplication."""
        norm = str(text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
        if not norm:
            return ""
        ext = suffix.lower()
        if ext == ".jsonl":
            rows: List[str] = []
            for ln in norm.split("\n"):
                s = ln.strip()
                if not s:
                    continue
                try:
                    rows.append(json.dumps(json.loads(s), sort_keys=True, separators=(",", ":")))
                except ValueError:
                    rows.append(s)
            return "\n".join(rows)
        if ext in (".md", ".markdown"):
            return "\n".join(ln.rstrip() for ln in norm.split("\n")).strip()
        return "\n".join(ln.rstrip() for ln in norm.split("\n") if ln.strip() or ext == ".txt").strip()

    @classmethod
    def compute_append_hash(cls, norm_rel: str, suffix: str, body: str) -> str:
        """Compute SHA-256 digest for (norm_rel, normalized_body) deduplication."""
        dedup_body = cls.normalize_for_dedup(suffix, body)
        payload = f"APPEND::{norm_rel}::{dedup_body}".encode("utf-8")
        return hashlib.sha256(payload).hexdigest()

    @classmethod
    def is_already_in_tail(cls, suffix: str, existing_text: str, body: str) -> bool:
        """Return True when the normalized tail of existing_text already matches body."""
        if not existing_text or not existing_text.strip():
            return False
        want = cls.normalize_for_dedup(suffix, body)
        if not want:
            return True
        ext = suffix.lower()
        if ext == ".jsonl":
            want_lines = want.split("\n")
            existing_non_empty = [ln for ln in existing_text.splitlines() if ln.strip()]
            if len(existing_non_empty) < len(want_lines):
                return False
            tail_slice = "\n".join(existing_non_empty[-len(want_lines) :])
            return cls.normalize_for_dedup(ext, tail_slice) == want

        window_len = max(len(existing_text), 0)
        tail_chars = existing_text[max(0, window_len - max(len(body) * 3, 4096)) :]
        norm_tail = cls.normalize_for_dedup(ext, tail_chars)
        return norm_tail.endswith(want)

    @classmethod
    def apply_append_entries(
        cls,
        paths: WorkspacePaths,
        append_entries: Sequence[Tuple[str, Path, str]],
        seen_hashes: Set[str],
        source_label: str = "ingest",
        stager: Any = None,
    ) -> Tuple[int, List[str], Optional[str]]:
        """Atomically append validated entries with normalized tail-hash deduplication."""
        if not append_entries:
            return 0, [], None

        working_by_rel: Dict[str, Tuple[Path, str]] = {}
        dirty_rels: List[str] = []
        applied_count = 0

        for raw_rel, target_p, chunk_body in append_entries:
            norm_rel = paths.format_rel(target_p) if target_p else raw_rel
            ext = target_p.suffix.lower()
            if norm_rel not in working_by_rel:
                existing = (
                    target_p.read_text(encoding="utf-8-sig", errors="replace")
                    if target_p.is_file()
                    else ""
                )
                working_by_rel[norm_rel] = (target_p, existing)

            _, cur_text = working_by_rel[norm_rel]
            b_hash = cls.compute_append_hash(norm_rel, ext, chunk_body)
            if cls.is_already_in_tail(ext, cur_text, chunk_body):
                seen_hashes.add(b_hash)
                continue

            clean_chunk = chunk_body.strip("\n") + "\n"
            if not cur_text.strip():
                next_text = clean_chunk
            elif ext in (".md", ".markdown"):
                next_text = cur_text.rstrip("\n") + "\n\n" + clean_chunk
            else:
                sep = "" if cur_text.endswith("\n") else "\n"
                next_text = cur_text + sep + clean_chunk

            working_by_rel[norm_rel] = (target_p, next_text)
            seen_hashes.add(b_hash)
            applied_count += 1
            if norm_rel not in dirty_rels:
                dirty_rels.append(norm_rel)

        if not dirty_rels:
            return 0, [], None

        to_write = [(rel, working_by_rel[rel][0], working_by_rel[rel][1]) for rel in dirty_rels]
        if stager is not None and hasattr(stager, "write_files"):
            _, written_rels = stager.write_files(to_write, f"{source_label} [APPEND]")
            return applied_count, list(written_rels), None

        written_out: List[str] = []
        for rel, target_p, final_text in to_write:
            target_p.parent.mkdir(parents=True, exist_ok=True)
            AtomicFileWriter.write_text_atomic(target_p, final_text)
            written_out.append(rel)
        return applied_count, written_out, None

    @staticmethod
    def _is_matching_block_closer(
        parser: Any,
        raw_line: str,
        cur_tag: str,
        open_path: Optional[str],
        expect_named: bool,
        open_indent: int,
        line_indent: int,
    ) -> bool:
        kind_f, tag_f, arg_f = parser.match_tag_line(raw_line)
        if kind_f != "CLOSE" or tag_f != cur_tag:
            return False
        if expect_named:
            return bool(
                arg_f is not None
                and open_path is not None
                and arg_f.strip().upper() == open_path.strip().upper()
            )
        arg_ok = arg_f is None or bool(
            open_path and arg_f.strip().upper() == open_path.strip().upper()
        )
        return arg_ok and line_indent <= open_indent

    @classmethod
    def _scan_top_level_appends(
        cls, raw_lines: List[str], parser: Any
    ) -> Tuple[List[str], List[Dict[str, Any]], List[Dict[str, Any]]]:
        masked = list(raw_lines)
        spans: List[Dict[str, Any]] = []
        struct_errs: List[Dict[str, Any]] = []
        cur_tag: Optional[str] = None
        open_line, open_indent, inner_ticks = 0, 0, 0
        open_path: Optional[str] = None
        open_hdr_err: Optional[str] = None
        expect_named, aborted = False, False
        buf: List[str] = []

        for idx, raw_line in enumerate(raw_lines):
            line_no, line_indent = idx + 1, len(raw_line) - len(raw_line.lstrip(" "))
            if cur_tag in ("FILE", "PATCH", "APPEND"):
                if cls._is_matching_block_closer(
                    parser, raw_line, cur_tag, open_path, expect_named, open_indent, line_indent
                ):
                    if cur_tag == "APPEND":
                        masked[open_line - 1 : idx + 1] = [""] * (idx - open_line + 2)
                        spans.append({
                            "rel_arg": open_path or "", "header_err": open_hdr_err,
                            "body": "\n".join(buf), "open_line": open_line,
                        })
                    cur_tag, open_path, open_hdr_err, expect_named, buf = None, None, None, False, []
                elif cur_tag == "APPEND":
                    buf.append(raw_line)
                continue

            stripped = parser.validator.clean_zero_width(raw_line).strip()
            n_ticks = parser.validator.count_leading_backticks(stripped)
            if n_ticks >= 3:
                if inner_ticks == 0:
                    inner_ticks = n_ticks
                elif n_ticks >= inner_ticks and stripped == ("\x60" * n_ticks):
                    inner_ticks = 0
                continue
            if inner_ticks > 0 or (cur_tag is None and parser._match_inline_read_line(stripped) is not None):
                continue

            kind, tag, arg = parser.match_tag_line(stripped)
            if kind == "OPEN" and tag is not None:
                if cur_tag is not None:
                    aborted = True
                    break
                if tag in ("APPEND", "FILE", "PATCH") and not arg:
                    if tag == "APPEND":
                        struct_errs.append({
                            "channel": "APPEND", "rel_path": None, "line": line_no, "open_line": line_no,
                            "message": f"Missing target path in [APPEND:...] at line {line_no}.",
                        })
                        masked[idx :] = [""] * (len(masked) - idx)
                    aborted = True
                    break
                cur_tag, open_line, open_indent = tag, line_no, line_indent
                if tag == "APPEND":
                    open_path, open_hdr_err = cls.parse_append_tag_arg(arg or "")
                    expect_named = parser._has_named_closer(raw_lines, idx + 1, open_path, tag_name="APPEND")
                    buf = []
                elif tag in ("FILE", "PATCH"):
                    open_path = parser.parse_file_tag_arg(arg or "")[0] if tag == "FILE" else parser.parse_patch_tag_arg(arg or "")[0]
                    expect_named = parser._has_named_closer(raw_lines, idx + 1, open_path, tag_name=tag)
            elif kind == "CLOSE" and tag is not None:
                if cur_tag != tag:
                    aborted = True
                    break
                cur_tag = None

        if cur_tag == "APPEND" and not aborted:
            masked[open_line - 1 :] = [""] * (len(masked) - (open_line - 1))
            lbl = f"APPEND:{open_path}" if open_path else "APPEND"
            struct_errs.append({
                "channel": "APPEND", "rel_path": None, "line": max(1, len(buf)),
                "open_line": open_line, "message": f"Unclosed [{lbl}] block opened at line {open_line}.",
            })
        return masked, spans, struct_errs

    @classmethod
    def _reconcile_coexistence_and_mixing(
        cls,
        parser: Any,
        blocks: Dict[str, Any],
        res: Dict[str, Any],
        raw_append_blocks: List[Dict[str, Any]],
        errors: List[Dict[str, Any]],
    ) -> None:
        file_rels: Set[str] = {parser.paths.format_rel(tp) for _, tp, _ in blocks.get("FILE") or ()}
        file_rels.update(parser.paths.format_rel(tp) for _, tp, _, _, _ in blocks.get("FILE_PART") or ())
        file_rels.update(str(qf["rel_path"]) for qf in res.get("quarantine_files") or () if qf.get("rel_path"))
        patch_rels: Set[str] = {str(pb["rel_path"]) for pb in res.get("raw_patch_blocks") or () if pb.get("rel_path")}

        seen_f_coll: Set[str] = set()
        seen_p_coll: Set[str] = set()
        for ab in raw_append_blocks:
            a_rel = str(ab.get("rel_path") or "")
            if a_rel and a_rel in file_rels and a_rel not in seen_f_coll:
                seen_f_coll.add(a_rel)
                errors.append({
                    "channel": "APPEND", "rel_path": f"append_blocks/append_{int(ab['index']):02d}.txt",
                    "target_rel_path": a_rel, "line": 1, "open_line": int(ab.get("open_line") or 1),
                    "message": f"Cannot emit both [FILE:{a_rel}] and [APPEND:{a_rel}] for the same file in one capture block.",
                })
            if a_rel and a_rel in patch_rels and a_rel not in seen_p_coll:
                seen_p_coll.add(a_rel)
                errors.append({
                    "channel": "APPEND", "rel_path": f"append_blocks/append_{int(ab['index']):02d}.txt",
                    "target_rel_path": a_rel, "line": 1, "open_line": int(ab.get("open_line") or 1),
                    "message": f"Cannot emit both [PATCH:{a_rel}] and [APPEND:{a_rel}] for the same file in one capture block.",
                })

        has_append = bool(blocks.get("APPEND") or raw_append_blocks)
        if not has_append:
            return
        err_channels = {str(e.get("channel") or "") for e in errors}
        if blocks.get("PROBE") and "PROBE" not in err_channels:
            errors.append({
                "channel": "PROBE", "rel_path": None, "line": 1, "open_line": 1,
                "message": "Cannot mix [PROBE] diagnostic blocks with [FILE:...], [PATCH:...], [APPEND:...], [JSON], [ATTACH], [SPRINT], or [SPRINT_UPDATE] in the same capture block (Zero Blind Patching rule).",
            })
        if (blocks.get("READ") or res.get("raw_read_blocks")) and "READ" not in err_channels:
            errors.append({
                "channel": "READ", "rel_path": None, "line": 1, "open_line": 1,
                "message": "Cannot mix [READ] discovery blocks with [FILE:...], [PATCH:...], [APPEND:...], [JSON], [ATTACH], [SPRINT], or [SPRINT_UPDATE] in the same capture block (Zero Blind Patching rule).",
            })
        if (
            blocks.get("SPRINT") or blocks.get("SPRINT_SEED")
            or res.get("raw_sprint_blocks") or res.get("raw_sprint_seed_blocks")
        ) and "SPRINT" not in err_channels:
            errors.append({
                "channel": "SPRINT", "rel_path": None, "line": 1, "open_line": 1,
                "message": "Cannot mix Turn-0 [SPRINT] manifest with [FILE:...], [PATCH:...], [APPEND:...], [JSON], [READ], [PROBE], [EXEC], [ATTACH], or [SPRINT_UPDATE] in the same capture block (Turn-0 Zero-Code Planning rule).",
            })

    @classmethod
    def reconcile_parse_result(
        cls,
        raw_text: str,
        orig_pwq: Callable[[str], Dict[str, Any]],
        parser: Any,
    ) -> Dict[str, Any]:
        """Extract top-level [APPEND:rel/path] blocks fence-safely and merge with orig_pwq."""
        if "append" not in str(raw_text or "").lower():
            res_fast = orig_pwq(raw_text)
            res_fast["blocks"].setdefault("APPEND", [])
            res_fast.setdefault("raw_append_blocks", [])
            return res_fast

        no_bom = raw_text[1:] if raw_text.startswith(CodeValidator.BOM) else raw_text
        raw_lines = parser.validator.strip_outer_fence(
            no_bom.replace("\r\n", "\n").replace("\r", "\n").splitlines()
        )
        masked_lines, spans, struct_errs = cls._scan_top_level_appends(raw_lines, parser)
        if not spans and not struct_errs:
            res_none = orig_pwq(raw_text)
            res_none["blocks"].setdefault("APPEND", [])
            res_none.setdefault("raw_append_blocks", [])
            return res_none

        ticks5 = "\x60" * 5
        res = orig_pwq(f"{ticks5}text\n" + "\n".join(masked_lines) + f"\n{ticks5}")
        blocks = res["blocks"]
        blocks["APPEND"] = []
        raw_append_blocks: List[Dict[str, Any]] = []
        append_errs: List[Dict[str, Any]] = list(struct_errs)

        for idx, sp in enumerate(spans, 1):
            open_ln = int(sp["open_line"])
            if sp["header_err"] is not None:
                append_errs.append({
                    "channel": "APPEND", "rel_path": None, "line": 1, "open_line": open_ln,
                    "message": f"{sp['header_err']} (line {open_ln})",
                })
                continue
            parsed_app, v_err = cls.validate_append_directive(
                parser.paths, parser.validator, sp["rel_arg"], sp["body"]
            )
            t_p, _ = parser.paths.resolve_safe_file_target(sp["rel_arg"])
            norm_rel = parser.paths.format_rel(t_p) if t_p is not None else None
            err_ln = parser.extract_error_line(v_err) if v_err else 1
            raw_append_blocks.append({
                "index": idx, "rel_path": norm_rel, "target_path": t_p,
                "content": parsed_app[2] if parsed_app else (sp["body"].rstrip("\n") + "\n" if sp["body"] else ""),
                "error": v_err, "line": err_ln, "open_line": open_ln,
            })
            if v_err is not None or parsed_app is None:
                append_errs.append({
                    "channel": "APPEND", "rel_path": f"append_blocks/append_{idx:02d}.txt",
                    "target_rel_path": norm_rel, "line": err_ln, "open_line": open_ln,
                    "message": f"{v_err} (opened at line {open_ln})",
                })
            else:
                blocks["APPEND"].append(parsed_app)

        kept_errors = [e for e in res["errors"] if e.get("channel") != "NONE"]
        merged_errors = sorted(
            kept_errors + append_errs,
            key=lambda e: int(e.get("open_line") or e.get("line") or 1),
        )
        cls._reconcile_coexistence_and_mixing(parser, blocks, res, raw_append_blocks, merged_errors)
        res["errors"] = merged_errors
        res["ok"] = len(merged_errors) == 0
        res["error_summary"] = parser.format_errors_summary(merged_errors)
        res["raw_append_blocks"] = raw_append_blocks
        return res
