"""Per-file line-range claim tracker and DONE-batch scope commuter."""

import threading
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from .PatchFormatRegistry import PatchFormatRegistry
from .SprintStateLedger import SprintStateLedger
from .SymbolPatchApplier import SymbolPatchApplier
from .WorkspacePaths import WorkspacePaths


class SessionClaimLedger:
    """Tracks per-session line-range claims and commutes DONE sprint batches."""

    def __init__(self, paths: WorkspacePaths) -> None:
        """Bind WorkspacePaths and initialize thread-safe line-claim table."""
        self.paths = paths
        self._lock = threading.RLock()
        self._line_claims: Dict[str, List[Dict[str, Any]]] = {}

    @staticmethod
    def matchesScope(
        c_sid: Optional[str],
        c_scope: Optional[str],
        sprint_id: Optional[str],
        chat_scope: Optional[str],
    ) -> bool:
        """Return True when claim or session belongs to (sprint_id, chat_scope)."""
        if not sprint_id or not c_sid:
            return False
        if str(c_sid).strip() != str(sprint_id).strip():
            return False
        if chat_scope and c_scope:
            return str(c_scope).strip() == str(chat_scope).strip()
        return True

    def hasClaims(self, norm_rel: str) -> bool:
        """Return True when norm_rel currently holds one or more line claims."""
        with self._lock:
            return bool(self._line_claims.get(norm_rel))

    def clearClaims(
        self,
        sprint_id: Optional[str],
        chat_scope: Optional[str] = None,
        batch_id: Optional[str] = None,
        sessions: Optional[Mapping[str, Dict[str, Any]]] = None,
    ) -> int:
        """Clear prior-batch line claims and commute read sets for matching scope."""
        clean_sid = str(sprint_id or "").strip() or None
        clean_scope = str(chat_scope or "").strip() or None
        clean_bid = str(batch_id or "").strip() or None
        if not clean_sid:
            return 0
        removed = 0
        with self._lock:
            for rel_k in list(self._line_claims.keys()):
                kept: List[Dict[str, Any]] = []
                for cl in self._line_claims[rel_k]:
                    same_owner = self.matchesScope(
                        cl.get("sprint_id"), cl.get("chat_scope"), clean_sid, clean_scope
                    )
                    if same_owner and (
                        clean_bid is None or cl.get("batch_id") in (None, "", clean_bid)
                    ):
                        removed += 1
                    else:
                        kept.append(cl)
                if kept:
                    self._line_claims[rel_k] = kept
                else:
                    self._line_claims.pop(rel_k, None)

        if sessions is not None:
            latest_reads: Dict[str, Tuple[float, Dict[str, Any]]] = {}
            matched: List[Dict[str, Any]] = []
            for s_entry in sessions.values():
                if self.matchesScope(
                    s_entry.get("sprint_id"),
                    s_entry.get("chat_scope"),
                    clean_sid,
                    clean_scope,
                ):
                    matched.append(s_entry)
                    for r_rel, r_rec in s_entry["read_set"].items():
                        ts = float(r_rec.get("updated_at") or 0.0)
                        if r_rel not in latest_reads or ts >= latest_reads[r_rel][0]:
                            latest_reads[r_rel] = (ts, dict(r_rec))
            for s_entry in matched:
                s_entry["in_flight_writes"].clear()
                for r_rel, (_ts, r_rec) in latest_reads.items():
                    s_entry["read_set"][r_rel] = dict(r_rec)
                    s_entry["stale_files"].discard(r_rel)
        return removed

    def syncClaims(
        self,
        sess: Dict[str, Any],
        expanded_claims: Optional[Mapping[str, Sequence[Tuple[int, int]]]] = None,
        batch_id: Optional[str] = None,
        batch_status: Optional[str] = None,
        sessions: Optional[Mapping[str, Dict[str, Any]]] = None,
    ) -> bool:
        """Update per-file line claims and clear completed scope claims on DONE."""
        changed = False
        if batch_id:
            sess["batch_id"] = str(batch_id).strip()
        eff_bid = str(batch_id or sess.get("batch_id") or "").strip() or None
        if str(batch_status or "").strip().upper() == "DONE":
            cleared = self.clearClaims(
                sess.get("sprint_id"), sess.get("chat_scope"), eff_bid, sessions=sessions
            )
            changed = (cleared > 0) or changed
        if expanded_claims:
            with self._lock:
                for exp_rel, ranges in expanded_claims.items():
                    kept = [
                        c
                        for c in self._line_claims.get(exp_rel, ())
                        if not (
                            c["session_id"] == sess["session_id"]
                            and c.get("batch_id") == eff_bid
                        )
                    ]
                    for s_ln, e_ln in ranges or ():
                        start_i = max(1, int(s_ln))
                        kept.append(
                            {
                                "session_id": sess["session_id"],
                                "sprint_id": sess.get("sprint_id"),
                                "chat_scope": sess.get("chat_scope"),
                                "batch_id": eff_bid,
                                "start_line": start_i,
                                "end_line": max(start_i, int(e_ln)),
                            }
                        )
                    self._line_claims[exp_rel] = kept
                    changed = True
        return changed

    def commuteDoneScope(
        self,
        norm_id: str,
        sessions: Mapping[str, Dict[str, Any]],
        symbol_index: Mapping[str, Dict[str, Any]],
        broker_lock: threading.RLock,
    ) -> Tuple[Optional[str], Optional[str], Set[str], Dict[str, Dict[str, Any]]]:
        """Resolve DONE ledger batches, clear stale claims, and build scope reads."""
        with broker_lock:
            sess = sessions.get(norm_id)
            sid = sess.get("sprint_id") if sess else None
            c_scope = sess.get("chat_scope") if sess else None
        done_bids: Set[str] = set()
        done_shas: Dict[str, str] = {}
        if sid:
            ledger = SprintStateLedger(self.paths).resolve_active_ledger(
                sprint_id=sid, session_id=norm_id, chat_scope=c_scope
            )
            if isinstance(ledger, dict):
                for b_item in ledger.get("batches") or ():
                    if isinstance(b_item, dict) and str(b_item.get("status") or "").upper() == "DONE":
                        if b_item.get("id"):
                            done_bids.add(str(b_item["id"]))
                        for ew in b_item.get("external_writes") or ():
                            if isinstance(ew, dict) and ew.get("rel_path") and ew.get("sha256"):
                                done_shas[str(ew["rel_path"]).lstrip("./")] = str(
                                    ew["sha256"]
                                ).lower()
        scope_reads: Dict[str, Dict[str, Any]] = {}
        with broker_lock:
            for b_done in done_bids:
                self.clearClaims(sid, c_scope, b_done, sessions=sessions)
            if sid:
                for peer in sessions.values():
                    if self.matchesScope(
                        peer.get("sprint_id"), peer.get("chat_scope"), sid, c_scope
                    ):
                        for r_rel, r_rec in peer["read_set"].items():
                            prev = scope_reads.get(r_rel)
                            if prev is None or float(r_rec.get("updated_at") or 0.0) >= float(
                                prev.get("updated_at") or 0.0
                            ):
                                scope_reads[r_rel] = dict(r_rec)
            for r_rel, sha_v in done_shas.items():
                if r_rel not in scope_reads:
                    idx_r = symbol_index.get(r_rel)
                    if isinstance(idx_r, dict) and str(
                        idx_r.get("file_sha256") or ""
                    ).startswith(sha_v):
                        scope_reads[r_rel] = {
                            "file_sha256": idx_r["file_sha256"],
                            "symbol_digests": dict(idx_r.get("symbols") or {}),
                        }
                    else:
                        scope_reads[r_rel] = {"file_sha256": sha_v, "symbol_digests": {}}
        return sid, c_scope, done_bids, scope_reads

    def checkLineConflicts(
        self,
        norm_id: str,
        sid: Optional[str],
        c_scope: Optional[str],
        done_bids: Set[str],
        norm_rel: str,
        spans: Sequence[Tuple[int, int]],
    ) -> List[Dict[str, Any]]:
        """Return 409 line_range_conflict entries for overlapping foreign claims."""
        with self._lock:
            claims = list(self._line_claims.get(norm_rel) or ())
        out: List[Dict[str, Any]] = []
        for cl in claims:
            if cl["session_id"] == norm_id:
                continue
            if self.matchesScope(
                cl.get("sprint_id"), cl.get("chat_scope"), sid, c_scope
            ) and (cl.get("batch_id") in done_bids or cl.get("batch_id") is None):
                continue
            for s_ln, e_ln in spans:
                if max(s_ln, cl["start_line"]) <= min(e_ln, cl["end_line"]):
                    out.append(
                        {
                            "rel_path": norm_rel,
                            "kind": "line_range_conflict",
                            "status_code": 409,
                            "claimed_by": cl["session_id"],
                            "batch_id": cl.get("batch_id"),
                            "claimed_lines": [cl["start_line"], cl["end_line"]],
                            "conflict_count": 1,
                        }
                    )
                    break
        return out

    def checkPatchConflicts(
        self,
        norm_id: str,
        sid: Optional[str],
        c_scope: Optional[str],
        done_bids: Set[str],
        norm_rel: str,
        target_p: Path,
        p_list: Sequence[str],
        patch_registry: PatchFormatRegistry,
    ) -> List[Dict[str, Any]]:
        """Check active foreign line-range claims against patched symbol spans."""
        if not self.hasClaims(norm_rel):
            return []
        p_spans: List[Tuple[int, int]] = []
        if SymbolPatchApplier.supports_path(target_p):
            raw_disk = target_p.read_text(encoding="utf-8", errors="replace")
            sp_list, _ = SymbolPatchApplier.index_symbols(
                raw_disk, target_p.suffix.lower(), include_call_spans=True
            )
            sp_map = {s.symbol: (s.start_line, s.end_line) for s in (sp_list or ())}
            for rp in p_list:
                units, _ = patch_registry.extract_patched_units(target_p, rp)
                p_spans.extend(
                    sp_map[u_nm] for _op, u_nm in (units or ()) if u_nm in sp_map
                )
        return self.checkLineConflicts(
            norm_id, sid, c_scope, done_bids, norm_rel, p_spans or [(1, 10**9)]
        )
