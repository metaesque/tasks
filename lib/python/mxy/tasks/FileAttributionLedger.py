"""Persistent per-file writer attribution ledger and monotonic run sequence store."""

from __future__ import annotations

import datetime
import hashlib
import json
import threading
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, MutableMapping, Optional, Sequence, Tuple

from mxy.core import workspace  # AtomicFileWriter
from .WorkspacePaths import WorkspacePaths


class FileAttributionLedger:
    """Tracks file writer provenance, monotonic seq counters, and 409 fast-forwards."""

    SCHEMA_VERSION = 1
    LEDGER_FILENAME = "file_attributions.json"
    WRITER_SPRINT_INGEST = "sprint_ingest"
    WRITER_AUTO_INDEXER = "auto_indexer"
    WRITER_SYNC_VENDOR = "sync_vendor"
    WRITER_SYNC_PROMPTS = "sync_prompts"
    WRITER_SEMVER_AUTOBUMP = "semver_autobump"
    SAFE_FAST_FORWARD_WRITERS = frozenset(
        {
            WRITER_AUTO_INDEXER,
            WRITER_SYNC_VENDOR,
            WRITER_SYNC_PROMPTS,
            WRITER_SEMVER_AUTOBUMP,
        }
    )
    GENERATED_ROOT_DOCS = frozenset(
        {"WORKSPACE_CLI.md", "WORKSPACE_INTERFACE.md", "WORKSPACE_INVENTORY.md"}
    )
    GENERATED_PROJECT_DOC_LEAVES = frozenset(
        {"CLI.md", "INTERFACE.md", "INVENTORY.md"}
    )
    _LOCK = threading.RLock()
    _MEM_COUNTERS: Dict[str, Tuple[int, int]] = {}

    def __init__(
        self,
        paths: WorkspacePaths,
        ledger_path: Optional[Path] = None,
        clock_fn: Optional[Callable[[], str]] = None,
    ) -> None:
        """Bind WorkspacePaths, optional explicit ledger_path, and UTC clock seam."""
        self.paths: WorkspacePaths = paths
        self.ledger_path: Path = (
            Path(ledger_path).expanduser().resolve()
            if ledger_path is not None
            else (self.paths.projects_root / "tasks" / "data" / self.LEDGER_FILENAME)
        )
        self._clock_fn = clock_fn or self._utc_now_iso

    @staticmethod
    def _utc_now_iso() -> str:
        """Return current UTC timestamp formatted as YYYY-MM-DDTHH:MM:SSZ."""
        return datetime.datetime.now(datetime.timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )

    @staticmethod
    def _normalize_rel(raw_rel: Any) -> str:
        """Normalize a workspace-relative path to clean POSIX forward slashes."""
        clean = str(raw_rel or "").strip().replace("\\", "/")
        while clean.startswith("./"):
            clean = clean[2:]
        return clean.lstrip("/")

    @staticmethod
    def compute_sha256(text: str) -> str:
        """Compute full 64-hex SHA-256 digest over LF-normalized UTF-8 text."""
        norm = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
        return hashlib.sha256(norm.encode("utf-8")).hexdigest()

    def compute_file_sha256(self, rel_path: str) -> Optional[str]:
        """Compute 64-hex LF-normalized SHA-256 of workspace file, or None."""
        norm_rel = self._normalize_rel(rel_path)
        if not norm_rel:
            return None
        target_p, err = self.paths.resolve_safe_file_target(norm_rel)
        if err is not None or target_p is None or not target_p.is_file():
            return None
        try:
            raw = target_p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None
        return self.compute_sha256(raw)

    @classmethod
    def is_generated_doc_path(cls, rel_path: str) -> bool:
        """Return True if rel_path is an auto-generated CLI/INTERFACE/INVENTORY doc."""
        norm = cls._normalize_rel(rel_path)
        if not norm:
            return False
        if norm in cls.GENERATED_ROOT_DOCS:
            return True
        parts = norm.split("/")
        return (
            len(parts) == 3
            and parts[0] not in ("", ".", "..")
            and parts[1] == "docs"
            and parts[2] in cls.GENERATED_PROJECT_DOC_LEAVES
        )

    @classmethod
    def filter_generated_doc_blocks(
        cls, blocks: MutableMapping[str, Any], strip_in_place: bool = True
    ) -> List[str]:
        """Collect and optionally strip auto-generated index docs from Mode B blocks."""
        matched: List[str] = []
        for channel in ("FILE", "FILE_PART", "PATCH", "APPEND"):
            entries = blocks.get(channel)
            if not isinstance(entries, list) or not entries:
                continue
            kept: List[Any] = []
            for item in entries:
                raw_rel = (
                    item[0]
                    if isinstance(item, (tuple, list)) and item
                    else (item.get("rel_path") if isinstance(item, Mapping) else "")
                )
                norm_rel = cls._normalize_rel(raw_rel)
                if cls.is_generated_doc_path(norm_rel):
                    if norm_rel not in matched:
                        matched.append(norm_rel)
                    if not strip_in_place:
                        kept.append(item)
                else:
                    kept.append(item)
            if strip_in_place:
                blocks[channel] = kept
        return matched

    def _empty_payload(self) -> Dict[str, Any]:
        """Build clean default ledger dictionary."""
        mem_ing, mem_test = self._MEM_COUNTERS.get(str(self.ledger_path), (0, 0))
        return {
            "schema_version": self.SCHEMA_VERSION,
            "ingest_seq": mem_ing,
            "test_run_id": mem_test,
            "files": {},
        }

    def load(self) -> Dict[str, Any]:
        """Load tasks/data/file_attributions.json or return empty default state."""
        with self._LOCK:
            base = self._empty_payload()
            if not self.ledger_path.is_file():
                return base
            try:
                loaded = json.loads(self.ledger_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return base
            if not isinstance(loaded, dict):
                return base
            ing_seq = max(base["ingest_seq"], int(loaded.get("ingest_seq") or 0))
            test_id = max(base["test_run_id"], int(loaded.get("test_run_id") or 0))
            self._MEM_COUNTERS[str(self.ledger_path)] = (ing_seq, test_id)
            raw_files = loaded.get("files")
            files_map = dict(raw_files) if isinstance(raw_files, Mapping) else {}
            return {
                "schema_version": self.SCHEMA_VERSION,
                "ingest_seq": ing_seq,
                "test_run_id": test_id,
                "files": files_map,
            }

    def _save(self, payload: Dict[str, Any]) -> None:
        """Persist ledger payload atomically and update in-memory counter floor."""
        key = str(self.ledger_path)
        ing_seq = max(0, int(payload.get("ingest_seq") or 0))
        test_id = max(0, int(payload.get("test_run_id") or 0))
        self._MEM_COUNTERS[key] = (ing_seq, test_id)
        payload["schema_version"] = self.SCHEMA_VERSION
        payload["ingest_seq"] = ing_seq
        payload["test_run_id"] = test_id
        self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
        workspace.AtomicFileWriter.writeJsonAtomic(
            self.ledger_path, payload, indent=2
        )

    def get_attribution(self, rel_path: str) -> Optional[Dict[str, Any]]:
        """Return persisted attribution record for rel_path, or None if untracked."""
        norm_rel = self._normalize_rel(rel_path)
        if not norm_rel:
            return None
        rec = self.load()["files"].get(norm_rel)
        return dict(rec) if isinstance(rec, Mapping) else None

    def list_sprint_paths(self, sprint_id: str) -> List[str]:
        """Return sorted workspace-relative paths attributed to sprint_id."""
        clean_sid = str(sprint_id or "").strip()
        if not clean_sid:
            return []
        files_map = self.load().get("files") or {}
        matched = [
            self._normalize_rel(rel)
            for rel, rec in files_map.items()
            if isinstance(rec, Mapping)
            and str(rec.get("sprint_id") or "").strip() == clean_sid
            and self._normalize_rel(rel)
        ]
        return sorted(set(matched))

    def record_writes(
        self,
        rel_paths: Sequence[str],
        writer_kind: str = WRITER_SPRINT_INGEST,
        sprint_id: Optional[str] = None,
        chat_scope: Optional[str] = None,
        batch_id: Optional[str] = None,
        turn: Optional[Any] = None,
        pre_sha_by_rel: Optional[Mapping[str, Optional[str]]] = None,
        updated_at: Optional[str] = None,
    ) -> Dict[str, Dict[str, Any]]:
        """Persist writer provenance entries for committed workspace-relative paths."""
        clean_writer = str(writer_kind or self.WRITER_SPRINT_INGEST).strip()
        clean_sid = str(sprint_id).strip() if sprint_id else None
        clean_scope = str(chat_scope).strip() if chat_scope else None
        clean_bid = str(batch_id).strip() if batch_id else None
        turn_int: Optional[int] = None
        if turn is not None and str(turn).strip() != "":
            try:
                parsed_t = int(turn)
                turn_int = parsed_t if parsed_t > 0 else None
            except (TypeError, ValueError):
                turn_int = None
        stamp = str(updated_at or self._clock_fn())
        recorded: Dict[str, Dict[str, Any]] = {}
        with self._LOCK:
            data = self.load()
            files_map: Dict[str, Any] = data["files"]
            for raw_rel in rel_paths or ():
                norm_rel = self._normalize_rel(raw_rel)
                if not norm_rel:
                    continue
                cur_sha = self.compute_file_sha256(norm_rel)
                if not cur_sha:
                    continue
                prior = files_map.get(norm_rel)
                prior_sha = (
                    str(prior.get("sha256") or "").strip().lower() or None
                    if isinstance(prior, Mapping)
                    else None
                )
                if pre_sha_by_rel is not None and norm_rel in pre_sha_by_rel:
                    cand_prev = pre_sha_by_rel.get(norm_rel)
                    prev_sha = (
                        str(cand_prev).strip().lower()
                        if cand_prev and str(cand_prev).strip()
                        else None
                    )
                    if prev_sha == cur_sha and isinstance(prior, Mapping):
                        prev_sha = prior.get("prev_sha256")
                elif prior_sha and prior_sha != cur_sha:
                    prev_sha = prior_sha
                else:
                    prev_sha = (
                        prior.get("prev_sha256") if isinstance(prior, Mapping) else None
                    )
                entry: Dict[str, Any] = {
                    "sha256": cur_sha,
                    "prev_sha256": prev_sha,
                    "writer_kind": clean_writer,
                    "sprint_id": clean_sid,
                    "chat_scope": clean_scope,
                    "batch_id": clean_bid,
                    "turn": turn_int,
                    "updated_at": stamp,
                }
                files_map[norm_rel] = entry
                recorded[norm_rel] = dict(entry)
            if recorded:
                self._save(data)
        return recorded

    def next_ingest_seq(self) -> int:
        """Atomically increment and persist monotonic ingest_seq counter."""
        with self._LOCK:
            data = self.load()
            nxt = int(data.get("ingest_seq") or 0) + 1
            data["ingest_seq"] = nxt
            self._save(data)
            return nxt

    def next_test_run_id(self) -> Tuple[int, int]:
        """Atomically increment test_run_id and return (test_run_id, ingest_seq)."""
        with self._LOCK:
            data = self.load()
            nxt_test = int(data.get("test_run_id") or 0) + 1
            ing_seq = int(data.get("ingest_seq") or 0)
            data["test_run_id"] = nxt_test
            self._save(data)
            return nxt_test, ing_seq

    @staticmethod
    def _sha_matches(attr_sha: Optional[str], target_sha: Optional[str]) -> bool:
        """Return True when 64-hex or >=12-hex SHA-256 digests match."""
        a = str(attr_sha or "").strip().lower()
        b = str(target_sha or "").strip().lower()
        if not a or not b:
            return False
        if a == b:
            return True
        short, long_s = (a, b) if len(a) <= len(b) else (b, a)
        return len(short) >= 12 and long_s.startswith(short)

    def can_fast_forward_digest(
        self,
        rel_path: str,
        disk_sha: Optional[str] = None,
        active_sprint_id: Optional[str] = None,
        exclude_batch_id: Optional[str] = None,
    ) -> Tuple[bool, Optional[Dict[str, Any]]]:
        """Return (can_fast_forward, attribution) for disk_sha on rel_path."""
        norm_rel = self._normalize_rel(rel_path)
        attr = self.get_attribution(norm_rel)
        eff_sha = (
            str(disk_sha).strip().lower()
            if disk_sha
            else (self.compute_file_sha256(norm_rel) or "")
        )
        if not attr or not eff_sha or not self._sha_matches(attr.get("sha256"), eff_sha):
            return False, attr
        w_kind = str(attr.get("writer_kind") or "").strip()
        if w_kind in self.SAFE_FAST_FORWARD_WRITERS:
            return True, attr
        clean_sid = str(active_sprint_id or "").strip()
        if clean_sid and str(attr.get("sprint_id") or "").strip() == clean_sid:
            if exclude_batch_id and str(attr.get("batch_id") or "").strip() == str(
                exclude_batch_id
            ).strip():
                return False, attr
            return True, attr
        return False, attr

    def fast_forward_digests(
        self,
        digests_map: Mapping[str, Optional[str]],
        sprint_id: Optional[str] = None,
        candidate_rels: Optional[Sequence[str]] = None,
        exclude_batch_id: Optional[str] = None,
        preserve_prefix_len: bool = False,
    ) -> Tuple[Dict[str, Optional[str]], List[str]]:
        """Auto-fast-forward baseline_digests or base_hashes for safe writers."""
        updated: Dict[str, Optional[str]] = dict(digests_map or {})
        fast_forwarded: List[str] = []
        keys = (
            [self._normalize_rel(r) for r in candidate_rels]
            if candidate_rels is not None
            else list(updated.keys())
        )
        for norm_rel in keys:
            if not norm_rel or norm_rel not in updated:
                continue
            live_sha = self.compute_file_sha256(norm_rel)
            if not live_sha:
                continue
            cur_base = updated.get(norm_rel)
            if cur_base and self._sha_matches(live_sha, cur_base):
                continue
            ok_ff, _attr = self.can_fast_forward_digest(
                norm_rel,
                disk_sha=live_sha,
                active_sprint_id=sprint_id,
                exclude_batch_id=exclude_batch_id,
            )
            if not ok_ff:
                continue
            if preserve_prefix_len and isinstance(cur_base, str) and 12 <= len(cur_base.strip()) < 64:
                updated[norm_rel] = live_sha[: len(cur_base.strip())]
            else:
                updated[norm_rel] = live_sha
            fast_forwarded.append(norm_rel)
        return updated, fast_forwarded

    def format_conflict_provenance(
        self, rel_path: str, disk_sha: Optional[str] = None
    ) -> str:
        """Format exact writer provenance string for a 409 hash conflict."""
        norm_rel = self._normalize_rel(rel_path)
        live_sha = (
            str(disk_sha).strip().lower()
            if disk_sha
            else (self.compute_file_sha256(norm_rel) or "")
        )
        attr = self.get_attribution(norm_rel)
        if attr and (not live_sha or self._sha_matches(attr.get("sha256"), live_sha)):
            parts = [f"writer={attr.get('writer_kind') or 'unknown'}"]
            for key, label in (
                ("sprint_id", "sprint"),
                ("batch_id", "batch"),
                ("chat_scope", "scope"),
                ("turn", "turn"),
                ("updated_at", "at"),
            ):
                val = attr.get(key)
                if val is not None and str(val).strip() != "":
                    parts.append(f"{label}={val}")
            sha12 = str(attr.get("sha256") or live_sha)[:12]
            if sha12:
                parts.append(f"sha256={sha12}")
            return " ".join(parts)
        if attr and live_sha:
            prev_w = attr.get("writer_kind") or "unknown"
            prev_s = str(attr.get("sha256") or "")[:12]
            return (
                f"writer=external_untracked sha256={live_sha[:12]} "
                f"(drifted since writer={prev_w} sha256={prev_s})"
            )
        return (
            f"writer=external_untracked sha256={live_sha[:12]}"
            if live_sha
            else "writer=external_untracked"
        )

    def enrich_conflicts(
        self, conflicts: Sequence[Mapping[str, Any]]
    ) -> List[Dict[str, Any]]:
        """Attach attribution metadata and writer_provenance strings to 409 items."""
        enriched: List[Dict[str, Any]] = []
        for raw in conflicts or ():
            item = dict(raw)
            rel = self._normalize_rel(item.get("rel_path") or item.get("path") or "")
            disk_sha = (
                item.get("actual_sha256")
                or item.get("disk_sha256")
                or item.get("actual_sha12")
                or item.get("disk_sha12")
            )
            prov = self.format_conflict_provenance(rel, disk_sha=disk_sha)
            attr = self.get_attribution(rel)
            eff_sha = str(disk_sha or self.compute_file_sha256(rel) or "").strip().lower()
            matched_attr = (
                attr
                if (attr and (not eff_sha or self._sha_matches(attr.get("sha256"), eff_sha)))
                else None
            )
            item["writer_provenance"] = prov
            item["attribution"] = matched_attr
            for msg_key in ("message", "detail"):
                if isinstance(item.get(msg_key), str) and "writer=" not in item[msg_key]:
                    item[msg_key] = f"{item[msg_key]} [{prov}]"
            enriched.append(item)
        return enriched
