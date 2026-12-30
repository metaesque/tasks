"""Turn-scoped quarantine batch IDs, manifest lifecycle, and pending lookups."""

import datetime
import hashlib
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from .WorkspacePaths import WorkspacePaths


class QuarantineBatchLedger:
    """Manages turn-scoped quarantine_id minting, lifecycle state, and lookups."""

    STATUS_PENDING = "pending"
    STATUS_PROMOTED = "promoted"
    STATUS_SUPERSEDED = "superseded"
    VALID_STATUSES = frozenset(
        {STATUS_PENDING, STATUS_PROMOTED, STATUS_SUPERSEDED}
    )
    BATCHES_DIRNAME = ".batches"
    MANIFEST_FILENAME = "manifest.json"
    NON_SHARD_DIRS = frozenset(
        {
            "files",
            "patch_blocks",
            "json_blocks",
            "rfq_blocks",
            "attach_blocks",
            "sprint_blocks",
            "sprint_update_blocks",
        }
    )
    SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{1,95}$")
    CHAT_ID_RE = re.compile(
        r"(?:^|/)(?:u/\d+/)?app/([a-z0-9_-]{6,64})(?:[/?#]|$)", re.I
    )
    BARE_CHAT_ID_RE = re.compile(r"^[a-z0-9_-]{6,64}$", re.I)

    @classmethod
    def utcNowIso(cls) -> str:
        """Return current UTC timestamp formatted as YYYY-MM-DDTHH:MM:SSZ."""
        return datetime.datetime.now(datetime.timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )

    @classmethod
    def computeCaptureHash(cls, raw_text: str) -> str:
        """Return 64-hex SHA-256 digest of LF-normalized UTF-8 capture text."""
        norm = str(raw_text or "").replace("\r\n", "\n").replace("\r", "\n")
        return hashlib.sha256(norm.encode("utf-8")).hexdigest()

    @classmethod
    def extractChatId(cls, raw_scope_or_id: Any = None) -> str:
        """Extract lowercase Gemini chat_id from URL, /app/ scope, or bare ID."""
        raw = str(raw_scope_or_id or "").strip()
        if not raw:
            return ""
        match = cls.CHAT_ID_RE.search(raw)
        if match:
            return match.group(1).lower()
        if "/" not in raw and cls.BARE_CHAT_ID_RE.match(raw):
            return raw.lower()
        return ""

    @classmethod
    def normalizeTurnIndex(cls, raw_turn: Any = None) -> int:
        """Normalize an optional turn index into a non-negative integer."""
        if raw_turn is None or isinstance(raw_turn, bool):
            return 0
        try:
            val = int(str(raw_turn).strip())
        except (TypeError, ValueError):
            return 0
        return val if val >= 0 else 0

    @classmethod
    def _cleanPrefix(
        cls, scope_id: Optional[str] = None, tab_id: Optional[Any] = None
    ) -> str:
        """Resolve a safe shard prefix from scope_id or tab_id."""
        clean_scope = WorkspacePaths.sanitize_scope_id(scope_id)
        if clean_scope:
            return clean_scope
        if tab_id is not None and not isinstance(tab_id, bool):
            raw_tab = re.sub(r"[^A-Za-z0-9_-]+", "_", str(tab_id).strip())
            raw_tab = raw_tab.strip("_")
            if raw_tab:
                return f"gemx_{raw_tab}"
        return "local"

    @classmethod
    def mintBatchId(
        cls,
        scope_id: Optional[str] = None,
        tab_id: Optional[Any] = None,
        turn_index: Optional[Any] = None,
        raw_text: str = "",
        capture_hash: Optional[str] = None,
    ) -> str:
        """Mint deterministic turn-scoped ID like gemx_{tab}_t{turn}_{sha6}."""
        prefix = cls._cleanPrefix(scope_id=scope_id, tab_id=tab_id)
        turn_num = cls.normalizeTurnIndex(turn_index)
        cap_hex = str(capture_hash or "").strip().lower()
        if len(cap_hex) < 6:
            cap_hex = cls.computeCaptureHash(raw_text)
        return f"{prefix}_t{turn_num}_{cap_hex[:6]}"

    @classmethod
    def _atomicWriteJson(cls, target_path: Path, payload: Mapping[str, Any]) -> None:
        """Write JSON payload atomically to target_path using a sibling temp file."""
        target_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = target_path.parent / f".{target_path.name}.tmp"
        tmp_path.write_text(
            json.dumps(dict(payload), indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        tmp_path.replace(target_path)

    @classmethod
    def _readJsonDict(cls, path: Path) -> Optional[Dict[str, Any]]:
        """Read a JSON object from path, returning None on absence or error."""
        if not path.is_file():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return None
        return data if isinstance(data, dict) else None

    @classmethod
    def _batchesDir(cls, paths: WorkspacePaths) -> Path:
        """Return gitignored lifecycle history directory under .quarantine.prev."""
        return paths.with_scope(None).quarantine_prev_root_dir / cls.BATCHES_DIRNAME

    @classmethod
    def buildManifestMeta(
        cls,
        *,
        raw_text: str = "",
        staged_summary: Sequence[Tuple[str, bool]] = (),
        scope_id: Optional[str] = None,
        chat_id: Optional[str] = None,
        chat_scope: Optional[str] = None,
        session_id: Optional[str] = None,
        tab_id: Optional[Any] = None,
        turn_index: Optional[Any] = None,
        quarantine_id: Optional[str] = None,
        status: str = STATUS_PENDING,
        prior_manifest: Optional[Mapping[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Build turn-scoped lifecycle metadata fields for manifest.json."""
        prior = prior_manifest if isinstance(prior_manifest, Mapping) else {}
        eff_scope = WorkspacePaths.sanitize_scope_id(scope_id or prior.get("scope_id"))
        eff_chat_scope = str(chat_scope or prior.get("chat_scope") or "").strip()
        eff_chat_id = (
            cls.extractChatId(chat_id)
            or cls.extractChatId(eff_chat_scope)
            or cls.extractChatId(prior.get("chat_id"))
        )
        eff_session = str(session_id or prior.get("session_id") or "").strip()
        eff_tab = tab_id if tab_id is not None else prior.get("tab_id")
        eff_turn = (
            cls.normalizeTurnIndex(turn_index)
            if turn_index is not None
            else cls.normalizeTurnIndex(prior.get("turn_index"))
        )
        eff_hash = (
            cls.computeCaptureHash(raw_text)
            if raw_text
            else str(prior.get("capture_hash") or "").strip().lower()
        )
        eff_qid = str(quarantine_id or prior.get("quarantine_id") or "").strip()
        if not eff_qid:
            eff_qid = cls.mintBatchId(
                scope_id=eff_scope,
                tab_id=eff_tab,
                turn_index=eff_turn,
                raw_text=raw_text,
                capture_hash=eff_hash,
            )
        eff_status = str(status or prior.get("status") or cls.STATUS_PENDING).lower()
        if eff_status not in cls.VALID_STATUSES:
            eff_status = cls.STATUS_PENDING
        staged_files = sorted(
            {str(rel).strip() for rel, bad in staged_summary if not bad and str(rel).strip()}
        )
        broken_files = sorted(
            {str(rel).strip() for rel, bad in staged_summary if bad and str(rel).strip()}
        )
        return {
            "quarantine_id": eff_qid,
            "status": eff_status,
            "chat_id": eff_chat_id,
            "chat_scope": eff_chat_scope,
            "session_id": eff_session,
            "tab_id": eff_tab,
            "turn_index": eff_turn,
            "capture_hash": eff_hash,
            "staged_files": staged_files,
            "broken_files": broken_files,
        }

    @classmethod
    def recordBatchHistory(
        cls, paths: WorkspacePaths, manifest: Mapping[str, Any]
    ) -> Optional[Path]:
        """Persist batch lifecycle snapshot under .quarantine.prev/.batches/."""
        qid = str(manifest.get("quarantine_id") or "").strip()
        if not qid or not cls.SAFE_ID_RE.match(qid):
            return None
        dest = cls._batchesDir(paths) / f"{qid}.json"
        record = {
            "quarantine_id": qid,
            "status": str(manifest.get("status") or cls.STATUS_PENDING),
            "scope_id": manifest.get("scope_id"),
            "chat_id": str(manifest.get("chat_id") or ""),
            "chat_scope": str(manifest.get("chat_scope") or ""),
            "session_id": str(manifest.get("session_id") or ""),
            "tab_id": manifest.get("tab_id"),
            "turn_index": cls.normalizeTurnIndex(manifest.get("turn_index")),
            "capture_hash": str(manifest.get("capture_hash") or ""),
            "staged_files": list(manifest.get("staged_files") or []),
            "broken_files": list(manifest.get("broken_files") or []),
            "files": list(manifest.get("files") or []),
            "updated_at": str(manifest.get("updated_at") or cls.utcNowIso()),
            "promoted_at": manifest.get("promoted_at"),
            "superseded_at": manifest.get("superseded_at"),
            "superseded_by": manifest.get("superseded_by"),
        }
        cls._atomicWriteJson(dest, record)
        return dest

    @classmethod
    def supersedeActiveManifest(
        cls, paths: WorkspacePaths, q_dir: Path, superseded_by: str
    ) -> Optional[Dict[str, Any]]:
        """Mark an existing pending manifest in q_dir superseded before rotation."""
        manifest_p = q_dir / cls.MANIFEST_FILENAME
        prior = cls._readJsonDict(manifest_p)
        if prior is None:
            return None
        prior_status = str(prior.get("status") or cls.STATUS_PENDING).lower()
        if prior_status != cls.STATUS_PENDING:
            return prior
        if not prior.get("quarantine_id"):
            prior["quarantine_id"] = cls.mintBatchId(
                scope_id=prior.get("scope_id"),
                tab_id=prior.get("tab_id"),
                turn_index=prior.get("turn_index"),
                capture_hash=str(prior.get("capture_hash") or ""),
            )
        now_iso = cls.utcNowIso()
        prior["status"] = cls.STATUS_SUPERSEDED
        prior["superseded_by"] = str(superseded_by or "").strip()
        prior["superseded_at"] = now_iso
        prior["updated_at"] = now_iso
        cls._atomicWriteJson(manifest_p, prior)
        cls.recordBatchHistory(paths, prior)
        return prior

    @classmethod
    def markManifestPromoted(
        cls,
        paths: WorkspacePaths,
        q_dir: Path,
        promoted_files: Sequence[str] = (),
    ) -> Optional[Dict[str, Any]]:
        """Atomically mark active manifest status=promoted and archive record."""
        manifest_p = q_dir / cls.MANIFEST_FILENAME
        manifest = cls._readJsonDict(manifest_p)
        if manifest is None:
            return None
        if not manifest.get("quarantine_id"):
            manifest["quarantine_id"] = cls.mintBatchId(
                scope_id=manifest.get("scope_id"),
                tab_id=manifest.get("tab_id"),
                turn_index=manifest.get("turn_index"),
                capture_hash=str(manifest.get("capture_hash") or ""),
            )
        now_iso = cls.utcNowIso()
        manifest["status"] = cls.STATUS_PROMOTED
        manifest["promoted_at"] = now_iso
        manifest["updated_at"] = now_iso
        manifest["promoted_files"] = sorted(
            {str(p).strip() for p in promoted_files if str(p).strip()}
        )
        cls._atomicWriteJson(manifest_p, manifest)
        cls.recordBatchHistory(paths, manifest)
        return manifest

    @classmethod
    def _iterActiveShardDirs(cls, paths: WorkspacePaths) -> List[Path]:
        """Return existing active quarantine shard directories and optional root."""
        q_root = paths.with_scope(None).quarantine_root_dir
        if not q_root.is_dir():
            return []
        shards: List[Path] = []
        if (q_root / cls.MANIFEST_FILENAME).is_file():
            shards.append(q_root)
        for child in sorted(q_root.iterdir()):
            if not child.is_dir() or child.is_symlink():
                continue
            if child.name.startswith(".") or child.name in cls.NON_SHARD_DIRS:
                continue
            if (child / cls.MANIFEST_FILENAME).is_file():
                shards.append(child)
        return shards

    @classmethod
    def _buildSummary(
        cls, paths: WorkspacePaths, q_dir: Path, manifest: Mapping[str, Any]
    ) -> Dict[str, Any]:
        """Normalize a quarantine manifest into a structured summary dictionary."""
        status = str(manifest.get("status") or cls.STATUS_PENDING).lower()
        all_files = [str(f) for f in (manifest.get("files") or []) if str(f).strip()]
        raw_staged = manifest.get("staged_files")
        raw_broken = manifest.get("broken_files")
        errors = list(manifest.get("errors") or [])
        if isinstance(raw_staged, list):
            staged_files = [str(f) for f in raw_staged if str(f).strip()]
        else:
            err_rels = {
                str(e.get("target_rel_path") or e.get("rel_path") or "").strip()
                for e in errors
                if isinstance(e, Mapping)
            }
            staged_files = [f for f in all_files if f not in err_rels]
        broken_files = (
            [str(f) for f in raw_broken if str(f).strip()]
            if isinstance(raw_broken, list)
            else [f for f in all_files if f not in set(staged_files)]
        )
        base_paths = paths.with_scope(None)
        return {
            "quarantine_id": str(manifest.get("quarantine_id") or ""),
            "status": status,
            "scope_id": manifest.get("scope_id"),
            "chat_id": str(manifest.get("chat_id") or ""),
            "chat_scope": str(manifest.get("chat_scope") or ""),
            "session_id": str(manifest.get("session_id") or ""),
            "tab_id": manifest.get("tab_id"),
            "turn_index": cls.normalizeTurnIndex(manifest.get("turn_index")),
            "capture_hash": str(manifest.get("capture_hash") or ""),
            "staged_files": staged_files,
            "broken_files": broken_files,
            "files": all_files,
            "file_count": len(all_files),
            "staged_count": len(staged_files),
            "error_count": len(errors),
            "quarantine_dir": base_paths.format_rel(q_dir),
            "files_dir": base_paths.format_rel(q_dir / "files"),
            "errors_path": base_paths.format_rel(q_dir / "ERRORS.txt"),
            "updated_at": str(manifest.get("updated_at") or ""),
        }

    @classmethod
    def loadBatchRecord(
        cls, paths: WorkspacePaths, quarantine_id: str
    ) -> Optional[Dict[str, Any]]:
        """Load lifecycle metadata for quarantine_id from active shards or history."""
        qid = str(quarantine_id or "").strip()
        if not qid or not cls.SAFE_ID_RE.match(qid):
            return None
        for shard_dir in cls._iterActiveShardDirs(paths):
            manifest = cls._readJsonDict(shard_dir / cls.MANIFEST_FILENAME)
            if manifest and str(manifest.get("quarantine_id") or "") == qid:
                return cls._buildSummary(paths, shard_dir, manifest)
        hist_p = cls._batchesDir(paths) / f"{qid}.json"
        hist = cls._readJsonDict(hist_p)
        if hist is not None:
            return hist
        return None

    @classmethod
    def _matchesCaller(
        cls,
        manifest: Mapping[str, Any],
        *,
        scope_id: Optional[str],
        chat_id: str,
        session_id: str,
        tab_str: str,
    ) -> bool:
        """Return True when manifest matches caller provenance without chat leakage."""
        m_chat = cls.extractChatId(manifest.get("chat_id") or manifest.get("chat_scope"))
        if chat_id and m_chat and m_chat != chat_id:
            return False
        m_scope = WorkspacePaths.sanitize_scope_id(manifest.get("scope_id"))
        if scope_id and m_scope == scope_id:
            return True
        m_sess = str(manifest.get("session_id") or "").strip()
        if session_id and m_sess and m_sess == session_id:
            return True
        m_tab = str(manifest.get("tab_id") or "").strip()
        if tab_str and (m_tab == tab_str or m_scope == f"gemx_{tab_str}"):
            return True
        if chat_id and m_chat and m_chat == chat_id:
            return True
        return False

    @classmethod
    def findPendingBatch(
        cls,
        paths: WorkspacePaths,
        *,
        scope_id: Optional[str] = None,
        quarantine_id: Optional[str] = None,
        chat_id: Optional[str] = None,
        chat_scope: Optional[str] = None,
        session_id: Optional[str] = None,
        tab_id: Optional[Any] = None,
    ) -> Optional[Dict[str, Any]]:
        """Locate an active status=pending quarantine batch matching caller scope."""
        qid = str(quarantine_id or "").strip()
        eff_scope = WorkspacePaths.sanitize_scope_id(scope_id)
        eff_chat = cls.extractChatId(chat_id) or cls.extractChatId(chat_scope)
        eff_sess = str(session_id or "").strip()
        eff_tab = (
            str(tab_id).strip()
            if tab_id is not None and not isinstance(tab_id, bool)
            else ""
        )
        has_filter = bool(qid or eff_scope or eff_chat or eff_sess or eff_tab)
        candidates: List[Tuple[str, Path, Dict[str, Any]]] = []

        for shard_dir in cls._iterActiveShardDirs(paths):
            manifest = cls._readJsonDict(shard_dir / cls.MANIFEST_FILENAME)
            if manifest is None:
                continue
            status = str(manifest.get("status") or cls.STATUS_PENDING).lower()
            if status != cls.STATUS_PENDING:
                continue
            if qid:
                if str(manifest.get("quarantine_id") or "") == qid:
                    return cls._buildSummary(paths, shard_dir, manifest)
                continue
            if not has_filter or cls._matchesCaller(
                manifest,
                scope_id=eff_scope,
                chat_id=eff_chat,
                session_id=eff_sess,
                tab_str=eff_tab,
            ):
                stamp = str(manifest.get("updated_at") or manifest.get("created_at") or "")
                candidates.append((stamp, shard_dir, manifest))

        if not candidates:
            return None
        if not has_filter:
            latest_scope = paths.with_scope(None).resolve_latest_quarantine_scope()
            for _stamp, shard_dir, manifest in candidates:
                if latest_scope and shard_dir.name == latest_scope:
                    return cls._buildSummary(paths, shard_dir, manifest)
        candidates.sort(key=lambda item: item[0], reverse=True)
        _, best_dir, best_manifest = candidates[0]
        return cls._buildSummary(paths, best_dir, best_manifest)

    @classmethod
    def validateMergeTarget(
        cls,
        paths: WorkspacePaths,
        *,
        quarantine_id: Optional[str] = None,
        scope_id: Optional[str] = None,
        chat_id: Optional[str] = None,
        chat_scope: Optional[str] = None,
        session_id: Optional[str] = None,
        tab_id: Optional[Any] = None,
    ) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        """Validate explicit or inferred merge target, rejecting stale batch IDs."""
        qid = str(quarantine_id or "").strip()
        if qid:
            if not cls.SAFE_ID_RE.match(qid):
                return None, f"Invalid quarantine_id format: {qid!r}."
            rec = cls.loadBatchRecord(paths, qid)
            if rec is None:
                return None, f"Quarantine batch {qid} not found."
            st = str(rec.get("status") or cls.STATUS_PENDING).lower()
            if st != cls.STATUS_PENDING:
                return rec, f"Quarantine batch {qid} is already {st}; refusing stale merge."
            return rec, None

        pending = cls.findPendingBatch(
            paths,
            scope_id=scope_id,
            chat_id=chat_id,
            chat_scope=chat_scope,
            session_id=session_id,
            tab_id=tab_id,
        )
        return pending, None
