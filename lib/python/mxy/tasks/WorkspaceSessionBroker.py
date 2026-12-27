"""Headless multi-session Read/Write working-set broker and compaction evidence gate."""

import hashlib
import json
import threading
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

from mxy.core.workspace.AtomicFileWriter import AtomicFileWriter
from .SessionClaimLedger import SessionClaimLedger
from mxy.tasks.GitThreeWayMerger import GitThreeWayMerger
from mxy.tasks.PatchFormatRegistry import PatchFormatRegistry
from mxy.tasks.SprintStateLedger import SprintStateLedger
from mxy.tasks.SymbolPatchApplier import SymbolPatchApplier
from mxy.tasks.WorkspacePaths import WorkspacePaths


class WorkspaceSessionBroker:
    """Tracks headless per-session Read/Write sets, symbol SHA-256s, and compaction gates."""

    SCHEMA_VERSION = 1
    ANCHOR_PACK_MAX_BYTES = 20480
    SPRINT_SUMMARY_MAX_BYTES = 4096

    def __init__(self, paths: WorkspacePaths) -> None:
        """Bind paths, lock, patch registry, merger, claims, and symbol index."""
        self.paths = paths
        self.patch_registry = PatchFormatRegistry()
        self.merger = GitThreeWayMerger(paths, patch_registry=self.patch_registry)
        self._claims = SessionClaimLedger(paths)
        self._lock = threading.RLock()
        self._sessions: Dict[str, Dict[str, Any]] = {}
        self._broker_version: int = 1
        self._vendor_map_cache: Optional[Tuple[int, Dict[str, List[str]]]] = None
        self._symbol_index: Dict[str, Dict[str, Any]] = self._load_symbol_index()

    @staticmethod
    def normalize_session_id(
        session_id: Optional[str] = None,
        tab_id: Optional[Any] = None,
        default_session: str = "cli:local",
    ) -> str:
        """Normalize transport-agnostic session_id across gemx, openclaw, farm, and cli."""
        return SprintStateLedger.normalize_session_id(
            session_id=session_id, tab_id=tab_id, default_session=default_session
        )

    @staticmethod
    def compute_sha256_text(text: str) -> str:
        """Compute full 64-character lowercase hex SHA-256 of LF-normalized UTF-8 text."""
        norm = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
        return hashlib.sha256(norm.encode("utf-8")).hexdigest()

    def _load_symbol_index(self) -> Dict[str, Dict[str, Any]]:
        """Load persisted per-file and per-symbol SHA-256 index from symbol_index.json."""
        idx_path = self.paths.symbol_index_path
        if not idx_path.is_file():
            return {}
        try:
            loaded = json.loads(idx_path.read_text(encoding="utf-8"))
        except Exception:
            return {}
        files_map = loaded.get("files") if isinstance(loaded, dict) else None
        if not isinstance(files_map, dict):
            return {}
        out: Dict[str, Dict[str, Any]] = {}
        for rel_k, entry in files_map.items():
            if isinstance(rel_k, str) and isinstance(entry, dict):
                out[rel_k] = entry
        return out

    def _persist_symbol_index_locked(self) -> None:
        """Persist in-memory symbol SHA-256 sidecar atomically to tasks/data/symbol_index.json."""
        idx_path = self.paths.symbol_index_path
        idx_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema_version": self.SCHEMA_VERSION,
            "updated_at": round(time.time(), 3),
            "files": dict(sorted(self._symbol_index.items())),
        }
        AtomicFileWriter.write_json_atomic(idx_path, payload, indent=2)

    def _load_vendor_expansion_map(self) -> Dict[str, List[str]]:
        """Load core/data/vendor_targets.json and map upstream common JS paths to copies."""
        cfg_path = self.paths.projects_root / "core" / "data" / "vendor_targets.json"
        if not cfg_path.is_file():
            return {}
        try:
            mtime_ns = cfg_path.stat().st_mtime_ns
            if self._vendor_map_cache and self._vendor_map_cache[0] == mtime_ns:
                return self._vendor_map_cache[1]
            raw = json.loads(cfg_path.read_text(encoding="utf-8"))
        except Exception:
            return {}

        src_dir = str(raw.get("sourceDir") or "").strip().strip("/")
        targets = raw.get("targets")
        if not src_dir or not isinstance(targets, list):
            return {}

        mapping: Dict[str, List[str]] = {}
        for tgt in targets:
            if not isinstance(tgt, dict):
                continue
            dest_dir = str(tgt.get("destDir") or "").strip().strip("/")
            modules = tgt.get("modules")
            if not dest_dir or not isinstance(modules, list):
                continue
            for mod in modules:
                mod_clean = str(mod or "").strip().lstrip("/")
                if not mod_clean:
                    continue
                up_rel = f"{src_dir}/{mod_clean}"
                dest_rel = f"{dest_dir}/{mod_clean}"
                mapping.setdefault(up_rel, []).append(dest_rel)

        self._vendor_map_cache = (mtime_ns, mapping)
        return mapping

    def expand_write_targets(self, rel_paths: Iterable[str]) -> List[str]:
        """Expand workspace-relative write paths to include synced @mxy/core copies."""
        v_map = self._load_vendor_expansion_map()
        expanded: List[str] = []
        seen: Set[str] = set()
        for raw_p in rel_paths:
            clean = str(raw_p or "").split("#", 1)[0].strip().lstrip("./")
            if not clean:
                continue
            resolved, err = self.paths.resolve_safe_file_target(clean)
            norm_rel = self.paths.format_rel(resolved) if (err is None and resolved) else clean
            for item in [norm_rel] + v_map.get(norm_rel, []):
                if item not in seen:
                    seen.add(item)
                    expanded.append(item)
        return expanded

    def refresh_file_symbols(
        self, rel_path: str, content_override: Optional[str] = None, persist: bool = True
    ) -> Optional[Dict[str, Any]]:
        """Compute or reuse cached file + per-symbol/section SHA-256 digests and cache BASE text."""
        target_p, err = self.paths.resolve_safe_file_target(rel_path)
        if err is not None or target_p is None or not target_p.is_file():
            return None
        norm_rel = self.paths.format_rel(target_p)
        try:
            st = target_p.stat()
            mtime_ns, size_bytes = int(st.st_mtime_ns), int(st.st_size)
        except OSError:
            return None

        with self._lock:
            cached = self._symbol_index.get(norm_rel)
            if (
                content_override is None
                and isinstance(cached, dict)
                and cached.get("mtime_ns") == mtime_ns
                and cached.get("size_bytes") == size_bytes
                and isinstance(cached.get("file_sha256"), str)
            ):
                c_sha = cached["file_sha256"]
                if not self.merger.has_cached_sha(c_sha):
                    try:
                        self.merger.cache_base_text(
                            norm_rel, target_p.read_text(encoding="utf-8", errors="replace"), sha256_hex=c_sha
                        )
                    except OSError:
                        pass
                return dict(cached)

        try:
            raw_text = (
                content_override
                if content_override is not None
                else target_p.read_text(encoding="utf-8", errors="replace")
            )
        except OSError:
            return None

        file_sha = self.compute_sha256_text(raw_text)
        self.merger.cache_base_text(norm_rel, raw_text, sha256_hex=file_sha)
        record = {
            "file_sha256": file_sha,
            "mtime_ns": mtime_ns,
            "size_bytes": size_bytes,
            "symbols": self.patch_registry.compute_unit_digests(raw_text, target_p),
        }
        with self._lock:
            self._symbol_index[norm_rel] = record
            if persist:
                self._persist_symbol_index_locked()
        return dict(record)

    def _ensure_session_locked(
        self,
        session_id: Optional[str] = None,
        tab_id: Optional[Any] = None,
        chat_scope: Optional[str] = None,
        sprint_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Return or initialize mutable working-set entry for normalized session_id."""
        norm_id = self.normalize_session_id(session_id=session_id, tab_id=tab_id)
        client_kind = norm_id.split(":", 1)[0] if ":" in norm_id else "cli"
        now = round(time.time(), 3)
        entry = self._sessions.get(norm_id)
        if entry is None:
            entry = {
                "session_id": norm_id, "client_kind": client_kind, "tab_id": tab_id,
                "chat_scope": str(chat_scope).strip() if chat_scope else None,
                "sprint_id": str(sprint_id).strip() if sprint_id else None,
                "batch_id": None, "turn_count": 0, "compacted": False,
                "compaction_epoch": 0, "compacted_at_turn": None, "read_set": {},
                "planned_writes": set(), "in_flight_writes": set(),
                "stale_files": set(), "updated_at": now,
            }
            self._sessions[norm_id] = entry
        else:
            if tab_id is not None and not isinstance(tab_id, bool):
                entry["tab_id"] = tab_id
            if chat_scope:
                entry["chat_scope"] = str(chat_scope).strip()
            if sprint_id:
                entry["sprint_id"] = str(sprint_id).strip()
            entry["updated_at"] = now
        return entry

    def sync_session(
        self,
        session_id: Optional[str] = None,
        tab_id: Optional[Any] = None,
        chat_scope: Optional[str] = None,
        sprint_id: Optional[str] = None,
        turn_count: Optional[int] = None,
        compacted: Optional[bool] = None,
        compacted_at_turn: Optional[int] = None,
        read_files: Optional[Sequence[str]] = None,
        planned_writes: Optional[Sequence[str]] = None,
        in_flight_writes: Optional[Sequence[str]] = None,
        batch_id: Optional[str] = None,
        batch_status: Optional[str] = None,
        line_claims: Optional[Mapping[str, Sequence[Tuple[int, int]]]] = None,
    ) -> Dict[str, Any]:
        """Sync session compaction, batch claims, reads, and planned writes."""
        expanded_claims = (
            {
                exp_r: list(rngs or ())
                for raw_r, rngs in line_claims.items()
                for exp_r in self.expand_write_targets([raw_r])
            }
            if line_claims
            else None
        )
        with self._lock:
            sess = self._ensure_session_locked(session_id, tab_id, chat_scope, sprint_id)
            changed = False
            if isinstance(turn_count, int) and turn_count >= 0:
                sess["turn_count"] = turn_count
            if compacted is True:
                prev_turn = sess.get("compacted_at_turn")
                if not sess["compacted"] or (
                    isinstance(compacted_at_turn, int)
                    and prev_turn is not None
                    and compacted_at_turn > prev_turn
                ):
                    sess["compaction_epoch"] += 1
                    changed = True
                sess["compacted"] = True
                if isinstance(compacted_at_turn, int):
                    sess["compacted_at_turn"] = compacted_at_turn
            elif compacted is False:
                changed = changed or bool(
                    sess["compacted"] or sess.get("compacted_at_turn") is not None
                )
                sess["compacted"], sess["compacted_at_turn"] = False, None
            changed = (
                self._claims.syncClaims(
                    sess, expanded_claims, batch_id, batch_status, self._sessions
                )
                or changed
            )
            if planned_writes is not None:
                sess["planned_writes"] = set(self.expand_write_targets(planned_writes))
                changed = True
            if in_flight_writes is not None:
                sess["in_flight_writes"] = set(self.expand_write_targets(in_flight_writes))
                changed = True
            if changed:
                self._broker_version += 1
            norm_id = sess["session_id"]
            planned_snapshot = sorted(sess["planned_writes"]) if planned_writes is not None else []
        if planned_snapshot:
            self.merger.cache_files(planned_snapshot, source_route="/session/sync")
        if read_files:
            self.record_reads(norm_id, read_files)
        return self.get_session_snapshot(norm_id)

    def record_reads(
        self,
        session_id: Optional[str],
        read_specs: Sequence[str],
        tab_id: Optional[Any] = None,
        chat_scope: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Record full-file or #Symbol/#Section reads against live digests."""
        norm_id = self.normalize_session_id(session_id=session_id, tab_id=tab_id)
        parsed_specs: List[Tuple[str, Optional[str], Dict[str, Any]]] = []
        for raw_spec in read_specs or []:
            tok = str(raw_spec or "").strip()
            if not tok:
                continue
            rel_part, sym_part = (tok.split("#", 1) + [None])[:2] if "#" in tok else (tok, None)
            idx_rec = self.refresh_file_symbols(rel_part.strip(), persist=False)
            target_p, _ = self.paths.resolve_safe_file_target(rel_part.strip()) if idx_rec else (None, None)
            if idx_rec is None or target_p is None:
                continue
            norm_rel = self.paths.format_rel(target_p)
            clean_sym = sym_part.strip() if sym_part else None
            if clean_sym and self.patch_registry.markdown_applier.supports_path(target_p):
                canon_sym, _ = self.patch_registry.markdown_applier.canonicalize_section_spec(clean_sym)
                clean_sym = canon_sym or clean_sym
            parsed_specs.append((norm_rel, clean_sym, idx_rec))

        with self._lock:
            if parsed_specs:
                self._persist_symbol_index_locked()
            sess = self._ensure_session_locked(norm_id, tab_id=tab_id, chat_scope=chat_scope)
            epoch, turn_num, now = int(sess["compaction_epoch"]), int(sess["turn_count"]), round(time.time(), 3)
            for norm_rel, sym_name, idx_rec in parsed_specs:
                prev = sess["read_set"].get(norm_rel)
                same_ep = isinstance(prev, dict) and int(prev.get("read_at_epoch", -1)) == epoch
                read_syms: Set[str] = set(prev.get("read_symbols") or ()) if (same_ep and prev) else set()
                full_read = bool(prev.get("full_file_read")) if (same_ep and prev) else False
                sym_map: Dict[str, str] = dict(prev.get("symbol_digests") or {}) if (same_ep and prev) else {}
                live_syms = idx_rec.get("symbols") or {}
                if sym_name:
                    read_syms.add(sym_name)
                    if sym_name in live_syms:
                        sym_map[sym_name] = live_syms[sym_name]
                else:
                    full_read = True
                    sym_map.update(live_syms)
                    read_syms.update(live_syms.keys())
                sess["read_set"][norm_rel] = {
                    "file_sha256": idx_rec["file_sha256"], "sha256_12": idx_rec["file_sha256"][:12],
                    "symbol_digests": sym_map, "read_symbols": sorted(read_syms),
                    "full_file_read": full_read, "read_at_epoch": epoch,
                    "read_at_turn": turn_num, "updated_at": now,
                }
                sess["stale_files"].discard(norm_rel)
            self._broker_version += 1
        return self.get_session_snapshot(norm_id)

    def _check_patch_entry_conflict(
        self,
        norm_rel: str,
        target_path: Path,
        raw_patch_body: str,
        sess_read: Optional[Mapping[str, Any]],
        expected_file_sha: str,
        symbol_base_hashes: Mapping[str, str],
    ) -> List[Dict[str, Any]]:
        """Verify commuting per-symbol or per-section digests for one [PATCH]."""
        idx_rec = self.refresh_file_symbols(norm_rel, persist=False)
        if idx_rec is None:
            return []
        live_file_sha = str(idx_rec["file_sha256"])
        if expected_file_sha and live_file_sha.startswith(expected_file_sha):
            return []
        units, u_err = self.patch_registry.extract_patched_units(target_path, raw_patch_body)
        if units is None and u_err is None:
            if expected_file_sha and not live_file_sha.startswith(expected_file_sha):
                return [{"rel_path": norm_rel, "kind": "file_conflict", "expected_sha12": expected_file_sha[:12], "disk_sha12": live_file_sha[:12]}]
            return []
        if u_err is not None or not units:
            return []

        live_syms = idx_rec.get("symbols") or {}
        read_syms = (sess_read.get("symbol_digests") or {}) if isinstance(sess_read, Mapping) else {}
        conflicts: List[Dict[str, Any]] = []
        checked_any_unit = False
        for _op, unit_name in units:
            spec_key = f"{norm_rel}#{unit_name}"
            exp_sym_sha = str(symbol_base_hashes.get(spec_key) or read_syms.get(unit_name) or "").strip().lower()
            live_sym_sha = str(live_syms.get(unit_name) or "").strip().lower()
            if exp_sym_sha and live_sym_sha:
                checked_any_unit = True
                if not live_sym_sha.startswith(exp_sym_sha):
                    conflicts.append({"rel_path": norm_rel, "symbol": unit_name, "kind": "symbol_conflict", "expected_sha12": exp_sym_sha[:12], "disk_sha12": live_sym_sha[:12]})
            elif exp_sym_sha and not live_sym_sha:
                checked_any_unit = True
                conflicts.append({"rel_path": norm_rel, "symbol": unit_name, "kind": "symbol_deleted_conflict", "expected_sha12": exp_sym_sha[:12], "disk_sha12": "missing"})
        if not checked_any_unit and expected_file_sha and not live_file_sha.startswith(expected_file_sha):
            conflicts.append({"rel_path": norm_rel, "kind": "file_conflict", "expected_sha12": expected_file_sha[:12], "disk_sha12": live_file_sha[:12]})
        return conflicts

    def cache_served_files(
        self,
        rel_paths: Sequence[str],
        content_by_rel: Optional[Mapping[str, str]] = None,
        source_route: str = "/pack",
    ) -> Dict[str, str]:
        """Cache served BASE file texts by SHA-256 across /pack, /read-files, and /workspace-files."""
        return self.merger.cache_files(rel_paths, content_by_rel=content_by_rel, source_route=source_route)

    def record_batch_checkpoint(
        self,
        sprint_id: str,
        batch_id: str,
        written_files: Sequence[str] = (),
        message: str = "",
        chat_scope: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Record a green-batch checkpoint and clear completed batch claims."""
        self.clear_batch_claims(sprint_id, chat_scope=chat_scope, batch_id=batch_id)
        return self.merger.record_checkpoint(sprint_id, batch_id, written_files=written_files, message=message)

    def clear_batch_claims(
        self,
        sprint_id: Optional[str],
        chat_scope: Optional[str] = None,
        batch_id: Optional[str] = None,
    ) -> int:
        """Clear or commute prior-batch claims owned by (sprint_id, chat_scope)."""
        with self._lock:
            cleared = self._claims.clearClaims(
                sprint_id, chat_scope, batch_id, sessions=self._sessions
            )
            if cleared > 0:
                self._broker_version += 1
            return cleared

    def check_write_conflicts(
        self,
        session_id: Optional[str] = None,
        file_entries: Sequence[Tuple[str, Path, str]] = (),
        patch_entries: Sequence[Tuple[str, Path, str]] = (),
        base_hashes: Optional[Mapping[str, str]] = None,
        symbol_base_hashes: Optional[Mapping[str, str]] = None,
    ) -> List[Dict[str, Any]]:
        """Check commuting SHA-256s, line claims, and 3-way auto-merge gates."""
        norm_id = self.normalize_session_id(session_id=session_id)
        b_hashes = {str(k).strip().lstrip("./"): str(v).strip().lower() for k, v in (base_hashes or {}).items() if v}
        s_hashes = {str(k).strip().lstrip("./"): str(v).strip().lower() for k, v in (symbol_base_hashes or {}).items() if v}
        sid, c_scope, done_bids, scope_reads = self._claims.commuteDoneScope(
            norm_id, self._sessions, self._symbol_index, self._lock
        )
        with self._lock:
            sess = self._sessions.get(norm_id)
            read_map = dict(sess["read_set"]) if sess else {}

        conflicts: List[Dict[str, Any]] = []
        patch_rels = {self.paths.format_rel(tp) for _r, tp, _b in patch_entries}
        for raw_rel, target_p, incoming_body in file_entries:
            norm_rel = self.paths.format_rel(target_p) if target_p else raw_rel.strip().lstrip("./")
            if norm_rel in patch_rels or not target_p.is_file():
                continue
            conflicts.extend(
                self._claims.checkLineConflicts(norm_id, sid, c_scope, done_bids, norm_rel, [(1, 10**9)])
            )
            read_rec = read_map.get(norm_rel) or scope_reads.get(norm_rel)
            idx_rec = self.refresh_file_symbols(norm_rel, persist=False)
            if idx_rec is None:
                continue
            live_sha = str(idx_rec["file_sha256"])
            scope_sha = str((scope_reads.get(norm_rel) or {}).get("file_sha256") or "")
            exp_sha = (
                live_sha
                if (scope_sha and live_sha.startswith(scope_sha))
                else (b_hashes.get(norm_rel) or (str(read_rec.get("file_sha256") or "") if read_rec else ""))
            )
            if not exp_sha or self.compute_sha256_text(incoming_body) == live_sha or live_sha.startswith(exp_sha):
                continue
            m_res = self.merger.merge_file_write(norm_rel, target_p, incoming_body, exp_sha, stage_result=True)
            if not m_res.get("ok"):
                conflicts.append({
                    "rel_path": norm_rel, "kind": "file_conflict", "status_code": 409,
                    "expected_sha12": exp_sha[:12], "disk_sha12": live_sha[:12],
                    "conflict_count": int(m_res.get("conflict_count") or 1),
                })

        grouped_patches: Dict[str, Tuple[Path, List[str]]] = {}
        for raw_rel, target_p, raw_patch in patch_entries:
            norm_rel = self.paths.format_rel(target_p) if target_p else raw_rel.strip().lstrip("./")
            if target_p.is_file():
                grouped_patches.setdefault(norm_rel, (target_p, []))[1].append(raw_patch)

        for norm_rel, (target_p, p_list) in grouped_patches.items():
            read_rec = scope_reads.get(norm_rel) or read_map.get(norm_rel)
            idx_rec = self.refresh_file_symbols(norm_rel, persist=False)
            live_sha = str(idx_rec["file_sha256"]) if idx_rec else ""
            scope_rec = scope_reads.get(norm_rel)
            commuted = bool(scope_rec and live_sha and live_sha.startswith(str(scope_rec.get("file_sha256") or "")))
            exp_sha = live_sha if commuted else (b_hashes.get(norm_rel) or (str(read_rec.get("file_sha256") or "") if read_rec else ""))
            eff_s_hashes = {k: v for k, v in s_hashes.items() if not (commuted and k.startswith(f"{norm_rel}#"))}
            conflicts.extend(
                self._claims.checkPatchConflicts(
                    norm_id, sid, c_scope, done_bids, norm_rel, target_p, p_list, self.patch_registry
                )
            )
            raw_conflicts: List[Dict[str, Any]] = []
            for raw_patch in p_list:
                raw_conflicts.extend(
                    self._check_patch_entry_conflict(norm_rel, target_p, raw_patch, read_rec, exp_sha, eff_s_hashes)
                )
            if not raw_conflicts:
                continue
            m_res = self.merger.merge_patch_write(norm_rel, target_p, p_list, exp_sha, stage_result=True)
            if not m_res.get("ok"):
                c_cnt = int(m_res.get("conflict_count") or 1)
                conflicts.extend({**c, "status_code": 409, "conflict_count": c_cnt} for c in raw_conflicts)
        return conflicts

    def build_anchor_recovery_pack_spec(
        self,
        session_id: Optional[str] = None,
        touched_rel_paths: Sequence[str] = (),
        missing_slices: Sequence[str] = (),
    ) -> Dict[str, Any]:
        """Build a <= 20 KB Anchor Recovery Pack spec for compacted sessions."""
        norm_id = self.normalize_session_id(session_id=session_id)
        with self._lock:
            sess = self._sessions.get(norm_id) or {}
            sprint_id, chat_scope = sess.get("sprint_id"), sess.get("chat_scope")

        candidates: List[str] = ["AGENTS.md"]
        seen_projs: Set[str] = set()
        for raw_p in list(touched_rel_paths) + [s.split("#", 1)[0] for s in missing_slices]:
            clean = str(raw_p or "").strip().lstrip("./")
            if "/" in clean and clean.split("/", 1)[0] not in seen_projs:
                proj = clean.split("/", 1)[0]
                seen_projs.add(proj)
                candidates.append(f"{proj}/docs/AGENTS.md")

        selected_files: List[str] = []
        used_bytes, budget = 0, self.ANCHOR_PACK_MAX_BYTES - self.SPRINT_SUMMARY_MAX_BYTES
        for cand in candidates:
            target_p, err = self.paths.resolve_safe_file_target(cand)
            if err is None and target_p is not None and target_p.is_file():
                sz, norm_rel = int(target_p.stat().st_size), self.paths.format_rel(target_p)
                if used_bytes + sz <= budget and norm_rel not in selected_files:
                    selected_files.append(norm_rel)
                    used_bytes += sz

        sprint_summary: Optional[Dict[str, Any]] = None
        ledger = SprintStateLedger(self.paths).resolve_active_ledger(sprint_id=sprint_id, session_id=norm_id, chat_scope=chat_scope)
        if isinstance(ledger, dict):
            sprint_summary = {k: ledger.get(k) for k in ("sprint_id", "title", "status", "current_batch_index")}
            sprint_summary["target_projects"] = ledger.get("target_projects") or []
            used_bytes += min(self.SPRINT_SUMMARY_MAX_BYTES, len(json.dumps(sprint_summary).encode("utf-8")))

        return {
            "session_id": norm_id, "anchor_files": selected_files,
            "missing_slices": list(dict.fromkeys(missing_slices)), "active_sprint_summary": sprint_summary,
            "estimated_bytes": min(used_bytes, self.ANCHOR_PACK_MAX_BYTES), "max_bytes": self.ANCHOR_PACK_MAX_BYTES,
        }

    def evaluate_pre_write_evidence_gate(
        self,
        session_id: Optional[str] = None,
        file_entries: Sequence[Tuple[str, Path, str]] = (),
        patch_entries: Sequence[Tuple[str, Path, str]] = (),
        symbol_base_hashes: Optional[Mapping[str, str]] = None,
    ) -> Dict[str, Any]:
        """Block blind post-compaction overwrites or patches lacking post-compaction reads."""
        norm_id = self.normalize_session_id(session_id=session_id)
        s_hashes = {str(k).strip().lstrip("./"): str(v).strip().lower() for k, v in (symbol_base_hashes or {}).items() if v}
        with self._lock:
            sess = self._sessions.get(norm_id)
            if not sess or not sess.get("compacted"):
                return {"allowed": True, "compacted": False, "missing_slices": []}
            epoch = int(sess["compaction_epoch"])
            read_map = dict(sess["read_set"])

        missing: List[str] = []
        touched: List[str] = []
        patch_rels = {self.paths.format_rel(tp) for _r, tp, _b in patch_entries}

        for raw_rel, target_p, _body in file_entries:
            norm_rel = self.paths.format_rel(target_p) if target_p else raw_rel.strip().lstrip("./")
            touched.append(norm_rel)
            if norm_rel in patch_rels or not target_p.is_file():
                continue
            rec = read_map.get(norm_rel)
            if not (rec and int(rec.get("read_at_epoch", -1)) >= epoch and rec.get("full_file_read")):
                missing.append(norm_rel)

        for raw_rel, target_p, raw_patch in patch_entries:
            norm_rel = self.paths.format_rel(target_p) if target_p else raw_rel.strip().lstrip("./")
            touched.append(norm_rel)
            if not target_p.is_file():
                continue
            rec = read_map.get(norm_rel)
            fresh_full = bool(rec and int(rec.get("read_at_epoch", -1)) >= epoch and rec.get("full_file_read"))
            if fresh_full:
                continue
            fresh_syms = set(rec.get("read_symbols") or ()) if (rec and int(rec.get("read_at_epoch", -1)) >= epoch) else set()
            idx_rec = self.refresh_file_symbols(norm_rel, persist=False) or {}
            live_syms = idx_rec.get("symbols") or {}
            units, u_err = self.patch_registry.extract_patched_units(target_p, raw_patch)
            if u_err is not None or not units:
                missing.append(norm_rel)
                continue
            for _op, unit_name in units:
                spec_key = f"{norm_rel}#{unit_name}"
                given_sha = s_hashes.get(spec_key, "")
                live_sha = str(live_syms.get(unit_name) or "")
                has_hash_proof = bool(given_sha and live_sha and live_sha.startswith(given_sha))
                covered_by_read = unit_name in fresh_syms or any(
                    unit_name.startswith(fs + " >> ") for fs in fresh_syms
                )
                if not covered_by_read and not has_hash_proof:
                    missing.append(spec_key if self.patch_registry.supports_slice(target_p) else norm_rel)

        dedup_missing = list(dict.fromkeys(missing))
        if not dedup_missing:
            return {"allowed": True, "compacted": True, "missing_slices": []}

        pack_spec = self.build_anchor_recovery_pack_spec(norm_id, touched, dedup_missing)
        return {
            "allowed": False,
            "compacted": True,
            "error_code": "COMPACTION_STALE_CONTEXT",
            "missing_slices": dedup_missing,
            "recovery_pack": pack_spec,
        }

    def record_committed_writes(
        self,
        written_rels: Sequence[str],
        writer_session_id: Optional[str] = None,
        tab_id: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """Refresh symbol_index.json incrementally for written targets and flag stale peers."""
        t0 = time.perf_counter()
        refreshed: Dict[str, Dict[str, Any]] = {}
        removed_rels: List[str] = []
        dirty_index = False
        for rel_p in self.expand_write_targets(written_rels):
            target_p, err = self.paths.resolve_safe_file_target(rel_p)
            if err is not None or target_p is None:
                continue
            norm_rel = self.paths.format_rel(target_p)
            if not target_p.is_file():
                removed_rels.append(norm_rel)
                continue
            with self._lock:
                prev_entry = self._symbol_index.get(norm_rel)
            rec = self.refresh_file_symbols(norm_rel, persist=False)
            if rec is not None:
                refreshed[norm_rel] = rec
                dirty_index = dirty_index or (prev_entry != rec)

        norm_writer = self.normalize_session_id(session_id=writer_session_id, tab_id=tab_id)
        with self._lock:
            for dead_rel in removed_rels:
                dirty_index = (self._symbol_index.pop(dead_rel, None) is not None) or dirty_index
            if dirty_index or (refreshed and not self.paths.symbol_index_path.is_file()):
                self._persist_symbol_index_locked()
            symbol_index_ms = int(round((time.perf_counter() - t0) * 1000.0))
            writer_sess = self._ensure_session_locked(norm_writer, tab_id=tab_id)
            now, w_epoch, w_turn = round(time.time(), 3), int(writer_sess["compaction_epoch"]), int(writer_sess["turn_count"])
            for rel_p, idx_rec in refreshed.items():
                syms = dict(idx_rec.get("symbols") or {})
                writer_sess["read_set"][rel_p] = {
                    "file_sha256": idx_rec["file_sha256"], "sha256_12": idx_rec["file_sha256"][:12],
                    "symbol_digests": syms, "read_symbols": sorted(syms.keys()), "full_file_read": True,
                    "read_at_epoch": w_epoch, "read_at_turn": w_turn, "updated_at": now,
                }
                writer_sess["in_flight_writes"].discard(rel_p)
                writer_sess["stale_files"].discard(rel_p)
            for peer_id, peer_sess in self._sessions.items():
                if peer_id == norm_writer:
                    continue
                for rel_p, idx_rec in refreshed.items():
                    peer_read = peer_sess["read_set"].get(rel_p)
                    if peer_read and peer_read.get("file_sha256") != idx_rec["file_sha256"]:
                        peer_sess["stale_files"].add(rel_p)
            self._broker_version += 1

        summary = self.get_status_summary(norm_writer)
        summary["symbol_index_ms"] = symbol_index_ms
        summary["refreshed_files"] = list(refreshed.keys())
        return summary

    def remove_session(self, session_id: Optional[str], tab_id: Optional[Any] = None) -> bool:
        """Remove a closed tab or terminated agent session from the in-memory broker."""
        norm_id = self.normalize_session_id(session_id=session_id, tab_id=tab_id)
        with self._lock:
            existed = self._sessions.pop(norm_id, None) is not None
            if existed:
                self._broker_version += 1
            return existed

    def get_session_snapshot(self, session_id: Optional[str]) -> Dict[str, Any]:
        """Return a JSON-serializable working-set summary for session_id."""
        norm_id = self.normalize_session_id(session_id=session_id)
        with self._lock:
            sess = self._sessions.get(norm_id)
            if not sess:
                return {
                    "session_id": norm_id, "exists": False, "broker_version": self._broker_version,
                    "compacted": False, "compacted_at_turn": None, "compaction_epoch": 0,
                    "read_count": 0, "stale_files": [], "planned_writes": [], "in_flight_writes": [],
                }
            return {
                "session_id": norm_id, "exists": True, "client_kind": sess["client_kind"],
                "tab_id": sess["tab_id"], "chat_scope": sess["chat_scope"], "sprint_id": sess["sprint_id"],
                "turn_count": sess["turn_count"], "compacted": sess["compacted"],
                "compacted_at_turn": sess.get("compacted_at_turn"), "compaction_epoch": sess["compaction_epoch"],
                "read_count": len(sess["read_set"]), "read_files": sorted(sess["read_set"].keys()),
                "stale_files": sorted(sess["stale_files"]), "planned_writes": sorted(sess["planned_writes"]),
                "in_flight_writes": sorted(sess["in_flight_writes"]),
                "broker_version": self._broker_version, "updated_at": sess["updated_at"],
            }

    def get_status_summary(self, for_session_id: Optional[str] = None) -> Dict[str, Any]:
        """Return lock-free-friendly summary counters for GET /status."""
        with self._lock:
            sessions_out = {
                sid: {
                    "client_kind": s["client_kind"], "sprint_id": s["sprint_id"],
                    "compacted": s["compacted"], "compaction_epoch": s["compaction_epoch"],
                    "read_count": len(s["read_set"]), "stale_files": sorted(s["stale_files"]),
                    "planned_writes": sorted(s["planned_writes"]), "in_flight_writes": sorted(s["in_flight_writes"]),
                }
                for sid, s in sorted(self._sessions.items())
            }
            norm_req = self.normalize_session_id(for_session_id) if for_session_id else None
            return {
                "broker_version": self._broker_version, "session_count": len(self._sessions),
                "indexed_file_count": len(self._symbol_index), "sessions": sessions_out,
                "caller_session": sessions_out.get(norm_req) if norm_req else None,
            }
