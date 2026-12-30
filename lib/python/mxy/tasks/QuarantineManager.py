"""Unpacks failed Mode B captures into tasks/data/.quarantine/ for repair, overlay, & promotion."""

import datetime
import json
import os
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from mxy.tasks.CaptureParser import CaptureParser
from mxy.tasks.CodeValidator import CodeValidator
from mxy.tasks.LedgerApplier import LedgerApplier
from mxy.tasks.WorkspacePaths import WorkspacePaths
from .QuarantineBatchLedger import QuarantineBatchLedger


class QuarantineManager:
    """Materializes failed captures as workspace-mirrored files and promotes repaired trees."""

    MANIFEST_FILENAME = "manifest.json"
    PATCH_BLOCKS_DIRNAME = "patch_blocks"
    JSON_BLOCKS_DIRNAME = "json_blocks"
    ATTACH_BLOCKS_DIRNAME = "attach_blocks"
    SPRINT_BLOCKS_DIRNAME = "sprint_blocks"
    SPRINT_UPDATE_BLOCKS_DIRNAME = "sprint_update_blocks"

    def __init__(
        self,
        paths: WorkspacePaths,
        validator: Optional[CodeValidator] = None,
        applier: Optional[LedgerApplier] = None,
        scope_id: Optional[str] = None,
    ) -> None:
        """Bind workspace paths, validator, ledger applier, and optional shard scope_id."""
        self.scope_id = WorkspacePaths.sanitize_scope_id(scope_id) if scope_id else paths.scope_id
        self._base_paths = paths.with_scope(None)
        self._force_unsharded_root = False
        self.validator = validator or CodeValidator()
        eff_init_paths = self._base_paths.with_scope(self.scope_id) if self.scope_id else self._base_paths
        self.applier = applier or LedgerApplier(eff_init_paths, validator=self.validator)

    @property
    def paths(self) -> WorkspacePaths:
        """Resolve active WorkspacePaths shard using explicit scope_id or LATEST fallback."""
        if self.scope_id:
            return self._base_paths.with_scope(self.scope_id)
        if self._force_unsharded_root:
            return self._base_paths
        latest_scope = self._base_paths.resolve_latest_quarantine_scope()
        if latest_scope:
            return self._base_paths.with_scope(latest_scope)
        return self._base_paths

    @staticmethod
    def is_editor_temp_file(filename: str) -> bool:
        """Return True if filename is an Emacs/Vim/macOS backup, swap, or lock artifact."""
        if not filename:
            return True
        low = filename.lower()
        if filename == ".DS_Store":
            return True
        if filename.endswith("~") or filename.startswith(".#"):
            return True
        if filename.startswith("#") and filename.endswith("#"):
            return True
        if low.endswith((".swp", ".swo", ".bak", ".tmp", ".orig")):
            return True
        return False

    def _clear_quarantine_tree(self, target_dir: Path) -> None:
        """Safely remove target_dir (root or session shard) inside todo_engine_data_dir."""
        resolved = target_dir.resolve()
        engine_root = self._base_paths.todo_engine_data_dir.resolve()
        resolved.relative_to(engine_root)
        valid_names = (
            WorkspacePaths.QUARANTINE_DIRNAME,
            WorkspacePaths.QUARANTINE_PREV_DIRNAME,
        )
        is_root_q = resolved.name in valid_names and resolved.parent == engine_root
        is_shard_q = resolved.parent.name in valid_names and resolved.parent.parent == engine_root
        if not (is_root_q or is_shard_q):
            raise ValueError(f"Refusing to clear non-quarantine directory: {resolved}")
        if not resolved.exists():
            return
        descendants = sorted(resolved.rglob("*"), key=lambda p: len(p.parts), reverse=True)
        for item in descendants:
            if item.is_symlink() or item.is_file():
                item.unlink(missing_ok=True)
            elif item.is_dir():
                item.rmdir()
        resolved.rmdir()

    @staticmethod
    def _prune_empty_dirs_under(root_dir: Path) -> None:
        """Remove empty subdirectories inside root_dir without removing root_dir itself."""
        if not root_dir.is_dir():
            return
        resolved_root = root_dir.resolve()
        subdirs = sorted(
            (p for p in resolved_root.rglob("*") if p.is_dir() and not p.is_symlink()),
            key=lambda p: len(p.parts),
            reverse=True,
        )
        for sub in subdirs:
            try:
                sub.rmdir()
            except OSError:
                continue

    def _salvage_closed_files_from_truncated_fence(
        self, raw_text: str, parser: CaptureParser
    ) -> List[Dict[str, Any]]:
        """Salvage intact closed [FILE:...] blocks when outer 5-backtick fence was cut off."""
        salvaged: List[Dict[str, Any]] = []
        open_norm_rel: Optional[str] = None
        open_raw_rel: Optional[str] = None
        open_target_p: Optional[Path] = None
        body_lines: List[str] = []
        inner_fence_ticks = 0
        prose_fence_ticks = 0

        for raw_line in raw_text.replace("\r\n", "\n").replace("\r", "\n").splitlines():
            stripped = raw_line.strip()
            leading_ticks = self.validator.count_leading_backticks(stripped)

            if open_norm_rel is None:
                if leading_ticks >= 5:
                    continue
                if leading_ticks >= 3:
                    if prose_fence_ticks == 0:
                        prose_fence_ticks = leading_ticks
                    elif (
                        leading_ticks >= prose_fence_ticks
                        and stripped == "`" * leading_ticks
                    ):
                        prose_fence_ticks = 0
                    continue
                if prose_fence_ticks > 0:
                    continue

                kind, tag_name, raw_arg = parser.match_tag_line(stripped)
                if kind == "OPEN" and tag_name == "FILE" and raw_arg:
                    rel_str, part_idx, _part_tot, arg_err = parser.parse_file_tag_arg(raw_arg)
                    if arg_err is None and part_idx is None and rel_str:
                        target_p, p_err = self.paths.resolve_safe_file_target(rel_str)
                        if p_err is None and target_p is not None:
                            open_norm_rel = self.paths.format_rel(target_p)
                            open_raw_rel = rel_str
                            open_target_p = target_p
                            body_lines = []
                            inner_fence_ticks = 0
                continue

            if leading_ticks >= 3:
                if inner_fence_ticks == 0:
                    inner_fence_ticks = leading_ticks
                    body_lines.append(raw_line)
                    continue
                if (
                    leading_ticks >= inner_fence_ticks
                    and stripped == "`" * leading_ticks
                ):
                    inner_fence_ticks = 0
                    body_lines.append(raw_line)
                    continue

            if inner_fence_ticks == 0:
                kind, tag_name, close_arg = parser.match_tag_line(stripped)
                if kind == "CLOSE" and tag_name == "FILE":
                    matches_open = True
                    if close_arg:
                        close_rel, _, _, c_err = parser.parse_file_tag_arg(close_arg)
                        if c_err is None and close_rel:
                            c_target, cp_err = self.paths.resolve_safe_file_target(close_rel)
                            if cp_err is None and c_target is not None:
                                matches_open = (
                                    self.paths.format_rel(c_target).lower()
                                    == open_norm_rel.lower()
                                )
                            else:
                                matches_open = (
                                    close_rel.strip().lower()
                                    == (open_raw_rel or "").strip().lower()
                                )
                    if matches_open and open_target_p is not None:
                        raw_body = "\n".join(body_lines)
                        valid_body, v_err = self.validator.validate_file_content(
                            open_norm_rel, open_target_p, raw_body
                        )
                        salvaged.append(
                            {
                                "rel_path": open_norm_rel,
                                "content": valid_body if v_err is None else raw_body,
                                "error": v_err,
                            }
                        )
                        open_norm_rel = None
                        open_raw_rel = None
                        open_target_p = None
                        body_lines = []
                        continue

            body_lines.append(raw_line)

        return salvaged

    def _collect_quarantine_files(
        self,
        raw_text: str,
        parse_result: Dict[str, Any],
        parser: CaptureParser,
    ) -> Dict[str, Dict[str, Any]]:
        """Collect deduplicated quarantine_files map, salvaging closed files on truncated fences."""
        by_rel: Dict[str, Dict[str, Any]] = {}
        for f_item in parse_result.get("quarantine_files") or []:
            rel_p = str(f_item["rel_path"])
            by_rel[rel_p] = dict(f_item)

        if not by_rel and "[FILE:" in raw_text.upper():
            for s_item in self._salvage_closed_files_from_truncated_fence(raw_text, parser):
                by_rel[str(s_item["rel_path"])] = dict(s_item)

        return by_rel

    def _evaluate_patch_quarantine_items(
        self,
        raw_patch_blocks: Sequence[Dict[str, Any]],
        existing_file_rels: Set[str],
    ) -> Tuple[Dict[str, Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]], List[str]]:
        """Evaluate raw_patch_blocks into unpacked file candidates vs patch_blocks JSON records."""
        unpacked_files: Dict[str, Dict[str, Any]] = {}
        patch_records: List[Dict[str, Any]] = []
        extra_patch_errors: List[Dict[str, Any]] = []
        patch_origins: List[str] = []

        if not raw_patch_blocks:
            return unpacked_files, patch_records, extra_patch_errors, patch_origins

        grouped_valid: Dict[str, List[Dict[str, Any]]] = {}
        ordered_rels: List[str] = []

        for p_item in raw_patch_blocks:
            norm_rel = str(p_item.get("rel_path") or "").strip()
            p_err = p_item.get("error")
            if p_err is not None or norm_rel in existing_file_rels:
                rec_idx = len(patch_records) + 1
                err_msg = (
                    str(p_err)
                    if p_err is not None
                    else (
                        f"Cannot emit both [FILE:{norm_rel}] and [PATCH:{norm_rel}] "
                        "for the same file in one capture block."
                    )
                )
                err_line = int(p_item.get("line") or CaptureParser.extract_error_line(err_msg))
                rec_rel = f"{self.PATCH_BLOCKS_DIRNAME}/patch_{rec_idx:02d}.json"
                payload_str = (
                    json.dumps(
                        {
                            "rel_path": norm_rel,
                            "content": str(p_item.get("content") or ""),
                            "error": err_msg,
                            "line": err_line,
                        },
                        indent=2,
                        ensure_ascii=False,
                    )
                    + "\n"
                )
                patch_records.append(
                    {
                        "index": rec_idx,
                        "rel_path": norm_rel,
                        "record_rel_path": rec_rel,
                        "content": payload_str,
                        "error": err_msg,
                        "line": err_line,
                    }
                )
                extra_patch_errors.append(
                    {
                        "channel": "PATCH",
                        "rel_path": rec_rel,
                        "target_rel_path": norm_rel,
                        "line": err_line,
                        "message": err_msg,
                    }
                )
                continue

            if norm_rel not in grouped_valid:
                grouped_valid[norm_rel] = []
                ordered_rels.append(norm_rel)
            grouped_valid[norm_rel].append(p_item)

        for norm_rel in ordered_rels:
            group = grouped_valid[norm_rel]
            target_p = group[0].get("target_path")
            if not isinstance(target_p, Path):
                target_p, t_err = self.paths.resolve_safe_file_target(norm_rel)
                if t_err is not None or target_p is None:
                    continue

            entries = [
                (norm_rel, target_p, str(g.get("content") or "")) for g in group
            ]
            resolved_list, res_errs = self.applier.resolve_patches(entries)
            if not res_errs and resolved_list:
                _r, _tp, valid_body = resolved_list[0]
                unpacked_files[norm_rel] = {
                    "rel_path": norm_rel,
                    "target_path": target_p,
                    "content": valid_body,
                    "error": None,
                    "line": 1,
                }
                if norm_rel not in patch_origins:
                    patch_origins.append(norm_rel)
                continue

            first_err = res_errs[0] if res_errs else {}
            cand_body = first_err.get("candidate_content")
            err_msg = str(first_err.get("message") or f"Failed to resolve [PATCH:{norm_rel}].")
            err_line = int(
                first_err.get("line") or CaptureParser.extract_error_line(err_msg)
            )
            if cand_body:
                unpacked_files[norm_rel] = {
                    "rel_path": norm_rel,
                    "target_path": target_p,
                    "content": str(cand_body),
                    "error": err_msg,
                    "line": err_line,
                }
                if norm_rel not in patch_origins:
                    patch_origins.append(norm_rel)
                extra_patch_errors.append(
                    {
                        "channel": "FILE",
                        "rel_path": norm_rel,
                        "line": err_line,
                        "message": err_msg,
                    }
                )
            else:
                rec_idx = len(patch_records) + 1
                rec_rel = f"{self.PATCH_BLOCKS_DIRNAME}/patch_{rec_idx:02d}.json"
                combined_patch = "\n".join(
                    str(g.get("content") or "").rstrip("\n") for g in group
                ).strip("\n")
                if combined_patch:
                    combined_patch += "\n"
                payload_str = (
                    json.dumps(
                        {
                            "rel_path": norm_rel,
                            "content": combined_patch,
                            "error": err_msg,
                            "line": err_line,
                        },
                        indent=2,
                        ensure_ascii=False,
                    )
                    + "\n"
                )
                patch_records.append(
                    {
                        "index": rec_idx,
                        "rel_path": norm_rel,
                        "record_rel_path": rec_rel,
                        "content": payload_str,
                        "error": err_msg,
                        "line": err_line,
                    }
                )
                extra_patch_errors.append(
                    {
                        "channel": "PATCH",
                        "rel_path": rec_rel,
                        "target_rel_path": norm_rel,
                        "line": err_line,
                        "message": err_msg,
                    }
                )

        return unpacked_files, patch_records, extra_patch_errors, patch_origins

    def _replace_block_subdir_files(
        self,
        subdir_name: str,
        file_stem: str,
        raw_blocks: Sequence[Dict[str, Any]],
        ext: str = "json",
    ) -> None:
        """Replace numbered block files inside a quarantine block subdirectory."""
        sub_dir = (self.paths.quarantine_dir / subdir_name).resolve()
        sub_dir.relative_to(self.paths.quarantine_dir.resolve())
        if sub_dir.is_dir():
            for existing in sub_dir.iterdir():
                if (existing.is_file() or existing.is_symlink()) and existing.suffix in (".json", ".jsonl"):
                    existing.unlink(missing_ok=True)
        if not raw_blocks:
            if sub_dir.is_dir():
                try:
                    sub_dir.rmdir()
                except OSError:
                    pass
            return
        sub_dir.mkdir(parents=True, exist_ok=True)
        for item in raw_blocks:
            idx = int(item["index"])
            (sub_dir / f"{file_stem}_{idx:02d}.{ext}").write_text(
                str(item["content"]), encoding="utf-8"
            )

    def _load_patch_block_records_map(self) -> Dict[str, Dict[str, Any]]:
        """Load active patch_blocks/*.json records keyed by normalized rel_path."""
        pb_dir = self.paths.quarantine_dir / self.PATCH_BLOCKS_DIRNAME
        records: Dict[str, Dict[str, Any]] = {}
        if not pb_dir.is_dir():
            return records
        for pb_file in sorted(pb_dir.glob("*.json")):
            if not pb_file.is_file() or self.is_editor_temp_file(pb_file.name):
                continue
            try:
                loaded = json.loads(
                    pb_file.read_text(encoding="utf-8-sig", errors="replace")
                )
            except Exception:
                continue
            if not isinstance(loaded, dict):
                continue
            rel_p = str(loaded.get("rel_path") or "").strip()
            if rel_p:
                records[rel_p] = {
                    "rel_path": rel_p,
                    "content": str(loaded.get("content") or ""),
                    "error": loaded.get("error"),
                    "line": int(loaded.get("line") or 1),
                }
        return records

    def _write_patch_block_records_map(self, records: Dict[str, Dict[str, Any]]) -> None:
        """Serialize ordered patch_blocks/patch_XX.json files from a rel_path -> record map."""
        serialized: List[Dict[str, Any]] = []
        for idx, rel_p in enumerate(sorted(records.keys()), 1):
            rec = records[rel_p]
            body_json = (
                json.dumps(
                    {
                        "rel_path": rel_p,
                        "content": str(rec.get("content") or ""),
                        "error": rec.get("error"),
                        "line": int(rec.get("line") or 1),
                    },
                    indent=2,
                    ensure_ascii=False,
                )
                + "\n"
            )
            serialized.append({"index": idx, "content": body_json})
        self._replace_block_subdir_files(self.PATCH_BLOCKS_DIRNAME, "patch", serialized)

    def _move_unsharded_root_to_prev(self, q_root: Path, prev_root: Path) -> Optional[Path]:
        """Rotate only unsharded items in .quarantine/ so sibling <scope_id> shards stay intact."""
        unsharded_names = (
            "files",
            "channels.json",
            "ERRORS.txt",
            "raw_capture.txt",
            self.MANIFEST_FILENAME,
            self.PATCH_BLOCKS_DIRNAME,
            self.JSON_BLOCKS_DIRNAME,
            "mem_blocks",
            self.ATTACH_BLOCKS_DIRNAME,
            self.SPRINT_BLOCKS_DIRNAME,
            self.SPRINT_UPDATE_BLOCKS_DIRNAME,
        )
        present = [q_root / name for name in unsharded_names if (q_root / name).exists()]
        if not present:
            return None
        prev_root.mkdir(parents=True, exist_ok=True)
        for name in unsharded_names:
            old_item = prev_root / name
            if old_item.is_dir() and not old_item.is_symlink():
                for desc in sorted(old_item.rglob("*"), key=lambda p: len(p.parts), reverse=True):
                    if desc.is_symlink() or desc.is_file():
                        desc.unlink(missing_ok=True)
                    elif desc.is_dir():
                        desc.rmdir()
                old_item.rmdir()
            elif old_item.exists() or old_item.is_symlink():
                old_item.unlink(missing_ok=True)
        for src_item in present:
            src_item.rename(prev_root / src_item.name)
        return prev_root

    def _rotate_quarantine_target(self, active_paths: WorkspacePaths) -> Optional[Path]:
        """Move active shard or unsharded root quarantine into .quarantine.prev/."""
        q_dir = active_paths.quarantine_dir
        prev_dir = active_paths.quarantine_prev_dir
        if not q_dir.exists():
            return None
        if active_paths.scope_id:
            prev_dir.parent.mkdir(parents=True, exist_ok=True)
            if prev_dir.exists():
                self._clear_quarantine_tree(prev_dir)
            q_dir.rename(prev_dir)
            return prev_dir
        return self._move_unsharded_root_to_prev(q_dir, prev_dir)

    def _rotate_active_to_prev(self) -> Optional[Path]:
        """Rotate target quarantine before save_quarantine without clobbering peer shards."""
        if self.scope_id is None:
            self._force_unsharded_root = True
        target_paths = (
            self._base_paths.with_scope(self.scope_id) if self.scope_id else self._base_paths
        )
        return self._rotate_quarantine_target(target_paths)

    def _resolve_jump_path_for_error(self, err: Dict[str, Any]) -> str:
        """Return PROJECTS_ROOT-relative path into tasks/data/.quarantine/ for ERRORS.txt."""
        from mxy.tasks.QuarantineShardInspector import QuarantineShardInspector

        return QuarantineShardInspector.resolve_jump_path(self.paths, err)

    def _render_errors_report(
        self,
        source_label: str,
        errors: Sequence[Dict[str, Any]],
        staged_files: Sequence[Tuple[str, bool]],
    ) -> str:
        """Render Emacs compilation-mode friendly ERRORS.txt report."""
        from mxy.tasks.QuarantineShardInspector import QuarantineShardInspector

        return QuarantineShardInspector.render_errors_report(
            self.paths, source_label, errors, staged_files
        )

    def _record_latest_scope_for_qdir(self, q_dir: Path) -> None:
        """Update tasks/data/.quarantine/LATEST whenever manifest.json is written."""
        q_res = q_dir.resolve()
        root_res = self._base_paths.quarantine_root_dir.resolve()
        if q_res == root_res:
            self._base_paths.write_latest_quarantine_scope(".")
            self._force_unsharded_root = False
        elif q_res.parent == root_res:
            self._base_paths.write_latest_quarantine_scope(q_res.name)

    def _collect_save_errors(
        self,
        q_dir: Path,
        eff_parse: Dict[str, Any],
        patch_eval_errors: Sequence[Dict[str, Any]],
        by_rel: Dict[str, Dict[str, Any]],
        has_json_blocks: bool,
        extra_error: Optional[str],
    ) -> List[Dict[str, Any]]:
        """Collect and jump-annotate parse, patch, file, and apply errors."""
        all_errors: List[Dict[str, Any]] = []
        for err in eff_parse.get("errors") or []:
            if (
                str(err.get("channel") or "") == "PATCH"
                and str(err.get("rel_path") or "").startswith(f"{self.PATCH_BLOCKS_DIRNAME}/")
            ):
                continue
            enriched = dict(err)
            enriched["jump_path"] = self._resolve_jump_path_for_error(enriched)
            all_errors.append(enriched)
        for p_err_item in patch_eval_errors:
            enriched_p = dict(p_err_item)
            enriched_p["jump_path"] = self._resolve_jump_path_for_error(enriched_p)
            all_errors.append(enriched_p)
        for rel_p, f_item in by_rel.items():
            f_err = f_item.get("error")
            if f_err and not any(e.get("rel_path") == rel_p for e in all_errors):
                err_entry = {
                    "channel": "FILE", "rel_path": rel_p,
                    "line": CaptureParser.extract_error_line(str(f_err)),
                    "message": str(f_err),
                }
                err_entry["jump_path"] = self._resolve_jump_path_for_error(err_entry)
                all_errors.append(err_entry)
        if extra_error:
            covered = any(
                extra_error in str(ex.get("message") or "")
                or str(ex.get("message") or "") in extra_error
                for ex in all_errors
            )
            if not covered:
                jump = (
                    f"{self.paths.format_rel(q_dir)}/{self.JSON_BLOCKS_DIRNAME}/json_01.json"
                    if has_json_blocks
                    else f"{self.paths.format_rel(q_dir)}/raw_capture.txt"
                )
                all_errors.append({
                    "channel": "APPLY", "rel_path": None,
                    "line": CaptureParser.extract_error_line(extra_error),
                    "jump_path": jump, "message": extra_error,
                })
        return all_errors

    def _overlay_patch_blocks(
        self,
        raw_patch_blocks: Sequence[Dict[str, Any]],
        incoming_file_rels: Set[str],
        q_files_dir: Path,
        q_files_resolved: Path,
        patch_origins_set: Set[str],
        patch_records_map: Dict[str, Dict[str, Any]],
    ) -> None:
        """Apply incoming [PATCH:...] repair blocks onto quarantined files."""
        grouped: Dict[str, List[Dict[str, Any]]] = {}
        ordered_rels: List[str] = []
        for p_item in raw_patch_blocks:
            norm_rel = str(p_item.get("rel_path") or "").strip()
            if not norm_rel:
                continue
            if norm_rel in incoming_file_rels:
                patch_records_map[norm_rel] = {
                    "rel_path": norm_rel, "content": str(p_item.get("content") or ""),
                    "error": f"Cannot emit both [FILE:{norm_rel}] and [PATCH:{norm_rel}] for the same file in one capture block.",
                    "line": 1,
                }
                continue
            if p_item.get("error") is not None:
                if norm_rel in patch_origins_set:
                    stale_f = (q_files_dir / norm_rel).resolve()
                    stale_f.relative_to(q_files_resolved)
                    stale_f.unlink(missing_ok=True)
                patch_records_map[norm_rel] = {
                    "rel_path": norm_rel, "content": str(p_item.get("content") or ""),
                    "error": str(p_item["error"]), "line": int(p_item.get("line") or 1),
                }
                continue
            if norm_rel not in grouped:
                grouped[norm_rel] = []
                ordered_rels.append(norm_rel)
            grouped[norm_rel].append(p_item)

        for norm_rel in ordered_rels:
            group = grouped[norm_rel]
            target_p = group[0].get("target_path")
            if not isinstance(target_p, Path):
                target_p, t_err = self.paths.resolve_safe_file_target(norm_rel)
                if t_err is not None or target_p is None:
                    continue
            q_cand = (q_files_dir / norm_rel).resolve()
            q_cand.relative_to(q_files_resolved)
            use_q = q_cand.is_file() and norm_rel not in patch_origins_set
            entries = [(norm_rel, target_p, str(g.get("content") or "")) for g in group]
            base_ov = {norm_rel: q_cand.read_text(encoding="utf-8", errors="replace")} if use_q else None
            resolved_list, res_errs = self.applier.resolve_patches(entries, base_overrides=base_ov)
            if res_errs and use_q and target_p.is_file():
                resolved_list, res_errs = self.applier.resolve_patches(entries, base_overrides=None)
                if not res_errs or (res_errs and res_errs[0].get("candidate_content")):
                    use_q = False
            if not res_errs and resolved_list:
                q_cand.parent.mkdir(parents=True, exist_ok=True)
                q_cand.write_text(resolved_list[0][2], encoding="utf-8")
                if not use_q:
                    patch_origins_set.add(norm_rel)
                patch_records_map.pop(norm_rel, None)
            else:
                first_err = res_errs[0] if res_errs else {}
                cand_body = first_err.get("candidate_content")
                err_msg = str(first_err.get("message") or f"Failed to resolve [PATCH:{norm_rel}].")
                err_line = int(first_err.get("line") or CaptureParser.extract_error_line(err_msg))
                if cand_body:
                    q_cand.parent.mkdir(parents=True, exist_ok=True)
                    body_out = str(cand_body)
                    q_cand.write_text(body_out if body_out.endswith("\n") else f"{body_out}\n", encoding="utf-8")
                    if not use_q:
                        patch_origins_set.add(norm_rel)
                    patch_records_map.pop(norm_rel, None)
                else:
                    if norm_rel in patch_origins_set and q_cand.is_file():
                        q_cand.unlink(missing_ok=True)
                    comb = "\n".join(str(g.get("content") or "").rstrip("\n") for g in group).strip("\n")
                    patch_records_map[norm_rel] = {
                        "rel_path": norm_rel, "content": f"{comb}\n" if comb else "",
                        "error": err_msg, "line": err_line,
                    }
        self._prune_empty_dirs_under(q_files_dir)

    def _merge_overlay_channels(self, incoming_blocks: Dict[str, Any]) -> None:
        """Merge incoming TODO, REM, ADD, APPEND, and FILE_PART channels."""
        incoming_parts = [
            {"rel_path": self.paths.format_rel(tp), "part_idx": p_idx, "part_total": p_tot, "content": chunk}
            for _raw_r, tp, p_idx, p_tot, chunk in (incoming_blocks.get("FILE_PART") or [])
        ]
        incoming_appends = [
            {"rel_path": self.paths.format_rel(tp), "content": body}
            for _raw_r, tp, body in (incoming_blocks.get("APPEND") or [])
        ]
        if not any((
            incoming_blocks.get("TODO"), incoming_blocks.get("REM"),
            incoming_blocks.get("ADD"), incoming_appends, incoming_parts,
        )):
            return
        existing: Dict[str, Any] = {
            "TODO": [], "REM": [], "ADD": [], "APPEND": [], "FILE_PART": [],
        }
        chan_path = self.paths.quarantine_channels_path
        if chan_path.is_file():
            try:
                loaded_c = json.loads(chan_path.read_text(encoding="utf-8"))
                if isinstance(loaded_c, dict):
                    for key in existing:
                        if isinstance(loaded_c.get(key), list):
                            existing[key] = list(loaded_c[key])
            except Exception:
                pass
        for tag_k in ("TODO", "REM", "ADD"):
            for item_txt in incoming_blocks.get(tag_k) or []:
                if item_txt not in existing[tag_k]:
                    existing[tag_k].append(item_txt)
        if incoming_appends:
            by_rel = {str(a.get("rel_path") or ""): a for a in existing["APPEND"] if isinstance(a, dict)}
            for a_item in incoming_appends:
                by_rel[a_item["rel_path"]] = a_item
            existing["APPEND"] = list(by_rel.values())
        if incoming_parts:
            existing["FILE_PART"] = incoming_parts
        if any(existing.values()):
            chan_path.write_text(
                json.dumps(existing, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )

    def _write_manifest_file(
        self,
        q_dir: Path,
        source_label: str,
        staged_summary: Sequence[Tuple[str, bool]],
        json_block_count: int,
        attach_block_count: int,
        sprint_block_count: int,
        sprint_update_block_count: int,
        errors: Sequence[Dict[str, Any]],
        patch_block_count: int = 0,
        patch_origins: Optional[Sequence[str]] = None,
        prior_manifest: Optional[Dict[str, Any]] = None,
        rotated_prev_rel: Optional[str] = None,
        min_mtime: Optional[float] = None,
        batch_meta: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Write manifest.json atomically and update LATEST quarantine shard pointer."""
        from mxy.tasks.QuarantineShardInspector import QuarantineShardInspector

        QuarantineShardInspector.write_manifest_file(
            mgr=self, q_dir=q_dir, source_label=source_label, staged_summary=staged_summary,
            block_counts={
                "patch": patch_block_count, "json": json_block_count,
                "attach": attach_block_count, "sprint": sprint_block_count,
                "sprint_update": sprint_update_block_count,
            },
            errors=errors, patch_origins=patch_origins, prior_manifest=prior_manifest,
            rotated_prev_rel=rotated_prev_rel, min_mtime=min_mtime, batch_meta=batch_meta,
        )

    def save_quarantine(
        self, raw_text: str, parse_result: Dict[str, Any], source_label: str = "capture",
        extra_error: Optional[str] = None, *, chat_id: Optional[str] = None,
        chat_scope: Optional[str] = None, session_id: Optional[str] = None,
        tab_id: Optional[Any] = None, turn_index: Optional[Any] = None,
        quarantine_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """Materialize a failed capture block into tasks/data/.quarantine/."""
        self.paths.ensure_dirs()
        target_paths = self._base_paths.with_scope(self.scope_id) if self.scope_id else self._base_paths
        eff_qid = str(quarantine_id or "").strip() or QuarantineBatchLedger.mintBatchId(
            scope_id=self.scope_id, tab_id=tab_id, turn_index=turn_index, raw_text=raw_text
        )
        QuarantineBatchLedger.supersedeActiveManifest(
            self._base_paths, target_paths.quarantine_dir, eff_qid
        )
        rotated_prev = self._rotate_active_to_prev()

        q_dir = self.paths.quarantine_dir
        q_files_dir = self.paths.quarantine_files_dir
        q_dir.mkdir(parents=True, exist_ok=True)
        q_files_dir.mkdir(parents=True, exist_ok=True)

        raw_cap_p = self.paths.quarantine_raw_capture_path
        raw_cap_p.write_text(raw_text if raw_text.endswith("\n") else f"{raw_text}\n", encoding="utf-8")
        raw_cap_mtime = raw_cap_p.stat().st_mtime

        parser = CaptureParser(self.paths, self.validator)
        eff_parse = (
            parse_result
            if isinstance(parse_result, dict) and "raw_patch_blocks" in parse_result
            else parser.parse_with_quarantine(raw_text)
        )
        by_rel = self._collect_quarantine_files(raw_text, eff_parse, parser)
        patch_files, patch_records, patch_eval_errors, patch_origins = (
            self._evaluate_patch_quarantine_items(
                eff_parse.get("raw_patch_blocks") or [], set(by_rel.keys())
            )
        )
        by_rel.update(patch_files)

        staged_summary: List[Tuple[str, bool]] = []
        q_files_res = q_files_dir.resolve()
        for rel_p in sorted(by_rel.keys()):
            f_item = by_rel[rel_p]
            dest_p = (q_files_dir / rel_p).resolve()
            dest_p.relative_to(q_files_res)
            dest_p.parent.mkdir(parents=True, exist_ok=True)
            content = str(f_item.get("content") or "")
            dest_p.write_text(f"{content}\n" if content and not content.endswith("\n") else content, encoding="utf-8")
            staged_summary.append((rel_p, bool(f_item.get("error"))))

        subdir_specs = (
            (self.PATCH_BLOCKS_DIRNAME, "patch", patch_records, "json"),
            (self.JSON_BLOCKS_DIRNAME, "json", eff_parse.get("raw_json_blocks") or [], "json"),
            ("mem_blocks", "mem", eff_parse.get("raw_mem_blocks") or [], "jsonl"),
            (self.ATTACH_BLOCKS_DIRNAME, "attach", eff_parse.get("raw_attach_blocks") or [], "json"),
            (self.SPRINT_BLOCKS_DIRNAME, "sprint", eff_parse.get("raw_sprint_blocks") or [], "json"),
            (self.SPRINT_UPDATE_BLOCKS_DIRNAME, "sprint_update", eff_parse.get("raw_sprint_update_blocks") or [], "json"),
        )
        for subdir_name, stem, items, ext in subdir_specs:
            if items:
                self._replace_block_subdir_files(subdir_name, stem, items, ext=ext)

        self._merge_overlay_channels(eff_parse.get("blocks") or {})
        raw_json_blocks = eff_parse.get("raw_json_blocks") or []
        all_errors = self._collect_save_errors(
            q_dir, eff_parse, patch_eval_errors, by_rel, bool(raw_json_blocks), extra_error
        )
        self.paths.quarantine_errors_path.write_text(
            self._render_errors_report(source_label, all_errors, staged_summary), encoding="utf-8"
        )
        batch_meta = QuarantineBatchLedger.buildManifestMeta(
            raw_text=raw_text, staged_summary=staged_summary, scope_id=self.scope_id,
            chat_id=chat_id, chat_scope=chat_scope, session_id=session_id,
            tab_id=tab_id, turn_index=turn_index, quarantine_id=eff_qid,
            status=QuarantineBatchLedger.STATUS_PENDING,
        )
        self._write_manifest_file(
            q_dir=q_dir, source_label=source_label, staged_summary=staged_summary,
            json_block_count=len(raw_json_blocks),
            attach_block_count=len(eff_parse.get("raw_attach_blocks") or []),
            sprint_block_count=len(eff_parse.get("raw_sprint_blocks") or []),
            sprint_update_block_count=len(eff_parse.get("raw_sprint_update_blocks") or []),
            errors=all_errors, patch_block_count=len(patch_records),
            patch_origins=patch_origins,
            rotated_prev_rel=self.paths.format_rel(rotated_prev) if rotated_prev else None,
            min_mtime=raw_cap_mtime, batch_meta=batch_meta,
        )
        return {
            "quarantine_id": batch_meta["quarantine_id"],
            "status": batch_meta["status"],
            "turn_index": batch_meta["turn_index"],
            "capture_hash": batch_meta["capture_hash"],
            "staged_files": batch_meta["staged_files"],
            "broken_files": batch_meta["broken_files"],
            "quarantine_dir": self.paths.format_rel(q_dir),
            "files_dir": self.paths.format_rel(q_files_dir),
            "errors_path": self.paths.format_rel(self.paths.quarantine_errors_path),
            "file_count": len(staged_summary),
            "broken_file_count": sum(1 for _, bad in staged_summary if bad),
            "patch_block_count": len(patch_records),
            "patch_origins": patch_origins,
            "error_count": len(all_errors),
            "errors": all_errors,
        }

    def overlay_quarantine_files(
        self,
        raw_text: str,
        parse_result: Optional[Dict[str, Any]] = None,
        source_label: str = "sprint-repair",
    ) -> Dict[str, Any]:
        """Overlay partial syntax-repair [FILE] or [PATCH] blocks onto .quarantine/ and re-validate."""
        q_dir = self.paths.quarantine_dir
        parser = CaptureParser(self.paths, self.validator)
        eff_parse = (
            parse_result
            if isinstance(parse_result, dict) and "raw_patch_blocks" in parse_result
            else parser.parse_with_quarantine(raw_text)
        )
        if not q_dir.is_dir():
            if not eff_parse.get("ok"):
                q_info = self.save_quarantine(raw_text, eff_parse, source_label=source_label)
                return {
                    "exists": True, "ok": False, "errors": q_info["errors"],
                    "error_summary": CaptureParser.format_errors_summary(q_info["errors"]),
                    "errors_path": q_info["errors_path"], "blocks": {},
                    "file_count": q_info["file_count"], "source_label": source_label,
                    "quarantine_id": q_info.get("quarantine_id"), "staged_files": q_info.get("staged_files") or [],
                }
            return {
                "exists": False, "ok": True, "errors": [], "error_summary": None,
                "errors_path": self.paths.format_rel(self.paths.quarantine_errors_path),
                "blocks": eff_parse["blocks"], "file_count": len(eff_parse["blocks"].get("FILE") or []),
                "source_label": source_label,
            }

        unmapped_errors: List[Dict[str, Any]] = []
        for err in eff_parse.get("errors") or []:
            if not err.get("rel_path"):
                enriched = dict(err)
                enriched["jump_path"] = self._resolve_jump_path_for_error(enriched)
                unmapped_errors.append(enriched)
        if unmapped_errors:
            current_report = self.inspect_and_validate_quarantine()
            combined = unmapped_errors + list(current_report.get("errors") or [])
            return {
                **current_report, "ok": False, "errors": combined,
                "error_summary": CaptureParser.format_errors_summary(combined),
            }

        manifest_p = q_dir / self.MANIFEST_FILENAME
        prior_manifest: Dict[str, Any] = {}
        if manifest_p.is_file():
            try:
                loaded_m = json.loads(manifest_p.read_text(encoding="utf-8"))
                if isinstance(loaded_m, dict):
                    prior_manifest = loaded_m
            except Exception:
                prior_manifest = {}

        raw_origins = prior_manifest.get("patch_origins")
        patch_origins_set: Set[str] = (
            {str(x).strip() for x in raw_origins if str(x).strip()}
            if isinstance(raw_origins, list)
            else set()
        )
        patch_records_map = self._load_patch_block_records_map()
        q_files_dir = self.paths.quarantine_files_dir
        q_files_dir.mkdir(parents=True, exist_ok=True)
        q_files_resolved = q_files_dir.resolve()

        incoming_file_rels: Set[str] = set()
        for f_item in eff_parse.get("quarantine_files") or []:
            rel_p = str(f_item["rel_path"])
            incoming_file_rels.add(rel_p)
            dest_p = (q_files_dir / rel_p).resolve()
            dest_p.relative_to(q_files_resolved)
            dest_p.parent.mkdir(parents=True, exist_ok=True)
            content = str(f_item.get("content") or "")
            dest_p.write_text(f"{content}\n" if content and not content.endswith("\n") else content, encoding="utf-8")
            patch_origins_set.discard(rel_p)
            patch_records_map.pop(rel_p, None)

        raw_patch_blocks = eff_parse.get("raw_patch_blocks") or []
        if raw_patch_blocks:
            self._overlay_patch_blocks(
                raw_patch_blocks, incoming_file_rels, q_files_dir,
                q_files_resolved, patch_origins_set, patch_records_map,
            )

        self._write_patch_block_records_map(patch_records_map)
        prior_manifest["patch_origins"] = sorted(patch_origins_set)
        tmp_m = q_dir / f".{self.MANIFEST_FILENAME}.tmp"
        tmp_m.write_text(json.dumps(prior_manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        tmp_m.replace(manifest_p)
        raw_cap_p = self.paths.quarantine_raw_capture_path
        if raw_cap_p.is_file():
            try:
                bump_ts = max(time.time(), raw_cap_p.stat().st_mtime + 0.002)
                os.utime(manifest_p, (bump_ts, bump_ts))
            except OSError:
                pass

        for sub_name, stem, key, ext in (
            (self.JSON_BLOCKS_DIRNAME, "json", "raw_json_blocks", "json"),
            ("mem_blocks", "mem", "raw_mem_blocks", "jsonl"),
            (self.ATTACH_BLOCKS_DIRNAME, "attach", "raw_attach_blocks", "json"),
            (self.SPRINT_BLOCKS_DIRNAME, "sprint", "raw_sprint_blocks", "json"),
            (self.SPRINT_UPDATE_BLOCKS_DIRNAME, "sprint_update", "raw_sprint_update_blocks", "json"),
        ):
            if eff_parse.get(key):
                self._replace_block_subdir_files(sub_name, stem, eff_parse[key], ext=ext)

        self._merge_overlay_channels(eff_parse.get("blocks") or {})
        return self.inspect_and_validate_quarantine()

    def inspect_and_validate_quarantine(self) -> Dict[str, Any]:
        """Re-validate every file, patch block, and channel in tasks/data/.quarantine/."""
        from mxy.tasks.QuarantineShardInspector import QuarantineShardInspector

        return QuarantineShardInspector.inspect_and_validate(self)

    def _record_apply_failure(
        self,
        active_paths: WorkspacePaths,
        inspection: Dict[str, Any],
        blocks: Dict[str, Any],
        eff_label: str,
        apply_err: str,
    ) -> Dict[str, Any]:
        """Persist apply-phase error report onto active quarantine shard."""
        err_entry = {
            "channel": "APPLY",
            "rel_path": None,
            "line": CaptureParser.extract_error_line(apply_err),
            "jump_path": active_paths.format_rel(active_paths.quarantine_dir),
            "message": apply_err,
        }
        inspection["ok"] = False
        inspection["errors"] = [err_entry]
        inspection["error_summary"] = apply_err
        staged_ok = [(r, False) for r, _, _ in blocks.get("FILE", [])]
        report_txt = self._render_errors_report(eff_label, [err_entry], staged_ok)
        active_paths.quarantine_errors_path.write_text(report_txt, encoding="utf-8")
        q_dir = active_paths.quarantine_dir
        manifest_p = q_dir / self.MANIFEST_FILENAME
        prior_m: Dict[str, Any] = {}
        if manifest_p.is_file():
            try:
                loaded_m = json.loads(manifest_p.read_text(encoding="utf-8"))
                if isinstance(loaded_m, dict):
                    prior_m = loaded_m
            except Exception:
                pass
        self._write_manifest_file(
            q_dir=q_dir,
            source_label=eff_label,
            staged_summary=staged_ok,
            json_block_count=len(blocks.get("JSON") or []),
            attach_block_count=len(blocks.get("ATTACH") or []),
            sprint_block_count=len(blocks.get("SPRINT") or []),
            sprint_update_block_count=len(blocks.get("SPRINT_UPDATE") or []),
            errors=[err_entry],
            patch_block_count=int(inspection.get("patch_block_count") or 0),
            patch_origins=inspection.get("patch_origins"),
            prior_manifest=prior_m,
        )
        return inspection

    def apply_quarantine(
        self,
        targets: Dict[str, Path],
        state: Dict[str, Any],
        source_label: Optional[str] = None,
    ) -> Tuple[bool, Dict[str, Any]]:
        """Validate all quarantined files/patches/channels and promote them if 100% clean."""
        active_paths = self.paths
        inspection = self.inspect_and_validate_quarantine()
        if not inspection["ok"]:
            return False, inspection

        eff_label = source_label or f"quarantine({inspection['source_label']})"
        blocks = inspection["blocks"]
        promoted_patch_cnt = int(blocks.get("RESOLVED_PATCH_COUNT") or 0)
        counts, written_rels, apply_err = self.applier.apply_blocks(
            blocks, targets, state, eff_label
        )
        if promoted_patch_cnt > 0 and counts.get("PATCH", 0) == 0:
            counts["PATCH"] = promoted_patch_cnt
        if apply_err is not None:
            return False, self._record_apply_failure(
                active_paths, inspection, blocks, eff_label, apply_err
            )

        pending_parts = self.applier.stager.inspect_pending_parts(
            blocks.get("FILE_PART") or [], scope_id=active_paths.scope_id
        )
        raw_cap_p = active_paths.quarantine_raw_capture_path
        if raw_cap_p.is_file():
            raw_hash = self.applier.sha256_raw(
                raw_cap_p.read_text(encoding="utf-8", errors="replace")
            )
            state.setdefault("ingested_files", {})[raw_hash] = {
                "source": eff_label,
                "ingested_at": datetime.datetime.now().isoformat(timespec="seconds"),
            }
        self.applier.save_state(state)

        promoted_meta = QuarantineBatchLedger.markManifestPromoted(
            self._base_paths, active_paths.quarantine_dir, promoted_files=written_rels
        ) or {}
        archived_to = self._rotate_quarantine_target(active_paths)
        self._base_paths.refresh_latest_quarantine_pointer()
        return True, {
            "ok": True,
            "scope_id": active_paths.scope_id,
            "quarantine_id": promoted_meta.get("quarantine_id") or inspection.get("quarantine_id"),
            "status": QuarantineBatchLedger.STATUS_PROMOTED,
            "promoted_files": list(written_rels),
            "counts": counts,
            "written_files": written_rels,
            "attach_directives": blocks.get("ATTACH") or [],
            "sprint_manifests": blocks.get("SPRINT") or [],
            "sprint_seeds": blocks.get("SPRINT_SEED") or [],
            "sprint_updates": blocks.get("SPRINT_UPDATE") or [],
            "pending_parts": pending_parts,
            "archived_to": active_paths.format_rel(archived_to) if archived_to else None,
        }
