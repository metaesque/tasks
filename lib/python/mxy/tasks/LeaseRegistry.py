"""Headless predictive file-lease registry with 90s TTL and PAUSED downgrade."""

import json
import threading
import time
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set

from mxy.tasks.SprintStateLedger import SprintStateLedger
from mxy.tasks.WorkspacePaths import WorkspacePaths


class LeaseRegistry:
    """Manages 90s heartbeat-renewed expected_files leases across GemX and OpenClaw."""

    DEFAULT_TTL_SEC = 90.0
    MODE_EXCLUSIVE = "EXCLUSIVE"
    MODE_ADVISORY = "ADVISORY"

    def __init__(
        self,
        paths: WorkspacePaths,
        default_ttl_sec: float = DEFAULT_TTL_SEC,
        clock_fn: Callable[[], float] = time.time,
    ) -> None:
        """Bind WorkspacePaths, default 90s TTL, and injectable monotonic/epoch clock."""
        self.paths = paths
        self.default_ttl_sec = max(5.0, float(default_ttl_sec))
        self._clock = clock_fn
        self._lock = threading.RLock()
        self._leases_by_session: Dict[str, Dict[str, Any]] = {}
        self._lease_version: int = 1

    @staticmethod
    def normalize_session_id(
        session_id: Optional[str] = None,
        tab_id: Optional[Any] = None,
        default_session: str = "cli:local",
    ) -> str:
        """Normalize transport-agnostic session_id (e.g. gemx:<tab_id>, openclaw:<id>)."""
        return SprintStateLedger.normalize_session_id(
            session_id=session_id, tab_id=tab_id, default_session=default_session
        )

    @classmethod
    def _mode_for_status(cls, status: Optional[str]) -> str:
        """Map sprint/session lifecycle status to EXCLUSIVE vs ADVISORY lease mode."""
        norm = str(status or "RUNNING").strip().upper()
        if norm.startswith(("PAUSED", "HALTED", "IDLE", "COMPLETED")):
            return cls.MODE_ADVISORY
        return cls.MODE_EXCLUSIVE

    def _expand_paths(self, raw_files: Iterable[str]) -> List[str]:
        """Normalize workspace paths and expand core/data/vendor_targets.json copies."""
        cfg_path = self.paths.projects_root / "core" / "data" / "vendor_targets.json"
        v_map: Dict[str, List[str]] = {}
        if cfg_path.is_file():
            try:
                raw_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
                src_dir = str(raw_cfg.get("sourceDir") or "").strip().strip("/")
                for tgt in raw_cfg.get("targets") or []:
                    if not isinstance(tgt, dict):
                        continue
                    dest_dir = str(tgt.get("destDir") or "").strip().strip("/")
                    for mod in tgt.get("modules") or []:
                        mod_clean = str(mod or "").strip().lstrip("/")
                        if src_dir and dest_dir and mod_clean:
                            v_map.setdefault(f"{src_dir}/{mod_clean}", []).append(
                                f"{dest_dir}/{mod_clean}"
                            )
            except Exception:
                v_map = {}

        out: List[str] = []
        seen: Set[str] = set()
        for raw_p in raw_files or ():
            clean = str(raw_p or "").split("#", 1)[0].strip().lstrip("./")
            if not clean:
                continue
            resolved, err = self.paths.resolve_safe_file_target(clean)
            norm_rel = self.paths.format_rel(resolved) if (err is None and resolved) else clean
            for item in [norm_rel] + v_map.get(norm_rel, []):
                if item not in seen:
                    seen.add(item)
                    out.append(item)
        return out

    def reap_expired(self) -> List[str]:
        """Evict sessions whose 90s heartbeat TTL expired and bump lease_version."""
        now = float(self._clock())
        reaped: List[str] = []
        with self._lock:
            for sid in list(self._leases_by_session.keys()):
                rec = self._leases_by_session[sid]
                if float(rec.get("expires_at") or 0.0) <= now:
                    self._leases_by_session.pop(sid, None)
                    reaped.append(sid)
            if reaped:
                self._lease_version += 1
        return reaped

    def acquire_or_renew(
        self,
        session_id: Optional[str],
        expected_files: Sequence[str],
        tab_id: Optional[Any] = None,
        sprint_id: Optional[str] = None,
        batch_id: Optional[str] = None,
        status: str = "RUNNING",
        ttl_sec: Optional[float] = None,
        force: bool = False,
    ) -> Dict[str, Any]:
        """Reserve or heartbeat-renew expected_files leases for session_id."""
        norm_id = self.normalize_session_id(session_id=session_id, tab_id=tab_id)
        expanded = self._expand_paths(expected_files)
        eff_ttl = max(5.0, float(ttl_sec if ttl_sec is not None else self.default_ttl_sec))
        mode = self._mode_for_status(status)

        with self._lock:
            self.reap_expired()
            now = float(self._clock())
            if not expanded:
                if self._leases_by_session.pop(norm_id, None) is not None:
                    self._lease_version += 1
                return {
                    "ok": True,
                    "session_id": norm_id,
                    "leased_files": [],
                    "mode": mode,
                    "conflicts": [],
                    "advisory_overlaps": [],
                    "lease_version": self._lease_version,
                }

            conflicts: List[Dict[str, Any]] = []
            advisory_overlaps: List[Dict[str, Any]] = []
            want_set = set(expanded)
            for peer_id, peer_rec in self._leases_by_session.items():
                if peer_id == norm_id:
                    continue
                overlap = sorted(want_set.intersection(peer_rec["files"]))
                if not overlap:
                    continue
                overlap_info = {
                    "holder_session_id": peer_id,
                    "holder_sprint_id": peer_rec.get("sprint_id"),
                    "holder_batch_id": peer_rec.get("batch_id"),
                    "holder_mode": peer_rec.get("mode"),
                    "overlapping_files": overlap,
                    "expires_in_sec": round(max(0.0, peer_rec["expires_at"] - now), 1),
                }
                if peer_rec.get("mode") == self.MODE_EXCLUSIVE and mode == self.MODE_EXCLUSIVE:
                    conflicts.append(overlap_info)
                else:
                    advisory_overlaps.append(overlap_info)

            if conflicts and not force:
                return {
                    "ok": False,
                    "session_id": norm_id,
                    "mode": mode,
                    "leased_files": [],
                    "conflicts": conflicts,
                    "advisory_overlaps": advisory_overlaps,
                    "lease_version": self._lease_version,
                }

            prev = self._leases_by_session.get(norm_id)
            prev_sig = (
                (sorted(prev["files"]), prev.get("mode"), prev.get("batch_id"))
                if prev
                else None
            )
            new_sig = (sorted(want_set), mode, batch_id)
            self._leases_by_session[norm_id] = {
                "session_id": norm_id,
                "sprint_id": str(sprint_id).strip() if sprint_id else None,
                "batch_id": str(batch_id).strip() if batch_id else None,
                "status": str(status or "RUNNING").strip().upper(),
                "mode": mode,
                "files": want_set,
                "acquired_at": prev["acquired_at"] if prev else now,
                "renewed_at": now,
                "expires_at": now + eff_ttl,
            }
            if prev_sig != new_sig:
                self._lease_version += 1
            return {
                "ok": True,
                "session_id": norm_id,
                "mode": mode,
                "leased_files": sorted(want_set),
                "expires_at": round(now + eff_ttl, 3),
                "conflicts": conflicts,
                "advisory_overlaps": advisory_overlaps,
                "lease_version": self._lease_version,
            }

    def release_files(
        self,
        session_id: Optional[str],
        completed_files: Sequence[str],
        tab_id: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """Progressively release finished files from session_id's active lease set."""
        norm_id = self.normalize_session_id(session_id=session_id, tab_id=tab_id)
        to_drop = set(self._expand_paths(completed_files))
        with self._lock:
            self.reap_expired()
            rec = self._leases_by_session.get(norm_id)
            if not rec:
                return {
                    "ok": True,
                    "session_id": norm_id,
                    "released_files": [],
                    "remaining_files": [],
                    "lease_version": self._lease_version,
                }
            released = sorted(rec["files"].intersection(to_drop))
            if released:
                rec["files"].difference_update(to_drop)
                self._lease_version += 1
                if not rec["files"]:
                    self._leases_by_session.pop(norm_id, None)
            remaining = sorted(rec["files"]) if norm_id in self._leases_by_session else []
            return {
                "ok": True,
                "session_id": norm_id,
                "released_files": released,
                "remaining_files": remaining,
                "lease_version": self._lease_version,
            }

    def set_session_status(
        self,
        session_id: Optional[str],
        status: str,
        tab_id: Optional[Any] = None,
        ttl_sec: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Downgrade session leases to ADVISORY on PAUSED or restore EXCLUSIVE on RUNNING."""
        norm_id = self.normalize_session_id(session_id=session_id, tab_id=tab_id)
        next_mode = self._mode_for_status(status)
        with self._lock:
            self.reap_expired()
            rec = self._leases_by_session.get(norm_id)
            if not rec:
                return {
                    "ok": True,
                    "session_id": norm_id,
                    "exists": False,
                    "mode": next_mode,
                    "lease_version": self._lease_version,
                }
            if next_mode == self.MODE_EXCLUSIVE and rec["mode"] != self.MODE_EXCLUSIVE:
                return self.acquire_or_renew(
                    session_id=norm_id,
                    expected_files=sorted(rec["files"]),
                    sprint_id=rec.get("sprint_id"),
                    batch_id=rec.get("batch_id"),
                    status=status,
                    ttl_sec=ttl_sec,
                )
            now = float(self._clock())
            eff_ttl = max(5.0, float(ttl_sec if ttl_sec is not None else self.default_ttl_sec))
            if rec["mode"] != next_mode or rec["status"] != str(status).strip().upper():
                self._lease_version += 1
            rec["status"] = str(status).strip().upper()
            rec["mode"] = next_mode
            rec["renewed_at"] = now
            rec["expires_at"] = now + eff_ttl
            return {
                "ok": True,
                "session_id": norm_id,
                "exists": True,
                "mode": next_mode,
                "leased_files": sorted(rec["files"]),
                "lease_version": self._lease_version,
            }

    def release_session(
        self,
        session_id: Optional[str],
        tab_id: Optional[Any] = None,
        reason: str = "released",
    ) -> Dict[str, Any]:
        """Immediately release all leases held by session_id (tab close or sprint end)."""
        norm_id = self.normalize_session_id(session_id=session_id, tab_id=tab_id)
        with self._lock:
            self.reap_expired()
            removed = self._leases_by_session.pop(norm_id, None)
            released_files = sorted(removed["files"]) if removed else []
            if removed is not None:
                self._lease_version += 1
            return {
                "ok": True,
                "session_id": norm_id,
                "reason": str(reason or "released"),
                "released_count": len(released_files),
                "released_files": released_files,
                "lease_version": self._lease_version,
            }

    def check_write_collisions(
        self,
        session_id: Optional[str],
        target_files: Sequence[str],
        tab_id: Optional[Any] = None,
    ) -> List[Dict[str, Any]]:
        """Return active EXCLUSIVE lease collisions held by other sessions on target_files."""
        norm_id = self.normalize_session_id(session_id=session_id, tab_id=tab_id)
        want_set = set(self._expand_paths(target_files))
        if not want_set:
            return []
        with self._lock:
            self.reap_expired()
            now = float(self._clock())
            collisions: List[Dict[str, Any]] = []
            for peer_id, peer_rec in self._leases_by_session.items():
                if peer_id == norm_id or peer_rec.get("mode") != self.MODE_EXCLUSIVE:
                    continue
                overlap = sorted(want_set.intersection(peer_rec["files"]))
                if overlap:
                    collisions.append(
                        {
                            "holder_session_id": peer_id,
                            "holder_sprint_id": peer_rec.get("sprint_id"),
                            "holder_batch_id": peer_rec.get("batch_id"),
                            "overlapping_files": overlap,
                            "expires_in_sec": round(max(0.0, peer_rec["expires_at"] - now), 1),
                        }
                    )
            return collisions

    def get_status_summary(self) -> Dict[str, Any]:
        """Return active lease holders and monotonic lease_version for GET /status."""
        with self._lock:
            self.reap_expired()
            now = float(self._clock())
            holders = [
                {
                    "session_id": sid,
                    "sprint_id": rec.get("sprint_id"),
                    "batch_id": rec.get("batch_id"),
                    "status": rec.get("status"),
                    "mode": rec.get("mode"),
                    "file_count": len(rec["files"]),
                    "files": sorted(rec["files"]),
                    "expires_in_sec": round(max(0.0, rec["expires_at"] - now), 1),
                }
                for sid, rec in sorted(self._leases_by_session.items())
            ]
            return {
                "lease_version": self._lease_version,
                "active_lease_sessions": len(holders),
                "holders": holders,
            }
