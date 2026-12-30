"""Atomic [FILE] writer, multi-turn PART=k/N assembler, and draft_output.json writer."""

import datetime
import hashlib
import json
import os
import shutil
import stat
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from mxy.tasks.CodeValidator import CodeValidator
from mxy.tasks.WorkspacePaths import WorkspacePaths


class AtomicFileStager:
    """Writes validated files atomically with .bak backups, part staging, and receipts."""

    ASSEMBLED_RECEIPTS_FILENAME = "assembled_receipts.json"
    MAX_ASSEMBLED_RECEIPTS = 64

    def __init__(
        self,
        paths: WorkspacePaths,
        validator: Optional[CodeValidator] = None,
        scope_id: Optional[str] = None,
        sprint_id: Optional[str] = None,
        batch_id: Optional[str] = None,
    ) -> None:
        """Bind workspace paths, syntax validator, and optional (scope, sprint, batch) key."""
        self.scope_id = WorkspacePaths.sanitize_scope_id(scope_id) if scope_id else paths.scope_id
        self.sprint_id = self._clean_token(sprint_id)
        self.batch_id = self._clean_token(batch_id)
        self.raw_sprint_id = str(sprint_id or "").strip() or None
        self.raw_batch_id = str(batch_id or "").strip() or None
        self.paths = paths.with_scope(self.scope_id) if self.scope_id else paths
        self.validator = validator or CodeValidator()

    @staticmethod
    def _clean_token(raw: Optional[str]) -> Optional[str]:
        """Sanitize an optional sprint_id or batch_id identifier into a safe shard token."""
        cleaned = WorkspacePaths.sanitize_scope_id(raw) if raw else ""
        return cleaned or None

    @classmethod
    def format_shard_name(
        cls,
        scope_id: Optional[str] = None,
        sprint_id: Optional[str] = None,
        batch_id: Optional[str] = None,
    ) -> Optional[str]:
        """Build deterministic .partial_files shard folder name for (scope, sprint, batch)."""
        eff_scope = WorkspacePaths.sanitize_scope_id(scope_id) if scope_id else None
        eff_sprint = cls._clean_token(sprint_id)
        eff_batch = cls._clean_token(batch_id)
        if not eff_sprint and not eff_batch:
            return eff_scope or None
        base = eff_scope or "local"
        return f"{base}__sp_{eff_sprint or 'nosprint'}__b_{eff_batch or 'nobatch'}"

    @classmethod
    def for_ingest_context(
        cls,
        paths: WorkspacePaths,
        validator: Optional[CodeValidator] = None,
        scope_id: Optional[str] = None,
        session_id: Optional[str] = None,
        tab_id: Optional[Any] = None,
        chat_scope: Optional[str] = None,
        sprint_id: Optional[str] = None,
        batch_id: Optional[str] = None,
        prune_on_batch: bool = False,
    ) -> "AtomicFileStager":
        """Resolve active (scope_id, sprint_id, batch_id) context and optionally prune old parts."""
        eff_scope = WorkspacePaths.sanitize_scope_id(scope_id) if scope_id else None
        if not eff_scope and (session_id or tab_id is not None):
            raw_sess = str(session_id or "").strip() or (f"gemx:{tab_id}" if tab_id is not None else "")
            eff_scope = WorkspacePaths.sanitize_scope_id(raw_sess) if raw_sess else None
        if not eff_scope and paths.scope_id:
            eff_scope = paths.scope_id

        eff_sprint = str(sprint_id or "").strip() or None
        eff_batch = str(batch_id or "").strip() or None
        if (not eff_sprint or not eff_batch) and (
            paths.sprints_dir.is_dir() or paths.active_sprint_path.is_file()
        ):
            try:
                from mxy.tasks.SprintStateLedger import SprintStateLedger

                mgr = SprintStateLedger(paths)
                ledger = mgr.resolve_active_ledger(
                    sprint_id=eff_sprint,
                    session_id=session_id or eff_scope,
                    tab_id=tab_id,
                    chat_scope=chat_scope,
                )
                if ledger and ledger.get("status") not in mgr.TERMINAL_SPRINT_STATUSES:
                    eff_sprint = eff_sprint or (str(ledger.get("sprint_id") or "").strip() or None)
                    batches = ledger.get("batches") or []
                    cur_i = int(ledger.get("current_batch_index") or 0)
                    if not eff_batch and 0 <= cur_i < len(batches) and isinstance(batches[cur_i], dict):
                        eff_batch = str(batches[cur_i].get("id") or "").strip() or None
                    if not eff_scope and ledger.get("session_id"):
                        eff_scope = WorkspacePaths.sanitize_scope_id(str(ledger["session_id"])) or None
            except Exception:
                pass

        stager = cls(
            paths, validator=validator, scope_id=eff_scope, sprint_id=eff_sprint, batch_id=eff_batch
        )
        if prune_on_batch and stager.batch_id:
            stager.prune_stale_partials()
        return stager

    def _resolve_partial_dir(
        self,
        scope_id: Optional[str] = None,
        for_write: bool = False,
        sprint_id: Optional[str] = None,
        batch_id: Optional[str] = None,
    ) -> Path:
        """Resolve (scope, sprint, batch) or LATEST partial_files directory."""
        eff_scope = WorkspacePaths.sanitize_scope_id(scope_id) if scope_id is not None else self.scope_id
        eff_sprint = self._clean_token(sprint_id) if sprint_id is not None else self.sprint_id
        eff_batch = self._clean_token(batch_id) if batch_id is not None else self.batch_id
        shard = self.format_shard_name(eff_scope, eff_sprint, eff_batch)
        root_dir = self.paths.partial_files_root_dir
        if shard:
            cand = root_dir / shard
            if for_write or eff_sprint or eff_batch or cand.is_dir():
                return cand
            if eff_scope and root_dir.is_dir():
                latest = self.paths.resolve_latest_partial_scope()
                if latest and latest.startswith(f"{eff_scope}__sp_") and (root_dir / latest).is_dir():
                    return root_dir / latest
            return cand
        if not for_write:
            latest_scope = self.paths.resolve_latest_partial_scope()
            if latest_scope:
                return root_dir / latest_scope
        return root_dir

    def _partial_stage_file_path(
        self,
        target_path: Path,
        scope_id: Optional[str] = None,
        sprint_id: Optional[str] = None,
        batch_id: Optional[str] = None,
    ) -> Path:
        """Return deterministic .part.json staging path inside active (scope, sprint, batch) shard."""
        p_dir = self._resolve_partial_dir(
            scope_id=scope_id, for_write=True, sprint_id=sprint_id, batch_id=batch_id
        )
        key_src = f"{target_path}::{p_dir.name}"
        key_hash = hashlib.sha256(key_src.encode("utf-8")).hexdigest()[:16]
        return p_dir / f"{target_path.name}.{key_hash}.part.json"

    def _assembled_receipts_path(
        self,
        scope_id: Optional[str] = None,
        sprint_id: Optional[str] = None,
        batch_id: Optional[str] = None,
    ) -> Path:
        """Return bounded assembled PART=k/N receipts path for root, session, or batch shard."""
        eff_scope = WorkspacePaths.sanitize_scope_id(scope_id) if scope_id is not None else self.scope_id
        eff_sprint = self._clean_token(sprint_id) if sprint_id is not None else self.sprint_id
        eff_batch = self._clean_token(batch_id) if batch_id is not None else self.batch_id
        shard = self.format_shard_name(eff_scope, eff_sprint, eff_batch)
        base_dir = (self.paths.partial_files_root_dir / shard) if shard else self.paths.partial_files_root_dir
        return base_dir / self.ASSEMBLED_RECEIPTS_FILENAME

    def prune_stale_partials(
        self,
        scope_id: Optional[str] = None,
        sprint_id: Optional[str] = None,
        batch_id: Optional[str] = None,
    ) -> int:
        """Remove stale .part.json buffers from prior sprints or batches within the same scope."""
        eff_scope = WorkspacePaths.sanitize_scope_id(scope_id) if scope_id is not None else self.scope_id
        eff_sprint = self._clean_token(sprint_id) if sprint_id is not None else self.sprint_id
        eff_batch = self._clean_token(batch_id) if batch_id is not None else self.batch_id
        if not eff_sprint and not eff_batch:
            return 0
        root_dir = self.paths.partial_files_root_dir
        if not root_dir.is_dir():
            return 0
        base = eff_scope or "local"
        active_dir = self._resolve_partial_dir(
            scope_id=eff_scope, for_write=True, sprint_id=eff_sprint, batch_id=eff_batch
        )
        removed = 0
        cand_dirs: List[Path] = [root_dir] if eff_scope is None else []
        for child in sorted(root_dir.iterdir()):
            if child.is_dir() and (child.name == base or child.name.startswith(f"{base}__sp_")):
                cand_dirs.append(child)

        latest_name = self.paths.resolve_latest_partial_scope()
        for c_dir in cand_dirs:
            keep_dir = c_dir == active_dir or (
                eff_sprint is None and eff_batch is not None and c_dir.name.endswith(f"__b_{eff_batch}")
            )
            for p_file in list(c_dir.glob("*.part.json")) + list(c_dir.glob("*.part.tmp")):
                if not p_file.is_file():
                    continue
                if keep_dir and p_file.name.endswith(".part.json"):
                    try:
                        meta = json.loads(p_file.read_text(encoding="utf-8"))
                        b_sp = self._clean_token(meta.get("sprint_id"))
                        b_bt = self._clean_token(meta.get("batch_id"))
                        if (eff_sprint is None or b_sp == eff_sprint) and (
                            eff_batch is None or b_bt == eff_batch
                        ):
                            continue
                    except Exception:
                        pass
                p_file.unlink(missing_ok=True)
                if p_file.name.endswith(".part.json"):
                    removed += 1
            if not keep_dir and c_dir != root_dir:
                try:
                    if not any(c_dir.iterdir()):
                        c_dir.rmdir()
                        if latest_name == c_dir.name:
                            self.paths.partial_latest_pointer_path.unlink(missing_ok=True)
                except OSError:
                    pass
        return removed

    @staticmethod
    def _normalize_line_endings(text: str) -> str:
        """Normalize CRLF and CR line endings to LF."""
        return str(text or "").replace("\r\n", "\n").replace("\r", "\n")

    @classmethod
    def _compute_sha12(cls, text: str) -> str:
        """Compute 12-character lowercase hex SHA-256 digest of LF-normalized UTF-8 text."""
        norm = cls._normalize_line_endings(text)
        return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:12]

    @classmethod
    def _parse_receipt_file(cls, receipts_path: Path) -> List[Dict[str, Any]]:
        """Parse and validate assembled receipt entries from a single JSON file."""
        if not receipts_path.is_file():
            return []
        try:
            loaded = json.loads(receipts_path.read_text(encoding="utf-8"))
        except Exception:
            return []
        raw_items: Any = loaded.get("receipts") if isinstance(loaded, dict) else loaded
        if not isinstance(raw_items, list):
            return []
        out: List[Dict[str, Any]] = []
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            rel_path = str(item.get("rel_path") or "").strip()
            sha12 = str(item.get("sha256_12") or "").strip().lower()
            try:
                total_parts = int(item.get("total_parts") or 0)
                ts_val = float(item.get("timestamp") or 0.0)
            except (TypeError, ValueError):
                continue
            if not rel_path or total_parts < 2 or len(sha12) != 12:
                continue
            last_sha12 = str(item.get("last_part_sha256_12") or "").strip().lower()
            ts_iso = str(item.get("timestamp_iso") or "").strip()
            if not ts_iso and ts_val > 0:
                ts_iso = datetime.datetime.fromtimestamp(ts_val).isoformat(timespec="seconds")
            rec: Dict[str, Any] = {
                "rel_path": rel_path,
                "total_parts": total_parts,
                "sha256_12": sha12,
                "last_part_sha256_12": last_sha12,
                "timestamp": round(ts_val, 3),
                "timestamp_iso": ts_iso,
            }
            for opt_k in ("scope_id", "sprint_id", "batch_id"):
                val = str(item.get(opt_k) or "").strip()
                if val:
                    rec[opt_k] = val
            out.append(rec)
        return out[-cls.MAX_ASSEMBLED_RECEIPTS :]

    def load_assembled_receipts(
        self,
        scope_id: Optional[str] = None,
        sprint_id: Optional[str] = None,
        batch_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Load validated bounded assembled-part receipts from .partial_files/."""
        receipts_path = self._assembled_receipts_path(
            scope_id=scope_id, sprint_id=sprint_id, batch_id=batch_id
        )
        valid_receipts = self._parse_receipt_file(receipts_path)
        want_sp = self._clean_token(sprint_id) if sprint_id is not None else self.sprint_id
        want_bt = self._clean_token(batch_id) if batch_id is not None else self.batch_id
        if want_sp or want_bt:
            valid_receipts = [
                r
                for r in valid_receipts
                if (not want_sp or self._clean_token(r.get("sprint_id")) == want_sp)
                and (not want_bt or self._clean_token(r.get("batch_id")) == want_bt)
            ]
        return valid_receipts[-self.MAX_ASSEMBLED_RECEIPTS :]

    def _write_receipt_entry_to_path(self, receipts_path: Path, entry: Dict[str, Any]) -> None:
        """Append or replace entry inside a single assembled_receipts.json file."""
        receipts_path.parent.mkdir(parents=True, exist_ok=True)
        existing_raw: List[Dict[str, Any]] = []
        if receipts_path.is_file():
            try:
                loaded = json.loads(receipts_path.read_text(encoding="utf-8"))
                items = loaded.get("receipts") if isinstance(loaded, dict) else loaded
                if isinstance(items, list):
                    existing_raw = [x for x in items if isinstance(x, dict)]
            except Exception:
                existing_raw = []
        filtered = [
            r
            for r in existing_raw
            if not (
                r.get("rel_path") == entry["rel_path"]
                and int(r.get("total_parts") or 0) == int(entry["total_parts"])
                and str(r.get("sprint_id") or "") == str(entry.get("sprint_id") or "")
                and str(r.get("batch_id") or "") == str(entry.get("batch_id") or "")
            )
        ]
        filtered.append(entry)
        bounded = filtered[-self.MAX_ASSEMBLED_RECEIPTS :]
        tmp_path = receipts_path.with_suffix(".json.tmp")
        tmp_path.write_text(
            json.dumps({"schema_version": 1, "receipts": bounded}, indent=2, ensure_ascii=False)
            + "\n",
            encoding="utf-8",
        )
        tmp_path.replace(receipts_path)

    def _record_assembled_receipt(
        self,
        rel_path: str,
        total_parts: int,
        assembled_body: str,
        last_part_chunk: str,
        scope_id: Optional[str] = None,
        sprint_id: Optional[str] = None,
        batch_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Record assembled-part receipt in active batch shard, session shard, and root."""
        now_ts = round(time.time(), 3)
        now_iso = datetime.datetime.fromtimestamp(now_ts).isoformat(timespec="seconds")
        chunk_clean = self._normalize_line_endings(last_part_chunk).strip("\n")
        eff_scope = WorkspacePaths.sanitize_scope_id(scope_id) if scope_id is not None else self.scope_id
        raw_sp = (str(sprint_id).strip() if sprint_id is not None else (self.raw_sprint_id or "")) or ""
        raw_bt = (str(batch_id).strip() if batch_id is not None else (self.raw_batch_id or "")) or ""
        entry: Dict[str, Any] = {
            "rel_path": rel_path,
            "total_parts": int(total_parts),
            "sha256_12": self._compute_sha12(assembled_body),
            "last_part_sha256_12": self._compute_sha12(chunk_clean),
            "timestamp": now_ts,
            "timestamp_iso": now_iso,
        }
        if eff_scope:
            entry["scope_id"] = eff_scope
        if raw_sp:
            entry["sprint_id"] = raw_sp
        if raw_bt:
            entry["batch_id"] = raw_bt

        written_paths: set[Path] = set()
        for cand_p in (
            self._assembled_receipts_path(eff_scope, raw_sp or None, raw_bt or None),
            (self.paths.partial_files_root_dir / eff_scope / self.ASSEMBLED_RECEIPTS_FILENAME)
            if eff_scope
            else None,
            self.paths.partial_files_root_dir / self.ASSEMBLED_RECEIPTS_FILENAME,
        ):
            if cand_p is not None and cand_p not in written_paths:
                self._write_receipt_entry_to_path(cand_p, entry)
                written_paths.add(cand_p)
        return entry

    def _matches_assembled_receipt(
        self,
        disp_rel: str,
        target_path: Path,
        part_total: int,
        chunk_norm: str,
    ) -> bool:
        """Return True if target_path already matches a compatible assembled PART=N/N receipt."""
        if not target_path.is_file():
            return False
        try:
            disk_body = self._normalize_line_endings(
                target_path.read_text(encoding="utf-8", errors="replace")
            )
        except OSError:
            return False

        disk_sha12 = self._compute_sha12(disk_body)
        chunk_clean = self._normalize_line_endings(chunk_norm).strip("\n")
        incoming_last_sha12 = self._compute_sha12(chunk_clean)

        candidates = list(self.load_assembled_receipts())
        root_p = self.paths.partial_files_root_dir / self.ASSEMBLED_RECEIPTS_FILENAME
        for r_item in self._parse_receipt_file(root_p):
            r_sp = self._clean_token(r_item.get("sprint_id"))
            r_bt = self._clean_token(r_item.get("batch_id"))
            if (not self.sprint_id or not r_sp or r_sp == self.sprint_id) and (
                not self.batch_id or not r_bt or r_bt == self.batch_id
            ):
                if r_item not in candidates:
                    candidates.append(r_item)

        for receipt in reversed(candidates):
            if receipt["rel_path"] != disp_rel or int(receipt["total_parts"]) != int(part_total):
                continue
            if receipt["sha256_12"] != disk_sha12:
                return False
            recorded_last_sha = receipt.get("last_part_sha256_12") or ""
            if recorded_last_sha and recorded_last_sha == incoming_last_sha12:
                return True
            if not recorded_last_sha and chunk_clean and disk_body.rstrip("\n").endswith(chunk_clean):
                return True
            if chunk_clean and disk_body.rstrip("\n").endswith(chunk_clean):
                norm_candidate = self.validator.normalize_chunk(target_path, chunk_norm).strip("\n")
                if self._compute_sha12(norm_candidate) == recorded_last_sha:
                    return True
            return False
        return False

    def write_files(
        self, file_entries: List[Tuple[str, Path, str]], source_label: str
    ) -> Tuple[int, List[str]]:
        """Atomically write complete [FILE:...] payloads; return (count_written, rel_paths)."""
        written = 0
        written_rels: List[str] = []

        for _, target_path, valid_body in file_entries:
            target_path.parent.mkdir(parents=True, exist_ok=True)
            disp_rel = self.paths.format_rel(target_path)
            written_rels.append(disp_rel)

            old_mode: Optional[int] = None
            bak_note = ""
            is_prompt_file = disp_rel.startswith("config/prompts/")
            bak_path = Path(str(target_path) + ".bak")
            if target_path.exists():
                old_stat = target_path.stat()
                old_mode = stat.S_IMODE(old_stat.st_mode)
                existing_body = target_path.read_text(encoding="utf-8", errors="replace")
                if existing_body == valid_body:
                    if is_prompt_file:
                        bak_path.unlink(missing_ok=True)
                    print(f"  i [FILE] unchanged (already identical on disk): {disp_rel}")
                    continue
                if is_prompt_file:
                    bak_path.unlink(missing_ok=True)
                else:
                    shutil.copy2(target_path, bak_path)
                    bak_note = f"; backup -> {bak_path.name}"

            tmp_path = Path(str(target_path) + ".tmp")
            tmp_path.write_text(valid_body, encoding="utf-8")
            if old_mode is not None:
                os.chmod(tmp_path, old_mode)
            elif valid_body.startswith("#!"):
                os.chmod(tmp_path, 0o755)
            tmp_path.replace(target_path)

            n_lines = valid_body.count("\n")
            n_bytes = len(valid_body.encode("utf-8"))
            print(
                f"  + Wrote [FILE] from {source_label} -> {disp_rel} "
                f"({n_lines:,} lines, {n_bytes:,} bytes{bak_note})"
            )
            written += 1

        return written, written_rels

    def stage_or_assemble_parts(
        self,
        part_entries: List[Tuple[str, Path, int, int, str]],
        source_label: str,
        scope_id: Optional[str] = None,
        sprint_id: Optional[str] = None,
        batch_id: Optional[str] = None,
    ) -> Tuple[int, List[str], Optional[str]]:
        """Stage PART=k/N chunks in (scope, sprint, batch) shard and write once complete."""
        eff_scope = WorkspacePaths.sanitize_scope_id(scope_id) if scope_id is not None else self.scope_id
        eff_sp = self._clean_token(sprint_id) if sprint_id is not None else self.sprint_id
        eff_bt = self._clean_token(batch_id) if batch_id is not None else self.batch_id
        raw_sp = str(sprint_id).strip() if sprint_id is not None else (self.raw_sprint_id or "")
        raw_bt = str(batch_id).strip() if batch_id is not None else (self.raw_batch_id or "")
        if eff_sp or eff_bt:
            self.prune_stale_partials(scope_id=eff_scope, sprint_id=eff_sp, batch_id=eff_bt)

        p_dir = self._resolve_partial_dir(
            scope_id=eff_scope, for_write=True, sprint_id=eff_sp, batch_id=eff_bt
        )
        p_dir.mkdir(parents=True, exist_ok=True)
        self.paths.write_latest_partial_scope(self.format_shard_name(eff_scope, eff_sp, eff_bt) or ".")
        completed, written_rels = 0, []

        for _, target_path, part_idx, part_total, chunk_norm in part_entries:
            disp_rel = self.paths.format_rel(target_path)
            stage_file = self._partial_stage_file_path(target_path, eff_scope, eff_sp, eff_bt)
            loaded_existing = False
            bundle: Dict[str, Any] = {"target": str(target_path), "rel": disp_rel, "total": part_total, "parts": {}}
            for k_nm, k_val in (("scope_id", eff_scope), ("sprint_id", raw_sp), ("batch_id", raw_bt)):
                if k_val:
                    bundle[k_nm] = k_val
            if stage_file.exists():
                try:
                    loaded = json.loads(stage_file.read_text(encoding="utf-8"))
                    l_parts = loaded.get("parts") if isinstance(loaded, dict) else None
                    same_batch = (
                        self._clean_token(loaded.get("sprint_id")) == eff_sp
                        and self._clean_token(loaded.get("batch_id")) == eff_bt
                    )
                    can_merge = part_idx != 1 or (isinstance(l_parts, dict) and "1" not in l_parts)
                    if isinstance(loaded, dict) and loaded.get("total") == part_total and same_batch and can_merge:
                        bundle, loaded_existing = loaded, True
                except Exception:
                    pass

            if (
                not loaded_existing and part_idx == part_total and part_total >= 2
                and self._matches_assembled_receipt(disp_rel, target_path, part_total, chunk_norm)
            ):
                if disp_rel not in written_rels:
                    written_rels.append(disp_rel)
                continue

            bundle["total"] = part_total
            bundle.setdefault("parts", {})[str(part_idx)] = chunk_norm
            if any(str(i) not in bundle["parts"] for i in range(1, part_total + 1)):
                tmp_s = stage_file.with_suffix(".part.tmp")
                tmp_s.write_text(json.dumps(bundle, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
                tmp_s.replace(stage_file)
                continue

            assembled = "".join(bundle["parts"][str(i)] for i in range(1, part_total + 1))
            valid_body, v_err = self.validator.validate_file_content(disp_rel, target_path, assembled)
            if v_err is not None:
                tmp_s = stage_file.with_suffix(".part.tmp")
                tmp_s.write_text(json.dumps(bundle, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
                tmp_s.replace(stage_file)
                return completed, written_rels, f"Assembled {part_total}-part file {disp_rel} failed validation: {v_err}"

            w_cnt, w_rels = self.write_files(
                [(disp_rel, target_path, valid_body)], f"{source_label} (assembled {part_total} parts)"
            )
            last_chunk = str(bundle["parts"].get(str(part_total)) or chunk_norm)
            self._record_assembled_receipt(
                disp_rel, part_total, valid_body, last_chunk, eff_scope, raw_sp or None, raw_bt or None
            )
            stage_file.unlink(missing_ok=True)
            completed += w_cnt
            for r_path in w_rels:
                if r_path not in written_rels:
                    written_rels.append(r_path)
        return completed, written_rels, None

    @staticmethod
    def _build_pending_part_entry(
        bundle: Dict[str, Any], fallback_rel: str = "", last_part_idx: Optional[int] = None
    ) -> Optional[Dict[str, Any]]:
        """Build structured pending-part metadata from a .part.json bundle if incomplete."""
        total = int(bundle.get("total") or 0)
        parts_map = bundle.get("parts")
        if total < 2 or not isinstance(parts_map, dict):
            return None
        received_parts = sorted(
            int(k) for k in parts_map.keys() if str(k).isdigit() and 1 <= int(k) <= total
        )
        missing_parts = [i for i in range(1, total + 1) if i not in received_parts]
        if not missing_parts:
            return None
        rel_path = str(bundle.get("rel") or fallback_rel).strip()
        received_part = (
            int(last_part_idx)
            if last_part_idx is not None
            else (received_parts[-1] if received_parts else 0)
        )
        return {
            "rel_path": rel_path,
            "received_part": received_part,
            "received_parts": received_parts,
            "total_parts": total,
            "next_part": missing_parts[0],
            "missing_parts": missing_parts,
        }

    def inspect_pending_parts(
        self,
        part_entries: Optional[Sequence[Tuple[str, Path, int, int, str]]] = None,
        scope_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Return structured metadata for incomplete PART=k/N files in active shard."""
        eff_scope = WorkspacePaths.sanitize_scope_id(scope_id) if scope_id else self.scope_id
        p_dir = self._resolve_partial_dir(scope_id=eff_scope, for_write=False)
        if not p_dir.is_dir():
            return []

        pending: List[Dict[str, Any]] = []
        if part_entries is None:
            for stage_file in sorted(p_dir.glob("*.part.json")):
                if not stage_file.is_file():
                    continue
                try:
                    loaded = json.loads(stage_file.read_text(encoding="utf-8"))
                except Exception:
                    continue
                if isinstance(loaded, dict):
                    entry = self._build_pending_part_entry(loaded)
                    if entry is not None:
                        pending.append(entry)
            return pending

        if not part_entries:
            return []

        latest_by_rel: Dict[str, Tuple[Path, int]] = {}
        ordered_rels: List[str] = []
        for _raw_rel, target_path, part_idx, _part_total, _chunk_norm in part_entries:
            disp_rel = self.paths.format_rel(target_path)
            if disp_rel not in latest_by_rel:
                ordered_rels.append(disp_rel)
            latest_by_rel[disp_rel] = (target_path, int(part_idx))

        for disp_rel in ordered_rels:
            target_path, last_idx = latest_by_rel[disp_rel]
            stage_file = self._partial_stage_file_path(target_path, scope_id=eff_scope)
            if not stage_file.is_file():
                continue
            try:
                loaded = json.loads(stage_file.read_text(encoding="utf-8"))
            except Exception:
                continue
            if isinstance(loaded, dict):
                entry = self._build_pending_part_entry(
                    loaded, fallback_rel=disp_rel, last_part_idx=last_idx
                )
                if entry is not None:
                    pending.append(entry)
        return pending

    def write_draft_json(
        self, json_blocks: List[str], json_target: Path, source_label: str
    ) -> bool:
        """Merge and overwrite [JSON] reply/quote payload at json_target with .prev backup."""
        if not json_blocks:
            return False

        parsed_list = [json.loads(b) for b in json_blocks]
        if len(parsed_list) == 1:
            final_obj = parsed_list[0]
        elif all(isinstance(x, dict) for x in parsed_list):
            replies: List[Any] = []
            quotes: List[Any] = []
            extra: Dict[str, Any] = {}
            for d in parsed_list:
                if isinstance(d.get("replies_to_stage"), list):
                    replies.extend(d["replies_to_stage"])
                if isinstance(d.get("quotes_extracted"), list):
                    quotes.extend(d["quotes_extracted"])
                for k, v in d.items():
                    if k not in ("replies_to_stage", "quotes_extracted"):
                        extra[k] = v
            final_obj = {**extra, "replies_to_stage": replies, "quotes_extracted": quotes}
        else:
            final_obj = parsed_list[-1]

        json_target.parent.mkdir(parents=True, exist_ok=True)
        prev_note = ""
        if json_target.exists() and json_target.stat().st_size > 0:
            prev_path = json_target.with_name(json_target.stem + ".prev" + json_target.suffix)
            shutil.copy2(json_target, prev_path)
            prev_note = f"; backup -> {prev_path.name}"

        serialized = json.dumps(final_obj, indent=2, ensure_ascii=False) + "\n"
        tmp_p = json_target.with_suffix(json_target.suffix + ".tmp")
        tmp_p.write_text(serialized, encoding="utf-8")
        tmp_p.replace(json_target)

        if isinstance(final_obj, dict):
            n_rep = len(final_obj.get("replies_to_stage", []) or [])
            n_quo = len(final_obj.get("quotes_extracted", []) or [])
            summary = f"{n_rep} reply draft(s), {n_quo} quote update(s)"
        else:
            summary = f"{len(final_obj)} item(s)"

        print(
            f"  + Overwrote [JSON] from {source_label} -> "
            f"{self.paths.format_rel(json_target)} ({summary}{prev_note})"
        )
        return True
