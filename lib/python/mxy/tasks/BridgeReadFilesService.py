"""Workspace multi-file and #Symbol slice reader for HodoBridgeHandler."""

"""Workspace multi-file and #Symbol slice reader for HodoBridgeHandler."""

import hashlib
import os
import re
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from .BridgeWorkspaceCatalog import BridgeWorkspaceCatalog
from .CaptureParser import CaptureParser
from .KvPadBuilder import KvPadBuilder
from .PatchFormatRegistry import PatchFormatRegistry
from .ReadCollaboratorTrailer import ReadCollaboratorTrailer
from .ReadShorthandResolver import ReadShorthandResolver
from .ReadSliceExtractor import ReadSliceExtractor
from .WorkspacePaths import WorkspacePaths


class BridgeReadFilesService:
    """Validates and executes /read-files requests across UTF-8 files and slices."""

    MAX_READ_SINGLE_FILE_BYTES = 2 * 1024 * 1024
    MAX_READ_BATCH_BYTES = 4 * 1024 * 1024
    MAX_READ_FILES = 24
    MAX_HYDRATE_SLICE_SPECS = 24
    READ_PACK_THRESHOLD_BYTES = 12 * 1024
    READ_PACK_FILENAME = "read_slices_pack.txt"
    FILE_PAD_ID_RE = re.compile(r"^F([1-9]\d*)$")

    @classmethod
    def normalize_file_pad_id(cls, raw_id: Any) -> str:
        """Validate optional F{n} file_pad_id (n >= 1) and default to 'F1'."""
        if isinstance(raw_id, str):
            cand = raw_id.strip().upper()
            if cls.FILE_PAD_ID_RE.fullmatch(cand):
                return cand
        return "F1"
    LINE_RANGE_SPEC_RE = ReadSliceExtractor.LINE_RANGE_SPEC_RE
    MALFORMED_LINE_RANGE_RE = ReadSliceExtractor.MALFORMED_LINE_RANGE_RE
    BINARY_READ_EXTS = ReadSliceExtractor.BINARY_READ_EXTS

    @classmethod
    def parse_line_range_spec(
        cls, raw_spec: str
    ) -> Tuple[Optional[Tuple[int, int, str]], Optional[str]]:
        """Parse L{start}-L{end} or L{start}-{end} into (start, end, canonical)."""
        return ReadSliceExtractor.parseLineRangeSpec(raw_spec)

    @classmethod
    def split_read_spec(cls, raw_spec: str) -> Tuple[str, Optional[str], Optional[str]]:
        """Split a [READ] entry into (rel_path, canonical_slice_spec, error)."""
        return ReadSliceExtractor.splitReadSpec(raw_spec)

    @classmethod
    def supports_read_slice(
        cls, target_path: Path, sym_part: str, registry: Optional[PatchFormatRegistry] = None
    ) -> bool:
        """Return True when target_path supports sym_part as #Lx-Ly or slice."""
        return ReadSliceExtractor.supportsReadSlice(target_path, sym_part, registry=registry)

    @classmethod
    def _register_spec_token(
        cls,
        paths: WorkspacePaths,
        raw_tok: str,
        normalized_specs: List[str],
        parsed_specs: List[Tuple[str, Path, Optional[str], str]],
    ) -> Optional[str]:
        """Validate one path, shorthand, or path#Slice token and append if unique."""
        expanded_tok, sh_err = ReadShorthandResolver.expand_shorthand(paths, raw_tok)
        if sh_err is not None or expanded_tok is None:
            return sh_err or f"Invalid shorthand: {raw_tok!r}"
        path_part, sym_part, sym_err = cls.split_read_spec(expanded_tok)
        if sym_err is not None:
            return sym_err
        target_p, p_err = paths.resolve_safe_file_target(path_part)
        if p_err is not None or target_p is None:
            return p_err or f"Unsafe path: {raw_tok!r}"
        if sym_part is not None and not cls.supports_read_slice(target_p, sym_part):
            return (
                f"Unsupported extension '{target_p.suffix}' for #Symbol slice in "
                f"/read-files ({raw_tok!r}); use #Lx-Ly for non-binary text line ranges."
            )
        norm_rel = paths.format_rel(target_p)
        spec_str = f"{norm_rel}#{sym_part}" if sym_part is not None else norm_rel
        if spec_str not in normalized_specs:
            normalized_specs.append(spec_str)
            parsed_specs.append((norm_rel, target_p, sym_part, spec_str))
        return None

    @staticmethod
    def _parse_raw_read_tokens(
        paths: WorkspacePaths, raw_text: str
    ) -> Tuple[Optional[List[str]], Optional[Tuple[int, Dict[str, Any]]]]:
        """Extract raw [READ] tokens from tagged capture or bare directive text."""
        parser = CaptureParser(paths)
        body_txt, sh_err = ReadShorthandResolver.expand_raw_text(paths, raw_text.strip())
        if sh_err is not None or body_txt is None:
            return None, (400, {"ok": False, "error": sh_err or "Invalid [READ] shorthand."})
        if "[READ]" in body_txt.upper():
            blocks, p_err = parser.parse_strict(body_txt)
            if p_err is not None:
                return None, (400, {"ok": False, "error": p_err})
            read_list = blocks.get("READ") or []
            if not read_list:
                return None, (400, {"ok": False, "error": "No [READ] paths found in raw_text."})
            return list(read_list), None
        parsed_r, r_err = parser.validate_read_directive(body_txt)
        if r_err is not None or parsed_r is None:
            return None, (400, {"ok": False, "error": r_err or "Invalid [READ] payload."})
        return list(parsed_r), None

    @classmethod
    def collect_read_specs(
        cls, paths: WorkspacePaths, raw_files: Any, raw_text: Optional[str]
    ) -> Tuple[
        Optional[List[str]],
        Optional[List[Tuple[str, Path, Optional[str], str]]],
        Optional[Tuple[int, Dict[str, Any]]],
    ]:
        """Parse and validate /read-files paths (up to 24 files or slices)."""
        normalized_specs: List[str] = []
        parsed_specs: List[Tuple[str, Path, Optional[str], str]] = []
        if raw_files is not None:
            if not isinstance(raw_files, list) or len(raw_files) == 0:
                return None, None, (400, {"ok": False, "error": "'files' must be a non-empty list of workspace-relative paths."})
            for idx, item in enumerate(raw_files, 1):
                if not isinstance(item, str) or not item.strip():
                    return None, None, (400, {"ok": False, "error": f"files[{idx}] must be a non-empty string."})
                reg_err = cls._register_spec_token(paths, item.strip(), normalized_specs, parsed_specs)
                if reg_err is not None:
                    return None, None, (400, {"ok": False, "error": reg_err})
            has_slices = any(sym is not None for _r, _p, sym, _s in parsed_specs)
            spec_cap = cls.MAX_HYDRATE_SLICE_SPECS if has_slices else cls.MAX_READ_FILES
            if len(normalized_specs) > spec_cap:
                return None, None, (
                    400,
                    {"ok": False, "error": f"/read-files supports at most {spec_cap} unique entries per request (got {len(normalized_specs)})."},
                )
            return normalized_specs, parsed_specs, None
        if raw_text is not None and str(raw_text).strip():
            raw_tokens, tok_err = cls._parse_raw_read_tokens(paths, str(raw_text))
            if tok_err is not None or raw_tokens is None:
                return None, None, tok_err
            for tok in raw_tokens:
                reg_err = cls._register_spec_token(paths, tok, normalized_specs, parsed_specs)
                if reg_err is not None:
                    return None, None, (400, {"ok": False, "error": reg_err})
            return normalized_specs, parsed_specs, None
        return None, None, (400, {"ok": False, "error": "Provide a non-empty 'files' list or 'raw_text' [READ] block."})

    @classmethod
    def _read_single_parsed_spec(
        cls, norm_rel: str, target_p: Path, symbol_spec: Optional[str], req_spec: str,
        total_bytes: int, max_single: int, max_batch: int,
        is_text_file_fn: Optional[Callable[[Path], bool]],
        paths: Optional[WorkspacePaths] = None,
    ) -> Tuple[Optional[Dict[str, Any]], str, int, bool, bool, Optional[Tuple[int, Dict[str, Any]]]]:
        """Read one validated file or #Symbol/#Section/#Lx-Ly spec."""
        return ReadSliceExtractor.readSingleParsedSpec(
            norm_rel, target_p, symbol_spec, req_spec, total_bytes,
            max_single, max_batch, is_text_file_fn, paths=paths,
        )

    @staticmethod
    def format_scoped_pack_filename(
        prefix: str,
        payload_key: str,
        turn_number: Optional[Any] = None,
        fallback_turn: Optional[Any] = None,
        scope_hint: Optional[str] = None,
    ) -> str:
        """Build '{prefix}_t{turn}_{scope6}.txt' filename with turn >= 1."""
        resolved_turn = 1
        for cand in (turn_number, fallback_turn):
            if cand is not None and not isinstance(cand, bool):
                try:
                    parsed = int(cand)
                    if parsed >= 1:
                        resolved_turn = parsed
                        break
                except (TypeError, ValueError):
                    continue
        raw_scope = str(scope_hint or "").strip()
        clean_scope = (WorkspacePaths.sanitize_scope_id(raw_scope) if raw_scope else None) or "local"
        scope6 = hashlib.sha256(f"{clean_scope}::{payload_key}".encode("utf-8")).hexdigest()[:6]
        return f"{prefix}_t{resolved_turn}_{scope6}.txt"

    @staticmethod
    def _summarize_pack_entries(
        file_entries: List[Dict[str, Any]]
    ) -> Tuple[List[str], List[str], List[Dict[str, Any]]]:
        """Build pack manifest lines, summary bullets, and manifest_files."""
        manifest_lines: List[str] = []
        summary_bullets: List[str] = []
        manifest_files: List[Dict[str, Any]] = []
        for entry in file_entries:
            spec_label = str(entry.get("requested_spec") or entry.get("rel_path") or "")
            if not entry.get("exists", True):
                summary_bullets.append(f"- {spec_label} (missing file)")
                continue
            if entry.get("symbol") and not entry.get("symbol_found", True):
                summary_bullets.append(f"- {spec_label} (missing symbol/section)")
                continue
            b_cnt = int(entry.get("bytes") or 0)
            l_cnt = int(entry.get("lines") or str(entry.get("content") or "").count("\n"))
            file_sha12 = str(entry.get("file_sha256_12") or entry.get("sha256_12") or "")
            slice_sha12 = str(entry.get("slice_sha256_12") or entry.get("sha256_12") or "")
            is_slice = bool(entry.get("is_slice") or entry.get("symbol"))
            hr_tag = str(entry.get("oo_headroom") or "").strip()
            hr_suffix = f" {hr_tag}" if hr_tag else ""
            loc = f"lines {entry['start_line']}-{entry['end_line']}, " if entry.get("start_line") and entry.get("end_line") else ""
            summary_bullets.append(f"- {spec_label} ({loc}{b_cnt:,} B){hr_suffix}")
            manifest_lines.append(f"  - {spec_label:<56} | {l_cnt:>5} lines | {b_cnt:>8,} B | sha256:{file_sha12}")
            mf_item: Dict[str, Any] = {
                "rel_path": str(entry.get("rel_path") or ""), "requested_spec": spec_label,
                "bytes": b_cnt, "lines": l_cnt, "sha256_12": file_sha12, "is_slice": is_slice,
            }
            if hr_tag:
                mf_item["oo_headroom"] = hr_tag
            if is_slice:
                mf_item["symbol"] = str(entry.get("symbol") or "")
                mf_item["slice_sha256_12"] = slice_sha12
            manifest_files.append(mf_item)
        return manifest_lines, summary_bullets, manifest_files

    @classmethod
    def _build_read_slices_pack(
        cls,
        paths: WorkspacePaths,
        normalized_specs: List[str],
        file_entries: List[Dict[str, Any]],
        missing_files: List[str],
        missing_symbols: List[str],
        full_reply: str,
        total_bytes: int,
        pack_filename: Optional[str] = None,
        banner_kind: str = "READ SLICES",
        files_header: Optional[str] = None,
        summary_heading: Optional[str] = None,
        extra_bullets: Sequence[str] = (),
        tail_markdown: str = "",
        lead_gear: str = "",
        file_pad_id: Optional[Any] = None,
    ) -> Tuple[Dict[str, Any], Dict[str, Any], str, str]:
        """Materialize a scoped read or discovery pack with EOF KV pad."""
        eff_name = str(pack_filename or "").strip() or cls.format_scoped_pack_filename(
            "read", "\n".join(normalized_specs), scope_hint=paths.scope_id
        )
        raw_packs = paths.packs_dir
        pack_dir: Path = raw_packs() if callable(raw_packs) else raw_packs
        pack_dir.mkdir(parents=True, exist_ok=True)
        pack_path = pack_dir / eff_name
        pack_rel = paths.format_rel(pack_path)
        manifest_lines, summary_bullets, manifest_files = cls._summarize_pack_entries(file_entries)
        f_hdr = files_header or f"{len(normalized_specs)} requested ({total_bytes:,} slice bytes)"
        pack_header = (
            f"# METACLAW {banner_kind} PACK\n"
            f"# Files     : {f_hdr}\n"
            "# Manifest  :\n"
            + ("\n".join(manifest_lines) + "\n\n" if manifest_lines else "\n")
        )
        norm_fpad = cls.normalize_file_pad_id(file_pad_id)
        padded_text, file_pad = KvPadBuilder.append_eof_pad_to_text(
            pack_header + full_reply, file_id=int(norm_fpad[1:]), file_name=eff_name
        )
        tmp_pack = pack_dir / f".{eff_name}.{os.getpid()}.tmp"
        tmp_pack.write_text(padded_text, encoding="utf-8")
        tmp_pack.replace(pack_path)
        pack_bytes = len(padded_text.encode("utf-8"))
        pack_spec: Dict[str, Any] = {
            "name": eff_name, "rel_path": pack_rel, "content": padded_text,
            "mime_type": "text/plain", "bytes": pack_bytes, "lines": padded_text.count("\n"),
            "sha256_12": BridgeWorkspaceCatalog.compute_sha12_text(padded_text),
            "packed": True, "manifest_files": manifest_files, "file_pad": file_pad,
        }
        heading = summary_heading or (
            f"### [READ] Workspace File Results ({len(normalized_specs)} requested — "
            f"packed into {eff_name}, {total_bytes:,} bytes)"
        )
        compact_lines = [
            *([lead_gear] if lead_gear else []),
            heading,
            f"- Attached pack: {eff_name} ({pack_bytes:,} bytes with WMC-FILE-PAD {file_pad.get('file_id', norm_fpad)})",
            *summary_bullets,
        ]
        if missing_files:
            compact_lines.append(f"- Missing files: {', '.join(missing_files)}")
        if missing_symbols:
            compact_lines.append(f"- Missing symbols: {', '.join(missing_symbols)}")
        compact_lines.extend(extra_bullets)
        if tail_markdown.strip():
            compact_lines.extend(["", tail_markdown.strip()])
        return pack_spec, file_pad, pack_rel, "\n".join(compact_lines).strip() + "\n"

    @staticmethod
    def _split_gear_and_probe_tail(probe_reply: str, gear_tag: str = "") -> Tuple[str, str, str]:
        """Split probe_reply into (lead_gear, clean_body, tail_directive)."""
        raw_reply = str(probe_reply or "")
        gear_m = re.match(r"^\s*(\[(?:HIGH|MED|LOW|NONE)\])[ \t]*(?:\r?\n)?", raw_reply, re.IGNORECASE)
        cand_gear = str(gear_tag or (gear_m.group(1) if gear_m else "")).strip()
        if cand_gear and not cand_gear.startswith("["):
            cand_gear = f"[{cand_gear}]"
        lead_gear = "" if cand_gear.upper() in ("", "[NONE]") else cand_gear.upper()
        clean_body = (raw_reply[gear_m.end() :] if gear_m else raw_reply).strip()
        in_fence, fence_ch, fence_len, last_close = False, "", 0, -1
        lines = clean_body.splitlines()
        for idx, ln in enumerate(lines):
            m_f = re.match(r"^[ \t]*(`{3,}|~{3,})", ln)
            if not m_f:
                continue
            tok = m_f.group(1)
            if not in_fence:
                in_fence, fence_ch, fence_len = True, tok[0], len(tok)
            elif tok[0] == fence_ch and len(tok) >= fence_len and not ln.strip()[len(tok) :].strip():
                in_fence, last_close = False, idx
        tail = "\n".join(lines[last_close + 1 :]).strip() if last_close >= 0 and not in_fence else ""
        return lead_gear, clean_body, tail

    @classmethod
    def extract_probe_and_read_blocks(
        cls, paths: WorkspacePaths, raw_text: str
    ) -> Tuple[Optional[str], List[str], Optional[str]]:
        """Extract [PROBE] body and sibling [READ] specs from raw_text."""
        probe_body = str(raw_text or "").strip()
        upper = probe_body.upper()
        if "[PROBE]" not in upper and "[READ]" not in upper:
            return probe_body, [], None
        blocks, p_err = CaptureParser(paths).parse_strict(probe_body)
        if p_err is not None:
            return None, [], p_err
        probe_list = blocks.get("PROBE") or []
        if not probe_list:
            return None, [], "No [PROBE] block content found in payload."
        return "\n".join(probe_list), list(blocks.get("READ") or []), None

    @classmethod
    def coalesce_discovery_probe_response(
        cls, paths: WorkspacePaths, probe_res: Dict[str, Any], read_specs: Sequence[str],
        gear_tag: str = "[HIGH]", probe_round: Optional[int] = None,
        turn_number: Optional[Any] = None, scope_hint: Optional[str] = None,
        threshold_bytes: Optional[int] = None, bridge_cls: Any = None,
        file_pad_id: Optional[Any] = None,
    ) -> Optional[Tuple[int, Dict[str, Any]]]:
        """Coalesce sibling [READ] + [PROBE] into one discovery pack."""
        r_code, r_data = cls.execute_read_files_request(
            paths, raw_files=list(read_specs), verbose=False, bridge_cls=bridge_cls, pack_result=False
        )
        if r_code != 200 or not r_data.get("ok"):
            return r_code, r_data
        lead_gear, clean_probe, tail_dir = cls._split_gear_and_probe_tail(
            str(probe_res.get("formatted_reply") or ""), gear_tag
        )
        read_full = str(r_data.get("formatted_reply") or "").strip()
        combined_body = f"{read_full}\n\n{clean_probe}\n".strip() + "\n"
        combined_bytes = len(combined_body.encode("utf-8"))
        eff_thresh = cls.READ_PACK_THRESHOLD_BYTES if threshold_bytes is None else int(threshold_bytes)
        norm_specs = list(r_data.get("requested_files") or [])
        probe_results = list(probe_res.get("results") or [])
        probe_res.update({
            "coalesced_read": True, "requested_files": norm_specs,
            "read_files": list(r_data.get("files") or []),
            "auto_included_tests": list(r_data.get("auto_included_tests") or []),
            "collaborator_trailer": str(r_data.get("collaborator_trailer") or ""),
            "missing_files": list(r_data.get("missing_files") or []),
            "missing_symbols": list(r_data.get("missing_symbols") or []),
        })
        if combined_bytes < eff_thresh:
            inline_txt = (f"{lead_gear}\n" if lead_gear else "") + combined_body
            probe_res.update({
                "packed": False, "pack_rel_path": None, "file_pad": None,
                "file_specs": [], "formatted_reply": inline_txt,
            })
            return None
        payload_key = "\n".join(norm_specs) + "\n---\n" + "\n".join(str(r.get("raw") or "") for r in probe_results)
        eff_name = cls.format_scoped_pack_filename(
            "discovery", payload_key, turn_number=turn_number,
            fallback_turn=probe_round, scope_hint=scope_hint or paths.scope_id,
        )
        p_bullets = [
            f"- Probe #{r.get('index', i)}: ask: {r.get('raw')} (observation recorded)"
            if r.get("kind") == "ASK"
            else f"- Probe #{r.get('index', i)}: cmd: {r.get('raw')} -> exit {r.get('returncode')}"
            for i, r in enumerate(probe_results, 1)
        ]
        trailer_str = str(r_data.get("collaborator_trailer") or "").strip()
        eff_tail = f"{trailer_str}\n\n{tail_dir}".strip() if trailer_str and tail_dir else (trailer_str or tail_dir)
        p_spec, f_pad, p_rel, compact_reply = cls._build_read_slices_pack(
            paths, norm_specs, probe_res["read_files"], probe_res["missing_files"],
            probe_res["missing_symbols"], combined_body, combined_bytes,
            pack_filename=eff_name, banner_kind="DISCOVERY",
            files_header=f"{len(norm_specs)} read spec(s) + {len(probe_results)} probe step(s) ({combined_bytes:,} discovery bytes)",
            summary_heading=f"### [READ] + [PROBE] Discovery Results ({len(norm_specs)} read spec(s), {len(probe_results)} probe step(s) — packed into {eff_name}, {combined_bytes:,} bytes)",
            extra_bullets=p_bullets, tail_markdown=eff_tail, lead_gear=lead_gear, file_pad_id=file_pad_id,
        )
        probe_res.update({
            "packed": True, "pack_rel_path": p_rel, "file_pad": f_pad,
            "file_specs": [p_spec], "formatted_reply": compact_reply,
        })
        return None

    @classmethod
    def execute_read_files_request(
        cls, paths: WorkspacePaths, raw_files: Any = None, raw_text: Optional[str] = None,
        verbose: Optional[bool] = None, bridge_cls: Any = None,
        is_text_file_fn: Optional[Callable[[Path], bool]] = None, turn_number: Optional[Any] = None,
        chat_scope: Optional[str] = None, session_id: Optional[str] = None, pack_result: bool = True,
        file_pad_id: Optional[Any] = None,
    ) -> Tuple[int, Dict[str, Any]]:
        """Validate 1..24 workspace paths or slices and return results."""
        is_verbose = bool(getattr(bridge_cls, "verbose", False)) if verbose is None else bool(verbose)
        normalized_specs, parsed_specs, err_resp = cls.collect_read_specs(paths, raw_files, raw_text)
        if err_resp is not None or normalized_specs is None or parsed_specs is None:
            return err_resp or (400, {"ok": False, "error": "Invalid /read-files payload."})
        max_single = int(getattr(bridge_cls, "MAX_READ_SINGLE_FILE_BYTES", cls.MAX_READ_SINGLE_FILE_BYTES))
        max_batch = int(getattr(bridge_cls, "MAX_READ_BATCH_BYTES", cls.MAX_READ_BATCH_BYTES))
        default_thresh = getattr(cls, "MAX_READ_THRESHOLD_BYTES", cls.READ_PACK_THRESHOLD_BYTES)
        pack_threshold = int(getattr(bridge_cls, "READ_PACK_THRESHOLD_BYTES", default_thresh))
        file_entries: List[Dict[str, Any]] = []
        missing_files: List[str] = []
        missing_symbols: List[str] = []
        reply_sections: List[str] = [f"### [READ] Workspace File Results ({len(normalized_specs)} requested)"]
        total_bytes = 0
        for norm_rel, target_p, symbol_spec, req_spec in parsed_specs:
            entry, sec_txt, add_b, miss_file, miss_sym, step_err = cls._read_single_parsed_spec(
                norm_rel, target_p, symbol_spec, req_spec, total_bytes, max_single, max_batch, is_text_file_fn, paths=paths
            )
            if step_err is not None:
                return step_err
            if miss_file and norm_rel not in missing_files:
                missing_files.append(norm_rel)
            if miss_sym:
                missing_symbols.append(req_spec)
            if entry is not None:
                file_entries.append(entry)
            reply_sections.append(sec_txt)
            total_bytes += add_b
        auto_tests, trailer_txt, total_bytes = ReadCollaboratorTrailer.augment_read_results(
            paths, parsed_specs, file_entries, reply_sections, total_bytes,
            max_single, max_batch, is_text_file_fn, cls._read_single_parsed_spec,
        )
        full_reply = "\n".join(reply_sections).strip() + "\n"
        is_packed = bool(pack_result) and max(total_bytes, len(full_reply.encode("utf-8"))) >= pack_threshold
        file_specs: List[Dict[str, Any]] = []
        file_pad: Optional[Dict[str, Any]] = None
        pack_rel_path: Optional[str] = None
        formatted_reply = full_reply
        if is_packed:
            eff_scope = chat_scope or session_id or paths.scope_id
            pack_name = cls.format_scoped_pack_filename(
                "read", "\n".join(normalized_specs), turn_number=turn_number, scope_hint=eff_scope
            )
            pack_spec, file_pad, pack_rel_path, formatted_reply = cls._build_read_slices_pack(
                paths, normalized_specs, file_entries, missing_files, missing_symbols,
                full_reply, total_bytes, pack_filename=pack_name, tail_markdown=trailer_txt,
                file_pad_id=file_pad_id,
            )
            file_specs.append(pack_spec)
        if is_verbose:
            print(
                f"  > [read-files] requested={len(normalized_specs)} auto_tests={len(auto_tests)} "
                f"missing_files={len(missing_files)} bytes={total_bytes} packed={is_packed}",
                flush=True,
            )
        return 200, {
            "ok": True, "requested_files": normalized_specs, "files": file_entries,
            "auto_included_tests": auto_tests, "collaborator_trailer": trailer_txt,
            "missing_files": missing_files, "missing_symbols": missing_symbols,
            "total_bytes": total_bytes, "packed": is_packed, "pack_rel_path": pack_rel_path,
            "file_pad": file_pad, "file_specs": file_specs, "formatted_reply": formatted_reply,
        }
