"""Validator, raw-capture syncer, manifest writer, & ERRORS.txt renderer for quarantine shards."""

import datetime
import json
import os
import time
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from mxy.tasks.CaptureParser import CaptureParser
from mxy.tasks.PatchFormatRegistry import PatchFormatRegistry
from mxy.tasks.WorkspacePaths import WorkspacePaths
from .QuarantineBatchLedger import QuarantineBatchLedger


class QuarantineShardInspector:
    """Inspects, syncs, and validates unpacked Mode B quarantine shards on disk."""

    BLOCK_SUBDIR_NAMES = (
        "patch_blocks", "json_blocks", "mem_blocks", "attach_blocks", "sprint_blocks",
        "sprint_update_blocks"
    )

    @classmethod
    def resolve_jump_path(cls, paths: WorkspacePaths, err: Dict[str, Any]) -> str:
        """Return PROJECTS_ROOT-relative jump path into tasks/data/.quarantine/ for ERRORS.txt."""
        q_rel_base = paths.format_rel(paths.quarantine_dir)
        rel_p = err.get("rel_path")
        chan = str(err.get("channel") or "")
        if rel_p:
            if chan == "FILE":
                return f"{q_rel_base}/files/{rel_p}"
            prefixes = tuple(f"{name}/" for name in cls.BLOCK_SUBDIR_NAMES)
            if str(rel_p).startswith(prefixes):
                return f"{q_rel_base}/{rel_p}"
        return f"{q_rel_base}/raw_capture.txt"

    @classmethod
    def render_errors_report(
        cls, paths: WorkspacePaths, source_label: str, errors: Sequence[Dict[str, Any]],
        staged_files: Sequence[Tuple[str, bool]]
    ) -> str:
        """Render Emacs compilation-mode friendly ERRORS.txt report."""
        stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        q_rel = paths.format_rel(paths.quarantine_dir)
        lines: List[str] = [
            "# METACLAW QUARANTINE VALIDATION REPORT", f"# Source    : {source_label}",
            f"# Generated : {stamp}", f"# Directory : {q_rel}/", "# Workflow  :",
            f"#   1. Edit broken file(s) listed below under {q_rel}/files/ (or raw_capture.txt).",
            "#   2. Dry-run validate all files : hodo --quarantine-check",
            "#   3. Promote to live workspace  : hodo -Q   (or 'hodo -Q --test')", ""
        ]
        if errors:
            lines.append(f"=== {len(errors)} VALIDATION ERROR(S) ===")
            for err in errors:
                jump_path = err.get("jump_path") or cls.resolve_jump_path(paths, err)
                line_no = max(1, int(err.get("line") or 1))
                msg = str(err.get("message") or "Validation failed").replace("\n", " ")
                lines.append(f"{jump_path}:{line_no}: {msg}")
        else:
            lines.append("=== 0 VALIDATION ERRORS (READY TO PROMOTE VIA 'hodo -Q') ===")

        if staged_files:
            lines.extend(["", f"=== STAGED FILES ({len(staged_files)}) ==="])
            for rel_f, has_err in staged_files:
                status_tag = "BROKEN" if has_err else "OK    "
                lines.append(f"  [{status_tag}] {q_rel}/files/{rel_f} -> {rel_f}")

        return "\n".join(lines).rstrip() + "\n"

    @classmethod
    def write_manifest_file(
        cls, mgr: Any, q_dir: Path, source_label: str, staged_summary: Sequence[Tuple[str, bool]],
        block_counts: Mapping[str, int], errors: Sequence[Dict[str, Any]],
        patch_origins: Optional[Sequence[str]] = None,
        prior_manifest: Optional[Dict[str, Any]] = None, rotated_prev_rel: Optional[str] = None,
        min_mtime: Optional[float] = None, batch_meta: Optional[Mapping[str, Any]] = None
    ) -> None:
        """Write manifest.json atomically and update LATEST quarantine shard pointer."""
        prior = prior_manifest if isinstance(prior_manifest, dict) else {}
        now_iso = datetime.datetime.now().isoformat(timespec="seconds")
        created_at = str(prior.get("created_at") or now_iso)
        domain_proj = str(prior.get("domain_project") or mgr.paths.domain_project)
        eff_rotated = rotated_prev_rel if rotated_prev_rel is not None else prior.get("rotated_prev")
        raw_orig = patch_origins if patch_origins is not None else prior.get("patch_origins")
        eff_origins = (
            sorted({str(p).strip() for p in raw_orig if str(p).strip()})
            if isinstance(raw_orig, (list, tuple, set))
            else []
        )
        eff_prior = {**prior, **(dict(batch_meta) if isinstance(batch_meta, Mapping) else {})}
        meta = QuarantineBatchLedger.buildManifestMeta(
            staged_summary=staged_summary, scope_id=mgr.scope_id, prior_manifest=eff_prior
        )
        manifest = {
            "schema_version": 1,
            "created_at": created_at,
            "updated_at": now_iso,
            "source_label": source_label,
            "scope_id": mgr.scope_id,
            "domain_project": domain_proj,
            "file_count": len(staged_summary),
            "broken_file_count": sum(1 for _, bad in staged_summary if bad),
            "files": [rel_f for rel_f, _ in staged_summary],
            "patch_origins": eff_origins,
            "patch_block_count": int(block_counts.get("patch", 0)),
            "json_block_count": int(block_counts.get("json", 0)),
            "attach_block_count": int(block_counts.get("attach", 0)),
            "sprint_block_count": int(block_counts.get("sprint", 0)),
            "sprint_update_block_count": int(block_counts.get("sprint_update", 0)),
            "rotated_prev": eff_rotated,
            "errors": list(errors),
            **meta,
        }
        manifest_p = q_dir / mgr.MANIFEST_FILENAME
        tmp_p = q_dir / f".{mgr.MANIFEST_FILENAME}.tmp"
        tmp_p.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        tmp_p.replace(manifest_p)
        if min_mtime is not None:
            target_ts = max(time.time(), float(min_mtime) + 0.002)
            try:
                os.utime(manifest_p, (target_ts, target_ts))
            except OSError:
                pass
        mgr._record_latest_scope_for_qdir(q_dir)
        base_paths = getattr(mgr, "_base_paths", None) or mgr.paths
        QuarantineBatchLedger.recordBatchHistory(base_paths, manifest)

    @classmethod
    def should_reparse_raw_capture(cls, mgr: Any, q_dir: Path, manifest_p: Path) -> bool:
        """Return True if raw_capture.txt was edited after manifest.json or unpacked files."""
        raw_cap_p = mgr.paths.quarantine_raw_capture_path
        if not raw_cap_p.is_file():
            return False
        try:
            raw_mtime = raw_cap_p.stat().st_mtime
        except OSError:
            return False

        if manifest_p.is_file():
            try:
                return raw_mtime > manifest_p.stat().st_mtime + 1e-6
            except OSError:
                return True

        artifact_mtimes: List[float] = []
        q_files_dir = mgr.paths.quarantine_files_dir
        if q_files_dir.is_dir():
            for q_file in q_files_dir.rglob("*"):
                if not q_file.is_file() or mgr.is_editor_temp_file(q_file.name):
                    continue
                if any(
                    mgr.is_editor_temp_file(seg)
                    for seg in q_file.relative_to(q_files_dir).parts[: -1]
                ):
                    continue
                try:
                    artifact_mtimes.append(q_file.stat().st_mtime)
                except OSError:
                    continue

        for sub_name in cls.BLOCK_SUBDIR_NAMES:
            sub_dir = q_dir / sub_name
            if sub_dir.is_dir():
                for jf in sub_dir.iterdir():
                    if (
                        jf.is_file()
                        and jf.suffix in (".json", ".jsonl")
                        and not mgr.is_editor_temp_file(jf.name)
                    ):
                        try:
                            artifact_mtimes.append(jf.stat().st_mtime)
                        except OSError:
                            continue

        chan_p = mgr.paths.quarantine_channels_path
        if chan_p.is_file():
            try:
                artifact_mtimes.append(chan_p.stat().st_mtime)
            except OSError:
                pass

        return (not artifact_mtimes) or (raw_mtime > max(artifact_mtimes) + 1e-6)

    @staticmethod
    def _sync_channels_file(paths: WorkspacePaths, blocks: Dict[str, Any]) -> None:
        """Write or remove channels.json during in-place raw_capture.txt re-sync."""
        part_serialized = [
            {"rel_path": paths.format_rel(tp), "part_idx": p_idx, "part_total": p_tot, "content": chunk}
            for _raw_r, tp, p_idx, p_tot, chunk in (blocks.get("FILE_PART") or [])
        ]
        append_serialized = [
            {"rel_path": paths.format_rel(tp), "content": body}
            for _raw_r, tp, body in (blocks.get("APPEND") or [])
        ]
        channels_payload = {
            "TODO": list(blocks.get("TODO") or []),
            "REM": list(blocks.get("REM") or []),
            "ADD": list(blocks.get("ADD") or []),
            "APPEND": append_serialized,
            "FILE_PART": part_serialized,
        }
        chan_path = paths.quarantine_channels_path
        if any(channels_payload.values()):
            chan_path.write_text(
                json.dumps(channels_payload, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
        elif chan_path.is_file():
            chan_path.unlink(missing_ok=True)

    @classmethod
    def sync_unpacked_from_raw_capture(
        cls, mgr: Any, parser: CaptureParser
    ) -> Tuple[List[Dict[str, Any]], float, List[str]]:
        """Re-parse raw_capture.txt in place without rotating .quarantine to .quarantine.prev."""
        raw_cap_p = mgr.paths.quarantine_raw_capture_path
        raw_mtime = raw_cap_p.stat().st_mtime
        raw_text = raw_cap_p.read_text(encoding="utf-8", errors="replace")
        parse_result = parser.parse_with_quarantine(raw_text)

        q_files_dir = mgr.paths.quarantine_files_dir
        q_files_dir.mkdir(parents=True, exist_ok=True)
        q_files_resolved = q_files_dir.resolve()

        by_rel = mgr._collect_quarantine_files(raw_text, parse_result, parser)
        patch_files, patch_records, _patch_errs, patch_origins = mgr._evaluate_patch_quarantine_items(
            parse_result.get("raw_patch_blocks") or [], set(by_rel.keys())
        )
        for p_rel, p_item in patch_files.items():
            by_rel[p_rel] = p_item

        expected_abs_files: Set[Path] = set()
        for rel_p, f_item in by_rel.items():
            dest_p = (q_files_dir / rel_p).resolve()
            dest_p.relative_to(q_files_resolved)
            dest_p.parent.mkdir(parents=True, exist_ok=True)
            content = str(f_item.get("content") or "")
            if content and not content.endswith("\n"):
                content += "\n"
            dest_p.write_text(content, encoding="utf-8")
            expected_abs_files.add(dest_p)

        for existing_f in sorted(q_files_dir.rglob("*")):
            if not existing_f.is_file() or mgr.is_editor_temp_file(existing_f.name):
                continue
            if any(
                mgr.is_editor_temp_file(seg)
                for seg in existing_f.relative_to(q_files_dir).parts[: -1]
            ):
                continue
            if existing_f.resolve() not in expected_abs_files:
                existing_f.unlink(missing_ok=True)
        mgr._prune_empty_dirs_under(q_files_dir)

        mgr._replace_block_subdir_files(mgr.PATCH_BLOCKS_DIRNAME, "patch", patch_records)
        mgr._replace_block_subdir_files(
            mgr.JSON_BLOCKS_DIRNAME, "json", parse_result.get("raw_json_blocks") or []
        )
        mgr._replace_block_subdir_files(
            "mem_blocks", "mem", parse_result.get("raw_mem_blocks") or [], ext="jsonl"
        )
        mgr._replace_block_subdir_files(
            mgr.ATTACH_BLOCKS_DIRNAME, "attach", parse_result.get("raw_attach_blocks") or []
        )
        mgr._replace_block_subdir_files(
            mgr.SPRINT_BLOCKS_DIRNAME, "sprint", parse_result.get("raw_sprint_blocks") or []
        )
        mgr._replace_block_subdir_files(
            mgr.SPRINT_UPDATE_BLOCKS_DIRNAME,
            "sprint_update",
            parse_result.get("raw_sprint_update_blocks") or [],
        )
        cls._sync_channels_file(mgr.paths, parse_result.get("blocks") or {})

        structural_errors: List[Dict[str, Any]] = []
        for err in parse_result.get("errors") or []:
            if err.get("rel_path"):
                continue
            if str(err.get("channel") or "") == "SPRINT" and "Cannot mix Turn-0" in str(
                err.get("message") or ""
            ):
                continue
            enriched = dict(err)
            enriched["jump_path"] = cls.resolve_jump_path(mgr.paths, enriched)
            structural_errors.append(enriched)

        return structural_errors, raw_mtime, patch_origins

    @staticmethod
    def _scan_quarantine_files_tree(
        mgr: Any,
        errors: List[Dict[str, Any]],
        staged_summary: List[Tuple[str, bool]],
        validated_files_by_rel: Dict[str, Tuple[str, Path, str]],
        q_file_texts: Dict[str, str],
    ) -> None:
        """Validate workspace-mirrored files under .quarantine/files/."""
        q_files_dir = mgr.paths.quarantine_files_dir
        if not q_files_dir.is_dir():
            return
        for q_file in sorted(q_files_dir.rglob("*")):
            if not q_file.is_file() or mgr.is_editor_temp_file(q_file.name):
                continue
            if any(
                mgr.is_editor_temp_file(seg)
                for seg in q_file.relative_to(q_files_dir).parts[: -1]
            ):
                continue

            raw_rel = str(q_file.relative_to(q_files_dir)).replace("\\", "/")
            jump_p = mgr.paths.format_rel(q_file)
            target_p, p_err = mgr.paths.resolve_safe_file_target(raw_rel)
            if p_err is not None or target_p is None:
                errors.append(
                    {
                        "channel": "FILE",
                        "rel_path": raw_rel,
                        "line": 1,
                        "jump_path": jump_p,
                        "message": p_err or f"Unsafe file target: {raw_rel}",
                    }
                )
                staged_summary.append((raw_rel, True))
                continue

            norm_rel = mgr.paths.format_rel(target_p)
            raw_content = q_file.read_text(encoding="utf-8-sig", errors="replace")
            q_file_texts[norm_rel] = raw_content
            valid_body, v_err = mgr.validator.validate_file_content(norm_rel, target_p, raw_content)
            if v_err is not None:
                errors.append(
                    {
                        "channel": "FILE",
                        "rel_path": norm_rel,
                        "line": CaptureParser.extract_error_line(v_err),
                        "jump_path": jump_p,
                        "message": v_err,
                    }
                )
                staged_summary.append((norm_rel, True))
            else:
                validated_files_by_rel[norm_rel] = (norm_rel, target_p, valid_body)
                staged_summary.append((norm_rel, False))

    @staticmethod
    def _validate_single_patch_block_file(
        mgr: Any,
        parser: CaptureParser,
        pb_file: Path,
        raw_pb: str,
        q_file_texts: Dict[str, str],
        eff_origins_set: Set[str],
        errors: List[Dict[str, Any]],
        validated_files_by_rel: Dict[str, Tuple[str, Path, str]],
    ) -> bool:
        """Validate and resolve one patch_blocks/*.json file; return True when resolved."""
        pb_rel_label = f"{mgr.PATCH_BLOCKS_DIRNAME}/{pb_file.name}"
        jump_pb = mgr.paths.format_rel(pb_file)
        try:
            pb_obj = json.loads(raw_pb)
        except json.JSONDecodeError as exc:
            errors.append({
                "channel": "PATCH", "rel_path": pb_rel_label, "line": max(1, exc.lineno),
                "jump_path": jump_pb, "message": f"Malformed JSON in {pb_rel_label}: {exc.msg}",
            })
            return False
        if not isinstance(pb_obj, dict):
            errors.append({
                "channel": "PATCH", "rel_path": pb_rel_label, "line": 1,
                "jump_path": jump_pb, "message": f"{pb_rel_label} root must be a JSON object.",
            })
            return False

        raw_target_rel = str(pb_obj.get("rel_path") or "").strip()
        patch_content = str(pb_obj.get("content") or "")
        target_p, t_err = mgr.paths.resolve_safe_file_target(raw_target_rel)
        if t_err is not None or target_p is None:
            errors.append({
                "channel": "PATCH", "rel_path": pb_rel_label, "line": 1,
                "jump_path": jump_pb, "message": t_err or f"Unsafe patch target: {raw_target_rel!r}",
            })
            return False

        norm_p_rel = mgr.paths.format_rel(target_p)
        valid_patch, vp_err = parser.validate_patch_payload(norm_p_rel, target_p, patch_content)
        if vp_err is not None or valid_patch is None:
            errors.append({
                "channel": "PATCH", "rel_path": pb_rel_label, "target_rel_path": norm_p_rel,
                "line": CaptureParser.extract_error_line(vp_err or ""), "jump_path": jump_pb,
                "message": vp_err or f"Invalid patch payload in {pb_rel_label}.",
            })
            return False

        base_ov = (
            {norm_p_rel: q_file_texts[norm_p_rel]}
            if norm_p_rel in q_file_texts and norm_p_rel not in eff_origins_set
            else None
        )
        res_files, res_errs = mgr.applier.resolve_patches(
            [(norm_p_rel, target_p, valid_patch)], base_overrides=base_ov
        )
        if res_errs or not res_files:
            e0 = res_errs[0] if res_errs else {}
            e_msg = str(e0.get("message") or f"Failed to resolve [PATCH:{norm_p_rel}].")
            errors.append({
                "channel": "PATCH", "rel_path": pb_rel_label, "target_rel_path": norm_p_rel,
                "line": int(e0.get("line") or CaptureParser.extract_error_line(e_msg)),
                "jump_path": jump_pb, "message": e_msg,
            })
            return False

        validated_files_by_rel[norm_p_rel] = res_files[0]
        return True

    @classmethod
    def _validate_patch_blocks_dir(
        cls,
        mgr: Any,
        parser: CaptureParser,
        q_dir: Path,
        q_file_texts: Dict[str, str],
        eff_origins_set: Set[str],
        errors: List[Dict[str, Any]],
        validated_files_by_rel: Dict[str, Tuple[str, Path, str]],
    ) -> Tuple[int, int]:
        """Validate all patch_blocks/*.json entries via PatchFormatRegistry and return counts."""
        pb_dir = q_dir / mgr.PATCH_BLOCKS_DIRNAME
        if not pb_dir.is_dir():
            return 0, 0
        applier = getattr(mgr, "applier", None)
        reg = getattr(applier, "patch_registry", None) or PatchFormatRegistry(
            validator=mgr.validator
        )
        if applier is not None and getattr(applier, "patch_registry", None) is None:
            applier.patch_registry = reg
        parser.patch_registry = reg
        parser.validate_patch_payload = reg.validate_patch  # type: ignore[method-assign]
        patch_block_count = 0
        resolved_count = 0
        for pb_file in sorted(pb_dir.glob("*.json")):
            if not pb_file.is_file() or mgr.is_editor_temp_file(pb_file.name):
                continue
            raw_pb = pb_file.read_text(encoding="utf-8-sig", errors="replace").strip()
            if not raw_pb:
                continue
            patch_block_count += 1
            if cls._validate_single_patch_block_file(
                mgr, parser, pb_file, raw_pb, q_file_texts,
                eff_origins_set, errors, validated_files_by_rel,
            ):
                resolved_count += 1
        return patch_block_count, resolved_count

    @staticmethod
    def _validate_json_and_directive_subdirs(
        mgr: Any,
        parser: CaptureParser,
        q_dir: Path,
        errors: List[Dict[str, Any]],
        validated_blocks: Dict[str, Any],
    ) -> Dict[str, int]:
        """Validate json_blocks, rfq_blocks, mem_blocks, and directive subdirs."""
        counts = {"json": 0, "attach": 0, "sprint": 0, "sprint_update": 0}
        for jb_sub, chan_lbl in ((mgr.JSON_BLOCKS_DIRNAME, "JSON"), ("rfq_blocks", "RFQ")):
            jb_dir = q_dir / jb_sub
            if not jb_dir.is_dir():
                continue
            for jb_file in sorted(jb_dir.glob("*.json")):
                if not jb_file.is_file() or mgr.is_editor_temp_file(jb_file.name):
                    continue
                raw_j = jb_file.read_text(encoding="utf-8-sig", errors="replace").strip()
                if not raw_j:
                    continue
                counts["json"] += 1
                parsed_j, j_err = mgr.validator.validate_json_block(raw_j)
                if j_err is not None:
                    errors.append({
                        "channel": chan_lbl, "rel_path": f"{jb_sub}/{jb_file.name}",
                        "line": CaptureParser.extract_error_line(j_err),
                        "jump_path": mgr.paths.format_rel(jb_file), "message": j_err,
                    })
                else:
                    serialized_j = json.dumps(parsed_j, indent=2, ensure_ascii=False)
                    validated_blocks["JSON"].append(serialized_j)
                    validated_blocks["RFQ"].append(serialized_j)

        mem_dir = q_dir / "mem_blocks"
        if mem_dir.is_dir():
            from mxy.tasks.MemDirectiveApplier import MemDirectiveApplier

            for m_file in sorted(mem_dir.iterdir()):
                if not m_file.is_file() or m_file.suffix not in (".jsonl", ".json") or mgr.is_editor_temp_file(m_file.name):
                    continue
                raw_m = m_file.read_text(encoding="utf-8-sig", errors="replace").strip()
                if not raw_m:
                    continue
                recs, m_err = MemDirectiveApplier.validate_mem_directive(mgr.validator, raw_m)
                if m_err is not None or recs is None:
                    errors.append({
                        "channel": "MEM", "rel_path": f"mem_blocks/{m_file.name}",
                        "line": CaptureParser.extract_error_line(m_err or ""),
                        "jump_path": mgr.paths.format_rel(m_file),
                        "message": m_err or "Invalid [MEM] directive.",
                    })
                else:
                    validated_blocks["MEM"].append(recs)

        directive_specs = (
            (mgr.ATTACH_BLOCKS_DIRNAME, "ATTACH", "attach", parser.validate_attach_directive, "Invalid [ATTACH] directive."),
            (mgr.SPRINT_BLOCKS_DIRNAME, "SPRINT", "sprint", parser.validate_sprint_manifest, "Invalid [SPRINT] manifest."),
            (mgr.SPRINT_UPDATE_BLOCKS_DIRNAME, "SPRINT_UPDATE", "sprint_update", parser.validate_sprint_update, "Invalid [SPRINT_UPDATE] directive."),
        )
        for sub_name, chan_name, cnt_key, val_fn, default_msg in directive_specs:
            sub_dir = q_dir / sub_name
            if not sub_dir.is_dir():
                continue
            for blk_file in sorted(sub_dir.glob("*.json")):
                if not blk_file.is_file() or mgr.is_editor_temp_file(blk_file.name):
                    continue
                raw_txt = blk_file.read_text(encoding="utf-8-sig", errors="replace").strip()
                if not raw_txt:
                    continue
                counts[cnt_key] += 1
                parsed_val, val_err = val_fn(raw_txt)
                if val_err is not None or parsed_val is None:
                    errors.append({
                        "channel": chan_name, "rel_path": f"{sub_name}/{blk_file.name}",
                        "line": CaptureParser.extract_error_line(val_err or ""),
                        "jump_path": mgr.paths.format_rel(blk_file), "message": val_err or default_msg,
                    })
                else:
                    validated_blocks[chan_name].append(parsed_val)
        return counts

    @staticmethod
    def _validate_channels_json(
        mgr: Any, errors: List[Dict[str, Any]], validated_blocks: Dict[str, Any]
    ) -> None:
        """Validate channels.json (TODO, REM, ADD, APPEND, and FILE_PART) when present."""
        chan_path = mgr.paths.quarantine_channels_path
        if not chan_path.is_file():
            return
        raw_chan = chan_path.read_text(encoding="utf-8-sig", errors="replace").strip()
        if not raw_chan:
            return
        try:
            c_obj = json.loads(raw_chan)
            if not isinstance(c_obj, dict):
                raise ValueError("channels.json root must be a JSON object.")
            for tag_name in ("TODO", "REM", "ADD"):
                val = c_obj.get(tag_name) or []
                if not isinstance(val, list):
                    raise ValueError(f"channels.json '{tag_name}' must be a list.")
                validated_blocks[tag_name] = [str(x).strip() for x in val if str(x).strip()]
            for a_item in c_obj.get("APPEND") or []:
                if not isinstance(a_item, dict):
                    raise ValueError("channels.json APPEND items must be objects.")
                rel_a = str(a_item.get("rel_path") or "").strip()
                tp_a, a_err = mgr.paths.resolve_safe_file_target(rel_a)
                if a_err is not None or tp_a is None:
                    raise ValueError(a_err or f"Unsafe APPEND path: {rel_a}")
                validated_blocks["APPEND"].append(
                    (mgr.paths.format_rel(tp_a), tp_a, str(a_item.get("content") or ""))
                )
            for p_item in c_obj.get("FILE_PART") or []:
                if not isinstance(p_item, dict):
                    raise ValueError("channels.json FILE_PART items must be objects.")
                rel_p = str(p_item.get("rel_path") or "").strip()
                tp, p_err = mgr.paths.resolve_safe_file_target(rel_p)
                if p_err is not None or tp is None:
                    raise ValueError(p_err or f"Unsafe FILE_PART path: {rel_p}")
                chunk = mgr.validator.normalize_chunk(tp, str(p_item.get("content") or ""))
                validated_blocks["FILE_PART"].append(
                    (mgr.paths.format_rel(tp), tp, int(p_item["part_idx"]), int(p_item["part_total"]), chunk)
                )
        except Exception as exc:
            errors.append({
                "channel": "CHANNELS", "rel_path": "channels.json",
                "line": CaptureParser.extract_error_line(str(exc)),
                "jump_path": mgr.paths.format_rel(chan_path),
                "message": f"Invalid channels.json: {exc}",
            })

    @staticmethod
    def _check_quarantine_invariants(
        paths: WorkspacePaths,
        q_dir: Path,
        staged_summary: Sequence[Tuple[str, bool]],
        patch_block_count: int,
        validated_blocks: Dict[str, Any],
        errors: List[Dict[str, Any]],
    ) -> None:
        """Enforce Turn-0 [SPRINT] mutual exclusion and non-empty quarantine payload rules."""
        if validated_blocks["SPRINT"] and (
            staged_summary or patch_block_count > 0 or validated_blocks["FILE"]
            or validated_blocks["FILE_PART"] or validated_blocks["JSON"]
            or validated_blocks["RFQ"] or validated_blocks["ATTACH"]
            or validated_blocks["SPRINT_UPDATE"]
        ):
            errors.append({
                "channel": "SPRINT", "rel_path": None, "line": 1,
                "jump_path": f"{paths.format_rel(q_dir)}/raw_capture.txt",
                "message": (
                    "Cannot mix Turn-0 [SPRINT] manifest with [FILE:...], [PATCH:...], "
                    "[RFQ], [JSON], [ATTACH], or [SPRINT_UPDATE] in quarantine."
                ),
            })

        has_any = bool(
            staged_summary or patch_block_count > 0
            or any(v for k, v in validated_blocks.items() if k != "RESOLVED_PATCH_COUNT")
        )
        if not has_any and not errors:
            errors.append({
                "channel": "QUARANTINE", "rel_path": None, "line": 1,
                "jump_path": paths.format_rel(q_dir),
                "message": (
                    f"Quarantine directory {paths.format_rel(q_dir)} contains zero "
                    "extractable files or ledger blocks (see raw_capture.txt)."
                ),
            })

    @classmethod
    def _load_manifest_and_sync_state(
        cls, mgr: Any, q_dir: Path, parser: CaptureParser
    ) -> Tuple[str, Dict[str, Any], List[Dict[str, Any]], Optional[float], Set[str]]:
        """Load prior manifest metadata and sync raw_capture.txt in place when newer."""
        source_label = "quarantine"
        prior_manifest: Dict[str, Any] = {}
        manifest_p = q_dir / mgr.MANIFEST_FILENAME
        if manifest_p.is_file():
            try:
                m_data = json.loads(manifest_p.read_text(encoding="utf-8"))
                if isinstance(m_data, dict):
                    prior_manifest = m_data
                    if m_data.get("source_label"):
                        source_label = str(m_data["source_label"])
            except Exception:
                prior_manifest = {}

        errors: List[Dict[str, Any]] = []
        synced_raw_mtime: Optional[float] = None
        if cls.should_reparse_raw_capture(mgr, q_dir, manifest_p):
            raw_errs, synced_raw_mtime, synced_origins = cls.sync_unpacked_from_raw_capture(
                mgr, parser
            )
            errors.extend(raw_errs)
            eff_origins_set: Set[str] = set(synced_origins)
        else:
            raw_orig = prior_manifest.get("patch_origins")
            eff_origins_set = (
                {str(x).strip() for x in raw_orig if str(x).strip()}
                if isinstance(raw_orig, list)
                else set()
            )
        return source_label, prior_manifest, errors, synced_raw_mtime, eff_origins_set

    @classmethod
    def inspect_and_validate(cls, mgr: Any) -> Dict[str, Any]:
        """Re-validate every file, patch block, and channel in active quarantine shard."""
        q_dir = mgr.paths.quarantine_dir
        if not q_dir.is_dir():
            return {
                "exists": False,
                "ok": False,
                "errors": [{
                    "channel": "QUARANTINE", "line": 1,
                    "jump_path": mgr.paths.format_rel(q_dir),
                    "message": f"No active quarantine directory found at {mgr.paths.format_rel(q_dir)}.",
                }],
                "blocks": {},
                "file_count": 0,
                "source_label": "quarantine",
            }

        parser = CaptureParser(mgr.paths, mgr.validator)
        source_label, prior_manifest, errors, synced_raw_mtime, eff_origins_set = (
            cls._load_manifest_and_sync_state(mgr, q_dir, parser)
        )
        validated_blocks: Dict[str, Any] = {
            "TODO": [], "REM": [], "ADD": [], "MEM": [], "APPEND": [], "RFQ": [], "JSON": [],
            "FILE": [], "FILE_PART": [], "PATCH": [], "PROBE": [],
            "ATTACH": [], "SPRINT": [], "SPRINT_UPDATE": [],
        }
        staged_summary: List[Tuple[str, bool]] = []
        validated_files_by_rel: Dict[str, Tuple[str, Path, str]] = {}
        q_file_texts: Dict[str, str] = {}

        cls._scan_quarantine_files_tree(
            mgr, errors, staged_summary, validated_files_by_rel, q_file_texts
        )
        eff_origins_set = {r for r in eff_origins_set if r in q_file_texts}
        patch_block_count, resolved_patch_cnt = cls._validate_patch_blocks_dir(
            mgr, parser, q_dir, q_file_texts, eff_origins_set, errors, validated_files_by_rel
        )
        validated_blocks["FILE"] = [
            validated_files_by_rel[r] for r in sorted(validated_files_by_rel.keys())
        ]
        total_promoted = sum(1 for r in eff_origins_set if r in validated_files_by_rel) + resolved_patch_cnt
        if total_promoted > 0:
            validated_blocks["RESOLVED_PATCH_COUNT"] = total_promoted

        dir_counts = cls._validate_json_and_directive_subdirs(
            mgr, parser, q_dir, errors, validated_blocks
        )
        cls._validate_channels_json(mgr, errors, validated_blocks)
        cls._check_quarantine_invariants(
            mgr.paths, q_dir, staged_summary, patch_block_count, validated_blocks, errors
        )

        updated_report = cls.render_errors_report(mgr.paths, source_label, errors, staged_summary)
        mgr.paths.quarantine_errors_path.write_text(updated_report, encoding="utf-8")

        manifest_p = q_dir / mgr.MANIFEST_FILENAME
        raw_cap_p = mgr.paths.quarantine_raw_capture_path
        eff_min_mtime = synced_raw_mtime
        if eff_min_mtime is None and not manifest_p.is_file() and raw_cap_p.is_file():
            try:
                eff_min_mtime = raw_cap_p.stat().st_mtime
            except OSError:
                eff_min_mtime = None

        meta = QuarantineBatchLedger.buildManifestMeta(
            staged_summary=staged_summary, scope_id=mgr.scope_id, prior_manifest=prior_manifest
        )
        cls.write_manifest_file(
            mgr=mgr, q_dir=q_dir, source_label=source_label, staged_summary=staged_summary,
            block_counts={"patch": patch_block_count, **dir_counts}, errors=errors,
            patch_origins=sorted(eff_origins_set), prior_manifest=prior_manifest,
            min_mtime=eff_min_mtime, batch_meta=meta,
        )
        all_tracked = {r for r, _ in staged_summary} | set(validated_files_by_rel.keys())
        return {
            "exists": True, "ok": len(errors) == 0, "errors": errors,
            "error_summary": CaptureParser.format_errors_summary(errors),
            "errors_path": mgr.paths.format_rel(mgr.paths.quarantine_errors_path),
            "blocks": validated_blocks, "file_count": len(all_tracked),
            "patch_block_count": patch_block_count, "patch_origins": sorted(eff_origins_set),
            "source_label": source_label, "quarantine_id": meta["quarantine_id"],
            "status": meta["status"], "turn_index": meta["turn_index"],
            "capture_hash": meta["capture_hash"], "staged_files": meta["staged_files"],
            "broken_files": meta["broken_files"],
        }
